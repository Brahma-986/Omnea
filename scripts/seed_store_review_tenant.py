"""Seed a live Google Play Reviewer demo tenant (Requester + Approver) and write credentials outside git."""

from __future__ import annotations

import argparse
import json
import secrets
import string
import sys
from pathlib import Path

import httpx


def _gen_password(length: int = 16) -> str:
    # Meets strict Omnea password policy (>=10 chars, upper, lower, digit, special) and shell-safe typing
    specials = "-_@."
    pool = string.ascii_letters + string.digits + specials
    core = [
        secrets.choice(string.ascii_uppercase),
        secrets.choice(string.ascii_lowercase),
        secrets.choice(string.digits),
        secrets.choice(specials),
    ]
    core.extend(secrets.choice(pool) for _ in range(max(0, length - len(core))))
    secrets.SystemRandom().shuffle(core)
    return "".join(core)


def seed_reviewer_tenant(
    api_url: str, tenant_tag: str | None = None, *, verify_tls: bool = True
) -> dict[str, str]:
    """Create a demo tenant with verified Requester & Approver users plus sample procurement data."""
    tag = tenant_tag or secrets.token_hex(4)
    admin_email = f"playreview.admin.{tag}@omnea-demo.example"
    req_email = f"playreview.requester.{tag}@omnea-demo.example"
    app_email = f"playreview.approver.{tag}@omnea-demo.example"
    admin_pw = _gen_password()
    req_pw = _gen_password()
    app_pw = _gen_password()

    with httpx.Client(base_url=api_url.rstrip("/"), verify=verify_tls, timeout=30.0) as client:
        # 1. Provision organization + tenant_admin
        su = client.post(
            "/auth/signup",
            json={
                "organization_name": f"Omnea Play Review Demo ({tag})",
                "full_name": "Play Review Admin",
                "email": admin_email,
                "password": admin_pw,
            },
        )
        su.raise_for_status()
        su_data = su.json()
        tenant_id = su_data["tenant_id"]

        ve = client.post(
            "/auth/verify-email",
            json={"token": su_data["verification_token"]},
        )
        ve.raise_for_status()

        login_admin = client.post(
            "/auth/login",
            json={"email": admin_email, "password": admin_pw},
        )
        login_admin.raise_for_status()
        admin_tok = login_admin.json()
        admin_headers = {
            "Authorization": f"Bearer {admin_tok['access_token']}",
            "X-CSRF-Token": admin_tok["csrf_token"],
        }

        # 2. Invite & activate Requester + Approver
        for email, role, full_name, pw in (
            (req_email, "requester", "Demo Requester", req_pw),
            (app_email, "approver", "Demo Approver", app_pw),
        ):
            inv = client.post(
                "/invitations",
                headers=admin_headers,
                json={"email": email, "role": role},
            )
            inv.raise_for_status()
            inv_json = inv.json()
            inv_tok = (
                inv_json.get("invitation_token")
                or inv_json.get("invite_token")
                or inv_json.get("token")
            )
            acc = client.post(
                "/invitations/accept",
                json={"token": inv_tok, "password": pw, "full_name": full_name},
            )
            acc.raise_for_status()

        # 3. Sign in as Requester & create a sample procurement request (triggers pending approval)
        login_req = client.post(
            "/auth/login",
            json={"email": req_email, "password": req_pw, "tenant_id": tenant_id},
        )
        login_req.raise_for_status()
        req_tok = login_req.json()
        req_headers = {
            "Authorization": f"Bearer {req_tok['access_token']}",
            "X-CSRF-Token": req_tok["csrf_token"],
        }
        intake = client.post(
            "/api/v1/requests/intake/chat",
            headers=req_headers,
            json={
                "message": (
                    "Purchase 12 annual Figma Enterprise design seats for Product Design team "
                    "costing $18000 due next month with SOC2 Type II report verified"
                )
            },
        )
        intake.raise_for_status()
        intake_data = intake.json()

    return {
        "api_url": api_url.rstrip("/"),
        "tenant_id": tenant_id,
        "requester_email": req_email,
        "requester_password": req_pw,
        "approver_email": app_email,
        "approver_password": app_pw,
        "admin_email": admin_email,
        "admin_password": admin_pw,
        "sample_request_id": str(intake_data.get("request_id") or ""),
    }


def format_credentials_markdown(creds: dict[str, str]) -> str:
    return "\n".join(
        [
            "# Omnea Google Play Reviewer Test Credentials (DO NOT COMMIT TO GIT)",
            "",
            f"- **API / App Server URL:** `{creds['api_url']}`",
            f"- **Tenant ID:** `{creds['tenant_id']}`",
            f"- **Sample Request ID:** `{creds['sample_request_id']}`",
            "",
            "## Account 1 — Requester Role",
            f"- **Email:** `{creds['requester_email']}`",
            f"- **Password:** `{creds['requester_password']}`",
            "- **TOTP 2FA:** Disabled for Play review access",
            "",
            "## Account 2 — Approver Role",
            f"- **Email:** `{creds['approver_email']}`",
            f"- **Password:** `{creds['approver_password']}`",
            "- **TOTP 2FA:** Disabled for Play review access",
            "",
            "## Instructions for Google Play App Review Team",
            "1. Launch Omnea and sign in with **Account 1 (Requester)**.",
            "2. Inspect **Dashboard**, **Requests**, or tap **New** to submit a procurement intake request.",
            "3. Sign out via the top-right user menu, then sign in with **Account 2 (Approver)** to review and decide pending items in **Inbox**.",
            "4. Account deletion may be tested on any newly created account via User Menu -> **Account & Data Deletion** or `/account-deletion` (please avoid deleting the shared demo accounts before review completes).",
            "",
        ]
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seed Google Play Reviewer demo tenant.")
    parser.add_argument("--api-url", required=True, help="Live HTTPS API base URL")
    parser.add_argument(
        "--output",
        required=True,
        help="Path OUTSIDE the git repository where credentials markdown will be written",
    )
    parser.add_argument("--json", action="store_true", help="Also print JSON summary to stdout")
    args = parser.parse_args(argv)

    creds = seed_reviewer_tenant(args.api_url)
    out_path = Path(args.output).expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(format_credentials_markdown(creds), encoding="utf-8")
    print(f"Wrote Google Play reviewer credentials outside repo: {out_path}")
    if args.json:
        print(json.dumps(creds, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
