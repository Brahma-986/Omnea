# Omnea Mobile Shell Architecture Plan

## Decision: Capacitor Wrapping `public/`

Omnea selects **Ionic Capacitor** (`webDir: "public"`) to package the existing vanilla-JS SPA built by `scripts/build-frontend.js` into native iOS and Android binaries without duplicating procurement UI logic.

### Tradeoffs vs TWA and React Native (5 Lines)

1. **Capacitor vs TWA (Deployment Scope):** TWA is Android-only via Chrome Custom Tabs, whereas Capacitor ships both iOS (`capacitor://localhost`) and Android (`https://localhost`) from a single `public/` bundle.
2. **Capacitor vs TWA (Offline & Native Secure Storage):** TWA relies on browser storage and lacks an offline JS-to-Keychain bridge; Capacitor integrates native iOS Keychain / Android Keystore plugins and bundled offline UI assets cleanly.
3. **Capacitor vs TWA (Auth & Control):** Capacitor embeds our audited zero-inline-script SPA directly with explicit origin allowlists and controlled WebView cookie/header behavior instead of depending on external Chrome availability.
4. **Capacitor vs React Native (Time-to-Ship & Parity):** Rewriting 14+ role-based views (intake chat, approval inbox, TPRM diffs, legal/finance workflows) in React Native would duplicate UI engineering and slow feature parity.
5. **Capacitor vs React Native (Security & Maintenance):** Keeping one vanilla-JS frontend preserves strict CSP (`script-src 'self'`), existing CSRF/RBAC contracts, and a single UI test/accessibility surface while retaining native bridge hooks for Step 2+.

---

## Build-Time Configuration & Origin Model

- **Static Asset Pipeline (`scripts/build-frontend.js`)**: `npm run build` synchronizes `services/api/src/api/static/` into `public/` and writes `js/config.js` (no inline `<script>` tags) using the build-time environment variable `OMNEA_API_BASE_URL` (default `""` for same-origin web deployments; explicit HTTPS API base URL for packaged Capacitor builds; never hard-coded to `localhost`).
- **CORS Allowlist (`services/api/src/api/main.py`)**: `CORSMiddleware` explicitly permits Capacitor WebView origins `capacitor://localhost` (iOS) and `https://localhost` (Android) alongside configured `FRONTEND_URL` / `CORS_ORIGINS` and local dev origins, with `allow_credentials=True` and explicit `X-CSRF-Token`, `Authorization`, `X-Tenant-ID` headers (never wildcard `*`).

---

## Minimum CSP Change & Justification

The existing `SecurityHeadersMiddleware` in `services/api/src/api/main.py` enforces:

```text
default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none';
```

- **Minimum Change**: Keep every directive unchanged (`script-src 'self'` remains strictly enforced with zero `'unsafe-inline'` or `'unsafe-eval'`, and `frame-ancestors 'none'` stays intact). Extend **`connect-src`** from `'self'` to include the configured external API origin (`FRONTEND_URL` / `PUBLIC_API_ORIGIN`, when configured and distinct from `'self'`) and/or WebView scheme origins when served cross-origin.
- **Justification**: When the Capacitor WebView serves static assets from `capacitor://localhost` or `https://localhost`, `'self'` covers only the bundled WebView origin. Allowing only the explicit API origin in `connect-src` is the minimal change required for `fetch()` REST requests, `/auth/*`, and `EventSource` SSE connections to reach the FastAPI backend without relaxing script execution or framing protections.

---

## WebView Authentication, CSRF, & Real-Time SSE

- **Zero Tokens in `localStorage` or URLs**: `state.js` keeps `access_token`, `refresh_token`, and `csrf_token` in memory only (and syncs with a native secure-storage bridge such as Capacitor Keychain/Keystore or Electron safeStorage when available). Theme (`omnea_theme`), active role preference (`omnea_active_role`), and onboarding flags remain non-secret UI preferences.
- **Session Persistence & Refresh**:
  - Same-origin web deployments rely on `httpOnly` `access_token` (`Path=/`) and `refresh_token` (`Path=/auth`) cookies paired with `credentials: 'include'` and automatic silent `POST /auth/refresh` hydration on reload.
  - Cross-origin Capacitor WebViews (`capacitor://localhost` / `https://localhost`) send `Authorization: Bearer <token>`, `X-CSRF-Token`, and `refresh_token` via native secure storage when cross-site cookies are restricted, or `SameSite=None; Secure` cookies when `COOKIE_CROSS_SITE=true` over HTTPS.
- **CSRF Protection**: `CSRFValidationMiddleware` continues enforcing `X-CSRF-Token` validation against the session record on all mutating `POST`/`PUT`/`PATCH`/`DELETE` routes (except explicit `CSRF_EXEMPT_PATHS`), injected automatically by `api.js`.
- **SSE Ticket Flow + Polling Fallback**: `state.initSseStream()` obtains a single-use ticket via `POST <API_BASE_URL>/api/v1/events/ticket` (with `Authorization` header + `credentials: 'include'`) and opens `EventSource(<API_BASE_URL>/api/v1/events/stream?ticket=...)`—never placing JWTs in URLs. If `EventSource` fails repeatedly (e.g., mobile background suspension or proxy cutoff), `state.js` falls back to bounded `/api/v1/notifications` polling until SSE recovers.

---

## Mobile UI & Accessibility Standards

- **Viewport & Safe Areas**: `viewport-fit=cover` in `index.html` with `env(safe-area-inset-top/right/bottom/left)` applied to headers, drawers, bottom navigation, and main workspaces.
- **360px Layout & Touch Targets**: Responsive breakpoints at `<= 900px` and `<= 480px`, `>= 44px x 44px` interactive touch targets, horizontal overflow prevention (`overflow-x: hidden`, scrollable tables/steppers), `@media (hover: hover)` guards (zero hover-only controls), and role-aware bottom navigation + backdrop-dismissible collapsible drawer.
- **Verification**: Audited with Playwright `Pixel 7` mobile tests (`tests/e2e/test_mobile_playwright.py`) and Google Lighthouse mobile accessibility audits (`scripts/run_lighthouse_audit.py`).

---

## Step 3 Native Capabilities (`native_bridge.js`)

- **Push Notifications (`@capacitor/push-notifications`)**: Authenticated device tokens register via `POST /api/v1/notifications/devices` (with CSRF + Bearer/cookie auth and tenant RLS on `device_push_tokens`), deactivate on sign-out (`DELETE /api/v1/notifications/devices`), and validate push deep-links against `/app/...` before navigating. Server dispatch via `FcmPushDispatcher` activates only when `FCM_PROJECT_ID` + `FCM_CREDENTIALS_JSON` are provided at runtime (no `google-services.json` or private keys committed).
- **Biometric Unlock (`@capgo/capacitor-native-biometric`)**: Opt-in preference gates Keystore session restoration (`state.hydrateSession()`) and approval sign-off (`approver_inbox.js`) behind native biometric verification; failures/cancellations fail closed to login.
- **Native File Picker (`@capawesome/capacitor-file-picker`)**: Intake chat attachments (`intake_chat.js`) and TPRM PDF intake (`security_views.js`) use the native Android document picker with type and 50MB size checks, falling back to `<input type="file">` on desktop browsers.

---

## Step 4 Testing, Hardening, Performance & Known Gaps

- **Multi-Profile Android E2E (`tests/e2e/test_android_e2e_flows.py`)**: Verified sign up (`/signup`), login (`/login`), conversational intake (`/app/requests/new`), cross-user approval (`/app/approvals`), push notification deep-link handling (including sanitization of external URLs), and zero `/api/v1/*` `401` responses across:
  - `Small_Phone_API_34` (`Nexus 4`, API 34, `768x1280`): avg cold start `5129.3ms` (`[6586, 5126, 3676]`), `102227 KB` PSS.
  - `Large_Phone_API_36` (`pixel_6_pro`, API 36, `1440x3120`): avg cold start `6838.3ms` (`[9263, 6090, 5162]`), `123545 KB` PSS.
- **AndroidX Instrumented Tests (`OmneaInstrumentedFlowsTest.java`)**: `:app:connectedDebugAndroidTest` (2/2 tests passed on `Small_Phone_API_34`) validating `FLAG_ALLOW_BACKUP == 0`, cleartext disabled, `FLAG_SECURE`, `setFilterTouchesWhenObscured(true)`, `https://localhost` WebView mount, and `callActivityOnNewIntent` push deep-link safety.
- **Stale/Expired Token Refresh Hygiene (`state.js`, `api.js`, `tests/e2e/test_mobile_playwright.py`)**: `isJwtStaleOrExpired()` proactively triggers `/auth/refresh` (with `X-Omnea-Client: capacitor` / `desktop` for refresh-token rotation) before dispatching any `/api/v1/*` request on stale/expired JWTs.
- **Security Scan Remediation**: Fixed StrandHogg `android_task_hijacking1` & `android_task_hijacking2` (`launchMode="singleInstance"` + `taskAffinity=""` in `AndroidManifest.xml`) and tapjacking (`setFilterTouchesWhenObscured(true)` in `MainActivity.java`). Final `scripts/scan_android_apk.py` on `app-release-unsigned.apk` reports `0 high, 0 medium, 0 low, 0 info` (13 checks passed); `mobsfscan v1.2.0` reports `0 ERROR, 0 WARNING` (6 advisory `INFO` items).
- **Known Gaps (Closed & Remaining)**:
  - **Minimum SDK Raised (`24 -> 26`)**: `minSdkVersion` was raised from `24` (Android 7.0) to **`26` (Android 8.0 Oreo)** in `apps/mobile/android/variables.gradle` and enforced by `scripts/scan_android_apk.py`.
    - *Tradeoff:* Dropping API 24–25 (~1% legacy global consumer share, overwhelmingly EOL devices without security patches) provides native `NotificationChannel` support without legacy compat shims, native Adaptive Icons (`mipmap-anydpi-v26`), stronger Keystore AES-GCM/hardware backing and background execution guarantees, and removes legacy Android 7.x WebView/TLS vulnerabilities—making it the right baseline for enterprise B2B procurement deployments.
  - Physical Android hardware (`1ebce94d` / `CPH2551`) was tested with `adb reverse` removed (`adb reverse --remove-all`), verifying Keystore/Push plugin initialization, strict release manifest/network-security hardening (`allowBackup="false"`, `usesCleartextTraffic="false"`, system-only CA trust), and live HTTPS connectivity attempts to `omnea-h1r29x46v-brahma-bathijas-projects.vercel.app`.
  - **Blocked on Deployed Host Protection / Auth**: Live end-to-end mobile login, intake submission, closed-app FCM push against `https://omnea-h1r29x46v-brahma-bathijas-projects.vercel.app`, `/health` `200`, and Vercel host env var audit could not complete because the Vercel deployment currently returns `302` (`Protected by Vercel Authentication` -> `vercel.com/sso-api`) to unauthenticated clients and `vercel` CLI is not authenticated locally.
  - Google Play Store closed/open testing and Play Store review remain untested.
  - Deferred client-side hardening items (TLS certificate/public-key pinning, Certificate Transparency, root detection, Play Integrity API attestation) are documented with rationale and rollout triggers in [SECURITY_NOTES.md](file:///c:/Users/ASUS/Desktop/Omnea/docs/store/SECURITY_NOTES.md).

---

## Public HTTPS Reachability, Offline Resilience & Verification Status

- **Fail-Closed Android API URL Guard (`validate-api-url.js`, `check-release-env.js`, `build.gradle`)**:
  - Every `android:sync`, `android:debug`, `android:release`, and Android Gradle build fails unless `OMNEA_API_BASE_URL` uses `https://`.
  - Local/emulator hosts (`localhost`, `127.0.0.1`, `10.0.2.2`, `0.0.0.0`, `::1`, `*.localhost`) are rejected by default unless `OMNEA_ALLOW_DEV_URL=1` is passed on a non-release build. Release builds (`android:release`, `assembleRelease`, `bundleRelease`) reject `OMNEA_ALLOW_DEV_URL=1` unconditionally.
  - Temporary `apps/mobile/android/app/src/debug/` certificate overrides are removed and blocked by unit tests.
- **Strict Backend Origins, Host Validation & Base64 FCM Credentials**:
  - Replaced wildcard `.vercel.app` CORS regex with an explicit origin allowlist (Capacitor origins `https://localhost`, `capacitor://localhost`, plus configured/deployed origins) and enforced `TrustedHostMiddleware` in `services/api/src/api/main.py`.
  - Added Base64 decoding (with raw JSON fallback) in `FcmPushDispatcher._parse_credentials_json()` for cloud hosting env vars.
- **Mobile Offline Resilience & Connection Error UX (`api.js`, `state.js`, `app.js`, views)**:
  - Uncached network/server failures render `.connection-error-card` displaying only the configured hostname (never tokens), classified error type (`offline`, `dns`, `tls`, `timeout`, `server_error`), and a **Retry** button (`#connection-retry-btn`).
  - `Store.probeBackendConnectivity()` retries with exponential backoff on `online` / resume, silently refreshing stale tokens without logging out on transient network outages.
  - Cold-start Keystore session restoration works when offline at launch, displaying cached read-only snapshots with `#global-offline-banner` and disabling mutating actions.

---

## Step 5 Release Signing, R8 Shrinking & Store Packaging

1. **Generate an Upload Keystore (Outside Repo, Never Committed):**
   ```powershell
   keytool -genkeypair -v -keystore C:\secure-keys\omnea-upload.jks `
     -alias omnea-upload -keyalg RSA -keysize 4096 -validity 10000
   ```
   Store `omnea-upload.jks` in a secrets vault / offline backup. `.gitignore` explicitly excludes `*.jks`, `*.keystore`, `*.p12`, `*.pfx`, `keystore.properties`, `signing.properties`, and `google-services.json`.

2. **Environment-Driven Signing (`apps/mobile/android/app/build.gradle`):**
   - `versionCode` bumped to `2` (`versionName "1.0.1"`).
   - Release build enables R8 code shrinking/obfuscation (`minifyEnabled true`, `shrinkResources true`) with explicit Capacitor plugin keep rules in `apps/mobile/android/app/proguard-rules.pro`.
   - Set environment variables when building a signed release AAB/APK:
     - `OMNEA_API_BASE_URL` (`https://...`, enforced fail-closed by `check-release-env.js` and Gradle)
     - `OMNEA_KEYSTORE_PATH`
     - `OMNEA_KEYSTORE_PASSWORD`
     - `OMNEA_KEY_ALIAS`
     - `OMNEA_KEY_PASSWORD`

3. **Build Commands:**
   ```powershell
   npm run android:release                  # Syncs assets + builds signed R8 AAB (app-release.aab)
   node apps/mobile/scripts/run-gradle.js assembleRelease  # Builds signed R8 APK (app-release.apk)
   ```
