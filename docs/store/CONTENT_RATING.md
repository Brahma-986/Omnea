# Play Console Content Rating & Target Audience Answers (Draft)

---

## 1. Target Audience & Content

| Play Console Question | Answer | Rationale |
| :--- | :--- | :--- |
| **Target age groups** | **18 and over** | Enterprise B2B procurement & financial approval application intended strictly for corporate employees/administrators. |
| **Could your store listing appeal to children?** | **No** | UI, copy, and branding are strictly business/enterprise procurement workflows. |
| **News App Declaration** | **No** | Not a news publication app. |
| **COVID-19 / Health App** | **No** | Not applicable. |
| **Ads Declaration** | **No, my app does not contain ads** | Zero third-party ad SDKs or ad placements. |

---

## 2. IARC Content Rating Questionnaire Answers

Select category: **Utility, Productivity, Communication, or Other** (Enterprise Utility / Business Workflow).

| Question Area | Answer | Notes |
| :--- | :--- | :--- |
| **Violence / Gore / Fear / Sexual Content / Profanity** | **No** across all items | Business procurement data only; no entertainment or mature media. |
| **Controlled Substances / Gambling / Firearms** | **No** | Zero simulated gambling, alcohol/tobacco promotion, or weapons content. |
| **Does the app natively allow users to interact or exchange content with other users?** | **Yes** (Enterprise organization-scoped comments, procurement intake requests, & document attachments) | Explain honestly if asked: restricted strictly to authenticated members of the same corporate tenant; no public social feed, no anonymous matchmaking, and no public discovery. |
| **Does the app share the user's current physical location with other users?** | **No** | App does not request `ACCESS_FINE_LOCATION` or `ACCESS_COARSE_LOCATION`. |
| **Does the app allow users to purchase digital goods?** | **No** | No Google Play Billing or consumer digital goods purchases. Internal corporate purchase requests sync to enterprise ERP ledgers. |
| **Does the app contain web browser access to arbitrary unfiltered internet content?** | **No** | Capacitor WebView `allowNavigation` restricts navigation exclusively to bundled `https://localhost` UI assets and the configured API hostname (`OMNEA_API_BASE_URL`). |

**Expected Resulting Rating:** PEGI 3 / ESRB Everyone (E) / USK 0 (or equivalent clean business-app rating; final certificate is generated upon submitting Play Console's IARC form).
