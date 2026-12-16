"""Unit tests for Step 2 Capacitor Android shell packaging and security hardening."""

from __future__ import annotations

import json
import os
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
MOBILE_DIR = REPO_ROOT / "apps" / "mobile"
ANDROID_DIR = MOBILE_DIR / "android"
MAIN_DIR = ANDROID_DIR / "app" / "src" / "main"
ANDROID_NS = "{http://schemas.android.com/apk/res/android}"


@pytest.mark.unit
def test_mobile_package_and_root_scripts_configured() -> None:
    """Verify root and apps/mobile package.json define required build and Android scripts."""
    root_pkg = json.loads((REPO_ROOT / "package.json").read_text(encoding="utf-8"))
    for script in ("build:mobile", "android:sync", "android:debug", "android:release"):
        assert script in root_pkg["scripts"], f"Missing root script {script}"

    mobile_pkg = json.loads((MOBILE_DIR / "package.json").read_text(encoding="utf-8"))
    deps = mobile_pkg["dependencies"]
    assert "@capacitor/android" in deps
    assert "@capacitor/core" in deps
    assert "@capacitor/splash-screen" in deps
    assert "capacitor-secure-storage-plugin" in deps


@pytest.mark.unit
def test_capacitor_config_hardening() -> None:
    """Verify capacitor.config.ts enforces HTTPS scheme, disabled cleartext/debug, and API allowNavigation."""
    cfg_text = (MOBILE_DIR / "capacitor.config.ts").read_text(encoding="utf-8")
    assert "appId: 'com.omnea.procura'" in cfg_text
    assert "webDir: 'www'" in cfg_text
    assert "androidScheme: 'https'" in cfg_text
    assert "cleartext: false" in cfg_text
    assert "allowMixedContent: false" in cfg_text
    assert "webContentsDebuggingEnabled: false" in cfg_text
    assert "allowNavigation" in cfg_text
    assert "'*'" not in cfg_text


@pytest.mark.unit
def test_android_sdk_versions_and_manifest_hardening() -> None:
    """Verify Play SDK levels, disabled cleartext/backups, network security config, and exported components."""
    vars_text = (ANDROID_DIR / "variables.gradle").read_text(encoding="utf-8")
    assert "minSdkVersion = 26" in vars_text
    assert "compileSdkVersion = 35" in vars_text
    assert "targetSdkVersion = 35" in vars_text

    manifest_tree = ET.parse(MAIN_DIR / "AndroidManifest.xml")
    root = manifest_tree.getroot()
    app_el = root.find("application")
    assert app_el is not None
    assert app_el.get(f"{ANDROID_NS}allowBackup") == "false"
    assert app_el.get(f"{ANDROID_NS}fullBackupContent") == "false"
    assert app_el.get(f"{ANDROID_NS}usesCleartextTraffic") == "false"
    assert app_el.get(f"{ANDROID_NS}networkSecurityConfig") == "@xml/network_security_config"
    assert app_el.get(f"{ANDROID_NS}dataExtractionRules") == "@xml/data_extraction_rules"

    exported_components = [
        el.get(f"{ANDROID_NS}name") for el in app_el if el.get(f"{ANDROID_NS}exported") == "true"
    ]
    assert exported_components == [".MainActivity"], (
        f"Unexpected exported Android components: {exported_components}"
    )

    nsc_text = (MAIN_DIR / "res" / "xml" / "network_security_config.xml").read_text(
        encoding="utf-8"
    )
    assert 'cleartextTrafficPermitted="false"' in nsc_text
    assert "<debug-overrides" not in nsc_text
    assert 'src="user"' not in nsc_text
    assert 'src="system"' in nsc_text

    rules_text = (MAIN_DIR / "res" / "xml" / "data_extraction_rules.xml").read_text(
        encoding="utf-8"
    )
    assert "cloud-backup" in rules_text
    assert "device-transfer" in rules_text


@pytest.mark.unit
def test_main_activity_enables_flag_secure_and_placeholder_assets_exist() -> None:
    """Verify MainActivity enables FLAG_SECURE and placeholder icons/splash + gitignore rules exist."""
    main_java = (MAIN_DIR / "java" / "com" / "omnea" / "procura" / "MainActivity.java").read_text(
        encoding="utf-8"
    )
    assert "FLAG_SECURE" in main_java

    for rel in (
        "assets/logo-placeholder.svg",
        "assets/icon.png",
        "assets/icon-foreground.png",
        "assets/icon-background.png",
        "assets/splash.png",
        "android/app/src/main/res/mipmap-anydpi-v26/ic_launcher.xml",
        "android/app/src/main/res/mipmap-anydpi-v26/ic_launcher_round.xml",
        "android/app/src/main/res/drawable/splash.png",
    ):
        assert (MOBILE_DIR / rel).is_file(), f"Missing mobile asset: {rel}"

    gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
    for pattern in (
        "*.jks",
        "*.keystore",
        "google-services.json",
        "*firebase-adminsdk*.json",
        "*service-account*.json",
        "apps/mobile/www/",
    ):
        assert pattern in gitignore

    root_gradle = (ANDROID_DIR / "build.gradle").read_text(encoding="utf-8")
    assert "com.google.gms:google-services:4.6.0" in root_gradle

    app_gradle = (ANDROID_DIR / "app" / "build.gradle").read_text(encoding="utf-8")
    assert "com.google.firebase:firebase-bom:35.3.0" in app_gradle
    assert "com.google.firebase:firebase-messaging" in app_gradle
    assert "firebase-analytics" not in app_gradle
    assert "if (servicesJSON.exists()" in app_gradle


@pytest.mark.unit
def test_release_build_fails_without_https_api_base_url() -> None:
    """Release build guard must fail clearly when OMNEA_API_BASE_URL is missing or non-https."""
    check_script = MOBILE_DIR / "scripts" / "check-release-env.js"
    assert check_script.is_file()

    # 1. Missing OMNEA_API_BASE_URL -> exit 1
    env_missing = {k: v for k, v in os.environ.items() if k != "OMNEA_API_BASE_URL"}
    res_missing = subprocess.run(
        ["node", str(check_script)],
        env=env_missing,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert res_missing.returncode != 0
    assert "RELEASE BUILD FAILED" in res_missing.stderr
    assert "OMNEA_API_BASE_URL" in res_missing.stderr

    # 2. HTTP (cleartext) OMNEA_API_BASE_URL -> exit 1
    env_http = {**env_missing, "OMNEA_API_BASE_URL": "http://api.omnea.example"}
    res_http = subprocess.run(
        ["node", str(check_script)],
        env=env_http,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert res_http.returncode != 0
    assert "https://" in res_http.stderr

    # 3. Valid HTTPS OMNEA_API_BASE_URL -> exit 0
    env_https = {**env_missing, "OMNEA_API_BASE_URL": "https://api.omnea.example"}
    res_https = subprocess.run(
        ["node", str(check_script)],
        env=env_https,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert res_https.returncode == 0
    assert "https://api.omnea.example" in res_https.stdout

    # 4. Local dev hosts rejected on release even with OMNEA_ALLOW_DEV_URL=1
    for dev_url in (
        "https://127.0.0.1:8443",
        "https://localhost:8443",
        "https://10.0.2.2:8443",
    ):
        env_dev = {
            **env_missing,
            "OMNEA_API_BASE_URL": dev_url,
            "OMNEA_ALLOW_DEV_URL": "1",
        }
        res_dev = subprocess.run(
            ["node", str(check_script)],
            env=env_dev,
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert res_dev.returncode != 0
        assert "RELEASE BUILD FAILED" in res_dev.stderr


@pytest.mark.unit
def test_android_dev_url_validator_and_no_leftover_debug_cert() -> None:
    """Every Android build requires HTTPS URL and blocks dev hosts unless OMNEA_ALLOW_DEV_URL=1."""
    assert not (ANDROID_DIR / "app" / "src" / "debug").exists(), (
        "Temporary src/debug certificate config must not remain in repo"
    )
    validate_script = MOBILE_DIR / "scripts" / "validate-api-url.js"
    assert validate_script.is_file()

    base_env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("OMNEA_API_BASE_URL", "OMNEA_ALLOW_DEV_URL", "OMNEA_RELEASE_BUILD")
    }

    # Missing URL -> fail
    r_missing = subprocess.run(
        ["node", str(validate_script)],
        env=base_env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert r_missing.returncode != 0
    assert "OMNEA_API_BASE_URL is required" in r_missing.stderr

    # HTTP URL -> fail
    r_http = subprocess.run(
        ["node", str(validate_script)],
        env={**base_env, "OMNEA_API_BASE_URL": "http://api.omnea.example"},
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert r_http.returncode != 0
    assert "must use https://" in r_http.stderr

    # 127.0.0.1 without OMNEA_ALLOW_DEV_URL=1 -> fail
    r_dev_blocked = subprocess.run(
        ["node", str(validate_script)],
        env={**base_env, "OMNEA_API_BASE_URL": "https://127.0.0.1:8443"},
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert r_dev_blocked.returncode != 0
    assert "OMNEA_ALLOW_DEV_URL=1" in r_dev_blocked.stderr

    # 127.0.0.1 with OMNEA_ALLOW_DEV_URL=1 on non-release -> exit 0
    r_dev_ok = subprocess.run(
        ["node", str(validate_script)],
        env={
            **base_env,
            "OMNEA_API_BASE_URL": "https://127.0.0.1:8443",
            "OMNEA_ALLOW_DEV_URL": "1",
        },
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert r_dev_ok.returncode == 0
    assert "https://127.0.0.1:8443" in r_dev_ok.stdout

    # Gradle release guard, R8 minification, bumped versionCode, and env-based signing config
    build_gradle = (ANDROID_DIR / "app" / "build.gradle").read_text(encoding="utf-8")
    assert "RELEASE BUILD FAILED" in build_gradle
    assert "OMNEA_API_BASE_URL" in build_gradle
    assert "minifyEnabled true" in build_gradle
    assert "shrinkResources true" in build_gradle
    assert "OMNEA_KEYSTORE_PATH" in build_gradle
    assert "versionCode 2" in build_gradle
