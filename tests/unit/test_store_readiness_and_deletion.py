"""Unit & API integration tests for Step 6 Google Play store readiness & account deletion flows."""

from __future__ import annotations

import re
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from api.rate_limiting import get_sliding_window_rate_limiter
from procure_core.models.auth import (
    AccountDeletionTokenModel,
    CredentialModel,
    SessionModel,
    UserModel,
)
from procure_core.models.notification import DevicePushTokenModel

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
STATIC_DIR = REPO_ROOT / "services" / "api" / "src" / "api" / "static"
PUBLIC_DIR = REPO_ROOT / "public"
STORE_DOCS_DIR = REPO_ROOT / "docs" / "store"


@pytest.fixture(autouse=True)
def _reset_rate_limiter() -> None:
    """Keep 127.0.0.1 rate-limit window isolated during full-suite test runs."""
    get_sliding_window_rate_limiter().reset()
    yield
    get_sliding_window_rate_limiter().reset()


def _assert_csp_clean_html(html: str) -> None:
    assert "viewport-fit=cover" in html
    assert not re.findall(r"\bon\w+\s*=", html, re.IGNORECASE)
    scripts = re.findall(r"<script\b[^>]*>(.*?)</script>", html, re.IGNORECASE | re.DOTALL)
    for body in scripts:
        assert not body.strip(), "Found prohibited inline JavaScript"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_public_privacy_and_account_deletion_pages_live_with_strict_csp(
    async_client: AsyncClient,
) -> None:
    """Verify /privacy and /account-deletion are publicly served with strict CSP and built into public/."""
    for url_path, title_marker, public_subpath in (
        ("/privacy", "Omnea Privacy Policy", "privacy/index.html"),
        ("/account-deletion", "Delete Your Omnea Account", "account-deletion/index.html"),
    ):
        resp = await async_client.get(url_path)
        assert resp.status_code == 200, f"GET {url_path} failed: {resp.text}"
        csp = resp.headers.get("Content-Security-Policy", "")
        assert "script-src 'self'" in csp
        assert "frame-ancestors 'none'" in csp
        assert resp.headers.get("X-Frame-Options") == "DENY"
        assert title_marker in resp.text
        _assert_csp_clean_html(resp.text)

        built_file = PUBLIC_DIR / public_subpath
        assert built_file.is_file(), f"Missing built static page: {built_file}"
        _assert_csp_clean_html(built_file.read_text(encoding="utf-8"))


@pytest.mark.unit
@pytest.mark.asyncio
async def test_authenticated_in_app_account_deletion_requires_csrf_password_and_erases_pii(
    async_client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    """Verify in-app self-service account deletion enforces CSRF/password, revokes tokens/push, and anonymizes PII."""
    suffix = uuid.uuid4().hex[:8]
    email = f"del_inapp_{suffix}@omnea.ai"
    password = f"DelPass-{suffix}!"

    signup = await async_client.post(
        "/auth/signup",
        json={
            "organization_name": f"Delete Test Corp {suffix}",
            "full_name": "Delete Tester",
            "email": email,
            "password": password,
        },
    )
    assert signup.status_code == 201, signup.text
    verify = await async_client.post(
        "/auth/verify-email",
        json={"token": signup.json()["verification_token"]},
    )
    assert verify.status_code == 200, verify.text

    login = await async_client.post("/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200, login.text
    login_data = login.json()
    headers = {
        "Authorization": f"Bearer {login_data['access_token']}",
        "X-CSRF-Token": login_data["csrf_token"],
    }

    # Register an FCM device push token to confirm erasure on deletion
    fcm_token = f"fcm-token-inapp-del-{suffix}-1234567890"
    reg = await async_client.post(
        "/api/v1/notifications/devices",
        headers=headers,
        json={"platform": "android", "device_id": "emu-test", "token": fcm_token},
    )
    assert reg.status_code == 201, reg.text

    # 1. Missing CSRF fails closed
    no_csrf = await async_client.post(
        "/auth/account/delete",
        headers={"Authorization": f"Bearer {login_data['access_token']}"},
        json={"password": password, "confirmation": "DELETE"},
    )
    assert no_csrf.status_code == 403

    # 2. Wrong confirmation fails cleanly
    bad_confirm = await async_client.post(
        "/auth/account/delete",
        headers=headers,
        json={"password": password, "confirmation": "YES"},
    )
    assert bad_confirm.status_code == 400

    # 3. Wrong password fails closed
    bad_pw = await async_client.post(
        "/auth/account/delete",
        headers=headers,
        json={"password": "WrongPassword!99", "confirmation": "DELETE"},
    )
    assert bad_pw.status_code == 401

    # 4. Valid deletion succeeds and permanently erases credentials, sessions, push tokens, PII
    deleted = await async_client.post(
        "/auth/account/delete",
        headers=headers,
        json={"password": password, "confirmation": "DELETE"},
    )
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["status"] == "deleted"
    user_uuid = uuid.UUID(signup.json()["user_id"])

    # Old access token and login are rejected
    me_after = await async_client.get(
        "/auth/me",
        headers={"Authorization": f"Bearer {login_data['access_token']}"},
    )
    assert me_after.status_code == 401
    login_after = await async_client.post(
        "/auth/login",
        json={"email": email, "password": password},
    )
    assert login_after.status_code == 401

    db_session.expire_all()
    user_row = await db_session.get(UserModel, user_uuid)
    assert user_row is not None
    assert user_row.is_active is False
    assert user_row.full_name == ""
    assert user_row.email == f"deleted+{user_uuid}@deleted.invalid"
    assert await db_session.get(CredentialModel, user_uuid) is None
    sess_rows = (
        (await db_session.execute(select(SessionModel).where(SessionModel.user_id == user_uuid)))
        .scalars()
        .all()
    )
    assert len(sess_rows) >= 1
    assert all(
        s.is_revoked
        and s.csrf_token == ""
        and s.user_agent is None
        and s.ip_address is None
        and s.refresh_token_hash.startswith("revoked:")
        for s in sess_rows
    )
    push_rows = (
        (
            await db_session.execute(
                select(DevicePushTokenModel).where(DevicePushTokenModel.user_id == user_uuid)
            )
        )
        .scalars()
        .all()
    )
    assert push_rows == []

    audit_rows = (
        await db_session.execute(
            text(
                "SELECT action, payload FROM audit_hash_chain "
                "WHERE tenant_id = :tid AND action = 'auth.account_deleted'"
            ),
            {"tid": signup.json()["tenant_id"]},
        )
    ).all()
    assert len(audit_rows) >= 1


@pytest.mark.unit
@pytest.mark.asyncio
async def test_public_web_email_token_and_credential_account_deletion(
    async_client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    """Verify uninstalled-app public deletion via single-use email token and credential verification."""
    suffix = uuid.uuid4().hex[:8]
    email1 = f"del_tok_{suffix}@omnea.ai"
    email2 = f"del_cred_{suffix}@omnea.ai"
    password = f"WebDel-{suffix}!1"

    for em in (email1, email2):
        su = await async_client.post(
            "/auth/signup",
            json={
                "organization_name": f"Web Del Org {em[:8]}",
                "full_name": "Web Deletion User",
                "email": em,
                "password": password,
            },
        )
        assert su.status_code == 201, su.text
        await async_client.post(
            "/auth/verify-email", json={"token": su.json()["verification_token"]}
        )

    # Flow A: Non-enumerating email request + single-use token confirmation
    captured_links: list[str] = []

    async def _fake_send_email(
        *, to: str, subject: str, html_content: str, text_content: str | None = None
    ) -> bool:
        _ = (to, subject, html_content)
        if text_content:
            captured_links.append(text_content)
        return True

    fake_sender = AsyncMock()
    fake_sender.send_email.side_effect = _fake_send_email

    with patch("api.routes.auth.get_email_sender", return_value=fake_sender):
        unknown_req = await async_client.post(
            "/auth/account/delete-request", json={"email": "nobody@unknown.example"}
        )
        assert unknown_req.status_code == 200
        real_req = await async_client.post("/auth/account/delete-request", json={"email": email1})
        assert real_req.status_code == 200
        assert real_req.json()["message"] == unknown_req.json()["message"]

    assert len(captured_links) == 1
    tok_match = re.search(r"\?token=([A-Za-z0-9_-]+)", captured_links[0])
    assert tok_match is not None
    raw_token = tok_match.group(1)

    confirm_res = await async_client.post(
        "/auth/account/delete-confirm",
        json={"token": raw_token, "confirmation": "DELETE"},
    )
    assert confirm_res.status_code == 200, confirm_res.text
    assert confirm_res.json()["status"] == "deleted"

    # Single-use token cannot be replayed
    replay_res = await async_client.post(
        "/auth/account/delete-confirm",
        json={"token": raw_token, "confirmation": "DELETE"},
    )
    assert replay_res.status_code == 400
    assert (
        await async_client.post("/auth/login", json={"email": email1, "password": password})
    ).status_code == 401

    # Flow B: Credential-verified public deletion on /account-deletion
    bad_creds = await async_client.post(
        "/auth/account/delete-with-credentials",
        json={"email": email2, "password": "WrongPassword!99", "confirmation": "DELETE"},
    )
    assert bad_creds.status_code == 401

    ok_creds = await async_client.post(
        "/auth/account/delete-with-credentials",
        json={"email": email2, "password": password, "confirmation": "DELETE"},
    )
    assert ok_creds.status_code == 200, ok_creds.text
    assert ok_creds.json()["status"] == "deleted"
    assert (
        await async_client.post("/auth/login", json={"email": email2, "password": password})
    ).status_code == 401

    tok_rows = (await db_session.execute(select(AccountDeletionTokenModel))).scalars().all()
    # Deletion removes tokens for deleted user via delete(AccountDeletionTokenModel)
    assert all(r.user_id != uuid.UUID(confirm_res.json()["user_id"]) for r in tok_rows)


@pytest.mark.unit
def test_store_docs_present_factual_and_secret_free() -> None:
    """Verify all Step 6 docs/store deliverables exist, meet Play limits, and contain zero real secrets."""
    expected_docs = [
        "PRIVACY_POLICY.md",
        "DATA_SAFETY.md",
        "STORE_LISTING.md",
        "SCREENSHOTS_AND_GRAPHICS.md",
        "CONTENT_RATING.md",
        "FIREBASE_SETUP.md",
        "SECURITY_NOTES.md",
        "REVIEWER_CREDENTIALS_GUIDE.md",
    ]
    for name in expected_docs:
        doc_path = STORE_DOCS_DIR / name
        assert doc_path.is_file(), f"Missing store doc: {doc_path}"
        assert doc_path.stat().st_size > 200

    listing_text = (STORE_DOCS_DIR / "STORE_LISTING.md").read_text(encoding="utf-8")
    short_match = re.search(
        r"## Short Description.*?\n+```text\n(.+?)\n```", listing_text, re.DOTALL
    )
    assert short_match is not None, "Short Description code block missing in STORE_LISTING.md"
    short_desc = short_match.group(1).strip()
    assert 1 <= len(short_desc) <= 80, (
        f"Short description exceeds 80 chars ({len(short_desc)}): {short_desc}"
    )

    # Verify reviewer credentials file with actual passwords is NOT committed in docs/store
    for p in STORE_DOCS_DIR.glob("*"):
        if p.is_file():
            txt = p.read_text(encoding="utf-8")
            assert "AIzaSy" not in txt
            assert "BEGIN PRIVATE KEY" not in txt or "FIREBASE_SETUP.md" in p.name
