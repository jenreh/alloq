"""Tests for project Reflex state helpers."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from alloq_commons.models.employee import Employee
from alloq_commons.models.project import Project, ProjectStatus, Risk
from alloq_commons.roles import EMPLOYEE_ROLE, PROJECT_MANAGER_ROLE
from alloq_project.states.project_state import (
    _EMPLOYEE_PAGE_SIZE,
    ProjectState,
    ProjectValidationState,
    _parse_localized_int,
)
from sqlalchemy.exc import IntegrityError

# Allowed fakes hold the roles; the admin switch grants no planning access.
_PLANNER_ROLES = [PROJECT_MANAGER_ROLE.name, EMPLOYEE_ROLE.name]


class TestProjectState:
    """Tests for ProjectState computed behavior."""

    def test_initial_state(self) -> None:
        state = ProjectState()
        assert state.projects == []
        assert state.selected_project is None
        assert state.add_modal_open is False
        assert state.status_filter == "all"

    def test_filtered_projects_by_search(self) -> None:
        state = ProjectState()
        state.projects = [
            Project(code="CRM", customer="Acme GmbH", name_de="CRM"),
            Project(code="VISION", customer="Muster AG", name_de="Computer Vision"),
        ]
        state.search_filter = "vision"

        result = state.filtered_projects

        assert len(result) == 1
        assert result[0].code == "VISION"

    def test_filtered_projects_by_customer_search(self) -> None:
        state = ProjectState()
        state.projects = [
            Project(code="CRM", customer="Acme GmbH", name_de="CRM"),
            Project(code="VISION", customer="Muster AG", name_de="Computer Vision"),
        ]
        state.search_filter = "acme"

        result = state.filtered_projects

        assert len(result) == 1
        assert result[0].code == "CRM"

    def test_filtered_projects_by_state(self) -> None:
        state = ProjectState()
        state.projects = [
            Project(code="SAFE", customer="Muster AG", state="Geplant"),
            Project(code="RISK", customer="Acme GmbH", state="Risiko"),
        ]
        state.status_filter = "Risiko"

        result = state.filtered_projects

        assert len(result) == 1
        assert result[0].code == "RISK"

    def test_view_mode_defaults_to_list(self) -> None:
        state = ProjectState()
        assert state.view_mode == "table"

    def test_set_view_mode_accepts_known_modes(self) -> None:
        state = ProjectState()
        state.set_view_mode("table")
        assert state.view_mode == "table"
        state.set_view_mode("grid")
        assert state.view_mode == "grid"

    def test_set_view_mode_ignores_unknown_mode(self) -> None:
        state = ProjectState()
        state.set_view_mode("table")
        state.set_view_mode("kanban")
        assert state.view_mode == "table"

    def test_sort_defaults(self) -> None:
        state = ProjectState()
        assert state.sort_column == "name"
        assert state.sort_desc is False

    def test_toggle_sort_same_column_flips_direction(self) -> None:
        state = ProjectState()
        state.toggle_sort("name")
        assert state.sort_column == "name"
        assert state.sort_desc is True
        state.toggle_sort("name")
        assert state.sort_desc is False

    def test_toggle_sort_new_column_resets_ascending(self) -> None:
        state = ProjectState()
        state.toggle_sort("name")
        state.toggle_sort("budget")
        assert state.sort_column == "budget"
        assert state.sort_desc is False

    def test_toggle_sort_ignores_unknown_column(self) -> None:
        state = ProjectState()
        state.toggle_sort("bogus")
        assert state.sort_column == "name"
        assert state.sort_desc is False

    def test_my_and_other_projects_follow_sort_order(self) -> None:
        state = ProjectState()
        state.current_employee_id = 7
        state.projects = [
            Project(code="M1", name_de="Mine A", budget=100, owner_ids=[7]),
            Project(code="O1", name_de="Other A", budget=300),
            Project(code="M2", name_de="Mine B", budget=200, owner_ids=[7]),
            Project(code="O2", name_de="Other B", budget=50),
        ]
        state.toggle_sort("budget")
        state.toggle_sort("budget")

        assert [p.code for p in state.my_projects] == ["M2", "M1"]
        assert [p.code for p in state.other_projects] == ["O1", "O2"]


class TestProjectValidationState:
    """Tests for project validation state."""

    def test_initialize_defaults(self) -> None:
        state = ProjectValidationState()

        assert state.code == ""
        assert state.color == "#F7C948"
        assert state.budget == 0
        assert state.has_errors() is False

    def test_valid_form(self) -> None:
        state = ProjectValidationState()
        state.code = "ML-OPS"
        state.customer = "Muster AG"
        state.name_de = "ML-Ops Plattform"
        state.start_date = date(2026, 6, 1).isoformat()
        state.end_date = date(2026, 12, 31).isoformat()
        state.budget = 300000

        assert state.is_form_valid is True

    def test_invalid_date_range(self) -> None:
        state = ProjectValidationState()
        state.start_date = date(2026, 12, 31).isoformat()
        state.end_date = date(2026, 6, 1).isoformat()
        state.validate_dates()

        assert state.date_error == "Ende darf nicht vor Start liegen."


# ---------------------------------------------------------------------------
# Event handler tests (authorization, persistence, error handling)
# ---------------------------------------------------------------------------

MODULE = "alloq_project.states.project_state"
LIST_MODULE = "alloq_project.states.project_list_state"


class _FakeLogin:
    """Stand-in for LoginState as seen by the auth decorators."""

    def __init__(self, user: Any) -> None:
        self._user = user

    @property
    async def authenticated_user(self) -> Any:
        return self._user

    @property
    async def is_authenticated(self) -> bool:
        return self._user is not None

    async def redir(self) -> None:
        return None


def _login_as(
    state: Any, *, is_admin: bool = True, roles: list[str] | None = None
) -> None:
    """Route the state's get_state(LoginState) to a fake (non-)admin user."""
    login = _FakeLogin(
        SimpleNamespace(
            user_id=1,
            is_admin=is_admin,
            roles=[*(roles or []), *(_PLANNER_ROLES if is_admin else [])],
            is_verified=True,
        )
    )

    async def _get_state(_cls: type) -> Any:
        return login

    object.__setattr__(state, "get_state", AsyncMock(side_effect=_get_state))


def _mock_session_ctx(session: AsyncMock) -> Any:
    @asynccontextmanager
    async def _ctx() -> AsyncIterator[AsyncMock]:
        yield session

    return _ctx


async def _drain(handler: Any) -> list[Any]:
    return [event async for event in handler]


def _has_text(events: list[Any], text: str) -> bool:
    return any(text in repr(event) for event in events)


def _drawer_state() -> ProjectState:
    state = ProjectState()
    project = Project(id=1, code="P1", name_de="P1", budget=1000)
    state.selected_project = project
    state.projects = [project]
    state.statuses = [
        ProjectStatus(id=10, project_id=1, status_date="2026-01-05", progress=20)
    ]
    state.risks = [Risk(id=3, project_id=1, name="R", probability=2, impact=2)]
    return state


class TestParseLocalizedInt:
    """Tests for German-formatted number parsing."""

    def test_numbers_are_not_treated_as_formatted_strings(self) -> None:
        assert _parse_localized_int(12.4) == 12
        assert _parse_localized_int(12.5) == 13
        assert _parse_localized_int(30000.0) == 30000
        assert _parse_localized_int(30000) == 30000

    def test_german_formatted_strings(self) -> None:
        assert _parse_localized_int("30.000") == 30000
        assert _parse_localized_int("") == 0

    def test_decimals_round_half_up(self) -> None:
        assert _parse_localized_int("1123,12") == 1123
        assert _parse_localized_int("1.234,56") == 1235
        assert _parse_localized_int("2,5") == 3
        assert _parse_localized_int("1.122,49") == 1122

    def test_invalid_string_raises_value_error(self) -> None:
        with pytest.raises(ValueError, match="abc"):
            _parse_localized_int("abc")


class TestProjectStateAuthorization:
    """Mutating/reading handlers must be admin-only server-side."""

    @pytest.mark.asyncio
    async def test_non_admin_cannot_delete_project(self) -> None:
        state = _drawer_state()
        _login_as(state, is_admin=False)

        with patch(f"{MODULE}.project_repo") as repo:
            repo.delete_by_id = AsyncMock(return_value=True)
            events = await _drain(state.delete_project(1))

        repo.delete_by_id.assert_not_awaited()
        assert _has_text(events, "Berechtigung")
        assert len(state.projects) == 1

    @pytest.mark.asyncio
    async def test_admin_can_delete_project(self) -> None:
        state = _drawer_state()
        _login_as(state)

        with (
            patch(f"{MODULE}.get_asyncdb_session", _mock_session_ctx(AsyncMock())),
            patch(f"{MODULE}.project_repo") as repo,
        ):
            repo.delete_by_id = AsyncMock(return_value=True)
            await _drain(state.delete_project(1))

        repo.delete_by_id.assert_awaited_once()
        assert state.projects == []

    @pytest.mark.asyncio
    async def test_non_admin_cannot_load_projects(self) -> None:
        state = ProjectState()
        _login_as(state, is_admin=False)

        with patch(f"{MODULE}.project_repo") as repo:
            repo.find_all_with_stats = AsyncMock(return_value=[])
            await _drain(state.load_projects())

        repo.find_all_with_stats.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_employee_can_load_but_not_delete_projects(self) -> None:
        state = ProjectState()
        _login_as(state, is_admin=False, roles=[EMPLOYEE_ROLE.name])

        with (
            patch.object(ProjectState, "_load_projects", AsyncMock()) as load,
            patch.object(ProjectState, "_load_reference_data", AsyncMock()),
            patch(f"{MODULE}.project_repo") as repo,
        ):
            repo.delete_by_id = AsyncMock(return_value=True)
            await _drain(state.load_projects())
            await _drain(state.delete_project(1))

        load.assert_awaited_once()
        repo.delete_by_id.assert_not_awaited()


class TestProjectStateHandlers:
    """Behavior of project/status/risk handlers."""

    @pytest.mark.asyncio
    async def test_update_inspected_project_state_saves_immediately(self) -> None:
        state = _drawer_state()
        _login_as(state)
        entity = SimpleNamespace(state="Geplant")
        session = AsyncMock()

        with (
            patch(f"{LIST_MODULE}.get_asyncdb_session", _mock_session_ctx(session)),
            patch(f"{LIST_MODULE}.project_repo") as repo,
        ):
            repo.find_by_id = AsyncMock(return_value=entity)
            events = await _drain(state.update_inspected_project_state(1, "Aktiv"))

        repo.find_by_id.assert_awaited_once()
        session.commit.assert_awaited_once()
        assert entity.state == "Aktiv"
        assert state.projects[0].state == "Aktiv"
        assert _has_text(events, "Status gespeichert")

    @pytest.mark.asyncio
    async def test_update_inspected_project_state_rejects_unknown_value(self) -> None:
        state = _drawer_state()
        _login_as(state)

        with patch(f"{LIST_MODULE}.project_repo") as repo:
            repo.find_by_id = AsyncMock()
            events = await _drain(state.update_inspected_project_state(1, "Unbekannt"))

        repo.find_by_id.assert_not_awaited()
        assert state.projects[0].state == "Geplant"
        assert _has_text(events, "Ungültiger Projektstatus")

    @pytest.mark.asyncio
    async def test_non_admin_cannot_update_inspected_project_state(self) -> None:
        state = _drawer_state()
        _login_as(state, is_admin=False)

        with patch(f"{LIST_MODULE}.project_repo") as repo:
            repo.find_by_id = AsyncMock()
            events = await _drain(state.update_inspected_project_state(1, "Aktiv"))

        repo.find_by_id.assert_not_awaited()
        assert state.projects[0].state == "Geplant"
        assert _has_text(events, "Berechtigung")

    def test_editing_start_keeps_end_date(self) -> None:
        state = _drawer_state()
        state.projects[0] = state.projects[0].model_copy(
            update={"start_date": date(2026, 1, 7), "end_date": date(2026, 8, 31)}
        )

        state.set_inspected_date_draft(1, "start", "2025-01-01")

        assert state.date_draft_end == "2026-08-31"

    def test_start_after_end_moves_end_to_start(self) -> None:
        state = _drawer_state()
        state.projects[0] = state.projects[0].model_copy(
            update={"start_date": date(2026, 1, 7), "end_date": date(2026, 8, 31)}
        )

        state.set_inspected_date_draft(1, "start", "2026-09-15")

        assert state.date_draft_end == "2026-09-15"

    def test_today_button_sets_draft_to_today(self) -> None:
        state = _drawer_state()

        state.set_inspected_date_today(1, "start")

        assert state.date_draft_start == datetime.now(tz=UTC).date().isoformat()

    @pytest.mark.asyncio
    async def test_save_inspected_dates_saves_on_blur(self) -> None:
        state = _drawer_state()
        _login_as(state)
        entity = SimpleNamespace(start_date=None, end_date=None)
        session = AsyncMock()
        state.set_inspected_date_draft(1, "start", "2026-01-07")
        state.set_inspected_date_draft(1, "end", "2026-08-31")

        with (
            patch(f"{LIST_MODULE}.get_asyncdb_session", _mock_session_ctx(session)),
            patch(f"{LIST_MODULE}.project_repo") as repo,
        ):
            repo.find_by_id = AsyncMock(return_value=entity)
            events = await _drain(state.save_inspected_dates(1))

        session.commit.assert_awaited_once()
        assert entity.start_date == date(2026, 1, 7)
        assert state.projects[0].end_date == date(2026, 8, 31)
        assert _has_text(events, "Zeitraum gespeichert")

    @pytest.mark.asyncio
    async def test_save_inspected_dates_rejects_end_before_start(self) -> None:
        state = _drawer_state()
        _login_as(state)
        state.set_inspected_date_draft(1, "start", "2026-08-31")
        state.set_inspected_date_draft(1, "end", "2026-01-07")

        with patch(f"{LIST_MODULE}.project_repo") as repo:
            repo.find_by_id = AsyncMock()
            events = await _drain(state.save_inspected_dates(1))

        repo.find_by_id.assert_not_awaited()
        assert _has_text(events, "nicht vor dem Start")

    @pytest.mark.asyncio
    async def test_delete_status_of_other_project_is_ignored(self) -> None:
        state = _drawer_state()
        _login_as(state)

        with (
            patch(f"{MODULE}.get_asyncdb_session", _mock_session_ctx(AsyncMock())),
            patch(f"{MODULE}.status_repo") as repo,
        ):
            repo.delete_by_id = AsyncMock(return_value=True)
            await _drain(state.delete_project_status(999))

        repo.delete_by_id.assert_not_awaited()
        assert len(state.statuses) == 1

    @pytest.mark.asyncio
    async def test_delete_risk_of_other_project_is_ignored(self) -> None:
        state = _drawer_state()
        _login_as(state)

        with (
            patch(f"{MODULE}.get_asyncdb_session", _mock_session_ctx(AsyncMock())),
            patch(f"{MODULE}.risk_repo") as repo,
        ):
            repo.delete_by_id = AsyncMock(return_value=True)
            await _drain(state.delete_project_risk(999))

        repo.delete_by_id.assert_not_awaited()
        assert len(state.risks) == 1

    @pytest.mark.asyncio
    async def test_update_risk_clamps_scores(self) -> None:
        state = _drawer_state()
        _login_as(state)
        entity = SimpleNamespace(probability=2, impact=2)

        with (
            patch(f"{MODULE}.get_asyncdb_session", _mock_session_ctx(AsyncMock())),
            patch(f"{MODULE}.risk_repo") as repo,
        ):
            repo.find_by_id = AsyncMock(return_value=entity)
            await _drain(state.update_project_risk(3, "probability", "7"))
            await _drain(state.update_project_risk(3, "impact", "0"))

        assert (entity.probability, entity.impact) == (5, 1)
        assert (state.risks[0].probability, state.risks[0].impact) == (5, 1)

    @pytest.mark.asyncio
    async def test_add_status_with_stale_form_version_is_ignored(self) -> None:
        state = _drawer_state()
        state.status_date = "2026-02-01"
        state.status_form_version = 2
        _login_as(state)

        with patch(f"{MODULE}.status_repo") as repo:
            repo.create = AsyncMock()
            await _drain(state.add_project_status(1))

        repo.create.assert_not_awaited()
        assert len(state.statuses) == 1

    @pytest.mark.asyncio
    async def test_add_status_with_current_form_version_saves(self) -> None:
        state = _drawer_state()
        state.status_date = "2026-02-01"
        state.status_progress = 40
        state.status_form_version = 2
        _login_as(state)
        object.__setattr__(state, "_persist_ev_summary", AsyncMock())
        session = AsyncMock()
        session.refresh = AsyncMock(side_effect=lambda e: setattr(e, "id", 11))

        with (
            patch(f"{MODULE}.get_asyncdb_session", _mock_session_ctx(session)),
            patch(f"{MODULE}.status_repo") as repo,
        ):
            repo.create = AsyncMock()
            await _drain(state.add_project_status(2))

        repo.create.assert_awaited_once()
        assert [s.id for s in state.statuses] == [11, 10]
        assert state.status_form_version == 3

    @pytest.mark.asyncio
    async def test_select_project_db_error_resets_global_loading(self) -> None:
        state = ProjectState()
        _login_as(state)

        with (
            patch(f"{MODULE}.get_asyncdb_session", _mock_session_ctx(AsyncMock())),
            patch(f"{MODULE}.project_repo") as repo,
        ):
            repo.find_by_id = AsyncMock(side_effect=RuntimeError("db down"))
            events = await _drain(state.select_project(1))

        assert _has_text(events, "set_is_loading")
        assert not _has_text(events, "db down")
        assert state.detail_drawer_open is False

    @pytest.mark.asyncio
    async def test_duplicate_code_shows_friendly_error_without_sql(self) -> None:
        state = ProjectState()
        _login_as(state)
        session = AsyncMock()
        session.commit = AsyncMock(
            side_effect=IntegrityError(
                "INSERT INTO project (code) VALUES (?)", {"code": "P1"}, Exception()
            )
        )
        form = {
            "code": "P1",
            "customer": "C",
            "name_de": "N",
            "start_date": "2026-01-01",
            "end_date": "2026-12-31",
            "budget": "1.000",
        }

        with (
            patch(f"{MODULE}.get_asyncdb_session", _mock_session_ctx(session)),
            patch(f"{MODULE}.project_repo") as project_repo,
            patch(f"{MODULE}.status_repo") as status_repo,
        ):
            project_repo.create = AsyncMock()
            status_repo.create = AsyncMock()
            events = await _drain(state.create_project(form))

        assert _has_text(events, "Projekt-Code bereits vergeben")
        assert not _has_text(events, "INSERT")

    @pytest.mark.asyncio
    async def test_load_projects_ignores_search_filter(self) -> None:
        state = ProjectState()
        state.search_filter = "abc"

        with (
            patch(f"{MODULE}.get_asyncdb_session", _mock_session_ctx(AsyncMock())),
            patch(f"{MODULE}.project_repo") as repo,
        ):
            repo.find_all_with_stats = AsyncMock(return_value=[])
            await state._load_projects()

        assert repo.find_all_with_stats.await_args is not None
        assert repo.find_all_with_stats.await_args.kwargs.get("search") is None

    @pytest.mark.asyncio
    async def test_current_employee_matched_case_insensitively(self) -> None:
        state = ProjectState()
        state.current_user_email = "Jens@Example.de"
        employee = MagicMock(id=7, first_name="Jens", last_name="R")
        employee.hours_per_week = 40.0
        employee.to_dict.return_value = Employee(
            id=7, first_name="Jens", email="jens@example.de"
        ).model_dump()

        with (
            patch(f"{MODULE}.get_asyncdb_session", _mock_session_ctx(AsyncMock())),
            patch(f"{MODULE}.role_repo") as role_repo,
            patch(f"{MODULE}.employee_repo") as employee_repo,
        ):
            role_repo.find_all_paginated = AsyncMock(return_value=[])
            employee_repo.find_all_paginated = AsyncMock(return_value=[employee])
            await state._load_reference_data()

        assert state.current_employee_id == 7

    @pytest.mark.asyncio
    async def test_load_reference_data_pages_through_all_employees(self) -> None:
        state = _drawer_state()
        state.current_user_email = "jens@example.de"

        def _employee(emp_id: int, email: str) -> MagicMock:
            entity = MagicMock(id=emp_id, first_name="E", last_name=str(emp_id))
            entity.hours_per_week = 40.0
            entity.to_dict.return_value = Employee(
                id=emp_id, first_name="E", email=email
            ).model_dump()
            return entity

        first_page = [
            _employee(i, f"other{i}@example.de")
            for i in range(1, _EMPLOYEE_PAGE_SIZE + 1)
        ]
        second_page = [_employee(999, "jens@example.de")]

        with (
            patch(f"{MODULE}.get_asyncdb_session", _mock_session_ctx(AsyncMock())),
            patch(f"{MODULE}.role_repo") as role_repo,
            patch(f"{MODULE}.employee_repo") as employee_repo,
        ):
            role_repo.find_all_paginated = AsyncMock(return_value=[])
            employee_repo.find_all_paginated = AsyncMock(
                side_effect=[first_page, second_page]
            )
            await state._load_reference_data()

        assert state.current_employee_id == 999
        assert len(state.available_employees) == _EMPLOYEE_PAGE_SIZE + 1

    @pytest.mark.asyncio
    async def test_persist_ev_summary_refreshes_overview_project(self) -> None:
        state = _drawer_state()
        entity = MagicMock()
        entity.to_dict.return_value = {
            "id": 1,
            "code": "P1",
            "name_de": "P1",
            "budget": 1000,
            "current_progress": 60,
        }

        with (
            patch(f"{MODULE}.get_asyncdb_session", _mock_session_ctx(AsyncMock())),
            patch(f"{MODULE}.project_repo") as repo,
        ):
            repo.find_by_id = AsyncMock(return_value=entity)
            await state._persist_ev_summary()

        assert state.projects[0].current_progress == 60
        assert state.selected_project is not None
        assert state.selected_project.current_progress == 60

    @pytest.mark.asyncio
    async def test_load_projects_pages_past_repository_limit(self) -> None:
        state = ProjectState()

        def _entity(i: int) -> MagicMock:
            entity = MagicMock()
            entity.to_dict.return_value = {"id": i, "code": f"P{i}", "name_de": f"P{i}"}
            return entity

        pages = [[_entity(i) for i in range(200)], [_entity(200)]]

        with (
            patch(f"{MODULE}.get_asyncdb_session", _mock_session_ctx(AsyncMock())),
            patch(f"{MODULE}.project_repo") as repo,
        ):
            repo.find_all_with_stats = AsyncMock(side_effect=pages)
            await state._load_projects()

        assert len(state.projects) == 201

    def test_invalid_form_color_falls_back_to_default(self) -> None:
        state = ProjectState()
        form = {
            "code": "P1",
            "customer": "C",
            "name_de": "N",
            "start_date": "2026-01-01",
            "end_date": "2026-12-31",
            "color": "red;x",
        }

        assert state._project_create_from_form(form).color == "#F7C948"
        form["color"] = "#5B7FA3"
        assert state._project_create_from_form(form).color == "#5B7FA3"

    def test_form_internal_switch_maps_to_flag(self) -> None:
        state = ProjectState()
        form = {
            "code": "P1",
            "name_de": "N",
            "start_date": "2026-01-01",
            "end_date": "2026-12-31",
        }

        assert state._project_create_from_form(form).is_internal is False
        form["is_internal"] = "on"
        assert state._project_create_from_form(form).is_internal is True

    def test_form_booking_number_is_trimmed(self) -> None:
        state = ProjectState()
        form = {
            "code": "P1",
            "name_de": "N",
            "start_date": "2026-01-01",
            "end_date": "2026-12-31",
        }

        assert state._project_create_from_form(form).booking_number == ""
        form["booking_number"] = "  4711-0815 "
        assert state._project_create_from_form(form).booking_number == "4711-0815"
