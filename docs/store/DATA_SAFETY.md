# Google Play Console Data Safety Form Answers (Draft)

Use these exact factual responses when filling out **App content &rarr; Data safety** in Google Play Console.

---

## 1. Data Collection & Security Overview

| Play Console Question | Recommended Answer | Verification Basis in Code |
| :--- | :--- | :--- |
| **Does your app collect or share any of the required user data types?** | **Yes** | Authenticates accounts (`UserModel`), processes requests (`ProcurementRequestModel`), file uploads (`S3`), and FCM push tokens (`DevicePushTokenModel`). |
| **Is all of the user data collected by your app encrypted in transit?** | **Yes** | `usesCleartextTraffic="false"`, `network_security_config.xml` (`cleartextTrafficPermitted="false"`), Capacitor `cleartext: false`, and release build guard requiring `https://` `OMNEA_API_BASE_URL`. |
| **Which method of requesting account/data deletion do you offer?** | **In-app AND Web URL (`https://<YOUR_DEPLOYED_DOMAIN>/account-deletion`)** | Implemented at `#/app/account-deletion` (in-app) and public `/account-deletion` (`POST /auth/account/delete-request`, `delete-confirm`, `delete-with-credentials`). |
| **Do you provide a way for users to request deletion of specific data without deleting the account?** | **Optional / Partial** (Yes for push tokens via sign-out or disabling alerts) | Wait: Play only requires full account deletion when account deletion is offered, plus optional partial controls if offered; keep checkbox honest: select full account deletion + note sign-out/device token deactivation. |

---

## 2. Data Types Collected

Check **only** the following categories in Play Console (leave all other categories—Location, Financial Payment Cards, Health & Fitness, Contacts, Audio, Calendar, Web Browsing, Diagnostics/Crashlytics—**Unchecked**):

### A. Personal info
- **Name** (`UserModel.full_name`)
  - *Collected:* Yes (account creation / invitation acceptance) · *Shared:* No · *Ephemeral:* No
  - *Required or optional:* Required for workspace user provisioning
  - *Purposes:* **App functionality**, **Account management**
- **Email address** (`UserModel.email`)
  - *Collected:* Yes · *Shared:* Processed by configured transactional email provider (Resend / Postmark / AWS SES) solely for authentication/workflow emails (not sold or shared for ads) · *Ephemeral:* No
  - *Required or optional:* Required
  - *Purposes:* **App functionality**, **Account management**, **Security & fraud prevention** (lockout/verification)
- **User IDs** (`user_id`, `tenant_id`)
  - *Collected:* Yes · *Shared:* No · *Ephemeral:* No
  - *Required or optional:* Required
  - *Purposes:* **App functionality**, **Account management**, **Fraud prevention, security, and compliance** (PostgreSQL RLS & audit logging)

### B. Messages (User-Generated Workflow Text)
- **Other in-app messages** (Procurement intake chat prompts, justifications, approval comments)
  - *Collected:* Yes · *Shared:* Authorized intake prompts are sent to the tenant/server-configured LLM provider (`LiteLLM`) for structured field extraction; not used for advertising · *Ephemeral:* No (persisted in tenant procurement workspace DB)
  - *Required or optional:* Optional until user submits a procurement request
  - *Purposes:* **App functionality**

### C. Files and docs
- **Files and docs** (Uploaded vendor quotes, PDFs, or SOC 2 compliance reports selected via native file picker)
  - *Collected:* Yes (only when user picks/uploads a file) · *Shared:* Extracted text excerpts sent to configured LLM provider when TPRM/intake extraction runs; binary stored in S3-compatible object storage · *Ephemeral:* No
  - *Required or optional:* Optional
  - *Purposes:* **App functionality**, **Security & compliance**

### D. Device or other IDs
- **Device or other IDs** (Firebase Cloud Messaging registration token in `device_push_tokens`)
  - *Collected:* Yes (only when user grants Android notification permission / enables push alerts) · *Shared:* Transmitted to Google Firebase Cloud Messaging solely to route push notifications · *Ephemeral:* No (retained until sign-out/revocation or account deletion)
  - *Required or optional:* Optional
  - *Purposes:* **App functionality** (workflow & approval alerts)

---

## 3. Data Handling Confirmation Statements

- **No advertising or marketing sharing:** No user data is shared with third parties for advertising, profiling, or data brokering (`Collected` only; mark **Not Shared** per Google Play's service-provider exception where processors act strictly on Omnea's behalf under DPA—review with legal counsel if your LLM/email provider setup differs).
- **No child-directed collection:** App targets enterprise/business users (`18+`).
