"""Shared pytest setup for every alloq test package."""

from collections.abc import Iterator
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest


@pytest.fixture(autouse=True)
def _appkit_guard_uses_faked_login() -> Iterator[None]:
    """Answer appkit's session check with the user the test fakes.

    appkit-user checks every guarded call against the session table. State tests
    fake ``LoginState.authenticated_user`` instead, so that fake user stands in
    for the session lookup; the admin and approval checks stay appkit's own.
    Imported here because appkit-user reads its configuration on import.
    """
    from appkit_user.authentication import decorators  # noqa: PLC0415
    from appkit_user.authentication.session_validation import (  # noqa: PLC0415
        SessionStatus,
        SessionValidationResult,
    )
    from appkit_user.authentication.states import LoginState  # noqa: PLC0415

    appkit_denial = decorators._denial  # noqa: SLF001

    async def denial(state: Any, handler_name: str, *, admin: bool) -> Any:
        login = await state.get_state(LoginState)
        user = await login.authenticated_user
        if user is None:
            return True, await login.redir()
        valid = SessionValidationResult(SessionStatus.VALID, user=user)
        with patch.object(
            decorators._VALIDATOR,  # noqa: SLF001
            "validate",
            AsyncMock(return_value=valid),
        ):
            return await appkit_denial(state, handler_name, admin=admin)

    with patch.object(decorators, "_denial", denial):
        yield
