"""Multichannel Notification Service honoring per-user channel preferences and event subscriptions."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import and_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from procure_core.db import get_async_session_factory
from procure_core.email.sender import EmailSenderProtocol, ResendEmailSender
from procure_core.models.notification import UserNotificationPreferenceModel
from procure_core.notifications.push import (
    FcmPushDispatcher,
    PushDeliveryRecord,
    PushDispatcherProtocol,
)
from procure_core.slack.client import ISlackClient

logger = logging.getLogger(__name__)


@dataclass
class NotificationDispatchResult:
    """Summary of multichannel notification delivery."""

    notification_id: str
    tenant_id: str
    user_id: str
    event_type: str
    channels_attempted: list[str] = field(default_factory=list)
    channels_delivered: list[str] = field(default_factory=list)
    skipped_by_preferences: list[str] = field(default_factory=list)
    push_results: list[PushDeliveryRecord] = field(default_factory=list)


class NotificationService:
    """Delivers transactional alerts across In-App, Email, and Slack honoring per-user preferences."""

    def __init__(
        self,
        email_sender: EmailSenderProtocol | None = None,
        slack_client: ISlackClient | None = None,
        session_factory: Any = None,
        push_dispatcher: PushDispatcherProtocol | None = None,
    ) -> None:
        self.email_sender = email_sender or ResendEmailSender()
        self.slack_client = slack_client
        self.session_factory = session_factory or get_async_session_factory()
        self.push_dispatcher = (
            push_dispatcher if push_dispatcher is not None else FcmPushDispatcher()
        )

    async def get_user_preferences(
        self,
        session: AsyncSession,
        tenant_id: str,
        user_id: str,
    ) -> dict[str, Any]:
        """Fetch per-user notification preferences with safe defaults."""
        try:
            u_uuid = uuid.UUID(user_id) if isinstance(user_id, str) else user_id
            stmt = select(UserNotificationPreferenceModel).where(
                and_(
                    UserNotificationPreferenceModel.tenant_id == tenant_id,
                    UserNotificationPreferenceModel.user_id == u_uuid,
                )
            )
            res = await session.execute(stmt)
            pref = res.scalar_one_or_none()
            if pref:
                return {
                    "channels": pref.channels,
                    "event_subscriptions": pref.event_subscriptions,
                }
        except Exception:
            pass

        return {
            "channels": {"in_app": True, "email": True, "slack": True},
            "event_subscriptions": {
                "request_submitted": True,
                "approval_requested": True,
                "request_approved": True,
                "request_rejected": True,
                "drift_detected": True,
            },
        }

    async def notify_user(
        self,
        tenant_id: str,
        user_id: str,
        email: str,
        event_type: str,
        title: str,
        message: str,
        slack_channel: str | None = None,
        link: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> NotificationDispatchResult:
        """Evaluate preferences and deliver notification across authorized channels."""
        notif_id = f"notif-{uuid.uuid4().hex[:12]}"
        result = NotificationDispatchResult(
            notification_id=notif_id,
            tenant_id=tenant_id,
            user_id=user_id,
            event_type=event_type,
        )

        async with self.session_factory() as session:
            prefs = await self.get_user_preferences(session, tenant_id, user_id)

        channels_cfg: dict[str, bool] = prefs.get("channels", {})
        events_cfg: dict[str, bool] = prefs.get("event_subscriptions", {})

        # Check event subscription
        if not events_cfg.get(event_type, True):
            logger.info(
                "Notification %s skipped: User unsubscribed from event '%s'", notif_id, event_type
            )
            result.skipped_by_preferences.append("all_events")
            return result

        # 1. In-App Delivery
        if channels_cfg.get("in_app", True):
            result.channels_attempted.append("in_app")
            try:
                from api.routes.notifications import _in_memory_notifications

                key = (tenant_id, user_id)
                if key not in _in_memory_notifications:
                    _in_memory_notifications[key] = []
                _in_memory_notifications[key].insert(
                    0,
                    {
                        "id": notif_id,
                        "tenant_id": tenant_id,
                        "user_id": user_id,
                        "title": title,
                        "message": message,
                        "type": event_type,
                        "is_read": False,
                        "link": link or "/app",
                        "metadata": metadata or {},
                        "created_at": datetime.now(UTC).isoformat(),
                    },
                )
                result.channels_delivered.append("in_app")
            except Exception as in_app_err:
                logger.warning(
                    "In-app notification delivery degraded: %s", type(in_app_err).__name__
                )
        else:
            result.skipped_by_preferences.append("in_app")

        # 2. Email Delivery
        if channels_cfg.get("email", True) and email:
            result.channels_attempted.append("email")
            try:
                html_body = f"""
                <div style="font-family: sans-serif; max-width: 600px; padding: 20px;">
                  <h2 style="color: #2563eb;">{title}</h2>
                  <p>{message}</p>
                  {f'<p><a href="{link}">View Details in Omnea</a></p>' if link else ""}
                </div>
                """
                delivered = await self.email_sender.send_email(
                    to=email,
                    subject=f"[Omnea] {title}",
                    html_content=html_body,
                    text_content=message,
                )
                if delivered:
                    result.channels_delivered.append("email")
            except Exception as email_err:
                logger.warning("Email delivery failed: %s", type(email_err).__name__)
        else:
            result.skipped_by_preferences.append("email")

        # 3. Slack Delivery
        if channels_cfg.get("slack", True) and self.slack_client and slack_channel:
            result.channels_attempted.append("slack")
            try:
                slack_res = await self.slack_client.post_message(
                    channel=slack_channel,
                    text=f"*{title}*\n{message}",
                )
                if slack_res.ok:
                    result.channels_delivered.append("slack")
            except Exception as slack_err:
                logger.warning("Slack notification delivery failed: %s", type(slack_err).__name__)
        else:
            result.skipped_by_preferences.append("slack")

        # 4. Mobile Push Delivery (only when configured or explicit push dispatcher succeeds)
        if channels_cfg.get("push", True):
            try:
                async with self.session_factory() as push_session:
                    delivered_count = await self.push_dispatcher.send_to_user(
                        push_session,
                        tenant_id=tenant_id,
                        user_id=user_id,
                        title=title,
                        message=message,
                        link=link,
                        event_type=event_type,
                    )
                    result.push_results = list(getattr(self.push_dispatcher, "last_results", []))
                    removed_count = getattr(self.push_dispatcher, "last_removed_count", 0)
                    if delivered_count > 0 or removed_count > 0:
                        await push_session.commit()
                    if delivered_count > 0:
                        result.channels_attempted.append("push")
                        result.channels_delivered.append("push")
            except Exception as push_err:
                logger.warning("Push notification delivery failed: %s", type(push_err).__name__)
        elif "push" in channels_cfg:
            result.skipped_by_preferences.append("push")

        logger.info(
            "Notification %s dispatched: attempted=%s, delivered=%s, skipped=%s",
            notif_id,
            result.channels_attempted,
            result.channels_delivered,
            result.skipped_by_preferences,
        )
        return result


async def notify_assigned_approvers(
    *,
    session_factory: Any = None,
    session: AsyncSession | None = None,
    tenant_id: str,
    request_id: str,
    vendor_name: str,
    estimated_spend: str,
    currency: str,
    requester_id: str,
    assignees: list[str],
    step_names: list[str] | None = None,
    push_dispatcher: PushDispatcherProtocol | None = None,
) -> list[NotificationDispatchResult]:
    """Resolve user targets for assigned approval steps and dispatch notifications (including FCM)."""
    factory = session_factory or get_async_session_factory()
    candidates: list[str] = [str(a).strip() for a in assignees if a and str(a).strip()]
    role_names = list({*(step_names or []), *candidates, "approver"})

    targets: list[tuple[str, str]] = []
    seen_ids: set[str] = set()

    async def _resolve(db: AsyncSession) -> None:
        nonlocal candidates
        now = datetime.now(UTC)
        try:
            await db.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tenant_id})
        except Exception:
            pass

        # 1. Resolve configured approvers / active delegates in approver_roles
        try:
            ar_res = await db.execute(
                text(
                    "SELECT user_id, delegate_id, delegate_valid_from, delegate_valid_until, backup_id "
                    "FROM approver_roles "
                    "WHERE tenant_id = :t AND role = ANY(:roles)"
                ),
                {"t": tenant_id, "roles": role_names},
            )
            for row in ar_res.mappings():
                val_from = row.get("delegate_valid_from")
                val_until = row.get("delegate_valid_until")
                del_id = str(row.get("delegate_id") or "").strip()
                if del_id and val_from and val_until and val_from <= now <= val_until:
                    candidates.append(del_id)
                elif row.get("user_id"):
                    candidates.append(str(row["user_id"]).strip())
        except Exception:
            pass

        clean_cands = [c for c in dict.fromkeys(candidates) if c]
        if not clean_cands:
            return
        lower_cands = [c.lower() for c in clean_cands]

        # 2. Match real users in tenant_id by UUID or email
        try:
            u_res = await db.execute(
                text(
                    "SELECT id, email FROM users "
                    "WHERE tenant_id = :t AND is_active = true "
                    "  AND (CAST(id AS text) = ANY(:cands) OR lower(email) = ANY(:lower_cands))"
                ),
                {"t": tenant_id, "cands": clean_cands, "lower_cands": lower_cands},
            )
            for u_row in u_res.mappings():
                uid = str(u_row["id"])
                uemail = str(u_row.get("email") or "")
                if uid in (requester_id,) or (uemail and uemail.lower() == requester_id.lower()):
                    continue
                if uid not in seen_ids:
                    seen_ids.add(uid)
                    targets.append((uid, uemail))
        except Exception:
            pass

        # 3. Allow explicit email/UUID targets (e.g. synthetic test tokens) when no users row matched
        if not targets:
            for cand in clean_cands:
                if "@" in cand or (len(cand) == 36 and cand.count("-") == 4):
                    if cand.lower() == requester_id.lower():
                        continue
                    if cand not in seen_ids:
                        seen_ids.add(cand)
                        targets.append((cand, cand if "@" in cand else ""))

    if session is not None:
        await _resolve(session)
    else:
        async with factory() as lookup_session:
            await _resolve(lookup_session)

    if not targets:
        return []

    notif_service = NotificationService(
        session_factory=factory,
        push_dispatcher=push_dispatcher,
    )
    results: list[NotificationDispatchResult] = []
    for target_user_id, target_email in targets:
        res = await notif_service.notify_user(
            tenant_id=tenant_id,
            user_id=target_user_id,
            email=target_email,
            event_type="approval_requested",
            title=f"Approval Assigned: {vendor_name}",
            message=f"Review required for {vendor_name} ({currency} {estimated_spend}).",
            link=f"/app/requests/{request_id}",
            metadata={"request_id": request_id},
        )
        results.append(res)
    return results
