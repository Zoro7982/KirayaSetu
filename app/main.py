"""KirayaSetu: FastAPI + Jinja2 bilingual (English & Hindi) Tenant & Rent Management app."""

import asyncio
import base64
from datetime import date, datetime, timezone
import hashlib
import hmac
import math
from pathlib import Path
import secrets
import time
from typing import Any, Dict, List, Optional, Tuple
import urllib.parse
import uuid

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.datastructures import UploadFile as StarletteUploadFile

from app.config import get_settings
from app.dependencies import (
    APPROVED_PRIMARY_ID_TYPES,
    FLASH_COOKIE,
    LANG_COOKIE,
    LOCKOUT_COOKIE,
    PRIVACY_NOTICE_VERSION,
    SESSION_COOKIE,
    CurrentUser,
    can_edit_payment,
    clear_admin_backup_cookie,
    clear_session_cookies,
    current_billing_month,
    decode_signed_cookie,
    encode_signed_cookie,
    format_inr,
    get_admin_backup,
    get_current_user,
    get_request_lang,
    mask_id_number,
    normalize_phone,
    payment_seconds_remaining,
    pop_flash,
    pop_lockout,
    set_admin_backup_cookie,
    set_flash,
    set_lockout,
    set_session_cookies,
    today_ist_iso,
    validate_primary_id,
)
from app.i18n import get_lang, id_type_label, payment_method_label, t
from app.image_utils import process_id_upload
from app.supabase_client import SupabaseError, db

PKCE_COOKIE = "ks_oauth_pkce"
CB_CSRF_COOKIE = "ks_cb_csrf"
GOOGLE_ONBOARD_COOKIE = "ks_google_onboard"
RECOVERY_COOKIE = "ks_pw_recovery"

_WEB_IP_WINDOW_SEC = 15 * 60
_WEB_IP_THRESHOLDS: Tuple[Tuple[int, int], ...] = ((25, 900), (15, 300), (8, 60))
_web_ip_failures: Dict[str, Dict[str, Any]] = {}


def _web_client_ip(request: Request) -> str:
    """Resolve immediate peer/platform IP without trusting client-spoofable leftmost X-Forwarded-For."""
    for hdr in ("cf-connecting-ip", "x-vercel-forwarded-for", "fly-client-ip"):
        val = (request.headers.get(hdr) or "").strip()
        if val:
            return val.split(",")[-1].strip()[:64]
    xff = (request.headers.get("x-forwarded-for") or "").strip()
    if xff:
        return xff.split(",")[-1].strip()[:64]
    if request.client and request.client.host:
        return str(request.client.host)[:64]
    return ""


def _check_web_ip_limit(ip: str, scope: str = "") -> int:
    """Return remaining lock seconds for (ip, scope) or 0."""
    if not ip:
        return 0
    now = time.time()
    key = f"{ip}|{scope}"
    rec = _web_ip_failures.get(key)
    if not rec:
        return 0
    if now - float(rec.get("window_start", 0)) > _WEB_IP_WINDOW_SEC:
        _web_ip_failures.pop(key, None)
        return 0
    locked_until = float(rec.get("locked_until", 0))
    if locked_until > now:
        return max(1, int(locked_until - now))
    return 0


def _record_web_ip_failure(ip: str, scope: str = "") -> int:
    if not ip:
        return 0
    now = time.time()
    key = f"{ip}|{scope}"
    rec = _web_ip_failures.get(key)
    if not rec or now - float(rec.get("window_start", 0)) > _WEB_IP_WINDOW_SEC:
        rec = {"count": 0, "window_start": now, "locked_until": 0.0}
    rec["count"] = int(rec["count"]) + 1
    lock_sec = 0
    for limit, secs in _WEB_IP_THRESHOLDS:
        if rec["count"] >= limit:
            lock_sec = secs
            break
    if lock_sec > 0:
        rec["locked_until"] = now + lock_sec
    _web_ip_failures[key] = rec
    return lock_sec


def _clear_web_ip_failures(ip: str, scope: str = "") -> None:
    if ip:
        _web_ip_failures.pop(f"{ip}|{scope}", None)


async def _invoke_auth_pin_with_ip(
    payload: Dict[str, Any],
    client_ip: str,
    access_token: Optional[str] = None,
) -> Dict[str, Any]:
    secret = get_settings().internal_proxy_secret
    if secret and client_ip:
        return await db.invoke_function(
            "auth-pin",
            payload,
            access_token=access_token,
            extra_headers={
                "X-KirayaSetu-Proxy-Secret": secret,
                "X-KirayaSetu-Visitor-IP": client_ip,
            },
        )
    if access_token is not None:
        return await db.invoke_function("auth-pin", payload, access_token)
    return await db.invoke_function("auth-pin", payload)


async def _cleanup_abandoned_uploads(paths: List[str], access_token: str) -> None:
    if paths:
        await db.delete_files("tenant-docs", paths, access_token)


def safe_local_redirect(
    raw: Any,
    fallback: str = "/",
    allowed_prefixes: Tuple[str, ...] = ("/",),
) -> str:
    """Allow only strict relative local URLs (rejects //host, scheme:host, backslashes, and control chars)."""
    s = str(raw or "").strip()
    if not s or "\\" in s or any(ord(ch) < 32 for ch in s):
        return fallback
    if not s.startswith("/") or s.startswith("//"):
        return fallback
    parts = urllib.parse.urlsplit(s)
    if parts.scheme or parts.netloc:
        return fallback
    if not any(parts.path.startswith(pfx) for pfx in allowed_prefixes):
        return fallback
    return s


def _exc_bilingual(exc: Exception) -> Tuple[str, str]:
    if isinstance(exc, SupabaseError):
        return exc.message, exc.message_hi
    return str(exc), str(exc)


async def _safe_rpc(fn_name: str, access_token: str, params: Dict[str, Any]) -> Any:
    try:
        return await db.rpc(fn_name, access_token, params)
    except SupabaseError:
        return None


def _month_status_and_due(
    rent: float,
    approved_paid: float,
    pending_amt: float,
    arrears_prior: float = 0.0,
    advance_prior: float = 0.0,
) -> Tuple[str, float, float]:
    """Compute (month_status, net_balance_due, advance_credit) using D04/D03/E19 rules."""
    if rent <= 0:
        return ("rent_not_set", max(0.0, arrears_prior), max(0.0, approved_paid + advance_prior - arrears_prior))
    net_due = max(0.0, rent + arrears_prior - approved_paid - advance_prior)
    adv = max(0.0, (approved_paid + advance_prior) - (rent + arrears_prior))
    if net_due == 0:
        return ("advance" if adv > 0 else "paid", 0.0, adv)
    if (approved_paid + advance_prior) > 0:
        return ("partial", net_due, 0.0)
    return ("unpaid", net_due, 0.0)

BASE_DIR = Path(__file__).resolve().parent.parent
app = FastAPI(title="KirayaSetu", docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


@app.exception_handler(Exception)
async def safe_unhandled_exception_handler(request: Request, _exc: Exception) -> Response:
    lang = get_request_lang(request)
    ref_id = uuid.uuid4().hex[:10].upper()
    try:
        return render(
            request,
            "error_500.html",
            None,
            lang,
            {
                "page_title": "त्रुटि" if lang == "hi" else "Error",
                "ref_id": ref_id,
            },
            status_code=500,
        )
    except Exception:
        msg = (
            f"कुछ गलत हो गया। कृपया दोबारा कोशिश करें। (Ref: {ref_id})"
            if lang == "hi"
            else f"Something went wrong. Please try again. (Ref: {ref_id})"
        )
        return Response(content=msg, status_code=500, media_type="text/plain; charset=utf-8")


@app.middleware("http")
async def request_guard_middleware(request: Request, call_next):
    path = request.url.path
    if path.startswith(("/owner", "/tenant", "/admin")) and path != "/admin/stop-impersonate":
        if not get_admin_backup(request):
            user = await get_current_user(request)
            if user and not user.email_verified:
                return RedirectResponse(url="/verify-email", status_code=303)

    response = await call_next(request)
    if path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache, must-revalidate"
    return response


# ---------------------------------------------------------------------------
# Rendering, Flash & Upload Helpers
# ---------------------------------------------------------------------------

def render(
    request: Request,
    template_name: str,
    user: Optional[CurrentUser],
    lang: str,
    context: Optional[Dict[str, Any]] = None,
    status_code: int = 200,
) -> HTMLResponse:
    ctx: Dict[str, Any] = {
        "request": request,
        "user": user,
        "lang": lang,
        "t": lambda key: t(key, lang),
        "id_type_label": lambda code: id_type_label(code, lang),
        "payment_method_label": lambda code: payment_method_label(code, lang),
        "mask_id": mask_id_number,
        "approved_primary_id_types": APPROVED_PRIMARY_ID_TYPES,
        "idempotency_key": uuid.uuid4().hex,
        "format_inr": format_inr,
        "flash": pop_flash(request, lang),
        "lockout": pop_lockout(request),
        "page_title": "",
        "active_nav": "",
        "nav_badge": 0,
        "has_tenant_profile": False,
        "owner_approved": False,
        "read_only": getattr(request.state, "owner_read_only", False),
        "impersonating": get_admin_backup(request),
        "today": today_ist_iso(),
        "current_month": current_billing_month(),
    }
    if context:
        ctx.update(context)

    response = templates.TemplateResponse(request=request, name=template_name, context=ctx, status_code=status_code)
    if request.cookies.get(FLASH_COOKIE):
        response.delete_cookie(FLASH_COOKIE, path="/")
    if request.cookies.get(LOCKOUT_COOKIE):
        response.delete_cookie(LOCKOUT_COOKIE, path="/")
    if user and user.refreshed_session:
        set_session_cookies(
            response,
            user.refreshed_session,
            user.role,
            email=user.email,
            email_verified=user.email_verified,
        )
    return response


def redirect_with_flash(
    url: str,
    kind: str,
    msg_en: str,
    msg_hi: str = "",
    user: Optional[CurrentUser] = None,
) -> RedirectResponse:
    resp = RedirectResponse(url=url, status_code=303)
    set_flash(resp, kind, msg_en, msg_hi or msg_en)
    if user and user.refreshed_session:
        set_session_cookies(
            resp,
            user.refreshed_session,
            user.role,
            email=user.email,
            email_verified=user.email_verified,
        )
    return resp


def admin_action_response(
    request: Request,
    redirect_url: str,
    kind: str,
    msg_en: str,
    msg_hi: str = "",
    user: Optional[CurrentUser] = None,
    error_status: int = 400,
) -> Response:
    """Return JSON for background optimistic fetch requests or HTTP 303 flash redirect for normal submits."""
    if request.headers.get("x-requested-with", "").lower() == "fetch":
        lang = user.lang if user else get_request_lang(request)
        text = (msg_hi or msg_en) if lang == "hi" else msg_en
        is_err = kind == "error"
        resp: Response = JSONResponse(
            {"ok": not is_err, "message": text, "error": text if is_err else ""},
            status_code=error_status if is_err else 200,
        )
        if user and user.refreshed_session:
            set_session_cookies(
                resp,
                user.refreshed_session,
                user.role,
                email=user.email,
                email_verified=user.email_verified,
            )
        return resp
    return redirect_with_flash(redirect_url, kind, msg_en, msg_hi, user)


def parse_whole_number(
    raw: Any,
    field_name: str,
    minimum: int = 0,
    maximum: Optional[int] = None,
) -> int:
    """Strictly parse whole-number integer strings (rejects floats, decimals, and signs)."""
    text = str(raw if raw is not None else "").strip()
    if not text or not text.isdigit():
        raise ValueError(f"{field_name} must be a whole number (no decimals).")
    val = int(text)
    if val < minimum:
        raise ValueError(f"{field_name} must be at least {minimum}.")
    if maximum is not None and val > maximum:
        raise ValueError(f"{field_name} must be at most {maximum}.")
    return val


async def upload_optional_doc(
    access_token: str,
    object_path: str,
    upload: Optional[UploadFile],
) -> Optional[str]:
    if not upload or not getattr(upload, "filename", ""):
        return None
    raw = await upload.read()
    if not raw:
        return None
    processed, ct, ext = process_id_upload(raw, upload.content_type or "", upload.filename or "")
    final_path = f"{object_path}.{ext}"
    await db.upload_file("tenant-docs", final_path, access_token, processed, ct)
    return final_path


async def parse_and_validate_coresidents(
    form_data: Any,
    require_files: bool = True,
) -> List[Dict[str, Any]]:
    """Parse dynamic co-resident rows from multipart form data and validate JPG/PDF <= 2MB."""
    raw_count = str(form_data.get("num_co_residents", "")).strip()
    if not raw_count.isdigit():
        raise ValueError("Please enter the number of people living with tenant (0 or more).")
    count = int(raw_count)
    if count < 0 or count > 20:
        raise ValueError("Number of co-residents must be between 0 and 20.")
    if count == 0:
        return []

    names = form_data.getlist("member_full_name")
    relations = form_data.getlist("member_relation")
    ages = form_data.getlist("member_age")
    id_types = form_data.getlist("member_id_type")
    id_numbers = form_data.getlist("member_id_number")
    id_files = form_data.getlist("member_id_file")

    if len(names) != count or len(relations) != count or len(id_types) != count or len(id_numbers) != count:
        raise ValueError("Please fill compulsory information for all co-residents.")

    parsed: List[Dict[str, Any]] = []
    for idx in range(count):
        m_name = str(names[idx]).strip()
        m_rel = str(relations[idx]).strip()
        m_age_raw = str(ages[idx]).strip() if idx < len(ages) else ""
        m_id_type = str(id_types[idx]).strip()
        m_id_num = str(id_numbers[idx]).strip()
        m_file = id_files[idx] if idx < len(id_files) else None

        if not m_name or not m_rel or not m_id_type or not m_id_num:
            raise ValueError(f"All compulsory fields must be filled for co-resident #{idx + 1}.")

        m_age: Optional[int] = None
        if m_age_raw:
            if not m_age_raw.isdigit() or int(m_age_raw) > 120:
                raise ValueError(f"Invalid age for co-resident #{idx + 1}.")
            m_age = int(m_age_raw)

        processed_file: Optional[Tuple[bytes, str, str]] = None
        if isinstance(m_file, (UploadFile, StarletteUploadFile)) and m_file.filename:
            raw_bytes = await m_file.read()
            if raw_bytes:
                processed_file = process_id_upload(raw_bytes, m_file.content_type or "", m_file.filename)
        if require_files and not processed_file:
            raise ValueError(f"Compulsory ID upload (JPG or PDF, max 2 MB) is missing for co-resident #{idx + 1}.")

        parsed.append(
            {
                "full_name": m_name,
                "relation": m_rel,
                "age": m_age,
                "id_type": m_id_type,
                "id_number": m_id_num,
                "file": processed_file,
            }
        )
    return parsed


def extract_coresident_form_rows(form_data: Any) -> List[Dict[str, str]]:
    """Preserve entered co-resident text inputs across sticky 422 form error re-renders."""
    names = form_data.getlist("member_full_name")
    relations = form_data.getlist("member_relation")
    ages = form_data.getlist("member_age")
    id_types = form_data.getlist("member_id_type")
    id_numbers = form_data.getlist("member_id_number")
    row_len = max(len(names), len(relations), len(ages), len(id_types), len(id_numbers), 0)
    rows: List[Dict[str, str]] = []
    for idx in range(min(20, row_len)):
        rows.append(
            {
                "full_name": str(names[idx]).strip() if idx < len(names) else "",
                "relation": str(relations[idx]).strip() if idx < len(relations) else "",
                "age": str(ages[idx]).strip() if idx < len(ages) else "",
                "id_type": str(id_types[idx]).strip() if idx < len(id_types) else "aadhaar",
                "id_number": str(id_numbers[idx]).strip() if idx < len(id_numbers) else "",
            }
        )
    return rows


# ---------------------------------------------------------------------------
# Language & Public / Auth Routes
# ---------------------------------------------------------------------------

@app.get("/health")
async def health() -> Dict[str, str]:
    return {"status": "ok"}


@app.get("/privacy", response_class=HTMLResponse)
async def privacy_notice_page(request: Request):
    user = await get_current_user(request)
    lang = user.lang if user else get_request_lang(request)
    return render(request, "privacy.html", user, lang, {"page_title": t("privacy_notice_title", lang)})


@app.get("/set-lang")
async def set_language(request: Request, lang: str = "en", next: str = "/") -> RedirectResponse:
    chosen = get_lang(lang)
    target = safe_local_redirect(next, "/")
    resp = RedirectResponse(url=target, status_code=303)
    resp.set_cookie(LANG_COOKIE, chosen, max_age=60 * 60 * 24 * 365, samesite="lax", path="/")

    user = await get_current_user(request)
    if user:
        try:
            if user.role == "owner":
                await db.update("owners", user.access_token, {"id": f"eq.{user.user_id}"}, {"preferred_language": chosen}, returning=False)
            elif user.role == "tenant":
                await db.update("tenants", user.access_token, {"auth_user_id": f"eq.{user.user_id}"}, {"preferred_language": chosen}, returning=False)
            elif user.role == "admin":
                await db.update("admins", user.access_token, {"id": f"eq.{user.user_id}"}, {"preferred_language": chosen}, returning=False)
        except SupabaseError:
            pass
    return resp


@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    user = await get_current_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    if user.role == "admin":
        return RedirectResponse(url="/admin", status_code=303)
    if user.role == "owner":
        return RedirectResponse(url="/owner", status_code=303)
    return RedirectResponse(url="/tenant", status_code=303)


_LOGIN_OWNERS_CACHE: Dict[str, Any] = {"ts": 0.0, "owners": []}


async def _fetch_active_owners_for_registration() -> List[Dict[str, Any]]:
    now = time.monotonic()
    if now - _LOGIN_OWNERS_CACHE["ts"] < 30.0 and _LOGIN_OWNERS_CACHE["owners"]:
        return _LOGIN_OWNERS_CACHE["owners"]
    owners: List[Dict[str, Any]] = []
    try:
        boot = await db.invoke_function("auth-pin", {"action": "check_bootstrap"})
        owners = boot.get("owners", [])
        _LOGIN_OWNERS_CACHE["owners"] = owners
        _LOGIN_OWNERS_CACHE["ts"] = now
    except SupabaseError:
        pass
    return owners


@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    user = await get_current_user(request)
    if user:
        if not user.email_verified:
            return RedirectResponse(url="/verify-email", status_code=303)
        if user.role == "admin":
            return RedirectResponse(url="/admin", status_code=303)
        return RedirectResponse(url="/owner" if user.role == "owner" else "/tenant", status_code=303)
    lang = get_request_lang(request)
    owners = await _fetch_active_owners_for_registration()
    return render(
        request,
        "login.html",
        None,
        lang,
        {"page_title": t("login_btn", lang), "owners": owners},
    )


def _public_base_url(request: Request) -> str:
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme or "https"
    host = request.headers.get("x-forwarded-host") or request.headers.get("host")
    if host:
        return f"{proto}://{host}".rstrip("/")
    return str(request.base_url).rstrip("/")


def _role_home(role: str) -> str:
    if role == "admin":
        return "/admin"
    if role == "owner":
        return "/owner"
    return "/tenant"


def _generate_pkce_pair() -> Tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


@app.get("/register-owner", response_class=HTMLResponse)
async def register_owner_page(request: Request):
    user = await get_current_user(request)
    if user:
        return RedirectResponse(url="/", status_code=303)
    lang = get_request_lang(request)
    return render(request, "register_owner.html", None, lang, {"page_title": t("owner_register_title", lang)})


@app.post("/register-owner")
async def register_owner(
    request: Request,
    full_name: str = Form(...),
    phone: str = Form(...),
    email: str = Form(...),
    password: str = Form(...),
    property_name: str = Form("Rental Property"),
    property_address: str = Form(""),
    consent_accepted: str = Form(""),
):
    lang = get_request_lang(request)
    if len(password or "") < 8:
        return redirect_with_flash(
            "/register-owner",
            "error",
            "Password must be at least 8 characters.",
            "पासवर्ड कम से कम 8 अक्षरों का होना चाहिए।",
        )
    fd = {
        "full_name": full_name.strip(),
        "phone": phone.strip(),
        "email": email.strip().lower(),
        "property_name": property_name.strip(),
        "property_address": property_address.strip(),
        "consent_accepted": consent_accepted in ("1", "true", "on"),
    }
    if not fd["consent_accepted"]:
        msg = "सबमिट करने से पहले कृपया गोपनीयता और डेटा सहमति स्वीकार करें।" if lang == "hi" else "Please accept the Privacy & Data Consent notice before registering."
        return render(request, "register_owner.html", None, lang, {"page_title": t("owner_register_title", lang), "form_data": fd, "flash": {"kind": "error", "text": msg}}, status_code=422)
    redirect_to = f"{_public_base_url(request)}/auth/callback"
    clean_email = email.strip().lower()
    try:
        res = await db.invoke_function(
            "auth-pin",
            {
                "action": "register_email_owner",
                "full_name": full_name.strip(),
                "phone": normalize_phone(phone),
                "email": clean_email,
                "password": password,
                "property_name": property_name.strip(),
                "property_address": property_address.strip(),
                "preferred_language": lang,
                "redirect_to": redirect_to,
                "consent_accepted": True,
                "privacy_notice_version": PRIVACY_NOTICE_VERSION,
            },
        )
    except SupabaseError as exc:
        msg = exc.message_hi if lang == "hi" else exc.message
        return render(request, "register_owner.html", None, lang, {"page_title": t("owner_register_title", lang), "form_data": fd, "flash": {"kind": "error", "text": msg}}, status_code=422)

    q_email = urllib.parse.quote(res.get("email") or clean_email)
    return redirect_with_flash(
        f"/verify-email?email={q_email}",
        "info",
        res.get("message") or "Verification email sent! Click the link or enter the 6-digit code from your email.",
        res.get("message_hi") or "सत्यापन ईमेल भेजा गया है! लिंक पर क्लिक करें या 6-अंकीय कोड दर्ज करें।",
    )


@app.post("/register-tenant")
async def register_tenant(
    request: Request,
    full_name: str = Form(...),
    phone: str = Form(...),
    email: str = Form(...),
    password: str = Form(...),
    owner_code: str = Form(""),
    consent_accepted: str = Form(""),
):
    lang = get_request_lang(request)
    if len(password or "") < 8:
        return redirect_with_flash(
            "/login",
            "error",
            "Password must be at least 8 characters.",
            "पासवर्ड कम से कम 8 अक्षरों का होना चाहिए।",
        )
    fd = {
        "reg_name": full_name.strip(),
        "reg_phone": phone.strip(),
        "reg_email": email.strip().lower(),
        "owner_code": owner_code.strip(),
        "consent_accepted": consent_accepted in ("1", "true", "on"),
    }
    if not fd["consent_accepted"]:
        owners = await _fetch_active_owners_for_registration()
        msg = "सबमिट करने से पहले कृपया गोपनीयता और डेटा सहमति स्वीकार करें।" if lang == "hi" else "Please accept the Privacy & Data Consent notice before registering."
        return render(request, "login.html", None, lang, {"page_title": t("login_title", lang), "owners": owners, "form_data": fd, "flash": {"kind": "error", "text": msg}}, status_code=422)
    redirect_to = f"{_public_base_url(request)}/auth/callback"
    clean_email = email.strip().lower()
    try:
        res = await db.invoke_function(
            "auth-pin",
            {
                "action": "register_email_tenant",
                "full_name": full_name.strip(),
                "phone": normalize_phone(phone),
                "email": clean_email,
                "password": password,
                "owner_code": owner_code.strip(),
                "redirect_to": redirect_to,
                "consent_accepted": True,
                "privacy_notice_version": PRIVACY_NOTICE_VERSION,
            },
        )
    except SupabaseError as exc:
        owners = await _fetch_active_owners_for_registration()
        msg = exc.message_hi if lang == "hi" else exc.message
        return render(request, "login.html", None, lang, {"page_title": t("login_title", lang), "owners": owners, "form_data": fd, "flash": {"kind": "error", "text": msg}}, status_code=422)

    q_email = urllib.parse.quote(res.get("email") or clean_email)
    return redirect_with_flash(
        f"/verify-email?email={q_email}",
        "info",
        res.get("message") or "Verification email sent! Click the link or enter the 6-digit code from your email.",
        res.get("message_hi") or "सत्यापन ईमेल भेजा गया है! लिंक पर क्लिक करें या 6-अंकीय कोड दर्ज करें।",
    )


@app.post("/login")
async def login_submit(
    request: Request,
    identifier: str = Form(""),
    credential: str = Form(""),
    email: str = Form(""),
    password: str = Form(""),
):
    ident = (identifier or email).strip().lower()
    cred = credential or password
    client_ip = _web_client_ip(request)
    rem_ip = _check_web_ip_limit(client_ip, f"login:{ident}")
    if rem_ip > 0:
        resp = redirect_with_flash(
            "/login",
            "error",
            f"Too many login attempts from your network. Wait {rem_ip}s.",
            f"आपके नेटवर्क से कई प्रयास हुए हैं। कृपया {rem_ip} सेकंड प्रतीक्षा करें।",
        )
        set_lockout(resp, remaining_seconds=rem_ip)
        return resp
    if "@" not in ident:
        return redirect_with_flash(
            "/login",
            "error",
            "Please login with your Email ID and password.",
            "कृपया अपने ईमेल पते और पासवर्ड से लॉग इन करें।",
        )
    try:
        res = await _invoke_auth_pin_with_ip(
            {
                "action": "login",
                "identifier": ident,
                "credential": cred,
            },
            client_ip,
        )
    except SupabaseError as exc:
        payload = exc.payload or {}
        if payload.get("email_verification_pending"):
            pending_email = str(payload.get("email") or ident)
            q_email = urllib.parse.quote(pending_email)
            return redirect_with_flash(
                f"/verify-email?email={q_email}",
                "info",
                exc.message,
                exc.message_hi,
            )
        _record_web_ip_failure(client_ip, f"login:{ident}")
        resp = redirect_with_flash("/login", "error", exc.message, exc.message_hi)
        rem = int(payload.get("remaining_seconds") or 0)
        req_adm = bool(payload.get("requires_admin_unlock"))
        if rem > 0 or req_adm:
            set_lockout(
                resp,
                remaining_seconds=rem,
                requires_admin_unlock=req_adm,
                stage=int(payload.get("lock_stage") or 0),
            )
        return resp

    _clear_web_ip_failures(client_ip, f"login:{ident}")
    role = res.get("role", "tenant")
    res_email = str(res.get("email") or "")
    email_verified = bool(res.get("email_verified"))
    target = _role_home(role) if email_verified else "/verify-email"
    resp = RedirectResponse(url=target, status_code=303)
    set_session_cookies(resp, res["session"], role, email=res_email, email_verified=email_verified)
    return resp


@app.get("/forgot-password", response_class=HTMLResponse)
async def forgot_password_page(request: Request):
    lang = get_request_lang(request)
    return render(request, "forgot_password.html", None, lang, {"page_title": t("forgot_password_title", lang)})


@app.post("/forgot-password")
async def forgot_password_submit(request: Request, email: str = Form(...)):
    clean_email = email.strip().lower()
    client_ip = _web_client_ip(request)
    if _check_web_ip_limit(client_ip, f"reset:{clean_email}") > 0:
        return redirect_with_flash(
            "/forgot-password",
            "error",
            "Too many reset requests. Please wait a minute and try again.",
            "कई रीसेट अनुरोध किए गए हैं। कृपया एक मिनट बाद दोबारा प्रयास करें।",
        )
    _record_web_ip_failure(client_ip, f"reset:{clean_email}")
    redirect_to = f"{_public_base_url(request)}/auth/callback"
    try:
        res = await _invoke_auth_pin_with_ip(
            {"action": "request_password_reset", "email": clean_email, "redirect_to": redirect_to},
            client_ip,
        )
    except SupabaseError as exc:
        return redirect_with_flash("/forgot-password", "error", exc.message, exc.message_hi)
    return redirect_with_flash(
        "/login",
        "info",
        res.get("message") or "If an account exists for that email, a password reset link has been sent.",
        res.get("message_hi") or "यदि इस ईमेल से कोई खाता जुड़ा है, तो पासवर्ड रीसेट लिंक भेज दिया गया है।",
    )


@app.get("/reset-password", response_class=HTMLResponse)
async def reset_password_page(request: Request):
    rec = decode_signed_cookie(request.cookies.get(RECOVERY_COOKIE) or "")
    if not rec or not rec.get("access_token"):
        return redirect_with_flash(
            "/forgot-password",
            "error",
            "Password reset link is missing or expired. Request a new link.",
            "पासवर्ड रीसेट लिंक समाप्त हो गया है। कृपया नया लिंक मंगाएँ।",
        )
    lang = get_request_lang(request)
    return render(request, "reset_password.html", None, lang, {"page_title": t("reset_password_title", lang)})


@app.post("/reset-password")
async def reset_password_submit(
    request: Request,
    new_password: str = Form(...),
    confirm_password: str = Form(...),
):
    rec = decode_signed_cookie(request.cookies.get(RECOVERY_COOKIE) or "")
    if not rec or not rec.get("access_token"):
        return redirect_with_flash("/forgot-password", "error", "Reset session expired. Please request a new reset email.", "सत्र समाप्त हो गया। कृपया नया रीसेट ईमेल मंगाएँ।")
    if len(new_password or "") < 8:
        return redirect_with_flash("/reset-password", "error", "Password must be at least 8 characters.", "पासवर्ड कम से कम 8 अक्षरों का होना चाहिए।")
    if new_password != confirm_password:
        return redirect_with_flash("/reset-password", "error", "Passwords do not match.", "दोनों पासवर्ड मेल नहीं खाते।")
    try:
        await db.invoke_function(
            "auth-pin",
            {"action": "complete_password_reset", "new_password": new_password},
            str(rec["access_token"]),
        )
    except SupabaseError as exc:
        return redirect_with_flash("/reset-password", "error", exc.message, exc.message_hi)
    resp = redirect_with_flash(
        "/login",
        "success",
        "Password updated! Please log in with your email and new password.",
        "पासवर्ड बदल गया! अब अपने ईमेल और नए पासवर्ड से लॉग इन करें।",
    )
    resp.delete_cookie(RECOVERY_COOKIE, path="/")
    return resp


@app.get("/auth/google")
async def auth_google_start(
    request: Request,
    client: str = "web",
    handoff: str = "",
    mode: str = "login",
):
    verifier, challenge = _generate_pkce_pair()
    base_url = _public_base_url(request)
    redirect_uri = f"{base_url}/auth/callback"
    settings = get_settings()
    params = urllib.parse.urlencode(
        {
            "provider": "google",
            "redirect_to": redirect_uri,
            "code_challenge": challenge,
            "code_challenge_method": "s256",
            "prompt": "select_account",
        }
    )
    authorize_url = f"{settings.supabase_url}/auth/v1/authorize?{params}"
    resp = RedirectResponse(url=authorize_url, status_code=302)
    allowed_mode = mode if mode in ("link_old", "admin_setup") else "login"
    resp.set_cookie(
        key=PKCE_COOKIE,
        value=encode_signed_cookie(
            {
                "verifier": verifier,
                "client": "android" if client == "android" else "web",
                "handoff": handoff.strip()[:64],
                "mode": allowed_mode,
            }
        ),
        httponly=True,
        samesite="lax",
        secure=settings.is_production,
        max_age=600,
        path="/",
    )
    return resp


@app.get("/auth/callback", response_class=HTMLResponse)
async def auth_oauth_callback(
    request: Request,
    code: str = "",
    token_hash: str = "",
    type: str = "",
    error: str = "",
    error_description: str = "",
):
    lang = get_request_lang(request)
    if error:
        return redirect_with_flash("/login", "error", error_description or error)

    pkce_raw = request.cookies.get(PKCE_COOKIE)
    pkce = decode_signed_cookie(pkce_raw or "") or {}
    client_kind = pkce.get("client", "web")
    handoff_id = pkce.get("handoff", "")
    mode = pkce.get("mode", "login")
    verifier = pkce.get("verifier", "")

    if token_hash:
        try:
            session_data = await db.verify_token_hash(token_hash, type or "signup")
        except SupabaseError as exc:
            return redirect_with_flash("/login", "error", exc.message, exc.message_hi)
        if type == "recovery":
            resp = RedirectResponse(url="/reset-password", status_code=303)
            resp.set_cookie(
                key=RECOVERY_COOKIE,
                value=encode_signed_cookie({"access_token": session_data.get("access_token", "")}),
                httponly=True,
                samesite="lax",
                secure=get_settings().is_production,
                max_age=600,
                path="/",
            )
            return resp
        return await _finish_oauth_session(request, session_data, client_kind, handoff_id, mode, lang)

    if not code:
        # Handle implicit/hash fragment email confirmation or recovery (#access_token=...&type=recovery)
        cb_nonce = secrets.token_urlsafe(24)
        html = f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Completing Sign-In...</title></head>
<body style="font-family:sans-serif;text-align:center;padding:3rem;background:#f8fafc;">
<p style="font-size:16px;color:#0b2545;">Verifying and signing you in, please wait...</p>
<script>
const hash = new URLSearchParams(window.location.hash.replace(/^#/, ''));
const at = hash.get('access_token');
const ftype = hash.get('type') || '';
const errDesc = hash.get('error_description') || hash.get('error');
if (at) {{
  const form = document.createElement('form');
  form.method = 'POST';
  form.action = '/auth/callback-fragment';
  const inp = document.createElement('input');
  inp.type = 'hidden'; inp.name = 'access_token'; inp.value = at;
  form.appendChild(inp);
  const rt = document.createElement('input');
  rt.type = 'hidden'; rt.name = 'refresh_token'; rt.value = hash.get('refresh_token') || '';
  form.appendChild(rt);
  const ft = document.createElement('input');
  ft.type = 'hidden'; ft.name = 'flow_type'; ft.value = ftype;
  form.appendChild(ft);
  const nc = document.createElement('input');
  nc.type = 'hidden'; nc.name = 'cb_nonce'; nc.value = '{cb_nonce}';
  form.appendChild(nc);
  document.body.appendChild(form);
  form.submit();
}} else if (errDesc) {{
  document.body.innerHTML = '<div style="max-width:420px;margin:2rem auto;background:#fff;padding:1.5rem;border-radius:12px;border:1px solid #f4b8b5;color:#c5221f;"><h3>Verification link error</h3><p>' + errDesc.replace(/</g, '&lt;') + '</p><a href="/login" style="display:inline-block;margin-top:8px;padding:10px 18px;background:#0f62fe;color:#fff;border-radius:8px;text-decoration:none;">Go to Login</a></div>';
}} else {{
  window.location.replace('/login');
}}
</script></body></html>"""
        resp = HTMLResponse(content=html)
        resp.set_cookie(
            key=CB_CSRF_COOKIE,
            value=encode_signed_cookie({"nonce": cb_nonce}),
            httponly=True,
            samesite="lax",
            secure=get_settings().is_production,
            max_age=300,
            path="/",
        )
        return resp

    if not verifier:
        return redirect_with_flash("/login", "error", "Login session expired. Please try again.", "लॉग इन सत्र समाप्त हो गया। कृपया दोबारा प्रयास करें।")

    try:
        session_data = await db.exchange_pkce_code(code, verifier)
    except SupabaseError as exc:
        return redirect_with_flash("/login", "error", exc.message, exc.message_hi)

    return await _finish_oauth_session(request, session_data, client_kind, handoff_id, mode, lang)


@app.post("/auth/callback-fragment")
async def auth_oauth_callback_fragment(
    request: Request,
    access_token: str = Form(...),
    refresh_token: str = Form(""),
    flow_type: str = Form(""),
    cb_nonce: str = Form(""),
):
    lang = get_request_lang(request)
    pkce = decode_signed_cookie(request.cookies.get(PKCE_COOKIE) or "")
    cb_cookie = decode_signed_cookie(request.cookies.get(CB_CSRF_COOKIE) or "")
    csrf_ok = bool(cb_cookie and cb_nonce and hmac.compare_digest(str(cb_cookie.get("nonce") or ""), cb_nonce))
    if not pkce and not csrf_ok:
        return Response(content="Forbidden: invalid or missing callback session", status_code=403)
    if flow_type.strip().lower() == "recovery":
        resp = RedirectResponse(url="/reset-password", status_code=303)
        resp.set_cookie(
            key=RECOVERY_COOKIE,
            value=encode_signed_cookie({"access_token": access_token}),
            httponly=True,
            samesite="lax",
            secure=get_settings().is_production,
            max_age=600,
            path="/",
        )
        resp.delete_cookie(CB_CSRF_COOKIE, path="/")
        return resp
    pkce_data = pkce or {}
    session_data = {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "expires_at": int(time.time()) + 3600,
    }
    resp = await _finish_oauth_session(
        request,
        session_data,
        pkce_data.get("client", "web"),
        pkce_data.get("handoff", ""),
        pkce_data.get("mode", "login"),
        lang,
    )
    resp.delete_cookie(CB_CSRF_COOKIE, path="/")
    return resp


async def _ensure_session_user_id(session_obj: Dict[str, Any], fallback_uid: str = "", fallback_email: str = "") -> Dict[str, Any]:
    s = dict(session_obj)
    user = dict(s.get("user") or {})
    if not user.get("id") and fallback_uid:
        user["id"] = fallback_uid
    if not user.get("id") and s.get("access_token"):
        try:
            au = await db.get_auth_user(s["access_token"])
            if au and au.get("id"):
                user["id"] = au["id"]
                if au.get("email"):
                    user["email"] = au["email"]
        except SupabaseError:
            pass
    if fallback_email and not user.get("email"):
        user["email"] = fallback_email
    s["user"] = user
    return s


async def _finish_oauth_session(
    request: Request,
    session_data: Dict[str, Any],
    client_kind: str,
    handoff_id: str,
    mode: str,
    lang: str,
) -> Response:
    if mode == "link_old":
        old_user = await get_current_user(request)
        if not old_user:
            return redirect_with_flash("/login", "error", "Please login first before linking Google.")
        try:
            res = await db.invoke_function(
                "auth-pin",
                {
                    "action": "oauth_link_old_user",
                    "old_access_token": old_user.access_token,
                    "google_access_token": session_data["access_token"],
                },
            )
        except SupabaseError as exc:
            resp = redirect_with_flash("/verify-email", "error", exc.message, exc.message_hi, old_user)
            resp.delete_cookie(PKCE_COOKIE, path="/")
            return resp
        final_session = await _ensure_session_user_id(
            res.get("session") or session_data,
            fallback_uid=old_user.user_id,
            fallback_email=str(res.get("email") or ""),
        )
        role = res.get("role", old_user.role)
        resp = redirect_with_flash(
            _role_home(role),
            "success",
            "Email verified and Google linked!",
            "ईमेल सत्यापित हो गया और Google जुड़ गया!",
        )
        set_session_cookies(resp, final_session, role, email=res.get("email", ""), email_verified=True)
        resp.delete_cookie(PKCE_COOKIE, path="/")
        return resp

    try:
        res = await db.invoke_function(
            "auth-pin",
            {"action": "oauth_resolve", "access_token": session_data["access_token"]},
        )
    except SupabaseError as exc:
        resp = redirect_with_flash("/login", "error", exc.message, exc.message_hi)
        resp.delete_cookie(PKCE_COOKIE, path="/")
        return resp

    resolved_session = await _ensure_session_user_id(
        res.get("session") or session_data,
        fallback_uid=str(res.get("user_id") or res.get("auth_user_id") or ""),
        fallback_email=str(res.get("email") or ""),
    )

    if client_kind == "android" and handoff_id:
        handoff_payload = {**res, "session": resolved_session, "admin_setup": mode == "admin_setup"}
        try:
            await db.invoke_function(
                "auth-pin",
                {"action": "oauth_handoff_save", "handoff_id": handoff_id, "payload": handoff_payload},
            )
        except SupabaseError as exc:
            return HTMLResponse(f"<h3>Could not hand off login to app: {exc.message}</h3>", status_code=400)
        html = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>KirayaSetu Google Sign-In</title></head>
<body style="font-family:sans-serif;display:flex;align-items:center;justify-content:center;min-height:100vh;background:#f8fafc;margin:0;padding:1.5rem;text-align:center;">
<div style="background:#fff;padding:2rem;border-radius:16px;box-shadow:0 8px 30px rgba(0,0,0,0.08);max-width:420px;">
<h2 style="color:#16a34a;margin-top:0;">Google Sign-In Successful!</h2>
<p style="color:#334155;font-size:1rem;">You can now switch back to the <strong>KirayaSetu</strong> app on your phone.</p>
<p style="color:#64748b;font-size:0.9rem;">आप अब अपने फ़ोन पर <strong>किरायासेतु</strong> ऐप में वापस जा सकते हैं।</p>
</div></body></html>"""
        resp = HTMLResponse(content=html)
        resp.delete_cookie(PKCE_COOKIE, path="/")
        return resp

    if res.get("status") == "needs_registration":
        is_adm_setup = False
        if mode == "admin_setup":
            try:
                boot = await db.invoke_function("auth-pin", {"action": "check_admin_bootstrap"})
                is_adm_setup = not bool(boot.get("admin_exists"))
            except SupabaseError:
                is_adm_setup = False
        settings = get_settings()
        resp = RedirectResponse(url="/auth/complete-google", status_code=303)
        resp.set_cookie(
            key=GOOGLE_ONBOARD_COOKIE,
            value=encode_signed_cookie(
                {
                    "access_token": resolved_session["access_token"],
                    "refresh_token": resolved_session.get("refresh_token", ""),
                    "expires_at": int(resolved_session.get("expires_at") or (time.time() + 3600)),
                    "email": res.get("email", ""),
                    "full_name": res.get("full_name", ""),
                    "admin_setup": is_adm_setup,
                }
            ),
            httponly=True,
            samesite="lax",
            secure=settings.is_production,
            max_age=900,
            path="/",
        )
        resp.delete_cookie(PKCE_COOKIE, path="/")
        return resp

    role = res.get("role", "tenant")
    resp = redirect_with_flash(
        _role_home(role),
        "success",
        "Email verified! Welcome to KirayaSetu.",
        "ईमेल सत्यापित हो गया! किरायासेतु में आपका स्वागत है।",
    )
    set_session_cookies(resp, resolved_session, role, email=res.get("email", ""), email_verified=True)
    resp.delete_cookie(PKCE_COOKIE, path="/")
    return resp


@app.get("/auth/app-handoff/{handoff_id}")
async def auth_app_handoff_poll(handoff_id: str):
    try:
        res = await db.invoke_function("auth-pin", {"action": "oauth_handoff_pop", "handoff_id": handoff_id})
        return JSONResponse(res)
    except SupabaseError:
        return JSONResponse({"ready": False})


@app.get("/auth/complete-google", response_class=HTMLResponse)
async def complete_google_page(request: Request):
    onboard = decode_signed_cookie(request.cookies.get(GOOGLE_ONBOARD_COOKIE) or "")
    if not onboard or not onboard.get("access_token"):
        return redirect_with_flash("/login", "error", "Google registration session expired. Please sign in again.")
    lang = get_request_lang(request)
    owners = []
    try:
        boot = await db.invoke_function("auth-pin", {"action": "check_bootstrap"})
        owners = boot.get("owners", [])
    except SupabaseError:
        pass
    return render(
        request,
        "complete_google.html",
        None,
        lang,
        {
            "page_title": t("google_complete_title", lang),
            "onboard": onboard,
            "owners": owners,
        },
    )


@app.post("/auth/complete-google")
async def complete_google_submit(
    request: Request,
    role_choice: str = Form("tenant"),
    full_name: str = Form(...),
    phone: str = Form(...),
    owner_code: str = Form(""),
    property_name: str = Form("Rental Property"),
    property_address: str = Form(""),
):
    onboard = decode_signed_cookie(request.cookies.get(GOOGLE_ONBOARD_COOKIE) or "")
    if not onboard or not onboard.get("access_token"):
        return redirect_with_flash("/login", "error", "Google registration session expired. Please try again.")
    lang = get_request_lang(request)
    try:
        if onboard.get("admin_setup") or role_choice.strip() == "admin":
            res = await db.invoke_function(
                "auth-pin",
                {
                    "action": "register_admin_oauth",
                    "access_token": onboard["access_token"],
                    "full_name": full_name.strip(),
                    "phone": normalize_phone(phone),
                    "preferred_language": lang,
                },
            )
        else:
            res = await db.invoke_function(
                "auth-pin",
                {
                    "action": "oauth_complete_registration",
                    "access_token": onboard["access_token"],
                    "role_choice": role_choice.strip(),
                    "full_name": full_name.strip(),
                    "phone": normalize_phone(phone),
                    "owner_code": owner_code.strip(),
                    "property_name": property_name.strip(),
                    "property_address": property_address.strip(),
                    "preferred_language": lang,
                },
            )
    except SupabaseError as exc:
        return redirect_with_flash("/auth/complete-google", "error", exc.message, exc.message_hi)

    session_obj = res.get("session") or {
        "access_token": onboard["access_token"],
        "refresh_token": onboard.get("refresh_token", ""),
        "expires_at": onboard.get("expires_at", int(time.time()) + 3600),
        "user": {"email": onboard.get("email", "")},
    }
    role = res.get("role", role_choice)
    msg_en = (
        "Owner registration submitted! Waiting for Admin approval."
        if role == "owner"
        else "Google registration complete! Fill your details below."
    )
    msg_hi = (
        "मालिक पंजीकरण हो गया! एडमिन की मंज़ूरी की प्रतीक्षा है।"
        if role == "owner"
        else "पंजीकरण पूरा हुआ! नीचे अपना विवरण भरें।"
    )
    resp = redirect_with_flash(_role_home(role), "success", msg_en, msg_hi)
    set_session_cookies(resp, session_obj, role, email=res.get("email", onboard.get("email", "")), email_verified=True)
    resp.delete_cookie(GOOGLE_ONBOARD_COOKIE, path="/")
    return resp


@app.get("/verify-email", response_class=HTMLResponse)
async def verify_email_page(request: Request, email: str = ""):
    lang = get_request_lang(request)
    user = await get_current_user(request)
    pending_email = email.strip().lower()

    if user:
        try:
            st = await db.invoke_function("auth-pin", {"action": "check_email_status"}, user.access_token)
            if st.get("email_verified"):
                session_like = {
                    "access_token": user.access_token,
                    "refresh_token": user.refresh_token,
                    "expires_at": user.expires_at,
                    "user": {"id": user.user_id, "email": st.get("email", "")},
                }
                resp = redirect_with_flash(
                    _role_home(user.role),
                    "success",
                    "Email verified! Welcome back.",
                    "ईमेल सत्यापित हो गया!",
                )
                set_session_cookies(resp, session_like, user.role, email=st.get("email", ""), email_verified=True)
                return resp
            if st.get("email"):
                pending_email = st["email"]
        except SupabaseError:
            pass
        if not pending_email:
            pending_email = user.email

    if not user and not pending_email:
        return RedirectResponse(url="/login", status_code=303)

    return render(
        request,
        "verify_email.html",
        user,
        lang,
        {
            "page_title": t("email_verify_title", lang),
            "pending_email": pending_email,
            "is_old_user": bool(user and not user.email_verified),
        },
    )


@app.post("/verify-email/register")
async def verify_email_register_old_user(
    request: Request,
    email: str = Form(...),
    new_password: str = Form(""),
):
    user = await get_current_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    clean_email = email.strip().lower()
    if new_password and len(new_password) < 8:
        return redirect_with_flash("/verify-email", "error", "Password must be at least 8 characters.", "पासवर्ड कम से कम 8 अक्षरों का होना चाहिए।", user)
    redirect_to = f"{_public_base_url(request)}/auth/callback"
    try:
        res = await db.invoke_function(
            "auth-pin",
            {
                "action": "old_user_register_email",
                "email": clean_email,
                "new_password": new_password,
                "redirect_to": redirect_to,
            },
            user.access_token,
        )
    except SupabaseError as exc:
        return redirect_with_flash("/verify-email", "error", exc.message, exc.message_hi, user)

    session_like = {
        "access_token": user.access_token,
        "refresh_token": user.refresh_token,
        "expires_at": user.expires_at,
        "user": {"id": user.user_id, "email": clean_email},
    }
    resp = redirect_with_flash(
        f"/verify-email?email={urllib.parse.quote(clean_email)}",
        "info",
        res.get("message") or "Verification email sent! Enter the 6-digit code or click the link.",
        res.get("message_hi") or "सत्यापन ईमेल भेजा गया!",
    )
    set_session_cookies(resp, session_like, user.role, email=clean_email, email_verified=False)
    return resp


@app.post("/verify-email/otp")
async def verify_email_otp_submit(
    request: Request,
    email: str = Form(...),
    otp: str = Form(...),
):
    clean_email = email.strip().lower()
    try:
        res = await db.invoke_function(
            "auth-pin",
            {"action": "verify_email_otp", "email": clean_email, "otp": otp.strip()},
        )
    except SupabaseError as exc:
        return redirect_with_flash(
            f"/verify-email?email={urllib.parse.quote(clean_email)}",
            "error",
            exc.message,
            exc.message_hi,
        )

    role = res.get("role", "tenant")
    resp = redirect_with_flash(
        _role_home(role),
        "success",
        "Email verified successfully!",
        "ईमेल सफलतापूर्वक सत्यापित हो गया!",
    )
    set_session_cookies(resp, res["session"], role, email=res.get("email", clean_email), email_verified=True)
    return resp


@app.post("/verify-email/resend")
async def verify_email_resend_submit(
    request: Request,
    email: str = Form(...),
):
    clean_email = email.strip().lower()
    redirect_to = f"{_public_base_url(request)}/auth/callback"
    try:
        res = await db.invoke_function(
            "auth-pin",
            {"action": "resend_verification_email", "email": clean_email, "redirect_to": redirect_to},
        )
    except SupabaseError as exc:
        return redirect_with_flash(
            f"/verify-email?email={urllib.parse.quote(clean_email)}",
            "error",
            exc.message,
            exc.message_hi,
        )
    return redirect_with_flash(
        f"/verify-email?email={urllib.parse.quote(clean_email)}",
        "success",
        res.get("message") or "Verification email resent!",
        res.get("message_hi") or "सत्यापन ईमेल दोबारा भेजा गया!",
    )


@app.post("/verify-email/check")
async def verify_email_check_submit(request: Request):
    return RedirectResponse(url="/verify-email", status_code=303)


@app.post("/logout")
async def logout(request: Request) -> RedirectResponse:
    user = await get_current_user(request)
    if user and user.access_token:
        await db.sign_out(user.access_token)
    resp = RedirectResponse(url="/login", status_code=303)
    clear_session_cookies(resp)
    clear_admin_backup_cookie(resp)
    resp.delete_cookie(PKCE_COOKIE, path="/")
    resp.delete_cookie(CB_CSRF_COOKIE, path="/")
    return resp


@app.get("/docs/{file_path:path}")
async def serve_private_doc(request: Request, file_path: str):
    user = await get_current_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    if ".." in file_path or file_path.startswith("/"):
        return Response(content="Document not found or access denied", status_code=404)
    if user.role == "owner":
        _, owner = await _require_owner_profile(request)
        if not _owner_can_read(owner):
            return Response(content="Document not found or access denied", status_code=403)
    try:
        data, content_type = await db.download_file("tenant-docs", file_path, user.access_token)
        return Response(content=data, media_type=content_type, headers={"Cache-Control": "private, max-age=300"})
    except SupabaseError:
        return Response(content="Document not found or access denied", status_code=404)


@app.post("/tenants/{tenant_id}/reveal-ids")
async def reveal_tenant_ids(request: Request, tenant_id: str):
    user = await get_current_user(request)
    if not user:
        return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
    try:
        res = await db.rpc("reveal_tenant_sensitive_ids", user.access_token, {"p_tenant_id": tenant_id})
        payload = res if isinstance(res, dict) else {}
        payload["ok"] = True
        return JSONResponse(payload)
    except SupabaseError as exc:
        msg = exc.message_hi if user.lang == "hi" else exc.message
        return JSONResponse({"ok": False, "error": msg}, status_code=exc.status_code or 403)


# ---------------------------------------------------------------------------
# Hidden Admin Routes (Not linked anywhere on public UI)
# ---------------------------------------------------------------------------

@app.get("/ks-admin", response_class=HTMLResponse)
async def hidden_admin_login_page(request: Request):
    user = await get_current_user(request)
    if user and user.role == "admin":
        return RedirectResponse(url="/admin", status_code=303)
    lang = get_request_lang(request)
    admin_exists = True
    try:
        boot = await db.invoke_function("auth-pin", {"action": "check_admin_bootstrap"})
        admin_exists = bool(boot.get("admin_exists", True))
    except SupabaseError:
        pass
    return render(request, "admin/login.html", None, lang, {"page_title": "Admin", "admin_exists": admin_exists})


@app.post("/ks-admin/setup")
async def hidden_admin_setup(
    request: Request,
    full_name: str = Form(...),
    phone: str = Form(...),
    email: str = Form(...),
    password: str = Form(...),
):
    lang = get_request_lang(request)
    if len(password or "") < 8:
        return redirect_with_flash(
            "/ks-admin",
            "error",
            "Admin password must be at least 8 characters.",
            "एडमिन पासवर्ड कम से कम 8 अक्षरों का होना चाहिए।",
        )
    try:
        res = await db.invoke_function(
            "auth-pin",
            {
                "action": "register_admin",
                "full_name": full_name.strip(),
                "phone": normalize_phone(phone),
                "email": email.strip().lower(),
                "password": password,
                "preferred_language": lang,
            },
        )
    except SupabaseError as exc:
        return redirect_with_flash("/ks-admin", "error", exc.message, exc.message_hi)

    resp = redirect_with_flash("/admin", "success", "Admin account ready!", "एडमिन खाता बन गया!")
    set_session_cookies(resp, res["session"], "admin", email=str(res.get("email") or ""), email_verified=True)
    return resp


@app.post("/ks-admin/login")
async def hidden_admin_login(
    request: Request,
    identifier: str = Form(""),
    credential: str = Form(""),
    email: str = Form(""),
    password: str = Form(""),
):
    ident = (identifier or email).strip().lower()
    cred = credential or password
    client_ip = _web_client_ip(request)
    rem_ip = _check_web_ip_limit(client_ip, f"admin:{ident}")
    if rem_ip > 0:
        resp = redirect_with_flash("/ks-admin", "error", f"Too many login attempts from your network. Wait {rem_ip}s.", f"कई प्रयास हुए हैं। कृपया {rem_ip} सेकंड प्रतीक्षा करें।")
        set_lockout(resp, remaining_seconds=rem_ip)
        return resp
    if "@" not in ident:
        return redirect_with_flash("/ks-admin", "error", "Admin login requires your Email ID and password.", "एडमिन लॉग इन के लिए ईमेल पता और पासवर्ड आवश्यक है।")
    try:
        res = await _invoke_auth_pin_with_ip(
            {"action": "login", "identifier": ident, "credential": cred, "expected_role": "admin"},
            client_ip,
        )
    except SupabaseError as exc:
        payload = exc.payload or {}
        if payload.get("email_verification_pending"):
            q_email = urllib.parse.quote(str(payload.get("email") or ident))
            return redirect_with_flash(f"/verify-email?email={q_email}", "info", exc.message, exc.message_hi)
        _record_web_ip_failure(client_ip, f"admin:{ident}")
        resp = redirect_with_flash("/ks-admin", "error", exc.message, exc.message_hi)
        rem = int(payload.get("remaining_seconds") or 0)
        req_adm = bool(payload.get("requires_admin_unlock"))
        if rem > 0 or req_adm:
            set_lockout(
                resp,
                remaining_seconds=rem,
                requires_admin_unlock=req_adm,
                stage=int(payload.get("lock_stage") or 0),
            )
        return resp

    if res.get("role") != "admin":
        return redirect_with_flash("/ks-admin", "error", "Only Admin accounts can login here.", "यहाँ केवल एडमिन ही लॉग इन कर सकते हैं।")

    _clear_web_ip_failures(client_ip, f"admin:{ident}")
    res_email = str(res.get("email") or "")
    email_verified = bool(res.get("email_verified"))
    resp = RedirectResponse(url="/admin" if email_verified else "/verify-email", status_code=303)
    set_session_cookies(resp, res["session"], "admin", email=res_email, email_verified=email_verified)
    return resp


@app.get("/admin", response_class=HTMLResponse)
async def admin_dashboard(request: Request, tab: str = "all", owner_id: str = ""):
    user = await get_current_user(request)
    if not user or user.role != "admin":
        return RedirectResponse(url="/ks-admin", status_code=303)

    if tab not in ("all", "by_owner", "approvals", "non_active", "deleted"):
        tab = "all"

    async def _safe_lockouts() -> List[Dict[str, Any]]:
        try:
            return await db.select("auth_lockouts", user.access_token, {"order": "last_attempt_at.desc"})
        except SupabaseError:
            return []

    now_ist = today_ist_iso()
    curr_month = current_billing_month()
    owners, tenants, members, payments_raw, raw_lockouts, admin_summary = await asyncio.gather(
        db.select("owners", user.access_token, {"order": "created_at.desc"}),
        db.select("tenants", user.access_token, {"order": "created_at.desc"}),
        db.select("household_members", user.access_token, {"is_active": "eq.true", "order": "created_at.asc"}),
        db.select("payments", user.access_token, {"order": "created_at.desc", "limit": "500"}),
        _safe_lockouts(),
        _safe_rpc("get_admin_overview_summary", user.access_token, {"p_month": curr_month}),
    )
    payments = payments_raw or []

    owner_map = {o["id"]: o for o in owners}
    for ow in owners:
        ow["tenants"] = []
        ow["active_tenants"] = []
        ow["vacated_tenants"] = []
        ow["payments"] = []

    members_by_tenant: Dict[str, List[Dict[str, Any]]] = {}
    for m in members:
        members_by_tenant.setdefault(m["tenant_id"], []).append(m)

    now_iso = datetime.now(timezone.utc).isoformat()
    active_or_vacated_tenants: List[Dict[str, Any]] = []
    deleted_tenants: List[Dict[str, Any]] = []
    tenant_map: Dict[str, Dict[str, Any]] = {}
    for item in tenants:
        ow = owner_map.get(item["owner_id"], {})
        item["owner_name"] = ow.get("full_name", "-")
        item["owner_code"] = ow.get("owner_code", "-")
        item["members"] = members_by_tenant.get(item["id"], [])
        member_text = " ".join(
            f"{m.get('full_name', '')} {m.get('relation', '')} {str(m.get('id_number', ''))[-4:]}"
            for m in item["members"]
        )
        item["search_blob"] = " ".join(
            [
                str(item.get("full_name", "")),
                str(item.get("tenant_code", "")),
                str(item.get("room_number", "")),
                str(item.get("phone") or ""),
                str(item.get("hometown", "")),
                str(item.get("aadhaar_number", ""))[-4:],
                member_text,
            ]
        ).lower()
        tenant_map[item["id"]] = item
        if item.get("lifecycle_status") == "purged":
            continue
        if item.get("lifecycle_status") == "deleted":
            restore_until = str(item.get("restore_until") or "")
            if restore_until and restore_until > now_iso:
                deleted_tenants.append(item)
            continue
        active_or_vacated_tenants.append(item)
        if item["owner_id"] in owner_map:
            owner_map[item["owner_id"]]["tenants"].append(item)
            if item.get("lifecycle_status") == "vacated":
                owner_map[item["owner_id"]]["vacated_tenants"].append(item)
            else:
                owner_map[item["owner_id"]]["active_tenants"].append(item)

    total_approved_payments = 0.0
    for p in payments:
        t_info = tenant_map.get(p["tenant_id"], {})
        ow_info = owner_map.get(p["owner_id"], {})
        p["tenant_name"] = t_info.get("full_name", "-")
        p["owner_code"] = ow_info.get("owner_code", "-")
        p["search_blob"] = " ".join(
            [
                str(p.get("tenant_name", "")),
                str(p.get("billing_month", "")),
                str(p.get("transaction_id", "")),
                str(p.get("payment_method", "")),
            ]
        ).lower()
        if p.get("approval_status") == "approved":
            total_approved_payments += float(p.get("amount_paid") or 0)
        if p["owner_id"] in owner_map:
            owner_map[p["owner_id"]]["payments"].append(p)

    for ow in owners:
        ow["search_blob"] = " ".join(
            [
                str(ow.get("full_name", "")),
                str(ow.get("owner_code", "")),
                str(ow.get("property_name", "")),
                str(ow.get("property_address", "")),
                str(ow.get("phone", "")),
            ]
        ).lower()

    active_owners = [o for o in owners if o.get("is_active", True)]
    non_active_owners = [o for o in owners if not o.get("is_active", True)]
    pending_owners = [o for o in active_owners if o.get("approval_status") == "pending"]
    rejected_owners = [o for o in active_owners if o.get("approval_status") == "rejected"]
    selected_owner = owner_map.get(owner_id) if owner_id else (active_owners[0] if active_owners else None)

    active_tenants_for_active_owners = [
        t for t in active_or_vacated_tenants
        if owner_map.get(t["owner_id"], {}).get("is_active", True) and t.get("lifecycle_status") == "active"
    ]
    pending_tenants = [t for t in active_tenants_for_active_owners if t.get("approval_status") == "pending"]

    pending_members: List[Dict[str, Any]] = []
    for m in members:
        if m.get("status") in ("pending_add", "pending_edit", "pending_remove"):
            t_info = tenant_map.get(m["tenant_id"], {})
            ow_info = owner_map.get(t_info.get("owner_id", ""), {})
            if ow_info.get("is_active", True) and t_info.get("lifecycle_status") == "active":
                m["tenant_name"] = t_info.get("full_name", "-")
                m["tenant_room"] = t_info.get("room_number", "")
                m["owner_name"] = ow_info.get("full_name", "-")
                m["owner_code"] = ow_info.get("owner_code", "-")
                pending_members.append(m)

    pending_cash_payments: List[Dict[str, Any]] = []
    for p in payments:
        if p.get("approval_status") == "pending":
            ow_info = owner_map.get(p.get("owner_id", ""), {})
            t_info = tenant_map.get(p.get("tenant_id", ""), {})
            if ow_info.get("is_active", True) and t_info.get("lifecycle_status") != "deleted":
                p["owner_name"] = ow_info.get("full_name", "-")
                pending_cash_payments.append(p)

    now_dt = datetime.now(timezone.utc)
    lockouts: List[Dict[str, Any]] = []
    for lk in raw_lockouts or []:
        rem_sec = 0
        if lk.get("locked_until"):
            try:
                lu_dt = datetime.fromisoformat(str(lk["locked_until"]).replace("Z", "+00:00"))
                rem_sec = max(0, int((lu_dt - now_dt).total_seconds()))
            except ValueError:
                rem_sec = 0
        req_adm = bool(lk.get("requires_admin_unlock"))
        if req_adm or rem_sec > 0 or int(lk.get("consecutive_failures") or 0) > 0:
            lk["remaining_seconds"] = rem_sec
            lockouts.append(lk)

    locked_urgent_count = sum(1 for lk in lockouts if lk.get("requires_admin_unlock") or lk.get("remaining_seconds", 0) > 0)
    total_admin_pending = (
        len(pending_owners)
        + len(pending_tenants)
        + len(pending_members)
        + len(pending_cash_payments)
        + locked_urgent_count
    )

    nav_map = {
        "all": "admin_all",
        "by_owner": "admin_by_owner",
        "approvals": "admin_approvals",
        "non_active": "admin_non_active",
        "deleted": "admin_deleted",
    }

    if isinstance(admin_summary, dict) and "total_approved_payments_all_time" in admin_summary:
        total_approved_payments = float(admin_summary.get("total_approved_payments_all_time") or 0)
        admin_totals = admin_summary
    else:
        admin_totals = {
            "total_approved_payments_all_time": total_approved_payments,
            "total_approved_payments_month": total_approved_payments,
            "total_pending_payments_all_time": sum(float(p.get("amount_paid") or 0) for p in payments if p.get("approval_status") == "pending"),
            "total_reversed_payments_all_time": sum(float(p.get("amount_paid") or 0) for p in payments if p.get("approval_status") == "reversed"),
            "as_of_ist": f"{now_ist}",
        }

    return render(
        request,
        "admin/dashboard.html",
        user,
        user.lang,
        {
            "page_title": "Admin Console",
            "active_nav": nav_map[tab],
            "nav_badge": total_admin_pending,
            "tab": tab,
            "owners": active_owners,
            "non_active_owners": non_active_owners,
            "pending_owners": pending_owners,
            "rejected_owners": rejected_owners,
            "pending_tenants": pending_tenants,
            "pending_members": pending_members,
            "pending_cash_payments": pending_cash_payments,
            "lockouts": lockouts,
            "locked_urgent_count": locked_urgent_count,
            "deleted_tenants": deleted_tenants,
            "selected_owner": selected_owner,
            "tenants": [t for t in active_or_vacated_tenants if owner_map.get(t["owner_id"], {}).get("is_active", True)],
            "payments": payments,
            "total_approved_payments": total_approved_payments,
            "admin_totals": admin_totals,
        },
    )


@app.post("/admin/lockouts/unlock")
async def admin_unlock_lockout(
    request: Request,
    identifier: str = Form(...),
    redirect_to: str = Form("/admin?tab=approvals"),
):
    user = await get_current_user(request)
    if not user or user.role != "admin":
        return RedirectResponse(url="/ks-admin", status_code=303)
    target = redirect_to if redirect_to.startswith("/admin") else "/admin?tab=approvals"
    try:
        await db.invoke_function(
            "auth-pin",
            {"action": "admin_unlock_account", "identifier": identifier.strip()},
            user.access_token,
        )
    except SupabaseError as exc:
        return redirect_with_flash(target, "error", exc.message, exc.message_hi, user)
    return redirect_with_flash(
        target,
        "success",
        "Account lock removed! User can sign in again.",
        "खाते का लॉक हटा दिया गया! यूज़र अब दोबारा लॉग इन कर सकते हैं।",
        user,
    )


@app.post("/admin/tenants/{tenant_id}/restore")
async def admin_restore_tenant(request: Request, tenant_id: str, redirect_to: str = Form("/admin?tab=deleted")):
    user = await get_current_user(request)
    if not user or user.role != "admin":
        if request.headers.get("x-requested-with", "").lower() == "fetch":
            return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
        return RedirectResponse(url="/ks-admin", status_code=303)
    target = safe_local_redirect(redirect_to, "/admin?tab=deleted", ("/admin",))
    try:
        restored = await db.rpc("admin_restore_tenant", user.access_token, {"p_tenant_id": tenant_id})
    except SupabaseError as exc:
        return admin_action_response(request, target, "error", exc.message, exc.message_hi, user, exc.status_code)
    if isinstance(restored, dict) and restored.get("lifecycle_status") == "vacated":
        return admin_action_response(
            request,
            target,
            "info",
            "Mobile number already active on a new account — restored old record into Owner's Old Tenants (read-only history) with phone number preserved!",
            "यह मोबाइल नंबर पहले से नए सक्रिय खाते में उपयोग हो रहा है — पुराना रिकॉर्ड और फ़ोन नंबर मालिक के 'पुराने किरायेदार' इतिहास में बहाल कर दिया गया!",
            user,
        )
    return admin_action_response(
        request,
        target,
        "success",
        "Tenant restored to Owner records! (Owner/Admin can set an Email & Password in Edit Profile if login is needed.)",
        "किरायेदार का रिकॉर्ड वापस बहाल कर दिया गया! (लॉग इन के लिए ईमेल और पासवर्ड सेट कर सकते हैं।)",
        user,
    )


@app.post("/admin/tenants/{tenant_id}/delete")
async def admin_delete_tenant(request: Request, tenant_id: str, redirect_to: str = Form("/admin")):
    user = await get_current_user(request)
    if not user or user.role != "admin":
        if request.headers.get("x-requested-with", "").lower() == "fetch":
            return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
        return RedirectResponse(url="/ks-admin", status_code=303)
    target = safe_local_redirect(redirect_to, "/admin", ("/admin",))
    try:
        await db.invoke_function(
            "auth-pin",
            {"action": "admin_delete_tenant", "tenant_id": tenant_id},
            user.access_token,
        )
    except SupabaseError as exc:
        return admin_action_response(request, target, "error", exc.message, exc.message_hi, user, exc.status_code)
    return admin_action_response(
        request,
        target,
        "success",
        "Tenant and all associated data, uploaded documents, and login account permanently deleted.",
        "किरायेदार और उनसे जुड़ा सारा डेटा, अपलोड दस्तावेज़ व लॉग इन खाता हमेशा के लिए डिलीट कर दिया गया।",
        user,
    )


@app.post("/admin/owners/{owner_id}/deactivate")
async def admin_deactivate_owner(request: Request, owner_id: str, redirect_to: str = Form("/admin")):
    user = await get_current_user(request)
    if not user or user.role != "admin":
        if request.headers.get("x-requested-with", "").lower() == "fetch":
            return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
        return RedirectResponse(url="/ks-admin", status_code=303)
    target = safe_local_redirect(redirect_to, "/admin", ("/admin",))
    try:
        await db.invoke_function(
            "auth-pin",
            {"action": "admin_deactivate_owner", "owner_id": owner_id},
            user.access_token,
        )
        _LOGIN_OWNERS_CACHE["ts"] = 0.0
    except SupabaseError as exc:
        return admin_action_response(request, target, "error", exc.message, exc.message_hi, user, exc.status_code)
    return admin_action_response(
        request,
        "/admin?tab=non_active",
        "success",
        "Owner and all linked tenants moved to Non-Active Users.",
        "मालिक व उनसे जुड़े सभी किरायेदार निष्क्रिय सूची में भेज दिए गए।",
        user,
    )


@app.post("/admin/owners/{owner_id}/restore")
async def admin_restore_owner(request: Request, owner_id: str):
    user = await get_current_user(request)
    if not user or user.role != "admin":
        if request.headers.get("x-requested-with", "").lower() == "fetch":
            return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
        return RedirectResponse(url="/ks-admin", status_code=303)
    try:
        await db.invoke_function(
            "auth-pin",
            {"action": "admin_restore_owner", "owner_id": owner_id},
            user.access_token,
        )
        _LOGIN_OWNERS_CACHE["ts"] = 0.0
    except SupabaseError as exc:
        return admin_action_response(request, "/admin?tab=non_active", "error", exc.message, exc.message_hi, user, exc.status_code)
    return admin_action_response(
        request,
        "/admin?tab=non_active",
        "success",
        "Owner and all linked tenants restored to active status!",
        "मालिक व उनसे जुड़े सभी किरायेदार वापस सक्रिय कर दिए गए!",
        user,
    )


@app.post("/admin/owners/{owner_id}/delete")
async def admin_delete_owner_permanently(request: Request, owner_id: str):
    user = await get_current_user(request)
    if not user or user.role != "admin":
        if request.headers.get("x-requested-with", "").lower() == "fetch":
            return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
        return RedirectResponse(url="/ks-admin", status_code=303)
    try:
        await db.invoke_function(
            "auth-pin",
            {"action": "admin_delete_owner_permanently", "owner_id": owner_id},
            user.access_token,
        )
        _LOGIN_OWNERS_CACHE["ts"] = 0.0
    except SupabaseError as exc:
        return admin_action_response(request, "/admin?tab=non_active", "error", exc.message, exc.message_hi, user, exc.status_code)
    return admin_action_response(
        request,
        "/admin?tab=non_active",
        "success",
        "Owner and ALL linked tenants, payments, uploaded documents, and login accounts permanently deleted.",
        "मालिक व उनसे जुड़े सभी किरायेदार, भुगतान, अपलोड दस्तावेज़ और लॉग इन खाते हमेशा के लिए डिलीट कर दिए गए।",
        user,
    )


@app.post("/admin/owners/{owner_id}/review")
async def admin_review_owner(
    request: Request,
    owner_id: str,
    decision: str = Form(...),
    note: str = Form(""),
):
    user = await get_current_user(request)
    if not user or user.role != "admin":
        return RedirectResponse(url="/ks-admin", status_code=303)
    try:
        await db.rpc("admin_review_owner", user.access_token, {"p_owner_id": owner_id, "p_decision": decision, "p_note": note.strip()})
        _LOGIN_OWNERS_CACHE["ts"] = 0.0
    except SupabaseError as exc:
        return redirect_with_flash("/admin?tab=approvals", "error", exc.message, exc.message_hi, user)
    msg_en = "Owner approved!" if decision == "approve" else "Owner rejected."
    msg_hi = "मालिक को मंज़ूरी मिल गई!" if decision == "approve" else "मालिक अस्वीकार किया गया।"
    return redirect_with_flash("/admin?tab=approvals", "success", msg_en, msg_hi, user)


@app.post("/admin/tenants/{tenant_id}/review")
async def admin_review_tenant(
    request: Request,
    tenant_id: str,
    decision: str = Form(...),
    note: str = Form(""),
):
    user = await get_current_user(request)
    if not user or user.role != "admin":
        if request.headers.get("x-requested-with", "").lower() == "fetch":
            return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
        return RedirectResponse(url="/ks-admin", status_code=303)
    try:
        await db.rpc("owner_review_tenant", user.access_token, {"p_tenant_id": tenant_id, "p_decision": decision, "p_note": note.strip()})
    except SupabaseError as exc:
        return admin_action_response(request, "/admin?tab=approvals", "error", exc.message, exc.message_hi, user, exc.status_code)
    msg_en = "Tenant profile approved!" if decision == "approve" else "Tenant profile rejected."
    msg_hi = "किरायेदार प्रोफ़ाइल मंज़ूर!" if decision == "approve" else "किरायेदार प्रोफ़ाइल अस्वीकार की गई।"
    return admin_action_response(request, "/admin?tab=approvals", "success", msg_en, msg_hi, user)


@app.post("/admin/members/{member_id}/review")
async def admin_review_member(
    request: Request,
    member_id: str,
    decision: str = Form(...),
    reason: str = Form(""),
):
    user = await get_current_user(request)
    if not user or user.role != "admin":
        if request.headers.get("x-requested-with", "").lower() == "fetch":
            return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
        return RedirectResponse(url="/ks-admin", status_code=303)
    try:
        await db.rpc("owner_review_member", user.access_token, {"p_member_id": member_id, "p_decision": decision, "p_reason": reason.strip()})
    except SupabaseError as exc:
        return admin_action_response(request, "/admin?tab=approvals", "error", exc.message, exc.message_hi, user, exc.status_code)
    msg_en = "Co-resident request approved!" if decision == "approve" else "Co-resident request rejected."
    msg_hi = "सह-निवासी अनुरोध मंज़ूर!" if decision == "approve" else "सह-निवासी अनुरोध अस्वीकार।"
    return admin_action_response(request, "/admin?tab=approvals", "success", msg_en, msg_hi, user)


@app.post("/admin/payments/{payment_id}/review")
async def admin_review_payment(
    request: Request,
    payment_id: str,
    decision: str = Form(...),
    note: str = Form(""),
):
    user = await get_current_user(request)
    if not user or user.role != "admin":
        if request.headers.get("x-requested-with", "").lower() == "fetch":
            return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
        return RedirectResponse(url="/ks-admin", status_code=303)
    try:
        await db.rpc("owner_review_payment", user.access_token, {"p_payment_id": payment_id, "p_decision": decision, "p_note": note.strip()})
    except SupabaseError as exc:
        return admin_action_response(request, "/admin?tab=approvals", "error", exc.message, exc.message_hi, user, exc.status_code)
    msg_en = "Payment approved!" if decision == "approve" else "Payment rejected."
    msg_hi = "भुगतान मंज़ूर हो गया!" if decision == "approve" else "भुगतान अस्वीकार किया गया।"
    return admin_action_response(request, "/admin?tab=approvals", "success", msg_en, msg_hi, user)


@app.get("/admin/owners/new", response_class=HTMLResponse)
async def admin_new_owner_page(request: Request):
    user = await get_current_user(request)
    if not user or user.role != "admin":
        return RedirectResponse(url="/ks-admin", status_code=303)
    return render(request, "admin/owner_form.html", user, user.lang, {"page_title": "Create Owner", "active_nav": "admin_all", "owner": None})


@app.post("/admin/owners/new")
async def admin_create_owner(
    request: Request,
    full_name: str = Form(...),
    property_name: str = Form(...),
    property_address: str = Form(""),
    phone: str = Form(...),
    email: str = Form(...),
    password: str = Form(""),
    approval_status: str = Form("approved"),
):
    user = await get_current_user(request)
    if not user or user.role != "admin":
        return RedirectResponse(url="/ks-admin", status_code=303)
    fd = {
        "full_name": full_name.strip(),
        "property_name": property_name.strip(),
        "property_address": property_address.strip(),
        "phone": phone.strip(),
        "email": email.strip().lower(),
        "approval_status": approval_status,
    }
    if password and len(password) < 8:
        msg = "पासवर्ड कम से कम 8 अक्षरों का होना चाहिए।" if user.lang == "hi" else "Password must be at least 8 characters."
        return render(request, "admin/owner_form.html", user, user.lang, {"page_title": "Create Owner", "active_nav": "admin_all", "owner": None, "form_data": fd, "flash": {"kind": "error", "text": msg}}, status_code=422)
    try:
        await db.invoke_function(
            "auth-pin",
            {
                "action": "admin_create_owner",
                "full_name": full_name.strip(),
                "property_name": property_name.strip(),
                "property_address": property_address.strip(),
                "phone": normalize_phone(phone),
                "email": email.strip().lower(),
                "password": password,
                "approval_status": approval_status,
            },
            user.access_token,
        )
    except SupabaseError as exc:
        msg = exc.message_hi if user.lang == "hi" else exc.message
        return render(request, "admin/owner_form.html", user, user.lang, {"page_title": "Create Owner", "active_nav": "admin_all", "owner": None, "form_data": fd, "flash": {"kind": "error", "text": msg}}, status_code=422)
    return redirect_with_flash("/admin?tab=all", "success", "Owner profile created!", "मालिक की प्रोफ़ाइल बन गई!", user)


@app.get("/admin/owners/{owner_id}/edit", response_class=HTMLResponse)
async def admin_edit_owner_page(request: Request, owner_id: str):
    user = await get_current_user(request)
    if not user or user.role != "admin":
        return RedirectResponse(url="/ks-admin", status_code=303)
    owner = await db.select("owners", user.access_token, {"id": f"eq.{owner_id}"}, single=True)
    if not owner:
        return redirect_with_flash("/admin", "error", "Owner not found.", "मालिक नहीं मिला।", user)
    return render(request, "admin/owner_form.html", user, user.lang, {"page_title": owner["full_name"], "active_nav": "admin_all", "owner": owner})


@app.post("/admin/owners/{owner_id}/edit")
async def admin_update_owner(
    request: Request,
    owner_id: str,
    full_name: str = Form(...),
    property_name: str = Form(...),
    property_address: str = Form(""),
    phone: str = Form(...),
    email: str = Form(""),
    approval_status: str = Form("approved"),
    password: str = Form(""),
):
    user = await get_current_user(request)
    if not user or user.role != "admin":
        return RedirectResponse(url="/ks-admin", status_code=303)
    fd = {
        "full_name": full_name.strip(),
        "property_name": property_name.strip(),
        "property_address": property_address.strip(),
        "phone": phone.strip(),
        "email": email.strip().lower(),
        "approval_status": approval_status,
    }
    if password and len(password) < 8:
        owner = await db.select("owners", user.access_token, {"id": f"eq.{owner_id}"}, single=True)
        msg = "पासवर्ड कम से कम 8 अक्षरों का होना चाहिए।" if user.lang == "hi" else "Password must be at least 8 characters."
        return render(request, "admin/owner_form.html", user, user.lang, {"page_title": (owner or {}).get("full_name", "Edit Owner"), "active_nav": "admin_all", "owner": owner, "form_data": fd, "flash": {"kind": "error", "text": msg}}, status_code=422)
    try:
        await db.invoke_function(
            "auth-pin",
            {
                "action": "admin_update_owner",
                "owner_id": owner_id,
                "full_name": full_name.strip(),
                "property_name": property_name.strip(),
                "property_address": property_address.strip(),
                "phone": normalize_phone(phone),
                "email": email.strip().lower(),
                "approval_status": approval_status,
                "password": password,
            },
            user.access_token,
        )
    except SupabaseError as exc:
        owner = await db.select("owners", user.access_token, {"id": f"eq.{owner_id}"}, single=True)
        msg = exc.message_hi if user.lang == "hi" else exc.message
        return render(request, "admin/owner_form.html", user, user.lang, {"page_title": (owner or {}).get("full_name", "Edit Owner"), "active_nav": "admin_all", "owner": owner, "form_data": fd, "flash": {"kind": "error", "text": msg}}, status_code=422)
    return redirect_with_flash(f"/admin/owners/{owner_id}/edit", "success", "Owner profile updated!", "मालिक की प्रोफ़ाइल अपडेट हो गई!", user)


@app.get("/admin/tenants/new", response_class=HTMLResponse)
async def admin_new_tenant_page(request: Request):
    user = await get_current_user(request)
    if not user or user.role != "admin":
        return RedirectResponse(url="/ks-admin", status_code=303)
    owners = await db.select("owners", user.access_token, {"is_active": "eq.true", "order": "created_at.asc"})
    return render(
        request,
        "admin/tenant_form.html",
        user,
        user.lang,
        {"page_title": "Create Tenant", "active_nav": "admin_all", "tenant": None, "owner": None, "owners": owners, "members": []},
    )


@app.post("/admin/tenants/new")
async def admin_create_tenant(
    request: Request,
    owner_id: str = Form(...),
    full_name: str = Form(...),
    room_number: str = Form(""),
    phone: str = Form(""),
    email: str = Form(""),
    hometown: str = Form(...),
    last_location: str = Form(...),
    primary_id_type: str = Form("aadhaar"),
    primary_id_number: str = Form(""),
    aadhaar_number: str = Form(""),
    emergency_contact_name: str = Form(...),
    emergency_contact_relation: str = Form(""),
    emergency_contact_phone: str = Form(...),
    monthly_rent: str = Form("0"),
    rent_due_day: str = Form("1"),
    approval_status: str = Form("approved"),
    password: str = Form(""),
):
    user = await get_current_user(request)
    if not user or user.role != "admin":
        return RedirectResponse(url="/ks-admin", status_code=303)
    raw_id_num = primary_id_number.strip() or aadhaar_number.strip()
    fd = {
        "owner_id": owner_id.strip(),
        "full_name": full_name.strip(),
        "room_number": room_number.strip(),
        "phone": phone.strip(),
        "email": email.strip().lower(),
        "hometown": hometown.strip(),
        "last_location": last_location.strip(),
        "primary_id_type": primary_id_type.strip().lower() or "aadhaar",
        "primary_id_number": raw_id_num,
        "emergency_contact_name": emergency_contact_name.strip(),
        "emergency_contact_relation": emergency_contact_relation.strip(),
        "emergency_contact_phone": emergency_contact_phone.strip(),
        "monthly_rent": monthly_rent,
        "rent_due_day": rent_due_day,
        "approval_status": approval_status,
    }
    try:
        if password and len(password) < 8:
            raise ValueError("Password must be at least 8 characters.")
        clean_id_type, clean_id_num = validate_primary_id(primary_id_type, raw_id_num)
        rent_val = parse_whole_number(monthly_rent, "Monthly rent", minimum=0)
        due_val = parse_whole_number(rent_due_day, "Rent due day", minimum=1, maximum=28)
        await db.invoke_function(
            "auth-pin",
            {
                "action": "admin_create_tenant",
                "owner_id": owner_id.strip(),
                "full_name": full_name.strip(),
                "room_number": room_number.strip(),
                "phone": normalize_phone(phone) if phone.strip() else "",
                "email": email.strip().lower(),
                "password": password,
                "hometown": hometown.strip(),
                "last_location": last_location.strip(),
                "primary_id_type": clean_id_type,
                "primary_id_number": clean_id_num,
                "aadhaar_number": clean_id_num if clean_id_type == "aadhaar" else "",
                "emergency_contact_name": emergency_contact_name.strip(),
                "emergency_contact_relation": emergency_contact_relation.strip(),
                "emergency_contact_phone": normalize_phone(emergency_contact_phone),
                "monthly_rent": rent_val,
                "rent_due_day": due_val,
                "approval_status": approval_status,
            },
            user.access_token,
        )
    except (SupabaseError, ValueError) as exc:
        owners = await db.select("owners", user.access_token, {"is_active": "eq.true", "order": "created_at.asc"})
        m_en, m_hi = _exc_bilingual(exc)
        msg = m_hi if user.lang == "hi" else m_en
        return render(request, "admin/tenant_form.html", user, user.lang, {"page_title": "Create Tenant", "active_nav": "admin_all", "tenant": None, "owner": None, "owners": owners, "members": [], "form_data": fd, "flash": {"kind": "error", "text": msg}}, status_code=422)
    return redirect_with_flash("/admin?tab=by_owner&owner_id=" + owner_id.strip(), "success", "Tenant profile created!", "किरायेदार की प्रोफ़ाइल बन गई!", user)


@app.get("/admin/tenants/{tenant_id}/edit", response_class=HTMLResponse)
async def admin_edit_tenant_page(request: Request, tenant_id: str):
    user = await get_current_user(request)
    if not user or user.role != "admin":
        return RedirectResponse(url="/ks-admin", status_code=303)
    tenant = await db.select("tenants", user.access_token, {"id": f"eq.{tenant_id}"}, single=True)
    if not tenant:
        return redirect_with_flash("/admin", "error", "Tenant not found.", "किरायेदार नहीं मिला।", user)
    owner, members = await asyncio.gather(
        db.select("owners", user.access_token, {"id": f"eq.{tenant['owner_id']}"}, single=True),
        db.select("household_members", user.access_token, {"tenant_id": f"eq.{tenant_id}", "is_active": "eq.true", "order": "created_at.asc"}),
    )
    return render(
        request,
        "admin/tenant_form.html",
        user,
        user.lang,
        {"page_title": tenant["full_name"], "active_nav": "admin_all", "tenant": tenant, "owner": owner, "owners": [], "members": members},
    )


@app.post("/admin/tenants/{tenant_id}/edit")
async def admin_update_tenant(
    request: Request,
    tenant_id: str,
    full_name: str = Form(...),
    room_number: str = Form(""),
    phone: str = Form(""),
    email: str = Form(""),
    hometown: str = Form(...),
    last_location: str = Form(...),
    primary_id_type: str = Form("aadhaar"),
    primary_id_number: str = Form(""),
    aadhaar_number: str = Form(""),
    secondary_id_type: str = Form(""),
    secondary_id_number: str = Form(""),
    emergency_contact_name: str = Form(...),
    emergency_contact_relation: str = Form(""),
    emergency_contact_phone: str = Form(...),
    monthly_rent: str = Form("0"),
    rent_due_day: str = Form("1"),
    approval_status: str = Form("approved"),
    password: str = Form(""),
):
    user = await get_current_user(request)
    if not user or user.role != "admin":
        return RedirectResponse(url="/ks-admin", status_code=303)
    raw_id_num = primary_id_number.strip() or aadhaar_number.strip()
    fd = {
        "full_name": full_name.strip(),
        "room_number": room_number.strip(),
        "phone": phone.strip(),
        "email": email.strip().lower(),
        "hometown": hometown.strip(),
        "last_location": last_location.strip(),
        "primary_id_type": primary_id_type.strip().lower() or "aadhaar",
        "primary_id_number": raw_id_num,
        "secondary_id_type": secondary_id_type.strip(),
        "secondary_id_number": secondary_id_number.strip(),
        "emergency_contact_name": emergency_contact_name.strip(),
        "emergency_contact_relation": emergency_contact_relation.strip(),
        "emergency_contact_phone": emergency_contact_phone.strip(),
        "monthly_rent": monthly_rent,
        "rent_due_day": rent_due_day,
        "approval_status": approval_status,
    }
    try:
        if password and len(password) < 8:
            raise ValueError("Password must be at least 8 characters.")
        clean_id_type, clean_id_num = validate_primary_id(primary_id_type, raw_id_num)
        rent_val = parse_whole_number(monthly_rent, "Monthly rent", minimum=0)
        due_val = parse_whole_number(rent_due_day, "Rent due day", minimum=1, maximum=28)
        await db.invoke_function(
            "auth-pin",
            {
                "action": "admin_update_tenant",
                "tenant_id": tenant_id,
                "full_name": full_name.strip(),
                "room_number": room_number.strip(),
                "phone": normalize_phone(phone) if phone.strip() else "",
                "email": email.strip().lower(),
                "password": password,
                "hometown": hometown.strip(),
                "last_location": last_location.strip(),
                "primary_id_type": clean_id_type,
                "primary_id_number": clean_id_num,
                "aadhaar_number": clean_id_num if clean_id_type == "aadhaar" else "",
                "secondary_id_type": secondary_id_type.strip(),
                "secondary_id_number": secondary_id_number.strip(),
                "emergency_contact_name": emergency_contact_name.strip(),
                "emergency_contact_relation": emergency_contact_relation.strip(),
                "emergency_contact_phone": normalize_phone(emergency_contact_phone),
                "monthly_rent": rent_val,
                "rent_due_day": due_val,
                "approval_status": approval_status,
            },
            user.access_token,
        )
    except (SupabaseError, ValueError) as exc:
        tenant = await db.select("tenants", user.access_token, {"id": f"eq.{tenant_id}"}, single=True)
        owner = await db.select("owners", user.access_token, {"id": f"eq.{tenant['owner_id']}"}, single=True) if tenant else None
        members = await db.select("household_members", user.access_token, {"tenant_id": f"eq.{tenant_id}", "is_active": "eq.true", "order": "created_at.asc"}) if tenant else []
        m_en, m_hi = _exc_bilingual(exc)
        msg = m_hi if user.lang == "hi" else m_en
        return render(request, "admin/tenant_form.html", user, user.lang, {"page_title": (tenant or {}).get("full_name", "Edit Tenant"), "active_nav": "admin_all", "tenant": tenant, "owner": owner, "owners": [], "members": members, "form_data": fd, "flash": {"kind": "error", "text": msg}}, status_code=422)
    return redirect_with_flash(f"/admin/tenants/{tenant_id}/edit", "success", "Tenant profile updated!", "किरायेदार की प्रोफ़ाइल अपडेट हो गई!", user)


@app.post("/admin/impersonate")
async def admin_impersonate_user(
    request: Request,
    target_role: str = Form(...),
    target_id: str = Form(...),
    reason: str = Form(""),
):
    user = await get_current_user(request)
    if not user or user.role != "admin":
        return RedirectResponse(url="/ks-admin", status_code=303)
    try:
        res = await db.invoke_function(
            "auth-pin",
            {"action": "admin_impersonate", "target_role": target_role.strip(), "target_id": target_id.strip(), "reason": reason.strip()},
            user.access_token,
        )
    except SupabaseError as exc:
        return redirect_with_flash("/admin", "error", exc.message, exc.message_hi, user)

    dest = "/owner" if res.get("role") == "owner" else "/tenant"
    resp = redirect_with_flash(dest, "info", f"Impersonating {res.get('label', target_role)} (30m max). Use the top banner to return to Admin.", f"आप {res.get('label', target_role)} के रूप में देख रहे हैं।", None)
    set_admin_backup_cookie(resp, user, str(res.get("role", target_role)), str(res.get("label", "")))
    set_session_cookies(resp, res["session"], str(res.get("role", target_role)), email_verified=True, max_age=60 * 30)
    return resp


@app.post("/admin/stop-impersonate")
async def admin_stop_impersonate(request: Request):
    backup = get_admin_backup(request)
    if not backup:
        return RedirectResponse(url="/ks-admin", status_code=303)
    session_like = {
        "access_token": backup["access_token"],
        "refresh_token": backup["refresh_token"],
        "expires_at": backup["expires_at"],
        "user": {"id": backup["user_id"]},
    }
    resp = redirect_with_flash("/admin", "success", "Returned to Admin Console.", "एडमिन पैनल पर वापस आ गए।")
    set_session_cookies(
        resp,
        session_like,
        "admin",
        email=str(backup.get("email") or ""),
        email_verified=bool(backup.get("email_verified", True)),
    )
    clear_admin_backup_cookie(resp)
    return resp


# ---------------------------------------------------------------------------
# Owner Routes (Requires Admin Approval)
# ---------------------------------------------------------------------------

async def _require_owner_profile(request: Request) -> Tuple[Optional[CurrentUser], Optional[Dict[str, Any]]]:
    user = await get_current_user(request)
    if not user or user.role != "owner":
        return None, None
    owner = await db.select("owners", user.access_token, {"id": f"eq.{user.user_id}"}, single=True)
    request.state.owner_read_only = bool(owner) and owner.get("approval_status") != "approved" and _owner_can_read(owner)
    return user, owner


def _owner_can_read(owner: Optional[Dict[str, Any]]) -> bool:
    """Approved owners, or previously approved owners waiting for re-approval (read-only)."""
    if not owner or not owner.get("is_active", True):
        return False
    status = owner.get("approval_status")
    return status == "approved" or (status == "pending" and bool(owner.get("was_approved")))


async def _require_approved_owner(
    request: Request,
) -> Tuple[Optional[CurrentUser], Optional[Dict[str, Any]], Optional[RedirectResponse]]:
    user, owner = await _require_owner_profile(request)
    if not user:
        return None, None, RedirectResponse(url="/login", status_code=303)
    if not owner or owner.get("approval_status") != "approved":
        return (
            user,
            owner,
            redirect_with_flash(
                "/owner",
                "error",
                "Your account is pending Admin approval. You can view your records, but cannot make changes until then.",
                "आपका खाता एडमिन की मंज़ूरी के इंतज़ार में है। अभी आप केवल देख सकते हैं, बदलाव नहीं कर सकते।",
                user,
            ),
        )
    return user, owner, None


async def _active_tenant_or_flash(user: CurrentUser, tenant_id: str, back_url: str) -> Tuple[Optional[Dict[str, Any]], Optional[RedirectResponse]]:
    """Return active tenant dict, or redirect with read-only error if vacated/deleted."""
    tenant = await db.select("tenants", user.access_token, {"id": f"eq.{tenant_id}"}, single=True)
    if not tenant or tenant.get("lifecycle_status") in ("deleted", "purged"):
        return None, redirect_with_flash("/owner", "error", "Tenant not found.", "किरायेदार नहीं मिला।", user)
    if tenant.get("lifecycle_status") != "active":
        return None, redirect_with_flash(
            back_url,
            "error",
            "Vacated tenant profile is read-only. You can only read records or delete it.",
            "खाली किए किरायेदार की प्रोफ़ाइल केवल पढ़ने के लिए है। आप इसे बदल नहीं सकते, केवल हटा सकते हैं।",
            user,
        )
    return tenant, None


async def _owner_pending_count(user: CurrentUser) -> int:
    tenants, members, cash_pending = await asyncio.gather(
        db.select(
            "tenants",
            user.access_token,
            {"select": "id,approval_status", "owner_id": f"eq.{user.user_id}", "is_active": "eq.true", "lifecycle_status": "eq.active"},
        ),
        db.select(
            "household_members",
            user.access_token,
            {"select": "id,status", "is_active": "eq.true", "status": "in.(pending_add,pending_edit,pending_remove)"},
        ),
        db.select(
            "payments",
            user.access_token,
            {"select": "id", "owner_id": f"eq.{user.user_id}", "approval_status": "eq.pending"},
        ),
    )
    t_pending = sum(1 for x in tenants if x.get("approval_status") == "pending")
    return t_pending + len(members) + len(cash_pending)


@app.get("/owner", response_class=HTMLResponse)
async def owner_dashboard(
    request: Request,
    q: str = "",
    filter: str = "all",
    page: int = 1,
):
    user, owner = await _require_owner_profile(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    if not owner:
        resp = RedirectResponse(url="/login", status_code=303)
        clear_session_cookies(resp)
        return resp
    if not _owner_can_read(owner):
        return render(request, "owner/pending_approval.html", user, user.lang, {"page_title": "Pending Approval", "owner": owner, "owner_approved": False})

    lang = user.lang
    month = current_billing_month()
    page = max(1, page)
    limit = 50
    offset = (page - 1) * limit

    summary_rpc, pending_members, pending_cash = await asyncio.gather(
        _safe_rpc(
            "get_owner_monthly_summary",
            user.access_token,
            {"p_month": month, "p_search": q.strip(), "p_status": filter.strip() or "all", "p_limit": limit, "p_offset": offset},
        ),
        db.select(
            "household_members",
            user.access_token,
            {"select": "id", "is_active": "eq.true", "status": "in.(pending_add,pending_edit,pending_remove)"},
        ),
        db.select(
            "payments",
            user.access_token,
            {"select": "id,amount_paid,tenant_id", "owner_id": f"eq.{user.user_id}", "approval_status": "eq.pending"},
        ),
    )

    if isinstance(summary_rpc, dict) and isinstance(summary_rpc.get("totals"), dict):
        totals = summary_rpc["totals"]
        rows = summary_rpc.get("tenants") or []
        enriched: List[Dict[str, Any]] = []
        vacate_alerts: List[Dict[str, Any]] = []
        pending_tenant_reviews = 0
        for item in rows:
            item["monthly_rent"] = float(item.get("effective_rent_today") if item.get("effective_rent_today") is not None else item.get("curr_rent") or 0)
            item["paid_this_month"] = float(item.get("paid_curr") or 0)
            item["pending_curr"] = float(item.get("pending_curr") or 0)
            item["pending_all"] = float(item.get("pending_all") or 0)
            item["net_balance_due"] = float(item.get("net_balance_due") or 0)
            item["advance_balance"] = float(item.get("advance_balance") or 0)
            item["arrears_prior"] = float(item.get("arrears_prior") or 0)
            item["month_status"] = str(item.get("month_status") or "rent_not_set")
            if item.get("approval_status") == "pending":
                pending_tenant_reviews += 1
            if item.get("vacate_date"):
                vacate_alerts.append(item)
            enriched.append(item)
        total_tenants = int(totals.get("active_tenants") or 0)
        pending_approvals = len(pending_members) + int(totals.get("pending_payments_count") or len(pending_cash)) + pending_tenant_reviews
        total_matched = int(summary_rpc.get("total_matched") or len(enriched))
        stats_ctx = {
            "total_tenants": total_tenants,
            "pending_approvals": pending_approvals,
            "collected_month": float(totals.get("total_approved_collected_month") or 0),
            "expected_month": float(totals.get("total_expected_month") or 0),
            "pending_month": float(totals.get("total_pending_month") or 0),
            "pending_all": float(totals.get("total_pending_all") or 0),
            "total_outstanding": float(totals.get("total_outstanding") or 0),
            "total_advance": float(totals.get("total_advance_credit") or 0),
            "overdue_count": int(totals.get("overdue_count") or 0),
            "rent_not_set_count": int(totals.get("rent_not_set_count") or 0),
            "as_of_ist": str(summary_rpc.get("as_of_ist") or today_ist_iso()),
        }
    else:
        tenants, payments = await asyncio.gather(
            db.select(
                "tenants",
                user.access_token,
                {
                    "select": "*",
                    "owner_id": f"eq.{user.user_id}",
                    "is_active": "eq.true",
                    "lifecycle_status": "eq.active",
                    "order": "room_number.asc,created_at.desc",
                },
            ),
            db.select(
                "payments",
                user.access_token,
                {"select": "tenant_id,amount_paid,approval_status", "owner_id": f"eq.{user.user_id}", "billing_month": f"eq.{month}"},
            ),
        )
        paid_by_tenant: Dict[str, float] = {}
        pending_by_tenant: Dict[str, float] = {}
        for p in payments:
            tid = p["tenant_id"]
            if p.get("approval_status") == "approved":
                paid_by_tenant[tid] = paid_by_tenant.get(tid, 0.0) + float(p["amount_paid"])
            elif p.get("approval_status") == "pending":
                pending_by_tenant[tid] = pending_by_tenant.get(tid, 0.0) + float(p["amount_paid"])

        expected_month = 0.0
        collected_month = 0.0
        pending_month_sum = 0.0
        total_outstanding = 0.0
        total_advance = 0.0
        rent_not_set_count = 0
        pending_approvals = len(pending_members) + len(pending_cash)
        enriched = []
        vacate_alerts = []
        for item in tenants:
            rent = float(item.get("monthly_rent") or 0)
            paid = paid_by_tenant.get(item["id"], 0.0)
            pend = pending_by_tenant.get(item["id"], 0.0)
            expected_month += rent
            collected_month += paid
            pending_month_sum += pend
            if item.get("approval_status") == "pending":
                pending_approvals += 1
            if item.get("vacate_date"):
                vacate_alerts.append(item)
            m_status, net_due, adv = _month_status_and_due(rent, paid, pend)
            if m_status == "rent_not_set":
                rent_not_set_count += 1
            total_outstanding += net_due
            total_advance += adv
            item["paid_this_month"] = paid
            item["pending_curr"] = pend
            item["pending_all"] = pend
            item["net_balance_due"] = net_due
            item["advance_balance"] = adv
            item["arrears_prior"] = 0.0
            item["month_status"] = m_status
            item["is_overdue"] = False
            enriched.append(item)
        total_tenants = len(tenants)
        total_matched = len(enriched)
        stats_ctx = {
            "total_tenants": total_tenants,
            "pending_approvals": pending_approvals,
            "collected_month": collected_month,
            "expected_month": expected_month,
            "pending_month": pending_month_sum,
            "pending_all": pending_month_sum,
            "total_outstanding": total_outstanding,
            "total_advance": total_advance,
            "overdue_count": 0,
            "rent_not_set_count": rent_not_set_count,
            "as_of_ist": today_ist_iso(),
        }

    return render(
        request,
        "owner/dashboard.html",
        user,
        lang,
        {
            "page_title": t("nav_tenants", lang),
            "active_nav": "dashboard",
            "nav_badge": pending_approvals,
            "owner_approved": True,
            "owner": owner,
            "tenants": enriched,
            "vacate_alerts": vacate_alerts,
            "stats": stats_ctx,
            "q": q,
            "f": filter,
            "page": page,
            "total_pages": max(1, math.ceil(total_matched / limit)) if total_matched else 1,
        },
    )


@app.get("/owner/tenants/new", response_class=HTMLResponse)
async def owner_new_tenant_page(request: Request):
    user, owner = await _require_owner_profile(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    if not owner or owner.get("approval_status") != "approved":
        return RedirectResponse(url="/owner", status_code=303)
    badge = await _owner_pending_count(user)
    return render(
        request,
        "owner/tenant_form.html",
        user,
        user.lang,
        {"page_title": t("nav_add_tenant", user.lang), "active_nav": "add_tenant", "nav_badge": badge, "owner_approved": True, "tenant": None},
    )


@app.post("/owner/tenants/new")
async def owner_create_tenant(request: Request):
    user, owner, err_resp = await _require_approved_owner(request)
    if err_resp or not user or not owner:
        return err_resp

    form = await request.form()
    entry_mode = str(form.get("entry_mode", "owner"))
    full_name = str(form.get("full_name", "")).strip()
    room_number = str(form.get("room_number", "")).strip()
    phone = str(form.get("phone", "")).strip()
    login_email = str(form.get("login_email", "")).strip().lower()
    login_password = str(form.get("login_password", ""))
    hometown = str(form.get("hometown", "")).strip()
    last_location = str(form.get("last_location", "")).strip()
    primary_id_type = str(form.get("primary_id_type", "aadhaar")).strip().lower() or "aadhaar"
    primary_id_number = str(form.get("primary_id_number", "") or form.get("aadhaar_number", "")).strip()
    aadhaar_file = form.get("aadhaar_file")
    secondary_id_type = str(form.get("secondary_id_type", "")).strip()
    secondary_id_number = str(form.get("secondary_id_number", "")).strip()
    secondary_id_file = form.get("secondary_id_file")
    emergency_contact_name = str(form.get("emergency_contact_name", "")).strip()
    emergency_contact_relation = str(form.get("emergency_contact_relation", "")).strip()
    emergency_contact_phone = str(form.get("emergency_contact_phone", ""))
    raw_rent = str(form.get("monthly_rent", "0"))
    raw_due_day = str(form.get("rent_due_day", "1"))
    move_in_date = str(form.get("move_in_date", "")).strip()
    consent_ok = str(form.get("consent_accepted", "")).strip() in ("1", "true", "on")
    idem_key = str(form.get("idempotency_key", "")).strip() or uuid.uuid4().hex

    fd = {
        "entry_mode": entry_mode,
        "full_name": full_name,
        "room_number": room_number,
        "phone": phone,
        "login_email": login_email,
        "hometown": hometown,
        "last_location": last_location,
        "primary_id_type": primary_id_type,
        "primary_id_number": primary_id_number,
        "secondary_id_type": secondary_id_type,
        "secondary_id_number": secondary_id_number,
        "emergency_contact_name": emergency_contact_name,
        "emergency_contact_relation": emergency_contact_relation,
        "emergency_contact_phone": emergency_contact_phone.strip(),
        "monthly_rent": raw_rent,
        "rent_due_day": raw_due_day,
        "move_in_date": move_in_date or today_ist_iso(),
        "num_co_residents": str(form.get("num_co_residents", "0")).strip(),
        "co_residents": extract_coresident_form_rows(form),
        "consent_accepted": consent_ok,
        "idempotency_key": idem_key,
    }

    async def _sticky_err(msg_en: str, msg_hi: str = "") -> HTMLResponse:
        badge = await _owner_pending_count(user)
        text = (msg_hi or msg_en) if user.lang == "hi" else msg_en
        return render(
            request,
            "owner/tenant_form.html",
            user,
            user.lang,
            {
                "page_title": t("nav_add_tenant", user.lang),
                "active_nav": "add_tenant",
                "nav_badge": badge,
                "owner_approved": True,
                "tenant": None,
                "form_data": fd,
                "flash": {"kind": "error", "text": text},
            },
            status_code=422,
        )

    if not consent_ok:
        return await _sticky_err(
            "Please accept the Privacy & Data Consent notice before saving.",
            "सबमिट करने से पहले कृपया गोपनीयता और डेटा सहमति स्वीकार करें।",
        )

    try:
        clean_id_type, clean_id_num = validate_primary_id(primary_id_type, primary_id_number)
    except ValueError as id_err:
        return await _sticky_err(str(id_err), str(id_err))

    em_phone = normalize_phone(emergency_contact_phone)
    if len(em_phone) != 10:
        return await _sticky_err("Emergency mobile must be 10 digits.", "आपातकालीन मोबाइल 10 अंकों का होना चाहिए।")

    clean_phone = normalize_phone(phone) if phone else None
    if clean_phone is not None and len(clean_phone) != 10:
        return await _sticky_err("Tenant mobile must be 10 digits.", "किरायेदार मोबाइल 10 अंकों का होना चाहिए।")

    if login_email and "@" not in login_email:
        return await _sticky_err("Enter a valid Email ID for tenant login.", "किरायेदार लॉग इन के लिए सही ईमेल पता दर्ज करें।")
    if login_password and (len(login_password) < 8 or not login_email):
        return await _sticky_err(
            "Login password must be at least 8 characters and requires an Email ID.",
            "लॉग इन पासवर्ड कम से कम 8 अक्षरों का होना चाहिए और ईमेल पता आवश्यक है।",
        )

    try:
        monthly_rent = parse_whole_number(raw_rent, "Monthly rent", minimum=0)
        rent_due_day = parse_whole_number(raw_due_day, "Rent due day", minimum=1, maximum=28)
        co_residents = await parse_and_validate_coresidents(form, require_files=True)
        a_processed = None
        if isinstance(aadhaar_file, (UploadFile, StarletteUploadFile)) and aadhaar_file.filename:
            raw_a = await aadhaar_file.read()
            if raw_a:
                a_processed = process_id_upload(raw_a, aadhaar_file.content_type or "", aadhaar_file.filename)
        s_processed = None
        if isinstance(secondary_id_file, (UploadFile, StarletteUploadFile)) and secondary_id_file.filename:
            raw_s = await secondary_id_file.read()
            if raw_s:
                s_processed = process_id_upload(raw_s, secondary_id_file.content_type or "", secondary_id_file.filename)
    except ValueError as v_err:
        return await _sticky_err(str(v_err), str(v_err))

    staged_paths: List[str] = []
    committed = False
    try:
        stage_prefix = f"staging/{user.user_id}/{idem_key}"
        p_doc_path: Optional[str] = None
        if a_processed:
            p_bytes, p_ct, p_ext = a_processed
            p_doc_path = await db.upload_file("tenant-docs", f"{stage_prefix}/primary_{uuid.uuid4().hex[:8]}.{p_ext}", user.access_token, p_bytes, p_ct)
            staged_paths.append(p_doc_path)
        s_doc_path: Optional[str] = None
        if s_processed:
            s_bytes, s_ct, s_ext = s_processed
            s_doc_path = await db.upload_file("tenant-docs", f"{stage_prefix}/secondary_{uuid.uuid4().hex[:8]}.{s_ext}", user.access_token, s_bytes, s_ct)
            staged_paths.append(s_doc_path)

        staged_members: List[Dict[str, Any]] = []
        for idx, cr in enumerate(co_residents):
            m_doc_path = ""
            if cr["file"]:
                m_bytes, m_ct, m_ext = cr["file"]
                m_doc_path = await db.upload_file(
                    "tenant-docs",
                    f"{stage_prefix}/member_{idx}_{uuid.uuid4().hex[:8]}.{m_ext}",
                    user.access_token,
                    m_bytes,
                    m_ct,
                )
                staged_paths.append(m_doc_path)
            staged_members.append(
                {
                    "full_name": cr["full_name"],
                    "relation": cr["relation"],
                    "age": cr["age"],
                    "id_type": cr["id_type"],
                    "id_number": cr["id_number"],
                    "id_doc_path": m_doc_path,
                }
            )

        tenant = await db.rpc(
            "owner_create_tenant_atomic",
            user.access_token,
            {
                "p_is_literate": entry_mode == "self",
                "p_created_by_owner": entry_mode != "self",
                "p_full_name": full_name,
                "p_room_number": room_number,
                "p_phone": clean_phone,
                "p_hometown": hometown,
                "p_last_location": last_location,
                "p_primary_id_type": clean_id_type,
                "p_primary_id_number": clean_id_num,
                "p_primary_id_doc_path": p_doc_path,
                "p_secondary_id_type": secondary_id_type or None,
                "p_secondary_id_number": secondary_id_number,
                "p_secondary_id_doc_path": s_doc_path,
                "p_emergency_contact_name": emergency_contact_name,
                "p_emergency_contact_relation": emergency_contact_relation,
                "p_emergency_contact_phone": em_phone,
                "p_monthly_rent": monthly_rent,
                "p_rent_due_day": rent_due_day,
                "p_move_in_date": move_in_date or today_ist_iso(),
                "p_co_residents": staged_members,
                "p_consent_accepted": True,
                "p_privacy_notice_version": PRIVACY_NOTICE_VERSION,
                "p_idempotency_key": idem_key,
            },
        )
        committed = True
        tid = tenant["id"]

        if login_email:
            await db.invoke_function(
                "auth-pin",
                {"action": "owner_provision_tenant_email_login", "tenant_id": tid, "email": login_email, "password": login_password},
                user.access_token,
            )
    except SupabaseError as exc:
        if not committed:
            await _cleanup_abandoned_uploads(staged_paths, user.access_token)
        return await _sticky_err(exc.message, exc.message_hi)
    except Exception:
        if not committed:
            await _cleanup_abandoned_uploads(staged_paths, user.access_token)
        raise

    return redirect_with_flash(
        f"/owner/tenants/{tid}",
        "success",
        "Tenant and co-residents added successfully!",
        "किरायेदार और साथ रहने वालों की जानकारी सेव हो गई!",
        user,
    )


@app.get("/owner/tenants/{tenant_id}", response_class=HTMLResponse)
async def owner_tenant_detail(request: Request, tenant_id: str, page: int = 1):
    user, owner = await _require_owner_profile(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    if not _owner_can_read(owner):
        return RedirectResponse(url="/owner", status_code=303)

    tenant = await db.select("tenants", user.access_token, {"id": f"eq.{tenant_id}"}, single=True)
    if not tenant or tenant.get("lifecycle_status") in ("deleted", "purged"):
        return redirect_with_flash("/owner", "error", "Tenant not found.", "किरायेदार नहीं मिला।", user)

    page = max(1, page)
    p_limit = 25
    p_offset = (page - 1) * p_limit
    month = current_billing_month()

    members, rent_history, payments_page_rpc, badge, ledger_rpc = await asyncio.gather(
        db.select(
            "household_members",
            user.access_token,
            {"tenant_id": f"eq.{tenant_id}", "is_active": "eq.true", "order": "created_at.asc"},
        ),
        db.select(
            "rent_history",
            user.access_token,
            {"tenant_id": f"eq.{tenant_id}", "order": "effective_from.desc,created_at.desc", "limit": "20"},
        ),
        _safe_rpc("get_payments_page", user.access_token, {"p_tenant_id": tenant_id, "p_limit": p_limit, "p_offset": p_offset}),
        _owner_pending_count(user),
        _safe_rpc("get_tenant_ledger", user.access_token, {"p_tenant_id": tenant_id, "p_month": month}),
    )

    if isinstance(payments_page_rpc, dict) and "payments" in payments_page_rpc:
        payments = payments_page_rpc.get("payments") or []
        payments_total = int(payments_page_rpc.get("total_count") or len(payments))
    else:
        payments = await db.select(
            "payments",
            user.access_token,
            {"tenant_id": f"eq.{tenant_id}", "order": "billing_month.desc,created_at.desc", "limit": str(p_limit)},
        )
        payments_total = len(payments)

    if isinstance(ledger_rpc, dict) and "net_balance_due" in ledger_rpc:
        ledger = ledger_rpc
    else:
        rent_v = float(tenant.get("monthly_rent") or 0)
        paid_c = sum(float(p["amount_paid"]) for p in payments if p.get("billing_month") == month and p.get("approval_status") == "approved")
        pend_c = sum(float(p["amount_paid"]) for p in payments if p.get("billing_month") == month and p.get("approval_status") == "pending")
        st_m, net_due, adv = _month_status_and_due(rent_v, paid_c, pend_c)
        ledger = {
            "billing_month": month,
            "rent_status": "not_set" if rent_v <= 0 else "set",
            "current_month_rent": rent_v,
            "effective_rent_today": rent_v,
            "arrears_prior": 0.0,
            "current_month_approved_paid": paid_c,
            "current_month_pending": pend_c,
            "net_balance_due": net_due,
            "advance_balance": adv,
            "month_status": st_m,
            "is_overdue": False,
            "as_of_ist": today_ist_iso(),
        }

    suggested_amount = int(round(float(ledger.get("net_balance_due") or 0))) if float(ledger.get("net_balance_due") or 0) > 0 else ""

    return render(
        request,
        "owner/tenant_detail.html",
        user,
        user.lang,
        {
            "page_title": tenant["full_name"],
            "active_nav": "dashboard",
            "nav_badge": badge,
            "owner_approved": True,
            "tenant": tenant,
            "members": members,
            "rent_history": rent_history,
            "payments": payments,
            "payments_page": page,
            "payments_total": payments_total,
            "payments_total_pages": max(1, math.ceil(payments_total / p_limit)) if payments_total else 1,
            "ledger": ledger,
            "suggested_amount": suggested_amount,
        },
    )


@app.get("/owner/tenants/{tenant_id}/edit", response_class=HTMLResponse)
async def owner_edit_tenant_page(request: Request, tenant_id: str):
    user, owner = await _require_owner_profile(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    if not owner or owner.get("approval_status") != "approved":
        return RedirectResponse(url="/owner", status_code=303)
    tenant, err_resp = await _active_tenant_or_flash(user, tenant_id, f"/owner/tenants/{tenant_id}")
    if err_resp or not tenant:
        return err_resp
    badge = await _owner_pending_count(user)
    return render(
        request,
        "owner/tenant_form.html",
        user,
        user.lang,
        {"page_title": tenant["full_name"], "active_nav": "dashboard", "nav_badge": badge, "owner_approved": True, "tenant": tenant},
    )


@app.post("/owner/tenants/{tenant_id}/edit")
async def owner_update_tenant(
    request: Request,
    tenant_id: str,
    entry_mode: str = Form("owner"),
    full_name: str = Form(...),
    room_number: str = Form(""),
    phone: str = Form(""),
    move_in_date: str = Form(""),
    hometown: str = Form(...),
    last_location: str = Form(...),
    primary_id_type: str = Form("aadhaar"),
    primary_id_number: str = Form(""),
    aadhaar_number: str = Form(""),
    aadhaar_file: Optional[UploadFile] = File(None),
    secondary_id_type: str = Form(""),
    secondary_id_number: str = Form(""),
    secondary_id_file: Optional[UploadFile] = File(None),
    emergency_contact_name: str = Form(...),
    emergency_contact_relation: str = Form(""),
    emergency_contact_phone: str = Form(...),
):
    user, owner, err_resp = await _require_approved_owner(request)
    if err_resp or not user or not owner:
        return err_resp

    tenant, err_resp = await _active_tenant_or_flash(user, tenant_id, f"/owner/tenants/{tenant_id}")
    if err_resp or not tenant:
        return err_resp

    raw_id_num = primary_id_number.strip() or aadhaar_number.strip()
    fd = {
        "entry_mode": entry_mode,
        "full_name": full_name.strip(),
        "room_number": room_number.strip(),
        "phone": phone.strip(),
        "move_in_date": move_in_date.strip(),
        "hometown": hometown.strip(),
        "last_location": last_location.strip(),
        "primary_id_type": primary_id_type.strip().lower() or "aadhaar",
        "primary_id_number": raw_id_num,
        "secondary_id_type": secondary_id_type.strip(),
        "secondary_id_number": secondary_id_number.strip(),
        "emergency_contact_name": emergency_contact_name.strip(),
        "emergency_contact_relation": emergency_contact_relation.strip(),
        "emergency_contact_phone": emergency_contact_phone.strip(),
    }

    async def _sticky_edit_err(msg_en: str, msg_hi: str = "") -> HTMLResponse:
        badge = await _owner_pending_count(user)
        text = (msg_hi or msg_en) if user.lang == "hi" else msg_en
        return render(
            request,
            "owner/tenant_form.html",
            user,
            user.lang,
            {
                "page_title": tenant["full_name"],
                "active_nav": "dashboard",
                "nav_badge": badge,
                "owner_approved": True,
                "tenant": tenant,
                "form_data": fd,
                "flash": {"kind": "error", "text": text},
            },
            status_code=422,
        )

    try:
        clean_id_type, clean_id_num = validate_primary_id(primary_id_type, raw_id_num)
    except ValueError as id_err:
        return await _sticky_edit_err(str(id_err), str(id_err))

    em_phone = normalize_phone(emergency_contact_phone)
    clean_phone = normalize_phone(phone) if phone.strip() else None

    if len(em_phone) != 10 or (clean_phone is not None and len(clean_phone) != 10):
        return await _sticky_edit_err("Check phone numbers (must be 10 digits).", "कृपया 10-अंक मोबाइल नंबर सही भरें।")

    updates: Dict[str, Any] = {
        "is_literate": entry_mode == "self",
        "created_by_owner": entry_mode != "self",
        "full_name": full_name.strip(),
        "room_number": room_number.strip(),
        "phone": clean_phone,
        "hometown": hometown.strip(),
        "last_location": last_location.strip(),
        "primary_id_type": clean_id_type,
        "primary_id_number": clean_id_num,
        "aadhaar_number": clean_id_num if clean_id_type == "aadhaar" else None,
        "secondary_id_type": secondary_id_type.strip() or None,
        "secondary_id_number": secondary_id_number.strip(),
        "emergency_contact_name": emergency_contact_name.strip(),
        "emergency_contact_relation": emergency_contact_relation.strip(),
        "emergency_contact_phone": em_phone,
    }
    if move_in_date.strip():
        updates["move_in_date"] = move_in_date.strip()

    try:
        a_path = await upload_optional_doc(user.access_token, f"{tenant_id}/primary_{uuid.uuid4().hex[:8]}", aadhaar_file)
        if a_path:
            updates["primary_id_doc_path"] = a_path
            if clean_id_type == "aadhaar":
                updates["aadhaar_doc_path"] = a_path
        s_path = await upload_optional_doc(user.access_token, f"{tenant_id}/secondary_{uuid.uuid4().hex[:8]}", secondary_id_file)
        if s_path:
            updates["secondary_id_doc_path"] = s_path
        await db.update("tenants", user.access_token, {"id": f"eq.{tenant_id}"}, updates, returning=False)
    except (SupabaseError, ValueError) as exc:
        m_en, m_hi = _exc_bilingual(exc)
        return await _sticky_edit_err(m_en, m_hi)

    return redirect_with_flash(f"/owner/tenants/{tenant_id}", "success", "Tenant details updated!", "जानकारी अपडेट हो गई!", user)


@app.post("/owner/tenants/{tenant_id}/review")
async def owner_review_tenant(
    request: Request,
    tenant_id: str,
    decision: str = Form(...),
    note: str = Form(""),
):
    user, owner, err_resp = await _require_approved_owner(request)
    if err_resp or not user or not owner:
        return err_resp
    try:
        await db.rpc("owner_review_tenant", user.access_token, {"p_tenant_id": tenant_id, "p_decision": decision, "p_note": note.strip()})
    except SupabaseError as exc:
        return redirect_with_flash(f"/owner/tenants/{tenant_id}", "error", exc.message, exc.message_hi, user)

    msg_en = "Tenant profile approved!" if decision == "approve" else "Sent back for correction."
    msg_hi = "किरायेदार प्रोफ़ाइल मंज़ूर हो गई!" if decision == "approve" else "सुधार के लिए वापस भेजा गया।"
    return redirect_with_flash(f"/owner/tenants/{tenant_id}", "success", msg_en, msg_hi, user)


@app.post("/owner/tenants/{tenant_id}/rent")
async def owner_set_rent(
    request: Request,
    tenant_id: str,
    new_rent: str = Form(...),
    effective_from: str = Form(""),
    reason: str = Form(""),
):
    user, owner, err_resp = await _require_approved_owner(request)
    if err_resp or not user or not owner:
        return err_resp
    _, err_resp = await _active_tenant_or_flash(user, tenant_id, f"/owner/tenants/{tenant_id}")
    if err_resp:
        return err_resp
    try:
        rent_int = parse_whole_number(new_rent, "Monthly rent", minimum=0)
        await db.rpc(
            "owner_update_rent",
            user.access_token,
            {
                "p_tenant_id": tenant_id,
                "p_new_rent": rent_int,
                "p_effective_from": effective_from.strip() or today_ist_iso(),
                "p_reason": reason.strip(),
            },
        )
    except (SupabaseError, ValueError) as exc:
        m_en, m_hi = _exc_bilingual(exc)
        return redirect_with_flash(f"/owner/tenants/{tenant_id}", "error", m_en, m_hi, user)

    return redirect_with_flash(
        f"/owner/tenants/{tenant_id}",
        "success",
        "Monthly rent updated! Tenant has been notified.",
        "मासिक किराया अपडेट हो गया! किरायेदार को सूचना भेज दी गई है।",
        user,
    )


@app.post("/owner/tenants/{tenant_id}/members")
async def owner_add_member(
    request: Request,
    tenant_id: str,
    full_name: str = Form(...),
    relation: str = Form(...),
    age: str = Form(""),
    id_type: str = Form(...),
    id_number: str = Form(...),
    id_file: Optional[UploadFile] = File(None),
):
    user, owner, err_resp = await _require_approved_owner(request)
    if err_resp or not user or not owner:
        return err_resp
    _, err_resp = await _active_tenant_or_flash(user, tenant_id, f"/owner/tenants/{tenant_id}")
    if err_resp:
        return err_resp
    try:
        parsed_age = parse_whole_number(age, "Age", minimum=0, maximum=120) if age.strip() else None
        doc_processed = None
        if id_file and id_file.filename:
            raw = await id_file.read()
            if raw:
                doc_processed = process_id_upload(raw, id_file.content_type or "", id_file.filename)

        member = await db.insert(
            "household_members",
            user.access_token,
            {
                "tenant_id": tenant_id,
                "full_name": full_name.strip(),
                "relation": relation.strip(),
                "age": parsed_age,
                "id_type": id_type,
                "id_number": id_number.strip(),
                "status": "approved",
                "reviewed_by": user.user_id,
            },
        )
        if doc_processed:
            b, ct, ext = doc_processed
            doc_path = await db.upload_file("tenant-docs", f"{tenant_id}/members/{member['id']}_{uuid.uuid4().hex[:8]}.{ext}", user.access_token, b, ct)
            await db.update("household_members", user.access_token, {"id": f"eq.{member['id']}"}, {"id_doc_path": doc_path}, returning=False)
    except (SupabaseError, ValueError) as exc:
        return redirect_with_flash(f"/owner/tenants/{tenant_id}", "error", str(exc), str(exc), user)

    return redirect_with_flash(f"/owner/tenants/{tenant_id}", "success", "Person added to tenant room.", "सदस्य किरायेदार के कमरे में जोड़ दिया गया।", user)


@app.post("/owner/members/{member_id}/review")
async def owner_review_member(
    request: Request,
    member_id: str,
    decision: str = Form(...),
    reason: str = Form(""),
):
    user, owner, err_resp = await _require_approved_owner(request)
    if err_resp or not user or not owner:
        return err_resp
    referer = request.headers.get("referer", "")
    back_url = "/owner/approvals" if "/approvals" in referer else "/owner"
    try:
        member = await db.rpc("owner_review_member", user.access_token, {"p_member_id": member_id, "p_decision": decision, "p_reason": reason.strip()})
        if "/approvals" not in referer and isinstance(member, dict) and member.get("tenant_id"):
            back_url = f"/owner/tenants/{member['tenant_id']}"
    except SupabaseError as exc:
        return redirect_with_flash(back_url, "error", exc.message, exc.message_hi, user)

    return redirect_with_flash(back_url, "success", "Request updated!", "अनुरोध अपडेट हो गया!", user)


@app.post("/owner/members/{member_id}/remove")
async def owner_remove_member(request: Request, member_id: str):
    user, owner, err_resp = await _require_approved_owner(request)
    if err_resp or not user or not owner:
        return err_resp
    try:
        rows = await db.update("household_members", user.access_token, {"id": f"eq.{member_id}"}, {"is_active": False})
        tid = rows[0]["tenant_id"] if rows else ""
        target = f"/owner/tenants/{tid}" if tid else "/owner"
    except SupabaseError as exc:
        return redirect_with_flash("/owner", "error", exc.message, exc.message_hi, user)
    return redirect_with_flash(target, "success", "Person removed.", "सदस्य हटा दिया गया।", user)


@app.post("/owner/tenants/{tenant_id}/provision-login")
async def owner_provision_login(
    request: Request,
    tenant_id: str,
    email: str = Form(...),
    password: str = Form(...),
):
    user, owner, err_resp = await _require_approved_owner(request)
    if err_resp or not user or not owner:
        return err_resp
    _, err_resp = await _active_tenant_or_flash(user, tenant_id, f"/owner/tenants/{tenant_id}")
    if err_resp:
        return err_resp
    if len(password or "") < 8:
        return redirect_with_flash(f"/owner/tenants/{tenant_id}", "error", "Password must be at least 8 characters.", "पासवर्ड कम से कम 8 अक्षरों का होना चाहिए।", user)
    try:
        await db.invoke_function(
            "auth-pin",
            {
                "action": "owner_provision_tenant_email_login",
                "tenant_id": tenant_id,
                "email": email.strip().lower(),
                "password": password,
            },
            user.access_token,
        )
    except SupabaseError as exc:
        return redirect_with_flash(f"/owner/tenants/{tenant_id}", "error", exc.message, exc.message_hi, user)
    return redirect_with_flash(f"/owner/tenants/{tenant_id}", "success", "Tenant Email login updated!", "किरायेदार का ईमेल लॉग इन अपडेट हो गया!", user)


@app.post("/owner/tenants/{tenant_id}/payments")
async def owner_log_tenant_payment(
    request: Request,
    tenant_id: str,
    billing_month: str = Form(...),
    amount_paid: str = Form(...),
    payment_method: str = Form(""),
    payment_date: str = Form(""),
    transaction_id: str = Form(""),
    screenshot_file: Optional[UploadFile] = File(None),
    reference_note: str = Form(""),
):
    user, owner, err_resp = await _require_approved_owner(request)
    if err_resp or not user or not owner:
        return err_resp
    try:
        if payment_method not in ("cash", "upi", "bank_transfer", "other"):
            return redirect_with_flash(f"/owner/tenants/{tenant_id}#log-payment", "error", "Please select a payment mode.", "कृपया भुगतान का तरीका चुनें।", user)
        paid_int = parse_whole_number(amount_paid, "Amount paid", minimum=1)
        tenant, err_resp = await _active_tenant_or_flash(user, tenant_id, f"/owner/tenants/{tenant_id}")
        if err_resp or not tenant:
            return err_resp

        txn_id = "" if payment_method == "cash" else transaction_id.strip()
        ss_path = None
        if payment_method != "cash":
            if not txn_id:
                return redirect_with_flash(f"/owner/tenants/{tenant_id}#log-payment", "error", "Transaction ID is required for non-cash payments.", "ऑनलाइन भुगतान के लिए ट्रांजैक्शन नंबर जरूरी है।", user)
            ss_path = await upload_optional_doc(user.access_token, f"{tenant_id}/payments/{uuid.uuid4().hex[:10]}", screenshot_file)

        await db.insert(
            "payments",
            user.access_token,
            {
                "tenant_id": tenant_id,
                "owner_id": user.user_id,
                "billing_month": billing_month.strip(),
                "expected_rent": int(float(tenant.get("monthly_rent") or 0)),
                "amount_paid": paid_int,
                "payment_method": payment_method,
                "payment_date": payment_date.strip() or today_ist_iso(),
                "transaction_id": txn_id,
                "screenshot_path": ss_path,
                "reference_note": reference_note.strip(),
                "logged_by_user_id": user.user_id,
                "logged_by_role": "owner",
            },
        )
    except (SupabaseError, ValueError) as exc:
        m_en, m_hi = _exc_bilingual(exc)
        return redirect_with_flash(f"/owner/tenants/{tenant_id}#log-payment", "error", m_en, m_hi, user)
    return redirect_with_flash(f"/owner/tenants/{tenant_id}#log-payment", "success", "Payment recorded!", "भुगतान दर्ज हो गया!", user)


@app.get("/owner/old-tenants", response_class=HTMLResponse)
async def owner_old_tenants_page(request: Request):
    user, owner = await _require_owner_profile(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    if not _owner_can_read(owner):
        return RedirectResponse(url="/owner", status_code=303)

    now_iso = datetime.now(timezone.utc).isoformat()
    old_tenants = await db.select(
        "tenants",
        user.access_token,
        {
            "select": "*",
            "owner_id": f"eq.{user.user_id}",
            "lifecycle_status": "eq.vacated",
            "retention_until": f"gt.{now_iso}",
            "order": "vacated_at.desc",
        },
    )
    badge = await _owner_pending_count(user)
    return render(
        request,
        "owner/old_tenants.html",
        user,
        user.lang,
        {
            "page_title": t("nav_old_tenants", user.lang),
            "active_nav": "old_tenants",
            "nav_badge": badge,
            "owner_approved": True,
            "old_tenants": old_tenants,
        },
    )


@app.post("/owner/tenants/{tenant_id}/vacate")
async def owner_set_vacate_notice(
    request: Request,
    tenant_id: str,
    vacate_date: str = Form(...),
    vacate_reason: str = Form(""),
):
    user, owner, err_resp = await _require_approved_owner(request)
    if err_resp or not user or not owner:
        return err_resp
    try:
        t_row = await db.select("tenants", user.access_token, {"id": f"eq.{tenant_id}", "select": "id,approval_status"}, single=True)
        if not t_row or t_row.get("approval_status") != "approved":
            return redirect_with_flash(
                f"/owner/tenants/{tenant_id}",
                "error",
                "Room vacate option is only available after the tenant profile is approved.",
                "कमरा खाली करने का विकल्प प्रोफ़ाइल मंज़ूर होने के बाद ही उपलब्ध होता है।",
                user,
            )
        await db.rpc(
            "set_vacate_notice",
            user.access_token,
            {"p_tenant_id": tenant_id, "p_vacate_date": vacate_date.strip(), "p_reason": vacate_reason.strip()},
        )
    except SupabaseError as exc:
        return redirect_with_flash(f"/owner/tenants/{tenant_id}", "error", exc.message, exc.message_hi, user)
    return redirect_with_flash(
        f"/owner/tenants/{tenant_id}",
        "success",
        "Vacate date set and tenant alerted!",
        "खाली करने की तिथि तय कर दी गई और किरायेदार को सूचना भेज दी गई!",
        user,
    )


@app.post("/owner/tenants/{tenant_id}/cancel-vacate")
async def owner_cancel_vacate_notice(request: Request, tenant_id: str):
    user, owner, err_resp = await _require_approved_owner(request)
    if err_resp or not user or not owner:
        return err_resp
    try:
        await db.rpc("cancel_vacate_notice", user.access_token, {"p_tenant_id": tenant_id})
    except SupabaseError as exc:
        return redirect_with_flash(f"/owner/tenants/{tenant_id}", "error", exc.message, exc.message_hi, user)
    return redirect_with_flash(f"/owner/tenants/{tenant_id}", "success", "Vacate notice cancelled.", "खाली करने की सूचना रद्द की गई।", user)


@app.post("/owner/tenants/{tenant_id}/confirm-vacate")
async def owner_confirm_vacate(request: Request, tenant_id: str):
    user, owner, err_resp = await _require_approved_owner(request)
    if err_resp or not user or not owner:
        return err_resp
    _, err_resp = await _active_tenant_or_flash(user, tenant_id, f"/owner/tenants/{tenant_id}")
    if err_resp:
        return err_resp
    try:
        await db.invoke_function(
            "auth-pin",
            {"action": "owner_confirm_vacate", "tenant_id": tenant_id},
            user.access_token,
        )
    except SupabaseError as exc:
        return redirect_with_flash(f"/owner/tenants/{tenant_id}", "error", exc.message, exc.message_hi, user)
    return redirect_with_flash(
        "/owner/old-tenants",
        "success",
        "Tenant vacated confirmed! Account deleted and record saved in Old Tenants for 6 months.",
        "कमरा खाली होने की पुष्टि हो गई! किरायेदार का लॉग इन हटा दिया गया और डेटा 6 महीने तक पुराने किरायेदार में सुरक्षित है।",
        user,
    )


@app.post("/owner/tenants/{tenant_id}/delete")
async def owner_delete_tenant(request: Request, tenant_id: str):
    user, owner, err_resp = await _require_approved_owner(request)
    if err_resp or not user or not owner:
        return err_resp
    try:
        await db.invoke_function(
            "auth-pin",
            {"action": "owner_delete_tenant", "tenant_id": tenant_id},
            user.access_token,
        )
    except SupabaseError as exc:
        return redirect_with_flash(f"/owner/tenants/{tenant_id}", "error", exc.message, exc.message_hi, user)
    return redirect_with_flash(
        "/owner",
        "success",
        "Tenant removed and login account deleted. (Admin retains backup for 2 weeks.)",
        "किरायेदार हटाया गया और उनका लॉग इन खाता डिलीट हो गया।",
        user,
    )


@app.post("/owner/payments/{payment_id}/review")
async def owner_review_payment(
    request: Request,
    payment_id: str,
    decision: str = Form(...),
    note: str = Form(""),
    redirect_to: str = Form("/owner/approvals"),
):
    user, owner, err_resp = await _require_approved_owner(request)
    if err_resp or not user or not owner:
        return err_resp
    target = safe_local_redirect(redirect_to, "/owner/approvals", ("/owner",))
    clean_note = note.strip()
    if decision == "reject" and not clean_note:
        return redirect_with_flash(target, "error", "Please enter a reason before rejecting a payment.", "भुगतान अस्वीकार करने से पहले कारण लिखना जरूरी है।", user)
    try:
        await db.rpc("owner_review_payment", user.access_token, {"p_payment_id": payment_id, "p_decision": decision, "p_note": clean_note})
    except SupabaseError as exc:
        return redirect_with_flash(target, "error", exc.message, exc.message_hi, user)
    msg_en = "Payment approved!" if decision == "approve" else "Payment rejected."
    msg_hi = "भुगतान मंज़ूर हो गया!" if decision == "approve" else "भुगतान अस्वीकार किया गया।"
    return redirect_with_flash(target, "success", msg_en, msg_hi, user)


@app.post("/owner/payments/{payment_id}/reverse")
async def owner_reverse_payment(
    request: Request,
    payment_id: str,
    reason: str = Form(...),
    redirect_to: str = Form("/owner/payments"),
):
    user, owner, err_resp = await _require_approved_owner(request)
    if err_resp or not user or not owner:
        return err_resp
    target = safe_local_redirect(redirect_to, "/owner/payments", ("/owner",))
    clean_reason = reason.strip()
    if not clean_reason:
        return redirect_with_flash(target, "error", "Please enter a reason before reversing a payment.", "भुगतान निरस्त करने से पहले कारण लिखना जरूरी है।", user)
    try:
        await db.rpc("owner_reverse_payment", user.access_token, {"p_payment_id": payment_id, "p_reason": clean_reason})
    except SupabaseError as exc:
        return redirect_with_flash(target, "error", exc.message, exc.message_hi, user)
    return redirect_with_flash(target, "success", "Payment reversed with audit log!", "भुगतान कारण सहित निरस्त हो गया!", user)


@app.post("/owner/payments/{payment_id}/update")
async def owner_update_payment(
    request: Request,
    payment_id: str,
    amount_paid: str = Form(""),
    payment_method: str = Form(""),
    redirect_to: str = Form("/owner/payments"),
):
    """Silent owner payment edits are disabled (K03): reject pending or reverse approved payments with a reason."""
    user, owner, err_resp = await _require_approved_owner(request)
    if err_resp or not user or not owner:
        return err_resp
    target = safe_local_redirect(redirect_to, "/owner/payments", ("/owner",))
    return redirect_with_flash(
        target,
        "error",
        "Payments cannot be edited silently. Reject pending or reverse approved payments with a reason.",
        "भुगतान को चुपचाप बदला नहीं जा सकता। लंबित भुगतान को अस्वीकार करें या मंज़ूर भुगतान को कारण सहित निरस्त करें।",
        user,
    )


@app.get("/owner/approvals", response_class=HTMLResponse)
async def owner_approvals_page(request: Request):
    user, owner = await _require_owner_profile(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    if not owner or owner.get("approval_status") != "approved":
        return RedirectResponse(url="/owner", status_code=303)

    tenants, pending_members, pending_cash_payments = await asyncio.gather(
        db.select(
            "tenants",
            user.access_token,
            {"select": "*", "owner_id": f"eq.{user.user_id}", "is_active": "eq.true", "lifecycle_status": "eq.active"},
        ),
        db.select(
            "household_members",
            user.access_token,
            {"is_active": "eq.true", "status": "in.(pending_add,pending_edit,pending_remove)", "order": "created_at.asc"},
        ),
        db.select(
            "payments",
            user.access_token,
            {"owner_id": f"eq.{user.user_id}", "approval_status": "eq.pending", "order": "created_at.asc"},
        ),
    )
    tenant_map = {item["id"]: item for item in tenants}
    pending_tenants = [item for item in tenants if item.get("approval_status") == "pending"]
    for pm in pending_members:
        t_info = tenant_map.get(pm["tenant_id"], {})
        pm["tenant_name"] = t_info.get("full_name", "")
        pm["tenant_room"] = t_info.get("room_number", "")
    for cp in pending_cash_payments:
        t_info = tenant_map.get(cp["tenant_id"], {})
        cp["tenant_name"] = t_info.get("full_name", "")
        cp["tenant_room"] = t_info.get("room_number", "")

    badge = len(pending_tenants) + len(pending_members) + len(pending_cash_payments)
    return render(
        request,
        "owner/approvals.html",
        user,
        user.lang,
        {
            "page_title": t("nav_approvals", user.lang),
            "active_nav": "approvals",
            "nav_badge": badge,
            "owner_approved": True,
            "pending_tenants": pending_tenants,
            "pending_members": pending_members,
            "pending_cash_payments": pending_cash_payments,
        },
    )


@app.get("/owner/payments", response_class=HTMLResponse)
async def owner_payments_page(
    request: Request,
    month: str = "",
    status: str = "all",
    q: str = "",
    page: int = 1,
):
    user, owner = await _require_owner_profile(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    if not _owner_can_read(owner):
        return RedirectResponse(url="/owner", status_code=303)
    billing_month = month.strip() or current_billing_month()
    page = max(1, page)
    p_limit = 25
    p_offset = (page - 1) * p_limit

    summary_rpc, payments_page_rpc, badge = await asyncio.gather(
        _safe_rpc(
            "get_owner_monthly_summary",
            user.access_token,
            {"p_month": billing_month, "p_search": q.strip(), "p_status": status.strip() or "all", "p_limit": 100, "p_offset": 0},
        ),
        _safe_rpc(
            "get_payments_page",
            user.access_token,
            {"p_month": billing_month, "p_status": status.strip() or "all", "p_search": q.strip(), "p_limit": p_limit, "p_offset": p_offset},
        ),
        _owner_pending_count(user),
    )

    if isinstance(summary_rpc, dict) and isinstance(summary_rpc.get("totals"), dict):
        totals = summary_rpc["totals"]
        summaries: List[Dict[str, Any]] = []
        for item in summary_rpc.get("tenants") or []:
            item["monthly_rent"] = float(item.get("curr_rent") or 0)
            item["paid"] = float(item.get("paid_curr") or 0)
            item["pending_cash"] = float(item.get("pending_curr") or 0)
            item["net_balance_due"] = float(item.get("net_balance_due") or 0)
            item["advance_balance"] = float(item.get("advance_balance") or 0)
            item["arrears_prior"] = float(item.get("arrears_prior") or 0)
            item["status"] = str(item.get("month_status") or "rent_not_set")
            summaries.append(item)
        total_expected = float(totals.get("total_expected_month") or 0)
        total_collected = float(totals.get("total_approved_collected_month") or 0)
        total_pending_month = float(totals.get("total_pending_month") or 0)
        total_outstanding = float(totals.get("total_outstanding") or 0)
        total_advance = float(totals.get("total_advance_credit") or 0)
        as_of_ist = str(summary_rpc.get("as_of_ist") or today_ist_iso())
    else:
        tenants, raw_pays = await asyncio.gather(
            db.select(
                "tenants",
                user.access_token,
                {"select": "id,full_name,room_number,tenant_code,monthly_rent", "owner_id": f"eq.{user.user_id}", "is_active": "eq.true", "lifecycle_status": "eq.active", "order": "room_number.asc,full_name.asc"},
            ),
            db.select(
                "payments",
                user.access_token,
                {"select": "tenant_id,amount_paid,approval_status", "owner_id": f"eq.{user.user_id}", "billing_month": f"eq.{billing_month}"},
            ),
        )
        paid_map: Dict[str, float] = {}
        pending_map: Dict[str, float] = {}
        for p in raw_pays:
            if p.get("approval_status") == "approved":
                paid_map[p["tenant_id"]] = paid_map.get(p["tenant_id"], 0.0) + float(p["amount_paid"])
            elif p.get("approval_status") == "pending":
                pending_map[p["tenant_id"]] = pending_map.get(p["tenant_id"], 0.0) + float(p["amount_paid"])
        total_expected = 0.0
        total_collected = 0.0
        total_pending_month = 0.0
        total_outstanding = 0.0
        total_advance = 0.0
        summaries = []
        for item in tenants:
            rent = float(item.get("monthly_rent") or 0)
            paid = paid_map.get(item["id"], 0.0)
            p_cash = pending_map.get(item["id"], 0.0)
            st, net_due, adv = _month_status_and_due(rent, paid, p_cash)
            total_expected += rent
            total_collected += paid
            total_pending_month += p_cash
            total_outstanding += net_due
            total_advance += adv
            summaries.append({**item, "paid": paid, "pending_cash": p_cash, "net_balance_due": net_due, "advance_balance": adv, "arrears_prior": 0.0, "status": st})
        as_of_ist = today_ist_iso()

    if isinstance(payments_page_rpc, dict) and "payments" in payments_page_rpc:
        month_payments = payments_page_rpc.get("payments") or []
        payments_total = int(payments_page_rpc.get("total_count") or len(month_payments))
    else:
        month_payments = await db.select(
            "payments",
            user.access_token,
            {"owner_id": f"eq.{user.user_id}", "billing_month": f"eq.{billing_month}", "order": "created_at.desc", "limit": str(p_limit)},
        )
        t_lookup = {s["id"]: s for s in summaries}
        for mp in month_payments:
            mp["tenant_name"] = t_lookup.get(mp.get("tenant_id", ""), {}).get("full_name", "-")
            mp["tenant_room"] = t_lookup.get(mp.get("tenant_id", ""), {}).get("room_number", "")
        payments_total = len(month_payments)

    return render(
        request,
        "owner/payments.html",
        user,
        user.lang,
        {
            "page_title": t("nav_payments", user.lang),
            "active_nav": "payments",
            "nav_badge": badge,
            "owner_approved": True,
            "billing_month": billing_month,
            "filter_status": status,
            "q": q,
            "total_expected": total_expected,
            "total_collected": total_collected,
            "total_pending_month": total_pending_month,
            "total_outstanding": total_outstanding,
            "total_advance": total_advance,
            "as_of_ist": as_of_ist,
            "tenant_summaries": summaries,
            "month_payments": month_payments,
            "payments_page": page,
            "payments_total": payments_total,
            "payments_total_pages": max(1, math.ceil(payments_total / p_limit)) if payments_total else 1,
        },
    )


@app.post("/owner/payments/log")
async def owner_payments_quick_log(
    request: Request,
    tenant_id: str = Form(...),
    billing_month: str = Form(...),
    amount_paid: str = Form(...),
    payment_method: str = Form(""),
    payment_date: str = Form(""),
    transaction_id: str = Form(""),
    screenshot_file: Optional[UploadFile] = File(None),
    reference_note: str = Form(""),
):
    user, owner, err_resp = await _require_approved_owner(request)
    if err_resp or not user or not owner:
        return err_resp
    try:
        if payment_method not in ("cash", "upi", "bank_transfer", "other"):
            return redirect_with_flash(f"/owner/payments?month={billing_month}", "error", "Please select a payment mode.", "कृपया भुगतान का तरीका चुनें।", user)
        paid_int = parse_whole_number(amount_paid, "Amount paid", minimum=1)
        tenant, err_resp = await _active_tenant_or_flash(user, tenant_id, f"/owner/payments?month={billing_month}")
        if err_resp or not tenant:
            return err_resp
        txn_id = "" if payment_method == "cash" else transaction_id.strip()
        ss_path = None
        if payment_method != "cash":
            if not txn_id:
                return redirect_with_flash(f"/owner/payments?month={billing_month}", "error", "Transaction ID is required for non-cash payments.", "ऑनलाइन भुगतान के लिए ट्रांजैक्शन नंबर जरूरी है।", user)
            ss_path = await upload_optional_doc(user.access_token, f"{tenant_id}/payments/{uuid.uuid4().hex[:10]}", screenshot_file)

        await db.insert(
            "payments",
            user.access_token,
            {
                "tenant_id": tenant_id,
                "owner_id": user.user_id,
                "billing_month": billing_month.strip(),
                "expected_rent": int(float(tenant.get("monthly_rent") or 0)),
                "amount_paid": paid_int,
                "payment_method": payment_method,
                "payment_date": payment_date.strip() or today_ist_iso(),
                "transaction_id": txn_id,
                "screenshot_path": ss_path,
                "reference_note": reference_note.strip(),
                "logged_by_user_id": user.user_id,
                "logged_by_role": "owner",
            },
        )
    except (SupabaseError, ValueError) as exc:
        m_en, m_hi = _exc_bilingual(exc)
        return redirect_with_flash(f"/owner/payments?month={billing_month}", "error", m_en, m_hi, user)
    return redirect_with_flash(f"/owner/payments?month={billing_month}", "success", "Payment saved!", "भुगतान दर्ज हो गया!", user)


@app.get("/owner/settings", response_class=HTMLResponse)
async def owner_settings_page(request: Request):
    user, owner = await _require_owner_profile(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    if not owner or owner.get("approval_status") != "approved":
        return RedirectResponse(url="/owner", status_code=303)
    badge = await _owner_pending_count(user)
    return render(
        request,
        "owner/settings.html",
        user,
        user.lang,
        {"page_title": "Settings", "active_nav": "settings", "nav_badge": badge, "owner_approved": True, "owner": owner},
    )


@app.post("/owner/settings")
async def owner_settings_save(
    request: Request,
    full_name: str = Form(...),
    phone: str = Form(...),
    property_name: str = Form("Rental Property"),
    property_address: str = Form(""),
):
    user, owner, err_resp = await _require_approved_owner(request)
    if err_resp or not user or not owner:
        return err_resp
    clean_name = full_name.strip()
    clean_prop = property_name.strip() or "Rental Property"
    clean_addr = property_address.strip()
    fd = {"full_name": clean_name, "phone": phone.strip(), "property_name": clean_prop, "property_address": clean_addr}
    clean_phone = normalize_phone(phone)
    if len(clean_phone) != 10:
        badge = await _owner_pending_count(user)
        msg = "सही 10 अंकों का मोबाइल नंबर डालें।" if user.lang == "hi" else "Enter a valid 10-digit phone number."
        return render(request, "owner/settings.html", user, user.lang, {"page_title": "Settings", "active_nav": "settings", "nav_badge": badge, "owner_approved": True, "owner": owner, "form_data": fd, "flash": {"kind": "error", "text": msg}}, status_code=422)
    needs_approval = clean_name != owner.get("full_name", "") or clean_phone != owner.get("phone", "")
    changed = (
        needs_approval
        or clean_prop != owner.get("property_name", "")
        or clean_addr != owner.get("property_address", "")
    )
    try:
        await db.update(
            "owners",
            user.access_token,
            {"id": f"eq.{user.user_id}"},
            {
                "full_name": clean_name,
                "phone": clean_phone,
                "property_name": clean_prop,
                "property_address": clean_addr,
            },
            returning=False,
        )
    except SupabaseError as exc:
        badge = await _owner_pending_count(user)
        msg = exc.message_hi if user.lang == "hi" else exc.message
        return render(request, "owner/settings.html", user, user.lang, {"page_title": "Settings", "active_nav": "settings", "nav_badge": badge, "owner_approved": True, "owner": owner, "form_data": fd, "flash": {"kind": "error", "text": msg}}, status_code=422)
    if changed and not needs_approval:
        return redirect_with_flash("/owner/settings", "success", "Profile saved.", "प्रोफ़ाइल सेव हो गई।", user)
    if changed:
        return redirect_with_flash(
            "/owner",
            "info",
            "Owner profile updated! Waiting for Admin approval.",
            "मालिक की प्रोफ़ाइल अपडेट हो गई! एडमिन की मंज़ूरी की प्रतीक्षा है।",
            user,
        )
    return redirect_with_flash("/owner/settings", "success", "Owner profile unchanged.", "प्रोफ़ाइल सेव है।", user)


@app.post("/change-password")
async def change_user_password(
    request: Request,
    current_password: str = Form(...),
    new_password: str = Form(...),
):
    user = await get_current_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    target = "/owner/settings" if user.role == "owner" else "/tenant"
    if len(new_password or "") < 8:
        return redirect_with_flash(target, "error", "New password must be at least 8 characters.", "नया पासवर्ड कम से कम 8 अक्षरों का होना चाहिए।", user)
    try:
        await db.invoke_function(
            "auth-pin",
            {"action": "change_password", "current_password": current_password, "new_password": new_password},
            user.access_token,
        )
    except SupabaseError as exc:
        return redirect_with_flash(target, "error", exc.message, exc.message_hi, user)
    return redirect_with_flash(target, "success", "Password changed successfully!", "पासवर्ड सफलतापूर्वक बदल दिया गया!", user)


# ---------------------------------------------------------------------------
# Tenant Routes
# ---------------------------------------------------------------------------

async def _require_tenant(request: Request) -> Optional[CurrentUser]:
    user = await get_current_user(request)
    if not user or user.role != "tenant":
        return None
    return user


async def _load_tenant_and_owner(user: CurrentUser):
    tenant = await db.select("tenants", user.access_token, {"auth_user_id": f"eq.{user.user_id}"}, single=True)
    owner = None
    unread_count = 0
    if tenant:
        owner, unread = await asyncio.gather(
            db.select("owners", user.access_token, {"id": f"eq.{tenant['owner_id']}"}, single=True),
            db.select(
                "notifications",
                user.access_token,
                {"tenant_id": f"eq.{tenant['id']}", "is_read": "eq.false", "select": "id"},
            ),
        )
        unread_count = len(unread)
    else:
        auth_user = await db.get_auth_user(user.access_token)
        meta_owner_id = (auth_user.get("user_metadata") or {}).get("owner_id")
        if meta_owner_id:
            owner = await db.select("owners", user.access_token, {"id": f"eq.{meta_owner_id}"}, single=True)
        if not owner:
            owners = await db.select("owners", user.access_token, {"approval_status": "eq.approved", "limit": "1"})
            owner = owners[0] if owners else None
    return tenant, owner, unread_count


@app.get("/tenant", response_class=HTMLResponse)
async def tenant_dashboard(request: Request):
    user = await _require_tenant(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)

    tenant, owner, unread_count = await _load_tenant_and_owner(user)
    if not tenant:
        auth_user = await db.get_auth_user(user.access_token)
        default_name = (auth_user.get("user_metadata") or {}).get("full_name", "")
        return render(
            request,
            "tenant/onboarding.html",
            user,
            user.lang,
            {
                "page_title": "Complete Profile",
                "has_tenant_profile": False,
                "tenant": None,
                "owner": owner,
                "default_name": default_name,
            },
        )

    month = current_billing_month()
    unread_notifications, payments, ledger_rpc = await asyncio.gather(
        db.select(
            "notifications",
            user.access_token,
            {"tenant_id": f"eq.{tenant['id']}", "is_read": "eq.false", "order": "created_at.desc"},
        ),
        db.select(
            "payments",
            user.access_token,
            {"tenant_id": f"eq.{tenant['id']}", "billing_month": f"eq.{month}", "select": "amount_paid,approval_status"},
        ),
        _safe_rpc("get_tenant_ledger", user.access_token, {"p_tenant_id": tenant["id"], "p_month": month}),
    )
    if isinstance(ledger_rpc, dict) and "net_balance_due" in ledger_rpc:
        ledger = ledger_rpc
        paid_this_month = float(ledger.get("current_month_approved_paid") or 0)
        pending_cash_month = float(ledger.get("total_pending_all") or ledger.get("current_month_pending") or 0)
        month_status = str(ledger.get("month_status") or "rent_not_set")
    else:
        paid_this_month = sum(float(p["amount_paid"]) for p in payments if p.get("approval_status") == "approved")
        pending_cash_month = sum(float(p["amount_paid"]) for p in payments if p.get("approval_status") == "pending")
        rent = float(tenant.get("monthly_rent") or 0)
        month_status, net_due, adv = _month_status_and_due(rent, paid_this_month, pending_cash_month)
        ledger = {
            "billing_month": month,
            "rent_status": "not_set" if rent <= 0 else "set",
            "current_month_rent": rent,
            "effective_rent_today": rent,
            "arrears_prior": 0.0,
            "current_month_approved_paid": paid_this_month,
            "current_month_pending": pending_cash_month,
            "total_pending_all": pending_cash_month,
            "net_balance_due": net_due,
            "advance_balance": adv,
            "month_status": month_status,
            "is_overdue": False,
            "as_of_ist": today_ist_iso(),
        }

    return render(
        request,
        "tenant/dashboard.html",
        user,
        user.lang,
        {
            "page_title": t("nav_dashboard", user.lang),
            "active_nav": "dashboard",
            "nav_badge": unread_count,
            "has_tenant_profile": True,
            "tenant": tenant,
            "owner": owner,
            "unread_notifications": unread_notifications,
            "paid_this_month": paid_this_month,
            "pending_cash_month": pending_cash_month,
            "month_status": month_status,
            "ledger": ledger,
        },
    )


@app.get("/tenant/profile/edit", response_class=HTMLResponse)
async def tenant_edit_profile_page(request: Request):
    user = await _require_tenant(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    tenant, owner, unread_count = await _load_tenant_and_owner(user)
    return render(
        request,
        "tenant/onboarding.html",
        user,
        user.lang,
        {
            "page_title": t("edit", user.lang),
            "active_nav": "dashboard",
            "nav_badge": unread_count,
            "has_tenant_profile": bool(tenant),
            "tenant": tenant,
            "owner": owner,
            "default_name": "",
        },
    )


@app.post("/tenant/profile")
async def tenant_save_profile(request: Request):
    user = await _require_tenant(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)

    form = await request.form()
    full_name = str(form.get("full_name", "")).strip()
    room_number = str(form.get("room_number", "")).strip()
    hometown = str(form.get("hometown", "")).strip()
    last_location = str(form.get("last_location", "")).strip()
    primary_id_type = str(form.get("primary_id_type", "aadhaar")).strip().lower() or "aadhaar"
    primary_id_number = str(form.get("primary_id_number", "") or form.get("aadhaar_number", "")).strip()
    aadhaar_file = form.get("aadhaar_file")
    secondary_id_type = str(form.get("secondary_id_type", "")).strip()
    secondary_id_number = str(form.get("secondary_id_number", "")).strip()
    secondary_id_file = form.get("secondary_id_file")
    emergency_contact_name = str(form.get("emergency_contact_name", "")).strip()
    emergency_contact_relation = str(form.get("emergency_contact_relation", "")).strip()
    emergency_contact_phone = str(form.get("emergency_contact_phone", ""))
    consent_ok = str(form.get("consent_accepted", "")).strip() in ("1", "true", "on")
    idem_key = str(form.get("idempotency_key", "")).strip() or uuid.uuid4().hex

    existing, owner, unread_count = await _load_tenant_and_owner(user)
    if not owner:
        return redirect_with_flash("/tenant", "error", "Owner account not found.", "मालिक खाता नहीं मिला।", user)

    fd = {
        "full_name": full_name,
        "room_number": room_number,
        "hometown": hometown,
        "last_location": last_location,
        "primary_id_type": primary_id_type,
        "primary_id_number": primary_id_number,
        "secondary_id_type": secondary_id_type,
        "secondary_id_number": secondary_id_number,
        "emergency_contact_name": emergency_contact_name,
        "emergency_contact_relation": emergency_contact_relation,
        "emergency_contact_phone": emergency_contact_phone.strip(),
        "num_co_residents": str(form.get("num_co_residents", "")).strip(),
        "co_residents": extract_coresident_form_rows(form),
        "consent_accepted": consent_ok,
        "idempotency_key": idem_key,
    }

    def _sticky_profile_err(msg_en: str, msg_hi: str = "") -> HTMLResponse:
        text = (msg_hi or msg_en) if user.lang == "hi" else msg_en
        return render(
            request,
            "tenant/onboarding.html",
            user,
            user.lang,
            {
                "page_title": t("edit", user.lang) if existing else t("nav_dashboard", user.lang),
                "active_nav": "dashboard",
                "nav_badge": unread_count,
                "has_tenant_profile": bool(existing),
                "tenant": existing,
                "owner": owner,
                "default_name": full_name,
                "form_data": fd,
                "flash": {"kind": "error", "text": text},
            },
            status_code=422,
        )

    try:
        clean_id_type, clean_id_num = validate_primary_id(primary_id_type, primary_id_number)
    except ValueError as id_err:
        return _sticky_profile_err(str(id_err), str(id_err))

    em_phone = normalize_phone(emergency_contact_phone)
    if len(em_phone) != 10:
        return _sticky_profile_err("Emergency mobile must be 10 digits.", "आपातकालीन मोबाइल 10 अंकों का होना चाहिए।")

    if not existing and not consent_ok:
        return _sticky_profile_err(
            "Please accept the Privacy & Data Consent notice before submitting.",
            "सबमिट करने से पहले कृपया गोपनीयता और डेटा सहमति स्वीकार करें।",
        )

    try:
        co_residents: List[Dict[str, Any]] = []
        if not existing:
            co_residents = await parse_and_validate_coresidents(form, require_files=True)

        a_processed = None
        if isinstance(aadhaar_file, (UploadFile, StarletteUploadFile)) and aadhaar_file.filename:
            raw_a = await aadhaar_file.read()
            if raw_a:
                a_processed = process_id_upload(raw_a, aadhaar_file.content_type or "", aadhaar_file.filename)
        elif not existing:
            return _sticky_profile_err(
                "Approved ID upload (JPG or PDF, max 2 MB) is required.",
                "पहचान पत्र अपलोड (JPG या PDF, अधिकतम 2 MB) जरूरी है।",
            )

        s_processed = None
        if isinstance(secondary_id_file, (UploadFile, StarletteUploadFile)) and secondary_id_file.filename:
            raw_s = await secondary_id_file.read()
            if raw_s:
                s_processed = process_id_upload(raw_s, secondary_id_file.content_type or "", secondary_id_file.filename)
    except ValueError as v_err:
        return _sticky_profile_err(str(v_err), str(v_err))

    try:
        if existing:
            tid = existing["id"]
            updates: Dict[str, Any] = {
                "full_name": full_name,
                "room_number": room_number,
                "hometown": hometown,
                "last_location": last_location,
                "primary_id_type": clean_id_type,
                "primary_id_number": clean_id_num,
                "aadhaar_number": clean_id_num if clean_id_type == "aadhaar" else None,
                "secondary_id_type": secondary_id_type or None,
                "secondary_id_number": secondary_id_number,
                "emergency_contact_name": emergency_contact_name,
                "emergency_contact_relation": emergency_contact_relation,
                "emergency_contact_phone": em_phone,
            }
            if a_processed:
                b, ct, ext = a_processed
                p_doc = await db.upload_file("tenant-docs", f"{tid}/primary_{uuid.uuid4().hex[:8]}.{ext}", user.access_token, b, ct)
                updates["primary_id_doc_path"] = p_doc
                if clean_id_type == "aadhaar":
                    updates["aadhaar_doc_path"] = p_doc
            if s_processed:
                b, ct, ext = s_processed
                updates["secondary_id_doc_path"] = await db.upload_file("tenant-docs", f"{tid}/secondary_{uuid.uuid4().hex[:8]}.{ext}", user.access_token, b, ct)
            await db.update("tenants", user.access_token, {"id": f"eq.{tid}"}, updates, returning=False)
        else:
            auth_user = await db.get_auth_user(user.access_token)
            phone = (auth_user.get("user_metadata") or {}).get("phone")
            auth_email = str(auth_user.get("email") or "").strip().lower()
            if not phone and auth_email.endswith("@kirayasetu.in"):
                phone = auth_email.split("@")[0]
            real_email = auth_email if (auth_email and not auth_email.endswith("@kirayasetu.in")) else (user.email or None)

            staged_paths: List[str] = []
            committed = False
            try:
                stage_prefix = f"staging/{user.user_id}/{idem_key}"
                b, ct, ext = a_processed  # type: ignore[misc]
                p_doc_path = await db.upload_file("tenant-docs", f"{stage_prefix}/primary_{uuid.uuid4().hex[:8]}.{ext}", user.access_token, b, ct)
                staged_paths.append(p_doc_path)
                s_doc_path: Optional[str] = None
                if s_processed:
                    sb, sct, sext = s_processed
                    s_doc_path = await db.upload_file("tenant-docs", f"{stage_prefix}/secondary_{uuid.uuid4().hex[:8]}.{sext}", user.access_token, sb, sct)
                    staged_paths.append(s_doc_path)

                staged_members: List[Dict[str, Any]] = []
                for idx, cr in enumerate(co_residents):
                    m_doc_path = ""
                    if cr["file"]:
                        mb, mct, mext = cr["file"]
                        m_doc_path = await db.upload_file(
                            "tenant-docs",
                            f"{stage_prefix}/member_{idx}_{uuid.uuid4().hex[:8]}.{mext}",
                            user.access_token,
                            mb,
                            mct,
                        )
                        staged_paths.append(m_doc_path)
                    staged_members.append(
                        {
                            "full_name": cr["full_name"],
                            "relation": cr["relation"],
                            "age": cr["age"],
                            "id_type": cr["id_type"],
                            "id_number": cr["id_number"],
                            "id_doc_path": m_doc_path,
                        }
                    )

                await db.rpc(
                    "submit_tenant_onboarding_atomic",
                    user.access_token,
                    {
                        "p_owner_id": owner["id"],
                        "p_full_name": full_name,
                        "p_room_number": room_number,
                        "p_phone": phone,
                        "p_email": real_email,
                        "p_hometown": hometown,
                        "p_last_location": last_location,
                        "p_primary_id_type": clean_id_type,
                        "p_primary_id_number": clean_id_num,
                        "p_primary_id_doc_path": p_doc_path,
                        "p_secondary_id_type": secondary_id_type or None,
                        "p_secondary_id_number": secondary_id_number,
                        "p_secondary_id_doc_path": s_doc_path,
                        "p_emergency_contact_name": emergency_contact_name,
                        "p_emergency_contact_relation": emergency_contact_relation,
                        "p_emergency_contact_phone": em_phone,
                        "p_preferred_language": user.lang,
                        "p_co_residents": staged_members,
                        "p_consent_accepted": True,
                        "p_privacy_notice_version": PRIVACY_NOTICE_VERSION,
                        "p_idempotency_key": idem_key,
                    },
                )
                committed = True
            except Exception:
                if not committed:
                    await _cleanup_abandoned_uploads(staged_paths, user.access_token)
                raise
    except SupabaseError as exc:
        return _sticky_profile_err(exc.message, exc.message_hi)

    return redirect_with_flash(
        "/tenant",
        "success",
        "Profile submitted for Owner approval!",
        "आपकी प्रोफ़ाइल मालिक की मंज़ूरी के लिए भेज दी गई है!",
        user,
    )


@app.get("/tenant/members", response_class=HTMLResponse)
async def tenant_members_page(request: Request):
    user = await _require_tenant(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    tenant, owner, unread_count = await _load_tenant_and_owner(user)
    if not tenant:
        return RedirectResponse(url="/tenant", status_code=303)

    members = await db.select(
        "household_members",
        user.access_token,
        {"tenant_id": f"eq.{tenant['id']}", "is_active": "eq.true", "order": "created_at.asc"},
    )
    return render(
        request,
        "tenant/members.html",
        user,
        user.lang,
        {
            "page_title": t("nav_members", user.lang),
            "active_nav": "members",
            "nav_badge": unread_count,
            "has_tenant_profile": True,
            "tenant": tenant,
            "owner": owner,
            "members": members,
        },
    )


@app.post("/tenant/members")
async def tenant_add_member(
    request: Request,
    full_name: str = Form(...),
    relation: str = Form(...),
    age: str = Form(""),
    id_type: str = Form(...),
    id_number: str = Form(...),
    id_file: UploadFile = File(...),
):
    user = await _require_tenant(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    tenant, _, _ = await _load_tenant_and_owner(user)
    if not tenant:
        return RedirectResponse(url="/tenant", status_code=303)

    try:
        parsed_age = parse_whole_number(age, "Age", minimum=0, maximum=120) if age.strip() else None
        raw = await id_file.read()
        b, ct, ext = process_id_upload(raw, id_file.content_type or "", id_file.filename or "")
        member = await db.insert(
            "household_members",
            user.access_token,
            {
                "tenant_id": tenant["id"],
                "full_name": full_name.strip(),
                "relation": relation.strip(),
                "age": parsed_age,
                "id_type": id_type,
                "id_number": id_number.strip(),
                "status": "pending_add",
            },
        )
        doc_path = await db.upload_file("tenant-docs", f"{tenant['id']}/members/{member['id']}_{uuid.uuid4().hex[:8]}.{ext}", user.access_token, b, ct)
        await db.update("household_members", user.access_token, {"id": f"eq.{member['id']}"}, {"id_doc_path": doc_path}, returning=False)
    except (SupabaseError, ValueError) as exc:
        return redirect_with_flash("/tenant/members", "error", str(exc), str(exc), user)

    return redirect_with_flash("/tenant/members", "success", "Sent to Owner for approval!", "मालिक की मंज़ूरी के लिए भेजा गया!", user)


@app.post("/tenant/members/{member_id}/edit")
async def tenant_edit_member(
    request: Request,
    member_id: str,
    full_name: str = Form(...),
    relation: str = Form(...),
    age: str = Form(""),
    id_type: str = Form(...),
    id_number: str = Form(...),
    id_file: Optional[UploadFile] = File(None),
):
    user = await _require_tenant(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    tenant, _, _ = await _load_tenant_and_owner(user)
    if not tenant:
        return RedirectResponse(url="/tenant", status_code=303)

    try:
        parsed_age = parse_whole_number(age, "Age", minimum=0, maximum=120) if age.strip() else None
        proposed: Dict[str, Any] = {
            "full_name": full_name.strip(),
            "relation": relation.strip(),
            "age": str(parsed_age) if parsed_age is not None else None,
            "id_type": id_type,
            "id_number": id_number.strip(),
        }
        doc_path = await upload_optional_doc(
            user.access_token,
            f"{tenant['id']}/members/{member_id}_edit_{uuid.uuid4().hex[:8]}",
            id_file,
        )
        if doc_path:
            proposed["id_doc_path"] = doc_path

        await db.update(
            "household_members",
            user.access_token,
            {"id": f"eq.{member_id}"},
            {"status": "pending_edit", "pending_payload": proposed},
            returning=False,
        )
    except (SupabaseError, ValueError) as exc:
        return redirect_with_flash("/tenant/members", "error", str(exc), str(exc), user)

    return redirect_with_flash("/tenant/members", "success", "Changes sent to Owner for approval!", "बदलाव मालिक की मंज़ूरी के लिए भेज दिए गए हैं!", user)


@app.post("/tenant/members/{member_id}/request-remove")
async def tenant_request_remove_member(request: Request, member_id: str):
    user = await _require_tenant(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    try:
        await db.update(
            "household_members",
            user.access_token,
            {"id": f"eq.{member_id}"},
            {"status": "pending_remove"},
            returning=False,
        )
    except SupabaseError as exc:
        return redirect_with_flash("/tenant/members", "error", exc.message, exc.message_hi, user)
    return redirect_with_flash("/tenant/members", "success", "Removal request sent to Owner!", "हटाने का अनुरोध मालिक को भेज दिया गया!", user)


@app.get("/tenant/payments", response_class=HTMLResponse)
async def tenant_payments_page(
    request: Request,
    page: int = 1,
    month: str = "",
    status: str = "all",
    replaces: str = "",
):
    user = await _require_tenant(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    tenant, _, unread_count = await _load_tenant_and_owner(user)
    if not tenant:
        return RedirectResponse(url="/tenant", status_code=303)

    page = max(1, page)
    p_limit = 25
    p_offset = (page - 1) * p_limit
    curr_m = current_billing_month()

    payments_page_rpc, ledger_rpc = await asyncio.gather(
        _safe_rpc(
            "get_payments_page",
            user.access_token,
            {"p_tenant_id": tenant["id"], "p_month": month.strip() or None, "p_status": status.strip() or "all", "p_limit": p_limit, "p_offset": p_offset},
        ),
        _safe_rpc("get_tenant_ledger", user.access_token, {"p_tenant_id": tenant["id"], "p_month": month.strip() or curr_m}),
    )

    if isinstance(payments_page_rpc, dict) and "payments" in payments_page_rpc:
        payments = payments_page_rpc.get("payments") or []
        payments_total = int(payments_page_rpc.get("total_count") or len(payments))
    else:
        payments = await db.select(
            "payments",
            user.access_token,
            {"tenant_id": f"eq.{tenant['id']}", "order": "created_at.desc", "limit": str(p_limit)},
        )
        payments_total = len(payments)

    for p in payments:
        p["seconds_remaining"] = payment_seconds_remaining(p)
        p["can_edit"] = can_edit_payment(p, "tenant", user.user_id)

    if isinstance(ledger_rpc, dict) and "net_balance_due" in ledger_rpc:
        ledger = ledger_rpc
    else:
        rent_v = float(tenant.get("monthly_rent") or 0)
        paid_c = sum(float(p["amount_paid"]) for p in payments if p.get("billing_month") == curr_m and p.get("approval_status") == "approved")
        pend_c = sum(float(p["amount_paid"]) for p in payments if p.get("billing_month") == curr_m and p.get("approval_status") == "pending")
        st_m, net_due, adv = _month_status_and_due(rent_v, paid_c, pend_c)
        ledger = {
            "billing_month": curr_m,
            "rent_status": "not_set" if rent_v <= 0 else "set",
            "current_month_rent": rent_v,
            "effective_rent_today": rent_v,
            "arrears_prior": 0.0,
            "current_month_approved_paid": paid_c,
            "current_month_pending": pend_c,
            "net_balance_due": net_due,
            "advance_balance": adv,
            "month_status": st_m,
            "as_of_ist": today_ist_iso(),
        }

    suggested_amount = int(round(float(ledger.get("net_balance_due") or 0))) if float(ledger.get("net_balance_due") or 0) > 0 else ""

    return render(
        request,
        "tenant/payments.html",
        user,
        user.lang,
        {
            "page_title": t("nav_payments", user.lang),
            "active_nav": "payments",
            "nav_badge": unread_count,
            "has_tenant_profile": True,
            "tenant": tenant,
            "payments": payments,
            "payments_page": page,
            "payments_total": payments_total,
            "payments_total_pages": max(1, math.ceil(payments_total / p_limit)) if payments_total else 1,
            "filter_month": month,
            "filter_status": status,
            "replaces_id": replaces.strip(),
            "ledger": ledger,
            "suggested_amount": suggested_amount,
        },
    )


@app.post("/tenant/payments")
async def tenant_log_payment(
    request: Request,
    billing_month: str = Form(...),
    amount_paid: str = Form(...),
    payment_method: str = Form(""),
    payment_date: str = Form(""),
    transaction_id: str = Form(""),
    screenshot_file: Optional[UploadFile] = File(None),
    reference_note: str = Form(""),
    replaces_payment_id: str = Form(""),
):
    user = await _require_tenant(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    tenant, _, _ = await _load_tenant_and_owner(user)
    if not tenant:
        return RedirectResponse(url="/tenant", status_code=303)

    try:
        if payment_method not in ("cash", "upi", "bank_transfer", "other"):
            return redirect_with_flash("/tenant/payments", "error", "Please select a payment mode.", "कृपया भुगतान का तरीका चुनें।", user)
        paid_int = parse_whole_number(amount_paid, "Amount paid", minimum=1)
        if payment_method == "cash":
            txn_id = ""
            ss_path = None
        else:
            txn_id = transaction_id.strip()
            if not txn_id:
                return redirect_with_flash("/tenant/payments", "error", "Transaction ID is compulsory for non-cash payments.", "ऑनलाइन भुगतान के लिए ट्रांजैक्शन नंबर जरूरी है।", user)
            if not screenshot_file or not screenshot_file.filename:
                return redirect_with_flash("/tenant/payments", "error", "Payment screenshot (JPG or PDF, max 2 MB) is compulsory.", "भुगतान का स्क्रीनशॉट (JPG या PDF, अधिकतम 2 MB) अपलोड करना जरूरी है।", user)
            ss_path = await upload_optional_doc(user.access_token, f"{tenant['id']}/payments/{uuid.uuid4().hex[:10]}", screenshot_file)
            if not ss_path:
                return redirect_with_flash("/tenant/payments", "error", "Payment screenshot is required.", "भुगतान स्क्रीनशॉट जरूरी है।", user)

        insert_payload: Dict[str, Any] = {
            "tenant_id": tenant["id"],
            "owner_id": tenant["owner_id"],
            "billing_month": billing_month.strip(),
            "expected_rent": int(float(tenant.get("monthly_rent") or 0)),
            "amount_paid": paid_int,
            "payment_method": payment_method,
            "payment_date": payment_date.strip() or today_ist_iso(),
            "transaction_id": txn_id,
            "screenshot_path": ss_path,
            "reference_note": reference_note.strip(),
            "logged_by_user_id": user.user_id,
            "logged_by_role": "tenant",
        }
        if replaces_payment_id.strip():
            insert_payload["replaces_payment_id"] = replaces_payment_id.strip()

        await db.insert("payments", user.access_token, insert_payload)
    except (SupabaseError, ValueError) as exc:
        m_en, m_hi = _exc_bilingual(exc)
        return redirect_with_flash("/tenant/payments", "error", m_en, m_hi, user)

    return redirect_with_flash(
        "/tenant/payments",
        "success",
        "Payment logged (Pending Owner approval). You can edit it for 18 minutes.",
        "भुगतान दर्ज हो गया (मालिक की मंज़ूरी तक लंबित)। आप अगले 18 मिनट तक इसे बदल सकते हैं।",
        user,
    )


@app.post("/tenant/payments/{payment_id}/edit")
async def tenant_edit_payment(
    request: Request,
    payment_id: str,
    amount_paid: str = Form(...),
    payment_method: str = Form("cash"),
    transaction_id: str = Form(""),
    screenshot_file: Optional[UploadFile] = File(None),
    reference_note: str = Form(""),
):
    user = await _require_tenant(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)

    try:
        paid_int = parse_whole_number(amount_paid, "Amount paid", minimum=1)
        existing = await db.select("payments", user.access_token, {"id": f"eq.{payment_id}"}, single=True)
        if not existing or not can_edit_payment(existing, "tenant", user.user_id) or existing.get("approval_status") == "rejected":
            return redirect_with_flash(
                "/tenant/payments",
                "error",
                "18-minute edit window has ended. Only the Owner can update this payment.",
                "18 मिनट का समय पूरा हो चुका है। अब केवल मकान मालिक ही इसे बदल सकते हैं।",
                user,
            )

        updates: Dict[str, Any] = {
            "amount_paid": paid_int,
            "payment_method": payment_method,
            "reference_note": reference_note.strip(),
        }
        if payment_method == "cash":
            updates["transaction_id"] = ""
            updates["screenshot_path"] = None
        else:
            txn_id = transaction_id.strip()
            if not txn_id:
                return redirect_with_flash("/tenant/payments", "error", "Transaction ID is compulsory for non-cash payments.", "ऑनलाइन भुगतान के लिए ट्रांजैक्शन नंबर जरूरी है।", user)
            new_ss = await upload_optional_doc(user.access_token, f"{existing['tenant_id']}/payments/{uuid.uuid4().hex[:10]}", screenshot_file)
            final_ss = new_ss or existing.get("screenshot_path")
            if not final_ss:
                return redirect_with_flash("/tenant/payments", "error", "Payment screenshot (JPG or PDF, max 2 MB) is compulsory.", "भुगतान स्क्रीनशॉट (JPG या PDF, अधिकतम 2 MB) जरूरी है।", user)
            updates["transaction_id"] = txn_id
            updates["screenshot_path"] = final_ss

        await db.update("payments", user.access_token, {"id": f"eq.{payment_id}"}, updates, returning=False)
    except (SupabaseError, ValueError) as exc:
        m_en, m_hi = _exc_bilingual(exc)
        return redirect_with_flash("/tenant/payments", "error", m_en, m_hi, user)

    return redirect_with_flash("/tenant/payments", "success", "Payment updated!", "भुगतान सुधार दिया गया!", user)


@app.get("/tenant/notifications", response_class=HTMLResponse)
async def tenant_notifications_page(request: Request):
    user = await _require_tenant(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    tenant, _, unread_count = await _load_tenant_and_owner(user)
    if not tenant:
        return RedirectResponse(url="/tenant", status_code=303)

    notifications = await db.select(
        "notifications",
        user.access_token,
        {"tenant_id": f"eq.{tenant['id']}", "order": "created_at.desc", "limit": "50"},
    )
    return render(
        request,
        "tenant/notifications.html",
        user,
        user.lang,
        {
            "page_title": t("nav_notifications", user.lang),
            "active_nav": "notifications",
            "nav_badge": unread_count,
            "has_tenant_profile": True,
            "notifications": notifications,
        },
    )


@app.post("/tenant/notifications/{notif_id}/read")
async def tenant_mark_notification_read(request: Request, notif_id: str):
    user = await _require_tenant(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    referer = request.headers.get("referer", "")
    target = "/tenant/notifications" if "/notifications" in referer else "/tenant"
    try:
        await db.update("notifications", user.access_token, {"id": f"eq.{notif_id}"}, {"is_read": True}, returning=False)
    except SupabaseError:
        pass
    return RedirectResponse(url=target, status_code=303)


@app.post("/tenant/vacate")
async def tenant_request_vacate(
    request: Request,
    vacate_date: str = Form(...),
    vacate_reason: str = Form(""),
):
    user = await _require_tenant(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    tenant, _, _ = await _load_tenant_and_owner(user)
    if not tenant:
        return RedirectResponse(url="/tenant", status_code=303)
    if tenant.get("approval_status") != "approved":
        return redirect_with_flash(
            "/tenant",
            "error",
            "Room vacate option is only available after your profile is approved.",
            "कमरा खाली करने का विकल्प आपकी प्रोफ़ाइल मंज़ूर होने के बाद ही उपलब्ध होगा।",
            user,
        )
    try:
        await db.rpc(
            "set_vacate_notice",
            user.access_token,
            {"p_tenant_id": tenant["id"], "p_vacate_date": vacate_date.strip(), "p_reason": vacate_reason.strip()},
        )
    except SupabaseError as exc:
        return redirect_with_flash("/tenant", "error", exc.message, exc.message_hi, user)
    return redirect_with_flash(
        "/tenant",
        "success",
        "Vacate notice sent to Owner!",
        "कमरा खाली करने की सूचना मकान मालिक को भेज दी गई!",
        user,
    )


@app.post("/tenant/cancel-vacate")
async def tenant_cancel_vacate(request: Request):
    user = await _require_tenant(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    tenant, _, _ = await _load_tenant_and_owner(user)
    if not tenant:
        return RedirectResponse(url="/tenant", status_code=303)
    try:
        await db.rpc("cancel_vacate_notice", user.access_token, {"p_tenant_id": tenant["id"]})
    except SupabaseError as exc:
        return redirect_with_flash("/tenant", "error", exc.message, exc.message_hi, user)
    return redirect_with_flash("/tenant", "success", "Vacate notice cancelled.", "खाली करने की सूचना रद्द की गई।", user)


@app.post("/tenant/profile/delete")
async def tenant_delete_unapproved_profile(request: Request):
    user = await _require_tenant(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    try:
        await db.invoke_function(
            "auth-pin",
            {"action": "tenant_delete_unapproved_profile"},
            user.access_token,
        )
    except SupabaseError as exc:
        return redirect_with_flash("/tenant", "error", exc.message, exc.message_hi, user)
    resp = redirect_with_flash(
        "/login",
        "success",
        "Unapproved profile deleted! You can now register again with any Owner ID.",
        "अस्वीकृत/लंबित प्रोफ़ाइल हटा दी गई! अब आप नए मकान मालिक आईडी के साथ फिर से रजिस्टर कर सकते हैं।",
        user,
    )
    clear_session_cookies(resp)
    return resp


@app.get("/payments/{payment_id}", response_class=HTMLResponse)
async def payment_receipt_detail(request: Request, payment_id: str):
    """Bilingual receipt & immutable payment event history view (E15, K03)."""
    user = await get_current_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)

    payment = await db.select("payments", user.access_token, {"id": f"eq.{payment_id}"}, single=True)
    if not payment:
        fallback = "/owner/payments" if user.role == "owner" else ("/admin" if user.role == "admin" else "/tenant/payments")
        return redirect_with_flash(fallback, "error", "Payment record not found.", "भुगतान रिकॉर्ड नहीं मिला।", user)

    tenant, owner, events = await asyncio.gather(
        db.select("tenants", user.access_token, {"id": f"eq.{payment['tenant_id']}"}, single=True),
        db.select("owners", user.access_token, {"id": f"eq.{payment['owner_id']}"}, single=True),
        db.select("payment_events", user.access_token, {"payment_id": f"eq.{payment_id}", "order": "created_at.asc"}),
    )

    back_url = (
        f"/owner/tenants/{payment['tenant_id']}#log-payment"
        if user.role == "owner"
        else ("/admin" if user.role == "admin" else "/tenant/payments")
    )

    return render(
        request,
        "payment_detail.html",
        user,
        user.lang,
        {
            "page_title": t("view_receipt", user.lang),
            "active_nav": "payments",
            "has_tenant_profile": user.role == "tenant",
            "owner_approved": user.role == "owner",
            "payment": payment,
            "tenant": tenant,
            "owner": owner,
            "events": events or [],
            "back_url": back_url,
        },
    )
