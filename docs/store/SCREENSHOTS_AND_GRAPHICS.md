# Phone Screenshot Plan & Feature Graphic Specification

---

## 1. Phone Screenshot Plan (5 Real App Screens)

Play Console requirements for Phone screenshots: JPEG or 24-bit PNG (no alpha recommended for upload), minimum `320px`, maximum `3840px`, aspect ratio up to `2:1` (standard `9:16` / Pixel `1080x1920` or `768x1280` emulator capture).

| # | Screen | Route | What It Demonstrates | Output File |
| :--- | :--- | :--- | :--- | :--- |
| 1 | **Enterprise Sign-In & Auth** | `#/login` | Clean enterprise login flow with email/password, forgot password, and hosted privacy/deletion footer links. | `docs/store/screenshots/01_login.png` |
| 2 | **Role Workspace Dashboard** | `#/app` | Authenticated procurement overview metrics, active request counts, and mobile bottom navigation. | `docs/store/screenshots/02_dashboard.png` |
| 3 | **Conversational Intake Chat** | `#/app/requests/new` | Natural-language procurement intake assistant with guided extraction and native attachment upload support. | `docs/store/screenshots/03_intake_chat.png` |
| 4 | **Approver Pending Inbox** | `#/app/approvals` | Role-gated Approver Inbox showing pending approval items ready for review/decision. | `docs/store/screenshots/04_approvals_inbox.png` |
| 5 | **My Procurement Requests** | `#/app/requests` | Searchable request registry with live SSE status updates, currency/amount metadata, and mobile navigation chrome. | `docs/store/screenshots/05_request_detail.png` |

---

## 2. Feature Graphic Specification (`1024 x 500` PNG)

Play Console **Feature graphic** rules:
- **Dimensions:** Exact **`1024 x 500` px**
- **Format:** PNG (24-bit / RGB) or JPEG (`<= 15 MB`)
- **Design Notes:** Uses Omnea's dark slate palette (`#0f172a` / `#1e293b`), accent blue (`#3b82f6`), the placeholder `Ω Omnea` badge (replaceable when final brand artwork is supplied), and concise factual copy (*"AI-Native Procurement Orchestration"*). Avoid small edge text that Play Store overlays crop.
- **Generated Asset:** `docs/store/screenshots/feature_graphic.png`
