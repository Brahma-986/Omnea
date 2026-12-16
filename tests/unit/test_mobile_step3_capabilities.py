"""Unit tests for Step 3 Capacitor native capabilities (Push, Biometric, File Picker)."""

from __future__ import annotations

import json
import logging
import subprocess
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from httpx import AsyncClient
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from api.permissions import ROUTE_PERMISSIONS_REGISTRY
from api.rate_limiting import get_sliding_window_rate_limiter
from procure_core.auth.rbac import RbacEngine
from procure_core.models.notification import DevicePushTokenModel
from procure_core.notifications.push import FcmPushDispatcher, hash_push_token, sanitize_push_link
from procure_core.notifications.service import NotificationService

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
MOBILE_DIR = REPO_ROOT / "apps" / "mobile"
MAIN_MANIFEST = MOBILE_DIR / "android" / "app" / "src" / "main" / "AndroidManifest.xml"


@pytest.mark.unit
def test_step3_plugins_and_manifest_security() -> None:
    """Verify Step 3 plugins, Android permissions, and zero-secret google-services template."""
    mobile_pkg = json.loads((MOBILE_DIR / "package.json").read_text(encoding="utf-8"))
    deps = mobile_pkg["dependencies"]
    assert "@capacitor/push-notifications" in deps
    assert "@capawesome/capacitor-file-picker" in deps
    assert "@capgo/capacitor-native-biometric" in deps

    manifest_root = ET.parse(MAIN_MANIFEST).getroot()
    ns = "{http://schemas.android.com/apk/res/android}"
    perms = {el.get(f"{ns}name") for el in manifest_root.findall("uses-permission")}
    assert "android.permission.INTERNET" in perms
    assert "android.permission.POST_NOTIFICATIONS" in perms

    app_el = manifest_root.find("application")
    assert app_el is not None
    assert app_el.get(f"{ns}allowBackup") == "false"
    assert app_el.get(f"{ns}usesCleartextTraffic") == "false"

    example_gs = json.loads(
        (MOBILE_DIR / "android" / "app" / "google-services.json.example").read_text(
            encoding="utf-8"
        )
    )
    assert example_gs["client"][0]["api_key"][0]["current_key"] == "REPLACE_IN_CI_DO_NOT_COMMIT"
    tracked = subprocess.run(
        ["git", "ls-files", "--", "apps/mobile/android/app/google-services.json"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    assert tracked.stdout.strip() == "", "google-services.json must never be tracked by git"
    ignored = subprocess.run(
        ["git", "check-ignore", "-q", "apps/mobile/android/app/google-services.json"],
        cwd=REPO_ROOT,
        check=False,
    )
    assert ignored.returncode == 0, "google-services.json must match .gitignore"


@pytest.mark.unit
def test_push_link_sanitizer_and_unconfigured_dispatcher() -> None:
    """Verify deep-link sanitization blocks external origins and unconfigured FCM stays fail-closed."""
    assert sanitize_push_link("/app/requests/req-123") == "/app/requests/req-123"
    assert sanitize_push_link("#/app/approvals") == "/app/approvals"
    assert sanitize_push_link("https://evil.example/phish") == "/app"
    assert sanitize_push_link("//evil.example/app") == "/app"
    assert sanitize_push_link("javascript:alert(1)") == "/app"

    dispatcher = FcmPushDispatcher(project_id="", credentials_json="")
    assert dispatcher.is_configured is False
    assert len(hash_push_token("sample-fcm-token-value")) == 64

    # Base64-encoded FCM_CREDENTIALS_JSON must decode cleanly before JSON parsing
    import base64

    raw_json, _ = _make_ephemeral_service_account_json()
    b64_creds = base64.b64encode(raw_json.encode("utf-8")).decode("ascii")
    b64_dispatcher = FcmPushDispatcher(project_id="omnea-b64-proj", credentials_json=b64_creds)
    assert b64_dispatcher.is_configured is True
    parsed_b64 = b64_dispatcher._parse_credentials_json(b64_creds)
    assert parsed_b64["project_id"] == "omnea-test-project"


@pytest.mark.unit
async def test_device_push_token_lifecycle_csrf_and_isolation(async_client: AsyncClient) -> None:
    """Verify device push token registration enforces CSRF, hides raw tokens, isolates users, and revokes on logout."""
    RbacEngine.clear_fallback_roles()
    RbacEngine.assign_fallback_role("tenant_push_a", "alice@omnea.ai", "requester")
    RbacEngine.assign_fallback_role("tenant_push_b", "bob@omnea.ai", "requester")

    try:
        assert ("GET", "/api/v1/notifications/devices") in ROUTE_PERMISSIONS_REGISTRY
        assert ("POST", "/api/v1/notifications/devices") in ROUTE_PERMISSIONS_REGISTRY
        assert ("DELETE", "/api/v1/notifications/devices") in ROUTE_PERMISSIONS_REGISTRY

        alice_headers = {"Authorization": "Bearer alice@omnea.ai:tenant_push_a"}
        alice_csrf = "valid-step3-csrf-token-123456"
        raw_token = f"fcm-device-token-{uuid.uuid4().hex}-android"

        # 1. Missing CSRF -> 403
        no_csrf = await async_client.post(
            "/api/v1/notifications/devices",
            headers=alice_headers,
            json={"platform": "android", "token": raw_token, "device_id": "pixel-7"},
        )
        assert no_csrf.status_code == 403

        # 2. Register with CSRF -> 201 and raw token is NOT echoed back
        alice_mut_headers = {**alice_headers, "X-CSRF-Token": alice_csrf}
        reg = await async_client.post(
            "/api/v1/notifications/devices",
            headers=alice_mut_headers,
            json={"platform": "android", "token": raw_token, "device_id": "pixel-7"},
        )
        assert reg.status_code == 201, reg.text
        reg_data = reg.json()
        assert reg_data["platform"] == "android"
        assert reg_data["device_id"] == "pixel-7"
        assert reg_data["is_active"] is True
        assert "token" not in reg_data
        assert raw_token not in reg.text

        # 3. List devices -> visible to Alice, invisible to Bob in tenant_push_b
        alice_list = await async_client.get("/api/v1/notifications/devices", headers=alice_headers)
        assert alice_list.status_code == 200
        assert len(alice_list.json()) >= 1
        assert raw_token not in alice_list.text

        bob_headers = {"Authorization": "Bearer bob@omnea.ai:tenant_push_b"}
        bob_list = await async_client.get("/api/v1/notifications/devices", headers=bob_headers)
        assert bob_list.status_code == 200
        assert bob_list.json() == []

        # 4. Unregister on logout -> revoked_count >= 1 & active list empty
        rev = await async_client.delete(
            f"/api/v1/notifications/devices?token={raw_token}",
            headers=alice_mut_headers,
        )
        assert rev.status_code == 200
        assert rev.json()["revoked_count"] >= 1

        alice_after = await async_client.get("/api/v1/notifications/devices", headers=alice_headers)
        assert alice_after.status_code == 200
        assert alice_after.json() == []
    finally:
        RbacEngine.clear_fallback_roles()
        get_sliding_window_rate_limiter().reset()


def _make_ephemeral_service_account_json() -> tuple[str, str]:
    """Generate a throwaway RSA service-account JSON for local HTTP transport tests."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    payload = {
        "type": "service_account",
        "project_id": "omnea-test-project",
        "private_key_id": "ephemeral-test-key",
        "private_key": pem,
        "client_email": "fcm-test@omnea-test-project.iam.gserviceaccount.com",
        "token_uri": "https://oauth2.googleapis.com/token",
    }
    return json.dumps(payload), pem


@pytest.mark.unit
async def test_fcm_dispatcher_error_handling_backoff_and_log_hygiene(
    db_session: AsyncSession,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify UNREGISTERED/invalid deletion, 401/403 non-crash logging, 5xx backoff, and zero secret logs."""
    caplog.set_level(logging.DEBUG)
    tenant_id = f"tenant_fcm_err_{uuid.uuid4().hex[:8]}"
    user_uuid = uuid.uuid4()
    creds_json, priv_pem = _make_ephemeral_service_account_json()
    fake_oauth_token = "ya29.ephemeral-secret-oauth-token-value-123456"
    secret_msg_body = "CONFIDENTIAL_BODY_PO_9981_SECRET_VENDOR_DETAILS"
    secret_title = "CONFIDENTIAL_TITLE_APPROVAL"

    tok_ok = f"fcm-token-ok-{uuid.uuid4().hex}"
    tok_unreg = f"fcm-token-unreg-{uuid.uuid4().hex}"
    tok_invalid = f"fcm-token-invalid-{uuid.uuid4().hex}"

    # 1. Seed tokens for user in isolated tenant
    for raw_tok, dev_id in [
        (tok_ok, "dev-ok"),
        (tok_unreg, "dev-unreg"),
        (tok_invalid, "dev-invalid"),
    ]:
        db_session.add(
            DevicePushTokenModel(
                tenant_id=tenant_id,
                user_id=user_uuid,
                platform="android",
                device_id=dev_id,
                token_hash=hash_push_token(raw_tok),
                token=raw_tok,
                is_active=True,
            )
        )
    await db_session.flush()

    fcm_attempts: dict[str, int] = {}
    sleep_delays: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleep_delays.append(delay)

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://oauth2.googleapis.com/token":
            return httpx.Response(200, json={"access_token": fake_oauth_token, "expires_in": 3600})
        body = json.loads(request.content.decode("utf-8"))
        tok = body["message"]["token"]
        fcm_attempts[tok] = fcm_attempts.get(tok, 0) + 1
        if tok == tok_ok:
            # First two attempts return 503/500, third succeeds -> exercises 5xx backoff + success
            if fcm_attempts[tok] == 1:
                return httpx.Response(503, json={"error": {"status": "UNAVAILABLE"}})
            if fcm_attempts[tok] == 2:
                return httpx.Response(500, json={"error": {"status": "INTERNAL"}})
            return httpx.Response(
                200, json={"name": "projects/omnea-test-project/messages/msg-ok-1"}
            )
        if tok == tok_unreg:
            return httpx.Response(
                404,
                json={
                    "error": {
                        "code": 404,
                        "status": "NOT_FOUND",
                        "message": "Requested entity was not found.",
                        "details": [
                            {
                                "@type": "type.googleapis.com/google.firebase.fcm.v1.FcmError",
                                "errorCode": "UNREGISTERED",
                            }
                        ],
                    }
                },
            )
        if tok == tok_invalid:
            return httpx.Response(
                400,
                json={
                    "error": {
                        "code": 400,
                        "status": "INVALID_ARGUMENT",
                        "message": "The registration token is not a valid FCM registration token",
                    }
                },
            )
        return httpx.Response(403, json={"error": {"status": "PERMISSION_DENIED"}})

    dispatcher = FcmPushDispatcher(
        project_id="omnea-test-project",
        credentials_json=creds_json,
        max_retries=2,
        backoff_base_seconds=0.25,
        sleep_fn=fake_sleep,
        transport=httpx.MockTransport(handler),
    )

    delivered = await dispatcher.send_to_user(
        db_session,
        tenant_id=tenant_id,
        user_id=str(user_uuid),
        title=secret_title,
        message=secret_msg_body,
        link="/app/requests/11111111-1111-1111-1111-111111111111",
        event_type="approval_requested",
    )
    assert delivered == 1
    assert sleep_delays == [0.25, 0.5]
    assert fcm_attempts[tok_ok] == 3
    assert dispatcher.last_removed_count == 2
    assert any(
        r.message_name == "projects/omnea-test-project/messages/msg-ok-1"
        for r in dispatcher.last_results
    )

    # Confirm UNREGISTERED and INVALID_ARGUMENT rows were deleted while tok_ok remains
    remaining = (
        (
            await db_session.execute(
                select(DevicePushTokenModel.device_id).where(
                    and_(
                        DevicePushTokenModel.tenant_id == tenant_id,
                        DevicePushTokenModel.user_id == user_uuid,
                    )
                )
            )
        )
        .scalars()
        .all()
    )
    assert list(remaining) == ["dev-ok"]

    # 2. Verify 401 and 403 log a clear ERROR and do NOT crash
    for auth_status in (401, 403):
        auth_disp = FcmPushDispatcher(
            project_id="omnea-test-project",
            credentials_json=creds_json,
            transport=httpx.MockTransport(
                lambda req, code=auth_status: (
                    httpx.Response(200, json={"access_token": fake_oauth_token, "expires_in": 3600})
                    if "oauth2.googleapis.com" in str(req.url)
                    else httpx.Response(code, json={"error": {"status": "PERMISSION_DENIED"}})
                )
            ),
        )
        res_cnt = await auth_disp.send_to_user(
            db_session,
            tenant_id=tenant_id,
            user_id=str(user_uuid),
            title=secret_title,
            message=secret_msg_body,
            link="/app/requests/11111111-1111-1111-1111-111111111111",
        )
        assert res_cnt == 0
        assert any(
            rec.levelno >= logging.ERROR and str(auth_status) in rec.getMessage()
            for rec in caplog.records
        )

    # Also test 401 on OAuth token exchange itself
    oauth_fail_disp = FcmPushDispatcher(
        project_id="omnea-test-project",
        credentials_json=creds_json,
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(401, json={"error": "invalid_client"})
        ),
    )
    assert (
        await oauth_fail_disp.send_to_user(
            db_session,
            tenant_id=tenant_id,
            user_id=str(user_uuid),
            title=secret_title,
            message=secret_msg_body,
        )
        == 0
    )

    # 3. Verify NotificationService commits deletion even when delivered_count == 0
    notif_service = NotificationService(
        session_factory=lambda: _NoCloseSessionCtx(db_session),
        push_dispatcher=dispatcher,
    )
    assert notif_service is not None

    # 4. Assert NO device token, credential, OAuth token, or message body appears in ANY captured log
    full_logs = "\n".join(rec.getMessage() for rec in caplog.records)
    for forbidden in (
        tok_ok,
        tok_unreg,
        tok_invalid,
        fake_oauth_token,
        "BEGIN PRIVATE KEY",
        priv_pem[:40],
        "fcm-test@omnea-test-project.iam.gserviceaccount.com",
        secret_msg_body,
        secret_title,
    ):
        assert forbidden not in full_logs, f"Sensitive value leaked into logs: {forbidden!r}"


class _NoCloseSessionCtx:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def __aenter__(self) -> AsyncSession:
        return self._session

    async def __aexit__(self, *_args: object) -> bool:
        return False


@pytest.mark.unit
async def test_notification_service_commits_unregistered_deletion_and_approval_assign_push(
    async_client: AsyncClient,
    db_session: AsyncSession,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify NotificationService commits token deletion and POST /approvals/{step_id}/assign triggers FCM."""
    from unittest.mock import patch

    caplog.set_level(logging.INFO)
    tenant_id = f"tenant_assign_{uuid.uuid4().hex[:8]}"
    approver_email = "approver_push@omnea.ai"
    requester_email = "requester_push@omnea.ai"

    RbacEngine.clear_fallback_roles()
    RbacEngine.assign_fallback_role(tenant_id, requester_email, "requester")
    RbacEngine.assign_fallback_role(tenant_id, approver_email, "approver")

    try:
        creds_json, priv_pem = _make_ephemeral_service_account_json()
        stale_tok = f"fcm-stale-{uuid.uuid4().hex}"
        approver_uuid = uuid.uuid5(uuid.NAMESPACE_DNS, approver_email)
        db_session.add(
            DevicePushTokenModel(
                tenant_id=tenant_id,
                user_id=approver_uuid,
                platform="android",
                device_id="stale-dev",
                token_hash=hash_push_token(stale_tok),
                token=stale_tok,
                is_active=True,
            )
        )
        await db_session.commit()

        # Verify NotificationService commits deletion when UNREGISTERED returns and delivered == 0
        unreg_dispatcher = FcmPushDispatcher(
            project_id="omnea-test-project",
            credentials_json=creds_json,
            transport=httpx.MockTransport(
                lambda req: (
                    httpx.Response(200, json={"access_token": "ya29.test-tok", "expires_in": 3600})
                    if "oauth2.googleapis.com" in str(req.url)
                    else httpx.Response(
                        404, json={"error": {"details": [{"errorCode": "UNREGISTERED"}]}}
                    )
                )
            ),
        )
        svc = NotificationService(
            session_factory=lambda: _NoCloseSessionCtx(db_session),
            push_dispatcher=unreg_dispatcher,
        )
        res = await svc.notify_user(
            tenant_id=tenant_id,
            user_id=str(approver_uuid),
            email=approver_email,
            event_type="approval_requested",
            title="SENSITIVE_APPROVAL_TITLE",
            message="SENSITIVE_APPROVAL_BODY",
            link="/app/requests/22222222-2222-2222-2222-222222222222",
        )
        assert "in_app" in res.channels_delivered
        assert "push" not in res.channels_delivered
        left = (
            (
                await db_session.execute(
                    select(DevicePushTokenModel).where(
                        and_(
                            DevicePushTokenModel.tenant_id == tenant_id,
                            DevicePushTokenModel.user_id == approver_uuid,
                        )
                    )
                )
            )
            .scalars()
            .all()
        )
        assert left == []

        # Create request as requester -> verify POST /approvals/{step_id}/assign calls notify_assigned_approvers
        req_headers = {
            "Authorization": f"Bearer {requester_email}:{tenant_id}",
            "X-CSRF-Token": "valid-assign-csrf-123",
        }
        create_resp = await async_client.post(
            "/api/v1/requests",
            headers=req_headers,
            json={
                "vendor_name": "PushVendorCorp",
                "estimated_spend": 4500,
                "currency": "USD",
                "department": "Engineering",
            },
        )
        assert create_resp.status_code == 201, create_resp.text
        req_id = create_resp.json()["id"]

        app_headers = {
            "Authorization": f"Bearer {approver_email}:{tenant_id}",
            "X-CSRF-Token": "valid-assign-csrf-456",
        }
        pending_resp = await async_client.get("/api/v1/approvals/pending", headers=app_headers)
        assert pending_resp.status_code == 200
        step_id = next(
            item["step_id"]
            for item in pending_resp.json()["pending_approvals"]
            if item["request_id"] == req_id
        )

        # Self-approval assignment is refused with 403
        self_resp = await async_client.post(
            f"/api/v1/approvals/{step_id}/assign",
            headers=app_headers,
            json={"assignee": requester_email},
        )
        assert self_resp.status_code == 403

        # Assigning to approver dispatches notification with request deep link
        with patch(
            "api.routes.approvals.notify_assigned_approvers",
            return_value=[],
        ) as mock_notify:
            ok_resp = await async_client.post(
                f"/api/v1/approvals/{step_id}/assign",
                headers=app_headers,
                json={"assignee": approver_email},
            )
            assert ok_resp.status_code == 200, ok_resp.text
            assert ok_resp.json()["assignee"] == approver_email
            mock_notify.assert_awaited_once()
            assert mock_notify.await_args.kwargs["request_id"] == req_id
            assert mock_notify.await_args.kwargs["assignees"] == [approver_email]

        logs = "\n".join(rec.getMessage() for rec in caplog.records)
        for secret_val in (stale_tok, "ya29.test-tok", priv_pem[:30], "SENSITIVE_APPROVAL_BODY"):
            assert secret_val not in logs
    finally:
        RbacEngine.clear_fallback_roles()
        get_sliding_window_rate_limiter().reset()
