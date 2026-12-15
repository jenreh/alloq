"""Access levels of the alloq roles.

Roles add up, and only roles grant access: the admin switch opens just the
administration (``@requires_admin``). The employee role reads projects and
planning; the project manager role edits them and opens dashboard and team, so
a project manager needs the employee role on top. Every signed-in user may
read the offers; only the offer editor role may change them. The offer
configuration (templates, chapter blocks, prompts) is the one exception to
"only roles": admins and the offer admin role both manage it.
"""

import inspect
import logging
from collections.abc import Callable
from functools import wraps
from typing import Any, Final

import reflex as rx

import appkit_mantine as mn
from alloq_commons.roles import (
    EMPLOYEE_ROLE,
    OFFER_ADMIN_ROLE,
    OFFER_EDITOR_ROLE,
    PROJECT_MANAGER_ROLE,
)
from appkit_commons.roles import Role
from appkit_user.authentication.backend.models import User
from appkit_user.authentication.components.components import requires_role
from appkit_user.authentication.session_validation import (
    LOGIN_ROUTE,
    SessionStatus,
    SessionValidationResult,
    SessionValidator,
    is_pending_approval,
    welcome_route,
)
from appkit_user.authentication.states import LoginState, UserSession

logger = logging.getLogger(__name__)

_NOT_AUTHORIZED_MSG: Final = "Sie haben keine Berechtigung für diese Aktion."
_CHECK_FAILED_MSG: Final = (
    "Ihre Anmeldung konnte nicht geprüft werden. Bitte versuchen Sie es erneut."
)

_VALIDATOR: Final = SessionValidator()

ACCESS_LEVEL_ATTR: Final = "alloq_access_level"
"""Attribute naming the guard (``viewer``/``editor``) of a decorated handler."""

CAN_EDIT: Final = UserSession.user.roles.contains(PROJECT_MANAGER_ROLE.name)
"""Frontend Var: the signed-in user may edit the planning pages."""

CAN_MANAGE_OFFERS: Final = UserSession.user.is_admin | UserSession.user.roles.contains(
    OFFER_ADMIN_ROLE.name
)
"""Frontend Var: the signed-in user may manage the offer configuration."""

SEES_OFFER_ADMIN_MENU: Final = UserSession.user.is_admin & (
    UserSession.user.roles.contains(OFFER_ADMIN_ROLE.name)
)
"""Frontend Var: the sidebar lists the offer configuration (admin and offer admin)."""


def has_role(user: User, role: Role) -> bool:
    """Whether ``user`` holds ``role``; the admin switch does not count."""
    return role.name in user.roles


def can_manage_offers(user: User) -> bool:
    """Whether ``user`` may manage templates, chapter blocks and prompts."""
    return user.is_admin or has_role(user, OFFER_ADMIN_ROLE)


NO_ACCESS_MSG: Final = (
    "Sie haben nicht die notwendigen Berechtigungen, um auf diese Seite zuzugreifen."
)


def no_access() -> rx.Component:
    """Page content for signed-in users without read access."""
    return mn.center(
        mn.stack(
            mn.text(NO_ACCESS_MSG, fz="15px", fw=500),
            rx.link("Zu den Angeboten", href="/offers"),
            align="center",
            gap=8,
        ),
        h="60vh",
        px=24,
    )


def viewer_only(*children: Any, fallback: rx.Component | None = None) -> rx.Component:
    """Render ``children`` for the employee role (reading)."""
    return requires_role(*children, role=EMPLOYEE_ROLE.name, fallback=fallback)


def editor_only(*children: Any, fallback: rx.Component | None = None) -> rx.Component:
    """Render ``children`` for the project manager role (edit controls)."""
    return requires_role(*children, role=PROJECT_MANAGER_ROLE.name, fallback=fallback)


def offer_admin_only(
    *children: Any, fallback: rx.Component | None = None
) -> rx.Component:
    """Render ``children`` for admins and the offer admin role."""
    return rx.cond(CAN_MANAGE_OFFERS, rx.fragment(*children), fallback)


def offer_admin_menu_only(
    *children: Any, fallback: rx.Component | None = None
) -> rx.Component:
    """Render ``children`` for admins who also hold the offer admin role."""
    return rx.cond(SEES_OFFER_ADMIN_MENU, rx.fragment(*children), fallback)


def _holds(role: Role) -> Callable[[User], bool]:
    return lambda user: has_role(user, role)


async def _validate(login_state: LoginState) -> SessionValidationResult:
    """Look the caller's session up; a valid one refreshes the cached user."""
    token = login_state.session_cookie or login_state.auth_token
    result = await _VALIDATOR.validate(token, login_state.user_id)
    login_state._cache_session(result)  # noqa: SLF001 - appkit's helper, ignores invalid results
    return result


async def session_user(state: Any) -> tuple[LoginState, SessionValidationResult]:
    """Check the caller's session against the database, never the cached user.

    A deleted or expired session, a deactivated user and changed roles take
    effect at once. In a background handler call it inside ``async with self``.
    """
    login_state = await state.get_state(LoginState)
    return login_state, await _validate(login_state)


def _guard[F: Callable[..., Any]](
    func: F,
    allowed: Callable[[User], bool],
    level: str,
    *,
    redirect_denied: bool = False,
) -> F:
    """Wrap event handler ``func`` so only ``allowed`` users run it.

    Checks the session in the database like appkit's ``requires_admin``: a
    failing check is refused, a dead session is redirected by ``redir``, a user
    awaiting approval goes to the welcome page, and everyone else without the
    right gets a permission error or a login redirect for a protected page.
    """

    async def _check(self: Any) -> tuple[bool, Any]:
        """``(allowed, event)``; ``event`` answers a denied call."""
        login_state, result = await session_user(self)
        if result.status is SessionStatus.ERROR:
            logger.warning("Session check failed, refusing '%s'", func.__name__)
            return False, (
                rx.redirect(LOGIN_ROUTE)
                if redirect_denied
                else rx.toast.error(_CHECK_FAILED_MSG, position="top-right")
            )
        user = result.user
        if not result.is_valid or user is None:
            logger.debug("No valid session for '%s', redirecting.", func.__name__)
            return False, await login_state.redir()
        if is_pending_approval(user):
            logger.debug("User awaits approval, redirecting to welcome page.")
            return False, rx.redirect(welcome_route())
        if not allowed(user):
            logger.warning(
                "User user_id=%s denied %s action '%s'",
                user.user_id,
                level,
                func.__name__,
            )
            return False, (
                rx.redirect(LOGIN_ROUTE)
                if redirect_denied
                else rx.toast.error(_NOT_AUTHORIZED_MSG, position="top-right")
            )
        return True, None

    @wraps(func)
    async def async_gen_wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
        ok, event = await _check(self)
        if not ok:
            yield event
            return
        async for item in func(self, *args, **kwargs):
            yield item

    @wraps(func)
    async def async_wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
        ok, event = await _check(self)
        if not ok:
            return event
        return await func(self, *args, **kwargs)

    wrapper = async_gen_wrapper if inspect.isasyncgenfunction(func) else async_wrapper
    setattr(wrapper, ACCESS_LEVEL_ATTR, level)
    return wrapper  # type: ignore[return-value]


def requires_viewer[F: Callable[..., Any]](func: F) -> F:
    """Allow a read-only event for the employee role."""
    return _guard(func, _holds(EMPLOYEE_ROLE), "viewer")


def requires_viewer_page[F: Callable[..., Any]](func: F) -> F:
    """Guard a page load and redirect users without access."""
    return _guard(func, _holds(EMPLOYEE_ROLE), "viewer", redirect_denied=True)


def requires_editor[F: Callable[..., Any]](func: F) -> F:
    """Allow a reading or writing event for the project manager role."""
    return _guard(func, _holds(PROJECT_MANAGER_ROLE), "editor")


def requires_offer_editor[F: Callable[..., Any]](func: F) -> F:
    """Allow an offer event for the offer editor role."""
    return _guard(func, _holds(OFFER_EDITOR_ROLE), "offer_editor")


def requires_offer_admin[F: Callable[..., Any]](func: F) -> F:
    """Allow an offer configuration event for admins and the offer admin role."""
    return _guard(func, can_manage_offers, "offer_admin")
