"""Tests for the login page."""

import json

import pytest
import reflex as rx
from reflex_base.registry import RegistrationContext

import appkit_mantine as mn
from appkit_commons.configuration.configuration import Configuration
from appkit_user.authentication.states import LoginState

from app.configuration import AppConfig
from app.pages.login import create_login_page, login_view, splash_layout


def _text(value: str) -> str:
    return json.dumps(value)[1:-1]


class TestLoginView:
    def test_uses_splash_background_and_app_icon(self) -> None:
        rendered = str(login_view())
        assert "--aq-splash-background" in rendered
        assert "alloq_icon.svg" in rendered

    def test_password_form_submits_to_login_state(self) -> None:
        rendered = str(login_view())
        assert "onSubmit:handleSubmit" in rendered
        assert 'name:"username"' in rendered
        assert 'name:"password"' in rendered
        assert _text("Passwort vergessen?") in rendered

    def test_password_login_accepts_admin_username_without_email_address(self) -> None:
        rendered = str(login_view())
        assert 'name:"username"' in rendered
        assert 'type:"text"' in rendered
        assert 'type:"email"' not in rendered

    def test_single_sign_on_buttons(self) -> None:
        rendered = str(login_view())
        assert "Mit Microsoft anmelden" in rendered
        assert "Mit GitHub anmelden" in rendered
        assert "enable_azure_oauth" in rendered

    def test_password_form_can_be_hidden(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("APP__PASSWORD_LOGIN_ENABLED", "false")
        settings = Configuration[AppConfig]()
        monkeypatch.setattr("app.pages.login.configure", lambda: settings)

        rendered = str(login_view())

        assert 'name:"username"' not in rendered
        assert 'name:"password"' not in rendered
        assert _text("Passwort vergessen?") not in rendered
        assert 'label:"oder"' not in rendered
        assert "Mit Microsoft anmelden" in rendered
        assert "Mit GitHub anmelden" in rendered
        assert "error_message" in rendered


def test_registers_route_and_clears_token_on_load() -> None:
    create_login_page(route="/test/login")
    for _, kwargs in RegistrationContext.ensure_context().decorated_pages:
        if kwargs.get("route") == "/test/login":
            handlers = [getattr(h, "handler", h).fn for h in kwargs["on_load"]]
            assert LoginState.clear_session_storage_token.fn in handlers
            return
    raise AssertionError("login page not registered")


def test_splash_layout_registers_page_on_splash_background() -> None:
    @splash_layout(route="/test/splash", title="Splash")
    def _content() -> rx.Component:
        return mn.text("Inhalt")

    for page, kwargs in RegistrationContext.ensure_context().decorated_pages:
        if kwargs.get("route") == "/test/splash":
            assert kwargs["title"] == "Splash"
            rendered = str(page())
            assert "splash-container" in rendered
            assert "Inhalt" in rendered
            return
    raise AssertionError("splash page not registered")
