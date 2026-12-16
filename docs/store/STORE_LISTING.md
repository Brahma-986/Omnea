# Google Play Store Listing Draft & Manual Submission Checklist

> **Factual Accuracy Note:** Every claim below matches capabilities verified in this repository. Replace placeholder `<YOUR_DEPLOYED_DOMAIN>` and `support@omnea.ai` / `privacy@omnea.ai` with your production Play Console contact values before submitting.

---

## App Name (Max 30 chars)

```text
Omnea
```

## Short Description (Max 80 chars — Verified 72 chars)

```text
Enterprise procurement intake, approvals, and vendor risk orchestration.
```

## Full Description (Max 4000 chars)

```text
Omnea brings AI-native enterprise procurement orchestration, multi-stage approvals, and vendor compliance workflows to your Android device.

Built for procurement teams, approvers, finance, legal, and security reviewers, Omnea connects securely to your organization's deployed workspace so requests move forward without waiting on desktop email threads.

KEY CAPABILITIES (ROLE-BASED)
• Conversational Intake: Submit software, SaaS, and vendor requests with natural language guidance, automatic budget/vendor extraction, and direct document/quote uploads from your device.
• Mobile Approval Inbox: Review pending procurement steps, inspect risk context and budget impact, delegate approvals, and record audit-logged decisions with optional biometric confirmation.
• Request Tracking & Real-Time Updates: Follow request stages across Procurement, Finance, Legal, and Security/TPRM review with real-time event streaming and push notification deep links.
• Vendor & Compliance Workspaces: View vendor profiles, contracts, department budget caps, and uploaded SOC 2 / TPRM review findings (role-gated).

SECURITY & ENTERPRISE CONTROLS
• Strict Multi-Tenant Isolation: Enforced server-side via PostgreSQL Row-Level Security (RLS) and role-based access control.
• Android Keystore Protection: Session tokens are stored in Android Keystore—never in browser localStorage or URLs—with short-lived 15-minute access tokens and rotating refresh tokens.
• Device Hardening: HTTPS-only communication (cleartext disabled), optional biometric session and approval unlock, screenshot protection (FLAG_SECURE), and tapjacking protection.
• Cryptographic Audit Chain: Approval decisions, auth events, and system updates append to a SHA-256 hash chain for enterprise auditability.

SUPPORTED INTEGRATIONS (ADMIN-CONFIGURED)
• Workspace Ingress Webhooks: Slack Events API, Microsoft Teams, and inbound email ingress adapters.
• ERP Systems of Record: Built-in immutable PO/commitment ledger with NetSuite, SAP, and Workday connector support.
• Identity & SSO: Email/password authentication with Argon2id hashing, optional TOTP two-factor authentication, and Google/Microsoft OIDC SSO support.
• Messaging & AI Extraction: Configurable LLM extraction (LiteLLM / Gemini), transactional email (Resend, Postmark, or AWS SES), and Firebase Cloud Messaging (FCM) push notifications.

REQUIREMENTS
An active Omnea enterprise workspace and user account (or administrator invitation) is required to sign in. Organization admins configure backend ERP, SSO, and ingress integrations for their tenant.
```

---

## Store Categorization & Contact Metadata

| Play Console Field | Value | Notes |
| :--- | :--- | :--- |
| **Application Type** | App | — |
| **Category** | Business | Alternative secondary tag if supported: Productivity |
| **Tags (up to 5)** | Business, Productivity | Avoid consumer shopping tags (`Shopping`) since this is enterprise workflow orchestration |
| **Contact Email** | `support@omnea.ai` | Must be a monitored mailbox before Play Console review |
| **Privacy Policy URL** | `https://<YOUR_DEPLOYED_DOMAIN>/privacy` | Live hosted page implemented in repo (`/privacy`) |
| **Account Deletion URL** | `https://<YOUR_DEPLOYED_DOMAIN>/account-deletion` | Live hosted page implemented in repo (`/account-deletion`) |
| **Website URL** | `https://<YOUR_DEPLOYED_DOMAIN>/` | Root landing page |
| **Pricing** | Free (Enterprise workspace login) | In-app digital purchases: **None** |

---

## Complete Manual Play Console Field Checklist

Fill out these fields directly inside the **Google Play Console** web UI:

1. **Developer Account & Identity Verification:** Organization DUNS/tax details, verified public developer email (`support@omnea.ai`), and phone number.
2. **Release Creation (Internal / Closed Testing &rarr; Production):**
   - Generate offline upload keystore (`omnea-upload.jks`) outside repo; register SHA-1/SHA-256 for **Play App Signing**.
   - Build signed R8 `app-release.aab` (`OMNEA_API_BASE_URL=https://<YOUR_DEPLOYED_DOMAIN> npm run android:release`) and upload under **Production** or **Closed testing**.
   - Confirm `versionCode` >= `2`, `versionName` `1.0.1`, release notes.
3. **Store Listing (Main store listing):**
   - Paste App name, Short description (72 chars), and Full description from above.
   - Upload App icon (`512x512` PNG), Feature graphic (`1024x500` PNG), and at least 2 (ideally all 5) Phone screenshots from `docs/store/screenshots/`.
4. **App Content &rarr; Privacy Policy:** Enter live URL `https://<YOUR_DEPLOYED_DOMAIN>/privacy`.
5. **App Content &rarr; Data Safety:** Fill answers from [DATA_SAFETY.md](file:///c:/Users/ASUS/Desktop/Omnea/docs/store/DATA_SAFETY.md) including deletion URL `https://<YOUR_DEPLOYED_DOMAIN>/account-deletion`.
6. **App Content &rarr; Target Audience &amp; Content:** Select `18 and over` (`Not designed for children` — see [CONTENT_RATING.md](file:///c:/Users/ASUS/Desktop/Omnea/docs/store/CONTENT_RATING.md)).
7. **App Content &rarr; Content Rating (IARC):** Complete questionnaire using [CONTENT_RATING.md](file:///c:/Users/ASUS/Desktop/Omnea/docs/store/CONTENT_RATING.md) and submit for certificate.
8. **App Content &rarr; Ads / News / Financial / Government Declarations:** Declare **No ads**; **Not a news app**; **Not a consumer lending/trading app**; **Not a government app**.
9. **App Content &rarr; App Access:** Select **All or some functionality is restricted** and paste the **Google Reviewer Demo Credentials** (Requester + Approver accounts generated outside the repo via `scripts/seed_store_review_tenant.py`).
10. **Countries / Regions & Managed Google Play:** Choose target launch countries (and enable Managed Google Play if distributing privately to enterprise MDM customers).
