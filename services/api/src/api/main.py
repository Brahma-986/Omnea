"""FastAPI main application entrypoint."""

import hmac
import mimetypes
import os
import sys
import uuid
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import FileResponse, HTMLResponse, JSONResponse

from api.permissions import (
    cache_session_info,
    get_cached_session_info,
    verify_route_declared_and_permitted,
)
from api.rate_limiting import RateLimitMiddleware
from api.routes.admin import router as admin_router
from api.routes.agent_runs import router as agent_runs_router
from api.routes.api_keys import router as api_keys_router
from api.routes.approvals import router as approvals_router
from api.routes.audit import router as audit_router
from api.routes.auth import router as auth_router
from api.routes.dashboard import router as dashboard_router
from api.routes.documents import router as documents_router
from api.routes.erp import router as erp_router
from api.routes.events import router as events_router
from api.routes.finance import router as finance_router
from api.routes.health import router as health_router
from api.routes.ingress import router as ingress_router
from api.routes.invitations import router as invitations_router
from api.routes.legal import router as legal_router
from api.routes.notifications import router as notifications_router
from api.routes.reconciliation import router as reconciliation_router
from api.routes.requests import router as requests_router
from api.routes.review import router as review_router
from api.routes.security import router as security_router
from api.routes.slack import router as slack_api_router
from api.routes.status import router as status_router
from api.routes.vendors import router as vendors_router
from api.routes.webhooks import router as webhooks_router
from procure_agents.llm.spend_cap import LLMSpendBudgetExceededError
from procure_core.config import get_settings
from procure_core.db import dispose_async_engine, get_async_session_factory
from procure_core.log_config import get_logger, request_id_ctx, setup_logging, tenant_id_ctx
from procure_core.security.tokens import decode_access_token
from workers.approval.slack_interactions import slack_router

logger = get_logger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"
INDEX_HTML_PATH = STATIC_DIR / "index.html"
PRIVACY_HTML_PATH = STATIC_DIR / "privacy.html"
ACCOUNT_DELETION_HTML_PATH = STATIC_DIR / "account-deletion.html"
SWAGGER_INDEX_PATH = STATIC_DIR / "swagger" / "index.html"

# Explicitly ensure correct MIME types for static assets under strict CSP / nosniff
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("image/png", ".png")


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    """Manage application startup and shutdown lifecycle."""
    settings = get_settings()
    setup_logging(settings.LOG_LEVEL)
    logger.info(
        f"Starting {settings.APP_NAME} in {settings.APP_ENV} mode",
        extra={"env": settings.APP_ENV},
    )
    yield
    logger.info("Shutting down API service, disposing database connections")
    await dispose_async_engine()


DEFAULT_DEPLOYED_ORIGIN = "https://omnea-h1r29x46v-brahma-bathijas-projects.vercel.app"


def _build_csp_header() -> str:
    """Build strict CSP header, extending connect-src only for configured external API origins."""
    settings = get_settings()
    connect_sources = ["'self'"]
    raw_api_url = (os.getenv("OMNEA_API_BASE_URL") or settings.OMNEA_API_BASE_URL or "").strip()
    if raw_api_url:
        parsed = urlparse(raw_api_url)
        if parsed.scheme in ("http", "https", "capacitor") and parsed.netloc:
            api_origin = f"{parsed.scheme}://{parsed.netloc}"
            if api_origin not in connect_sources:
                connect_sources.append(api_origin)

    return (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self' 'unsafe-inline'; "
        "font-src 'self'; "
        "img-src 'self' data:; "
        f"connect-src {' '.join(connect_sources)}; "
        "frame-ancestors 'none';"
    )


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Inject strict Content Security Policy (CSP) and anti-clickjacking headers."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = _build_csp_header()
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        if request.url.path.startswith("/static/") and get_settings().APP_ENV != "test":
            response.headers.setdefault("Cache-Control", "public, max-age=60")
        return response


CSRF_EXEMPT_PATHS: set[str] = {
    "/auth/login",
    "/auth/signup",
    "/auth/verify-email",
    "/auth/refresh",
    "/auth/forgot-password",
    "/auth/reset-password",
    "/auth/account/delete-request",
    "/auth/account/delete-confirm",
    "/auth/account/delete-with-credentials",
    "/auth/oidc/login",
    "/invitations/accept",
    "/api/v1/events/ticket",
}


def _is_csrf_exempt(path: str) -> bool:
    """Check whether a path is exempt from CSRF validation."""
    clean = path.rstrip("/") or "/"
    if clean in CSRF_EXEMPT_PATHS:
        return True
    if clean.startswith("/api/v1/ingress/") or clean == "/api/v1/slack/interactive":
        return True
    return False


class CSRFValidationMiddleware(BaseHTTPMiddleware):
    """Validate X-CSRF-Token header on mutating requests."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if request.method in ("POST", "PUT", "DELETE", "PATCH"):
            path = request.url.path.rstrip("/") or "/"
            if not _is_csrf_exempt(path):
                # Programmatic API Key requests are exempt from CSRF validation
                auth_hdr = request.headers.get("authorization", "")
                if request.headers.get("x-api-key") or auth_hdr.startswith("Bearer omnea_"):
                    return await call_next(request)

                csrf_token = request.headers.get("x-csrf-token")
                if not csrf_token or not csrf_token.strip():
                    # Allow admin actions form posts that validate signed token in handler
                    if not path.startswith("/api/v1/admin/actions/"):
                        return JSONResponse(
                            status_code=status.HTTP_403_FORBIDDEN,
                            content={"detail": "CSRF token missing or invalid"},
                        )
                else:
                    # Verify CSRF token matches the backing session for JWT-backed sessions
                    raw_jwt = None
                    if auth_hdr.startswith("Bearer "):
                        raw_jwt = auth_hdr.removeprefix("Bearer ").strip()
                    elif request.cookies.get("access_token"):
                        raw_jwt = request.cookies.get("access_token", "").strip()
                    if raw_jwt:
                        try:
                            claims = decode_access_token(raw_jwt)
                            sid = claims.get("session_id")
                        except Exception:
                            sid = None
                        if sid:
                            try:
                                sid_str = str(sid)
                                cached_sess = get_cached_session_info(sid_str)
                                if cached_sess is not None:
                                    is_revoked, _, sess_csrf = cached_sess
                                    if is_revoked or not hmac.compare_digest(
                                        csrf_token.strip(), sess_csrf
                                    ):
                                        return JSONResponse(
                                            status_code=status.HTTP_403_FORBIDDEN,
                                            content={"detail": "CSRF token missing or invalid"},
                                        )
                                else:
                                    sid_uuid = uuid.UUID(sid_str)
                                    async with get_async_session_factory()() as db_sess:
                                        res = await db_sess.execute(
                                            text(
                                                "SELECT csrf_token, is_revoked, expires_at "
                                                "FROM sessions WHERE id = :sid"
                                            ),
                                            {"sid": sid_uuid},
                                        )
                                        row = res.mappings().first()
                                        if row:
                                            cache_session_info(
                                                sid_str,
                                                bool(row["is_revoked"]),
                                                row["expires_at"],
                                                str(row["csrf_token"]),
                                            )
                                            if row["is_revoked"] or not hmac.compare_digest(
                                                csrf_token.strip(), str(row["csrf_token"])
                                            ):
                                                return JSONResponse(
                                                    status_code=status.HTTP_403_FORBIDDEN,
                                                    content={
                                                        "detail": "CSRF token missing or invalid"
                                                    },
                                                )
                            except Exception:
                                pass
        return await call_next(request)


class RouteRegistryEnforcementMiddleware(BaseHTTPMiddleware):
    """Enforce deny-by-default route permissions registry at runtime."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if request.method == "OPTIONS":
            return await call_next(request)
        try:
            verify_route_declared_and_permitted(request.method, request.url.path)
        except HTTPException as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"detail": exc.detail},
            )
        return await call_next(request)


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Inject request_id and tenant_id into contextvars for structured logging."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        req_id = request.headers.get("x-request-id") or str(uuid.uuid4())
        token_req = request_id_ctx.set(req_id)
        # Pre-extract verified tenant from JWT or cookie if provided
        initial_tenant: str | None = None
        auth_hdr = request.headers.get("Authorization") or request.headers.get("authorization")
        if auth_hdr and auth_hdr.startswith("Bearer "):
            raw_t = auth_hdr.removeprefix("Bearer ").strip()
            if raw_t.count(".") == 2:
                try:
                    payload = decode_access_token(raw_t)
                    t = payload.get("tenant_id")
                    if t and isinstance(t, str) and t.strip():
                        initial_tenant = t.strip()
                except Exception:
                    pass
        elif not initial_tenant:
            for c_key in ("access_token", "auth_token", "token"):
                c_val = request.cookies.get(c_key)
                if c_val and c_val.count(".") == 2:
                    try:
                        payload = decode_access_token(c_val)
                        t = payload.get("tenant_id")
                        if t and isinstance(t, str) and t.strip():
                            initial_tenant = t.strip()
                            break
                    except Exception:
                        pass

        token_tenant = tenant_id_ctx.set(initial_tenant)
        try:
            response = await call_next(request)
            response.headers["x-request-id"] = req_id
            verified_tenant = tenant_id_ctx.get()
            if verified_tenant:
                response.headers["x-tenant-id"] = verified_tenant
            return response
        finally:
            request_id_ctx.reset(token_req)
            tenant_id_ctx.reset(token_tenant)


class IdempotencyMiddleware(BaseHTTPMiddleware):
    """Intercept mutating API requests with Idempotency-Key header for duplicate suppression."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if request.method in ("POST", "PUT", "PATCH") and request.url.path.startswith("/api/v1/"):
            idem_key = request.headers.get("idempotency-key")
            if idem_key and idem_key.strip():
                clean_key = idem_key.strip()
                tenant_id = tenant_id_ctx.get() or request.headers.get("x-tenant-id")
                if not tenant_id:
                    return await call_next(request)
                import json
                from datetime import datetime, timedelta

                from sqlalchemy import and_, select
                from starlette.concurrency import iterate_in_threadpool

                from procure_core.db import get_async_session_factory
                from procure_core.models.developer import ApiIdempotencyRecordModel

                factory = get_async_session_factory()
                try:
                    async with factory() as session:
                        stmt = select(ApiIdempotencyRecordModel).where(
                            and_(
                                ApiIdempotencyRecordModel.tenant_id == tenant_id,
                                ApiIdempotencyRecordModel.idempotency_key == clean_key,
                                ApiIdempotencyRecordModel.expires_at > datetime.now(UTC),
                            )
                        )
                        cached = (await session.execute(stmt)).scalar_one_or_none()
                        if cached:
                            return JSONResponse(
                                status_code=cached.response_status_code,
                                content=cached.response_body,
                                headers={"X-Cache": "HIT-IDEMPOTENT"},
                            )
                except Exception:
                    pass

                response = await call_next(request)

                if 200 <= response.status_code < 300 and "application/json" in response.headers.get(
                    "content-type", ""
                ):
                    try:
                        body_iter = getattr(response, "body_iterator", None)
                        if body_iter is not None:
                            resp_body = [section async for section in body_iter]
                            response.body_iterator = iterate_in_threadpool(iter(resp_body))  # type: ignore[attr-defined]
                            body_text = b"".join(resp_body).decode("utf-8")
                            body_json = json.loads(body_text)

                            async with factory() as session:
                                rec = ApiIdempotencyRecordModel(
                                    tenant_id=tenant_id,
                                    idempotency_key=clean_key,
                                    request_path=request.url.path,
                                    request_method=request.method,
                                    response_status_code=response.status_code,
                                    response_body=body_json,
                                    expires_at=datetime.now(UTC) + timedelta(hours=24),
                                )
                                session.add(rec)
                                await session.commit()
                    except Exception:
                        pass
                return response

        return await call_next(request)


def _status_to_error_code(status_code: int) -> str:
    codes = {
        400: "BAD_REQUEST",
        401: "UNAUTHORIZED",
        403: "FORBIDDEN",
        404: "NOT_FOUND",
        409: "CONFLICT",
        422: "UNPROCESSABLE_ENTITY",
        429: "TOO_MANY_REQUESTS",
        500: "INTERNAL_SERVER_ERROR",
    }
    return codes.get(status_code, f"ERROR_{status_code}")


def create_app() -> FastAPI:
    """Application factory for FastAPI."""
    settings = get_settings()
    app = FastAPI(
        title=settings.APP_NAME,
        version="0.1.0",
        description="AI-native procurement orchestration platform",
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )

    @app.exception_handler(HTTPException)
    async def custom_http_exception_handler(_request: Request, exc: HTTPException) -> Response:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "detail": exc.detail,
                "error": {
                    "code": _status_to_error_code(exc.status_code),
                    "message": str(exc.detail),
                    "status_code": exc.status_code,
                    "details": None,
                },
            },
            headers=getattr(exc, "headers", None),
        )

    @app.exception_handler(LLMSpendBudgetExceededError)
    async def spend_budget_exception_handler(
        _request: Request, exc: LLMSpendBudgetExceededError
    ) -> Response:
        return JSONResponse(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            content={
                "detail": str(exc),
                "error": {
                    "code": "SPEND_CAP_EXCEEDED",
                    "message": str(exc),
                    "status_code": status.HTTP_429_TOO_MANY_REQUESTS,
                    "details": None,
                },
            },
            headers={"Retry-After": "3600"},
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> Response:
        logger.exception("Unhandled exception on %s %s: %s", request.method, request.url.path, exc)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "detail": "Internal server error",
                "error": {
                    "code": "INTERNAL_SERVER_ERROR",
                    "message": "An unexpected error occurred while processing the request.",
                    "status_code": status.HTTP_500_INTERNAL_SERVER_ERROR,
                    "details": None,
                },
            },
        )

    # Strict explicit CORS allowlist: Capacitor app origins + deployed/configured web UI origins
    cors_env = (
        os.getenv("CORS_ORIGINS")
        or os.getenv("CORS_ALLOWED_ORIGINS")
        or settings.CORS_ORIGINS
        or ""
    )
    frontend_url = (os.getenv("FRONTEND_URL") or settings.FRONTEND_URL or "").strip()
    api_base_url = (os.getenv("OMNEA_API_BASE_URL") or settings.OMNEA_API_BASE_URL or "").strip()
    vercel_url = os.getenv("VERCEL_URL", "").strip()
    if vercel_url and not vercel_url.startswith("http"):
        vercel_url = f"https://{vercel_url}"
    vercel_branch_url = os.getenv("VERCEL_BRANCH_URL", "").strip()
    if vercel_branch_url and not vercel_branch_url.startswith("http"):
        vercel_branch_url = f"https://{vercel_branch_url}"
    vercel_prod_url = os.getenv("VERCEL_PROJECT_PRODUCTION_URL", "").strip()
    if vercel_prod_url and not vercel_prod_url.startswith("http"):
        vercel_prod_url = f"https://{vercel_prod_url}"

    _env_mobile_origins = os.getenv("MOBILE_ALLOWED_ORIGINS")
    mobile_origins_env = (
        _env_mobile_origins if _env_mobile_origins is not None else settings.MOBILE_ALLOWED_ORIGINS
    ) or ""

    is_deployed_prod = settings.APP_ENV == "production" or os.getenv("VERCEL") == "1"
    allowed_origins: list[str] = []
    if not is_deployed_prod:
        allowed_origins.extend(
            [
                "http://localhost:3000",
                "http://localhost:8000",
                "http://127.0.0.1:3000",
                "http://127.0.0.1:8000",
            ]
        )

    for origin in mobile_origins_env.split(","):
        clean_mobile_origin = origin.strip()
        if clean_mobile_origin in ("capacitor://localhost", "https://localhost"):
            if clean_mobile_origin not in allowed_origins:
                allowed_origins.append(clean_mobile_origin)

    for candidate_origin in (
        DEFAULT_DEPLOYED_ORIGIN,
        frontend_url,
        api_base_url,
        vercel_url,
        vercel_branch_url,
        vercel_prod_url,
    ):
        if candidate_origin:
            parsed_origin = urlparse(candidate_origin)
            if parsed_origin.scheme in ("http", "https") and parsed_origin.netloc:
                normalized_origin = f"{parsed_origin.scheme}://{parsed_origin.netloc}"
                if normalized_origin not in allowed_origins:
                    allowed_origins.append(normalized_origin)

    if cors_env:
        for origin in cors_env.split(","):
            clean_origin = origin.strip().rstrip("/")
            if clean_origin and clean_origin != "*" and clean_origin not in allowed_origins:
                allowed_origins.append(clean_origin)

    allowed_hosts: list[str] = []
    for origin_or_url in (
        DEFAULT_DEPLOYED_ORIGIN,
        frontend_url,
        api_base_url,
        vercel_url,
        vercel_branch_url,
        vercel_prod_url,
        *allowed_origins,
    ):
        parsed_host = urlparse(origin_or_url).hostname if "://" in origin_or_url else origin_or_url
        if (
            parsed_host
            and parsed_host not in ("*", "localhost")
            and parsed_host not in allowed_hosts
        ):
            allowed_hosts.append(parsed_host)

    hosts_env = (os.getenv("ALLOWED_HOSTS") or settings.ALLOWED_HOSTS or "").strip()
    if hosts_env:
        for h in hosts_env.split(","):
            clean_h = h.strip()
            if clean_h and clean_h != "*" and clean_h not in allowed_hosts:
                allowed_hosts.append(clean_h)

    is_test_runtime = (
        bool(os.getenv("PYTEST_CURRENT_TEST"))
        or "pytest" in sys.modules
        or settings.APP_ENV == "test"
    )
    if not is_deployed_prod or is_test_runtime:
        for local_host in ("localhost", "127.0.0.1", "test", "testserver"):
            if local_host not in allowed_hosts:
                allowed_hosts.append(local_host)
    elif "127.0.0.1" not in allowed_hosts and not os.getenv("VERCEL"):
        allowed_hosts.extend(["127.0.0.1", "localhost"])

    # Middleware stack (wrapped bottom-up, executed top-down on request)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS", "PATCH"],
        allow_headers=["*"],
    )
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)
    app.add_middleware(IdempotencyMiddleware)
    app.add_middleware(CSRFValidationMiddleware)
    app.add_middleware(RouteRegistryEnforcementMiddleware)
    app.add_middleware(RateLimitMiddleware)
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)  # Outermost wrapper for all responses

    # API Routers
    app.include_router(health_router)
    app.include_router(status_router)
    app.include_router(auth_router)
    app.include_router(invitations_router)
    app.include_router(ingress_router)
    app.include_router(review_router)
    app.include_router(admin_router)
    app.include_router(slack_router)
    app.include_router(events_router)
    app.include_router(notifications_router)
    app.include_router(dashboard_router)
    app.include_router(requests_router)
    app.include_router(approvals_router)
    app.include_router(vendors_router)
    app.include_router(finance_router)
    app.include_router(legal_router)
    app.include_router(security_router)
    app.include_router(erp_router)
    app.include_router(reconciliation_router)
    app.include_router(slack_api_router)
    app.include_router(api_keys_router)
    app.include_router(webhooks_router)
    app.include_router(audit_router)
    app.include_router(agent_runs_router)
    app.include_router(documents_router)

    # Mount static assets
    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    # Self-hosted Swagger UI (same-origin, strict CSP compliant, zero inline script)
    @app.get("/docs", include_in_schema=False)
    async def serve_swagger_docs(_request: Request) -> Response:
        if SWAGGER_INDEX_PATH.exists():
            return FileResponse(str(SWAGGER_INDEX_PATH), media_type="text/html")
        return HTMLResponse(
            "<!DOCTYPE html><html><head><title>Docs</title></head><body>Docs not found</body></html>",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    @app.get("/privacy", include_in_schema=False)
    async def serve_privacy_policy(_request: Request) -> Response:
        if PRIVACY_HTML_PATH.exists():
            return FileResponse(str(PRIVACY_HTML_PATH), media_type="text/html")
        return HTMLResponse(
            "<!DOCTYPE html><html><head><title>Privacy Policy</title></head>"
            "<body>Privacy policy not found</body></html>",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    @app.get("/account-deletion", include_in_schema=False)
    async def serve_account_deletion_page(_request: Request) -> Response:
        if ACCOUNT_DELETION_HTML_PATH.exists():
            return FileResponse(str(ACCOUNT_DELETION_HTML_PATH), media_type="text/html")
        return HTMLResponse(
            "<!DOCTYPE html><html><head><title>Account Deletion</title></head>"
            "<body>Account deletion page not found</body></html>",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    # SPA Web Page routes
    @app.get("/", include_in_schema=False)
    @app.get("/app", include_in_schema=False)
    @app.get("/app/{full_path:path}", include_in_schema=False)
    async def serve_spa_index(_request: Request, full_path: str = "") -> Response:
        _ = full_path
        if INDEX_HTML_PATH.exists():
            return FileResponse(str(INDEX_HTML_PATH), media_type="text/html")
        html = (
            "<!DOCTYPE html><html><head><title>Omnea</title></head>"
            "<body><div id='app-root'></div></body></html>"
        )
        return HTMLResponse(html, media_type="text/html")

    def custom_openapi() -> dict[str, Any]:
        if app.openapi_schema:
            return app.openapi_schema
        openapi_schema = get_openapi(
            title=app.title,
            version=app.version,
            description=app.description,
            routes=app.routes,
        )
        openapi_schema.setdefault("components", {})
        openapi_schema["components"]["securitySchemes"] = {
            "BearerAuth": {
                "type": "http",
                "scheme": "bearer",
                "bearerFormat": "JWT",
                "description": "Enter JWT Bearer token or API key (omnea_live_...)",
            },
            "ApiKeyAuth": {
                "type": "apiKey",
                "in": "header",
                "name": "X-API-Key",
                "description": "API Key authentication header",
            },
        }
        openapi_schema["security"] = [{"BearerAuth": []}, {"ApiKeyAuth": []}]
        app.openapi_schema = openapi_schema
        return app.openapi_schema

    app.openapi = custom_openapi  # type: ignore[method-assign]

    return app


app = create_app()
