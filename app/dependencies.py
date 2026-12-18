"""Session cookies, HMAC signing, token refresh, and formatting helpers."""

import base64
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import hmac
import json
import time
from typing import Any, Dict, Optional
from fastapi import Request, Response

from app.config import get_settings
from app.i18n import get_lang
from app.supabase_client import SupabaseError, db

SESSION_COOKIE = "ks_session"
ADMIN_BACKUP_COOKIE = "ks_admin_backup"
LANG_COOKIE = "ks_lang"
FLASH_COOKIE = "ks_flash"


@dataclass
class CurrentUser:
    user_id: str
    role: str
    access_token: str
    refresh_token: str
    expires_at: int
    lang: str
    refreshed_session: Optional[Dict[str, Any]] = None


def _sign(payload_b64: str) -> str:
    secret = get_settings().app_secret_key.encode("utf-8")
    return hmac.new(secret, payload_b64.encode("utf-8"), hashlib.sha256).hexdigest()


def encode_signed_cookie(data: Dict[str, Any]) -> str:
    raw = json.dumps(data, separators=(",", ":")).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii")
    sig = _sign(b64)
    return f"{b64}.{sig}"


def decode_signed_cookie(token: str) -> Optional[Dict[str, Any]]:
    if not token or "." not in token:
        return None
    b64, sig = token.rsplit(".", 1)
    expected = _sign(b64)
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        raw = base64.urlsafe_b64decode(b64.encode("ascii"))
        return json.loads(raw.decode("utf-8"))
    except Exception:
        return None


def set_session_cookies(response: Response, session: Dict[str, Any], role: str) -> None:
    user = session.get("user") or {}
    user_id = str(user.get("id") or "")
    expires_at = int(session.get("expires_at") or (time.time() + int(session.get("expires_in", 3600))))
    payload = {
        "access_token": session["access_token"],
        "refresh_token": session["refresh_token"],
        "expires_at": expires_at,
        "user_id": user_id,
        "role": role,
    }
    response.set_cookie(
        key=SESSION_COOKIE,
        value=encode_signed_cookie(payload),
        httponly=True,
        samesite="lax",
        secure=get_settings().is_production,
        max_age=60 * 60 * 24 * 30,
        path="/",
    )


def clear_session_cookies(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/")


def set_admin_backup_cookie(
    response: Response,
    admin_user: CurrentUser,
    target_role: str,
    target_label: str,
) -> None:
    payload = {
        "access_token": admin_user.access_token,
        "refresh_token": admin_user.refresh_token,
        "expires_at": admin_user.expires_at,
        "user_id": admin_user.user_id,
        "target_role": target_role,
        "target_label": target_label,
    }
    response.set_cookie(
        key=ADMIN_BACKUP_COOKIE,
        value=encode_signed_cookie(payload),
        httponly=True,
        samesite="lax",
        secure=get_settings().is_production,
        max_age=60 * 60 * 4,
        path="/",
    )


def get_admin_backup(request: Request) -> Optional[Dict[str, Any]]:
    raw = request.cookies.get(ADMIN_BACKUP_COOKIE)
    if not raw:
        return None
    data = decode_signed_cookie(raw)
    if not data or not data.get("access_token") or not data.get("user_id"):
        return None
    return data


def clear_admin_backup_cookie(response: Response) -> None:
    response.delete_cookie(ADMIN_BACKUP_COOKIE, path="/")


def set_flash(response: Response, kind: str, message_en: str, message_hi: str = "") -> None:
    payload = {"kind": kind, "en": message_en, "hi": message_hi or message_en}
    response.set_cookie(
        key=FLASH_COOKIE,
        value=encode_signed_cookie(payload),
        httponly=True,
        samesite="lax",
        max_age=60,
        path="/",
    )


def pop_flash(request: Request, lang: str) -> Optional[Dict[str, str]]:
    raw = request.cookies.get(FLASH_COOKIE)
    if not raw:
        return None
    data = decode_signed_cookie(raw)
    if not data:
        return None
    return {"kind": data.get("kind", "info"), "text": data.get(lang, data.get("en", ""))}


def get_request_lang(request: Request) -> str:
    q_lang = request.query_params.get("lang")
    if q_lang in ("en", "hi"):
        return q_lang
    return get_lang(request.cookies.get(LANG_COOKIE))


async def get_current_user(request: Request) -> Optional[CurrentUser]:
    raw = request.cookies.get(SESSION_COOKIE)
    if not raw:
        return None
    data = decode_signed_cookie(raw)
    if not data or not data.get("access_token") or not data.get("user_id"):
        return None

    lang = get_request_lang(request)
    expires_at = int(data.get("expires_at") or 0)
    now = int(time.time())

    if expires_at - now < 90 and data.get("refresh_token"):
        try:
            refreshed = await db.refresh_session(data["refresh_token"])
            user_meta = (refreshed.get("user") or {}).get("app_metadata") or {}
            role = str(user_meta.get("role") or data.get("role") or "tenant")
            new_exp = int(refreshed.get("expires_at") or (now + int(refreshed.get("expires_in", 3600))))
            return CurrentUser(
                user_id=str((refreshed.get("user") or {}).get("id") or data["user_id"]),
                role=role,
                access_token=refreshed["access_token"],
                refresh_token=refreshed["refresh_token"],
                expires_at=new_exp,
                lang=lang,
                refreshed_session=refreshed,
            )
        except SupabaseError:
            if expires_at <= now:
                return None

    if expires_at <= now:
        return None

    return CurrentUser(
        user_id=data["user_id"],
        role=data.get("role", "tenant"),
        access_token=data["access_token"],
        refresh_token=data.get("refresh_token", ""),
        expires_at=expires_at,
        lang=lang,
    )


def payment_seconds_remaining(payment: Dict[str, Any], now_utc: Optional[datetime] = None) -> int:
    """Return remaining seconds in the 18-minute (0.30 hr) tenant edit window."""
    raw = payment.get("editable_until")
    if not raw:
        return 0
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return 0
    ref = now_utc or datetime.now(timezone.utc)
    diff = int((dt - ref).total_seconds())
    return max(0, diff)


def can_edit_payment(payment: Dict[str, Any], role: str, user_id: str, now_utc: Optional[datetime] = None) -> bool:
    """Owners can always edit; tenants can edit only their own logged payments within 18 minutes."""
    if role == "owner":
        return True
    if payment.get("logged_by_user_id") != user_id:
        return False
    return payment_seconds_remaining(payment, now_utc) > 0


def format_inr(amount: Any) -> str:
    try:
        val = float(amount or 0)
    except (TypeError, ValueError):
        return "0"
    if val.is_integer():
        return f"{int(val):,}"
    return f"{val:,.2f}"


def normalize_phone(raw: str) -> str:
    digits = "".join(ch for ch in (raw or "") if ch.isdigit())
    if len(digits) == 12 and digits.startswith("91"):
        return digits[2:]
    if len(digits) == 11 and digits.startswith("0"):
        return digits[1:]
    return digits


def current_billing_month() -> str:
    return datetime.now().strftime("%Y-%m")
