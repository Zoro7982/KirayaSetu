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
    assert can_edit_payment(p_expired, "owner", "owner-1", now) is True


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
        data={"full_name": "X", "property_name": "P", "phone": "9000000001", "pin": "1234"},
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

    # 1) Implicit #access_token=... fragment callback POSTed from verification link page
    r_frag = client.post(
        "/auth/callback-fragment",
        data={"access_token": "tok_frag_123", "refresh_token": "ref_frag_123"},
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


def test_deleted_or_missing_user_shows_register_prompt_not_lockout(monkeypatch):
    from app import main as app_main
    from app.dependencies import LOCKOUT_COOKIE
    from app.supabase_client import SupabaseError

    fn_src = (BASE_DIR / "supabase" / "functions" / "auth-pin" / "index.ts").read_text(encoding="utf-8")
    assert "user_not_found: true" in fn_src

    async def fake_invoke_not_found(name: str, payload: dict, access_token: str | None = None):
        raise SupabaseError(
            "No user found. Please register here.",
            404,
            "कोई उपयोगकर्ता नहीं मिला। कृपया यहाँ पंजीकरण करें।",
            {"error": "No user found. Please register here.", "user_not_found": True},
        )

    monkeypatch.setattr(app_main.db, "invoke_function", fake_invoke_not_found)

    client = TestClient(app)
    resp = client.post(
        "/login",
        data={"identifier": "deleted.user@example.com", "credential": "123456"},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert resp.headers["location"] == "/login?register=1"
    assert LOCKOUT_COOKIE not in resp.cookies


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
