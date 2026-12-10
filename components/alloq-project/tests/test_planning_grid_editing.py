"""Tests for client-driven cell editing in PlanningStore."""

import datetime as dt
import json
import math
from collections.abc import Iterator
from contextlib import asynccontextmanager, contextmanager
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, PropertyMock, patch

import pytest
from alloq_commons.models.employee import Employee
from alloq_commons.models.project import Project
from alloq_commons.roles import EMPLOYEE_ROLE, PROJECT_MANAGER_ROLE
from alloq_project.services.planning_builders import (
    build_employee_meta,
    build_weeks,
    cell_key,
    dirty_keys_for,
    employee_id_by_email,
    parse_cell_changes,
)
from alloq_project.services.planning_view_settings import ViewSettings
from alloq_project.states.planning_grid_state import PlanningStore

# Allowed fakes hold the roles; the admin switch grants no planning access.
_PLANNER_ROLES = [PROJECT_MANAGER_ROLE.name, EMPLOYEE_ROLE.name]


class _FakeLogin:
    """LoginState stand-in for the admin guard on PlanningStore handlers."""

    def __init__(self, *, is_admin: bool) -> None:
        self.is_admin = is_admin

    @property
    async def authenticated_user(self) -> Any:
        return SimpleNamespace(
            user_id=1,
            is_admin=self.is_admin,
            roles=_PLANNER_ROLES if self.is_admin else [],
            is_verified=True,
        )

    async def redir(self) -> None:
        return None


@pytest.fixture(autouse=True)
def _admin_login() -> Iterator[None]:
    """Run every handler as an admin unless a test overrides ``get_state``."""
    login = _FakeLogin(is_admin=True)
    with patch.object(PlanningStore, "get_state", AsyncMock(return_value=login)):
        yield


_STATE = "alloq_project.states.planning_grid_state"


def _store(view_mode: str = "Grid") -> PlanningStore:
    weeks, spans = build_weeks(3)
    state = PlanningStore()
    state.view_mode = view_mode
    state.weeks = weeks
    state.month_spans = spans
    state.employee_meta = [
        {
            "id": "emp-1",
            "real_id": 1,
            "name": "Alice A",
            "initials": "AA",
            "project_ids": ["proj-1", "proj-2"],
            "role_ids": [3],
        },
        {
            "id": "emp-2",
            "real_id": 2,
            "name": "Bob B",
            "initials": "BB",
            "project_ids": ["proj-2"],
            "role_ids": [4],
        },
    ]
    state.project_meta = [
        {"id": "proj-1", "real_id": 1, "code": "A", "name": "Alpha", "color": "#000"},
        {"id": "proj-2", "real_id": 2, "code": "B", "name": "Beta", "color": "#fff"},
    ]
    state.cells = {cell_key("emp-1", "A", weeks[0].key): 1.0}
    state.saved_cells = dict(state.cells)
    return state


def _key(state: PlanningStore, emp: str, code: str, week_idx: int = 0) -> str:
    return cell_key(emp, code, state.weeks[week_idx].key)


def _mock_session_ctx(session: AsyncMock) -> Any:
    @asynccontextmanager
    async def _ctx():  # noqa: ANN202
        yield session

    return _ctx


async def _drain(handler: Any) -> list[Any]:
    return [event async for event in handler]


class TestParseCellChanges:
    rows = {("emp-1", "A")}
    weeks = {"2026_01_05"}

    def _parse(self, *changes: Any) -> tuple[dict[str, float], int]:
        return parse_cell_changes(list(changes), self.rows, self.weeks)

    def test_accepts_valid_change(self) -> None:
        assert self._parse({"key": "emp-1|A|2026_01_05", "value": 2}) == (
            {"emp-1|A|2026_01_05": 2.0},
            0,
        )

    def test_rounds_to_two_decimals(self) -> None:
        updates, _ = self._parse({"key": "emp-1|A|2026_01_05", "value": 1.23456})
        assert updates["emp-1|A|2026_01_05"] == 1.23

    def test_zero_is_valid(self) -> None:
        assert self._parse({"key": "emp-1|A|2026_01_05", "value": 0})[1] == 0

    @pytest.mark.parametrize(
        "change",
        [
            {"key": "emp-1|A|2026_01_05", "value": -1},
            {"key": "emp-1|A|2026_01_05", "value": math.nan},
            {"key": "emp-1|A|2026_01_05", "value": math.inf},
            {"key": "emp-1|A|2026_01_05", "value": "2"},
            {"key": "emp-1|A|2026_01_05", "value": True},
            {"key": "emp-1|A|2026_01_05", "value": None},
            {"key": "emp-1|B|2026_01_05", "value": 1},
            {"key": "emp-2|A|2026_01_05", "value": 1},
            {"key": "emp-1|A|2030_01_07", "value": 1},
            {"key": "emp-1|A", "value": 1},
            {"key": 42, "value": 1},
            {"value": 1},
            "emp-1|A|2026_01_05",
        ],
    )
    def test_rejects_invalid_change(self, change: Any) -> None:
        assert self._parse(change) == ({}, 1)

    def test_mixed_batch(self) -> None:
        updates, rejected = self._parse(
            {"key": "emp-1|A|2026_01_05", "value": 1.5},
            {"key": "emp-1|A|2026_01_05", "value": -3},
        )
        assert updates == {"emp-1|A|2026_01_05": 1.5}
        assert rejected == 1


class TestDirtyKeysFor:
    def test_changed_and_new_keys_are_dirty(self) -> None:
        cells = {"a": 1.0, "b": 2.0, "c": 0.0, "d": 3.0}
        saved = {"a": 1.0, "b": 1.0, "c": 0.0}
        assert dirty_keys_for(cells, saved) == ["b", "d"]

    def test_new_zero_key_is_clean(self) -> None:
        assert dirty_keys_for({"a": 0.0}, {}) == []


class TestApplyCellChanges:
    def test_applies_batch_and_marks_dirty(self) -> None:
        state = _store()
        k1 = _key(state, "emp-1", "B", 1)
        k2 = _key(state, "emp-2", "B", 2)

        result = state.apply_cell_changes(
            [{"key": k1, "value": 2.5}, {"key": k2, "value": 1}]
        )

        assert result is None
        assert state.cells[k1] == 2.5
        assert state.cells[k2] == 1.0
        assert state.dirty_keys == sorted([k1, k2])
        assert state.has_dirty is True

    def test_reverting_to_saved_value_clears_dirty(self) -> None:
        state = _store()
        key = _key(state, "emp-1", "A")

        state.apply_cell_changes([{"key": key, "value": 4}])
        assert state.dirty_keys == [key]

        state.apply_cell_changes([{"key": key, "value": 1}])
        assert state.dirty_keys == []

    def test_rejects_unassigned_project_and_warns(self) -> None:
        state = _store()
        key = _key(state, "emp-2", "A")

        result = state.apply_cell_changes([{"key": key, "value": 1}])

        assert result is not None
        assert key not in state.cells
        assert state.dirty_keys == []

    def test_updates_employee_pivot_and_gesamt(self) -> None:
        state = _store()
        key = _key(state, "emp-2", "B")

        state.apply_cell_changes([{"key": key, "value": 2}])

        bob = next(e for e in state.filtered_employees if e.id == "emp-2")
        assert bob.projects[0].cells[0].value == 2.0
        assert bob.projects[0].cells[0].is_dirty is True


class TestViewGating:
    def test_grid_view_only_sends_filtered_employees(self) -> None:
        state = _store("Grid")
        assert len(state.filtered_employees) == 2
        assert state.filtered_projects == []

    def test_project_view_only_sends_filtered_projects(self) -> None:
        state = _store("Projekte")
        assert state.filtered_employees == []
        state.project_meta[0]["employee_ids"] = ["emp-1"]
        state.project_meta[1]["employee_ids"] = ["emp-2"]
        assert [p.code for p in state.filtered_projects] == ["A"]


class TestPopulate:
    @pytest.mark.asyncio
    async def test_populate_snapshots_cells_and_bumps_revision(self) -> None:
        state = PlanningStore()
        state.dirty_keys = ["stale"]
        with (
            patch.object(
                PlanningStore, "_fetch_holidays", AsyncMock(return_value=set())
            ),
            patch.object(
                PlanningStore, "_fetch_data", AsyncMock(return_value=([], []))
            ),
        ):
            await state._populate(2)

        assert state.grid_revision == 1
        assert state.dirty_keys == []
        assert state.saved_cells == state.cells
        assert len(state.weeks) == 2
        assert state.current_week == state.weeks[1].key


class TestSaveGrid:
    @pytest.mark.asyncio
    async def test_save_resets_snapshot_and_dirty(self) -> None:
        state = _store()
        key = _key(state, "emp-1", "A", 1)
        state.apply_cell_changes([{"key": key, "value": 2}])
        session = AsyncMock()

        with (
            patch(f"{_STATE}.get_asyncdb_session", _mock_session_ctx(session)),
            patch(
                f"{_STATE}.capacity_allocation_repo.batch_upsert", AsyncMock()
            ) as upsert,
        ):
            await _drain(state.save_grid())

        assert upsert.await_args is not None

        rows = upsert.await_args.args[1]
        assert [r["person_days"] for r in rows] == [2.0]
        assert state.dirty_keys == []
        assert state.saved_cells[key] == 2.0
        assert state.is_saving is False

    @pytest.mark.asyncio
    async def test_save_is_noop_while_saving(self) -> None:
        state = _store()
        state.is_saving = True
        state.dirty_keys = ["x"]

        assert await _drain(state.save_grid()) == []
        assert state.dirty_keys == ["x"]


class TestSettersAndLabels:
    def test_simple_setters(self) -> None:
        state = PlanningStore()
        state.current_employee_id = 1
        state.set_add_project_selected(None)  # type: ignore[arg-type]
        state.set_quick_project_name("Neu")
        state.set_quick_project_code("NEU")
        state.set_view_mode("Abwesenheiten")
        state.set_project_filter(["1"])
        state.set_role_filter(["2", "3"])
        state.set_employee_filter(["4"])
        state.toggle_project_scope()
        state.toggle_employee_scope()
        state.toggle_employee("emp-1")
        assert state.add_project_selected == ""
        assert (state.quick_project_name, state.quick_project_code) == ("Neu", "NEU")
        assert state.view_mode == "Abwesenheiten"
        assert state.project_scope is True
        assert state.employee_scope is True
        assert state.collapsed_employees == ["emp-1"]
        assert state.project_filter_label == '"Projekte (1)"'
        assert state.role_filter_label == '"Rollen (2)"'
        assert state.employee_filter_label == '"MA (1)"'
        state.toggle_employee("emp-1")
        assert state.collapsed_employees == []

    def test_empty_filter_labels_and_dimensions(self) -> None:
        state = _store()
        assert state.project_filter_label == ""
        assert state.role_filter_label == ""
        assert state.employee_filter_label == ""
        assert state.table_width == "480px"
        assert state.grid_template_columns == "300px repeat(3, 60px)"
        assert len(state.current_week_key.split("_")) == 3

    def test_set_time_range_triggers_reload(self) -> None:
        state = PlanningStore()
        assert state.set_time_range("6 Monate") is not None
        assert state.time_range == "6 Monate"

    def test_filtered_employees_by_filters(self) -> None:
        state = _store()
        state.employee_filter = ["2"]
        assert [e.id for e in state.filtered_employees] == ["emp-2"]
        state.employee_filter = []
        state.project_filter = ["1"]
        assert [e.id for e in state.filtered_employees] == ["emp-1"]

    def test_filtered_employees_are_sorted_by_last_name(self) -> None:
        state = _store()
        state.available_employees = [
            Employee(id=1, first_name="Alice", last_name="Zimmer"),
            Employee(id=2, first_name="Bob", last_name="Adams"),
        ]
        state.employee_meta, state.absence_days = build_employee_meta(
            state.available_employees, state._week_keys()
        )

        assert [employee.real_id for employee in state.filtered_employees] == [2, 1]

    def test_filtered_employees_by_project_scope(self) -> None:
        state = _store()
        state.current_employee_id = 9
        state.all_projects = [Project(id=1, owner_ids=[9]), Project(id=2)]
        state.toggle_project_scope()
        assert [e.id for e in state.filtered_employees] == ["emp-1"]

    def test_filtered_employees_by_employee_scope(self) -> None:
        state = _store()
        state.current_employee_id = 9
        state.available_employees = [
            Employee(id=1, manager_id=5),
            Employee(id=2, manager_id=9),
        ]
        state.toggle_employee_scope()
        assert [e.id for e in state.filtered_employees] == ["emp-2"]

    def test_scope_without_current_employee_is_refused(self) -> None:
        state = _store()
        state.all_projects = [Project(id=1, owner_ids=[9])]
        assert state.toggle_project_scope() is not None
        assert state.toggle_employee_scope() is not None
        assert (state.project_scope, state.employee_scope) == (False, False)
        assert [e.id for e in state.filtered_employees] == ["emp-1", "emp-2"]

    def test_active_scope_can_always_be_turned_off(self) -> None:
        state = _store()
        state.project_scope = state.employee_scope = True
        with _stored_settings() as stored:
            state.toggle_project_scope()
            state.toggle_employee_scope()
        assert len(stored) == 2
        assert (state.project_scope, state.employee_scope) == (False, False)

    def test_notify_rejected_ignores_zero(self) -> None:
        state = PlanningStore()
        assert state.notify_rejected(0) is None
        assert state.notify_rejected(2) is not None


class TestEmployeeIdByEmail:
    def test_matches_case_insensitively(self) -> None:
        employees = [Employee(id=1, email="a@x.de"), Employee(id=2, email="B@x.de")]
        assert employee_id_by_email(employees, "b@X.de") == 2

    def test_no_match_or_no_email(self) -> None:
        employees = [Employee(id=1, email=None)]
        assert employee_id_by_email(employees, "a@x.de") is None
        assert employee_id_by_email(employees, "") is None

    @pytest.mark.asyncio
    async def test_resolve_current_employee_from_logged_in_user(self) -> None:
        state = PlanningStore()
        state.available_employees = [Employee(id=7, email="me@x.de")]

        async def _user() -> Any:
            return SimpleNamespace(email="me@x.de")

        with patch.object(
            PlanningStore, "authenticated_user", new_callable=PropertyMock
        ) as user:
            user.side_effect = _user
            await state._resolve_current_employee()
        assert state.current_employee_id == 7


class TestLoading:
    @pytest.mark.asyncio
    async def test_fetch_helpers_short_circuit(self) -> None:
        state = PlanningStore()
        assert await state._fetch_holidays(0) == set()
        assert await state._fetch_data([]) == ([], [])

    @pytest.mark.asyncio
    async def test_fetch_holidays_queries_repo(self) -> None:
        state = PlanningStore()
        holiday = AsyncMock()
        holiday.date = dt.date(2026, 10, 3)
        with (
            patch(f"{_STATE}.get_asyncdb_session", _mock_session_ctx(AsyncMock())),
            patch(
                f"{_STATE}.public_holiday_repo.find_by_date_range",
                AsyncMock(return_value=[holiday]),
            ),
        ):
            assert await state._fetch_holidays(2) == {holiday.date}

    @pytest.mark.asyncio
    async def test_load_and_reload(self) -> None:
        state = PlanningStore()
        with (
            patch.object(PlanningStore, "_load_entities", AsyncMock()),
            patch.object(PlanningStore, "_populate", AsyncMock()) as populate,
        ):
            await _drain(state.load())
            await state.reload_with_time_range("12 Monate")
        assert state.is_loading is False
        assert [c.args[0] for c in populate.await_args_list] == [13, 52]


class TestSaveGridPaths:
    @pytest.mark.asyncio
    async def test_no_changes(self) -> None:
        state = _store()
        assert len(await _drain(state.save_grid())) == 1

    @pytest.mark.asyncio
    async def test_unresolvable_rows_are_skipped(self) -> None:
        state = _store()
        state.dirty_keys = ["bad-key", "emp-9|A|2026_01_05", "emp-1|A|not_a_date"]
        await _drain(state.save_grid())
        assert state.is_saving is False
        assert state.dirty_keys  # nothing saved, nothing cleared

    @pytest.mark.asyncio
    async def test_db_error_keeps_dirty(self) -> None:
        state = _store()
        key = _key(state, "emp-1", "A", 1)
        state.apply_cell_changes([{"key": key, "value": 2}])
        with (
            patch(f"{_STATE}.get_asyncdb_session", _mock_session_ctx(AsyncMock())),
            patch(
                f"{_STATE}.capacity_allocation_repo.batch_upsert",
                AsyncMock(side_effect=RuntimeError("boom")),
            ),
        ):
            await _drain(state.save_grid())
        assert state.dirty_keys == [key]
        assert state.is_saving is False


class TestDiscardChanges:
    def test_restores_saved_values(self) -> None:
        state = _store()
        state.apply_cell_changes(
            [
                {"key": _key(state, "emp-1", "A", 0), "value": 3},
                {"key": _key(state, "emp-1", "A", 1), "value": 2},
            ]
        )
        state.hidden_edits = {"emp-1|A|2020_01_06": 1.0}
        revision = state.grid_revision

        state.discard_changes()

        assert state.cells == state.saved_cells
        assert state.dirty_keys == []
        assert state.hidden_edits == {}
        assert state.has_dirty is False
        assert state.grid_revision == revision + 1

    def test_ignored_while_saving(self) -> None:
        state = _store()
        key = _key(state, "emp-1", "A", 1)
        state.apply_cell_changes([{"key": key, "value": 2}])
        state.is_saving = True

        state.discard_changes()

        assert state.dirty_keys == [key]


class TestRemoveProject:
    @pytest.mark.asyncio
    async def test_unknown_employee(self) -> None:
        state = _store()
        events = await _drain(state.remove_project_from_employee_grid("emp-9", 1))
        assert len(events) == 1

    @pytest.mark.asyncio
    async def test_removes_capacity_and_allocations(self) -> None:
        state = _store()
        with (
            patch(f"{_STATE}.get_asyncdb_session", _mock_session_ctx(AsyncMock())),
            patch(
                f"{_STATE}.capacity_repo.delete_by_project_and_employee", AsyncMock()
            ) as cap_delete,
            patch(
                f"{_STATE}.capacity_allocation_repo.delete_by_project_and_employee",
                AsyncMock(),
            ) as alloc_delete,
        ):
            events = await _drain(state.remove_project_from_employee_grid("emp-1", 1))
        cap_delete.assert_awaited_once()
        alloc_delete.assert_awaited_once()
        assert len(events) == 2

    @pytest.mark.asyncio
    async def test_db_error_is_reported(self) -> None:
        state = _store()
        with (
            patch(f"{_STATE}.get_asyncdb_session", _mock_session_ctx(AsyncMock())),
            patch(
                f"{_STATE}.capacity_repo.delete_by_project_and_employee",
                AsyncMock(side_effect=RuntimeError("boom")),
            ),
        ):
            events = await _drain(state.remove_project_from_employee_grid("emp-1", 1))
        assert len(events) == 1


@contextmanager
def _stored_settings() -> Iterator[list[ViewSettings]]:
    """Collect the settings handlers write to the browser."""
    stored: list[ViewSettings] = []

    def _record(settings: ViewSettings) -> str:
        stored.append(settings)
        return ""

    with patch(f"{_STATE}.view_settings_script", side_effect=_record):
        yield stored


class TestBrowserStoredToolbar:
    """Toolbar toggles are stored in the browser and restored by `load`."""

    def test_toggles_store_all_settings(self) -> None:
        state = _store()
        state.current_employee_id = 9
        with _stored_settings() as stored:
            state.toggle_grid_density()
            state.toggle_project_scope()
            state.toggle_employee_scope()
            state.toggle_all_sections()
        assert stored[-1] == ViewSettings(
            compact=True, collapsed=True, project_scope=True, employee_scope=True
        )
        assert len(stored) == 4

    def test_refused_scope_stores_nothing(self) -> None:
        state = _store()
        with _stored_settings() as stored:
            state.toggle_project_scope()
        assert stored == []

    def test_single_sections_store_only_a_changed_collapse(self) -> None:
        state = _store()
        with _stored_settings() as stored:
            state.toggle_all_sections()
            state.toggle_employee("emp-1")
            assert state.toggle_project("proj-1") is None
            state.toggle_project("proj-1")
            state.toggle_employee("emp-1")
        assert [s.collapsed for s in stored] == [True, False, True]

    @pytest.mark.asyncio
    async def test_load_reads_the_browser_settings(self) -> None:
        state = PlanningStore()
        with (
            patch.object(PlanningStore, "_load_entities", AsyncMock()),
            patch.object(PlanningStore, "_populate", AsyncMock()),
        ):
            events = await _drain(state.load())
        assert "alloq_planning_view" in str(events[-1])
        assert "apply_view_settings" in str(events[-1])

    def test_apply_restores_settings(self) -> None:
        state = _store()
        state.current_employee_id = 9
        raw = json.dumps(
            {
                "compact": True,
                "collapsed": True,
                "project_scope": True,
                "employee_scope": True,
            }
        )
        assert state.apply_view_settings(raw) is None
        assert state.grid_density == "kompakt"
        assert state.all_sections_collapsed is True
        assert (state.project_scope, state.employee_scope) == (True, True)

    def test_apply_keeps_scopes_off_without_employee(self) -> None:
        state = _store()
        state.apply_view_settings(json.dumps({"project_scope": True}))
        assert state.project_scope is False

    def test_apply_after_cleared_filters_stores_scopes_off(self) -> None:
        state = _store()
        state.current_employee_id = 9
        state.open_project(1)
        raw = json.dumps({"compact": True, "project_scope": True})
        with _stored_settings() as stored:
            state.apply_view_settings(raw)
        assert state.project_scope is False
        assert stored == [ViewSettings(compact=True)]
        assert state.apply_view_settings(raw) is None
        assert state.project_scope is True

    @pytest.mark.asyncio
    async def test_populate_collapses_all_when_stored(self) -> None:
        state = PlanningStore()
        state.apply_view_settings(json.dumps({"collapsed": True}))
        state.available_employees = [Employee(id=1)]
        state.available_projects = [Project(id=1)]
        with (
            patch.object(
                PlanningStore, "_fetch_holidays", AsyncMock(return_value=set())
            ),
            patch.object(
                PlanningStore, "_fetch_data", AsyncMock(return_value=([], []))
            ),
        ):
            await state._populate(2)
        assert state.all_sections_collapsed is True
