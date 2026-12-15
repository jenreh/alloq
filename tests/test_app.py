"""Tests for app.app module."""

from collections.abc import Sequence
from pathlib import Path
from unittest.mock import MagicMock, patch

from alloq_project.states.planning_grid_state import PlanningStore
from reflex_base.registry import RegistrationContext
from starlette.types import Receive, Scope, Send

from appkit_commons.middleware import ForceHTTPSMiddleware
from appkit_user.authentication import add_session_guard
from appkit_user.authentication.session_filter import SessionFilter
from appkit_user.authentication.session_validation import welcome_route
from appkit_user.authentication.states import LoginState

from app import app as app_module
from app.app import add_https_middleware, add_security_headers, auth_page_logos
from app.configuration import AppConfig
from app.styles import base_stylesheets


def _config_with_proxies(proxies: set[str] | None) -> MagicMock:
    config = MagicMock()
    config.app.trusted_proxies = proxies
    return config


class TestAddHttpsMiddleware:
    def test_wraps_with_force_https_middleware(self) -> None:

        mock_asgi_app = MagicMock()
        result = add_https_middleware(mock_asgi_app)

        assert isinstance(result, ForceHTTPSMiddleware)

    def test_returns_non_none(self) -> None:

        result = add_https_middleware(MagicMock())

        assert result is not None

    def test_passes_configured_trusted_proxies(self) -> None:
        proxies = {"10.0.0.1", "10.0.0.2"}

        with patch("app.app.configure", return_value=_config_with_proxies(proxies)):
            result = add_https_middleware(MagicMock())

        assert isinstance(result, ForceHTTPSMiddleware)
        assert result.trusted_hosts == proxies

    async def test_ignores_forwarded_proto_from_untrusted_peer(self) -> None:
        seen: dict[str, str] = {}

        async def _inner(scope: Scope, _receive: Receive, _send: Send) -> None:
            seen["scheme"] = scope["scheme"]

        with patch(
            "app.app.configure", return_value=_config_with_proxies({"10.0.0.1"})
        ):
            middleware = add_https_middleware(_inner)

        scope = {
            "type": "http",
            "scheme": "http",
            "client": ("203.0.113.9", 1234),
            "headers": [(b"x-forwarded-proto", b"https")],
        }
        await middleware(scope, MagicMock(), MagicMock())

        assert seen["scheme"] == "http"


class TestAppConfigTrustedProxies:
    def test_defaults_to_none(self) -> None:
        assert AppConfig.model_fields["trusted_proxies"].default is None


class TestAppWiring:
    def test_planning_page_is_the_homepage(self) -> None:
        registered_pages = {
            kwargs["route"]: kwargs
            for _, kwargs in RegistrationContext.ensure_context().decorated_pages
        }

        assert registered_pages["/"]["title"] == "Ressourcenplanung"
        assert registered_pages["/plan"]["title"] == "Ressourcenplanung"
        assert registered_pages["/dashboard"]["title"] == "Übersicht"

    def test_planning_routes_gate_the_shell_and_load_planning(self) -> None:
        routes = {
            kwargs["route"]: (page, kwargs["on_load"])
            for page, kwargs in RegistrationContext.ensure_context().decorated_pages
            if kwargs["route"] in {"/", "/plan"}
        }
        for route in ("/", "/plan"):
            page, on_load = routes[route]
            assert PlanningStore.load.fn in [
                getattr(handler, "handler", handler).fn for handler in on_load
            ]
            rendered = str(page())
            shell = rendered.index("aq-window")
            assert "is_hydrated" in rendered[:shell]
            assert "is_verified" in rendered[:shell]
            assert "roles" in rendered[:shell]
            assert "Zu den Angeboten" not in rendered

    def test_registers_appkit_approval_page(self) -> None:
        page, kwargs = next(
            (page, kwargs)
            for page, kwargs in RegistrationContext.ensure_context().decorated_pages
            if kwargs["route"] == welcome_route()
        )
        assert kwargs["on_load"].fn is LoginState.leave_welcome_if_approved.fn
        assert "Freigabe ausstehend" in str(page())

    def test_session_guard_installed(self) -> None:
        transformers = app_module.app.api_transformer
        assert isinstance(transformers, Sequence)
        assert add_session_guard in transformers

    def test_https_middleware_installed(self) -> None:
        transformers = app_module.app.api_transformer
        assert isinstance(transformers, Sequence)
        assert add_https_middleware in transformers

    def test_security_headers_inside_https_middleware(self) -> None:
        transformers = list(app_module.app.api_transformer)  # type: ignore[arg-type]

        assert transformers.index(add_security_headers) < transformers.index(
            add_https_middleware
        )

    def test_session_filter_installed(self) -> None:
        middlewares = app_module.app._middlewares

        assert any(isinstance(m, SessionFilter) for m in middlewares)


class TestAuthPageLogos:
    def test_logos_carry_frontend_path(self) -> None:
        config = MagicMock()
        config.prepend_frontend_path.side_effect = lambda path: f"/alloq{path}"

        with patch("reflex.assets.get_config", return_value=config):
            logos = auth_page_logos()

        assert logos["logo"].startswith("/alloq/img/appkit_logo.svg")
        assert logos["logo_dark"].startswith("/alloq/img/appkit_logo_dark.svg")

    def test_logos_at_site_root(self) -> None:
        config = MagicMock()
        config.prepend_frontend_path.side_effect = lambda path: path

        with patch("reflex.assets.get_config", return_value=config):
            logos = auth_page_logos()

        assert logos["logo"].startswith("/img/appkit_logo.svg")
        assert logos["logo_dark"].startswith("/img/appkit_logo_dark.svg")


def test_layout_stylesheets_are_registered_and_exist() -> None:
    for name in ("aq-shell.css", "aq-list.css"):
        assert f"css/{name}" in base_stylesheets
    for sheet in base_stylesheets:
        assert (Path("assets") / sheet).is_file()
