# Omnea Privacy Policy (Draft for Review)

> **Hosted Live URL:** `https://<YOUR_DEPLOYED_DOMAIN>/privacy` (implemented at `/privacy` in FastAPI and synced to `public/privacy/index.html`)  
> **Review Before Publishing:** Replace placeholder contact email (`privacy@omnea.ai`) and legal entity name if operating under a distinct corporate subsidiary.

**Effective Date:** December 15, 2026

## 1. Information We Collect

Omnea collects only the data required to operate enterprise procurement orchestration workflows inside an organization's isolated tenant workspace:

- **Account Information:** Organization workspace identifier (`tenant_id`), work email address, full name, RBAC role assignments, and authentication credentials (Argon2id password hashes and optional TOTP two-factor secrets).
- **Procurement Request Content:** Request titles, descriptions, estimated spend/budget amounts, comments, vendor selections, and approval or delegation decisions submitted via the mobile app, web UI, or enabled workspace ingress webhooks.
- **Uploaded Documents:** Purchase quotes, vendor contracts, and security review documents (such as SOC 2 PDF reports) uploaded by authorized organization members (up to 50 MB per attachment).
- **Device & Notification Tokens:** Firebase Cloud Messaging (FCM) device registration tokens (stored with SHA-256 token hash, device platform `android`/`ios`, and notification preferences) when the user explicitly opts in to mobile push notifications.

Omnea does **not** collect precise GPS location, payment card numbers, health data, contacts lists, SMS/call logs, or third-party ad/analytics telemetry.

## 2. How We Use Information

- Authenticate users, enforce tenant Row-Level Security (RLS) and role-based access control, and prevent unauthorized access or CSRF attacks.
- Parse natural-language procurement intake requests, extract structured vendor/budget attributes, analyze uploaded security/contract documents, and route approvals.
- Sync approved purchase orders and financial commitments to an organization's configured ERP connector.
- Send transactional workflow emails and optional push notifications for pending approvals and request status updates.

## 3. Storage, Security & Retention

- **Encryption in Transit:** All API requests and WebView traffic require HTTPS/TLS. Android release builds disable cleartext HTTP (`usesCleartextTraffic=false`) and trust system certificate authorities only.
- **On-Device Storage:** Mobile access, refresh, and CSRF tokens reside in **Android Keystore** (`SecureStoragePlugin`) and are cleared on sign-out or account deletion—never written to `localStorage` or URL parameters.
- **Retention Schedule:**
  - Access JWTs expire after **15 minutes**; rotating refresh sessions expire after **7 days**.
  - Inbound workspace ingress queue records retain for **7 days** by default (`QUEUE_RETENTION_DAYS`).
  - Registered push notification tokens are deactivated upon sign-out and deleted permanently upon account deletion.
  - Organization procurement records and tamper-evident SHA-256 hash-chained audit logs persist per the organization's compliance retention requirements; deleting a user account removes personal email, full name, password hash, TOTP secret, active sessions, and push tokens while anonymizing the user identity reference.

## 4. Third-Party Service Providers

Depending on the organization's deployment configuration, data necessary to fulfill requested workflows may be processed by:

- **LLM Provider:** Configured via `LiteLLM` (`LLM_MODEL`, default Google Gemini `gemini/gemini-3.1-flash-lite` or administrator-configured OpenAI-compatible endpoint) for intake extraction and document/TPRM analysis. Telemetry reporting is disabled on the client (`litellm.telemetry = False`).
- **Transactional Email Provider:** Administrator-configured email service (`Resend`, `Postmark`, or `AWS SES`) for email verification, password resets, invitations, deletion confirmations, and workflow alerts.
- **Firebase Cloud Messaging (Google Firebase):** Delivers optional Android push notifications to opted-in device tokens (`FCM_PROJECT_ID`).

## 5. Account & Data Deletion

Users can permanently delete their personal account, credentials, sessions, and registered device push tokens through either mechanism:

- **In-App:** Sign in &rarr; open User Account Menu &rarr; **Account & Data Deletion** (`#/app/account-deletion`) &rarr; confirm password and type `DELETE`.
- **Web Request (if app is uninstalled):** Visit `https://<YOUR_DEPLOYED_DOMAIN>/account-deletion` to confirm deletion using either a single-use 2-hour email verification link or email + password (+ TOTP if enabled).

For workspace-level data export or deletion requests, contact your tenant administrator or **privacy@omnea.ai**.
