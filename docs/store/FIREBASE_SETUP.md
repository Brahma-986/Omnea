# Omnea Android Firebase Cloud Messaging (FCM) Local Setup

Omnea uses `@capacitor/push-notifications` on Android and `FcmPushDispatcher` on the FastAPI backend. No `google-services.json` file or Firebase private key is ever committed to version control.

---

## 1. Create the Firebase Project & Register Android App

1. Open the [Firebase Console](https://console.firebase.google.com/) and click **Create a project** (e.g., `omnea-procure-prod` or `omnea-procure-staging`).
2. Inside the project overview, click the **Android** icon (**Add app**).
3. Enter the exact Android package name from `apps/mobile/android/app/build.gradle`:
   - **Android package name:** `com.omnea.procura`
   - **App nickname (optional):** `Omnea Mobile`
   - **Debug / Release SHA-1 signing certificate fingerprint (optional for FCM, recommended if enabling Firebase App Check later):** obtain via `keytool -list -v -keystore <path-to-keystore.jks> -alias <key-alias>`.
4. Click **Register app**, then click **Download `google-services.json`**.

---

## 2. Place `google-services.json` Locally (Excluded from Git)

1. Copy the downloaded file to:
   ```text
   apps/mobile/android/app/google-services.json
   ```
2. Verify `apps/mobile/android/app/build.gradle` already detects it automatically at build time:
   ```groovy
   try {
       def servicesJSON = file('google-services.json')
       if (servicesJSON.text) {
           apply plugin: 'com.google.gms.google-services'
       }
   } catch(Exception e) { ... }
   ```
3. Confirm Git ignores it before staging any commits:
   ```bash
   git check-ignore -v apps/mobile/android/app/google-services.json
   ```
   Expected match: `.gitignore:58:google-services.json`.

---

## 3. Configure Backend FCM HTTP v1 Credentials

1. In Firebase Console, go to **Project Settings -> Service accounts -> Firebase Admin SDK** and click **Generate new private key** (downloads a JSON key file outside the repository).
2. Set the backend runtime environment variables (in `.env` or secret manager, never committed):
   ```env
   FCM_PROJECT_ID=omnea-procure-prod
   FCM_CREDENTIALS_JSON={"type":"service_account","project_id":"...","private_key":"-----BEGIN PRIVATE KEY-----\n..."}
   ```
3. Rebuild and sync the Android project after placing `google-services.json`:
   ```bash
   OMNEA_API_BASE_URL=https://your-api-domain.example npm run android:sync
   ```
4. Verify push token registration (`POST /api/v1/notifications/devices`) and deep-link opening (`link=/app/requests/<id>`) on an Android device or Play-Services emulator.
