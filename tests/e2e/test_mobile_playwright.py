"""Playwright Mobile Viewport End-to-End Tests (Pixel 7 & 360px layout verification).

Covers:
1. Login & httpOnly cookie session reload (zero tokens in localStorage or URLs)
2. Role-based bottom navigation & collapsible drawer with backdrop
3. Intake Chat view (#/app/requests/new)
4. Request Detail view (#/app/requests/:id)
5. Approver Inbox (#/app/approvals) & Review/Decide modal
6. 360px/Pixel 7 zero horizontal overflow and >=44px interactive touch targets
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import urllib.request
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from playwright.async_api import Browser, Page, async_playwright

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SERVER_HOST = "127.0.0.1"


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((SERVER_HOST, 0))
        return int(s.getsockname()[1])


SERVER_PORT = _find_free_port()
BASE_URL = f"http://{SERVER_HOST}:{SERVER_PORT}"


def _wait_for_server(url: str, timeout: float = 20.0) -> bool:
    start = time.time()
    while time.time() - start < timeout:
        try:
            with urllib.request.urlopen(f"{url}/", timeout=2.0) as res:
                if res.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(0.3)
    return False


@pytest.fixture(scope="module")
def live_server() -> Iterator[str]:
    """Start isolated uvicorn server for mobile Playwright acceptance tests."""
    src_dir = REPO_ROOT / "services" / "api" / "src"
    env = os.environ.copy()
    env["PYTHONPATH"] = (
        str(src_dir)
        + os.pathsep
        + str(REPO_ROOT / "packages" / "procure_core" / "src")
        + os.pathsep
        + str(REPO_ROOT / "packages" / "procure_agents" / "src")
        + os.pathsep
        + str(REPO_ROOT / "packages" / "procure_context" / "src")
        + os.pathsep
        + str(REPO_ROOT / "services" / "workers" / "src")
        + os.pathsep
        + env.get("PYTHONPATH", "")
    )
    env["APP_ENV"] = "test"
    env["LOG_LEVEL"] = "WARNING"
    env["LLM_API_KEY"] = os.environ.get("LLM_API_KEY") or "mobile-ui-test-key"
    env["RATE_LIMIT_IP_PER_MIN"] = "1000"
    env["RATE_LIMIT_GLOBAL_PER_MIN"] = "2000"

    log_path = REPO_ROOT / ".pytest_uvicorn_mobile_playwright.log"
    log_file = open(log_path, "w", encoding="utf-8")

    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "api.main:app",
            "--host",
            SERVER_HOST,
            "--port",
            str(SERVER_PORT),
            "--log-level",
            "warning",
        ],
        cwd=str(src_dir),
        env=env,
        stdout=log_file,
        stderr=log_file,
    )

    if not _wait_for_server(BASE_URL, timeout=20.0):
        proc.terminate()
        proc.wait(timeout=5.0)
        log_file.close()
        pytest.fail(f"Uvicorn server failed to become ready at {BASE_URL}")

    yield BASE_URL

    proc.terminate()
    try:
        proc.wait(timeout=5.0)
    except subprocess.TimeoutExpired:
        proc.kill()
    log_file.close()


@pytest.fixture
async def browser_instance() -> AsyncIterator[Browser]:
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            args=["--no-sandbox"],
        )
        yield browser
        await browser.close()


async def _assert_no_horizontal_overflow(page: Page, context_label: str) -> None:
    metrics = await page.evaluate(
        """() => ({
            scrollWidth: document.documentElement.scrollWidth,
            innerWidth: window.innerWidth
        })"""
    )
    assert metrics["scrollWidth"] <= metrics["innerWidth"], (
        f"Horizontal overflow on {context_label}: "
        f"scrollWidth={metrics['scrollWidth']} > innerWidth={metrics['innerWidth']}"
    )


async def _assert_min_touch_height(page: Page, selector: str, min_px: float = 44.0) -> None:
    box = await page.locator(selector).first.bounding_box()
    assert box is not None, f"Element {selector} missing bounding box"
    assert box["height"] >= min_px, (
        f"Touch target {selector} height {box['height']:.1f}px < {min_px}px"
    )


async def _provision_tenant_and_users(base_url: str) -> dict[str, Any]:
    uid = uuid.uuid4().hex[:6]
    password = "MobilePass123!#Omnea"
    admin_email = f"mob_admin_{uid}@omnea.ai"
    requester_email = f"mob_req_{uid}@omnea.ai"
    approver_email = f"mob_appr_{uid}@omnea.ai"

    async with httpx.AsyncClient(base_url=base_url, timeout=30.0) as client:
        su = await client.post(
            "/auth/signup",
            json={
                "organization_name": f"Mobile Org {uid}",
                "full_name": "Mobile Admin",
                "email": admin_email,
                "password": password,
            },
        )
        assert su.status_code == 201, su.text
        su_data = su.json()
        await client.post(
            "/auth/verify-email",
            json={"token": su_data.get("verification_token") or "dummy"},
        )
        admin_login = await client.post(
            "/auth/login",
            json={"email": admin_email, "password": password},
        )
        assert admin_login.status_code == 200, admin_login.text
        admin_data = admin_login.json()
        admin_headers = {
            "Authorization": f"Bearer {admin_data['access_token']}",
            "X-CSRF-Token": admin_data["csrf_token"],
        }

        async def _invite_and_accept(email: str, role: str) -> dict[str, str]:
            inv = await client.post(
                "/invitations",
                headers=admin_headers,
                json={"email": email, "role": role},
            )
            assert inv.status_code == 201, inv.text
            inv_tok = inv.json().get("invitation_token") or inv.json().get("invite_token")
            acc = await client.post(
                "/invitations/accept",
                json={"token": inv_tok, "password": password, "full_name": email.split("@")[0]},
            )
            assert acc.status_code in (200, 201), acc.text
            lg = await client.post("/auth/login", json={"email": email, "password": password})
            assert lg.status_code == 200, lg.text
            ldata = lg.json()
            return {
                "email": email,
                "password": password,
                "access_token": ldata["access_token"],
                "csrf_token": ldata["csrf_token"],
            }

        req_auth = await _invite_and_accept(requester_email, "requester")
        appr_auth = await _invite_and_accept(approver_email, "approver")

        # Create a seeded request with awaiting_human approval steps for Request Detail & Approver Inbox
        req_create = await client.post(
            "/api/v1/requests",
            headers={
                "Authorization": f"Bearer {req_auth['access_token']}",
                "X-CSRF-Token": req_auth["csrf_token"],
            },
            json={
                "vendor_name": "Datadog",
                "estimated_spend": 18000,
                "currency": "USD",
                "department": "Engineering",
                "description": "Mobile E2E observability renewal",
                "justification": "Production telemetry",
            },
        )
        assert req_create.status_code == 201, req_create.text
        req_id = req_create.json()["id"]

    return {
        "requester": req_auth,
        "approver": appr_auth,
        "request_id": req_id,
    }


@pytest.mark.asyncio
async def test_pixel7_mobile_login_intake_detail_and_approver_inbox(
    live_server: str,
    browser_instance: Browser,
) -> None:
    """Verify Pixel 7 mobile UX across Login, Intake Chat, Request Detail, and Approver Inbox."""
    seeded = await _provision_tenant_and_users(live_server)
    req_auth = seeded["requester"]
    appr_auth = seeded["approver"]
    req_id = seeded["request_id"]

    async with async_playwright() as p:
        pixel_7 = dict(p.devices["Pixel 7"])

    # -------------------------------------------------------------------------
    # Part 1: Requester flow (Login -> Bottom Nav / Drawer -> Intake Chat -> Request Detail)
    # -------------------------------------------------------------------------
    req_context = await browser_instance.new_context(**pixel_7)
    page = await req_context.new_page()

    # Check viewport-fit=cover on landing page & 360px overflow guard
    await page.goto(f"{live_server}/#/login")
    await page.wait_for_selector("#login-form", timeout=15000)

    viewport_meta = await page.get_attribute('meta[name="viewport"]', "content")
    assert viewport_meta is not None and "viewport-fit=cover" in viewport_meta

    await _assert_min_touch_height(page, "#login-submit-btn", 44.0)
    await _assert_no_horizontal_overflow(page, "Pixel 7 /#/login")

    # Authenticate via Login UI
    await page.fill("#login-email", req_auth["email"])
    await page.fill("#login-password", req_auth["password"])
    await page.click("#login-submit-btn")

    await page.wait_for_selector("#mobile-bottom-nav", timeout=15000)
    await page.wait_for_selector("#mobile-menu-btn", timeout=10000)

    # Verify zero secret tokens in localStorage
    ls_check = await page.evaluate(
        """() => ({
            token: localStorage.getItem('omnea_token'),
            csrf: localStorage.getItem('omnea_csrf_token'),
            refresh: localStorage.getItem('omnea_refresh_token'),
        })"""
    )
    assert ls_check["token"] is None
    assert ls_check["csrf"] is None
    assert ls_check["refresh"] is None

    # Role-based mobile bottom navigation & >=44px targets
    bottom_nav_items = page.locator(".mobile-bottom-nav-item")
    assert await bottom_nav_items.count() >= 3
    await _assert_min_touch_height(page, ".mobile-bottom-nav-item", 44.0)
    await _assert_min_touch_height(page, "#mobile-menu-btn", 44.0)

    # Open & close collapsible navigation drawer
    await page.click("#mobile-menu-btn")
    await page.wait_for_selector("#app-sidebar.mobile-open", timeout=5000)
    await page.wait_for_selector("#sidebar-backdrop.is-open", timeout=5000)
    await page.click("#sidebar-backdrop")
    await page.wait_for_function(
        "() => !document.getElementById('app-sidebar')?.classList.contains('mobile-open')"
    )

    # Navigate to Intake Chat (#/app/requests/new)
    await page.click('.mobile-bottom-nav-item[data-path="/app/requests/new"]')
    await page.wait_for_selector("#intake-stepper", timeout=15000)
    await page.wait_for_selector("#chat-input-field", timeout=15000)
    await _assert_min_touch_height(page, "#attach-file-btn", 44.0)
    await _assert_min_touch_height(page, "#chat-send-btn", 44.0)
    await _assert_no_horizontal_overflow(page, "Pixel 7 /#/app/requests/new")

    # Verify 360px narrow screen layout also has zero horizontal overflow
    await page.set_viewport_size({"width": 360, "height": 780})
    await page.fill("#chat-input-field", "Datadog 18k USD/year")
    await _assert_no_horizontal_overflow(page, "360px /#/app/requests/new")

    # Restore Pixel 7 dimensions & inspect Request Detail (#/app/requests/<id>)
    await page.set_viewport_size(pixel_7["viewport"])
    await page.goto(f"{live_server}/#/app/requests/{req_id}")
    await page.wait_for_selector(".request-detail-grid", timeout=15000)
    await page.wait_for_selector(".timeline-container", timeout=10000)
    detail_text = await page.inner_text("#app-content-area")
    assert "Finance Review" in detail_text
    assert "BUDGET CHECK" in detail_text.upper()
    await _assert_min_touch_height(page, "#refresh-detail-btn", 44.0)
    await _assert_no_horizontal_overflow(page, "Pixel 7 Request Detail")

    # Verify request detail grid stacks single-column cleanly on mobile (budget below reviewers)
    is_stacked = await page.evaluate(
        """() => {
            const g = document.querySelector('.request-detail-grid');
            if (!g || g.children.length < 2) return false;
            const c0 = g.children[0].getBoundingClientRect();
            const c1 = g.children[1].getBoundingClientRect();
            return c1.top >= c0.bottom - 2;
        }"""
    )
    assert is_stacked, "Expected .request-detail-grid to stack into single column on mobile"

    # Verify page reload rehydrates authenticated session via httpOnly cookie without localStorage tokens
    await page.reload()
    await page.wait_for_selector(".request-detail-grid", timeout=15000)
    await req_context.close()

    # -------------------------------------------------------------------------
    # Part 2: Approver flow (Pixel 7 Login -> Approver Inbox -> Review & Decide)
    # -------------------------------------------------------------------------
    appr_context = await browser_instance.new_context(**pixel_7)
    appr_page = await appr_context.new_page()

    await appr_page.goto(f"{live_server}/#/login")
    await appr_page.wait_for_selector("#login-form", timeout=15000)
    await appr_page.fill("#login-email", appr_auth["email"])
    await appr_page.fill("#login-password", appr_auth["password"])
    await appr_page.click("#login-submit-btn")
    await appr_page.wait_for_selector("#mobile-bottom-nav", timeout=15000)

    # Role-based bottom nav for approver shows Inbox tab
    await appr_page.wait_for_selector(
        '.mobile-bottom-nav-item[data-path="/app/approvals"]', timeout=10000
    )
    await appr_page.click('.mobile-bottom-nav-item[data-path="/app/approvals"]')

    await appr_page.wait_for_selector(".btn-review-decide", timeout=15000)
    await _assert_min_touch_height(appr_page, "#refresh-inbox-btn", 44.0)
    await _assert_min_touch_height(appr_page, ".btn-review-decide", 44.0)
    await _assert_no_horizontal_overflow(appr_page, "Pixel 7 Approver Inbox")

    # Open Review & Decide modal and submit approval
    await appr_page.locator(".btn-review-decide").first.click()
    await appr_page.wait_for_selector(".modal-backdrop.is-open", timeout=10000)
    await appr_page.wait_for_selector("#modal-decision-reason", timeout=10000)
    await appr_page.wait_for_timeout(300)
    await appr_page.fill("#modal-decision-reason", "Approved on mobile Pixel 7 E2E check")
    approve_btn = appr_page.locator(".modal-footer button", has_text="Approve")
    box = await approve_btn.bounding_box()
    assert box is not None and box["height"] >= 44.0
    await _assert_no_horizontal_overflow(appr_page, "Pixel 7 Review & Decide Modal")
    await approve_btn.click()
    await appr_page.wait_for_function(
        "() => !document.querySelector('.modal-backdrop.is-open')",
        timeout=15000,
    )

    await appr_context.close()


@pytest.mark.asyncio
async def test_mobile_step3_push_biometric_and_native_file_picker(
    live_server: str,
    browser_instance: Browser,
) -> None:
    """Verify Step 3 WebView bridges: Push opt-in/revocation, Biometric fail-closed gate, and Native File Picker."""
    assert live_server
    seed = await _provision_tenant_and_users(live_server)
    req_auth = seed["requester"]

    pixel_7 = {
        "viewport": {"width": 412, "height": 915},
        "device_scale_factor": 2.625,
        "is_mobile": True,
        "has_touch": True,
    }
    ctx = await browser_instance.new_context(**pixel_7)
    await ctx.add_init_script(
        """
        (() => {
          const secureStore = JSON.parse(sessionStorage.getItem('__mock_secure_store') || '{}');
          const pushListeners = {};
          window.__mockStep3 = {
            get bioFail() { return sessionStorage.getItem('__mock_bio_fail') === '1'; },
            set bioFail(v) { sessionStorage.setItem('__mock_bio_fail', v ? '1' : '0'); },
            bioVerifyCalls: 0,
            filePickCalls: 0,
            pushRemoved: false
          };
          window.Capacitor = {
            isNativePlatform: () => true,
            getPlatform: () => 'android',
            Plugins: {
              SecureStoragePlugin: {
                get: async ({ key }) => {
                  if (!(key in secureStore)) throw new Error('Item with given key does not exist');
                  return { value: secureStore[key] };
                },
                set: async ({ key, value }) => {
                  secureStore[key] = value;
                  sessionStorage.setItem('__mock_secure_store', JSON.stringify(secureStore));
                  return { value: true };
                },
                remove: async ({ key }) => {
                  delete secureStore[key];
                  sessionStorage.setItem('__mock_secure_store', JSON.stringify(secureStore));
                  return { value: true };
                }
              },
              NativeBiometric: {
                isAvailable: async () => ({ isAvailable: true, biometryType: 2 }),
                verifyIdentity: async () => {
                  window.__mockStep3.bioVerifyCalls += 1;
                  if (window.__mockStep3.bioFail) {
                    throw new Error('Biometric cancelled by user');
                  }
                }
              },
              PushNotifications: {
                checkPermissions: async () => ({ receive: 'prompt' }),
                requestPermissions: async () => ({ receive: 'granted' }),
                register: async () => {
                  setTimeout(() => {
                    (pushListeners.registration || []).forEach(fn =>
                      fn({ value: 'fcm-playwright-step3-token-0123456789' })
                    );
                  }, 25);
                },
                addListener: (evt, fn) => {
                  if (!pushListeners[evt]) pushListeners[evt] = [];
                  pushListeners[evt].push(fn);
                },
                removeAllListeners: async () => {
                  window.__mockStep3.pushRemoved = true;
                }
              },
              FilePicker: {
                pickFiles: async () => {
                  window.__mockStep3.filePickCalls += 1;
                  return {
                    files: [{
                      name: 'vendor_quote_android.pdf',
                      mimeType: 'application/pdf',
                      size: 24,
                      data: btoa('%PDF-1.4 mobile mock pdf')
                    }]
                  };
                }
              }
            }
          };
          window.__dispatchMockPushTap = (link) => {
            (pushListeners.pushNotificationActionPerformed || []).forEach(fn =>
              fn({ notification: { data: { link } } })
            );
          };
        })();
        """
    )

    page = await ctx.new_page()
    await page.goto(f"{live_server}/#/login")
    await page.wait_for_selector("#login-form", timeout=15000)
    await page.fill("#login-email", req_auth["email"])
    await page.fill("#login-password", req_auth["password"])
    await page.click("#login-submit-btn")
    await page.wait_for_selector("#mobile-bottom-nav", timeout=15000)

    # 1. Open Mobile Security & Alerts modal -> enable Push + Biometric Unlock
    await page.click("#user-menu-btn")
    await page.wait_for_selector("#menu-device-security-btn", timeout=5000)
    await page.click("#menu-device-security-btn")
    await page.wait_for_selector("#push-optin-btn", timeout=5000)

    async with page.expect_response(
        lambda r: (
            "/api/v1/notifications/devices" in r.url
            and r.request.method == "POST"
            and r.status == 201
        ),
        timeout=10000,
    ):
        await page.click("#push-optin-btn")

    # Enable biometric unlock (triggers verifyIdentity)
    await page.click("#biometric-unlock-toggle")
    await page.wait_for_function("() => window.__mockStep3.bioVerifyCalls >= 1", timeout=5000)
    await page.click(".modal-footer button")
    await page.wait_for_function("() => !document.querySelector('.modal-backdrop.is-open')")

    # Verify push tap deep link sanitization & navigation
    await page.evaluate("() => window.__dispatchMockPushTap('/app/requests')")
    await page.wait_for_function(
        "() => window.location.hash.includes('/app/requests')", timeout=5000
    )

    # 2. Biometric fail-closed cold reload check
    await page.evaluate("() => { window.__mockStep3.bioFail = true; }")
    await page.reload()
    await page.wait_for_selector("#login-form", timeout=15000)

    # Succeed on biometric -> cold reload on /app unlocks Keystore session
    await page.evaluate(
        "() => { window.__mockStep3.bioFail = false; window.location.hash = '#/app'; }"
    )
    await page.reload()
    await page.wait_for_selector("#mobile-bottom-nav", timeout=15000)

    # 3. Native File Picker on Intake Chat (#/app/requests/new)
    await page.click('.mobile-bottom-nav-item[data-path="/app/requests/new"]')
    await page.wait_for_selector("#attach-file-btn", timeout=15000)
    await page.click("#attach-file-btn")
    await page.wait_for_selector(".chat-attachment-pill", timeout=5000)
    pill_text = await page.inner_text(".chat-attachment-pill")
    assert "vendor_quote_android.pdf" in pill_text
    assert await page.evaluate("() => window.__mockStep3.filePickCalls") == 1

    # 4. Logout revokes registered push device token via DELETE /api/v1/notifications/devices
    await page.click("#user-menu-btn")
    async with page.expect_response(
        lambda r: (
            "/api/v1/notifications/devices" in r.url
            and r.request.method == "DELETE"
            and r.status == 200
        ),
        timeout=10000,
    ):
        await page.click("#menu-logout-btn")
    await page.wait_for_selector("#login-form", timeout=15000)
    assert await page.evaluate("() => window.__mockStep3.pushRemoved") is True

    await ctx.close()


@pytest.mark.asyncio
async def test_mobile_no_api_call_on_stale_or_expired_token_without_refresh(
    live_server: str,
    browser_instance: Browser,
) -> None:
    """Verify proactive refresh prevents any /api/v1/* call from firing with an expired/stale JWT."""
    assert live_server
    seed = await _provision_tenant_and_users(live_server)
    req_auth = seed["requester"]

    ctx = await browser_instance.new_context(viewport={"width": 412, "height": 915}, is_mobile=True)
    await ctx.add_init_script(
        """
        (() => {
          const store = JSON.parse(sessionStorage.getItem('__stale_secure_store') || '{}');
          window.Capacitor = {
            isNativePlatform: () => true,
            getPlatform: () => 'android',
            Plugins: {
              SecureStoragePlugin: {
                get: async ({ key }) => {
                  if (!(key in store)) throw new Error('Item with given key does not exist');
                  return { value: store[key] };
                },
                set: async ({ key, value }) => {
                  store[key] = value;
                  sessionStorage.setItem('__stale_secure_store', JSON.stringify(store));
                  return { value: true };
                },
                remove: async ({ key }) => {
                  delete store[key];
                  sessionStorage.setItem('__stale_secure_store', JSON.stringify(store));
                  return { value: true };
                }
              }
            }
          };
        })();
        """
    )

    page = await ctx.new_page()
    await page.goto(f"{live_server}/#/login")
    await page.wait_for_selector("#login-form", timeout=15000)
    await page.fill("#login-email", req_auth["email"])
    await page.fill("#login-password", req_auth["password"])
    async with page.expect_response(
        lambda r: "/api/v1/requests" in r.url and r.status == 200, timeout=15000
    ):
        await page.click("#login-submit-btn")
    await page.wait_for_selector("#mobile-bottom-nav", timeout=15000)
    # Allow initial post-login requests (e.g. /events/ticket) to settle before recording reload traffic
    await page.wait_for_timeout(300)

    # Craft an expired JWT (exp = now - 300s) and store it inside Keystore session
    expired_jwt = await page.evaluate(
        """() => {
          const b64 = (obj) => btoa(JSON.stringify(obj)).replace(/=/g, '').replace(/\\+/g, '-').replace(/\\//g, '_');
          const hdr = b64({ alg: 'HS256', typ: 'JWT' });
          const body = b64({ sub: 'stale-user', exp: Math.floor(Date.now() / 1000) - 300 });
          return `${hdr}.${body}.stale_sig`;
        }"""
    )

    # Record all requests/responses during cold-relaunch & in-session navigation
    observed_events: list[tuple[str, str, int | None, str]] = []
    page.on(
        "response",
        lambda r: observed_events.append(
            (r.request.method, r.url, r.status, r.request.headers.get("authorization", ""))
        ),
    )

    # Case 1: Cold reload when Keystore contains expired accessToken -> /auth/refresh BEFORE /api/v1/*
    await page.evaluate(
        f"""async () => {{
          const raw = await window.Capacitor.Plugins.SecureStoragePlugin.get({{ key: 'omnea_auth_session' }});
          const parsed = JSON.parse(raw.value);
          parsed.accessToken = {expired_jwt!r};
          await window.Capacitor.Plugins.SecureStoragePlugin.set({{
            key: 'omnea_auth_session',
            value: JSON.stringify(parsed)
          }});
          window.history.replaceState(null, '', '#/app/requests');
        }}"""
    )
    observed_events.clear()
    await page.reload()
    await page.wait_for_selector(".data-table", timeout=15000)

    doc_idx = next(
        (
            i
            for i, e in enumerate(observed_events)
            if e[0] == "GET" and e[1].rstrip("/") == live_server.rstrip("/")
        ),
        0,
    )
    reload_events = observed_events[doc_idx:]
    api_reqs = [e for e in reload_events if "/api/v1/" in e[1]]
    refresh_idx = next((i for i, e in enumerate(reload_events) if "/auth/refresh" in e[1]), None)
    first_api_idx = next((i for i, e in enumerate(reload_events) if "/api/v1/" in e[1]), None)
    assert refresh_idx is not None, f"Expected /auth/refresh on stale cold reload: {reload_events}"
    assert first_api_idx is not None and refresh_idx < first_api_idx, (
        f"/auth/refresh must complete BEFORE any /api/v1/ call: {reload_events}"
    )
    assert all(expired_jwt not in e[3] for e in api_reqs), (
        f"Expired JWT sent to /api/v1: {api_reqs}"
    )
    assert all(e[2] != 401 for e in api_reqs), f"Unexpected 401 response on /api/v1: {api_reqs}"

    # Case 2: In-session token becomes stale -> clicking Requests refreshes proactively before GET /api/v1/requests
    observed_events.clear()
    await page.evaluate(
        f"""() => {{
          window.__omnea.state._state.token = {expired_jwt!r};
        }}"""
    )
    async with page.expect_response(
        lambda r: "/api/v1/requests" in r.url and r.status == 200, timeout=15000
    ):
        await page.click("#refresh-requests-btn")

    in_sess_refresh_idx = next(
        (i for i, e in enumerate(observed_events) if "/auth/refresh" in e[1]), None
    )
    in_sess_req_idx = next(
        (i for i, e in enumerate(observed_events) if "/api/v1/requests" in e[1]), None
    )
    assert in_sess_refresh_idx is not None, f"Expected proactive /auth/refresh: {observed_events}"
    assert in_sess_req_idx is not None and in_sess_refresh_idx < in_sess_req_idx
    assert all(
        expired_jwt not in e[3] and e[2] != 401 for e in observed_events if "/api/v1/" in e[1]
    )

    await ctx.close()


@pytest.mark.asyncio
async def test_mobile_privacy_public_deletion_and_inapp_deletion_flow(
    live_server: str,
    browser_instance: Browser,
) -> None:
    """Verify hosted /privacy, hosted /account-deletion, and in-app account deletion work live on mobile viewport."""
    assert live_server
    seed = await _provision_tenant_and_users(live_server)
    req_auth = seed["requester"]

    ctx = await browser_instance.new_context(viewport={"width": 412, "height": 915}, is_mobile=True)
    page = await ctx.new_page()

    # 1. Public /privacy URL live & mobile responsive
    await page.goto(f"{live_server}/privacy")
    await page.wait_for_selector("h1", timeout=10000)
    assert "Omnea Privacy Policy" in await page.inner_text("h1")
    overflow = await page.evaluate("() => document.documentElement.scrollWidth > window.innerWidth")
    assert overflow is False

    # 2. Public /account-deletion URL live (Option 2 credential deletion on approver user)
    app_auth = seed["approver"]
    await page.goto(f"{live_server}/account-deletion")
    await page.wait_for_selector("#public-delete-creds-form", timeout=10000)
    await page.fill("#del-cred-email", app_auth["email"])
    await page.fill("#del-cred-password", app_auth["password"])
    await page.fill("#del-cred-confirm", "DELETE")
    await page.click("#del-cred-submit-btn")
    await page.wait_for_selector("#deletion-status-banner", timeout=10000)
    banner_txt = await page.inner_text("#deletion-status-banner")
    assert "permanently deleted" in banner_txt.lower()

    # 3. In-app account deletion flow via User Menu -> #/app/account-deletion
    await page.goto(f"{live_server}/#/login")
    await page.wait_for_selector("#login-form", timeout=10000)
    await page.fill("#login-email", req_auth["email"])
    await page.fill("#login-password", req_auth["password"])
    await page.click("#login-submit-btn")
    await page.wait_for_selector("#user-menu-btn", timeout=15000)

    await page.click("#user-menu-btn")
    await page.wait_for_selector("#menu-account-deletion-btn", timeout=5000)
    await page.click("#menu-account-deletion-btn")
    await page.wait_for_selector("#inapp-account-delete-form", timeout=10000)

    await page.fill("#inapp-del-password", req_auth["password"])
    await page.fill("#inapp-del-confirm", "DELETE")
    await page.click("#inapp-del-submit-btn")
    await page.wait_for_selector("#login-form", timeout=15000)

    # Deleted user can no longer authenticate
    async with httpx.AsyncClient(base_url=live_server, timeout=10.0) as client:
        relogin = await client.post(
            "/auth/login",
            json={"email": req_auth["email"], "password": req_auth["password"]},
        )
        assert relogin.status_code == 401

    await ctx.close()


@pytest.mark.timeout(90)
@pytest.mark.asyncio
async def test_mobile_connection_error_screen_offline_cache_and_resume_refresh(
    live_server: str,
    browser_instance: Browser,
) -> None:
    """Verify connection-error card (host + errorType + Retry), cold offline Keystore read-only cache, and resume refresh."""
    assert live_server
    seed = await _provision_tenant_and_users(live_server)
    req_auth = seed["requester"]

    # Seed one real procurement request so mobile read-cache gets populated
    async with httpx.AsyncClient(base_url=live_server, timeout=15.0) as client:
        c_resp = await client.post(
            "/api/v1/requests",
            headers={
                "Authorization": f"Bearer {req_auth['access_token']}",
                "X-CSRF-Token": req_auth["csrf_token"],
            },
            json={
                "vendor_name": "OfflineResilientVendor",
                "estimated_spend": 2500,
                "currency": "USD",
                "department": "Engineering",
            },
        )
        assert c_resp.status_code == 201, c_resp.text
        req_id = c_resp.json()["id"]

    ctx = await browser_instance.new_context(viewport={"width": 412, "height": 915}, is_mobile=True)
    # Stub Capacitor SecureStoragePlugin backed by Playwright context-scoped JS map (simulating Android Keystore)
    await ctx.add_init_script(
        """
        window.__keystoreMock = window.__keystoreMock || {};
        if (window.name && window.name.startsWith('__OMNEA_KS__:')) {
          try {
            window.__keystoreMock = JSON.parse(window.name.slice('__OMNEA_KS__:'.length));
          } catch {}
        }
        window.Capacitor = {
          isNativePlatform: () => false,
          Plugins: {
            SecureStoragePlugin: {
              get: async ({ key }) => ({ value: window.__keystoreMock[key] || null }),
              set: async ({ key, value }) => {
                window.__keystoreMock[key] = value;
                window.name = '__OMNEA_KS__:' + JSON.stringify(window.__keystoreMock);
              },
              remove: async ({ key }) => {
                delete window.__keystoreMock[key];
                window.name = '__OMNEA_KS__:' + JSON.stringify(window.__keystoreMock);
              }
            }
          }
        };
        """
    )

    page = await ctx.new_page()
    await page.goto(f"{live_server}/#/login")
    await page.wait_for_selector("#login-form", timeout=10000)
    await page.fill("#login-email", req_auth["email"])
    await page.fill("#login-password", req_auth["password"])
    await page.click("#login-submit-btn")
    await page.wait_for_selector("#user-menu-btn", timeout=15000)

    # Load Requests list online to populate cached read-only snapshot
    await page.goto(f"{live_server}/#/app/requests")
    await page.wait_for_selector("text=OfflineResilientVendor", timeout=15000)

    # Make token stale to verify cold offline launch + failed network doesn't log user out
    import base64
    import json as _json

    expired_payload = (
        base64.urlsafe_b64encode(
            _json.dumps({"sub": "stale", "exp": 1_700_000_000}).encode("utf-8")
        )
        .decode("ascii")
        .rstrip("=")
    )
    # Wait until async Keystore persistence completes before simulating stale token + offline launch
    await page.wait_for_function(
        "() => Boolean(window.__keystoreMock && window.__keystoreMock['omnea_auth_session'])",
        timeout=10000,
    )
    stale_jwt = f"eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.{expired_payload}.sig"
    await page.evaluate(
        f"""() => {{
          const stored = JSON.parse(window.__keystoreMock['omnea_auth_session'] || '{{}}');
          stored.accessToken = {stale_jwt!r};
          window.__keystoreMock['omnea_auth_session'] = JSON.stringify(stored);
          window.name = '__OMNEA_KS__:' + JSON.stringify(window.__keystoreMock);
        }}"""
    )

    # Simulate network unavailable during cold launch
    async def abort_api(route) -> None:
        await route.abort("internetdisconnected")

    await page.route("**/api/**", abort_api)
    await page.route("**/auth/**", abort_api)
    await page.route("**/health", abort_api)

    await page.reload()
    # Cold start restores Keystore session, renders cached data read-only, shows offline banner, disables submit
    await page.wait_for_selector("#global-offline-banner", timeout=15000)
    banner_text = await page.inner_text("#global-offline-banner")
    assert "Read-only offline mode" in banner_text
    assert "127.0.0.1" in banner_text
    assert req_auth["access_token"] not in banner_text
    await page.wait_for_selector("text=OfflineResilientVendor", timeout=10000)
    new_req_classes = await page.get_attribute("#btn-new-request", "class") or ""
    assert "disabled" in new_req_classes

    # Navigate to Request Detail (uncached) while offline -> shows connection-error card with host + error type + Retry
    await page.goto(f"{live_server}/#/app/requests/{req_id}")
    await page.wait_for_selector(".connection-error-card", timeout=15000)
    card_text = await page.inner_text(".connection-error-card")
    assert "Host: 127.0.0.1" in card_text
    assert "Error:" in card_text
    assert "Retry" in card_text
    assert req_auth["access_token"] not in card_text

    # Restore network and click Retry -> probe succeeds, refreshes stale token on resume without logging out
    await page.unroute("**/api/**", abort_api)
    await page.unroute("**/auth/**", abort_api)
    await page.unroute("**/health", abort_api)
    await page.click("#connection-retry-btn")
    await page.wait_for_selector("#detail-subtitle", timeout=15000)
    await page.wait_for_function(
        "() => (document.getElementById('detail-subtitle')?.textContent || '').includes('OfflineResilientVendor')",
        timeout=15000,
    )
    # Offline banner hides once connectivity is restored
    banner_display = await page.evaluate(
        "() => getComputedStyle(document.getElementById('global-offline-banner')).display"
    )
    assert banner_display == "none"
    # Session stayed authenticated (not kicked to /login) and token was refreshed
    current_token = await page.evaluate("() => window.__omnea.state.getToken()")
    assert current_token and current_token != stale_jwt

    await ctx.close()
