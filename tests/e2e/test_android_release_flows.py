"""Step 5 Signed R8 Release APK Emulator Verification: Login & Intake Request Flows.

Generates an ephemeral upload keystore in a temporary directory, builds a signed R8-minified
AAB and signed R8-minified release APK via OMNEA_KEYSTORE_* environment variables, verifies
the APK signature and zero-HIGH security scan, installs the unmodified release APK on an
Android emulator (with ephemeral system-CA trust provisioned via adb root without modifying the
release APK's strict network_security_config.xml), and runs Login + Intake Chat end-to-end.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography import x509

from scripts.scan_android_apk import scan_apk
from tests.e2e.test_android_e2e_flows import (
    MOBILE_DIR,
    PKG_ID,
    REPO_ROOT,
    _boot_avd_and_wait,
    _dismiss_system_dialogs,
    _dump_ui,
    _fill_text_field,
    _find_adb,
    _generate_temp_tls_cert,
    _list_avds,
    _node_visible_in_xml,
    _run_adb,
    _start_local_mock_llm_server,
    _summarize_xml,
    _tap_with_scroll,
    _verify_user_email_in_db,
    _wait_for_ui,
)

RELEASE_API_PORT = 8447


def _find_keytool() -> str | None:
    candidates: list[Path] = []
    home = Path.home()
    for pattern in (
        home / ".jdks",
        Path("C:/Program Files/Android/Android Studio/jbr"),
        Path("C:/Program Files/Java"),
    ):
        if pattern.is_dir():
            for match in pattern.rglob("keytool.exe" if sys.platform == "win32" else "keytool"):
                candidates.append(match)
    if candidates:
        return str(candidates[0])
    return shutil.which("keytool")


def _find_apksigner() -> str | None:
    sdk = Path(
        os.environ.get("ANDROID_HOME")
        or os.environ.get("ANDROID_SDK_ROOT")
        or (Path.home() / "AppData" / "Local" / "Android" / "Sdk")
    )
    build_tools = sdk / "build-tools"
    if build_tools.is_dir():
        for ver in sorted(build_tools.iterdir(), reverse=True):
            exe = ver / ("apksigner.bat" if sys.platform == "win32" else "apksigner")
            if exe.is_file():
                return str(exe)
    return shutil.which("apksigner")


def _select_rootable_avd() -> str | None:
    avds = _list_avds()
    for preferred in ("Small_Phone_API_34",):
        if preferred in avds:
            return preferred
    for avd in avds:
        if "playstore" not in avd.lower():
            return avd
    return None


def _install_ephemeral_system_ca(adb: str, serial: str, cert_path: Path) -> None:
    """Provision test CA into ephemeral emulator Conscrypt store via adb root (APK stays unmodified)."""
    cert_pem = cert_path.read_bytes()
    cert_obj = x509.load_pem_x509_certificate(cert_pem)
    old_hash = f"{int.from_bytes(hashlib.md5(cert_obj.subject.public_bytes()).digest()[:4], 'little'):08x}.0"

    assert _run_adb(adb, "root", serial=serial).returncode == 0
    time.sleep(2.0)
    assert _run_adb(adb, "wait-for-device", serial=serial).returncode == 0
    uid_out = _run_adb(adb, "shell", "id", serial=serial).stdout
    assert "uid=0" in uid_out, f"Expected uid=0 after adb root, got: {uid_out}"

    remote_cert = f"/data/local/tmp/{old_hash}"
    assert _run_adb(adb, "push", str(cert_path), remote_cert, serial=serial).returncode == 0

    script = (
        "set -e; "
        "rm -rf /data/local/tmp/omnea_cacerts; "
        "mkdir -p /data/local/tmp/omnea_cacerts; "
        "cp /apex/com.android.conscrypt/cacerts/* /data/local/tmp/omnea_cacerts/; "
        f"cp {remote_cert} /data/local/tmp/omnea_cacerts/{old_hash}; "
        "for pid in $(pidof zygote64 zygote webview_zygote system_server); do "
        "nsenter --mount=/proc/$pid/ns/mnt -- sh -c '"
        "mount -t tmpfs tmpfs /apex/com.android.conscrypt/cacerts && "
        "cp /data/local/tmp/omnea_cacerts/* /apex/com.android.conscrypt/cacerts/ && "
        "chmod 755 /apex/com.android.conscrypt/cacerts && "
        "chmod 644 /apex/com.android.conscrypt/cacerts/* && "
        "chcon u:object_r:system_security_cacerts_file:s0 /apex/com.android.conscrypt/cacerts /apex/com.android.conscrypt/cacerts/* 2>/dev/null || true"
        "'; "
        "done"
    )
    res = _run_adb(adb, "shell", script, serial=serial)
    assert res.returncode == 0, f"System CA provision failed: {res.stdout} {res.stderr}"


@pytest.mark.skipif(
    not _find_adb() or not _select_rootable_avd() or not _find_keytool(),
    reason="Android SDK ADB, rootable emulator AVD, or keytool unavailable",
)
def test_signed_r8_release_build_emulator_login_and_intake() -> None:
    """Build signed R8 AAB & APK, verify hardening, install on emulator, and run Login + Intake."""
    adb = _find_adb()
    keytool = _find_keytool()
    apksigner = _find_apksigner()
    avd_name = _select_rootable_avd()
    assert adb and keytool and avd_name

    tmp_dir = Path(tempfile.mkdtemp(prefix="omnea-android-release-e2e-"))
    server_proc: subprocess.Popen[str] | None = None
    emu_proc: subprocess.Popen[str] | None = None
    mock_llm_server, llm_port = _start_local_mock_llm_server()
    log_path = REPO_ROOT / ".pytest_uvicorn_android_release_flows.log"
    log_file = open(log_path, "w", encoding="utf-8")

    try:
        cert_path, key_path = _generate_temp_tls_cert(tmp_dir)
        keystore_path = tmp_dir / "omnea-ephemeral-upload.jks"
        ks_pass = "OmneaReleaseE2E-Keystore!"
        ks_alias = "omnea-upload"

        kt_res = subprocess.run(
            [
                keytool,
                "-genkeypair",
                "-v",
                "-keystore",
                str(keystore_path),
                "-alias",
                ks_alias,
                "-keyalg",
                "RSA",
                "-keysize",
                "4096",
                "-validity",
                "30",
                "-storepass",
                ks_pass,
                "-keypass",
                ks_pass,
                "-dname",
                "CN=Omnea Release E2E, OU=Mobile, O=Omnea, L=SF, ST=CA, C=US",
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert kt_res.returncode == 0, kt_res.stdout + kt_res.stderr

        env = os.environ.copy()
        env["APP_ENV"] = "test"
        env["LOG_LEVEL"] = "INFO"
        env["LLM_MODEL"] = "openai/gpt-4o-mini"
        env["LLM_API_KEY"] = "local-release-e2e-key"
        env["LLM_API_BASE"] = f"http://127.0.0.1:{llm_port}/v1"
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
                str(RELEASE_API_PORT),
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

        api_url = f"https://127.0.0.1:{RELEASE_API_PORT}"
        for _ in range(40):
            try:
                with httpx.Client(verify=False, timeout=2.0) as c:
                    if c.get(f"{api_url}/health").status_code in (200, 503):
                        break
            except Exception:
                time.sleep(0.5)
        else:
            pytest.fail("HTTPS API server failed to become ready")

        # Seed org admin & invite a verified requester for mobile bottom-nav intake
        uid = uuid.uuid4().hex[:6]
        admin_email = f"reladmin{uid}@omnea.ai"
        req_email = f"relreq{uid}@omnea.ai"
        req_pass = "RelPass123-Omnea"
        with httpx.Client(base_url=api_url, verify=False, timeout=20.0) as client:
            su = client.post(
                "/auth/signup",
                json={
                    "organization_name": f"Release Corp {uid}",
                    "full_name": "Release Admin",
                    "email": admin_email,
                    "password": req_pass,
                },
            )
            assert su.status_code == 201, su.text
        _verify_user_email_in_db(admin_email)
        with httpx.Client(base_url=api_url, verify=False, timeout=20.0) as client:
            lg = client.post("/auth/login", json={"email": admin_email, "password": req_pass})
            assert lg.status_code == 200, lg.text
            hdr = {
                "Authorization": f"Bearer {lg.json()['access_token']}",
                "X-CSRF-Token": lg.json()["csrf_token"],
            }
            inv = client.post(
                "/invitations", headers=hdr, json={"email": req_email, "role": "requester"}
            )
            assert inv.status_code == 201, inv.text
            inv_tok = inv.json().get("invitation_token") or inv.json().get("invite_token")
            acc = client.post(
                "/invitations/accept",
                json={"token": inv_tok, "password": req_pass, "full_name": "Release Requester"},
            )
            assert acc.status_code in (200, 201), acc.text

        # 1. Build production-origin signed R8 AAB & APK and pass strict release security scan
        prod_env = os.environ.copy()
        prod_env["OMNEA_API_BASE_URL"] = "https://api.omnea.example"
        prod_env["OMNEA_KEYSTORE_PATH"] = str(keystore_path)
        prod_env["OMNEA_KEYSTORE_PASSWORD"] = ks_pass
        prod_env["OMNEA_KEY_ALIAS"] = ks_alias
        prod_env["OMNEA_KEY_PASSWORD"] = ks_pass

        npm_cmd = "npm.cmd" if sys.platform == "win32" else "npm"
        node_cmd = "node.exe" if sys.platform == "win32" else "node"

        aab_res = subprocess.run(
            [npm_cmd, "run", "android:release"],
            cwd=str(REPO_ROOT),
            env=prod_env,
            capture_output=True,
            text=True,
            timeout=300,
        )
        assert aab_res.returncode == 0, aab_res.stdout + aab_res.stderr

        prod_apk_res = subprocess.run(
            [node_cmd, "apps/mobile/scripts/run-gradle.js", "assembleRelease"],
            cwd=str(REPO_ROOT),
            env=prod_env,
            capture_output=True,
            text=True,
            timeout=300,
        )
        assert prod_apk_res.returncode == 0, prod_apk_res.stdout + prod_apk_res.stderr

        aab_path = (
            MOBILE_DIR
            / "android"
            / "app"
            / "build"
            / "outputs"
            / "bundle"
            / "release"
            / "app-release.aab"
        )
        apk_path = (
            MOBILE_DIR
            / "android"
            / "app"
            / "build"
            / "outputs"
            / "apk"
            / "release"
            / "app-release.apk"
        )
        assert aab_path.is_file(), f"Missing signed AAB: {aab_path}"
        assert apk_path.is_file(), f"Missing signed APK: {apk_path}"

        if apksigner:
            sig_res = subprocess.run(
                [apksigner, "verify", "--verbose", str(apk_path)],
                capture_output=True,
                text=True,
                timeout=30,
            )
            assert sig_res.returncode == 0, sig_res.stdout + sig_res.stderr

        scan_report: dict[str, Any] = scan_apk(apk_path, build_mode="release")
        assert scan_report["summary"]["high"] == 0, scan_report
        assert scan_report["summary"]["medium"] == 0, scan_report
        assert "minSdkVersion=26 (>= 26)" in scan_report["checks_passed"]

        # 2. Build signed R8 release APK pointing to ephemeral emulator API https://127.0.0.1:8447
        build_env = {**prod_env, "OMNEA_API_BASE_URL": api_url}
        sync_res = subprocess.run(
            [npm_cmd, "run", "android:sync"],
            cwd=str(REPO_ROOT),
            env=build_env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert sync_res.returncode == 0, sync_res.stdout + sync_res.stderr

        apk_res = subprocess.run(
            [node_cmd, "apps/mobile/scripts/run-gradle.js", "assembleRelease"],
            cwd=str(REPO_ROOT),
            env=build_env,
            capture_output=True,
            text=True,
            timeout=300,
        )
        assert apk_res.returncode == 0, apk_res.stdout + apk_res.stderr

        if apksigner:
            sig_res2 = subprocess.run(
                [apksigner, "verify", "--verbose", str(apk_path)],
                capture_output=True,
                text=True,
                timeout=30,
            )
            assert sig_res2.returncode == 0, sig_res2.stdout + sig_res2.stderr

        emu_scan: dict[str, Any] = scan_apk(apk_path, build_mode="release")
        non_loopback_highs = [
            f
            for f in emu_scan["findings"]
            if f["severity"] == "HIGH" and "127.0.0.1" not in f.get("detail", "")
        ]
        assert not non_loopback_highs, emu_scan

        # Boot emulator, provision ephemeral test CA, install signed R8 release APK
        emu_proc, serial = _boot_avd_and_wait(avd_name, adb, port=5556)
        _install_ephemeral_system_ca(adb, serial, cert_path)
        assert (
            _run_adb(
                adb, "reverse", f"tcp:{RELEASE_API_PORT}", f"tcp:{RELEASE_API_PORT}", serial=serial
            ).returncode
            == 0
        )
        _run_adb(adb, "uninstall", PKG_ID, serial=serial)
        inst = _run_adb(adb, "install", "-r", str(apk_path), serial=serial, timeout=120)
        assert inst.returncode == 0, inst.stdout + inst.stderr

        _dismiss_system_dialogs(adb, serial)
        _run_adb(adb, "shell", "pm", "clear", PKG_ID, serial=serial)
        _run_adb(adb, "logcat", "-c", serial=serial)
        time.sleep(1.5)
        _run_adb(
            adb,
            "shell",
            "am",
            "start",
            "-W",
            "-n",
            f"{PKG_ID}/.MainActivity",
            serial=serial,
            timeout=90,
        )

        login_xml = _wait_for_ui(adb, serial, "Sign In to Omnea", timeout=35.0)
        if "Sign In to Omnea" not in login_xml:
            _dismiss_system_dialogs(adb, serial)
            _run_adb(adb, "shell", "input", "tap", "384", "400", serial=serial)
            _run_adb(adb, "shell", "am", "force-stop", PKG_ID, serial=serial)
            _run_adb(
                adb,
                "shell",
                "am",
                "start",
                "-W",
                "-n",
                f"{PKG_ID}/.MainActivity",
                serial=serial,
                timeout=90,
            )
            login_xml = _wait_for_ui(adb, serial, "Sign In to Omnea", timeout=25.0)
        if "Sign In to Omnea" not in login_xml:
            diag_log = _run_adb(
                adb,
                "logcat",
                "-d",
                "-s",
                "Capacitor:*",
                "chromium:*",
                "Capacitor/Console:*",
                serial=serial,
            ).stdout
            pytest.fail(
                f"Release APK Sign In missing.\nNODES:\n{_summarize_xml(login_xml)}\nLOGCAT:\n{diag_log[-2500:]}"
            )

        # Release APK Flow 1: Log In via R8-minified WebView + Keystore bridge
        _fill_text_field(adb, serial, login_xml, "login-email", req_email)
        _fill_text_field(
            adb,
            serial,
            _dump_ui(adb, serial),
            "login-password",
            req_pass,
            verify_visible_text=False,
        )
        _tap_with_scroll(adb, serial, _dump_ui(adb, serial), resource_id="login-submit-btn")

        dash_xml = _wait_for_ui(adb, serial, "mobile-bottom-nav", timeout=30.0)
        if "mobile-bottom-nav" not in dash_xml:
            log_file.flush()
            srv_logs = log_path.read_text(encoding="utf-8", errors="ignore")
            crash_log = _run_adb(adb, "logcat", "-b", "crash", "-d", serial=serial).stdout
            diag_log = _run_adb(
                adb,
                "logcat",
                "-d",
                "-s",
                "Capacitor:*",
                "chromium:*",
                "Capacitor/Console:*",
                serial=serial,
            ).stdout
            pytest.fail(
                f"Release APK login did not reach dashboard.\nNODES:\n{_summarize_xml(dash_xml)}\n"
                f"SERVER:\n{srv_logs[-1500:]}\nCRASH:\n{crash_log[-2000:]}\nLOGCAT:\n{diag_log[-2500:]}"
            )

        # Release APK Flow 2: Submit Intake Request via R8-minified UI (#/app/requests/new)
        _tap_with_scroll(adb, serial, dash_xml, content_desc="New")
        chat_xml = _wait_for_ui(adb, serial, "chat-input-field", timeout=20.0)
        assert (
            _node_visible_in_xml(chat_xml, resource_id="chat-input-field")
            or "chat-input-field" in chat_xml
        )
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
    finally:
        if emu_proc is not None:
            emu_proc.kill()
            try:
                emu_proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
        mock_llm_server.shutdown()
        if server_proc is not None:
            server_proc.terminate()
            try:
                server_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server_proc.kill()
        log_file.close()
        if keystore_path.is_file():
            restore_env = os.environ.copy()
            restore_env["OMNEA_API_BASE_URL"] = "https://api.omnea.example"
            restore_env["OMNEA_KEYSTORE_PATH"] = str(keystore_path)
            restore_env["OMNEA_KEYSTORE_PASSWORD"] = ks_pass
            restore_env["OMNEA_KEY_ALIAS"] = ks_alias
            restore_env["OMNEA_KEY_PASSWORD"] = ks_pass
            subprocess.run(
                ["npm.cmd" if sys.platform == "win32" else "npm", "run", "android:sync"],
                cwd=str(REPO_ROOT),
                env=restore_env,
                capture_output=True,
                text=True,
                timeout=120,
            )
            subprocess.run(
                [
                    "node.exe" if sys.platform == "win32" else "node",
                    "apps/mobile/scripts/run-gradle.js",
                    "assembleRelease",
                ],
                cwd=str(REPO_ROOT),
                env=restore_env,
                capture_output=True,
                text=True,
                timeout=240,
            )
        shutil.rmtree(tmp_dir, ignore_errors=True)
        clean_env = os.environ.copy()
        clean_env["OMNEA_API_BASE_URL"] = ""
        subprocess.run(
            ["npm.cmd" if sys.platform == "win32" else "npm", "run", "build"],
            cwd=str(REPO_ROOT),
            env=clean_env,
            capture_output=True,
            text=True,
            timeout=60,
        )
