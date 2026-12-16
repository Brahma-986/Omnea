"""Android Emulator End-to-End Test: Login -> Force-Stop -> Cold-Relaunch (Keystore) -> Logout.

Exercises the Capacitor Android shell against a live HTTPS backend in an attached Android
emulator, verifying:
1. Login screen renders & authenticates over HTTPS, persisting tokens in Android Keystore
   via SecureStoragePlugin.
2. Force-stopping and cold-relaunching the app restores the authenticated session directly
   from Android Keystore (no re-login required).
3. Signing out removes the Keystore session token and a subsequent cold relaunch returns to
   the Login screen with SecureStoragePlugin reporting no stored key.
"""

from __future__ import annotations

import datetime
import ipaddress
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
MOBILE_DIR = REPO_ROOT / "apps" / "mobile"
PKG_ID = "com.omnea.procura"
API_PORT = 8445


def _find_adb() -> str | None:
    sdk = (
        os.environ.get("ANDROID_HOME")
        or os.environ.get("ANDROID_SDK_ROOT")
        or os.path.join(os.environ.get("LOCALAPPDATA", ""), "Android", "Sdk")
    )
    adb = Path(sdk) / "platform-tools" / ("adb.exe" if sys.platform == "win32" else "adb")
    return str(adb) if adb.is_file() else shutil.which("adb")


def _emulator_ready() -> bool:
    adb = _find_adb()
    if not adb:
        return False
    try:
        res = subprocess.run([adb, "devices"], capture_output=True, text=True, timeout=5)
        for line in res.stdout.splitlines()[1:]:
            parts = line.strip().split()
            if len(parts) >= 2 and parts[1] == "device":
                return True
    except Exception:
        return False
    return False


def _run_adb(adb: str, *args: str, timeout: int = 60) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [adb, *args], capture_output=True, text=True, timeout=timeout, check=False
    )


def _dump_ui(adb: str, remote_path: str = "/sdcard/omnea_ui.xml") -> str:
    _run_adb(adb, "shell", "uiautomator", "dump", remote_path)
    return _run_adb(adb, "shell", "cat", remote_path).stdout


def _wait_for_ui(adb: str, marker: str, timeout: float = 20.0, poll: float = 1.0) -> str:
    deadline = time.monotonic() + timeout
    last_xml = ""
    while time.monotonic() < deadline:
        last_xml = _dump_ui(adb)
        if marker in last_xml:
            return last_xml
        time.sleep(poll)
    return last_xml


def _find_bounds_center(
    xml_text: str, *, resource_id: str | None = None, content_desc: str | None = None
) -> tuple[int, int]:
    if resource_id:
        pattern = (
            rf'resource-id="{re.escape(resource_id)}"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"'
        )
    elif content_desc:
        pattern = (
            rf'content-desc="{re.escape(content_desc)}"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"'
        )
    else:
        raise ValueError("Provide resource_id or content_desc")
    m = re.search(pattern, xml_text)
    assert m is not None, f"Could not find node matching id={resource_id} desc={content_desc}"
    x1, y1, x2, y2 = map(int, m.groups())
    return (x1 + x2) // 2, (y1 + y2) // 2


def _generate_temp_tls_cert(cert_dir: Path) -> tuple[Path, Path]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subj = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subj)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.IPAddress(ipaddress.ip_address("127.0.0.1")), x509.DNSName("localhost")]
            ),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    key_path = cert_dir / "key.pem"
    cert_path = cert_dir / "cert.pem"
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return cert_path, key_path


@pytest.mark.skipif(not _emulator_ready(), reason="No booted Android emulator/device attached")
def test_android_emulator_keystore_relaunch_and_logout() -> None:
    """Verify Android Keystore session restore across force-stop + cold relaunch and token clear on logout."""
    adb = _find_adb()
    assert adb is not None

    tmp_dir = Path(tempfile.mkdtemp(prefix="omnea-emu-tls-"))
    debug_res_dir = MOBILE_DIR / "android" / "app" / "src" / "debug"
    server_proc: subprocess.Popen[str] | None = None
    log_path = REPO_ROOT / ".pytest_uvicorn_android_emulator.log"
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

        # Start HTTPS API server on host
        env = os.environ.copy()
        env["APP_ENV"] = "test"
        env["LOG_LEVEL"] = "INFO"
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
        for _ in range(30):
            try:
                with httpx.Client(verify=False, timeout=2.0) as c:
                    if c.get(f"{api_url}/").status_code == 200:
                        break
            except Exception:
                time.sleep(0.5)
        else:
            pytest.fail("HTTPS API server failed to become ready")

        # Seed user
        email = f"emurelaunch{uuid.uuid4().hex[:6]}@omnea.ai"
        password = f"EmuTest!{uuid.uuid4().hex[:8]}A1"
        with httpx.Client(base_url=api_url, verify=False, timeout=20.0) as client:
            su = client.post(
                "/auth/signup",
                json={
                    "organization_name": "Emu Keystore Corp",
                    "full_name": "Keystore Tester",
                    "email": email,
                    "password": password,
                },
            )
            assert su.status_code == 201, su.text
            ve = client.post(
                "/auth/verify-email",
                json={"token": su.json().get("verification_token") or "dummy"},
            )
            assert ve.status_code == 200, ve.text

        # Build & install debug APK targeting https://127.0.0.1:<API_PORT>
        build_env = os.environ.copy()
        build_env["OMNEA_API_BASE_URL"] = api_url
        npm_cmd = "npm.cmd" if sys.platform == "win32" else "npm"
        build_res = subprocess.run(
            [npm_cmd, "run", "android:debug"],
            cwd=str(REPO_ROOT),
            env=build_env,
            capture_output=True,
            text=True,
            timeout=180,
        )
        assert build_res.returncode == 0, build_res.stdout + build_res.stderr

        apk_path = (
            MOBILE_DIR / "android" / "app" / "build" / "outputs" / "apk" / "debug" / "app-debug.apk"
        )
        assert _run_adb(adb, "reverse", f"tcp:{API_PORT}", f"tcp:{API_PORT}").returncode == 0
        assert _run_adb(adb, "install", "-r", str(apk_path), timeout=120).returncode == 0

        # 1. Cold launch -> Login screen -> Sign in -> Keystore set
        _run_adb(
            adb, "shell", "am", "broadcast", "-a", "android.intent.action.CLOSE_SYSTEM_DIALOGS"
        )
        _run_adb(adb, "shell", "pm", "clear", PKG_ID)
        _run_adb(adb, "logcat", "-c")
        time.sleep(1.5)
        _run_adb(adb, "shell", "am", "start", "-W", "-S", "-n", f"{PKG_ID}/.MainActivity")

        login_xml = _wait_for_ui(adb, "Sign In to Omnea", timeout=35.0)
        if "Sign In to Omnea" not in login_xml:
            _run_adb(
                adb, "shell", "am", "broadcast", "-a", "android.intent.action.CLOSE_SYSTEM_DIALOGS"
            )
            _run_adb(adb, "shell", "am", "start", "-W", "-S", "-n", f"{PKG_ID}/.MainActivity")
            login_xml = _wait_for_ui(adb, "Sign In to Omnea", timeout=25.0)
        assert "Sign In to Omnea" in login_xml, login_xml
        ex, ey = _find_bounds_center(login_xml, resource_id="login-email")
        _run_adb(adb, "shell", "input", "tap", str(ex), str(ey))
        time.sleep(0.8)
        _run_adb(adb, "shell", "input", "text", email)
        time.sleep(0.5)
        if "mInputShown=true" in _run_adb(adb, "shell", "dumpsys", "input_method").stdout:
            _run_adb(adb, "shell", "input", "keyevent", "111")
            time.sleep(0.7)

        pw_xml = _dump_ui(adb)
        px, py = _find_bounds_center(pw_xml, resource_id="login-password")
        _run_adb(adb, "shell", "input", "tap", str(px), str(py))
        time.sleep(0.8)
        _run_adb(adb, "shell", "input", "text", password)
        time.sleep(0.5)
        if "mInputShown=true" in _run_adb(adb, "shell", "dumpsys", "input_method").stdout:
            _run_adb(adb, "shell", "input", "keyevent", "111")
            time.sleep(0.7)

        btn_xml = _dump_ui(adb)
        bx, by = _find_bounds_center(btn_xml, resource_id="login-submit-btn")
        _run_adb(adb, "shell", "input", "tap", str(bx), str(by))

        dash_xml = _wait_for_ui(adb, "mobile-bottom-nav", timeout=20.0)
        assert "mobile-bottom-nav" in dash_xml, (
            "Expected authenticated mobile bottom nav after login"
        )
        log_login = _run_adb(adb, "logcat", "-d", "-s", "Capacitor").stdout
        assert "pluginId: SecureStoragePlugin, methodName: set" in log_login

        # 2. Force-stop & cold-relaunch -> session must restore from Android Keystore
        _run_adb(adb, "shell", "am", "force-stop", PKG_ID)
        _run_adb(adb, "logcat", "-c")
        _run_adb(adb, "shell", "am", "start", "-W", "-n", f"{PKG_ID}/.MainActivity")

        relaunch_xml = _wait_for_ui(adb, "mobile-bottom-nav", timeout=30.0)
        assert "Sign In to Omnea" not in relaunch_xml, (
            "Cold relaunch should bypass Login when Keystore holds session"
        )
        assert "mobile-bottom-nav" in relaunch_xml, (
            "Cold relaunch must restore authenticated dashboard from Keystore"
        )
        log_relaunch = _run_adb(adb, "logcat", "-d", "-s", "Capacitor").stdout
        assert "pluginId: SecureStoragePlugin, methodName: get" in log_relaunch
        assert "Item with given key does not exist" not in log_relaunch

        # 3. Logout via UI -> token must be removed from Keystore & cold-relaunch must show Login
        _run_adb(adb, "logcat", "-c")
        time.sleep(0.5)
        settled_xml = _wait_for_ui(adb, "user-menu-btn", timeout=15.0)
        ux, uy = _find_bounds_center(settled_xml, resource_id="user-menu-btn")
        _run_adb(adb, "shell", "input", "tap", str(ux), str(uy))
        menu_xml = _wait_for_ui(adb, "menu-logout-btn", timeout=8.0)
        if "menu-logout-btn" not in menu_xml:
            settled_xml = _wait_for_ui(adb, "user-menu-btn", timeout=10.0)
            ux, uy = _find_bounds_center(settled_xml, resource_id="user-menu-btn")
            _run_adb(adb, "shell", "input", "tap", str(ux), str(uy))
            menu_xml = _wait_for_ui(adb, "menu-logout-btn", timeout=10.0)
        lx, ly = _find_bounds_center(menu_xml, resource_id="menu-logout-btn")
        _run_adb(adb, "shell", "input", "tap", str(lx), str(ly))

        post_logout_xml = _wait_for_ui(adb, "Sign In to Omnea", timeout=30.0)
        assert "Sign In to Omnea" in post_logout_xml, "Logout must return UI to Login screen"
        log_logout = _run_adb(adb, "logcat", "-d", "-s", "Capacitor").stdout
        assert "pluginId: SecureStoragePlugin, methodName: remove" in log_logout

        # 4. Force-stop & cold-relaunch after logout -> confirm token is gone from Keystore
        _run_adb(adb, "shell", "am", "force-stop", PKG_ID)
        _run_adb(adb, "logcat", "-c")
        _run_adb(adb, "shell", "am", "start", "-W", "-n", f"{PKG_ID}/.MainActivity")

        after_logout_relaunch_xml = _wait_for_ui(adb, "Sign In to Omnea", timeout=30.0)
        assert "Sign In to Omnea" in after_logout_relaunch_xml
        assert "mobile-bottom-nav" not in after_logout_relaunch_xml
        log_after_logout = _run_adb(adb, "logcat", "-d", "-s", "Capacitor").stdout
        assert "Item with given key does not exist" in log_after_logout
    finally:
        if server_proc is not None:
            server_proc.terminate()
            try:
                server_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server_proc.kill()
        log_file.close()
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
