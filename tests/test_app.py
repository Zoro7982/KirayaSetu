"""Unit & policy tests for KirayaSetu v2 rules."""

from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from fastapi.testclient import TestClient
from PIL import Image
import pytest

from app.dependencies import (
    can_edit_payment,
    decode_signed_cookie,
    encode_signed_cookie,
    normalize_phone,
    payment_seconds_remaining,
)
from app.i18n import TRANSLATIONS, t
from app.image_utils import process_id_upload
from app.main import app, parse_whole_number


BASE_DIR = Path(__file__).resolve().parent.parent


def test_bilingual_dictionary_completeness_and_no_literacy_terms():
    forbidden = ("illiterate", "literate", "साक्षर", "असाक्षर")
    for key, langs in TRANSLATIONS.items():
        assert "en" in langs and langs["en"], f"Missing EN for {key}"
        assert "hi" in langs and langs["hi"], f"Missing HI for {key}"
        for text in (langs["en"], langs["hi"]):
            low = text.lower()
            for word in forbidden:
                assert word not in low, f"Forbidden word '{word}' found in i18n key '{key}'"

    for tmpl in (BASE_DIR / "templates").rglob("*.html"):
        body = tmpl.read_text(encoding="utf-8").lower()
        for word in forbidden:
            assert word not in body, f"Forbidden word '{word}' found in {tmpl}"


def test_phone_normalization():
    assert normalize_phone("+91 98765-43210") == "9876543210"
    assert normalize_phone("09876543210") == "9876543210"
    assert normalize_phone("9876543210") == "9876543210"


def test_signed_cookie_roundtrip_and_tamper_detection():
    token = encode_signed_cookie({"user_id": "u1", "role": "owner"})
    assert decode_signed_cookie(token) == {"user_id": "u1", "role": "owner"}
    tampered = token[:-4] + "dead"
    assert decode_signed_cookie(tampered) is None


def test_18_minute_payment_edit_window():
    now = datetime(2026, 12, 16, 10, 0, 0, tzinfo=timezone.utc)
    p_open = {
        "logged_by_user_id": "tenant-1",
        "editable_until": (now + timedelta(minutes=10)).isoformat(),
    }
    assert payment_seconds_remaining(p_open, now) == 600
    assert can_edit_payment(p_open, "tenant", "tenant-1", now) is True
    assert can_edit_payment(p_open, "tenant", "other-tenant", now) is False

    p_expired = {
        "logged_by_user_id": "tenant-1",
        "editable_until": (now - timedelta(seconds=1)).isoformat(),
    }
    assert payment_seconds_remaining(p_expired, now) == 0
    assert can_edit_payment(p_expired, "tenant", "tenant-1", now) is False
    # K03: Owners cannot silently edit payments; they reject pending or reverse approved with a reason.
    assert can_edit_payment(p_expired, "owner", "owner-1", now) is False


def test_upload_only_jpg_and_pdf_max_2mb():
    # Valid JPEG works
    buf_jpg = BytesIO()
    Image.new("RGB", (2000, 1400), color=(40, 120, 200)).save(buf_jpg, format="JPEG")
    processed, ct, ext = process_id_upload(buf_jpg.getvalue(), "image/jpeg", "aadhaar.jpg")
    assert ct == "image/jpeg" and ext == "jpg"
    with Image.open(BytesIO(processed)) as out_img:
        assert max(out_img.size) <= 1400

    # Valid PDF works
    pdf_bytes = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF"
    p_pdf, ct_pdf, ext_pdf = process_id_upload(pdf_bytes, "application/pdf", "id.pdf")
    assert ct_pdf == "application/pdf" and ext_pdf == "pdf" and p_pdf == pdf_bytes

    # PNG must be rejected
    buf_png = BytesIO()
    Image.new("RGB", (200, 200), color=(10, 20, 30)).save(buf_png, format="PNG")
    with pytest.raises(ValueError, match="JPG and PDF"):
        process_id_upload(buf_png.getvalue(), "image/png", "id.png")

    # > 2 MB must be rejected
    oversized = b"%PDF-1.4\n" + (b"0" * (2 * 1024 * 1024 + 100))
    with pytest.raises(ValueError, match="2 MB"):
        process_id_upload(oversized, "application/pdf", "big.pdf")


def test_login_page_has_owner_register_link_and_hides_admin():
    client = TestClient(app)
    res = client.get("/login")
    assert res.status_code == 200
    assert "/register-owner" in res.text
    assert "Owner of property? Register here.." in res.text
    assert "After registering, enter your Aadhaar" not in res.text
    assert "ks-admin" not in res.text
    assert "/admin" not in res.text


def test_health_and_language_switch():
    client = TestClient(app)
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok"}

    lang_res = client.get("/set-lang?lang=hi&next=/login", follow_redirects=False)
    assert lang_res.status_code == 303
    assert lang_res.cookies.get("ks_lang") == "hi"

    js_res = client.get("/static/app.js?v=5")
    assert js_res.status_code == 200
    assert "renderCoresidentSlots" in js_res.text
    assert "applyOwnerFilter" in js_res.text
    assert "applyAdminSearch" in js_res.text
    assert "bindIntegerOnlyInputs" in js_res.text
    assert "no-cache" in js_res.headers.get("cache-control", "")


def test_integer_only_number_parsing():
    assert parse_whole_number("5000", "Rent", minimum=0) == 5000
    assert parse_whole_number(" 12 ", "Age", minimum=0, maximum=120) == 12
    for bad in ("5000.5", "10.0", "-5", "1e3", "abc", ""):
        with pytest.raises(ValueError):
            parse_whole_number(bad, "Amount", minimum=0)


def test_no_030_or_open_buttons():
    for key, langs in TRANSLATIONS.items():
        assert "0.30" not in langs["en"] and "0.30" not in langs["hi"], f"0.30 found in {key}"
    owner_dash = (BASE_DIR / "templates" / "owner" / "dashboard.html").read_text(encoding="utf-8")
    assert "Open / Manage" not in owner_dash
    onboard = (BASE_DIR / "templates" / "tenant" / "onboarding.html").read_text(encoding="utf-8")
    assert "Open Columns" not in onboard
    assert "data-coresident-trigger" not in onboard


def test_debug_endpoints_disabled():
    client = TestClient(app)
    assert client.get("/openapi.json").status_code == 404
    assert client.get("/redoc").status_code == 404
    docs_res = client.get("/docs/sample.jpg", follow_redirects=False)
    assert docs_res.status_code == 303
    assert docs_res.headers.get("location") == "/login"


def test_vacate_old_tenants_and_delete_routes_require_auth():
    client = TestClient(app)
    assert client.get("/owner/old-tenants", follow_redirects=False).status_code == 303
    assert client.post("/owner/tenants/t1/vacate", data={"vacate_date": "2026-12-31"}, follow_redirects=False).status_code == 303
    assert client.post("/owner/tenants/t1/confirm-vacate", follow_redirects=False).status_code == 303
    assert client.post("/owner/tenants/t1/delete", follow_redirects=False).status_code == 303
    assert client.post("/tenant/vacate", data={"vacate_date": "2026-12-31"}, follow_redirects=False).status_code == 303
    assert client.post("/admin/tenants/t1/restore", follow_redirects=False).status_code == 303
    assert client.post("/admin/tenants/t1/delete", follow_redirects=False).status_code == 303
    assert client.post("/admin/owners/o1/deactivate", follow_redirects=False).status_code == 303
    assert client.post("/admin/owners/o1/restore", follow_redirects=False).status_code == 303
    assert client.post("/admin/owners/o1/delete", follow_redirects=False).status_code == 303
    assert client.post("/admin/tenants/t1/review", data={"decision": "approve"}, follow_redirects=False).status_code == 303
    assert client.post("/admin/members/m1/review", data={"decision": "approve"}, follow_redirects=False).status_code == 303
    assert client.post("/admin/payments/p1/review", data={"decision": "approve"}, follow_redirects=False).status_code == 303
    assert client.post("/tenant/profile/delete", follow_redirects=False).status_code == 303

    owner_detail = (BASE_DIR / "templates" / "owner" / "tenant_detail.html").read_text(encoding="utf-8")
    assert "/confirm-vacate" in owner_detail
    assert "/delete" in owner_detail
    assert "delete_tenant_warning" in owner_detail
    tenant_dash = (BASE_DIR / "templates" / "tenant" / "dashboard.html").read_text(encoding="utf-8")
    assert "tenant.approval_status != 'approved'" in tenant_dash
    assert "/tenant/profile/delete" in tenant_dash
    old_tpl = (BASE_DIR / "templates" / "owner" / "old_tenants.html").read_text(encoding="utf-8")
    assert "retention_until" in old_tpl
    admin_tpl = (BASE_DIR / "templates" / "admin" / "dashboard.html").read_text(encoding="utf-8")
    assert "deleted_tenants" in admin_tpl
    assert "non_active_owners" in admin_tpl
    assert "pending_tenants" in admin_tpl
    assert "pending_members" in admin_tpl
    assert "pending_cash_payments" in admin_tpl
    assert "/restore" in admin_tpl
    assert "openAdminDeleteModal" in admin_tpl
    assert "openAdminActionModal" in admin_tpl
    assert "admin_delete_tenant_warning" in admin_tpl
    assert "admin_perm_delete_owner_warning" in admin_tpl


def test_inline_file_error_and_mandatory_validation_assets():
    js = (BASE_DIR / "static" / "app.js").read_text(encoding="utf-8")
    css = (BASE_DIR / "static" / "styles.css").read_text(encoding="utf-8")
    base_tpl = (BASE_DIR / "templates" / "base.html").read_text(encoding="utf-8")

    assert "styles.css?v=5" in base_tpl
    assert "app.js?v=6" in base_tpl
    assert "alert(" not in js
    assert "file-error-msg" in js
    assert "btn-incomplete" in js
    assert "field-missing" in js
    assert "scrollIntoView" in js
    assert ".form-group.field-missing" in css
    assert ".btn.btn-incomplete" in css


def test_vacate_approval_guard_rent_messages_and_android_back():
    t_dash = (BASE_DIR / "templates" / "tenant" / "dashboard.html").read_text(encoding="utf-8")
    o_det = (BASE_DIR / "templates" / "owner" / "tenant_detail.html").read_text(encoding="utf-8")
    mig10 = (BASE_DIR / "supabase" / "migrations" / "0010_rent_notification_and_vacate_guard.sql").read_text(encoding="utf-8")
    app_main_src = (BASE_DIR / "app" / "main.py").read_text(encoding="utf-8")
    and_main = (BASE_DIR / "android_app" / "main.py").read_text(encoding="utf-8")

    assert "tenant.approval_status == 'approved'" in t_dash
    assert "tenant.approval_status == 'approved'" in o_det
    assert "Your monthly rent is" in mig10
    assert "Rent Increased" in mig10
    assert "Rent Decreased" in mig10
    assert "v_row.approval_status <> 'approved'" in mig10
    assert "Room vacate option is only available after" in app_main_src
    assert "on_confirm_pop" in and_main
    assert "confirm_pop(False)" in and_main


def test_admin_edit_create_impersonate_and_vacated_readonly():
    client = TestClient(app)
    for path in (
        "/admin/owners/new",
        "/admin/owners/00000000-0000-0000-0000-000000000001/edit",
        "/admin/tenants/new",
        "/admin/tenants/00000000-0000-0000-0000-000000000001/edit",
    ):
        resp = client.get(path, follow_redirects=False)
        assert resp.status_code == 303
        assert resp.headers["location"] == "/ks-admin"

    resp_imp = client.post("/admin/impersonate", data={"target_role": "owner", "target_id": "o1"}, follow_redirects=False)
    assert resp_imp.status_code == 303
    assert resp_imp.headers["location"] == "/ks-admin"

    resp_co = client.post(
        "/admin/owners/new",
        data={"full_name": "X", "property_name": "P", "phone": "9000000001", "email": "x@example.com"},
        follow_redirects=False,
    )
    assert resp_co.status_code == 303
    assert resp_co.headers["location"] == "/ks-admin"

    resp_stop = client.post("/admin/stop-impersonate", follow_redirects=False)
    assert resp_stop.status_code == 303
    assert resp_stop.headers["location"] == "/ks-admin"

    mig11 = (BASE_DIR / "supabase" / "migrations" / "0011_admin_full_control_and_auth_prep.sql").read_text(encoding="utf-8")
    assert "v_row.lifecycle_status = 'vacated'" in mig11
    assert "auth_provider text" in mig11
    assert "rent_history_admin_insert" in mig11

    o_det = (BASE_DIR / "templates" / "owner" / "tenant_detail.html").read_text(encoding="utf-8")
    assert "vacated_readonly_msg" in o_det
    assert "tenant.lifecycle_status == 'active'" in o_det

    adm_tpl = (BASE_DIR / "templates" / "admin" / "dashboard.html").read_text(encoding="utf-8")
    assert "/admin/owners/new" in adm_tpl
    assert "/admin/tenants/new" in adm_tpl
    assert "/admin/impersonate" in adm_tpl
    assert "vacated_tenants" in adm_tpl


def test_google_email_verification_gate_and_bruteforce_lockouts():
    client = TestClient(app)

    # Migration 0012 & auth-pin escalation checks
    mig12 = (BASE_DIR / "supabase" / "migrations" / "0012_email_auth_and_bruteforce_lockouts.sql").read_text(encoding="utf-8").lower()
    assert "email_verified boolean not null default false" in mig12
    assert "create table if not exists public.auth_lockouts" in mig12
    assert "requires_admin_unlock boolean not null default false" in mig12
    assert "create table if not exists public.oauth_handoffs" in mig12

    fn_src = (BASE_DIR / "supabase" / "functions" / "auth-pin" / "index.ts").read_text(encoding="utf-8")
    assert "LOCK_STAGE_SECONDS = [0, 60, 120, 240, 3600, 86400]" in fn_src
    for act in (
        "register_email_owner",
        "register_email_tenant",
        "old_user_register_email",
        "verify_email_otp",
        "oauth_resolve",
        "oauth_complete_registration",
        "oauth_link_old_user",
        "admin_unlock_account",
        "oauth_handoff_save",
        "oauth_handoff_pop",
    ):
        assert act in fn_src

    # Admin unlock route requires admin auth
    resp_unauth = client.post("/admin/lockouts/unlock", data={"identifier": "user:1"}, follow_redirects=False)
    assert resp_unauth.status_code == 303
    assert resp_unauth.headers["location"] == "/ks-admin"

    # Google OAuth start sets PKCE cookie and redirects cleanly to clean /auth/callback
    resp_google = client.get("/auth/google", follow_redirects=False)
    assert resp_google.status_code == 302
    loc = resp_google.headers["location"]
    assert "/auth/v1/authorize" in loc
    assert "provider=google" in loc
    assert "code_challenge_method=s256" in loc
    assert "ks_oauth_pkce=" in resp_google.headers.get("set-cookie", "")

    # Unverified signed session cookie is strictly gated to /verify-email on /owner, /tenant, /admin
    from app.dependencies import SESSION_COOKIE, encode_signed_cookie

    unverified_cookie = encode_signed_cookie(
        {
            "access_token": "tok_dummy",
            "refresh_token": "ref_dummy",
            "expires_at": 9999999999,
            "user_id": "u-old-1",
            "role": "owner",
            "email": "",
            "email_verified": False,
        }
    )
    client.cookies.set(SESSION_COOKIE, unverified_cookie)
    for guarded_path in ("/owner", "/tenant", "/admin"):
        r_gate = client.get(guarded_path, follow_redirects=False)
        assert r_gate.status_code == 303
        assert r_gate.headers["location"] == "/verify-email"

    # Login, verify, complete-google & admin lockout UI checks
    login_tpl = (BASE_DIR / "templates" / "login.html").read_text(encoding="utf-8")
    assert "/auth/google" in login_tpl
    assert "login-lockout-box" in login_tpl
    assert 'name="identifier"' in login_tpl

    adm_tpl = (BASE_DIR / "templates" / "admin" / "dashboard.html").read_text(encoding="utf-8")
    assert "/admin/lockouts/unlock" in adm_tpl
    assert "admin_locked_accounts" in adm_tpl

    assert (BASE_DIR / "templates" / "verify_email.html").exists()
    assert (BASE_DIR / "templates" / "complete_google.html").exists()

    and_auth = (BASE_DIR / "android_app" / "auth_views.py").read_text(encoding="utf-8")
    assert "render_verify_email_screen" in and_auth
    assert "render_complete_google_screen" in and_auth
    assert "_start_google_oauth_flow" in and_auth
    and_adm = (BASE_DIR / "android_app" / "admin_views.py").read_text(encoding="utf-8")
    assert "admin_unlock_account" in and_adm

    css_src = (BASE_DIR / "static" / "styles.css").read_text(encoding="utf-8")
    assert 'input[type="email"]' in css_src


def test_email_verification_link_logs_user_in_directly(monkeypatch):
    from app import main as app_main
    from app.dependencies import SESSION_COOKIE, decode_signed_cookie

    async def fake_invoke(name: str, payload: dict, access_token: str | None = None):
        if payload.get("action") == "oauth_resolve":
            return {
                "status": "authenticated",
                "user_id": "owner-uid-999",
                "role": "owner",
                "email": "verified.owner@example.com",
                "email_verified": True,
            }
        raise AssertionError(f"Unexpected invoke: {payload}")

    async def fake_verify_token_hash(token_hash: str, token_type: str = "signup"):
        return {
            "access_token": "tok_hash_ok",
            "refresh_token": "ref_hash_ok",
            "expires_at": 9999999999,
            "user": {"id": "owner-uid-999", "email": "verified.owner@example.com"},
        }

    monkeypatch.setattr(app_main.db, "invoke_function", fake_invoke)
    monkeypatch.setattr(app_main.db, "verify_token_hash", fake_verify_token_hash)

    client = TestClient(app)

    # S12: Forged direct POST to /auth/callback-fragment without CSRF cookie + nonce is rejected (403)
    r_forged = client.post(
        "/auth/callback-fragment",
        data={"access_token": "tok_frag_123", "refresh_token": "ref_frag_123"},
        follow_redirects=False,
    )
    assert r_forged.status_code == 403

    # 1) Legitimate browser flow: GET /auth/callback renders fragment bridge & sets ks_cb_csrf cookie
    r_bridge = client.get("/auth/callback", follow_redirects=False)
    assert r_bridge.status_code == 200
    import re as _re
    m_nonce = _re.search(r"nc\.name\s*=\s*'cb_nonce';\s*nc\.value\s*=\s*'([^']+)'", r_bridge.text)
    assert m_nonce is not None
    r_frag = client.post(
        "/auth/callback-fragment",
        data={
            "access_token": "tok_frag_123",
            "refresh_token": "ref_frag_123",
            "cb_nonce": m_nonce.group(1),
        },
        follow_redirects=False,
    )
    assert r_frag.status_code == 303
    assert r_frag.headers["location"] == "/owner"
    sess_cookie = r_frag.cookies.get(SESSION_COOKIE)
    assert sess_cookie
    decoded = decode_signed_cookie(sess_cookie)
    assert decoded is not None
    assert decoded["user_id"] == "owner-uid-999"
    assert decoded["role"] == "owner"
    assert decoded["email_verified"] is True

    # 2) Query token_hash link variant (?token_hash=...&type=signup) on fresh client
    client2 = TestClient(app)
    r_hash = client2.get("/auth/callback?token_hash=abc123&type=signup", follow_redirects=False)
    assert r_hash.status_code == 303
    assert r_hash.headers["location"] == "/owner"
    decoded2 = decode_signed_cookie(r_hash.cookies.get(SESSION_COOKIE, ""))
    assert decoded2 is not None
    assert decoded2["user_id"] == "owner-uid-999"
    assert decoded2["email_verified"] is True


def test_s13_unified_login_error_no_enumeration(monkeypatch):
    from app import main as app_main
    from app.supabase_client import SupabaseError

    fn_src = (BASE_DIR / "supabase" / "functions" / "auth-pin" / "index.ts").read_text(encoding="utf-8")
    assert "user_not_found: true" not in fn_src
    assert 'error: "Invalid login credentials."' in fn_src

    async def fake_invoke_invalid(name: str, payload: dict, access_token: str | None = None):
        raise SupabaseError(
            "Invalid login credentials.",
            401,
            "गलत लॉग इन विवरण। कृपया जाँच कर दोबारा प्रयास करें।",
            {"error": "Invalid login credentials."},
        )

    monkeypatch.setattr(app_main.db, "invoke_function", fake_invoke_invalid)

    client = TestClient(app)
    resp = client.post(
        "/login",
        data={"identifier": "deleted.user@example.com", "credential": "123456"},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert "/login?register=1" not in resp.headers.get("location", "")
    assert resp.headers["location"] == "/login"


def test_admin_optimistic_tenant_review_and_android_owner_picker(monkeypatch):
    from app import main as app_main
    from app.dependencies import SESSION_COOKIE, encode_signed_cookie
    from app.supabase_client import SupabaseError

    app_js = (BASE_DIR / "static" / "app.js").read_text(encoding="utf-8")
    assert "new FormData(form, e.submitter)" in app_js
    assert '"X-Requested-With": "fetch"' in app_js

    auth_views_py = (BASE_DIR / "android_app" / "auth_views.py").read_text(encoding="utf-8")
    assert 'select(\n            "owners",\n            None' not in auth_views_py
    assert 'select("owners", None' not in auth_views_py
    assert '"action": "check_bootstrap"' in auth_views_py
    assert "role_dd.on_change" not in auth_views_py
    assert "role_dd.on_select" in auth_views_py

    captured = {}

    async def fake_rpc(fn_name: str, access_token: str, params: dict):
        captured["fn"] = fn_name
        captured["params"] = params
        if params.get("p_tenant_id") == "fail-tenant":
            raise SupabaseError("RPC denied", 403, "अस्वीकृत")
        return {"id": params.get("p_tenant_id"), "approval_status": "approved"}

    monkeypatch.setattr(app_main.db, "rpc", fake_rpc)

    admin_cookie = encode_signed_cookie({
        "access_token": "tok_admin",
        "refresh_token": "ref_admin",
        "role": "admin",
        "user_id": "admin-1",
        "email": "admin@kirayasetu.in",
        "email_verified": True,
        "expires_at": 9999999999,
    })

    client = TestClient(app)
    client.cookies.set(SESSION_COOKIE, admin_cookie)

    ok_resp = client.post(
        "/admin/tenants/ten-123/review",
        data={"decision": "approve", "note": "Verified"},
        headers={"X-Requested-With": "fetch"},
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["ok"] is True
    assert captured["fn"] == "owner_review_tenant"
    assert captured["params"] == {"p_tenant_id": "ten-123", "p_decision": "approve", "p_note": "Verified"}

    err_resp = client.post(
        "/admin/tenants/fail-tenant/review",
        data={"decision": "approve", "note": ""},
        headers={"X-Requested-With": "fetch"},
    )
    assert err_resp.status_code == 403
    assert err_resp.json()["ok"] is False
    assert "RPC denied" in err_resp.json()["error"]


def test_s01_no_pins_min8_password_reset_and_first_admin_google_or_email(monkeypatch):
    from app import main as app_main

    fn_src = (BASE_DIR / "supabase" / "functions" / "auth-pin" / "index.ts").read_text(encoding="utf-8")
    for forbidden in ("PIN_PEPPER", "pinToPassword", "isValidPin", "phoneToEmail", "KirayaSetu#Auth2026!", "4-digit PIN"):
        assert forbidden not in fn_src

    assert "function isValidPassword(pwd: string): boolean {\n  return pwd.length >= 8;" in fn_src
    for action_name in ("register_admin_oauth", "request_password_reset", "complete_password_reset", "change_password", "owner_provision_tenant_email_login"):
        assert action_name in fn_src

    # Verify templates and Android code contain no 4-digit PIN prompts
    login_html = (BASE_DIR / "templates" / "login.html").read_text(encoding="utf-8")
    assert 'type="email"' in login_html
    assert "/forgot-password" in login_html
    assert "4-digit" not in login_html.lower()
    and_auth = (BASE_DIR / "android_app" / "auth_views.py").read_text(encoding="utf-8")
    assert "open_forgot_password" in and_auth
    assert "register_admin_oauth" in and_auth
    assert "4-digit" not in and_auth.lower()

    captured = []

    async def fake_invoke(name: str, payload: dict, access_token: str | None = None):
        captured.append((payload, access_token))
        act = payload.get("action")
        if act == "check_admin_bootstrap":
            return {"admin_exists": False}
        if act == "oauth_resolve":
            return {"status": "needs_registration", "email": "admin.g@example.com", "full_name": "Boss Google"}
        if act in ("register_admin", "register_admin_oauth"):
            return {
                "session": {
                    "access_token": "adm_tok",
                    "refresh_token": "adm_ref",
                    "expires_at": 9999999999,
                    "user": {"id": "adm-1", "email": payload.get("email") or "admin.g@example.com"},
                },
                "role": "admin",
                "user_id": "adm-1",
                "email": payload.get("email") or "admin.g@example.com",
                "email_verified": True,
            }
        if act == "request_password_reset":
            return {"ok": True, "message": "If an account exists for that email, a password reset link has been sent.", "message_hi": "यदि इस ईमेल से कोई खाता जुड़ा है, तो पासवर्ड रीसेट लिंक भेज दिया गया है।"}
        if act == "complete_password_reset":
            return {"ok": True}
        return {"ok": True}

    async def fake_exchange(code: str, verifier: str):
        return {"access_token": "g_adm_tok", "refresh_token": "g_adm_ref", "expires_at": 9999999999}

    async def fake_verify_hash(token_hash: str, token_type: str = "signup"):
        return {"access_token": "rec_tok_1", "refresh_token": "rec_ref_1", "expires_at": 9999999999}

    monkeypatch.setattr(app_main.db, "invoke_function", fake_invoke)
    monkeypatch.setattr(app_main.db, "exchange_pkce_code", fake_exchange)
    monkeypatch.setattr(app_main.db, "verify_token_hash", fake_verify_hash)

    client = TestClient(app)

    # 1) Mobile-number login is rejected locally before calling auth-pin
    r_mob = client.post("/login", data={"identifier": "9876543210", "credential": "Password123"}, follow_redirects=False)
    assert r_mob.status_code == 303 and r_mob.headers["location"] == "/login"
    assert captured == []

    # 2) < 8 char passwords rejected on setup, owner register, tenant register
    assert client.post("/ks-admin/setup", data={"full_name": "Boss", "phone": "9999900000", "email": "boss@example.com", "password": "short7!"}, follow_redirects=False).headers["location"] == "/ks-admin"
    assert client.post("/register-owner", data={"full_name": "Ow", "phone": "9999900001", "email": "ow@example.com", "password": "short7!"}, follow_redirects=False).headers["location"] == "/register-owner"
    assert client.post("/register-tenant", data={"full_name": "Tn", "phone": "9999900002", "email": "tn@example.com", "password": "short7!", "owner_code": "OWN-1001"}, follow_redirects=False).headers["location"] == "/login"
    assert captured == []

    # 3) First admin setup via Email + 8+ password succeeds
    r_adm = client.post(
        "/ks-admin/setup",
        data={"full_name": "Boss", "phone": "9999900000", "email": "boss@example.com", "password": "StrongPassword!1"},
        follow_redirects=False,
    )
    assert r_adm.status_code == 303 and r_adm.headers["location"] == "/admin"
    assert captured[-1][0]["action"] == "register_admin"

    # 4) First admin setup via Google Sign-In (/auth/google?mode=admin_setup -> /auth/complete-google -> register_admin_oauth)
    c_google = TestClient(app)
    r_g_start = c_google.get("/auth/google?mode=admin_setup", follow_redirects=False)
    assert r_g_start.status_code == 302
    r_g_cb = c_google.get("/auth/callback?code=g_code_1", follow_redirects=False)
    assert r_g_cb.status_code == 303 and r_g_cb.headers["location"] == "/auth/complete-google"
    r_g_page = c_google.get("/auth/complete-google")
    assert r_g_page.status_code == 200 and 'name="role_choice" value="admin"' in r_g_page.text
    r_g_done = c_google.post("/auth/complete-google", data={"role_choice": "admin", "full_name": "Boss Google", "phone": "9999900011"}, follow_redirects=False)
    assert r_g_done.status_code == 303 and r_g_done.headers["location"] == "/admin"
    assert any(p[0].get("action") == "register_admin_oauth" for p in captured)

    # 5) Password reset by email: forgot-password -> recovery callback -> reset-password
    r_fp = client.post("/forgot-password", data={"email": "user@example.com"}, follow_redirects=False)
    assert r_fp.status_code == 303 and r_fp.headers["location"] == "/login"
    assert any(p[0].get("action") == "request_password_reset" for p in captured)

    c_rec = TestClient(app)
    r_rec_cb = c_rec.get("/auth/callback?token_hash=rec_hash&type=recovery", follow_redirects=False)
    assert r_rec_cb.status_code == 303 and r_rec_cb.headers["location"] == "/reset-password"
    assert c_rec.get("/reset-password").status_code == 200
    r_rec_bad = c_rec.post("/reset-password", data={"new_password": "short", "confirm_password": "short"}, follow_redirects=False)
    assert r_rec_bad.headers["location"] == "/reset-password"
    r_rec_ok = c_rec.post("/reset-password", data={"new_password": "NewStrongPass!9", "confirm_password": "NewStrongPass!9"}, follow_redirects=False)
    assert r_rec_ok.status_code == 303 and r_rec_ok.headers["location"] == "/login"
    assert any(p[0].get("action") == "complete_password_reset" and p[1] == "rec_tok_1" for p in captured)


def test_s02_expiring_lockouts_and_ip_throttling(monkeypatch):
    from app import main as app_main
    from app.supabase_client import SupabaseError
    from fastapi import Request

    fn_src = (BASE_DIR / "supabase" / "functions" / "auth-pin" / "index.ts").read_text(encoding="utf-8")
    mig14 = (BASE_DIR / "supabase" / "migrations" / "0014_owner_scope_ip_lockouts_audit.sql").read_text(encoding="utf-8")

    # Stage 5 lockout (24h) expires rather than permanent dead-end
    assert "LOCK_STAGE_SECONDS = [0, 60, 120, 240, 3600, 86400]" in fn_src
    assert "Every lock (including 24h stage-5 lock) expires once locked_until passes" in fn_src
    assert "create table if not exists public.auth_ip_rate_limits" in mig14.lower()

    # Edge Function ignores client-spoofable x-forwarded-for & uses scoped (ip, id_hash) + high global spray bucket
    assert 'req.headers.get("cf-connecting-ip")' in fn_src
    assert 'req.headers.get("x-forwarded-for")' not in fn_src
    assert "IP_TARGET_THRESHOLDS" in fn_src
    assert "IP_GLOBAL_THRESHOLDS" in fn_src

    # Verify FastAPI IP helper ignores spoofed leftmost X-Forwarded-For and does not lock out another web user
    app_main._web_ip_failures.clear()

    def _make_req(headers: list[tuple[bytes, bytes]], host: str = "198.51.100.10") -> Request:
        return Request({"type": "http", "method": "POST", "path": "/login", "headers": headers, "client": (host, 1234)})

    req_spoofed = _make_req([(b"x-forwarded-for", b"1.2.3.4, 203.0.113.5")], host="198.51.100.10")
    assert app_main._web_client_ip(req_spoofed) == "203.0.113.5"

    async def fake_fail(name: str, payload: dict, access_token: str | None = None):
        raise SupabaseError("Invalid login credentials.", 401, "गलत लॉग इन विवरण।")

    monkeypatch.setattr(app_main.db, "invoke_function", fake_fail)
    c = TestClient(app)
    for _ in range(8):
        c.post("/login", data={"identifier": "victim@example.com", "credential": "wrongpass"}, headers={"cf-connecting-ip": "198.51.100.77"}, follow_redirects=False)

    # Attacker's IP is now blocked on FastAPI without touching another web user's IP
    assert app_main._check_web_ip_limit("198.51.100.77", "login:victim@example.com") > 0
    assert app_main._check_web_ip_limit("198.51.100.88", "login:other@example.com") == 0


def test_s03_s04_s05_s06_s07_r01_migrations_and_clients_hardened():
    py_client = (BASE_DIR / "app" / "supabase_client.py").read_text(encoding="utf-8")
    and_client = (BASE_DIR / "android_app" / "supabase_api.py").read_text(encoding="utf-8")
    assert "x-upsert" not in py_client.lower()
    assert "x-upsert" not in and_client.lower()

    mig13 = (BASE_DIR / "supabase" / "migrations" / "0013_security_fixes.sql").read_text(encoding="utf-8")
    mig14 = (BASE_DIR / "supabase" / "migrations" / "0014_owner_scope_ip_lockouts_audit.sql").read_text(encoding="utf-8")
    fn_src = (BASE_DIR / "supabase" / "functions" / "auth-pin" / "index.ts").read_text(encoding="utf-8")

    # S03: tenant_docs_self_update dropped
    assert "drop policy if exists tenant_docs_self_update on storage.objects" in mig13.lower()
    # K01 & K02 in 0013
    assert "create or replace function public.guard_tenant_payment()" in mig13.lower()
    assert "uq_payments_owner_txn" in mig13
    # S04 & S05 in 0013
    assert "create or replace function public.guard_tenant_columns()" in mig13.lower()
    assert "create or replace function public.guard_tenant_insert()" in mig13.lower()
    assert "create or replace function public.guard_approved_member()" in mig13.lower()
    # R01: explicit schema/table/function grants
    assert "grant select, insert, update, delete on public.owners, public.tenants, public.household_members" in mig13.lower()
    assert "grant execute on function" in mig14.lower()
    # S06 & S07 in 0014 & auth-pin
    assert "create or replace function public.is_approved_active_owner()" in mig14.lower()
    assert "owners_select_assigned_tenant" in mig14
    assert "requireApprovedActiveOwner" in fn_src
    assert 'app_metadata: { role: "tenant", owner_id: targetOwner.id }' in fn_src


def test_s08_notification_update_only_is_read(monkeypatch):
    from app import main as app_main
    from app.dependencies import SESSION_COOKIE, encode_signed_cookie

    mig13 = (BASE_DIR / "supabase" / "migrations" / "0013_security_fixes.sql").read_text(encoding="utf-8").lower()
    mig15 = (BASE_DIR / "supabase" / "migrations" / "0015_email_only_and_guards.sql").read_text(encoding="utf-8").lower()
    assert "revoke update on public.notifications from authenticated" in mig13
    assert "grant update (is_read) on public.notifications to authenticated" in mig13
    assert "create or replace function public.guard_notification_update()" in mig15
    assert "notification_fields_locked" in mig15

    updates = []

    async def fake_update(table: str, access_token: str, filters: dict, data: dict, returning: bool = True):
        updates.append((table, filters, data, returning))
        return []

    monkeypatch.setattr(app_main.db, "update", fake_update)

    tenant_cookie = encode_signed_cookie({
        "access_token": "tok_ten",
        "refresh_token": "ref_ten",
        "role": "tenant",
        "user_id": "ten-u1",
        "email_verified": True,
        "expires_at": 9999999999,
    })
    c = TestClient(app)
    c.cookies.set(SESSION_COOKIE, tenant_cookie)
    resp = c.post("/tenant/notifications/notif-1/read", follow_redirects=False)
    assert resp.status_code == 303
    assert updates == [("notifications", {"id": "eq.notif-1"}, {"is_read": True}, False)]


def test_s09_logout_revokes_session_and_android_uses_secure_storage(monkeypatch):
    from app import main as app_main
    from app.dependencies import SESSION_COOKIE, encode_signed_cookie

    called = {}

    async def fake_sign_out(access_token: str):
        called["token"] = access_token
        return True

    monkeypatch.setattr(app_main.db, "sign_out", fake_sign_out)

    sess = encode_signed_cookie({
        "access_token": "tok_to_revoke",
        "refresh_token": "ref_1",
        "role": "tenant",
        "user_id": "t-1",
        "email_verified": True,
        "expires_at": 9999999999,
    })
    client = TestClient(app)
    client.cookies.set(SESSION_COOKIE, sess)
    resp = client.post("/logout", follow_redirects=False)
    assert resp.status_code == 303
    assert called.get("token") == "tok_to_revoke"

    # Android secure storage usage
    ui_helpers = (BASE_DIR / "android_app" / "ui_helpers.py").read_text(encoding="utf-8")
    main_and = (BASE_DIR / "android_app" / "main.py").read_text(encoding="utf-8")
    pyproject_and = (BASE_DIR / "android_app" / "pyproject.toml").read_text(encoding="utf-8")
    assert "flet-secure-storage" in pyproject_and
    assert "SecureStorage" in main_and
    assert 'await state.secure_storage.set("ks_refresh_token"' in ui_helpers
    assert 'await state.secure_storage.remove("ks_refresh_token")' in ui_helpers


def test_s10_jpeg_exif_stripping_and_ist_month():
    import io
    import sys
    from PIL import Image
    sys.path.insert(0, str(BASE_DIR / "android_app"))
    try:
        from validators import strip_jpeg_metadata, validate_doc_bytes, current_billing_month
    finally:
        sys.path.pop(0)

    # Android packages Pillow so ImageOps.exif_transpose always runs on device
    pyproject_and = (BASE_DIR / "android_app" / "pyproject.toml").read_text(encoding="utf-8")
    assert "pillow>=" in pyproject_and

    # Build an asymmetric 32x16 landscape image (left half red, right half blue)
    # with EXIF Orientation=6 (90 deg CW rotation -> portrait 16x32 with top half red, bottom half blue)
    src = Image.new("RGB", (32, 16), color=(0, 0, 255))
    for x in range(16):
        for y in range(16):
            src.putpixel((x, y), (255, 0, 0))
    exif = Image.Exif()
    exif[274] = 6  # Orientation: Rotate 90 CW / 270 CCW transpose
    exif[271] = "SecretPhoneBrand"  # Make
    buf = io.BytesIO()
    src.save(buf, format="JPEG", quality=95, exif=exif.tobytes())
    base_jpg = buf.getvalue()
    assert base_jpg.startswith(b"\xff\xd8")

    com_payload = b"CameraModel:Secret"
    com = b"\xff\xfe" + (len(com_payload) + 2).to_bytes(2, "big") + com_payload
    raw_jpg = base_jpg[:2] + com + base_jpg[2:]

    stripped_only = strip_jpeg_metadata(raw_jpg)
    assert b"SecretPhoneBrand" not in stripped_only
    assert b"CameraModel:Secret" not in stripped_only

    cleaned, ctype, ext = validate_doc_bytes(raw_jpg, "aadhaar.jpg")
    assert ctype == "image/jpeg"
    assert ext == "jpg"
    assert b"SecretPhoneBrand" not in cleaned
    assert b"CameraModel:Secret" not in cleaned
    assert cleaned.startswith(b"\xff\xd8")
    with Image.open(io.BytesIO(cleaned)) as rot_and:
        assert rot_and.size == (16, 32)
        assert not rot_and.getexif()
        top_px = rot_and.getpixel((8, 4))
        bot_px = rot_and.getpixel((8, 24))
        assert top_px[0] > 200 and top_px[2] < 50
        assert bot_px[2] > 200 and bot_px[0] < 50

    # Non-JPEG (e.g. PNG) still rejected cleanly
    import pytest as _pytest
    with _pytest.raises(ValueError):
        validate_doc_bytes(b"\x89PNG\r\n\x1a\n1234", "id.png")

    # Also verify web processor rotates EXIF orientation before stripping EXIF + COM segments
    from app.image_utils import process_id_upload
    web_cleaned, w_ct, w_ext = process_id_upload(raw_jpg, "image/jpeg", "aadhaar.jpg")
    assert w_ct == "image/jpeg" and w_ext == "jpg"
    assert b"SecretPhoneBrand" not in web_cleaned
    assert b"CameraModel:Secret" not in web_cleaned
    with Image.open(io.BytesIO(web_cleaned)) as rot_web:
        assert rot_web.size == (16, 32)
        assert not rot_web.getexif()

    # IST billing month format check
    bm = current_billing_month()
    assert len(bm) == 7 and bm[4] == "-"


def test_s12_open_redirect_and_callback_next_sanitization():
    from app.main import safe_local_redirect

    assert safe_local_redirect("/owner") == "/owner"
    assert safe_local_redirect("/tenant?tab=payments") == "/tenant?tab=payments"
    assert safe_local_redirect("//evil.com/phish") == "/"
    assert safe_local_redirect("https://evil.com/phish") == "/"
    assert safe_local_redirect("javascript:alert(1)") == "/"
    assert safe_local_redirect("/\\evil.com") == "/"
    assert safe_local_redirect("/admin/login", allowed_prefixes=("/owner", "/tenant")) == "/"

    client = TestClient(app)
    r_lang = client.get(
        "/set-lang?lang=hi&next=https://evil.example/steal",
        headers={"Referer": "https://evil.example/steal"},
        follow_redirects=False,
    )
    assert r_lang.status_code == 303
    assert r_lang.headers["location"] == "/"


def test_s14_admin_impersonate_short_session_and_audit_param(monkeypatch):
    import time
    from app import main as app_main
    from app.dependencies import ADMIN_BACKUP_COOKIE, SESSION_COOKIE, decode_signed_cookie, encode_signed_cookie

    captured = {}

    async def fake_invoke(name: str, payload: dict, access_token: str | None = None):
        captured["payload"] = payload
        return {
            "session": {
                "access_token": "imp_tok",
                "refresh_token": "imp_ref",
                "expires_at": int(time.time()) + 1800,
                "user": {"id": "owner-uid-1", "email": "owner@example.com"},
            },
            "role": "owner",
            "label": "Ramesh Patel",
            "user_id": "owner-uid-1",
            "email": "owner@example.com",
            "email_verified": True,
        }

    monkeypatch.setattr(app_main.db, "invoke_function", fake_invoke)

    admin_cookie = encode_signed_cookie({
        "access_token": "tok_admin",
        "refresh_token": "ref_admin",
        "role": "admin",
        "user_id": "admin-1",
        "email": "admin@kirayasetu.in",
        "email_verified": True,
        "expires_at": 9999999999,
    })

    client = TestClient(app)
    client.cookies.set(SESSION_COOKIE, admin_cookie)
    resp = client.post(
        "/admin/impersonate",
        data={"target_role": "owner", "target_id": "own-1", "reason": "Debug tenant view"},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert resp.headers["location"] == "/owner"
    assert captured["payload"]["reason"] == "Debug tenant view"

    imp_session = decode_signed_cookie(resp.cookies.get(SESSION_COOKIE, ""))
    assert imp_session is not None
    assert imp_session["role"] == "owner"
    assert imp_session["expires_at"] <= int(time.time()) + 1805

    backup = decode_signed_cookie(resp.cookies.get(ADMIN_BACKUP_COOKIE, ""))
    assert backup is not None
    assert backup["role"] == "admin" if "role" in backup else backup["user_id"] == "admin-1"
    assert backup["impersonated_until"] <= int(time.time()) + 1805

    # Stop impersonating restores admin session cleanly
    client.cookies.set(SESSION_COOKIE, resp.cookies.get(SESSION_COOKIE, ""))
    client.cookies.set(ADMIN_BACKUP_COOKIE, resp.cookies.get(ADMIN_BACKUP_COOKIE, ""))
    r_stop = client.post("/admin/stop-impersonate", follow_redirects=False)
    assert r_stop.status_code == 303
    assert r_stop.headers["location"] == "/admin"
    restored = decode_signed_cookie(r_stop.cookies.get(SESSION_COOKIE, ""))
    assert restored is not None
    assert restored["role"] == "admin"


def test_k01_k02_all_payments_pending_and_bilingual_db_error_mapping(monkeypatch):
    from app import main as app_main
    from app.dependencies import SESSION_COOKIE, encode_signed_cookie
    from app.supabase_client import SupabaseError, map_db_error_message

    # Verify DB error mapping returns clear EN + HI messages
    msg_en, msg_hi = map_db_error_message(
        'duplicate key value violates unique constraint "uq_payments_owner_txn"'
    )
    assert "transaction id" in msg_en.lower()
    assert "ट्रांज़ैक्शन" in msg_hi

    msg_en2, msg_hi2 = map_db_error_message("PAYMENT_EDIT_WINDOW_EXPIRED: 18 minutes ended")
    assert "18-minute" in msg_en2.lower()
    assert "18 मिनट" in msg_hi2

    msg_en3, msg_hi3 = map_db_error_message('new row violates row-level security policy for table "payments"')
    assert "permission denied" in msg_en3.lower()
    assert "अनुमति नहीं" in msg_hi3

    # Ensure UI, i18n & README no longer state only cash is pending
    from app.i18n import t as app_t
    assert "Cash payments remain pending" not in app_t("cash_approval_hint", "en")
    assert "All tenant-logged payments" in app_t("cash_approval_hint", "en")
    assert "किरायेदार द्वारा दर्ज सभी भुगतान" in app_t("cash_approval_hint", "hi")
    readme = (BASE_DIR / "README.md").read_text(encoding="utf-8")
    assert "Cash payments remain pending" not in readme
    assert "All tenant-logged payments" in readme
    assert "pending until Owner approval" in readme
    ten_pay_tpl = (BASE_DIR / "templates" / "tenant" / "payments.html").read_text(encoding="utf-8")
    assert "cash_approval_hint" in ten_pay_tpl

    # Mock tenant session logging a UPI payment -> duplicate txn error mapped cleanly
    tenant_cookie = encode_signed_cookie({
        "access_token": "tok_ten",
        "refresh_token": "ref_ten",
        "role": "tenant",
        "user_id": "ten-u1",
        "email_verified": True,
        "expires_at": 9999999999,
    })

    async def fake_select(table: str, access_token: str | None = None, filters: dict | None = None, single: bool = False, **kwargs):
        if table == "tenants":
            row = {"id": "ten-1", "owner_id": "own-1", "full_name": "Raju", "user_id": "ten-u1", "monthly_rent": 5000}
            return row if single else [row]
        if table == "owners":
            row = {"id": "own-1", "full_name": "Patel", "property_name": "Patel Niwas"}
            return row if single else [row]
        return None if single else []

    async def fake_upload(bucket: str, path: str, access_token: str, data: bytes, content_type: str):
        return path

    async def fake_insert(table: str, access_token: str, data: dict):
        if data.get("transaction_id") == "DUP999":
            raise SupabaseError(
                "This Transaction ID has already been logged for this property.",
                409,
                "यह ट्रांज़ैक्शन आईडी इस प्रॉपर्टी के लिए पहले ही दर्ज की जा चुकी है।",
            )
        # Client relies on DB trigger guard_tenant_payment to keep approval_status pending
        assert data.get("approval_status", "pending") == "pending"
        return [{"id": "pay-1", **data}]

    monkeypatch.setattr(app_main.db, "select", fake_select)
    monkeypatch.setattr(app_main.db, "upload_file", fake_upload)
    monkeypatch.setattr(app_main.db, "insert", fake_insert)

    from app.dependencies import FLASH_COOKIE, decode_signed_cookie as _dec_flash

    client = TestClient(app)
    client.cookies.set(SESSION_COOKIE, tenant_cookie)

    r_ok = client.post(
        "/tenant/payments",
        data={
            "billing_month": "2026-12",
            "amount_paid": "5000",
            "payment_method": "cash",
        },
        follow_redirects=False,
    )
    assert r_ok.status_code == 303
    assert r_ok.headers["location"] == "/tenant/payments"
    ok_flash = _dec_flash(r_ok.cookies.get(FLASH_COOKIE, ""))
    assert ok_flash and ok_flash["kind"] == "success"
    assert "Pending Owner approval" in ok_flash["en"]

    r_dup = client.post(
        "/tenant/payments",
        data={
            "billing_month": "2026-12",
            "amount_paid": "5000",
            "payment_method": "upi",
            "transaction_id": "DUP999",
        },
        files={"screenshot_file": ("receipt.pdf", b"%PDF-1.4\ntest", "application/pdf")},
        follow_redirects=False,
    )
    assert r_dup.status_code == 303
    dup_flash = _dec_flash(r_dup.cookies.get(FLASH_COOKIE, ""))
    assert dup_flash and dup_flash["kind"] == "error"
    assert "Transaction ID" in dup_flash["en"]
    assert "ट्रांज़ैक्शन" in dup_flash["hi"]


def test_owner_and_admin_all_screen_actions_work_and_enforced(monkeypatch):
    from app import main as app_main
    from app.dependencies import SESSION_COOKIE, encode_signed_cookie

    rpc_calls = []

    async def fake_rpc(fn_name: str, access_token: str, params: dict):
        rpc_calls.append((fn_name, params))
        return {"id": "ok-1", "status": "ok"}

    async def fake_select(table: str, access_token: str | None = None, filters: dict | None = None, single: bool = False, **kwargs):
        if table == "owners":
            row = {"id": "own-1", "user_id": "owner-u1", "full_name": "Patel", "property_name": "Patel Niwas", "approval_status": "approved", "lifecycle_status": "active", "is_active": True}
            return row if single else [row]
        if table == "tenants":
            row = {"id": "ten-1", "owner_id": "own-1", "full_name": "Sohan", "lifecycle_status": "active", "approval_status": "approved", "monthly_rent": 8000}
            return row if single else [row]
        return None if single else []

    async def fake_insert(table: str, data: dict, access_token: str | None = None):
        return [{"id": "row-1", **data}]

    async def fake_update(table: str, access_token: str, filters: dict, data: dict):
        return [{"id": "row-1", **data}]

    async def fake_invoke(name: str, payload: dict, access_token: str | None = None):
        rpc_calls.append(("fn:" + payload.get("action", ""), payload))
        return {"id": "created-1", "ok": True}

    monkeypatch.setattr(app_main.db, "rpc", fake_rpc)
    monkeypatch.setattr(app_main.db, "select", fake_select)
    monkeypatch.setattr(app_main.db, "insert", fake_insert)
    monkeypatch.setattr(app_main.db, "update", fake_update)
    monkeypatch.setattr(app_main.db, "invoke_function", fake_invoke)

    # Owner actions
    owner_cookie = encode_signed_cookie({
        "access_token": "tok_own",
        "refresh_token": "ref_own",
        "role": "owner",
        "user_id": "owner-u1",
        "email_verified": True,
        "expires_at": 9999999999,
    })
    c_own = TestClient(app)
    c_own.cookies.set(SESSION_COOKIE, owner_cookie)

    assert c_own.post("/owner/tenants/ten-1/review", data={"decision": "approve", "note": "OK"}, follow_redirects=False).status_code == 303
    assert c_own.post("/owner/tenants/ten-1/rent", data={"new_rent": "9000", "reason": "Annual"}, follow_redirects=False).status_code == 303
    assert c_own.post("/owner/payments/pay-1/review", data={"decision": "approve", "note": "Received"}, follow_redirects=False).status_code == 303
    assert c_own.post("/owner/members/mem-1/review", data={"decision": "approve", "note": "Added"}, follow_redirects=False).status_code == 303
    assert c_own.post("/owner/tenants/ten-1/vacate", data={"vacate_date": "2027-01-31", "note": "Leaving"}, follow_redirects=False).status_code == 303
    assert c_own.post("/owner/tenants/ten-1/confirm-vacate", follow_redirects=False).status_code == 303
    assert c_own.post("/owner/tenants/ten-1/delete", follow_redirects=False).status_code == 303
    assert c_own.post("/owner/tenants/ten-1/provision-login", data={"email": "sohan@example.com", "password": "SohanPass!1"}, follow_redirects=False).status_code == 303
    assert c_own.post("/change-password", data={"current_password": "OldPassword1", "new_password": "NewPassword!9"}, follow_redirects=False).status_code == 303

    # Owner can also create a tenant WITHOUT any login email (owner-managed tenant)
    r_no_login = c_own.post(
        "/owner/tenants/new",
        data={
            "entry_mode": "owner",
            "full_name": "Kishan NoLogin",
            "room_number": "12",
            "phone": "9811112222",
            "hometown": "Gaya",
            "last_location": "Patna",
            "aadhaar_number": "123456789012",
            "emergency_contact_name": "Mohan",
            "emergency_contact_phone": "9811113333",
            "monthly_rent": "6000",
            "rent_due_day": "5",
            "coresidents_count": "0",
        },
        follow_redirects=False,
    )
    assert r_no_login.status_code == 303
    assert not any(c[0] == "fn:owner_provision_tenant_login" for c in rpc_calls)

    # Admin actions (review owner/tenant, delete/restore, unlock)
    admin_cookie = encode_signed_cookie({
        "access_token": "tok_adm",
        "refresh_token": "ref_adm",
        "role": "admin",
        "user_id": "admin-1",
        "email_verified": True,
        "expires_at": 9999999999,
    })
    c_adm = TestClient(app)
    c_adm.cookies.set(SESSION_COOKIE, admin_cookie)

    assert c_adm.post("/admin/owners/own-1/review", data={"decision": "approve", "note": "Valid"}, follow_redirects=False).status_code == 303
    assert c_adm.post("/admin/tenants/ten-1/review", data={"decision": "reject", "note": "Bad ID"}, follow_redirects=False).status_code == 303
    assert c_adm.post("/admin/tenants/ten-1/restore", follow_redirects=False).status_code == 303
    assert c_adm.post("/admin/tenants/ten-1/delete", follow_redirects=False).status_code == 303
    assert c_adm.post("/admin/lockouts/unlock", data={"identifier": "user:u1"}, follow_redirects=False).status_code == 303

    called_fns = {c[0] for c in rpc_calls}
    for expected in (
        "owner_review_tenant",
        "owner_update_rent",
        "owner_review_payment",
        "owner_review_member",
        "set_vacate_notice",
        "fn:owner_confirm_vacate",
        "fn:owner_delete_tenant",
        "fn:owner_provision_tenant_email_login",
        "fn:change_password",
        "admin_review_owner",
        "admin_restore_tenant",
        "fn:admin_delete_tenant",
        "fn:admin_unlock_account",
    ):
        assert expected in called_fns


def test_r08_ci_workflow_exists_and_deps_upgraded():
    from importlib.metadata import version as pkg_version
    req = (BASE_DIR / "requirements.txt").read_text(encoding="utf-8")
    versions = {}
    for line in req.splitlines():
        line = line.strip()
        if "==" in line:
            pkg, ver = line.split("==", 1)
            versions[pkg.lower()] = tuple(int(x) for x in ver.split(".")[:3])
    assert versions["fastapi"] >= (0, 135, 0)
    star_ver = tuple(int(x) for x in pkg_version("starlette").split(".")[:3])
    assert star_ver >= (1, 0, 0)
    assert versions["python-multipart"] >= (0, 0, 22)
    assert versions["pillow"] >= (12, 1, 1)

    ci_file = BASE_DIR / ".github" / "workflows" / "ci.yml"
    assert ci_file.exists()
    ci_txt = ci_file.read_text(encoding="utf-8")
    assert "pytest" in ci_txt
    assert "pip-audit" in ci_txt
    assert "postgres:16" in ci_txt


def test_phase2_ist_dates_0030_boundary_and_indian_inr_formatting():
    import sys as _sys
    if str(BASE_DIR / "android_app") not in _sys.path:
        _sys.path.insert(0, str(BASE_DIR / "android_app"))
    import validators as android_val
    from app.dependencies import current_billing_month, format_inr, today_ist, today_ist_iso

    # 1st of July 2026 at 00:30 IST == 30th June 2026 at 19:00 UTC
    utc_ref = datetime(2026, 6, 30, 19, 0, 0, tzinfo=timezone.utc)
    assert current_billing_month(utc_ref) == "2026-07"
    assert today_ist(utc_ref).isoformat() == "2026-07-01"
    assert today_ist_iso(utc_ref) == "2026-07-01"
    assert android_val.current_billing_month(utc_ref) == "2026-07"
    assert android_val.today_ist_iso(utc_ref) == "2026-07-01"

    # E16: Shared Indian comma grouping across Web & Android
    for num, expected in [(0, "0"), (950, "950"), (16000, "16,000"), (100000, "1,00,000"), (1250000, "12,50,000")]:
        assert format_inr(num) == expected
        assert android_val.format_inr(num) == expected


def test_phase2_web_and_android_rent_not_set_partial_advance_reverse_and_receipt(monkeypatch):
    from app import main as app_main
    from app.dependencies import FLASH_COOKIE, SESSION_COOKIE, decode_signed_cookie, encode_signed_cookie

    def _dec_flash(raw: str):
        return decode_signed_cookie(raw.strip('"')) if raw else None

    ledger_calls = []

    async def fake_rpc(fn_name: str, access_token: str, params: dict):
        ledger_calls.append((fn_name, params))
        if fn_name == "get_owner_monthly_summary":
            return {
                "billing_month": params.get("p_month") or "2026-07",
                "as_of_ist": "2026-07-01 00:30",
                "total_matched": 2,
                "totals": {
                    "active_tenants": 2,
                    "rent_not_set_count": 1,
                    "paid_count": 0,
                    "partial_count": 1,
                    "unpaid_count": 0,
                    "advance_count": 0,
                    "overdue_count": 0,
                    "pending_payments_count": 1,
                    "total_expected_month": 6000,
                    "total_approved_collected_month": 4000,
                    "total_pending_month": 1000,
                    "total_pending_all": 1000,
                    "total_outstanding": 2000,
                    "total_advance_credit": 0,
                },
                "tenants": [
                    {
                        "id": "ten-1",
                        "tenant_code": "TEN-1001",
                        "full_name": "Ramesh Kumar",
                        "room_number": "101",
                        "phone": "9800000001",
                        "aadhaar_number": "123412341234",
                        "occupants_count": 1,
                        "approval_status": "approved",
                        "created_by_owner": False,
                        "effective_rent_today": 6000,
                        "curr_rent": 6000,
                        "rent_status": "set",
                        "paid_curr": 4000,
                        "pending_curr": 1000,
                        "pending_all": 1000,
                        "arrears_prior": 0,
                        "net_balance_due": 2000,
                        "advance_balance": 0,
                        "month_status": "partial",
                        "is_overdue": False,
                    },
                    {
                        "id": "ten-2",
                        "tenant_code": "TEN-1002",
                        "full_name": "Sita Unset",
                        "room_number": "102",
                        "phone": "9800000002",
                        "aadhaar_number": "432143214321",
                        "occupants_count": 1,
                        "approval_status": "approved",
                        "created_by_owner": True,
                        "effective_rent_today": 0,
                        "curr_rent": 0,
                        "rent_status": "not_set",
                        "paid_curr": 0,
                        "pending_curr": 0,
                        "pending_all": 0,
                        "arrears_prior": 0,
                        "net_balance_due": 0,
                        "advance_balance": 0,
                        "month_status": "rent_not_set",
                        "is_overdue": False,
                    },
                ],
            }
        if fn_name == "get_tenant_ledger":
            return {
                "billing_month": "2026-07",
                "as_of_ist": "2026-07-01 00:30",
                "rent_status": "set",
                "current_month_rent": 6000,
                "effective_rent_today": 6000,
                "arrears_prior": 500,
                "current_month_approved_paid": 4000,
                "current_month_pending": 1000,
                "total_pending_all": 1000,
                "net_balance_due": 2500,
                "advance_balance": 0,
                "month_status": "partial",
                "is_overdue": False,
                "scheduled_rent_change": {"new_rent": 6500, "effective_from": "2026-09-01", "reason": "Annual"},
            }
        if fn_name == "get_payments_page":
            return {
                "total_count": 1,
                "payments": [
                    {
                        "id": "pay-1",
                        "tenant_id": "ten-1",
                        "tenant_name": "Ramesh Kumar",
                        "billing_month": "2026-07",
                        "expected_rent": 6000,
                        "amount_paid": 4000,
                        "payment_method": "upi",
                        "payment_date": "2026-07-01",
                        "transaction_id": "UPI123",
                        "approval_status": "approved",
                        "logged_by_user_id": "ten-u1",
                        "logged_by_role": "tenant",
                        "editable_until": "2026-07-01T00:00:00+00:00",
                    }
                ],
            }
        return {"id": "pay-1", "status": "ok"}

    async def fake_select(table: str, access_token: str | None = None, filters: dict | None = None, single: bool = False, **kwargs):
        if table == "owners":
            row = {"id": "own-1", "owner_code": "OWN-1001", "full_name": "Patel", "property_name": "Patel Niwas", "phone": "9900000001", "approval_status": "approved", "is_active": True}
            return row if single else [row]
        if table == "tenants":
            row = {"id": "ten-1", "owner_id": "own-1", "tenant_code": "TEN-1001", "full_name": "Ramesh Kumar", "room_number": "101", "phone": "9800000001", "hometown": "Gaya", "last_location": "Patna", "aadhaar_number": "123412341234", "emergency_contact_name": "Kin", "emergency_contact_phone": "9800000099", "occupants_count": 1, "monthly_rent": 6000, "approval_status": "approved", "lifecycle_status": "active"}
            return row if single else [row]
        if table == "payments":
            row = {"id": "pay-1", "tenant_id": "ten-1", "owner_id": "own-1", "billing_month": "2026-07", "expected_rent": 6000, "amount_paid": 4000, "payment_method": "upi", "payment_date": "2026-07-01", "transaction_id": "UPI123", "approval_status": "approved", "reference_note": "", "review_note": "", "reversal_reason": ""}
            return row if single else [row]
        if table == "payment_events":
            return [{"event_type": "created", "actor_role": "tenant", "reason": "", "created_at": "2026-07-01T00:05:00Z", "old_data": None, "new_data": {"amount_paid": 4000, "payment_method": "upi", "approval_status": "pending"}}]
        return None if single else []

    monkeypatch.setattr(app_main.db, "rpc", fake_rpc)
    monkeypatch.setattr(app_main.db, "select", fake_select)

    owner_cookie = encode_signed_cookie({
        "access_token": "tok_own",
        "refresh_token": "ref_own",
        "role": "owner",
        "user_id": "own-1",
        "email_verified": True,
        "expires_at": 9999999999,
    })
    c_own = TestClient(app)
    c_own.cookies.set(SESSION_COOKIE, owner_cookie)

    # Owner dashboard displays Rent Not Set (D04) & Pending Approval link (E20) & Net Balance Due
    r_dash = c_own.get("/owner")
    assert r_dash.status_code == 200
    assert "Rent Not Set" in r_dash.text
    assert "Awaiting Owner Confirmation" in r_dash.text

    # Owner payments page has unselected payment mode (E05) & no silent Edit button (E17)
    r_op = c_own.get("/owner/payments?month=2026-07")
    assert r_op.status_code == 200
    assert "-- Select payment mode --" in r_op.text
    assert "Reverse Payment" in r_op.text

    # K03: Owner reject without reason & reverse without reason rejected; valid reverse calls owner_reverse_payment; silent update blocked
    r_rej_blank = c_own.post("/owner/payments/pay-1/review", data={"decision": "reject", "note": ""}, follow_redirects=False)
    assert r_rej_blank.status_code == 303
    assert _dec_flash(r_rej_blank.cookies.get(FLASH_COOKIE, ""))["kind"] == "error"

    r_rev_blank = c_own.post("/owner/payments/pay-1/reverse", data={"reason": "   "}, follow_redirects=False)
    assert r_rev_blank.status_code == 303
    assert _dec_flash(r_rev_blank.cookies.get(FLASH_COOKIE, ""))["kind"] == "error"

    r_rev_ok = c_own.post("/owner/payments/pay-1/reverse", data={"reason": "Wrong UTR entry"}, follow_redirects=False)
    assert r_rev_ok.status_code == 303
    assert ("owner_reverse_payment", {"p_payment_id": "pay-1", "p_reason": "Wrong UTR entry"}) in ledger_calls

    r_upd_blocked = c_own.post("/owner/payments/pay-1/update", data={"amount_paid": "1", "payment_method": "cash"}, follow_redirects=False)
    assert r_upd_blocked.status_code == 303
    assert _dec_flash(r_upd_blocked.cookies.get(FLASH_COOKIE, ""))["kind"] == "error"

    # E15: Dedicated receipt & immutable history view works
    r_rec = c_own.get("/payments/pay-1")
    assert r_rec.status_code == 200
    assert "Immutable Payment History" in r_rec.text

    # Tenant dashboard & payments view (D03, E04 suggested balance, E05, E13 neutral lock, D04)
    ten_cookie = encode_signed_cookie({
        "access_token": "tok_ten",
        "refresh_token": "ref_ten",
        "role": "tenant",
        "user_id": "ten-u1",
        "email_verified": True,
        "expires_at": 9999999999,
    })
    c_ten = TestClient(app)
    c_ten.cookies.set(SESSION_COOKIE, ten_cookie)
    assert "Net Balance Due" in c_ten.get("/tenant").text
    tp_html = c_ten.get("/tenant/payments").text
    assert 'value="2500"' in tp_html  # E04 suggested remaining due instead of full 6000
    assert "-- Select payment mode --" in tp_html  # E05
    assert "badge-neutral" in tp_html  # E13 locked badge is neutral, not red rejected

    # Android parity checks (E07, E08, E09, E12, E15, E18, K03)
    own_py = (BASE_DIR / "android_app" / "owner_views.py").read_text(encoding="utf-8")
    ten_py = (BASE_DIR / "android_app" / "tenant_views.py").read_text(encoding="utf-8")
    for marker in ("owner_reverse_payment", "get_owner_monthly_summary", "p_effective_from", "rent_history", "show_reason_dialog", "show_receipt_dialog", "file_upload_box"):
        assert marker in own_py
    for marker in ("get_tenant_ledger", "show_receipt_dialog", "payment_date", "replaces_payment_id", "can_edit_payment"):
        assert marker in ten_py

