# Omnea Android Store & Deferred Security Hardening Notes

This document records client-side mobile hardening controls intentionally deferred prior to initial Play Store release, along with compensating controls, rationale, and triggers for future enforcement.

---

## Baseline Controls Enforced Today (Active in Release Builds)

| Control | Implementation | Verification |
| :--- | :--- | :--- |
| Transport Security (`HTTPS`-only) | `android:usesCleartextTraffic="false"`, `network_security_config.xml` (`cleartextTrafficPermitted="false"`, `<certificates src="system" />` only, zero `<debug-overrides>`), Capacitor `androidScheme: "https"`, `cleartext: false`, `allowMixedContent: false`, and release build fail-closed check requiring `https://` `OMNEA_API_BASE_URL` | `scripts/scan_android_apk.py`, `test_android_shell_hardening.py` |
| Minimum & Target SDK Baseline | `minSdkVersion = 26` (Android 8.0 Oreo), `targetSdkVersion = 35` (Android 15) | `variables.gradle`, `scan_android_apk.py` |
| Data-at-Rest & Backup Protection | `android:allowBackup="false"`, `android:fullBackupContent="false"`, `data_extraction_rules.xml` disabling cloud backup & device transfer; tokens stored in Android Keystore via `SecureStoragePlugin` (never `localStorage` or URLs) | `OmneaInstrumentedFlowsTest.java`, `test_android_emulator_session.py` |
| Screen Capture & Tapjacking Protection | `MainActivity.java` sets `WindowManager.LayoutParams.FLAG_SECURE` and `DecorView.setFilterTouchesWhenObscured(true)` | `OmneaInstrumentedFlowsTest.java` |
| Task Hijacking (StrandHogg) Mitigation | `MainActivity` declares `android:launchMode="singleInstance"` and `android:taskAffinity=""`; only `.MainActivity` is exported without permission guard | `AndroidManifest.xml`, `mobsfscan` |
| WebView & Code Hardening | `webContentsDebuggingEnabled: false`, zero inline scripts (`script-src 'self'`), strict `allowNavigation` API origin allowlist, R8 shrinking/obfuscation (`minifyEnabled true`, `shrinkResources true`) | `capacitor.config.ts`, release APK & AAB build |

---

## Deferred Controls & Rationale

### 1. TLS Certificate / Public-Key Pinning (`android_certificate_pinning`) & Certificate Transparency (`android_certificate_transparency`)

- **Scanner Signal:** `mobsfscan` `INFO` (`CWE-295`, OWASP `MSTG-NETWORK-4`).
- **Why Deferred:** Omnea's FastAPI backend deploys behind managed cloud TLS termination (Vercel / Render / reverse-proxy ACME certificates) that automatically rotates leaf and intermediate certificates on 60–90 day schedules. Hard-coding leaf or single-intermediate pins in `network_security_config.xml` (`<pin-set>`) risks bricking installed Android clients whenever a managed edge provider rotates CAs before users update the app.
- **Compensating Controls:**
  - `network_security_config.xml` permits **only** system-trusted CAs (`<certificates src="system" />`) with zero user-installed CA trust and zero `<debug-overrides>`.
  - Both Android (`usesCleartextTraffic="false"`) and Capacitor (`cleartext: false`, `OMNEA_API_BASE_URL` `https://` build gate) forbid plaintext HTTP downgrades.
- **Trigger to Enable:** Dedicated custom API ingress domain with fixed Root/SPKI intermediate control and documented backup-pin rotation + expiration monitoring (`pin-set` with primary + offline backup SPKI SHA-256 hashes and OTA forced-upgrade policy).

### 2. Client-Side Root Detection (`android_root_detection`)

- **Scanner Signal:** `mobsfscan` `INFO` (`CWE-919`, OWASP `MSTG-RESILIENCE-1`).
- **Why Deferred:** Client-side root checks (`su` binary probes, build-tags checks, Magisk heuristics) are trivial to hook/bypass with Frida or Zygisk hide modules and frequently produce false positives on custom enterprise ROMs or developer-provisioned hardware, degrading availability without providing trustworthy server security.
- **Compensating Controls:**
  - All authorization, tenant isolation, approval separation-of-duties, and audit integrity are enforced server-side (PostgreSQL RLS, RBAC permission dependencies, short-lived signed JWTs, and CSRF validation).
  - Sensitive tokens reside in Android Keystore (`SecureStoragePlugin`), and `FLAG_SECURE` prevents background switcher/screenshot leakage.
- **Trigger to Enable:** Enterprise customer MDM/compliance contract explicitly requiring telemetry warning or client-side soft/hard gating on rooted devices.

### 3. Google Play Integrity API Attestation (Legacy SafetyNet `android_safetynet_api`)

- **Scanner Signal:** `mobsfscan` `INFO` (`CWE-353`, OWASP `MSTG-RESILIENCE-1`; `mobsfscan` references legacy SafetyNet, which Google deprecated in favor of the **Play Integrity API**).
- **Why Deferred:** Play Integrity requires an active Google Play Console / Google Cloud project link, Play Store distribution track (APK side-loading in pre-store QA and emulator environments does not pass `MEETS_STRONG_INTEGRITY` / Play licensing), and a backend Play Integrity token-decryption verification service (`integrity.googleapis.com`).
- **Compensating Controls:**
  - Authenticated actions require valid tenant user accounts, email verification, optional TOTP MFA, CSRF tokens, and optional local biometric verification (`@capgo/capacitor-native-biometric`) before high-trust approvals.
- **Trigger to Enable:** Production Google Play Store GA rollout; integrate Play Integrity classic/standard verdicts on high-risk endpoints (`/auth/login`, `/api/v1/approvals/{id}/decide`) while preserving explicit enterprise-MDM side-load allowlist exceptions if needed.

### 4. Scanner Regex Heuristics Already Satisfied at Runtime

- `mobsfscan` reports `INFO` advisories for `android_detect_tapjacking` and `android_prevent_screenshot` when scanning `MainActivity.java` line patterns.
- Both controls are **already enforced** in `MainActivity.java` via `getWindow().setFlags(WindowManager.LayoutParams.FLAG_SECURE, WindowManager.LayoutParams.FLAG_SECURE)` and `getWindow().getDecorView().setFilterTouchesWhenObscured(true)`, and verified by `OmneaInstrumentedFlowsTest.java` on emulator.
