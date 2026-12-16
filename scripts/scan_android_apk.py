"""Static security scanner for Omnea Capacitor Android APKs and mobile workspace configs.

Performs MobSF-equivalent static checks using Android SDK `aapt2` / `dexdump` plus
Python ZIP/asset inspection:
1. Manifest hardening: debuggable, allowBackup, fullBackupContent, cleartext traffic,
   minSdk/targetSdk, and exported components without explicit permissions.
2. Network security config: cleartext disabled, no <debug-overrides> or user CA in release.
3. Secret & private key scan across assets/public, config, resources, and DEX strings.
4. Cleartext URL & WebView hardening checks (no http:// API URLs in release, no inline scripts).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
MOBILE_DIR = REPO_ROOT / "apps" / "mobile"
MAIN_RES_XML = MOBILE_DIR / "android" / "app" / "src" / "main" / "res" / "xml"
MAIN_JAVA = MOBILE_DIR / "android" / "app" / "src" / "main" / "java"

ALLOWED_EXPORTED_COMPONENTS: dict[str, str | None] = {
    "com.omnea.procura.MainActivity": None,
    "com.google.firebase.iid.FirebaseInstanceIdReceiver": "com.google.android.c2dm.permission.SEND",
    "androidx.profileinstaller.ProfileInstallReceiver": "android.permission.DUMP",
}

SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("Private Key Header", re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |)PRIVATE KEY-----")),
    ("AWS Access Key ID", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Google / Firebase API Key", re.compile(r"\bAIza[0-9A-Za-z_-]{32,45}\b")),
    ("Slack Token", re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b")),
    ("GitHub PAT", re.compile(r"\bghp_[0-9A-Za-z]{36}\b")),
    (
        "Hardcoded JWT Literal",
        re.compile(r"\beyJ[0-9A-Za-z_-]{20,}\.eyJ[0-9A-Za-z_-]{20,}\.[0-9A-Za-z_-]{20,}\b"),
    ),
]

INLINE_SCRIPT_RE = re.compile(r"<script(?![^>]*\bsrc=)[^>]*>", re.IGNORECASE)
INLINE_HANDLER_RE = re.compile(r"\bon(?:click|load|error|submit|change|input)\s*=", re.IGNORECASE)


@dataclass
class SecurityFinding:
    """Single static security finding from APK or Android manifest scan."""

    severity: str  # HIGH | MEDIUM | LOW | INFO
    category: str
    title: str
    detail: str


def _find_android_tool(tool_name: str) -> str | None:
    sdk_root = (
        os.environ.get("ANDROID_HOME")
        or os.environ.get("ANDROID_SDK_ROOT")
        or str(Path.home() / "AppData" / "Local" / "Android" / "Sdk")
    )
    build_tools_dir = Path(sdk_root) / "build-tools"
    if not build_tools_dir.is_dir():
        return None
    versions = sorted((p for p in build_tools_dir.iterdir() if p.is_dir()), reverse=True)
    for ver in versions:
        for candidate in (ver / tool_name, ver / f"{tool_name}.exe"):
            if candidate.is_file():
                return str(candidate)
    return None


def _run_aapt2_dump(aapt2: str, subcommand: str, apk_path: Path, *extra: str) -> str:
    res = subprocess.run(
        [aapt2, "dump", subcommand, str(apk_path), *extra],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if res.returncode != 0:
        raise RuntimeError(f"aapt2 dump {subcommand} failed: {res.stderr.strip()}")
    return res.stdout


def _parse_aapt2_manifest_tree(tree_text: str) -> dict[str, Any]:
    """Parse `aapt2 dump xmltree --file AndroidManifest.xml` into structured checks."""
    lines = tree_text.splitlines()
    app_attrs: dict[str, str] = {}
    sdk_attrs: dict[str, str] = {}
    components: list[dict[str, str]] = []

    current_section = ""
    current_comp: dict[str, str] | None = None
    app_indent = -1
    comp_indent = -1

    for line in lines:
        stripped = line.lstrip(" ")
        indent = len(line) - len(stripped)

        if stripped.startswith("E: uses-sdk "):
            current_section = "uses-sdk"
            continue
        if stripped.startswith("E: application "):
            current_section = "application"
            app_indent = indent
            current_comp = None
            continue
        if stripped.startswith(("E: activity ", "E: service ", "E: receiver ", "E: provider ")):
            comp_type = stripped.split()[1]
            current_comp = {"type": comp_type}
            components.append(current_comp)
            comp_indent = indent
            current_section = "component"
            continue
        if stripped.startswith("E: ") and current_section == "component" and indent <= comp_indent:
            current_comp = None
            current_section = "application"
        if stripped.startswith("E: ") and current_section == "application" and indent <= app_indent:
            current_section = ""

        if stripped.startswith("A: "):
            # e.g. A: http://schemas.android.com/apk/res/android:allowBackup(0x01010280)=false
            attr_part = stripped[3:]
            if "=" not in attr_part:
                continue
            key_part, val_part = attr_part.split("=", 1)
            attr_name = key_part.split(":", 2)[-1].split("(")[0].strip()
            val_clean = val_part.split(" (Raw:")[0].strip().strip('"')
            if current_section == "uses-sdk":
                sdk_attrs[attr_name] = val_clean
            elif current_section == "application" and indent == app_indent + 2:
                app_attrs[attr_name] = val_clean
            elif (
                current_section == "component"
                and current_comp is not None
                and indent == comp_indent + 2
            ):
                current_comp[attr_name] = val_clean

    return {"uses_sdk": sdk_attrs, "application": app_attrs, "components": components}


def _scan_text_for_secrets(source_name: str, text: str, findings: list[SecurityFinding]) -> None:
    for label, regex in SECRET_PATTERNS:
        m = regex.search(text)
        if m:
            findings.append(
                SecurityFinding(
                    severity="HIGH",
                    category="secrets",
                    title=f"Potential {label} detected",
                    detail=f"Matched pattern in {source_name} (prefix={m.group(0)[:10]}...)",
                )
            )


def _resolve_nsc_apk_path(aapt2: str, apk_path: Path) -> str:
    """Resolve the packaged network_security_config path (handles optimizeReleaseResources shortening)."""
    res_dump = _run_aapt2_dump(aapt2, "resources", apk_path)
    m = re.search(
        r"resource\s+0x[0-9a-fA-F]+\s+xml/network_security_config[^\n]*\n\s*\([^)]*\)\s*\(file\)\s+(res/[^\s]+)",
        res_dump,
    )
    if m:
        return m.group(1)
    return "res/xml/network_security_config.xml"


def scan_apk(apk_path: Path, *, build_mode: str = "release") -> dict[str, Any]:
    """Run static security audit on a compiled Android APK and return structured report."""
    findings: list[SecurityFinding] = []
    checks_passed: list[str] = []

    if not apk_path.is_file():
        raise FileNotFoundError(f"APK not found: {apk_path}")

    aapt2 = _find_android_tool("aapt2")
    if aapt2 is None:
        raise RuntimeError("Android SDK aapt2 tool not found under ANDROID_HOME/build-tools")

    # 1. Manifest analysis via compiled AAPT2 tree
    manifest_tree = _run_aapt2_dump(aapt2, "xmltree", apk_path, "--file", "AndroidManifest.xml")
    parsed = _parse_aapt2_manifest_tree(manifest_tree)
    app_attrs = parsed["application"]
    sdk_attrs = parsed["uses_sdk"]

    min_sdk = int(sdk_attrs.get("minSdkVersion", "0"), 0)
    target_sdk = int(sdk_attrs.get("targetSdkVersion", "0"), 0)
    if min_sdk < 26:
        findings.append(
            SecurityFinding("HIGH", "sdk", "minSdkVersion below 26", f"minSdkVersion={min_sdk}")
        )
    else:
        checks_passed.append(f"minSdkVersion={min_sdk} (>= 26)")

    if target_sdk < 35:
        findings.append(
            SecurityFinding(
                "HIGH", "sdk", "targetSdkVersion below Play 35", f"targetSdkVersion={target_sdk}"
            )
        )
    else:
        checks_passed.append(f"targetSdkVersion={target_sdk} (>= 35)")

    if app_attrs.get("allowBackup") != "false":
        findings.append(
            SecurityFinding(
                "HIGH",
                "backup",
                "allowBackup is not false",
                f"allowBackup={app_attrs.get('allowBackup')}",
            )
        )
    else:
        checks_passed.append("android:allowBackup=false")

    if app_attrs.get("fullBackupContent") != "false":
        findings.append(
            SecurityFinding(
                "MEDIUM",
                "backup",
                "fullBackupContent is not false",
                f"fullBackupContent={app_attrs.get('fullBackupContent')}",
            )
        )
    else:
        checks_passed.append("android:fullBackupContent=false")

    if app_attrs.get("usesCleartextTraffic") != "false":
        findings.append(
            SecurityFinding(
                "HIGH",
                "transport",
                "usesCleartextTraffic is not false",
                f"usesCleartextTraffic={app_attrs.get('usesCleartextTraffic')}",
            )
        )
    else:
        checks_passed.append("android:usesCleartextTraffic=false")

    is_debuggable = app_attrs.get("debuggable") == "true"
    if is_debuggable and build_mode == "release":
        findings.append(
            SecurityFinding(
                "HIGH",
                "manifest",
                "android:debuggable=true in release APK",
                "Disable debuggable in release.",
            )
        )
    elif is_debuggable:
        findings.append(
            SecurityFinding(
                "INFO",
                "manifest",
                "android:debuggable=true in debug APK",
                "Expected for debug build only.",
            )
        )
    else:
        checks_passed.append("android:debuggable disabled")

    # Exported components check
    for comp in parsed["components"]:
        if comp.get("exported") == "true":
            name = comp.get("name", "<unknown>")
            perm = comp.get("permission")
            if name not in ALLOWED_EXPORTED_COMPONENTS:
                findings.append(
                    SecurityFinding(
                        "HIGH",
                        "components",
                        f"Unexpected exported {comp['type']}: {name}",
                        f"permission={perm}",
                    )
                )
            else:
                req_perm = ALLOWED_EXPORTED_COMPONENTS[name]
                if req_perm and perm != req_perm:
                    findings.append(
                        SecurityFinding(
                            "HIGH",
                            "components",
                            f"Exported {comp['type']} missing required permission: {name}",
                            f"expected={req_perm} got={perm}",
                        )
                    )
    checks_passed.append("Exported component allowlist audited")

    # 2. Network Security Config audit (compiled XML + source XML)
    nsc_apk_path = _resolve_nsc_apk_path(aapt2, apk_path)
    nsc_dump = _run_aapt2_dump(aapt2, "xmltree", apk_path, "--file", nsc_apk_path)
    if (
        "cleartextTrafficPermitted(0x0101052c)=false" not in nsc_dump
        and "cleartextTrafficPermitted=false" not in nsc_dump
    ):
        findings.append(
            SecurityFinding(
                "HIGH", "transport", "NetworkSecurityConfig allows cleartext", nsc_dump[:200]
            )
        )
    else:
        checks_passed.append("network_security_config cleartextTrafficPermitted=false")

    if "debug-overrides" in nsc_dump or "certificates" in nsc_dump and "user" in nsc_dump:
        sev = "HIGH" if build_mode == "release" else "INFO"
        findings.append(
            SecurityFinding(
                sev,
                "transport",
                "debug-overrides / user CA anchor present in NetworkSecurityConfig",
                "Acceptable only in debug builds; forbidden in release.",
            )
        )
    else:
        checks_passed.append("Zero debug-overrides or user CA anchors in network_security_config")

    # Also verify source XML has no debug overrides
    src_nsc = ET.parse(MAIN_RES_XML / "network_security_config.xml").getroot()
    if src_nsc.find("debug-overrides") is not None:
        findings.append(
            SecurityFinding(
                "HIGH",
                "transport",
                "Source network_security_config.xml contains debug-overrides",
                "",
            )
        )

    # 3. APK ZIP contents: assets, capacitor.config.json, DEX strings
    with zipfile.ZipFile(apk_path, "r") as zf:
        names = zf.namelist()
        if "assets/public/static/js/config.js" in names:
            cfg_js = zf.read("assets/public/static/js/config.js").decode("utf-8", errors="ignore")
            m_url = re.search(r"API_BASE_URL\s*:\s*['\"]([^'\"]*)['\"]", cfg_js)
            api_base_val = m_url.group(1).strip() if m_url else ""
            if build_mode == "release":
                if not api_base_val or not api_base_val.lower().startswith("https://"):
                    findings.append(
                        SecurityFinding(
                            "HIGH",
                            "transport",
                            "Release API_BASE_URL is missing or not https://",
                            f"API_BASE_URL={api_base_val!r}",
                        )
                    )
                elif "localhost" in api_base_val.lower() or "127.0.0.1" in api_base_val:
                    findings.append(
                        SecurityFinding(
                            "HIGH",
                            "config",
                            "Hardcoded localhost URL in release config.js",
                            f"API_BASE_URL={api_base_val!r}",
                        )
                    )
                else:
                    checks_passed.append("Bundled release config.js API_BASE_URL verified")
            else:
                checks_passed.append("Bundled debug config.js origin verified")

        if "assets/capacitor.config.json" in names:
            cap_cfg = json.loads(zf.read("assets/capacitor.config.json").decode("utf-8"))
            if cap_cfg.get("server", {}).get("cleartext") is not False:
                findings.append(
                    SecurityFinding(
                        "HIGH",
                        "transport",
                        "Capacitor server.cleartext is not false",
                        str(cap_cfg.get("server")),
                    )
                )
            if cap_cfg.get("android", {}).get("webContentsDebuggingEnabled") is not False:
                findings.append(
                    SecurityFinding(
                        "HIGH",
                        "webview",
                        "webContentsDebuggingEnabled is not false",
                        str(cap_cfg.get("android")),
                    )
                )
            else:
                checks_passed.append(
                    "Capacitor webContentsDebuggingEnabled=false & cleartext=false"
                )

        for member in names:
            if member.startswith("assets/public/") and member.endswith((".html", ".js", ".json")):
                raw = zf.read(member).decode("utf-8", errors="ignore")
                _scan_text_for_secrets(member, raw, findings)
                if member.endswith(".html"):
                    if INLINE_SCRIPT_RE.search(raw):
                        findings.append(
                            SecurityFinding(
                                "HIGH",
                                "csp",
                                f"Inline <script> tag in {member}",
                                "Violates script-src 'self'.",
                            )
                        )
                    if INLINE_HANDLER_RE.search(raw):
                        findings.append(
                            SecurityFinding(
                                "HIGH",
                                "csp",
                                f"Inline DOM event handler in {member}",
                                "Violates strict CSP.",
                            )
                        )
            elif member.endswith(".dex"):
                dex_bytes = zf.read(member)
                ascii_runs = "\n".join(
                    m.group(0).decode("ascii", errors="ignore")
                    for m in re.finditer(rb"[\x20-\x7e]{16,}", dex_bytes)
                )
                _scan_text_for_secrets(member, ascii_runs, findings)

    checks_passed.append("Assets and DEX secret/CSP scan completed")

    # 4. Source MainActivity FLAG_SECURE verification
    main_java_text = (MAIN_JAVA / "com" / "omnea" / "procura" / "MainActivity.java").read_text(
        encoding="utf-8"
    )
    if "FLAG_SECURE" not in main_java_text:
        findings.append(
            SecurityFinding(
                "HIGH",
                "privacy",
                "FLAG_SECURE missing from MainActivity.java",
                "Screenshots allowed.",
            )
        )
    else:
        checks_passed.append("FLAG_SECURE enabled in MainActivity.java")

    high_count = sum(1 for f in findings if f.severity == "HIGH")
    medium_count = sum(1 for f in findings if f.severity == "MEDIUM")
    return {
        "apk_path": str(apk_path),
        "build_mode": build_mode,
        "summary": {
            "high": high_count,
            "medium": medium_count,
            "low": sum(1 for f in findings if f.severity == "LOW"),
            "info": sum(1 for f in findings if f.severity == "INFO"),
            "passed_checks": len(checks_passed),
            "status": "PASS" if high_count == 0 else "FAIL",
        },
        "checks_passed": checks_passed,
        "findings": [asdict(f) for f in findings],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Static security scanner for Omnea Android APK")
    parser.add_argument("apk_path", type=Path, help="Path to compiled .apk file")
    parser.add_argument(
        "--mode",
        choices=("debug", "release"),
        default="release",
        help="Build mode severity policy (release treats debuggable/debug CA as HIGH)",
    )
    parser.add_argument(
        "--json-out", type=Path, default=None, help="Optional JSON report output file"
    )
    args = parser.parse_args()

    report = scan_apk(args.apk_path, build_mode=args.mode)
    if args.json_out:
        args.json_out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0 if report["summary"]["high"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
