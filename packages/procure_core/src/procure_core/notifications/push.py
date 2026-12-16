"""Firebase Cloud Messaging (FCM HTTP v1) push notification dispatcher and link sanitizer."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from sqlalchemy import and_, delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from procure_core.config import get_settings
from procure_core.models.notification import DevicePushTokenModel

logger = logging.getLogger(__name__)

_SAFE_APP_LINK_RE = re.compile(r"^/app(?:/[a-zA-Z0-9._~/-]*)?$")
_OAUTH_TOKEN_URL = "https://oauth2.googleapis.com/token"
_FCM_SCOPE = "https://www.googleapis.com/auth/firebase.messaging"


def sanitize_push_link(link: str | None) -> str:
    """Allow only internal `/app` deep-link paths in push notification payloads."""
    raw = (link or "").strip()
    if raw.startswith("#"):
        raw = raw[1:]
    if _SAFE_APP_LINK_RE.match(raw):
        return raw
    return "/app"


def hash_push_token(token: str) -> str:
    """Return a deterministic SHA-256 hex digest of a raw device push token."""
    return hashlib.sha256(token.strip().encode("utf-8")).hexdigest()


class PushDispatcherProtocol(Protocol):
    """Protocol for dispatching push notifications to registered user devices."""

    async def send_to_user(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        user_id: str,
        title: str,
        message: str,
        link: str | None = None,
        event_type: str = "info",
    ) -> int: ...


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


@dataclass(frozen=True)
class PushDeliveryRecord:
    """Sanitized outcome metadata for a single FCM HTTP v1 send attempt series."""

    device_id: str
    status_code: int
    message_name: str | None = None
    removed: bool = False
    attempts: int = 1
    error_code: str | None = None


class FcmPushDispatcher:
    """Dispatches FCM HTTP v1 push notifications using runtime service-account credentials."""

    def __init__(
        self,
        *,
        project_id: str | None = None,
        credentials_json: str | None = None,
        max_retries: int = 2,
        backoff_base_seconds: float = 0.25,
        sleep_fn: Callable[[float], Awaitable[None]] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        settings = get_settings()
        self._project_id = (
            project_id if project_id is not None else settings.FCM_PROJECT_ID
        ).strip()
        self._credentials_raw = (
            credentials_json if credentials_json is not None else settings.FCM_CREDENTIALS_JSON
        ).strip()
        self._max_retries = max(0, int(max_retries))
        self._backoff_base_seconds = max(0.0, float(backoff_base_seconds))
        self._sleep = sleep_fn or asyncio.sleep
        self._transport = transport
        self._cached_access_token: str = ""
        self._token_expires_at: float = 0.0
        self.last_results: list[PushDeliveryRecord] = []
        self.last_removed_count: int = 0

    @staticmethod
    def _parse_credentials_json(raw: str) -> dict[str, Any]:
        """Parse service-account credentials from raw JSON or Base64-encoded JSON."""
        cleaned = (raw or "").strip()
        if not cleaned:
            raise ValueError("Empty FCM_CREDENTIALS_JSON")
        if cleaned.startswith("{"):
            parsed = json.loads(cleaned)
            if not isinstance(parsed, dict):
                raise ValueError("FCM_CREDENTIALS_JSON must decode to a JSON object")
            return parsed
        padded = cleaned + ("=" * ((4 - len(cleaned) % 4) % 4))
        decoded = base64.b64decode(padded.encode("ascii"), validate=True).decode("utf-8")
        parsed = json.loads(decoded)
        if not isinstance(parsed, dict):
            raise ValueError("Base64-decoded FCM_CREDENTIALS_JSON must be a JSON object")
        return parsed

    @property
    def is_configured(self) -> bool:
        """Return True when both FCM project ID and service-account JSON are configured."""
        return bool(self._project_id and self._credentials_raw)

    @staticmethod
    def _classify_fcm_error(resp: httpx.Response) -> tuple[str, bool]:
        """Classify FCM HTTP error payload into a safe enum code and token-removal decision."""
        err_status = ""
        fcm_code = ""
        err_msg = ""
        try:
            body = resp.json()
            if isinstance(body, dict) and isinstance(body.get("error"), dict):
                err_obj = body["error"]
                err_status = str(err_obj.get("status") or "").upper()
                err_msg = str(err_obj.get("message") or "").lower()
                for detail in err_obj.get("details") or []:
                    if isinstance(detail, dict) and detail.get("errorCode"):
                        fcm_code = str(detail["errorCode"]).upper()
                        break
        except Exception:
            pass

        resolved_code = fcm_code or err_status
        if resp.status_code == 404 or resolved_code in (
            "UNREGISTERED",
            "NOT_REGISTERED",
            "INVALID_ARGUMENT",
            "INVALID_REGISTRATION",
        ):
            return resolved_code or ("UNREGISTERED" if resp.status_code == 404 else "INVALID"), True
        if resp.status_code == 400 and (
            "registration token" in err_msg or "unregistered" in resp.text.lower()
        ):
            return resolved_code or "INVALID_ARGUMENT", True
        return resolved_code, False

    async def _get_access_token(self, client: httpx.AsyncClient) -> str | None:
        """Exchange an RS256 service-account JWT for an OAuth2 access token."""
        now = time.time()
        if self._cached_access_token and now < (self._token_expires_at - 60):
            return self._cached_access_token

        try:
            creds = self._parse_credentials_json(self._credentials_raw)
            client_email = str(creds["client_email"])
            private_key_pem = str(creds["private_key"]).encode("utf-8")
            token_uri = str(creds.get("token_uri") or _OAUTH_TOKEN_URL)
            loaded_key = serialization.load_pem_private_key(private_key_pem, password=None)
            if not isinstance(loaded_key, rsa.RSAPrivateKey):
                logger.warning("FCM credentials private_key is not an RSA private key")
                return None

            header_b64 = _b64url(json.dumps({"alg": "RS256", "typ": "JWT"}).encode("utf-8"))
            claims_b64 = _b64url(
                json.dumps(
                    {
                        "iss": client_email,
                        "scope": _FCM_SCOPE,
                        "aud": token_uri,
                        "iat": int(now),
                        "exp": int(now) + 3600,
                    }
                ).encode("utf-8")
            )
            signing_input = f"{header_b64}.{claims_b64}".encode("ascii")
            sig = loaded_key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
            assertion = f"{header_b64}.{claims_b64}.{_b64url(sig)}"

            resp = await client.post(
                token_uri,
                data={
                    "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                    "assertion": assertion,
                },
            )
            if resp.status_code in (401, 403):
                logger.error(
                    "FCM OAuth authentication failed (status=%s) for project_id=%s",
                    resp.status_code,
                    self._project_id,
                )
                return None
            if resp.status_code != 200:
                logger.warning("FCM OAuth token exchange failed with status=%s", resp.status_code)
                return None
            payload: dict[str, Any] = resp.json()
            access_token = str(payload.get("access_token") or "")
            if not access_token:
                return None
            expires_in = int(payload.get("expires_in", 3600))
            self._cached_access_token = access_token
            self._token_expires_at = now + expires_in
            return access_token
        except Exception as err:
            logger.warning("Failed to obtain FCM access token: %s", type(err).__name__)
            return None

    async def send_to_user(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        user_id: str,
        title: str,
        message: str,
        link: str | None = None,
        event_type: str = "info",
    ) -> int:
        """Send an FCM push to every active device token registered for `(tenant_id, user_id)`."""
        self.last_results = []
        self.last_removed_count = 0
        if not self.is_configured:
            return 0

        try:
            u_uuid = uuid.UUID(user_id) if isinstance(user_id, str) else user_id
        except ValueError:
            u_uuid = uuid.uuid5(uuid.NAMESPACE_DNS, str(user_id))

        try:
            await session.execute(
                text("SELECT set_config('app.tenant_id', :t, true)"),
                {"t": tenant_id},
            )
        except Exception:
            pass

        stmt = select(DevicePushTokenModel).where(
            and_(
                DevicePushTokenModel.tenant_id == tenant_id,
                DevicePushTokenModel.user_id == u_uuid,
                DevicePushTokenModel.is_active.is_(True),
            )
        )
        rows = (await session.execute(stmt)).scalars().all()
        if not rows:
            return 0

        safe_link = sanitize_push_link(link)
        safe_title = title[:120]
        safe_body = message[:240]
        endpoint = f"https://fcm.googleapis.com/v1/projects/{self._project_id}/messages:send"
        delivered = 0

        client_kwargs: dict[str, Any] = {"timeout": 10.0}
        if self._transport is not None:
            client_kwargs["transport"] = self._transport

        async with httpx.AsyncClient(**client_kwargs) as client:
            oauth_token = await self._get_access_token(client)
            if not oauth_token:
                return 0

            headers = {
                "Authorization": f"Bearer {oauth_token}",
                "Content-Type": "application/json",
            }
            for row in rows:
                payload = {
                    "message": {
                        "token": row.token,
                        "notification": {
                            "title": safe_title,
                            "body": safe_body,
                        },
                        "data": {
                            "link": safe_link,
                            "event_type": event_type,
                        },
                    }
                }
                for attempt in range(self._max_retries + 1):
                    try:
                        resp = await client.post(endpoint, headers=headers, json=payload)
                    except httpx.TransportError as net_err:
                        if attempt < self._max_retries:
                            delay = self._backoff_base_seconds * (2**attempt)
                            logger.warning(
                                "FCM transport error device_id=%s attempt=%s err=%s; retrying",
                                row.id,
                                attempt + 1,
                                type(net_err).__name__,
                            )
                            await self._sleep(delay)
                            continue
                        logger.error(
                            "FCM delivery failed after transport retries device_id=%s attempts=%s err=%s",
                            row.id,
                            attempt + 1,
                            type(net_err).__name__,
                        )
                        self.last_results.append(
                            PushDeliveryRecord(
                                device_id=str(row.id),
                                status_code=0,
                                attempts=attempt + 1,
                                error_code=type(net_err).__name__,
                            )
                        )
                        break
                    except Exception as send_err:
                        logger.warning(
                            "FCM send failed for device %s: %s",
                            row.id,
                            type(send_err).__name__,
                        )
                        self.last_results.append(
                            PushDeliveryRecord(
                                device_id=str(row.id),
                                status_code=0,
                                attempts=attempt + 1,
                                error_code=type(send_err).__name__,
                            )
                        )
                        break

                    if resp.status_code == 200:
                        msg_name = ""
                        try:
                            msg_name = str(resp.json().get("name") or "")
                        except Exception:
                            msg_name = ""
                        logger.info(
                            "FCM push delivered status=%s name=%s device_id=%s",
                            resp.status_code,
                            msg_name,
                            row.id,
                        )
                        self.last_results.append(
                            PushDeliveryRecord(
                                device_id=str(row.id),
                                status_code=resp.status_code,
                                message_name=msg_name or None,
                                attempts=attempt + 1,
                            )
                        )
                        delivered += 1
                        break

                    if resp.status_code >= 500:
                        if attempt < self._max_retries:
                            delay = self._backoff_base_seconds * (2**attempt)
                            logger.warning(
                                "FCM transient 5xx status=%s device_id=%s attempt=%s; backing off",
                                resp.status_code,
                                row.id,
                                attempt + 1,
                            )
                            await self._sleep(delay)
                            continue
                        logger.error(
                            "FCM delivery failed after 5xx retries status=%s device_id=%s attempts=%s",
                            resp.status_code,
                            row.id,
                            attempt + 1,
                        )
                        self.last_results.append(
                            PushDeliveryRecord(
                                device_id=str(row.id),
                                status_code=resp.status_code,
                                attempts=attempt + 1,
                                error_code="SERVER_ERROR",
                            )
                        )
                        break

                    err_code, should_remove = self._classify_fcm_error(resp)
                    if resp.status_code in (401, 403):
                        logger.error(
                            "FCM push rejected with auth error status=%s project_id=%s device_id=%s error_code=%s",
                            resp.status_code,
                            self._project_id,
                            row.id,
                            err_code or "AUTH_ERROR",
                        )
                        self.last_results.append(
                            PushDeliveryRecord(
                                device_id=str(row.id),
                                status_code=resp.status_code,
                                attempts=attempt + 1,
                                error_code=err_code or "AUTH_ERROR",
                            )
                        )
                        break

                    if should_remove:
                        await session.execute(
                            delete(DevicePushTokenModel).where(DevicePushTokenModel.id == row.id)
                        )
                        self.last_removed_count += 1
                        logger.info(
                            "Removed invalid/unregistered FCM device row device_id=%s status=%s error_code=%s",
                            row.id,
                            resp.status_code,
                            err_code,
                        )
                        self.last_results.append(
                            PushDeliveryRecord(
                                device_id=str(row.id),
                                status_code=resp.status_code,
                                removed=True,
                                attempts=attempt + 1,
                                error_code=err_code,
                            )
                        )
                        break

                    logger.warning(
                        "FCM push rejected status=%s device_id=%s error_code=%s",
                        resp.status_code,
                        row.id,
                        err_code or "CLIENT_ERROR",
                    )
                    self.last_results.append(
                        PushDeliveryRecord(
                            device_id=str(row.id),
                            status_code=resp.status_code,
                            attempts=attempt + 1,
                            error_code=err_code or "CLIENT_ERROR",
                        )
                    )
                    break

        return delivered
