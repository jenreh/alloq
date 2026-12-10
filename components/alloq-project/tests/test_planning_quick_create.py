"""Tests for inline quick-create of projects in the planning grid."""

import datetime as dt
from collections.abc import Iterator
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from alloq_commons.models.project import Project
from alloq_commons.roles import EMPLOYEE_ROLE, PROJECT_MANAGER_ROLE
from alloq_commons.services.quick_project import (
    NEW_PROJECT_VALUE,
    QuickProjectError,
    grouped_project_options,
)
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


def _mock_session_ctx(session: AsyncMock):
    """Create an async context manager mock for get_asyncdb_session."""

    @asynccontextmanager
    async def _ctx():
        yield session

    return _ctx


def _new_project() -> Project:
    start = dt.date(2026, 9, 14)
    return Project(
        id=7,
        code="NEU",
        name_de="Neue Plattform",
        start_date=start,
        end_date=start + dt.timedelta(days=90),
    )


def _state_with_open_modal() -> PlanningStore:
    state = PlanningStore()
    state.add_project_emp_id = "emp-1"
    state.employee_meta = [
        {"id": "emp-1", "real_id": 1, "project_ids": ["proj-1"], "role_ids": [3]}
    ]
    state.project_meta = [{"id": "proj-1", "real_id": 1, "code": "ALT"}]
    state.available_projects = [Project(id=1, code="ALT", name_de="Altes Projekt")]
    return state


async def _drain(handler: Any) -> list[Any]:
    return [event async for event in handler]


class TestQuickCreateOptions:
    """Tests for the option list backing the project select."""

    def test_options_lead_with_create_entry(self) -> None:
        state = _state_with_open_modal()

        state._rebuild_add_project_options()

        assert state.add_project_options[0]["value"] == NEW_PROJECT_VALUE

    def test_options_exclude_already_assigned_projects(self) -> None:
        state = _state_with_open_modal()

        state._rebuild_add_project_options()

        assert [o.get("value") for o in state.add_project_options] == [
            NEW_PROJECT_VALUE
        ]

    def test_quick_create_active_tracks_selection(self) -> None:
        state = PlanningStore()
        assert state.quick_create_active is False

        state.set_add_project_selected(NEW_PROJECT_VALUE)

        assert state.quick_create_active is True


class TestQuickCreateProject:
    """Tests for the quick_create_project event handler."""

    @pytest.mark.asyncio
    async def test_selects_created_project(self) -> None:
        state = _state_with_open_modal()
        state.set_add_project_selected(NEW_PROJECT_VALUE)
        state.quick_project_name = "Neue Plattform"
        state.quick_project_code = "NEU"
        project = _new_project()

        with (
            patch(
                "alloq_project.states.planning_grid_state.get_asyncdb_session",
                _mock_session_ctx(AsyncMock()),
            ),
            patch(
                "alloq_project.states.planning_grid_state.create_quick_project",
                AsyncMock(return_value=project),
            ),
        ):
            await _drain(state.quick_create_project())

        assert state.add_project_selected == "7"
        assert state.quick_create_active is False
        assert project in state.available_projects
        assert project in state.all_projects
        assert state.quick_project_name == ""
        assert state.quick_project_code == ""
        assert state.is_quick_creating is False

    @pytest.mark.asyncio
    async def test_created_project_is_selectable(self) -> None:
        state = _state_with_open_modal()
        state.quick_project_name = "Neue Plattform"
        state.quick_project_code = "NEU"

        with (
            patch(
                "alloq_project.states.planning_grid_state.get_asyncdb_session",
                _mock_session_ctx(AsyncMock()),
            ),
            patch(
                "alloq_project.states.planning_grid_state.create_quick_project",
                AsyncMock(return_value=_new_project()),
            ),
        ):
            await _drain(state.quick_create_project())

        labels = {
            item["value"]: item["label"]
            for group in state.add_project_options[1:]
            for item in group["items"]
        }
        assert labels["7"] == "NEU - Neue Plattform"

    @pytest.mark.asyncio
    async def test_keeps_input_when_rejected(self) -> None:
        state = _state_with_open_modal()
        state.set_add_project_selected(NEW_PROJECT_VALUE)
        state.quick_project_name = "Neue Plattform"
        state.quick_project_code = "ZU-LANG"

        with (
            patch(
                "alloq_project.states.planning_grid_state.get_asyncdb_session",
                _mock_session_ctx(AsyncMock()),
            ),
            patch(
                "alloq_project.states.planning_grid_state.create_quick_project",
                AsyncMock(side_effect=QuickProjectError("Kürzel zu lang.")),
            ),
        ):
            await _drain(state.quick_create_project())

        assert state.quick_create_active is True
        assert state.quick_project_name == "Neue Plattform"
        assert state.quick_project_code == "ZU-LANG"
        assert state.is_quick_creating is False
        assert state.available_projects == [
            Project(id=1, code="ALT", name_de="Altes Projekt")
        ]


class TestAssignWithPendingQuickCreate:
    """Tests that an un-created project cannot be assigned."""

    @pytest.mark.asyncio
    async def test_rejects_uncreated_project(self) -> None:
        state = _state_with_open_modal()
        state.set_add_project_selected(NEW_PROJECT_VALUE)
        session = AsyncMock()

        with patch(
            "alloq_project.states.planning_grid_state.get_asyncdb_session",
            _mock_session_ctx(session),
        ):
            await _drain(state.add_project_to_employee_grid({"role_id": "3"}))

        session.commit.assert_not_called()
        assert state.add_project_emp_id == "emp-1"

    @pytest.mark.asyncio
    async def test_rejects_empty_selection(self) -> None:
        state = _state_with_open_modal()
        session = AsyncMock()

        with patch(
            "alloq_project.states.planning_grid_state.get_asyncdb_session",
            _mock_session_ctx(session),
        ):
            await _drain(state.add_project_to_employee_grid({"role_id": "3"}))

        session.commit.assert_not_called()


class TestGroupedProjectOptions:
    """Projects are grouped by state, completed last."""

    def test_groups_ordered_with_completed_last(self) -> None:
        projects = [
            Project(id=1, code="A", name_de="Done", state="Abgeschlossen"),
            Project(id=2, code="B", name_de="Plan", state="Geplant"),
            Project(id=3, code="C", name_de="Run", state="Aktiv"),
            Project(id=4, code="D", name_de="Risk", state="Risiko"),
        ]

        options = grouped_project_options(projects)

        assert [o.get("group") for o in options[1:]] == [
            "Aktiv",
            "Geplant",
            "Abgeschlossen",
        ]
        assert [i["value"] for i in options[1]["items"]] == ["3", "4"]
