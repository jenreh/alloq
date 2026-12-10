"""Shared pytest setup for every alloq test package."""

from collections.abc import Iterator
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest


@pytest.fixture(autouse=True)
def _session_check_uses_faked_login() -> Iterator[None]:
    """Answer the guards' session check with the user the test fakes.

    appkit's and alloq's guards check every call against the session table.
    State tests fake ``LoginState.authenticated_user`` instead, so that fake
    user stands in for the session lookup; the rest of the guards stays real.
    Tests of the lookup itself patch ``_VALIDATOR`` and restore ``_validate``.
    Imported here because appkit-user reads its configuration on import.
    """
    from alloq_commons import access  # noqa: PLC0415

    from appkit_user.authentication import decorators  # noqa: PLC0415
    from appkit_user.authentication.session_validation import (  # noqa: PLC0415
        SessionStatus,
        SessionValidationResult,
    )
    from appkit_user.authentication.states import LoginState  # noqa: PLC0415

    async def faked_result(login: Any) -> SessionValidationResult:
        user = await login.authenticated_user
        if user is None:
            return SessionValidationResult(SessionStatus.ABSENT)
        return SessionValidationResult(SessionStatus.VALID, user=user)

    appkit_denial = decorators._denial  # noqa: SLF001

    async def appkit_denial_for_fake(
        state: Any, handler_name: str, *, admin: bool
    ) -> Any:
        login = await state.get_state(LoginState)
        result = await faked_result(login)
        if result.user is None:
            return True, await login.redir()
        with patch.object(
            decorators._VALIDATOR,  # noqa: SLF001
            "validate",
            AsyncMock(return_value=result),
        ):
            return await appkit_denial(state, handler_name, admin=admin)

    with (
        patch.object(decorators, "_denial", appkit_denial_for_fake),
        patch.object(access, "_validate", faked_result),
    ):
        yield
