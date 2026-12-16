"""Unit tests for Step 1 mobile-shell readiness: docs, config, CSP, CORS, WebView cookies, and UI assets."""

from __future__ import annotations

import os
import re
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from starlette.requests import Request

from api.main import create_app
from api.routes.auth import _cookie_policy, _is_native_client_request
from procure_core.config import Settings, get_settings

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
STATIC_DIR = REPO_ROOT / "services" / "api" / "src" / "api" / "static"


@pytest.mark.unit
def test_mobile_plan_doc_exists_with_tradeoffs_and_csp_justification() -> None:
    """Verify docs/MOBILE_PLAN.md documents Capacitor choice, TWA/RN tradeoffs, and CSP change."""
    plan_path = REPO_ROOT / "docs" / "MOBILE_PLAN.md"
    assert plan_path.is_file(), "docs/MOBILE_PLAN.md must exist"
    content = plan_path.read_text(encoding="utf-8")
    assert "Capacitor" in content
    assert "TWA" in content
    assert "React Native" in content
    assert "connect-src" in content
    assert "capacitor://localhost" in content
    assert "https://localhost" in content


@pytest.mark.unit
def test_mobile_viewport_and_safe_area_and_44px_styles() -> None:
    """Verify viewport-fit=cover, safe-area insets, 44px touch targets, bottom nav, and no hover traps."""
    index_html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    assert "viewport-fit=cover" in index_html
    assert not re.findall(r"<script\b[^>]*>(?!\s*</script>)", index_html, re.IGNORECASE | re.DOTALL)

    app_css = (STATIC_DIR / "css" / "app.css").read_text(encoding="utf-8")
    comp_css = (STATIC_DIR / "css" / "components.css").read_text(encoding="utf-8")
    combined_css = app_css + "\n" + comp_css

    assert "env(safe-area-inset-" in combined_css
    assert "min-height: 44px" in combined_css
    assert "@media (max-width: 480px)" in combined_css
    assert ".mobile-bottom-nav" in app_css
    assert "@media (hover: hover)" in app_css

    config_js = (STATIC_DIR / "js" / "config.js").read_text(encoding="utf-8")
    assert 'API_BASE_URL: ""' in config_js
    assert "http://localhost" not in config_js
    assert "127.0.0.1" not in config_js


@pytest.mark.unit
def test_frontend_state_never_writes_tokens_to_localstorage_and_has_sse_fallback() -> None:
    """Verify auth tokens are never stored via localStorage.setItem and SSE has polling fallback."""
    state_js = (STATIC_DIR / "js" / "state.js").read_text(encoding="utf-8")
    api_js = (STATIC_DIR / "js" / "api.js").read_text(encoding="utf-8")

    # Never set tokens into localStorage
    for forbidden in (
        "localStorage.setItem('omnea_token'",
        "localStorage.setItem('omnea_csrf_token'",
        "localStorage.setItem('omnea_refresh_token'",
    ):
        assert forbidden not in state_js, f"Forbidden token localStorage write: {forbidden}"

    assert "credentials: 'include'" in state_js
    assert "credentials: 'include'" in api_js
    assert "/api/v1/events/ticket" in state_js
    assert "_startPollingFallback" in state_js
    assert "APP_CONFIG.API_BASE_URL" in state_js
    assert "APP_CONFIG.API_BASE_URL" in api_js


@pytest.mark.unit
@pytest.mark.asyncio
async def test_cors_allows_only_explicit_capacitor_origins() -> None:
    """Verify CORSMiddleware allows capacitor://localhost and https://localhost and rejects others."""
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        for origin in ("capacitor://localhost", "https://localhost"):
            resp = await client.options(
                "/auth/login",
                headers={
                    "Origin": origin,
                    "Access-Control-Request-Method": "POST",
                    "Access-Control-Request-Headers": "Content-Type, X-CSRF-Token, Authorization",
                },
            )
            assert resp.status_code == 200
            assert resp.headers.get("access-control-allow-origin") == origin
            assert resp.headers.get("access-control-allow-credentials") == "true"

        bad_resp = await client.options(
            "/auth/login",
            headers={
                "Origin": "https://untrusted.example",
                "Access-Control-Request-Method": "POST",
            },
        )
        assert bad_resp.headers.get("access-control-allow-origin") is None


@pytest.mark.unit
def test_csp_connect_src_extends_only_when_api_origin_configured() -> None:
    """Strict CSP keeps script-src 'self' and extends connect-src only with configured API origin."""
    get_settings.cache_clear()
    app_default = create_app()
    client_default = TestClient(app_default)
    csp_default = client_default.get("/health").headers.get("Content-Security-Policy", "")
    assert "script-src 'self';" in csp_default
    assert "connect-src 'self';" in csp_default
    assert "frame-ancestors 'none';" in csp_default

    with patch.dict(os.environ, {"OMNEA_API_BASE_URL": "https://api.omnea.example/v1/"}):
        get_settings.cache_clear()
        app_remote = create_app()
        client_remote = TestClient(app_remote)
        csp_remote = client_remote.get("/health").headers.get("Content-Security-Policy", "")
        assert "script-src 'self';" in csp_remote
        assert "connect-src 'self' https://api.omnea.example;" in csp_remote
    get_settings.cache_clear()


@pytest.mark.unit
def test_webview_cookie_policy_and_native_client_detection() -> None:
    """Verify HTTPS Capacitor origins receive SameSite=None; Secure while web defaults remain Lax."""
    prod_settings = Settings(APP_ENV="production")

    def _make_req(scheme: str, host: str, headers: list[tuple[bytes, bytes]]) -> Request:
        return Request(
            {
                "type": "http",
                "method": "POST",
                "scheme": scheme,
                "path": "/auth/login",
                "headers": [(b"host", host.encode()), *headers],
            }
        )

    cap_req = _make_req(
        "https",
        "api.omnea.example",
        [(b"origin", b"capacitor://localhost")],
    )
    assert _is_native_client_request(cap_req) is True
    assert _cookie_policy(cap_req, prod_settings) == (True, "none")

    web_req = _make_req(
        "http",
        "127.0.0.1:8000",
        [(b"origin", b"http://127.0.0.1:8000")],
    )
    assert _is_native_client_request(web_req) is False
    assert _cookie_policy(web_req, prod_settings) == (False, "lax")
