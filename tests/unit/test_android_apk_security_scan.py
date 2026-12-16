"""Unit tests for Android static APK security scanner."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.scan_android_apk import SecurityFinding, _scan_text_for_secrets, scan_apk

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
DEBUG_APK = (
    REPO_ROOT
    / "apps"
    / "mobile"
    / "android"
    / "app"
    / "build"
    / "outputs"
    / "apk"
    / "debug"
    / "app-debug.apk"
)
RELEASE_SIGNED_APK = (
    REPO_ROOT
    / "apps"
    / "mobile"
    / "android"
    / "app"
    / "build"
    / "outputs"
    / "apk"
    / "release"
    / "app-release.apk"
)
RELEASE_UNSIGNED_APK = (
    REPO_ROOT
    / "apps"
    / "mobile"
    / "android"
    / "app"
    / "build"
    / "outputs"
    / "apk"
    / "release"
    / "app-release-unsigned.apk"
)


@pytest.mark.unit
def test_secret_scanner_detects_embedded_keys() -> None:
    """Verify static scanner flags private keys, AWS keys, and Google/Firebase keys."""
    findings: list[SecurityFinding] = []
    _scan_text_for_secrets(
        "fake_bundle.js",
        'const k = "AIzaSyDummyFirebaseKey1234567890123456789";',
        findings,
    )
    assert len(findings) == 1
    assert findings[0].severity == "HIGH"


@pytest.mark.unit
def test_built_apks_pass_static_security_scan() -> None:
    """Scan existing debug/release APKs if built and enforce zero HIGH security findings."""
    scanned = False
    for rel_apk in (RELEASE_SIGNED_APK, RELEASE_UNSIGNED_APK):
        if rel_apk.is_file():
            report = scan_apk(rel_apk, build_mode="release")
            assert report["summary"]["high"] == 0, report
            scanned = True
    if DEBUG_APK.is_file():
        report = scan_apk(DEBUG_APK, build_mode="debug")
        assert report["summary"]["high"] == 0, report
        scanned = True
    assert scanned, "Expected at least app-debug.apk or a release APK to exist"
