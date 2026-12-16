"""Android Multi-Profile E2E Flows, Performance & Stale-Token Verification.

Exercises compiled Omnea Android APKs across multiple emulator profiles/API levels
against a live HTTPS FastAPI backend + local OpenAI-compatible mock LLM endpoint:
1. Sign Up (/signup) via native WebView UI
2. Log In (/login) & Android Keystore token persistence
3. Submit an intake request (#/app/requests/new)
4. Approve as another independent user (#/app/approvals)
5. Open a push notification deep link (PushNotificationsPlugin handleOnNewIntent -> Request Detail)
6. Cold-start latency, memory PSS metrics, and zero-stale-token API request log audit
"""

from __future__ import annotations

import asyncio
import datetime
import ipaddress
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from procure_core.config import get_settings

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
MOBILE_DIR = REPO_ROOT / "apps" / "mobile"
PKG_ID = "com.omnea.procura"
API_PORT = 8446


def _sdk_root() -> Path:
    return Path(
        os.environ.get("ANDROID_HOME")
        or os.environ.get("ANDROID_SDK_ROOT")
        or (Path.home() / "AppData" / "Local" / "Android" / "Sdk")
    )


def _find_adb() -> str | None:
    adb_exe = _sdk_root() / "platform-tools" / ("adb.exe" if sys.platform == "win32" else "adb")
    if adb_exe.is_file():
        return str(adb_exe)
    return shutil.which("adb")


def _find_emulator() -> str | None:
    emu_exe = _sdk_root() / "emulator" / ("emulator.exe" if sys.platform == "win32" else "emulator")
    if emu_exe.is_file():
        return str(emu_exe)
    return shutil.which("emulator")


def _list_avds() -> list[str]:
    emu = _find_emulator()
    if not emu:
        return []
    res = subprocess.run(
        [emu, "-list-avds"], capture_output=True, text=True, timeout=15, check=False
    )
    return [line.strip() for line in res.stdout.splitlines() if line.strip()]


def _run_adb(
    adb: str, *args: str, serial: str | None = None, timeout: int = 60
) -> subprocess.CompletedProcess[str]:
    cmd = [adb]
    if serial:
        cmd.extend(["-s", serial])
    cmd.extend(args)
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)


def _dump_ui(adb: str, serial: str) -> str:
    remote = "/sdcard/omnea_e2e_ui.xml"
    for _ in range(2):
        _run_adb(adb, "shell", "uiautomator", "dump", remote, serial=serial)
        out = _run_adb(adb, "shell", "cat", remote, serial=serial).stdout
        if "<hierarchy" in out:
            return out
        time.sleep(0.8)
    return ""


def _screen_size(adb: str, serial: str) -> tuple[int, int]:
    out = _run_adb(adb, "shell", "wm", "size", serial=serial).stdout
    m = re.search(r"(\d+)x(\d+)", out)
    if m:
        return int(m.group(1)), int(m.group(2))
    return 768, 1280


def _dismiss_system_dialogs(adb: str, serial: str) -> None:
    _run_adb(
        adb,
        "shell",
        "am",
        "broadcast",
        "-a",
        "android.intent.action.CLOSE_SYSTEM_DIALOGS",
        serial=serial,
    )
    _run_adb(adb, "shell", "input", "keyevent", "82", serial=serial)


def _summarize_xml(xml_text: str) -> str:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return xml_text[:2000]
    lines: list[str] = []
    for n in root.iter("node"):
        rid = n.attrib.get("resource-id", "")
        t = n.attrib.get("text", "")
        d = n.attrib.get("content-desc", "")
        b = n.attrib.get("bounds", "")
        if rid or t or d:
            lines.append(f"id={rid!r} desc={d!r} text={t!r} bounds={b}")
    return "\n".join(lines[-80:])


def _wait_for_ui(
    adb: str,
    serial: str,
    marker: str,
    timeout: float = 25.0,
    poll: float = 1.0,
    visible_resource_id: str | None = None,
) -> str:
    deadline = time.monotonic() + timeout
    last_xml = ""
    while time.monotonic() < deadline:
        last_xml = _dump_ui(adb, serial)
        if marker in last_xml:
            if not visible_resource_id or _node_visible_in_xml(
                last_xml, resource_id=visible_resource_id
            ):
                return last_xml
        time.sleep(poll)
    return last_xml


def _find_bounds_center(
    xml_text: str,
    *,
    resource_id: str | None = None,
    content_desc: str | None = None,
    text_match: str | None = None,
) -> tuple[int, int]:
    """Locate UI node coordinates cleanly via XML parser (handles XML entity escaping)."""
    root = ET.fromstring(xml_text)
    for node in root.iter("node"):
        if resource_id and node.attrib.get("resource-id") != resource_id:
            continue
        if content_desc and node.attrib.get("content-desc") != content_desc:
            continue
        if text_match and node.attrib.get("text") != text_match:
            continue
        bounds = node.attrib.get("bounds", "")
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", bounds)
        if m:
            x1, y1, x2, y2 = map(int, m.groups())
            if x2 > x1 and y2 > y1:
                return (x1 + x2) // 2, (y1 + y2) // 2
    raise AssertionError(
        f"Visible UI node not found (id={resource_id!r}, desc={content_desc!r}, text={text_match!r}). "
        f"XML tail: {xml_text[-1200:]}"
    )


def _node_visible_in_xml(
    xml_text: str,
    *,
    resource_id: str | None = None,
    content_desc: str | None = None,
    text_match: str | None = None,
) -> bool:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return False
    for node in root.iter("node"):
        if resource_id and node.attrib.get("resource-id") != resource_id:
            continue
        if content_desc and node.attrib.get("content-desc") != content_desc:
            continue
        if text_match and node.attrib.get("text") != text_match:
            continue
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", node.attrib.get("bounds", ""))
        if m:
            x1, y1, x2, y2 = map(int, m.groups())
            if x2 > x1 and y2 > y1:
                return True
    return False


def _is_keyboard_shown(adb: str, serial: str) -> bool:
    ime = _run_adb(adb, "shell", "dumpsys", "input_method", serial=serial).stdout
    if "mInputShown=true" not in ime and "mIsInputViewShown=true" not in ime:
        return False
    win = _run_adb(adb, "shell", "dumpsys", "window", "InputMethod", serial=serial).stdout
    return "mHasSurface=true" in win and ("isVisible=true" in win or "mViewVisibility=0x0" in win)


def _hide_keyboard(adb: str, serial: str) -> None:
    if _is_keyboard_shown(adb, serial):
        _run_adb(adb, "shell", "input", "keyevent", "4", serial=serial)
        time.sleep(1.0)


def _fill_text_field(
    adb: str,
    serial: str,
    xml_text: str,
    resource_id: str,
    value: str,
    *,
    verify_visible_text: bool = True,
    max_scrolls: int = 3,
    hide_keyboard: bool = True,
) -> str:
    _tap_with_scroll(adb, serial, xml_text, resource_id=resource_id, max_scrolls=max_scrolls)
    time.sleep(0.8)
    _adb_type_text(adb, serial, value)
    time.sleep(0.5)
    check_xml = ""
    if verify_visible_text:
        check_xml = _dump_ui(adb, serial)
        prefix = value[: min(10, len(value))]
        if prefix not in check_xml:
            _tap_with_scroll(
                adb, serial, check_xml, resource_id=resource_id, max_scrolls=max_scrolls
            )
            time.sleep(0.8)
            _adb_type_text(adb, serial, value)
            time.sleep(0.5)
            check_xml = _dump_ui(adb, serial)
    if hide_keyboard:
        _hide_keyboard(adb, serial)
        return _dump_ui(adb, serial)
    return check_xml or _dump_ui(adb, serial)


def _adb_type_text(adb: str, serial: str, value: str) -> None:
    """Enter arbitrary ASCII text safely via ADB input text escaping spaces/special chars."""
    escaped = value.replace(" ", "%s")
    _run_adb(adb, "shell", "input", "text", escaped, serial=serial)


class _MockOpenAIHandler(BaseHTTPRequestHandler):
    """Minimal local OpenAI chat/completions responder for deterministic offline intake testing."""

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw_body = self.rfile.read(length).decode("utf-8", errors="ignore")
        req = json.loads(raw_body or "{}")
        tools = req.get("tools") or []
        tool_name = (tools[0].get("function") or {}).get("name", "") if tools else ""
        messages = req.get("messages") or []
        user_msg = "\n".join(str(m.get("content", "")) for m in messages if m.get("role") == "user")

        if tool_name == "IntentClassification":
            args_payload = {
                "classification": "new_purchase",
                "confidence": 0.96,
                "request_ref": None,
                "reasoning": "Clear software subscription procurement request",
            }
        else:
            args_payload = {
                "vendor_name": "Datadog",
                "candidate_vendors": ["Datadog"],
                "replaces_vendor": None,
                "raw_amount_str": "18000",
                "raw_currency_str": "USD",
                "raw_billing_period_str": "yearly",
                "department": "Engineering",
                "justification": "Engineering" if "Engineering" in user_msg else "Datadog",
                "evidence": {
                    "vendor_name": "Datadog",
                    "raw_amount_str": "18000",
                    "raw_currency_str": "USD",
                    "raw_billing_period_str": "yearly",
                    "department": "Engineering",
                    "justification": "Datadog",
                },
            }

        response = {
            "id": f"chatcmpl-{uuid.uuid4().hex[:8]}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": req.get("model", "gpt-4o-mini"),
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": f"call_{uuid.uuid4().hex[:8]}",
                                "type": "function",
                                "function": {
                                    "name": tool_name or "ExtractedIntentFields",
                                    "arguments": json.dumps(args_payload),
                                },
                            }
                        ],
                    },
                    "finish_reason": "tool_calls",
                }
            ],
            "usage": {"prompt_tokens": 50, "completion_tokens": 30, "total_tokens": 80},
        }
        encoded = json.dumps(response).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)


def _start_local_mock_llm_server() -> tuple[ThreadingHTTPServer, int]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockOpenAIHandler)
    port = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port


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


def _boot_avd_and_wait(
    avd_name: str, adb: str, port: int = 5556
) -> tuple[subprocess.Popen[str], str]:
    emu = _find_emulator()
    assert emu is not None
    serial = f"emulator-{port}"
    proc = subprocess.Popen(
        [
            emu,
            "-avd",
            avd_name,
            "-port",
            str(port),
            "-no-snapshot-save",
            "-no-audio",
            "-no-boot-anim",
            "-gpu",
            "swiftshader_indirect",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    deadline = time.monotonic() + 180.0
    while time.monotonic() < deadline:
        dev_res = _run_adb(adb, "devices")
        if f"{serial}\tdevice" in dev_res.stdout:
            boot_res = _run_adb(adb, "shell", "getprop", "sys.boot_completed", serial=serial)
            if boot_res.stdout.strip() == "1":
                _run_adb(
                    adb,
                    "shell",
                    "settings",
                    "put",
                    "global",
                    "window_animation_scale",
                    "0",
                    serial=serial,
                )
                _run_adb(
                    adb,
                    "shell",
                    "settings",
                    "put",
                    "global",
                    "transition_animation_scale",
                    "0",
                    serial=serial,
                )
                _run_adb(
                    adb,
                    "shell",
                    "settings",
                    "put",
                    "global",
                    "animator_duration_scale",
                    "0",
                    serial=serial,
                )
                _run_adb(
                    adb,
                    "shell",
                    "settings",
                    "put",
                    "secure",
                    "autofill_service",
                    "null",
                    serial=serial,
                )
                _run_adb(adb, "shell", "input", "keyevent", "82", serial=serial)
                time.sleep(3)
                return proc, serial
        time.sleep(2.0)
    proc.kill()
    pytest.fail(f"Emulator AVD {avd_name} failed to finish booting within 180s")


def _select_target_avds() -> list[str]:
    """Select small & large phone AVDs across installed API levels."""
    avds = _list_avds()
    if not avds:
        return []
    override = os.environ.get("OMNEA_ANDROID_AVDS", "").strip()
    if override:
        return [a.strip() for a in override.split(",") if a.strip() in avds]

    selected: list[str] = []
    for preferred in ("Small_Phone_API_24", "Small_Phone_API_34"):
        if preferred in avds:
            selected.append(preferred)
            break
    for preferred in ("Large_Phone_API_36", "Medium_Phone_API_36.1"):
        if preferred in avds and preferred not in selected:
            selected.append(preferred)
            break
    return selected or [avds[0]]


def _measure_cold_start_and_memory(adb: str, serial: str) -> dict[str, Any]:
    total_times_ms: list[int] = []
    for _ in range(3):
        _run_adb(adb, "shell", "am", "force-stop", PKG_ID, serial=serial)
        time.sleep(1.5)
        start_out = _run_adb(
            adb,
            "shell",
            "am",
            "start",
            "-W",
            "-n",
            f"{PKG_ID}/.MainActivity",
            serial=serial,
            timeout=90,
        ).stdout
        m = re.search(r"TotalTime:\s*(\d+)", start_out)
        if m:
            total_times_ms.append(int(m.group(1)))
        time.sleep(2.0)

    mem_out = _run_adb(adb, "shell", "dumpsys", "meminfo", PKG_ID, serial=serial).stdout
    m_pss = re.search(r"TOTAL\s+PSS:\s*(\d+)", mem_out) or re.search(r"TOTAL\s+(\d+)", mem_out)
    total_pss_kb = int(m_pss.group(1)) if m_pss else 0
    return {
        "cold_start_ms": total_times_ms,
        "avg_cold_start_ms": round(sum(total_times_ms) / max(1, len(total_times_ms)), 1),
        "total_pss_kb": total_pss_kb,
    }


def _verify_user_email_in_db(email: str) -> None:
    async def _update() -> None:
        engine = create_async_engine(str(get_settings().async_database_url))
        try:
            async with engine.begin() as conn:
                await conn.execute(
                    text("UPDATE users SET is_verified = TRUE WHERE email = :email"),
                    {"email": email},
                )
        finally:
            await engine.dispose()

    asyncio.run(_update())


def _scroll_down(adb: str, serial: str) -> None:
    w, h = _screen_size(adb, serial)
    _run_adb(
        adb,
        "shell",
        "input",
        "swipe",
        str(w // 2),
        str(int(h * 0.58)),
        str(w // 2),
        str(int(h * 0.25)),
        "300",
        serial=serial,
    )
    time.sleep(0.8)


def _scroll_up(adb: str, serial: str) -> None:
    w, h = _screen_size(adb, serial)
    _run_adb(
        adb,
        "shell",
        "input",
        "swipe",
        str(w // 2),
        str(int(h * 0.28)),
        str(w // 2),
        str(int(h * 0.75)),
        "300",
        serial=serial,
    )
    time.sleep(0.8)


def _scroll_horizontal_right(adb: str, serial: str, y_fraction: float = 0.65) -> None:
    w, h = _screen_size(adb, serial)
    _run_adb(
        adb,
        "shell",
        "input",
        "swipe",
        str(int(w * 0.85)),
        str(int(h * y_fraction)),
        str(int(w * 0.12)),
        str(int(h * y_fraction)),
        "300",
        serial=serial,
    )
    time.sleep(0.8)


def _tap_text_or_id(
    adb: str,
    serial: str,
    xml_text: str,
    *,
    resource_id: str | None = None,
    content_desc: str | None = None,
    text_match: str | None = None,
) -> None:
    x, y = _find_bounds_center(
        xml_text, resource_id=resource_id, content_desc=content_desc, text_match=text_match
    )
    _run_adb(adb, "shell", "input", "tap", str(x), str(y), serial=serial)
    time.sleep(0.7)


def _tap_with_scroll(
    adb: str,
    serial: str,
    xml_text: str,
    *,
    resource_id: str | None = None,
    content_desc: str | None = None,
    text_match: str | None = None,
    max_scrolls: int = 3,
    direction: str = "down",
) -> str:
    cur_xml = xml_text
    for _ in range(max_scrolls + 1):
        if _node_visible_in_xml(
            cur_xml, resource_id=resource_id, content_desc=content_desc, text_match=text_match
        ):
            _tap_text_or_id(
                adb,
                serial,
                cur_xml,
                resource_id=resource_id,
                content_desc=content_desc,
                text_match=text_match,
            )
            return cur_xml
        if direction == "up":
            _scroll_up(adb, serial)
        else:
            _scroll_down(adb, serial)
        cur_xml = _dump_ui(adb, serial)
    _tap_text_or_id(
        adb,
        serial,
        cur_xml,
        resource_id=resource_id,
        content_desc=content_desc,
        text_match=text_match,
    )
    return cur_xml


@pytest.mark.skipif(
    not _find_adb() or not _list_avds(), reason="Android SDK ADB or emulator AVDs unavailable"
)
def test_android_multi_profile_e2e_flows_and_perf() -> None:
    """Run SignUp, Login, Intake Request, Cross-User Approval, Push Deep-Link, Perf & Stale-Token audit."""
    adb = _find_adb()
    assert adb is not None
    target_avds = _select_target_avds()
    assert target_avds, "No Android AVDs found"

    tmp_dir = Path(tempfile.mkdtemp(prefix="omnea-android-e2e-"))
    debug_res_dir = MOBILE_DIR / "android" / "app" / "src" / "debug"
    server_proc: subprocess.Popen[str] | None = None
    mock_llm_server, llm_port = _start_local_mock_llm_server()
    log_path = REPO_ROOT / ".pytest_uvicorn_android_e2e_flows.log"
    log_file = open(log_path, "w", encoding="utf-8")
    perf_summary: dict[str, Any] = {}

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
        env["LLM_MODEL"] = "openai/gpt-4o-mini"
        env["LLM_API_KEY"] = "local-e2e-test-key"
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
        for _ in range(40):
            try:
                with httpx.Client(verify=False, timeout=2.0) as c:
                    if c.get(f"{api_url}/health").status_code in (200, 503):
                        break
            except Exception:
                time.sleep(0.5)
        else:
            pytest.fail("HTTPS API server failed to become ready")

        # Build APK pointing to https://127.0.0.1:8446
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

        for idx, avd_name in enumerate(target_avds):
            emu_port = 5556 + (idx * 2)
            emu_proc, serial = _boot_avd_and_wait(avd_name, adb, port=emu_port)
            try:
                api_level = _run_adb(
                    adb, "shell", "getprop", "ro.build.version.sdk", serial=serial
                ).stdout.strip()
                wm_size = _run_adb(adb, "shell", "wm", "size", serial=serial).stdout.strip()
                assert (
                    _run_adb(
                        adb, "reverse", f"tcp:{API_PORT}", f"tcp:{API_PORT}", serial=serial
                    ).returncode
                    == 0
                )
                assert (
                    _run_adb(
                        adb, "install", "-r", str(apk_path), serial=serial, timeout=120
                    ).returncode
                    == 0
                )

                # Measure cold-start & memory
                _run_adb(adb, "shell", "pm", "clear", PKG_ID, serial=serial)
                metrics = _measure_cold_start_and_memory(adb, serial)
                metrics["api_level"] = api_level
                metrics["wm_size"] = wm_size
                perf_summary[avd_name] = metrics

                # Clear app state for Flow 1: Sign Up
                _dismiss_system_dialogs(adb, serial)
                _run_adb(adb, "shell", "pm", "clear", PKG_ID, serial=serial)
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
                        "AndroidRuntime:*",
                        serial=serial,
                    ).stdout
                    pytest.fail(
                        f"[{avd_name}] Sign In screen missing.\nXML:\n{login_xml}\nLOGCAT:\n{diag_log[-2500:]}"
                    )

                # Flow 1: Tap "Start Organization Setup" -> fill signup form -> Provision Organization
                _tap_with_scroll(adb, serial, login_xml, content_desc="Start Organization Setup")
                signup_xml = _wait_for_ui(adb, serial, "Create Tenant Organization", timeout=20.0)
                assert "Create Tenant Organization" in signup_xml

                uid = uuid.uuid4().hex[:6]
                admin_email = f"emuadmin{uid}@omnea.ai"
                req_email = f"emureq{uid}@omnea.ai"
                approver_email = f"emuappr{uid}@omnea.ai"
                admin_pass = "EmuAdmin123-Omnea"
                _fill_text_field(adb, serial, signup_xml, "org-name", f"Android Corp {uid}")
                _fill_text_field(adb, serial, _dump_ui(adb, serial), "admin-name", "Android Admin")
                _fill_text_field(adb, serial, _dump_ui(adb, serial), "email", admin_email)
                _fill_text_field(
                    adb,
                    serial,
                    _dump_ui(adb, serial),
                    "password",
                    admin_pass,
                    verify_visible_text=False,
                )
                _tap_with_scroll(
                    adb, serial, _dump_ui(adb, serial), resource_id="signup-submit-btn"
                )

                # Wait for redirect back to Login after signup succeeds
                post_signup_xml = _wait_for_ui(adb, serial, "Sign In to Omnea", timeout=25.0)
                if "Sign In to Omnea" not in post_signup_xml:
                    diag_log = _run_adb(
                        adb, "logcat", "-d", "-s", "Capacitor:*", "chromium:*", serial=serial
                    ).stdout
                    pytest.fail(
                        f"[{avd_name}] Signup did not redirect to Login.\nXML:\n{post_signup_xml}\nLOGCAT:\n{diag_log[-2000:]}"
                    )

                # Verify admin email so login succeeds & invite independent requester + approver
                _verify_user_email_in_db(admin_email)
                with httpx.Client(base_url=api_url, verify=False, timeout=20.0) as client:
                    ad_lg = client.post(
                        "/auth/login", json={"email": admin_email, "password": admin_pass}
                    )
                    assert ad_lg.status_code == 200, ad_lg.text
                    ad_hdr = {
                        "Authorization": f"Bearer {ad_lg.json()['access_token']}",
                        "X-CSRF-Token": ad_lg.json()["csrf_token"],
                    }
                    for invitee_email, role in (
                        (req_email, "requester"),
                        (approver_email, "approver"),
                    ):
                        inv = client.post(
                            "/invitations",
                            headers=ad_hdr,
                            json={"email": invitee_email, "role": role},
                        )
                        assert inv.status_code == 201, inv.text
                        inv_tok = inv.json().get("invitation_token") or inv.json().get(
                            "invite_token"
                        )
                        acc = client.post(
                            "/invitations/accept",
                            json={
                                "token": inv_tok,
                                "password": admin_pass,
                                "full_name": f"Android {role}",
                            },
                        )
                        assert acc.status_code in (200, 201), acc.text

                # Flow 2: Log In as Requester
                _fill_text_field(adb, serial, post_signup_xml, "login-email", req_email)
                _fill_text_field(
                    adb,
                    serial,
                    _dump_ui(adb, serial),
                    "login-password",
                    admin_pass,
                    verify_visible_text=False,
                )
                _tap_with_scroll(adb, serial, _dump_ui(adb, serial), resource_id="login-submit-btn")

                dash_xml = _wait_for_ui(adb, serial, "mobile-bottom-nav", timeout=30.0)
                assert "mobile-bottom-nav" in dash_xml, (
                    f"[{avd_name}] Dashboard missing:\n{dash_xml[-1500:]}"
                )

                # Flow 3: Submit Intake Request via UI (#/app/requests/new)
                _tap_with_scroll(adb, serial, dash_xml, content_desc="New")

                chat_xml = _wait_for_ui(adb, serial, "chat-input-field", timeout=20.0)
                if "chat-input-field" not in chat_xml:
                    diag_log = _run_adb(
                        adb,
                        "logcat",
                        "-d",
                        "-s",
                        "Capacitor:*",
                        "chromium:*",
                        "AndroidRuntime:*",
                        serial=serial,
                    ).stdout
                    pytest.fail(
                        f"[{avd_name}] chat-input-field missing.\nNODES:\n{_summarize_xml(chat_xml)}\nLOGCAT:\n{diag_log[-2000:]}"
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
                if "Procurement Request Created" not in created_xml:
                    diag_log = _run_adb(
                        adb, "logcat", "-d", "-s", "Capacitor:*", "chromium:*", serial=serial
                    ).stdout
                    pytest.fail(
                        f"[{avd_name}] Intake Request Created missing.\nXML:\n{created_xml}\nLOGCAT:\n{diag_log[-2000:]}"
                    )

                # Fetch created request ID via API to verify exact push deep-link target
                with httpx.Client(base_url=api_url, verify=False, timeout=20.0) as client:
                    rq_lg = client.post(
                        "/auth/login", json={"email": req_email, "password": admin_pass}
                    )
                    reqs = client.get(
                        "/api/v1/requests",
                        headers={"Authorization": f"Bearer {rq_lg.json()['access_token']}"},
                    )
                    assert reqs.status_code == 200
                    req_items = reqs.json().get("items") or reqs.json()
                    req_id = str(req_items[0]["id"])

                # Flow 4: Logout and Approve as second independent Approver user
                _tap_with_scroll(
                    adb, serial, created_xml, resource_id="user-menu-btn", direction="up"
                )
                menu_xml = _wait_for_ui(adb, serial, "menu-logout-btn", timeout=10.0)
                _tap_with_scroll(adb, serial, menu_xml, resource_id="menu-logout-btn")

                appr_login_xml = _wait_for_ui(adb, serial, "Sign In to Omnea", timeout=25.0)
                _fill_text_field(adb, serial, appr_login_xml, "login-email", approver_email)
                _fill_text_field(
                    adb,
                    serial,
                    _dump_ui(adb, serial),
                    "login-password",
                    admin_pass,
                    verify_visible_text=False,
                )
                _tap_with_scroll(adb, serial, _dump_ui(adb, serial), resource_id="login-submit-btn")

                appr_dash_xml = _wait_for_ui(adb, serial, "mobile-bottom-nav", timeout=30.0)
                _tap_with_scroll(adb, serial, appr_dash_xml, content_desc="Inbox")
                inbox_xml = _wait_for_ui(adb, serial, "Review &amp; Decide", timeout=25.0)
                w, h = _screen_size(adb, serial)
                modal_xml = ""
                for _attempt in range(2):
                    if not _node_visible_in_xml(inbox_xml, text_match="Datadog"):
                        _scroll_down(adb, serial)
                        inbox_xml = _dump_ui(adb, serial)
                    row_y = int(h * 0.65)
                    if _node_visible_in_xml(inbox_xml, text_match="Datadog"):
                        _, row_y = _find_bounds_center(inbox_xml, text_match="Datadog")
                    for _ in range(4):
                        if _node_visible_in_xml(inbox_xml, text_match="Review & Decide"):
                            rx, _ = _find_bounds_center(inbox_xml, text_match="Review & Decide")
                            if rx < int(w * 0.90):
                                break
                        _run_adb(
                            adb,
                            "shell",
                            "input",
                            "swipe",
                            str(int(w * 0.88)),
                            str(row_y),
                            str(int(w * 0.12)),
                            str(row_y),
                            "300",
                            serial=serial,
                        )
                        time.sleep(0.8)
                        inbox_xml = _dump_ui(adb, serial)
                    _tap_with_scroll(adb, serial, inbox_xml, text_match="Review & Decide")
                    modal_xml = _wait_for_ui(adb, serial, "modal-decision-reason", timeout=15.0)
                    if "modal-decision-reason" in modal_xml:
                        break
                    inbox_xml = _dump_ui(adb, serial)
                assert "modal-decision-reason" in modal_xml, (
                    f"[{avd_name}] Review modal failed to open.\nNODES:\n{_summarize_xml(modal_xml)}"
                )
                post_reason_xml = _fill_text_field(
                    adb,
                    serial,
                    modal_xml,
                    "modal-decision-reason",
                    "Approved via Android emulator E2E",
                    max_scrolls=5,
                    hide_keyboard=False,
                )
                if not _node_visible_in_xml(post_reason_xml, text_match="Approve"):
                    _hide_keyboard(adb, serial)
                    post_reason_xml = _dump_ui(adb, serial)
                if "com.omnea.procura" not in post_reason_xml:
                    diag_log = _run_adb(
                        adb, "logcat", "-d", "-s", "AndroidRuntime:*", "Capacitor:*", serial=serial
                    ).stdout
                    pytest.fail(
                        f"[{avd_name}] App left foreground before Approve.\nNODES:\n{_summarize_xml(post_reason_xml)}\nLOGCAT:\n{diag_log[-2000:]}"
                    )
                _tap_with_scroll(adb, serial, post_reason_xml, text_match="Approve", max_scrolls=4)
                time.sleep(2.5)

                # Flow 5: Open Push Notification Deep Link -> Request Detail
                _run_adb(
                    adb,
                    "shell",
                    "am",
                    "start",
                    "-n",
                    f"{PKG_ID}/.MainActivity",
                    "--es",
                    "google.message_id",
                    "e2e-push-deeplink-1",
                    "--es",
                    "link",
                    f"/app/requests/{req_id}",
                    serial=serial,
                )
                detail_xml = _wait_for_ui(adb, serial, "Datadog", timeout=15.0)
                assert "Datadog" in detail_xml

                # Verify external push link is sanitized to /app (never navigated externally)
                _run_adb(
                    adb,
                    "shell",
                    "am",
                    "start",
                    "-n",
                    f"{PKG_ID}/.MainActivity",
                    "--es",
                    "google.message_id",
                    "e2e-push-evil-1",
                    "--es",
                    "link",
                    "https://evil.example/phish",
                    serial=serial,
                )
                time.sleep(2.0)
                after_evil_xml = _dump_ui(adb, serial)
                assert "evil.example" not in after_evil_xml
                assert PKG_ID in after_evil_xml
            finally:
                emu_proc.kill()
                try:
                    emu_proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    pass

        # Stale-token invariant check across all API calls logged during emulator runs
        log_file.flush()
        uvicorn_logs = log_path.read_text(encoding="utf-8", errors="ignore")
        api_401s = [ln for ln in uvicorn_logs.splitlines() if "/api/v1/" in ln and ' " 401 ' in ln]
        assert not api_401s, (
            f"Unexpected 401 on /api/v1/* (stale token sent without refresh): {api_401s}"
        )
        print(f"ANDROID_E2E_PERF_SUMMARY={json.dumps(perf_summary)}")
    finally:
        mock_llm_server.shutdown()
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
        subprocess.run(
            ["npm.cmd" if sys.platform == "win32" else "npm", "run", "build"],
            cwd=str(REPO_ROOT),
            env=clean_env,
            capture_output=True,
            text=True,
            timeout=60,
        )
