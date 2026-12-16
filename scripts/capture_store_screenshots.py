"""Capture the 5 real Google Play phone screenshots from the Android Emulator and render the 1024x500 feature graphic.

Keeps FLAG_SECURE completely intact in MainActivity.java by capturing the emulator display
framebuffer via `adb -s <serial> emu screenrecord screenshot <path>`.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "scripts"))
sys.path.insert(0, str(REPO_ROOT / "tests" / "e2e"))

from seed_store_review_tenant import format_credentials_markdown, seed_reviewer_tenant  # noqa: E402
from test_android_e2e_flows import (  # noqa: E402
    _dump_ui,
    _fill_text_field,
    _find_adb,
    _run_adb,
    _start_local_mock_llm_server,
    _tap_with_scroll,
    _wait_for_ui,
)
from test_android_emulator_session import _generate_temp_tls_cert  # noqa: E402

MOBILE_DIR = REPO_ROOT / "apps" / "mobile"
PKG_ID = "com.omnea.procura"
API_PORT = 8447
SHOTS_DIR = REPO_ROOT / "docs" / "store" / "screenshots"


def _capture_emu_png(adb: str, serial: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        dest.unlink()
    res = _run_adb(adb, "emu", "screenrecord", "screenshot", str(dest), serial=serial, timeout=30)
    assert res.returncode == 0, f"emu screenrecord screenshot failed: {res.stdout} {res.stderr}"
    assert dest.is_file() and dest.stat().st_size > 15_000, (
        f"Screenshot {dest} invalid/empty ({dest.stat().st_size if dest.exists() else 0} bytes)"
    )


def _generate_feature_graphic(dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    html = """<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    width: 1024px; height: 500px; overflow: hidden;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    background: linear-gradient(135deg, #0f172a 0%, #1e293b 55%, #172554 100%);
    color: #f8fafc;
    display: flex; align-items: center; justify-content: space-between;
    padding: 56px 68px;
  }
  .left { max-width: 620px; display: flex; flex-direction: column; gap: 18px; }
  .brand { display: flex; align-items: center; gap: 14px; }
  .badge {
    width: 52px; height: 52px; border-radius: 14px;
    background: linear-gradient(135deg, #3b82f6, #2563eb);
    display: flex; align-items: center; justify-content: center;
    font-size: 28px; font-weight: 800; color: #fff;
    box-shadow: 0 10px 24px rgba(37, 99, 235, 0.35);
  }
  .name { font-size: 28px; font-weight: 700; letter-spacing: -0.02em; }
  h1 { font-size: 42px; line-height: 1.15; font-weight: 800; letter-spacing: -0.025em; }
  p { font-size: 20px; line-height: 1.45; color: #cbd5e1; }
  .pills { display: flex; gap: 12px; margin-top: 6px; flex-wrap: wrap; }
  .pill {
    padding: 8px 16px; border-radius: 999px;
    background: rgba(59, 130, 246, 0.16); border: 1px solid rgba(96, 165, 250, 0.35);
    font-size: 14px; font-weight: 600; color: #bfdbfe;
  }
  .card {
    width: 260px; background: rgba(15, 23, 42, 0.85);
    border: 1px solid rgba(148, 163, 184, 0.25); border-radius: 20px;
    padding: 24px; display: flex; flex-direction: column; gap: 14px;
    box-shadow: 0 24px 48px rgba(0, 0, 0, 0.4);
  }
  .row {
    padding: 12px 14px; border-radius: 12px;
    background: rgba(30, 41, 59, 0.9); border: 1px solid rgba(148, 163, 184, 0.16);
  }
  .row-title { font-size: 13px; font-weight: 700; color: #f8fafc; }
  .row-sub { font-size: 12px; color: #94a3b8; margin-top: 3px; }
</style>
</head>
<body>
  <div class="left">
    <div class="brand">
      <div class="badge">&#937;</div>
      <div class="name">Omnea</div>
    </div>
    <h1>AI-Native Procurement Orchestration</h1>
    <p>Submit intake requests, inspect vendor compliance, and approve spend securely from mobile.</p>
    <div class="pills">
      <span class="pill">Conversational Intake</span>
      <span class="pill">Approval Inbox</span>
      <span class="pill">TPRM &amp; Audit Chain</span>
    </div>
  </div>
  <div class="card">
    <div class="row">
      <div class="row-title">Intake Classified</div>
      <div class="row-sub">Figma Enterprise &middot; $18,000</div>
    </div>
    <div class="row">
      <div class="row-title">TPRM SOC2 Verified</div>
      <div class="row-sub">Policy &amp; Budget Checks Passed</div>
    </div>
    <div class="row">
      <div class="row-title">Approval Ready</div>
      <div class="row-sub">Keystore + Biometric Protected</div>
    </div>
  </div>
</body>
</html>"""
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1024, "height": 500})
        page.set_content(html)
        page.screenshot(path=str(dest), type="png")
        browser.close()
    assert dest.is_file() and dest.stat().st_size > 10_000


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Capture 5 Play Store screenshots from Android emulator."
    )
    parser.add_argument("--serial", default="emulator-5554", help="Connected adb emulator serial")
    parser.add_argument(
        "--credentials-out",
        default="",
        help="Optional out-of-repo markdown path to save seeded reviewer demo credentials",
    )
    args = parser.parse_args()

    adb = _find_adb()
    assert adb, "adb not found"
    serial = args.serial

    SHOTS_DIR.mkdir(parents=True, exist_ok=True)
    _generate_feature_graphic(SHOTS_DIR / "feature_graphic.png")
    print(f"Generated {SHOTS_DIR / 'feature_graphic.png'}")

    tmp_dir = Path(tempfile.mkdtemp(prefix="omnea-shots-"))
    debug_res_dir = MOBILE_DIR / "android" / "app" / "src" / "debug"
    mock_llm_server, mock_llm_port = _start_local_mock_llm_server()
    mock_llm_url = f"http://127.0.0.1:{mock_llm_port}/v1"
    server_proc: subprocess.Popen[str] | None = None
    log_path = REPO_ROOT / ".pytest_uvicorn_screenshots.log"
    log_file = open(log_path, "w", encoding="utf-8")

    try:
        cert_path, key_path = _generate_temp_tls_cert(tmp_dir)
        (debug_res_dir / "res" / "raw").mkdir(parents=True, exist_ok=True)
        (debug_res_dir / "res" / "xml").mkdir(parents=True, exist_ok=True)
        shutil.copy2(cert_path, debug_res_dir / "res" / "raw" / "debug_ca.pem")
        (debug_res_dir / "res" / "xml" / "network_security_config.xml").write_text(
            '<?xml version="1.0" encoding="utf-8"?>\n'
            "<network-security-config>\n"
            '  <base-config cleartextTrafficPermitted="false">\n'
            '    <trust-anchors><certificates src="system" /></trust-anchors>\n'
            "  </base-config>\n"
            "  <debug-overrides>\n"
            '    <trust-anchors><certificates src="@raw/debug_ca" /><certificates src="system" /></trust-anchors>\n'
            "  </debug-overrides>\n"
            "</network-security-config>\n",
            encoding="utf-8",
        )

        env = os.environ.copy()
        env["APP_ENV"] = "test"
        env["LOG_LEVEL"] = "INFO"
        env["LLM_API_KEY"] = "test-llm-key-screenshots"
        env["LLM_API_BASE"] = mock_llm_url
        env["LLM_MODEL"] = "openai/gpt-4o-mini"
        env["PYTHONPATH"] = os.pathsep.join(
            [
                str(REPO_ROOT / "services" / "api" / "src"),
                str(REPO_ROOT / "packages" / "procure_core" / "src"),
                str(REPO_ROOT / "packages" / "procure_agents" / "src"),
                str(REPO_ROOT / "packages" / "procure_context" / "src"),
                str(REPO_ROOT / "services" / "workers" / "src"),
                env.get("PYTHONPATH", ""),
            ]
        )
        server_proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "index:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(API_PORT),
                "--ssl-keyfile",
                str(key_path),
                "--ssl-certfile",
                str(cert_path),
            ],
            cwd=str(REPO_ROOT),
            env=env,
            stdout=log_file,
            stderr=log_file,
            text=True,
        )

        api_url = f"https://127.0.0.1:{API_PORT}"
        import ssl

        ctx_nossl = ssl._create_unverified_context()
        for _ in range(40):
            try:
                with urllib.request.urlopen(
                    f"{api_url}/health", context=ctx_nossl, timeout=2.0
                ) as r:
                    if r.status == 200:
                        break
            except Exception:
                time.sleep(0.5)
        else:
            raise RuntimeError("HTTPS screenshot server did not become ready")

        creds = seed_reviewer_tenant(api_url, verify_tls=False)
        if args.credentials_out:
            cred_out = Path(args.credentials_out).expanduser().resolve()
            cred_out.parent.mkdir(parents=True, exist_ok=True)
            cred_out.write_text(format_credentials_markdown(creds), encoding="utf-8")
            print(f"Saved reviewer credentials outside repo: {cred_out}")

        build_env = os.environ.copy()
        build_env["OMNEA_API_BASE_URL"] = api_url
        npm_cmd = "npm.cmd" if sys.platform == "win32" else "npm"
        build_res = subprocess.run(
            [npm_cmd, "run", "android:debug"],
            cwd=str(REPO_ROOT),
            env=build_env,
            capture_output=True,
            text=True,
            timeout=240,
        )
        assert build_res.returncode == 0, build_res.stdout + build_res.stderr

        apk_path = (
            MOBILE_DIR / "android" / "app" / "build" / "outputs" / "apk" / "debug" / "app-debug.apk"
        )
        _run_adb(adb, "reverse", f"tcp:{API_PORT}", f"tcp:{API_PORT}", serial=serial)
        _run_adb(adb, "uninstall", PKG_ID, serial=serial)
        assert (
            _run_adb(adb, "install", "-r", str(apk_path), serial=serial, timeout=120).returncode
            == 0
        )

        # Shot 1: Login screen
        _run_adb(adb, "shell", "pm", "clear", PKG_ID, serial=serial)
        _run_adb(
            adb, "shell", "am", "start", "-W", "-S", "-n", f"{PKG_ID}/.MainActivity", serial=serial
        )
        login_xml = _wait_for_ui(adb, serial, "Sign In to Omnea", timeout=35.0)
        assert "Sign In to Omnea" in login_xml
        time.sleep(1.0)
        _capture_emu_png(adb, serial, SHOTS_DIR / "01_login.png")
        print("Captured 01_login.png")

        # Sign in as Requester -> Shot 2: Dashboard
        _fill_text_field(adb, serial, login_xml, "login-email", creds["requester_email"])
        _fill_text_field(
            adb,
            serial,
            _dump_ui(adb, serial),
            "login-password",
            creds["requester_password"],
            verify_visible_text=False,
        )
        _tap_with_scroll(adb, serial, _dump_ui(adb, serial), resource_id="login-submit-btn")
        dash_xml = _wait_for_ui(adb, serial, "mobile-bottom-nav", timeout=30.0)
        assert "mobile-bottom-nav" in dash_xml
        time.sleep(1.5)
        _capture_emu_png(adb, serial, SHOTS_DIR / "02_dashboard.png")
        print("Captured 02_dashboard.png")

        # Shot 3: Conversational Intake Chat (#/app/requests/new)
        _tap_with_scroll(adb, serial, dash_xml, content_desc="New")
        chat_xml = _wait_for_ui(adb, serial, "chat-input-field", timeout=20.0)
        _fill_text_field(
            adb,
            serial,
            chat_xml,
            "chat-input-field",
            "Datadog APM 18000 USD yearly for Engineering",
        )
        _tap_with_scroll(adb, serial, _dump_ui(adb, serial), resource_id="chat-send-btn")
        created_xml = _wait_for_ui(adb, serial, "Procurement Request Created", timeout=30.0)
        assert "Procurement Request Created" in created_xml
        time.sleep(1.0)
        _capture_emu_png(adb, serial, SHOTS_DIR / "03_intake_chat.png")
        print("Captured 03_intake_chat.png")

        # Shot 5 first (while still logged in as Requester): Requests -> Request Detail (#/app/requests/:id)
        _tap_with_scroll(adb, serial, _dump_ui(adb, serial), content_desc="Requests")
        req_list_xml = _wait_for_ui(adb, serial, "My Procurement Requests", timeout=20.0)
        time.sleep(1.5)
        detail_xml = _dump_ui(adb, serial)
        try:
            short_prefix = (
                f"#{creds['sample_request_id'][:8]}" if creds.get("sample_request_id") else ""
            )
            if short_prefix and short_prefix in detail_xml:
                _tap_with_scroll(adb, serial, detail_xml, text_match=short_prefix)
            elif "View Details" in detail_xml:
                _tap_with_scroll(adb, serial, detail_xml, text_match="View Details")
            _wait_for_ui(adb, serial, "Overview", timeout=15.0)
        except AssertionError:
            pass
        time.sleep(1.2)
        _capture_emu_png(adb, serial, SHOTS_DIR / "05_request_detail.png")
        print("Captured 05_request_detail.png")

        # Fresh launch -> Sign in as Approver -> Shot 4: Approver Inbox
        _run_adb(adb, "shell", "pm", "clear", PKG_ID, serial=serial)
        _run_adb(
            adb, "shell", "am", "start", "-W", "-S", "-n", f"{PKG_ID}/.MainActivity", serial=serial
        )

        app_login_xml = _wait_for_ui(adb, serial, "Sign In to Omnea", timeout=25.0)
        _fill_text_field(adb, serial, app_login_xml, "login-email", creds["approver_email"])
        _fill_text_field(
            adb,
            serial,
            _dump_ui(adb, serial),
            "login-password",
            creds["approver_password"],
            verify_visible_text=False,
        )
        _tap_with_scroll(adb, serial, _dump_ui(adb, serial), resource_id="login-submit-btn")
        app_dash_xml = _wait_for_ui(adb, serial, "mobile-bottom-nav", timeout=30.0)
        _tap_with_scroll(adb, serial, app_dash_xml, content_desc="Inbox")
        inbox_xml = _wait_for_ui(adb, serial, "Approver Inbox", timeout=20.0)
        assert "Approver Inbox" in inbox_xml
        time.sleep(1.5)
        _capture_emu_png(adb, serial, SHOTS_DIR / "04_approvals_inbox.png")
        print("Captured 04_approvals_inbox.png")
        return 0
    finally:
        mock_llm_server.shutdown()
        if server_proc is not None:
            server_proc.terminate()
            try:
                server_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server_proc.kill()
        log_file.close()
        try:
            log_path.unlink(missing_ok=True)
        except OSError:
            pass
        shutil.rmtree(debug_res_dir, ignore_errors=True)
        shutil.rmtree(tmp_dir, ignore_errors=True)
        clean_env = os.environ.copy()
        clean_env["OMNEA_API_BASE_URL"] = ""
        node_cmd = "node.exe" if sys.platform == "win32" else "node"
        subprocess.run(
            [node_cmd, str(REPO_ROOT / "scripts" / "build-frontend.js")],
            cwd=str(REPO_ROOT),
            env=clean_env,
            capture_output=True,
            timeout=30,
        )


if __name__ == "__main__":
    raise SystemExit(main())
