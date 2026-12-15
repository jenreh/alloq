"""Login page.

Soft mesh background, app icon and name, below a small card with email and
password and the single sign-on buttons. The sign-in itself is appkit's
`LoginState`.
"""

from collections.abc import Callable
from typing import Final, cast

import reflex as rx
from alloq_commons import theme

import appkit_mantine as mn
from appkit_user.authentication.components.login import _icon_src, oauth_button
from appkit_user.authentication.states import LOGIN_ROUTE, LoginState
from appkit_user.configuration import OAuthProvider

from app.configuration import configure

ICON_PX: Final = 72
CARD_WIDTH: Final = "340px"
SSO_BUTTON: Final = {
    "variant": "default",
    "size": "sm",
    "h": 34,
    "radius": "md",
    "fw": 500,
    "justify": "space-between",
    "full_width": True,
}


def _identity() -> rx.Component:
    return mn.stack(
        rx.image(
            src=rx.asset("img/alloq_icon.svg"),
            alt="",
            width=f"{ICON_PX}px",
            height=f"{ICON_PX}px",
            draggable=False,
            style={
                "padding": "14px",
                "borderRadius": "18px",
                "background": "#FFFFFF",
                "boxShadow": (
                    "0 0 0 0.5px rgba(0,0,0,0.08), 0 10px 24px rgba(0,40,110,0.16)"
                ),
            },
        ),
        mn.text("alloq", fz="20px", fw=650, lts="-0.015em", c=theme.TEXT),
        mn.text("Ressourcenplanung", fz="13px", c=theme.TEXT_MUTED, mt=-10),
        align="center",
        gap=12,
    )


def _password_form() -> rx.Component:
    return rx.form(
        mn.stack(
            mn.text_input(
                name="username",
                label="E-Mail oder Benutzername",
                placeholder="name@firma.de",
                auto_focus=True,
                required=True,
                size="sm",
                radius="md",
                custom_attrs={"autoComplete": "username", "type": "text"},
            ),
            mn.password_input(
                name="password",
                label="Passwort",
                required=True,
                size="sm",
                radius="md",
                custom_attrs={"autoComplete": "current-password"},
            ),
            mn.button(
                "Anmelden",
                type="submit",
                size="sm",
                h=34,
                radius="md",
                full_width=True,
                mt=4,
                loading=LoginState.is_loading,
            ),
            rx.link(
                "Passwort vergessen?",
                href="/password-reset",
                font_size="12.5px",
                color=theme.ACCENT,
                align_self="center",
            ),
            gap=10,
        ),
        on_submit=LoginState.login_with_password,
        width="100%",
    )


def _single_sign_on(*, show_divider: bool) -> rx.Component:
    return rx.cond(
        LoginState.enable_azure_oauth | LoginState.enable_github_oauth,
        mn.stack(
            mn.divider(label="oder", label_position="center") if show_divider else None,
            oauth_button(
                provider=OAuthProvider.AZURE,
                text="Mit Microsoft anmelden",
                icon_light=_icon_src("microsoft.svg"),
                icon_dark=_icon_src("microsoft_dark.svg"),
                enabled_var=LoginState.enable_azure_oauth,
                **SSO_BUTTON,
            ),
            oauth_button(
                provider=OAuthProvider.GITHUB,
                text="Mit GitHub anmelden",
                icon_light=_icon_src("GitHub_light.svg"),
                icon_dark=_icon_src("GitHub_dark.svg"),
                enabled_var=LoginState.enable_github_oauth,
                **SSO_BUTTON,
            ),
            gap=8,
        ),
    )


def login_view() -> rx.Component:
    password_login_enabled = configure().app.password_login_enabled
    return mn.box(
        mn.stack(
            _identity(),
            mn.box(
                mn.stack(
                    rx.cond(
                        LoginState.error_message,
                        mn.alert(
                            LoginState.error_message,
                            color="red",
                            variant="light",
                            radius="md",
                            p="8px 10px",
                            fz="12.5px",
                        ),
                    ),
                    _password_form() if password_login_enabled else None,
                    _single_sign_on(show_divider=password_login_enabled),
                    gap=16,
                ),
                w=CARD_WIDTH,
                maw="calc(100vw - 32px)",
                p=20,
                style={
                    "background": theme.SURFACE,
                    "borderRadius": theme.RADIUS,
                    "boxShadow": theme.PANE_SHADOW,
                },
            ),
            align="center",
            gap=28,
        ),
        custom_attrs={"role": "main"},
        style={
            "minHeight": "100dvh",
            "display": "flex",
            "alignItems": "center",
            "justifyContent": "center",
            "padding": "32px 16px",
            "background": theme.token("splash-background"),
        },
    )


def splash_layout(
    *,
    route: str | None = None,
    title: str | None = None,
    on_load: rx.EventHandler | list[rx.EventHandler] | None = None,
) -> Callable[[Callable[[], rx.Component]], rx.Component]:
    """Public page centered on the splash background (appkit's ``PageLayout``)."""

    def decorator(page_content: Callable[[], rx.Component]) -> rx.Component:
        def _page() -> rx.Component:
            return mn.center(
                page_content(),
                w="100%",
                mih="100dvh",
                class_name="splash-container",
            )

        rx.page(route=route, title=title, on_load=on_load)(_page)
        # appkit's PageLayout types the registered page function as rx.Component.
        return cast("rx.Component", _page)

    return decorator


def create_login_page(route: str = LOGIN_ROUTE, title: str = "Anmelden") -> None:
    rx.page(
        route=route,
        title=title,
        on_load=[LoginState.clear_session_storage_token],
    )(login_view)
