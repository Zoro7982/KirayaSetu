"""Owner screens for KirayaSetu Android app."""

import asyncio
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional
import uuid
import flet as ft

from i18n_app import id_type_label, payment_method_label, t
from ui_helpers import (
    AMBER,
    BLUE,
    CO_RESIDENT_ID_TYPES,
    GREEN,
    MUTED,
    NAVY,
    RED,
    AppState,
    FieldRule,
    FormValidator,
    PickedDoc,
    badge,
    card,
    date_picker_field,
    file_upload_box,
    int_field,
    make_appbar,
    mount_screen as _mount_screen,
    nav_badge_label,
    open_doc_url,
    pick_doc,
    scroll_col,
    show_api_error,
    show_confirm,
    show_privacy_dialog,
    show_reason_dialog,
    show_receipt_dialog,
    show_snack,
    status_badge,
    text_field,
    wrap_row,
)
from validators import (
    APPROVED_PRIMARY_ID_TYPES,
    PRIVACY_NOTICE_VERSION,
    current_billing_month,
    format_inr,
    normalize_phone,
    parse_whole_number,
    today_ist_iso,
    validate_primary_id,
)


async def _fetch_owner_data(state: AppState) -> Dict[str, Any]:
    now_iso = datetime.now(timezone.utc).isoformat()
    month = str(state.extra.get("owner_pay_month") or current_billing_month())
    p_status = str(state.extra.get("owner_pay_status") or "all")
    p_search = str(state.extra.get("owner_pay_search") or "")
    p_page = max(1, int(state.extra.get("owner_pay_page") or 1))

    async def _safe_rpc(fn: str, args: Dict[str, Any]) -> Any:
        try:
            return await state.api.rpc(fn, state.access_token, args)
        except Exception:
            return None

    owner, active_tenants, old_tenants, members, summary, pay_page_rpc = await asyncio.gather(
        state.api.select("owners", state.access_token, {"id": f"eq.{state.user_id}"}, single=True),
        state.api.select("tenants", state.access_token, {"owner_id": f"eq.{state.user_id}", "is_active": "eq.true", "lifecycle_status": "eq.active", "order": "room_number.asc,created_at.desc"}),
        state.api.select("tenants", state.access_token, {"owner_id": f"eq.{state.user_id}", "lifecycle_status": "eq.vacated", "retention_until": f"gt.{now_iso}", "order": "vacated_at.desc"}),
        state.api.select("household_members", state.access_token, {"is_active": "eq.true", "order": "created_at.asc"}),
        _safe_rpc("get_owner_monthly_summary", {"p_month": month, "p_limit": 100, "p_offset": 0}),
        _safe_rpc("get_payments_page", {"p_month": month, "p_status": p_status, "p_search": p_search, "p_limit": 25, "p_offset": (p_page - 1) * 25}),
    )
    if isinstance(pay_page_rpc, dict) and "payments" in pay_page_rpc:
        payments = pay_page_rpc.get("payments") or []
        payments_total = int(pay_page_rpc.get("total_count") or len(payments))
    else:
        payments = await state.api.select("payments", state.access_token, {"owner_id": f"eq.{state.user_id}", "order": "created_at.desc", "limit": "50"})
        payments_total = len(payments)

    return {
        "owner": owner,
        "active_tenants": active_tenants,
        "old_tenants": old_tenants,
        "members": members,
        "payments": payments,
        "payments_total": payments_total,
        "summary": summary if isinstance(summary, dict) else None,
        "pay_month": month,
    }


def _sync_owner_bg(state: AppState) -> None:
    if state.extra.get("owner_syncing") or state.extra.get("owner_subview") or state.extra.get("owner_form_dirty"):
        return

    async def _job() -> None:
        state.extra["owner_syncing"] = True
        try:
            fresh = await _fetch_owner_data(state)
            prev = state.extra.get("owner_cache")
            state.extra["owner_cache"] = fresh
            if state.extra.get("owner_subview") or state.extra.get("owner_form_dirty"):
                return
            if state.role == "owner" and state.access_token and fresh != prev:
                await render_owner_screen(state, from_bg=True)
        except Exception:
            pass
        finally:
            state.extra["owner_syncing"] = False

    state.page.run_task(_job)


def _run_optimistic_owner(
    state: AppState,
    mutate_cache: Callable[[Dict[str, Any]], None],
    remote_call: Callable[[], Any],
    success_msg: str,
) -> None:
    async def _exec() -> None:
        try:
            await remote_call()
            state.extra["owner_form_dirty"] = False
            fresh = await _fetch_owner_data(state)
            state.extra["owner_cache"] = fresh
            clean_msg = success_msg.replace(" Syncing in background...", "").replace(" Syncing...", "")
            show_snack(state, clean_msg)
            if state.role == "owner" and state.access_token and not state.extra.get("owner_subview"):
                await render_owner_screen(state, from_bg=True)
        except Exception as exc:
            show_api_error(state, exc)

    state.page.run_task(_exec)


def _is_read_only(owner: Dict[str, Any]) -> bool:
    """A previously approved owner waiting for re-approval can view but not change records."""
    return bool(owner.get("was_approved")) and owner.get("approval_status") == "pending" and owner.get("is_active", True) is not False


def _hide_write_controls(control: Any) -> None:
    if control is None or isinstance(control, str):
        return
    if getattr(control, "data", None) == "write":
        control.visible = False
    for child in getattr(control, "controls", None) or []:
        _hide_write_controls(child)
    _hide_write_controls(getattr(control, "content", None))


def mount_screen(state: AppState, appbar: Any, body: Any, navbar: Any = None) -> None:
    """Owner screens: apply read-only mode before showing."""
    if state.extra.get("owner_read_only"):
        _hide_write_controls(body)
        note = (
            "आपका बदलाव एडमिन की मंज़ूरी के इंतज़ार में है। अभी केवल देख सकते हैं।"
            if state.lang == "hi"
            else "Waiting for Admin re-approval. You can view records but not change them."
        )
        body = ft.Column([card([ft.Text(note, size=13, color=AMBER)]), body], expand=True)
    _mount_screen(state, appbar, body, navbar=navbar)


async def _render_owner_settings(state: AppState, owner: Dict[str, Any]) -> None:
    lang = state.lang
    name_f = text_field(t("full_name", lang) + " *", value=str(owner.get("full_name", "")))
    prop_f = text_field(t("property_name", lang) + " *", value=str(owner.get("property_name", "")))
    addr_f = text_field(t("property_addr", lang), value=str(owner.get("property_address", "")), multiline=True)
    phone_f = int_field(t("mobile", lang) + " *", value=str(owner.get("phone", "")), max_length=10)
    lang_dd = ft.Dropdown(
        label="Language / भाषा",
        value=str(owner.get("preferred_language") or lang or "en"),
        options=[
            ft.DropdownOption(key="en", text="English"),
            ft.DropdownOption(key="hi", text="हिन्दी (Hindi)"),
        ],
    )
    save_btn = ft.FilledButton(content=t("save_submit", lang), bgcolor=BLUE, color="#FFFFFF")
    body = scroll_col([])

    v = FormValidator(
        state,
        body,
        save_btn,
        BLUE,
        lambda: [
            FieldRule("os_name", name_f, lambda: bool((name_f.value or "").strip()), "Enter your full name.", "अपना पूरा नाम लिखें।"),
            FieldRule("os_prop", prop_f, lambda: bool((prop_f.value or "").strip()), "Enter property name.", "बिल्डिंग का नाम लिखें।"),
            FieldRule("os_phone", phone_f, lambda: len(normalize_phone(phone_f.value or "")) == 10, "Enter 10-digit mobile number.", "10 अंकों का मोबाइल नंबर डालें।"),
        ],
    )
    v.bind(name_f, prop_f, phone_f)
    v.refresh(update_page=False)

    async def save_settings(e: ft.ControlEvent) -> None:
        if not await v.validate_and_scroll():
            return
        clean_name = (name_f.value or "").strip()
        clean_prop = (prop_f.value or "").strip()
        clean_addr = (addr_f.value or "").strip()
        p = normalize_phone(phone_f.value or "")
        new_lang = "hi" if lang_dd.value == "hi" else "en"
        identity_changed = clean_name != str(owner.get("full_name", "")) or p != str(owner.get("phone", ""))
        try:
            await state.api.update(
                "owners",
                state.access_token,
                {"id": f"eq.{owner['id']}"},
                {
                    "full_name": clean_name,
                    "property_name": clean_prop,
                    "property_address": clean_addr,
                    "phone": p,
                    "preferred_language": new_lang,
                },
            )
            state.lang = new_lang
            await state.prefs.set("ks_lang", new_lang)
            state.extra.pop("owner_cache", None)
            if identity_changed:
                show_snack(state, "Profile updated and sent for Admin re-approval.")
            else:
                show_snack(state, "Settings saved!" if new_lang == "en" else "सेटिंग्स सेव हो गईं!")
            state.extra.pop("owner_subview", None)
            await render_owner_screen(state)
        except Exception as exc:
            show_api_error(state, exc)

    save_btn.on_click = save_settings

    async def go_back() -> None:
        state.extra.pop("owner_subview", None)
        await render_owner_screen(state)

    c = card(
        [
            ft.Text("Owner Profile Settings", size=18, weight=ft.FontWeight.BOLD, color=NAVY),
            ft.Text("Note: Changing your name or phone needs Admin re-approval. Until then records are view-only.", size=12, color=AMBER),
            name_f,
            prop_f,
            addr_f,
            phone_f,
            lang_dd,
            save_btn,
        ]
    )
    body.controls = [c]
    mount_screen(state, make_appbar(state, "Settings", back_cb=go_back), body)


async def _render_add_tenant(state: AppState, owner: Dict[str, Any]) -> None:
    lang = state.lang
    name_f = text_field("Tenant Full Name *")
    room_f = text_field(t("room_number", lang))
    phone_f = int_field("Tenant Mobile (Optional, 10 digits)", max_length=10)
    login_email_f = text_field("Login Email (Optional)", keyboard_type=ft.KeyboardType.EMAIL)
    login_pwd_f = text_field("Login Password (Optional, min 8 chars)", password=True)
    home_f = text_field(t("hometown", lang) + " *")
    last_f = text_field(t("last_location", lang) + " *")
    primary_id_dd = ft.Dropdown(
        label=t("primary_id_type", lang),
        value="aadhaar",
        options=[ft.DropdownOption(key=c, text=id_type_label(c)) for c in APPROVED_PRIMARY_ID_TYPES],
        expand=True,
    )
    primary_id_f = text_field(t("primary_id_number", lang), hint="12 digits for Aadhaar or ID")
    aadhaar_doc = PickedDoc()
    aadhaar_lbl = ft.Text("Optional JPG/PDF <= 2 MB" if lang == "en" else "वैकल्पिक JPG/PDF <= 2 MB", size=12, color=MUTED)
    aadhaar_box = file_upload_box(state, t("primary_id_upload", lang) + " (Optional)", aadhaar_doc, aadhaar_lbl)
    consent_cb = ft.Checkbox(label=t("privacy_consent_label", lang), value=True)
    idem_key = uuid.uuid4().hex
    em_name_f = text_field(t("em_name", lang) + " *")
    em_rel_f = text_field(t("em_rel", lang))
    em_phone_f = int_field(t("em_phone", lang) + " *", max_length=10)
    rent_f = int_field(t("monthly_rent", lang) + " *", value="0")
    due_f = int_field(t("rent_due_day", lang) + " *", value="1", max_length=2)

    count_f = int_field(t("num_people_owner", lang) + " *", value="0", hint="0, 1, 2...", max_length=2)
    cores_col = ft.Column(spacing=10)
    cores_slots: List[Dict[str, Any]] = []
    v_ref: Dict[str, Any] = {}

    def rebuild_cores(e: Optional[ft.ControlEvent] = None) -> None:
        raw = (count_f.value or "").strip()
        cores_col.controls.clear()
        cores_slots.clear()
        if not raw.isdigit():
            if v_ref.get("v"):
                v_ref["v"].refresh()
            else:
                state.page.update()
            return
        n = min(20, max(0, int(raw)))
        for idx in range(n):
            mn = text_field(f"Person #{idx + 1} Name *")
            mr = text_field("Relation *")
            ma = int_field("Age (Whole number)", max_length=3)
            mid_t = ft.Dropdown(
                label="ID Type *",
                value="aadhaar",
                options=[ft.DropdownOption(key=c, text=id_type_label(c, lang)) for c in CO_RESIDENT_ID_TYPES],
                expand=True,
            )
            mid_n = text_field("ID Number *")
            mdoc = PickedDoc()
            mlbl = ft.Text("Required JPG/PDF <= 2 MB" if lang == "en" else "अनिवार्य JPG/PDF <= 2 MB", size=12, color=MUTED)
            mbox = file_upload_box(state, "Upload ID (JPG/PDF) *", mdoc, mlbl, v_ref)
            if v_ref.get("v"):
                v_ref["v"].bind(mn, mr, mid_t, mid_n)

            cores_slots.append({"name": mn, "rel": mr, "age": ma, "id_type": mid_t, "id_num": mid_n, "doc": mdoc, "lbl": mlbl, "box": mbox})
            cores_col.controls.append(
                card(
                    [
                        ft.Text(f"Person Living With Tenant #{idx + 1}", weight=ft.FontWeight.BOLD, size=14),
                        mn,
                        mr,
                        ma,
                        mid_t,
                        mid_n,
                        mbox,
                    ],
                    bgcolor="#F8FAFC",
                )
            )
        if v_ref.get("v"):
            v_ref["v"].refresh()
        else:
            state.page.update()

    count_f.on_change = rebuild_cores
    busy = ft.ProgressBar(visible=False)
    save_btn = ft.FilledButton(content=t("save_submit", lang), bgcolor=GREEN, color="#FFFFFF")
    body = scroll_col([])

    def _valid_primary_id() -> bool:
        try:
            validate_primary_id(str(primary_id_dd.value or "aadhaar"), primary_id_f.value or "")
            return True
        except ValueError:
            return False

    def get_rules() -> List[FieldRule]:
        rules = [
            FieldRule("at_name", name_f, lambda: bool((name_f.value or "").strip()), "Enter tenant full name.", "किरायेदार का नाम लिखें।"),
            FieldRule("at_phone", phone_f, lambda: not (phone_f.value or "").strip() or len(normalize_phone(phone_f.value or "")) == 10, "If provided, mobile must be 10 digits.", "मोबाइल 10 अंकों का होना चाहिए।"),
            FieldRule("at_lemail", login_email_f, lambda: not (login_email_f.value or "").strip() or "@" in (login_email_f.value or ""), "Enter a valid login Email ID.", "सही लॉग इन ईमेल डालें।"),
            FieldRule("at_lpwd", login_pwd_f, lambda: not (login_email_f.value or "").strip() and not (login_pwd_f.value or "") or (bool((login_email_f.value or "").strip()) and len(login_pwd_f.value or "") >= 8), "Login password must be at least 8 characters with Email ID.", "लॉग इन के लिए ईमेल और कम से कम 8 अक्षर का पासवर्ड डालें।"),
            FieldRule("at_home", home_f, lambda: bool((home_f.value or "").strip()), "Enter hometown.", "गृहनगर लिखें।"),
            FieldRule("at_last", last_f, lambda: bool((last_f.value or "").strip()), "Enter previous address.", "पिछला पता लिखें।"),
            FieldRule("at_aadhaar", primary_id_f, _valid_primary_id, "Enter valid ID (12 digits for Aadhaar, or 4+ chars).", "सही पहचान पत्र नंबर डालें (आधार 12 अंक, या 4+ अक्षर)।"),
            FieldRule("at_em_name", em_name_f, lambda: bool((em_name_f.value or "").strip()), "Enter emergency contact name.", "आपातकालीन संपर्क नाम लिखें।"),
            FieldRule("at_em_phone", em_phone_f, lambda: len(normalize_phone(em_phone_f.value or "")) == 10, "Enter 10-digit emergency mobile number.", "आपातकालीन 10 अंकों का नंबर डालें।"),
            FieldRule("at_rent", rent_f, lambda: (rent_f.value or "").strip().isdigit(), "Enter monthly rent (0 or more).", "मासिक किराया दर्ज करें।"),
            FieldRule("at_due", due_f, lambda: (due_f.value or "").strip().isdigit() and 1 <= int((due_f.value or "").strip()) <= 28, "Due day must be between 1 and 28.", "किराया तारीख 1 से 28 के बीच रखें।"),
            FieldRule("at_count", count_f, lambda: (count_f.value or "").strip().isdigit() and len(cores_slots) == min(20, max(0, int((count_f.value or "").strip()))), "Enter number of people living with tenant (0 or more).", "साथ रहने वालों की संख्या डालें (0 या अधिक)।"),
            FieldRule("at_consent", consent_cb, lambda: bool(consent_cb.value), "Accept Privacy & Data Consent notice.", "गोपनीयता सहमति स्वीकार करें।"),
        ]
        for idx, slot in enumerate(cores_slots):
            rules.extend(
                [
                    FieldRule(f"at_m_{idx}_name", slot["name"], lambda s=slot: bool((s["name"].value or "").strip()), f"Enter Person #{idx + 1} name.", f"व्यक्ति #{idx + 1} का नाम लिखें।"),
                    FieldRule(f"at_m_{idx}_rel", slot["rel"], lambda s=slot: bool((s["rel"].value or "").strip()), f"Enter relation for Person #{idx + 1}.", f"व्यक्ति #{idx + 1} का रिश्ता लिखें।"),
                    FieldRule(f"at_m_{idx}_num", slot["id_num"], lambda s=slot: bool((s["id_num"].value or "").strip()), f"Enter ID number for Person #{idx + 1}.", f"व्यक्ति #{idx + 1} का पहचान पत्र नंबर डालें।"),
                    FieldRule(f"at_m_{idx}_doc", slot["box"], lambda s=slot: bool(s["doc"].data), f"Upload ID file (JPG/PDF <= 2 MB) for Person #{idx + 1}.", f"व्यक्ति #{idx + 1} का पहचान पत्र अपलोड करें।", status_label=slot["lbl"]),
                ]
            )
        return rules

    v = FormValidator(state, body, save_btn, GREEN, get_rules)
    v_ref["v"] = v
    v.bind(name_f, phone_f, login_email_f, login_pwd_f, home_f, last_f, primary_id_dd, primary_id_f, em_name_f, em_phone_f, rent_f, due_f, count_f, consent_cb)
    v.refresh(update_page=False)

    async def save_tenant(e: ft.ControlEvent) -> None:
        if not await v.validate_and_scroll():
            return
        clean_id_type, clean_id_num = validate_primary_id(str(primary_id_dd.value or "aadhaar"), primary_id_f.value or "")
        em_p = normalize_phone(em_phone_f.value or "")
        t_phone = normalize_phone(phone_f.value or "") if (phone_f.value or "").strip() else None
        t_email = (login_email_f.value or "").strip().lower()
        t_pwd = login_pwd_f.value or ""
        try:
            rent_val = parse_whole_number(rent_f.value or "0", "Monthly rent", minimum=0)
            due_val = parse_whole_number(due_f.value or "1", "Due day", minimum=1, maximum=28)
            for idx, slot in enumerate(cores_slots):
                if (slot["age"].value or "").strip():
                    parse_whole_number(slot["age"].value, "Age", minimum=0, maximum=120)
        except ValueError as err:
            show_snack(state, str(err), is_error=True)
            return

        busy.visible = True
        state.page.update()
        staged_paths: List[str] = []
        committed = False
        try:
            stage_prefix = f"staging/{state.user_id}/{idem_key}"
            ap: Optional[str] = None
            if aadhaar_doc.data:
                ap = await state.api.upload_file(f"{stage_prefix}/primary_{uuid.uuid4().hex[:8]}.{aadhaar_doc.ext}", state.access_token, aadhaar_doc.data, aadhaar_doc.content_type)
                staged_paths.append(ap)
            staged_members: List[Dict[str, Any]] = []
            for idx, slot in enumerate(cores_slots):
                mp = await state.api.upload_file(f"{stage_prefix}/member_{idx}_{uuid.uuid4().hex[:8]}.{slot['doc'].ext}", state.access_token, slot["doc"].data, slot["doc"].content_type)
                staged_paths.append(mp)
                age_val = int(slot["age"].value.strip()) if (slot["age"].value or "").strip() else None
                staged_members.append(
                    {
                        "full_name": slot["name"].value.strip(),
                        "relation": slot["rel"].value.strip(),
                        "age": age_val,
                        "id_type": slot["id_type"].value,
                        "id_number": slot["id_num"].value.strip(),
                        "id_doc_path": mp,
                    }
                )
            tenant = await state.api.rpc(
                "owner_create_tenant_atomic",
                state.access_token,
                {
                    "p_is_literate": False,
                    "p_created_by_owner": True,
                    "p_full_name": name_f.value.strip(),
                    "p_room_number": (room_f.value or "").strip(),
                    "p_phone": t_phone,
                    "p_hometown": home_f.value.strip(),
                    "p_last_location": last_f.value.strip(),
                    "p_primary_id_type": clean_id_type,
                    "p_primary_id_number": clean_id_num,
                    "p_primary_id_doc_path": ap,
                    "p_emergency_contact_name": em_name_f.value.strip(),
                    "p_emergency_contact_relation": (em_rel_f.value or "").strip(),
                    "p_emergency_contact_phone": em_p,
                    "p_monthly_rent": rent_val,
                    "p_rent_due_day": due_val,
                    "p_move_in_date": today_ist_iso(),
                    "p_co_residents": staged_members,
                    "p_consent_accepted": True,
                    "p_privacy_notice_version": PRIVACY_NOTICE_VERSION,
                    "p_idempotency_key": idem_key,
                },
            )
            committed = True
            tid = tenant["id"]
            if t_email and t_pwd:
                await state.api.invoke("auth-pin", {"action": "owner_provision_tenant_email_login", "tenant_id": tid, "email": t_email, "password": t_pwd}, state.access_token)
            state.extra.pop("owner_cache", None)
            show_snack(state, "Tenant saved!")
            state.extra.pop("owner_subview", None)
            await render_owner_screen(state)
        except Exception as exc:
            if not committed and staged_paths:
                await state.api.delete_files(staged_paths, state.access_token)
            busy.visible = False
            state.page.update()
            show_api_error(state, exc)

    async def go_back() -> None:
        state.extra.pop("owner_subview", None)
        await render_owner_screen(state)

    save_btn.on_click = save_tenant
    c = card(
        [
            ft.Text(t("add_tenant", lang), size=18, weight=ft.FontWeight.BOLD, color=NAVY),
            name_f,
            room_f,
            phone_f,
            login_email_f,
            login_pwd_f,
            home_f,
            last_f,
            primary_id_dd,
            primary_id_f,
            aadhaar_box,
            em_name_f,
            em_rel_f,
            em_phone_f,
            rent_f,
            due_f,
            count_f,
            cores_col,
            consent_cb,
            ft.TextButton(content=ft.Text(t("privacy_policy", lang), size=12, color=BLUE), on_click=lambda _: show_privacy_dialog(state)),
            busy,
            save_btn,
        ]
    )
    body.controls = [c]
    mount_screen(state, make_appbar(state, t("add_tenant", lang), back_cb=go_back), body)


async def _render_edit_tenant(state: AppState, owner: Dict[str, Any], tenant: Dict[str, Any]) -> None:
    """Owner edits an active tenant's profile fields (F07)."""
    lang = state.lang
    tid = tenant["id"]
    name_f = text_field("Tenant Full Name *" if lang == "en" else "किरायेदार का पूरा नाम *", value=str(tenant.get("full_name") or ""))
    room_f = text_field(t("room_number", lang), value=str(tenant.get("room_number") or ""))
    phone_f = int_field("Tenant Mobile (Optional, 10 digits)" if lang == "en" else "मोबाइल (वैकल्पिक, 10 अंक)", value=str(tenant.get("phone") or ""), max_length=10)
    home_f = text_field(t("hometown", lang) + " *", value=str(tenant.get("hometown") or ""))
    last_f = text_field(t("last_location", lang) + " *", value=str(tenant.get("last_location") or ""))
    primary_id_dd = ft.Dropdown(
        label=t("primary_id_type", lang),
        value=str(tenant.get("primary_id_type") or "aadhaar"),
        options=[ft.DropdownOption(key=c, text=id_type_label(c, lang)) for c in APPROVED_PRIMARY_ID_TYPES],
        expand=True,
    )
    primary_id_f = text_field(t("primary_id_number", lang), value=str(tenant.get("primary_id_number") or tenant.get("aadhaar_number") or ""))
    em_name_f = text_field(t("em_name", lang) + " *", value=str(tenant.get("emergency_contact_name") or ""))
    em_rel_f = text_field(t("em_rel", lang), value=str(tenant.get("emergency_contact_relation") or ""))
    em_phone_f = int_field(t("em_phone", lang) + " *", value=str(tenant.get("emergency_contact_phone") or ""), max_length=10)

    save_btn = ft.FilledButton(data="write", content=t("save_submit", lang), bgcolor=GREEN, color="#FFFFFF")
    body = scroll_col([])

    def _valid_pid() -> bool:
        try:
            validate_primary_id(primary_id_dd.value or "aadhaar", primary_id_f.value or "")
            return True
        except Exception:
            return False

    val = FormValidator(
        state,
        body,
        save_btn,
        GREEN,
        lambda: [
            FieldRule("et_name", name_f, lambda: bool((name_f.value or "").strip()), "Enter tenant full name.", "किरायेदार का पूरा नाम भरें।"),
            FieldRule("et_phone", phone_f, lambda: not (phone_f.value or "").strip() or len(normalize_phone(phone_f.value)) == 10, "Mobile must be 10 digits or empty.", "मोबाइल 10 अंकों का हो या खाली छोड़ें।"),
            FieldRule("et_home", home_f, lambda: bool((home_f.value or "").strip()), "Enter hometown.", "मूल निवास भरें।"),
            FieldRule("et_last", last_f, lambda: bool((last_f.value or "").strip()), "Enter previous address.", "पिछला पता भरें।"),
            FieldRule("et_pid", primary_id_f, _valid_pid, "Valid ID number required (12 digits for Aadhaar).", "सही पहचान पत्र नंबर लिखें।"),
            FieldRule("et_emn", em_name_f, lambda: bool((em_name_f.value or "").strip()), "Enter emergency contact name.", "आपातकालीन नाम लिखें।"),
            FieldRule("et_emp", em_phone_f, lambda: len(normalize_phone(em_phone_f.value)) == 10, "Emergency phone must be 10 digits.", "आपातकालीन मोबाइल 10 अंकों का हो।"),
        ],
    )
    val.bind(name_f, phone_f, home_f, last_f, primary_id_dd, primary_id_f, em_name_f, em_phone_f)
    val.refresh(update_page=False)

    async def save_changes(_e: ft.ControlEvent) -> None:
        if not await val.validate_and_scroll():
            return
        try:
            pid_type, pid_num, aadhaar_num = validate_primary_id(primary_id_dd.value or "aadhaar", primary_id_f.value or "")
            ph = normalize_phone(phone_f.value) or None
            upd = {
                "full_name": (name_f.value or "").strip(),
                "room_number": (room_f.value or "").strip(),
                "phone": ph,
                "hometown": (home_f.value or "").strip(),
                "last_location": (last_f.value or "").strip(),
                "primary_id_type": pid_type,
                "primary_id_number": pid_num,
                "aadhaar_number": aadhaar_num,
                "emergency_contact_name": (em_name_f.value or "").strip(),
                "emergency_contact_relation": (em_rel_f.value or "").strip(),
                "emergency_contact_phone": normalize_phone(em_phone_f.value),
            }
            await state.api.update("tenants", state.access_token, {"id": f"eq.{tid}"}, upd)
            show_snack(state, "Tenant profile updated!" if lang == "en" else "किरायेदार विवरण अपडेट हो गया!")
            state.extra["owner_subview"] = ("tenant_detail", tid)
            await render_owner_screen(state)
        except Exception as exc:
            show_api_error(state, exc)

    save_btn.on_click = save_changes

    async def go_back() -> None:
        state.extra["owner_subview"] = ("tenant_detail", tid)
        await render_owner_screen(state, from_bg=True)

    body.controls = [
        card([name_f, room_f, phone_f, home_f, last_f, primary_id_dd, primary_id_f, em_name_f, em_rel_f, em_phone_f, save_btn])
    ]
    mount_screen(state, make_appbar(state, f"{t('edit_tenant_profile', lang)} — {tenant.get('full_name', '')}", back_cb=go_back), body)


async def _render_tenant_detail(state: AppState, owner: Dict[str, Any], tenant_id: str) -> None:
    lang = state.lang
    tenant = await state.api.select("tenants", state.access_token, {"id": f"eq.{tenant_id}"}, single=True)
    if not tenant or tenant.get("lifecycle_status") in ("deleted", "purged"):
        state.extra.pop("owner_subview", None)
        await render_owner_screen(state)
        return

    async def _safe_rpc(fn: str, args: Dict[str, Any]) -> Any:
        try:
            return await state.api.rpc(fn, state.access_token, args)
        except Exception:
            return None

    month_curr = current_billing_month()
    members, rent_hist, pay_rpc, ledger = await asyncio.gather(
        state.api.select("household_members", state.access_token, {"tenant_id": f"eq.{tenant_id}", "is_active": "eq.true", "order": "created_at.asc"}),
        state.api.select("rent_history", state.access_token, {"tenant_id": f"eq.{tenant_id}", "order": "effective_from.desc,created_at.desc", "limit": "20"}),
        _safe_rpc("get_payments_page", {"p_tenant_id": tenant_id, "p_limit": 25, "p_offset": 0}),
        _safe_rpc("get_tenant_ledger", {"p_tenant_id": tenant_id, "p_month": month_curr}),
    )
    if isinstance(pay_rpc, dict) and "payments" in pay_rpc:
        payments = pay_rpc.get("payments") or []
    else:
        payments = await state.api.select("payments", state.access_token, {"tenant_id": f"eq.{tenant_id}", "order": "billing_month.desc,created_at.desc", "limit": "25"})
    is_vacated = tenant.get("lifecycle_status") == "vacated"
    ledger_d = ledger if isinstance(ledger, dict) else {}
    eff_rent = float(ledger_d.get("effective_rent_today") if ledger_d.get("effective_rent_today") is not None else (tenant.get("monthly_rent") or 0))
    net_due = float(ledger_d.get("net_balance_due") or 0)
    m_stat = str(ledger_d.get("month_status") or ("rent_not_set" if eff_rent <= 0 else "unpaid"))

    async def go_back() -> None:
        state.extra.pop("owner_subview", None)
        await render_owner_screen(state)

    body = scroll_col([], spacing=10)
    controls: List[ft.Control] = []

    # Summary & Docs (approved owner always sees FULL primary ID + doc directly, no masking/reveal step)
    p_type = str(tenant.get("primary_id_type") or "aadhaar")
    p_num = str(tenant.get("primary_id_number") or tenant.get("aadhaar_number") or "-")
    p_doc = tenant.get("primary_id_doc_path") or tenant.get("aadhaar_doc_path")
    doc_btns: List[ft.Control] = []
    if p_doc:
        doc_btns.append(ft.OutlinedButton(content=f"{id_type_label(p_type)} Doc", on_click=lambda _e, dp=p_doc: state.page.run_task(open_doc_url, state, dp)))
    if tenant.get("secondary_id_doc_path"):
        doc_btns.append(ft.OutlinedButton(content="Secondary ID", on_click=lambda _: state.page.run_task(open_doc_url, state, tenant["secondary_id_doc_path"])))
    if tenant.get("phone"):
        doc_btns.append(ft.OutlinedButton(content=f"Call {tenant['phone']}", icon=ft.Icons.CALL, on_click=lambda _: state.page.run_task(state.url_launcher.launch_url, f"tel:{tenant['phone']}")))
    if not is_vacated:
        doc_btns.append(
            ft.OutlinedButton(
                data="write",
                content=t("edit_tenant_profile", lang),
                icon=ft.Icons.EDIT,
                on_click=lambda _e: state.extra.update({"owner_subview": ("edit_tenant", tenant)}) or state.page.run_task(render_owner_screen, state, True),
            )
        )

    rent_str = f"₹{format_inr(eff_rent)}" if eff_rent > 0 else t("rent_not_set", lang)
    ledger_line = f"{month_curr}: Approved ₹{format_inr(ledger_d.get('current_month_approved_paid', 0))}"
    if float(ledger_d.get("arrears_prior") or 0) > 0:
        ledger_line += f" • Arrears ₹{format_inr(ledger_d['arrears_prior'])}"
    if net_due > 0 and m_stat != "rent_not_set":
        ledger_line += f" • Balance Due ₹{format_inr(net_due)}"
    elif float(ledger_d.get("advance_balance") or 0) > 0:
        ledger_line += f" • Advance ₹{format_inr(ledger_d['advance_balance'])}"

    controls.append(
        card(
            [
                wrap_row([ft.Text(f"{tenant['full_name']} ({tenant.get('tenant_code', '')})", size=18, weight=ft.FontWeight.BOLD, color=NAVY), status_badge("vacated" if is_vacated else tenant.get("approval_status", "pending"), lang), status_badge(m_stat, lang)]),
                ft.Text(f"{t('room_number', lang)}: {tenant.get('room_number') or '-'} • Rent: {rent_str}", size=14, weight=ft.FontWeight.W_600),
                ft.Text(ledger_line, size=12, color=NAVY),
                ft.Text(f"{t('hometown', lang)}: {tenant.get('hometown', '-')} • Prev: {tenant.get('last_location', '-')}", size=13),
                ft.Text(f"{id_type_label(p_type)}: {p_num}", size=13, weight=ft.FontWeight.W_600),
                ft.Text(f"Emergency: {tenant.get('emergency_contact_name', '-')} ({tenant.get('emergency_contact_phone', '-')})", size=13),
                wrap_row(doc_btns) if doc_btns else ft.Container(height=0),
            ]
        )
    )

    if not is_vacated:
        # Rent update with effective_from + rent_history (E02, E07, E18)
        rent_f = int_field(t("monthly_rent", lang) + " *", value=str(int(eff_rent)))
        rent_v_ref: Dict[str, Any] = {}
        r_eff_row, r_eff = date_picker_field(
            state,
            t("effective_from", lang),
            value=today_ist_iso(),
            hint="YYYY-MM-DD",
            on_pick=lambda: rent_v_ref["v"].refresh() if rent_v_ref.get("v") else state.page.update(),
        )
        r_reason = text_field("Rent Reason (Optional)")
        rent_btn = ft.FilledButton(data="write", content="Update Rent", bgcolor=BLUE, color="#FFFFFF")
        rent_v = FormValidator(
            state,
            body,
            rent_btn,
            BLUE,
            lambda: [
                FieldRule("td_rent", rent_f, lambda: (rent_f.value or "").strip().isdigit(), "Enter monthly rent (0 or more).", "मासिक किराया दर्ज करें।"),
                FieldRule("td_reff", r_eff, lambda: len((r_eff.value or "").strip()) == 10, "Enter effective date (YYYY-MM-DD).", "लागू तिथि (YYYY-MM-DD) दर्ज करें।"),
            ],
        )
        rent_v_ref["v"] = rent_v
        rent_v.bind(rent_f, r_eff)
        rent_v.refresh(update_page=False)

        async def update_rent(e: ft.ControlEvent) -> None:
            if not await rent_v.validate_and_scroll():
                return
            try:
                val = parse_whole_number(rent_f.value or "", "Monthly rent", minimum=0)
                await state.api.rpc(
                    "owner_update_rent",
                    state.access_token,
                    {
                        "p_tenant_id": tenant_id,
                        "p_new_rent": val,
                        "p_effective_from": (r_eff.value or today_ist_iso()).strip(),
                        "p_reason": (r_reason.value or "").strip(),
                    },
                )
                show_snack(state, "Rent schedule saved! Tenant notified.")
                await _render_tenant_detail(state, owner, tenant_id)
            except Exception as exc:
                show_api_error(state, exc)

        rent_btn.on_click = update_rent
        rh_items: List[ft.Control] = [ft.Text("Fix / Update Monthly Rent", weight=ft.FontWeight.BOLD), rent_f, r_eff_row, r_reason, rent_btn]
        if ledger_d.get("scheduled_rent_change"):
            sc = ledger_d["scheduled_rent_change"]
            rh_items.append(ft.Text(f"Scheduled from {sc['effective_from']}: ₹{format_inr(sc['new_rent'])}", size=12, color=AMBER, weight=ft.FontWeight.BOLD))
        if rent_hist:
            rh_items.append(ft.Divider(height=6))
            rh_items.append(ft.Text(t("rent_history", lang), weight=ft.FontWeight.BOLD, size=13, color=NAVY))
            for rh in rent_hist[:10]:
                rs = f" ({rh['reason']})" if rh.get("reason") else ""
                rh_items.append(ft.Text(f"• ₹{format_inr(rh.get('old_rent', 0))} → ₹{format_inr(rh.get('new_rent', 0))} [{rh.get('effective_from', '')}]{rs}", size=12, color=MUTED))
        controls.append(card(rh_items))

        # Provision Optional Email + Password Login
        p_email = text_field("Tenant Login Email *", value=str(tenant.get("email") or ""), keyboard_type=ft.KeyboardType.EMAIL)
        p_pwd = text_field("Password (min 8 chars) *", password=True)
        login_btn = ft.FilledButton(data="write", content="Save Email Login", bgcolor=NAVY, color="#FFFFFF")
        login_v = FormValidator(
            state,
            body,
            login_btn,
            NAVY,
            lambda: [
                FieldRule("td_pemail", p_email, lambda: "@" in (p_email.value or "") and "." in (p_email.value or "").split("@")[-1], "Enter valid Email ID.", "सही ईमेल डालें।"),
                FieldRule("td_ppwd", p_pwd, lambda: len(p_pwd.value or "") >= 8, "Password must be at least 8 chars.", "पासवर्ड कम से कम 8 अक्षर का हो।"),
            ],
        )
        login_v.bind(p_email, p_pwd)
        login_v.refresh(update_page=False)

        async def set_login(e: ft.ControlEvent) -> None:
            if not await login_v.validate_and_scroll():
                return
            em = (p_email.value or "").strip().lower()
            pw = p_pwd.value or ""
            try:
                await state.api.invoke("auth-pin", {"action": "owner_provision_tenant_email_login", "tenant_id": tenant_id, "email": em, "password": pw}, state.access_token)
                show_snack(state, "Tenant Email login updated!")
                await _render_tenant_detail(state, owner, tenant_id)
            except Exception as exc:
                show_api_error(state, exc)

        login_btn.on_click = set_login
        controls.append(card([ft.Text("Tenant Email Login (Optional)", weight=ft.FontWeight.BOLD), p_email, p_pwd, login_btn]))

        # Log payment (suggested balance E04, unselected method E05, confirmation E06, date E07, screenshot/note E09)
        sugg_amt = str(int(round(net_due))) if net_due > 0 else ""
        pm_m = text_field(t("billing_month", lang) + " *", value=month_curr)
        pm_v_ref: Dict[str, Any] = {}
        pm_d_row, pm_d = date_picker_field(
            state,
            "Payment Date (YYYY-MM-DD) *",
            value=today_ist_iso(),
            on_pick=lambda: pm_v_ref["v"].refresh() if pm_v_ref.get("v") else state.page.update(),
        )
        pm_a = int_field(t("amount_paid", lang) + " *", value=sugg_amt)
        pm_mode = ft.Dropdown(
            label=t("payment_method", lang) + " *",
            value="",
            options=[
                ft.DropdownOption(key="", text=t("select_payment_method", lang)),
                ft.DropdownOption(key="cash", text=payment_method_label("cash", lang)),
                ft.DropdownOption(key="upi", text=payment_method_label("upi", lang)),
                ft.DropdownOption(key="bank_transfer", text=payment_method_label("bank_transfer", lang)),
                ft.DropdownOption(key="other", text=payment_method_label("other", lang)),
            ],
            expand=True,
        )
        pm_txn = text_field(t("txn_id", lang) + " *")
        pm_doc = PickedDoc()
        pm_lbl = ft.Text("Optional JPG/PDF <= 2 MB" if lang == "en" else "वैकल्पिक JPG/PDF <= 2 MB", size=12, color=MUTED)
        pm_ss_box = file_upload_box(state, t("pick_ss", lang), pm_doc, pm_lbl, pm_v_ref)
        pm_note = text_field(t("note", lang))
        pm_txn_box = ft.Column([pm_txn, pm_ss_box], visible=False, spacing=8)
        pay_btn = ft.FilledButton(data="write", content="Record Already-Made Payment" if lang == "en" else "भुगतान दर्ज करें", bgcolor=GREEN, color="#FFFFFF")

        def pay_rules() -> List[FieldRule]:
            rules = [
                FieldRule("td_pm_m", pm_m, lambda: bool((pm_m.value or "").strip()), "Enter billing month (YYYY-MM).", "भुगतान का महीना लिखें।"),
                FieldRule("td_pm_d", pm_d, lambda: len((pm_d.value or "").strip()) == 10, "Enter payment date (YYYY-MM-DD).", "भुगतान की तारीख डालें।"),
                FieldRule("td_pm_a", pm_a, lambda: (pm_a.value or "").strip().isdigit() and int((pm_a.value or "").strip()) >= 1, "Enter paid amount (at least ₹1).", "राशि दर्ज करें (कम से कम ₹1)।"),
                FieldRule("td_pm_mode", pm_mode, lambda: (pm_mode.value or "") in ("cash", "upi", "bank_transfer", "other"), "Choose payment mode.", "भुगतान का तरीका चुनें।"),
            ]
            if (pm_mode.value or "") in ("upi", "bank_transfer", "other"):
                rules.append(FieldRule("td_pm_txn", pm_txn, lambda: bool((pm_txn.value or "").strip()), "Enter Transaction / Reference ID.", "ट्रांज़ैक्शन आईडी लिखें।"))
            return rules

        pay_v = FormValidator(state, body, pay_btn, GREEN, pay_rules)
        pm_v_ref["v"] = pay_v
        pm_mode.on_select = lambda _: setattr(pm_txn_box, "visible", (pm_mode.value or "") not in ("", "cash")) or pay_v.refresh()
        pay_v.bind(pm_m, pm_d, pm_a, pm_txn)
        pay_v.refresh(update_page=False)

        async def do_insert_pay() -> None:
            try:
                amt = parse_whole_number(pm_a.value or "", "Amount", minimum=1)
                mode = pm_mode.value or ""
                txn = "" if mode == "cash" else (pm_txn.value or "").strip()
                ss_path = None
                if mode != "cash" and pm_doc.data:
                    ss_path = await state.api.upload_file(f"{tenant_id}/payments/{uuid.uuid4().hex[:10]}.{pm_doc.ext}", state.access_token, pm_doc.data, pm_doc.content_type)
                await state.api.insert(
                    "payments",
                    state.access_token,
                    {
                        "tenant_id": tenant_id,
                        "owner_id": owner["id"],
                        "billing_month": (pm_m.value or month_curr).strip(),
                        "expected_rent": int(eff_rent),
                        "amount_paid": amt,
                        "payment_method": mode,
                        "payment_date": (pm_d.value or today_ist_iso()).strip(),
                        "transaction_id": txn,
                        "screenshot_path": ss_path,
                        "reference_note": (pm_note.value or "").strip(),
                        "logged_by_user_id": owner["id"],
                        "logged_by_role": "owner",
                    },
                )
                show_snack(state, "Payment recorded!")
                await _render_tenant_detail(state, owner, tenant_id)
            except Exception as exc:
                show_api_error(state, exc)

        async def add_pay(e: ft.ControlEvent) -> None:
            if not await pay_v.validate_and_scroll():
                return
            summary_txt = f"{tenant['full_name']} • {(pm_m.value or '').strip()} • ₹{pm_a.value} • {payment_method_label(pm_mode.value or '', lang)}"
            show_confirm(state, "Confirm Payment Details", summary_txt, "Record Payment", do_insert_pay, danger=False)

        pay_btn.on_click = add_pay
        controls.append(card([ft.Text(t("log_payment", lang), weight=ft.FontWeight.BOLD), pm_m, pm_d_row, pm_a, pm_mode, pm_txn_box, pm_note, pay_btn]))

        # Vacate notice & Confirm Vacated (only after profile approval)
        if tenant.get("approval_status") == "approved":
            vd_f = text_field(t("vacate_date", lang), value=str(tenant.get("vacate_date") or today_ist_iso()))
            vr_f = text_field(t("vacate_reason", lang), value=str(tenant.get("vacate_reason") or ""))

            async def do_set_vac(e: ft.ControlEvent) -> None:
                try:
                    await state.api.rpc("set_vacate_notice", state.access_token, {"p_tenant_id": tenant_id, "p_vacate_date": (vd_f.value or "").strip(), "p_reason": (vr_f.value or "").strip()})
                    show_snack(state, "Vacate date set and tenant alerted!")
                    await _render_tenant_detail(state, owner, tenant_id)
                except Exception as exc:
                    show_api_error(state, exc)

            def do_confirm_vac() -> None:
                def mutate(c: Dict[str, Any]) -> None:
                    moved = None
                    keep = []
                    for x in c["active_tenants"]:
                        if x["id"] == tenant_id:
                            moved = dict(x)
                            moved["lifecycle_status"] = "vacated"
                            moved["vacated_at"] = datetime.now(timezone.utc).isoformat()
                        else:
                            keep.append(x)
                    c["active_tenants"] = keep
                    if moved:
                        c["old_tenants"].insert(0, moved)

                state.extra.pop("owner_subview", None)
                state.owner_tab = 3
                _run_optimistic_owner(
                    state,
                    mutate,
                    lambda: state.api.invoke("auth-pin", {"action": "owner_confirm_vacate", "tenant_id": tenant_id}, state.access_token),
                    "Tenant vacated! Saved in Old Tenants (syncing)...",
                )

            controls.append(
                card(
                    [
                        ft.Text(t("vacate_title", lang), weight=ft.FontWeight.BOLD, color=NAVY),
                        vd_f,
                        vr_f,
                        wrap_row(
                            [
                                ft.OutlinedButton(data="write", content=t("set_vacate", lang), on_click=do_set_vac),
                                ft.FilledButton(data="write", 
                                    content=t("confirm_vacated", lang),
                                    bgcolor=AMBER,
                                    color="#FFFFFF",
                                    on_click=lambda _: show_confirm(
                                        state,
                                        t("confirm_vacated", lang),
                                        "Confirm tenant has vacated? Their login account will be deleted and data saved in Old Tenants for 6 months.",
                                        t("confirm_vacated", lang),
                                        do_confirm_vac,
                                        danger=True,
                                    ),
                                ),
                            ]
                        ),
                    ]
                )
            )

        # Delete Tenant with explicit warning (available for both active and vacated tenants)
    def do_delete_tenant() -> None:
        def mutate(c: Dict[str, Any]) -> None:
            c["active_tenants"] = [x for x in c["active_tenants"] if x["id"] != tenant_id]
            c["old_tenants"] = [x for x in c["old_tenants"] if x["id"] != tenant_id]

        state.extra.pop("owner_subview", None)
        _run_optimistic_owner(
            state,
            mutate,
            lambda: state.api.invoke("auth-pin", {"action": "owner_delete_tenant", "tenant_id": tenant_id}, state.access_token),
            "Tenant deleted!",
        )

    controls.append(
        card(
            [
                ft.Text(t("delete_tenant", lang), weight=ft.FontWeight.BOLD, color=RED),
                ft.Text(t("delete_warning", lang), size=12, color=MUTED),
                ft.FilledButton(data="write", 
                    content=t("delete_tenant", lang),
                    bgcolor=RED,
                    color="#FFFFFF",
                    on_click=lambda _: show_confirm(state, t("delete_tenant", lang), t("delete_warning", lang), t("delete_tenant", lang), do_delete_tenant, danger=True),
                ),
            ],
            bgcolor="#FFF5F5",
            border_color="#F2B8B5",
        )
    )

    # Co-residents & Payments summary (full unmasked IDs + doc links for approved owner)
    mem_ctrls: List[ft.Control] = [ft.Text(f"People living with tenant ({len(members)})", weight=ft.FontWeight.BOLD)]
    for m in members:
        mem_row: List[ft.Control] = [
            ft.Text(f"• {m['full_name']} ({m.get('relation', '')}) — {id_type_label(m.get('id_type', ''))}: {m.get('id_number', '')} [{m.get('status')}]", size=13),
        ]
        if m.get("id_doc_path"):
            mem_row.append(ft.OutlinedButton(content="Open ID Doc", on_click=lambda _e, dp=m["id_doc_path"]: state.page.run_task(open_doc_url, state, dp)))
        mem_ctrls.append(wrap_row(mem_row))
    controls.append(card(mem_ctrls))

    pay_ctrls: List[ft.Control] = [ft.Text(f"Payments ({len(payments)})", weight=ft.FontWeight.BOLD)]
    for p in payments[:25]:
        p_btns: List[ft.Control] = [
            ft.OutlinedButton(content=t("view_receipt", lang), on_click=lambda _e, pay=p: state.page.run_task(show_receipt_dialog, state, pay)),
        ]
        if not is_vacated and p.get("approval_status") == "pending":
            async def _app_p(_e: ft.ControlEvent, pid: str = p["id"]) -> None:
                try:
                    await state.api.rpc("owner_review_payment", state.access_token, {"p_payment_id": pid, "p_decision": "approve", "p_note": ""})
                    show_snack(state, "Payment approved!")
                    await _render_tenant_detail(state, owner, tenant_id)
                except Exception as exc:
                    show_api_error(state, exc)

            def _rej_p(_e: ft.ControlEvent, pid: str = p["id"]) -> None:
                async def _send(rs: str) -> None:
                    try:
                        await state.api.rpc("owner_review_payment", state.access_token, {"p_payment_id": pid, "p_decision": "reject", "p_note": rs})
                        show_snack(state, "Payment rejected!")
                        await _render_tenant_detail(state, owner, tenant_id)
                    except Exception as exc:
                        show_api_error(state, exc)
                show_reason_dialog(state, t("reject", lang), t("reason_required", lang), t("reject", lang), _send, danger=True)

            p_btns.append(ft.FilledButton(data="write", content=t("approve", lang), bgcolor=GREEN, color="#FFFFFF", on_click=_app_p))
            p_btns.append(ft.OutlinedButton(data="write", content=t("reject", lang), on_click=_rej_p))
        elif not is_vacated and p.get("approval_status") == "approved":
            def _rev_p(_e: ft.ControlEvent, pid: str = p["id"]) -> None:
                async def _send(rs: str) -> None:
                    try:
                        await state.api.rpc("owner_reverse_payment", state.access_token, {"p_payment_id": pid, "p_reason": rs})
                        show_snack(state, "Payment reversed!")
                        await _render_tenant_detail(state, owner, tenant_id)
                    except Exception as exc:
                        show_api_error(state, exc)
                show_reason_dialog(state, t("reverse_payment", lang), t("reason_required", lang), t("reverse_payment", lang), _send, danger=False)

            p_btns.append(ft.OutlinedButton(data="write", content=t("reverse_payment", lang), on_click=_rev_p))
        pay_ctrls.append(
            ft.Column(
                [
                    wrap_row([ft.Text(f"• {p['billing_month']} — ₹{format_inr(p['amount_paid'])} ({payment_method_label(p['payment_method'], lang)})", size=13, weight=ft.FontWeight.W_600), status_badge(p.get("approval_status", "pending"), lang)]),
                    wrap_row(p_btns),
                ],
                spacing=4,
            )
        )
    controls.append(card(pay_ctrls))

    body.controls = controls
    mount_screen(state, make_appbar(state, tenant["full_name"], back_cb=go_back), body)


async def render_owner_screen(state: AppState, from_bg: bool = False) -> None:
    lang = state.lang
    cache = state.extra.get("owner_cache")
    if cache is None:
        mount_screen(state, make_appbar(state, t("app_name", lang)), ft.Column([ft.ProgressBar(), ft.Text("Loading...", color=MUTED)], spacing=10))
        try:
            cache = await _fetch_owner_data(state)
            state.extra["owner_cache"] = cache
        except Exception as exc:
            show_api_error(state, exc)
            return
    elif not from_bg and not state.extra.get("owner_subview"):
        _sync_owner_bg(state)

    owner = cache.get("owner")
    if not owner:
        show_snack(state, "Owner profile not found.", is_error=True)
        return

    sub = state.extra.get("owner_subview")
    if sub == "settings":
        await _render_owner_settings(state, owner)
        return

    read_only = _is_read_only(owner)
    state.extra["owner_read_only"] = read_only
    if owner.get("approval_status") != "approved" and not read_only:
        c = card(
            [
                wrap_row([ft.Text(owner["property_name"], size=18, weight=ft.FontWeight.BOLD, color=NAVY), status_badge(owner.get("approval_status", "pending"))]),
                ft.Text(f"{t('owner_id', lang)}: {owner.get('owner_code', '-')}", color=BLUE, weight=ft.FontWeight.W_600),
                ft.Text("Your property owner account is waiting for Admin approval." if owner.get("approval_status") == "pending" else f"Rejected: {owner.get('approval_note', '')}", size=14),
                ft.OutlinedButton(content="Edit Profile Settings", on_click=lambda _: state.extra.update({"owner_subview": "settings"}) or state.page.run_task(render_owner_screen, state, True)),
            ]
        )
        mount_screen(state, make_appbar(state, t("app_name", lang)), ft.ListView(expand=True, controls=[c]))
        return

    if sub == "add_tenant" and not read_only:
        await _render_add_tenant(state, owner)
        return
    if isinstance(sub, tuple) and sub[0] == "edit_tenant" and not read_only:
        await _render_edit_tenant(state, owner, sub[1])
        return
    if isinstance(sub, tuple) and sub[0] == "tenant_detail":
        await _render_tenant_detail(state, owner, sub[1])
        return

    month = str(cache.get("pay_month") or current_billing_month())
    active_tenants = cache["active_tenants"]
    old_tenants = cache["old_tenants"]
    members = cache["members"]
    payments = cache["payments"]
    payments_total = int(cache.get("payments_total") or len(payments))
    summary = cache.get("summary") or {}
    totals = summary.get("totals") or {}
    summary_by_tid = {str(r["id"]): r for r in (summary.get("tenants") or []) if r.get("id")}

    mem_by_t: Dict[str, List[Dict[str, Any]]] = {}
    for m in members:
        mem_by_t.setdefault(m["tenant_id"], []).append(m)
    paid_month: Dict[str, float] = {}
    for p in payments:
        if p.get("billing_month") == month and p.get("approval_status") == "approved":
            paid_month[p["tenant_id"]] = paid_month.get(p["tenant_id"], 0.0) + float(p["amount_paid"] or 0)

    async def on_nav(e: ft.ControlEvent) -> None:
        state.owner_tab = int(e.control.selected_index)
        await render_owner_screen(state, from_bg=True)
        _sync_owner_bg(state)

    active_tids = {x["id"] for x in active_tenants}
    pend_approvals_count = (
        sum(1 for x in active_tenants if x.get("approval_status") == "pending")
        + sum(1 for m in members if m.get("status") in ("pending_add", "pending_edit", "pending_remove") and m["tenant_id"] in active_tids)
        + sum(1 for p in payments if p.get("approval_status") == "pending")
    )
    navbar = ft.NavigationBar(
        selected_index=state.owner_tab,
        on_change=on_nav,
        destinations=[
            ft.NavigationBarDestination(icon=ft.Icons.APARTMENT_OUTLINED, selected_icon=ft.Icons.APARTMENT, label=t("nav_tenants", lang)),
            ft.NavigationBarDestination(icon=ft.Icons.FACT_CHECK_OUTLINED, selected_icon=ft.Icons.FACT_CHECK, label=nav_badge_label(t("nav_approvals", lang), pend_approvals_count)),
            ft.NavigationBarDestination(icon=ft.Icons.PAYMENTS_OUTLINED, selected_icon=ft.Icons.PAYMENTS, label=t("nav_payments", lang)),
            ft.NavigationBarDestination(icon=ft.Icons.HISTORY_OUTLINED, selected_icon=ft.Icons.HISTORY, label=t("nav_old_tenants", lang)),
        ],
    )

    body = scroll_col([], spacing=10)
    controls: List[ft.Control] = []

    if state.owner_tab == 0:
        total_collected = float(totals.get("total_approved_collected_month")) if "total_approved_collected_month" in totals else sum(paid_month.values())
        total_expected = float(totals.get("total_expected_month") or sum(float(x.get("monthly_rent") or 0) for x in active_tenants))
        total_pend_amt = float(totals.get("total_pending_all") or 0)
        total_out_amt = float(totals.get("total_outstanding") or 0)
        as_of_str = str(summary.get("as_of_ist") or today_ist_iso())
        hero_items: List[ft.Control] = [
            wrap_row(
                [
                    ft.Text(f"{owner['property_name']} ({owner['owner_code']})", size=16, weight=ft.FontWeight.BOLD, color=NAVY),
                    ft.TextButton(content=ft.Text("Settings", color=BLUE), on_click=lambda _: state.extra.update({"owner_subview": "settings"}) or state.page.run_task(render_owner_screen, state)),
                ]
            ),
            ft.Text(f"₹{format_inr(total_collected)}", size=28, weight=ft.FontWeight.BOLD, color=GREEN),
            ft.Text(f"Active: {int(totals.get('active_tenants') or len(active_tenants))} • Collected ({month}): ₹{format_inr(total_collected)} / ₹{format_inr(total_expected)}", size=13, color=NAVY),
            ft.Text(f"Due: ₹{format_inr(total_out_amt)}  •  As of {as_of_str} IST", size=11, color=MUTED),
        ]
        if total_pend_amt > 0:
            hero_items.append(
                ft.TextButton(
                    content=ft.Text(f"{t('pending_approval_amt', lang)}: ₹{format_inr(total_pend_amt)} →", color=AMBER, weight=ft.FontWeight.BOLD),
                    on_click=lambda _: setattr(state, "owner_tab", 1) or state.page.run_task(render_owner_screen, state),
                )
            )
        controls.append(card(hero_items, bgcolor="#EEF4FF", border_color="#C7DAFE"))

        vacate_alerts = [it for it in active_tenants if it.get("vacate_date")]
        if vacate_alerts:
            va_items: List[ft.Control] = [ft.Text(f"{t('vacate_title', lang)} ({len(vacate_alerts)})", weight=ft.FontWeight.BOLD, color=AMBER)]
            for vt in vacate_alerts:
                async def confirm_vac(_e: ft.ControlEvent, v_id: str = vt["id"], v_name: str = vt["full_name"]) -> None:
                    async def run_conf() -> None:
                        await state.api.invoke("auth-pin", {"action": "owner_confirm_vacate", "tenant_id": v_id}, state.access_token)
                        show_snack(state, f"{v_name} vacated! Saved in Old Tenants for 6 months.")
                        await render_owner_screen(state)
                    show_confirm(state, t("confirm_vacated", lang), f"Confirm {v_name} has vacated? Login account will be deleted.", t("confirm_vacated", lang), run_conf, danger=True)

                va_items.append(
                    wrap_row(
                        [
                            ft.Text(f"{vt['full_name']} ({vt.get('room_number') or vt['tenant_code']}): {vt['vacate_date']}", size=13),
                            ft.FilledButton(data="write", content=t("confirm_vacated", lang), bgcolor=RED, color="#FFFFFF", on_click=confirm_vac),
                        ]
                    )
                )
            controls.append(card(va_items, bgcolor="#FEF7E0", border_color="#F6D58E"))

        # Instant no-reload search + Add Tenant button
        tenant_cards_col = ft.Column(spacing=10)
        search_f = text_field(t("search_hint", lang))

        def render_cards(query_str: str = "") -> None:
            q = query_str.strip().lower()
            tenant_cards_col.controls.clear()
            for item in active_tenants:
                m_list = mem_by_t.get(item["id"], [])
                m_names = " ".join(m.get("full_name", "") for m in m_list)
                blob = f"{item.get('full_name','')} {item.get('room_number','')} {item.get('phone','')} {item.get('tenant_code','')} {m_names}".lower()
                if q and q not in blob:
                    continue
                s_row = summary_by_tid.get(item["id"])
                if s_row:
                    paid = float(s_row.get("paid_curr") or 0)
                    rent = float(s_row.get("effective_rent_today") if s_row.get("effective_rent_today") is not None else (item.get("monthly_rent") or 0))
                    m_stat = str(s_row.get("month_status") or "rent_not_set")
                    pend_amt = float(s_row.get("pending_all") or 0)
                    net_due_card = float(s_row.get("net_balance_due") or 0)
                    adv_card = float(s_row.get("advance_balance") or 0)
                    is_ov = bool(s_row.get("is_overdue"))
                else:
                    paid = paid_month.get(item["id"], 0.0)
                    rent = float(item.get("monthly_rent") or 0)
                    m_stat = "rent_not_set" if rent <= 0 else ("paid" if paid >= rent else ("partial" if paid > 0 else "unpaid"))
                    pend_amt = 0.0
                    net_due_card = max(0.0, rent - paid)
                    adv_card = max(0.0, paid - rent)
                    is_ov = False
                approved_mems = sum(1 for m in m_list if m.get("status") == "approved")

                def open_t(_e: ft.ControlEvent, tid_val: str = item["id"]) -> None:
                    state.extra["owner_subview"] = ("tenant_detail", tid_val)
                    state.page.run_task(render_owner_screen, state)

                rent_txt = f"₹{format_inr(rent)}" if rent > 0 else t("rent_not_set", lang)
                bal_txt = f"Rent: {rent_txt} • Paid ({month}): ₹{format_inr(paid)}"
                if net_due_card > 0 and m_stat != "rent_not_set":
                    bal_txt += f" • Due: ₹{format_inr(net_due_card)}"
                elif adv_card > 0:
                    bal_txt += f" • Adv: ₹{format_inr(adv_card)}"
                badges = [
                    ft.Text(item["full_name"], size=16, weight=ft.FontWeight.BOLD, color=BLUE),
                    status_badge(item.get("approval_status", "pending"), lang),
                    status_badge(m_stat, lang),
                ]
                if is_ov:
                    badges.append(status_badge("overdue", lang))

                c = card(
                    [
                        wrap_row(badges),
                        ft.Text(f"{item.get('room_number') or '-'}  •  {item.get('tenant_code', '')}  •  People living in room: {1 + approved_mems}", size=12, color=MUTED),
                        ft.Text(bal_txt, size=13, weight=ft.FontWeight.W_600),
                        ft.Text(f"Pending approval: ₹{format_inr(pend_amt)}", size=12, color=AMBER, weight=ft.FontWeight.BOLD) if pend_amt > 0 else ft.Container(height=0),
                        ft.Text(f"Vacate Date: {item['vacate_date']}", size=12, color=RED, weight=ft.FontWeight.BOLD) if item.get("vacate_date") else ft.Container(height=0),
                    ]
                )
                c.on_click = open_t
                tenant_cards_col.controls.append(c)
            if not tenant_cards_col.controls:
                tenant_cards_col.controls.append(card([ft.Text("No matching tenants.", color=MUTED)]))

        search_f.on_change = lambda e: (render_cards(e.control.value or ""), state.page.update())
        render_cards("")
        controls.append(
            wrap_row(
                [
                    ft.FilledButton(data="write", 
                        content=t("add_tenant", lang),
                        bgcolor=GREEN,
                        color="#FFFFFF",
                        on_click=lambda _: state.extra.update({"owner_subview": "add_tenant"}) or state.page.run_task(render_owner_screen, state),
                    )
                ]
            )
        )
        controls.append(search_f)
        controls.append(tenant_cards_col)

    elif state.owner_tab == 1:
        t_map = {x["id"]: x for x in active_tenants}
        pend_t = [x for x in active_tenants if x.get("approval_status") == "pending"]
        pend_m = [m for m in members if m.get("status") in ("pending_add", "pending_edit", "pending_remove") and m["tenant_id"] in t_map]
        pend_c = [p for p in payments if p.get("approval_status") == "pending"]

        for x in pend_t:
            def rev_t(_e: ft.ControlEvent, tid: str = x["id"], dec: str = "approve") -> None:
                def mutate(c: Dict[str, Any]) -> None:
                    for row in c["active_tenants"]:
                        if row["id"] == tid:
                            row["approval_status"] = "approved" if dec == "approve" else "rejected"
                _run_optimistic_owner(state, mutate, lambda: state.api.rpc("owner_review_tenant", state.access_token, {"p_tenant_id": tid, "p_decision": dec, "p_note": ""}), "Tenant review saved!")

            pt_type = str(x.get("primary_id_type") or "aadhaar")
            pt_num = str(x.get("primary_id_number") or x.get("aadhaar_number") or "-")
            pt_doc = x.get("primary_id_doc_path") or x.get("aadhaar_doc_path")
            pt_btns: List[ft.Control] = [
                ft.FilledButton(data="write", content=t("approve", lang), bgcolor=GREEN, color="#FFFFFF", on_click=lambda e, i=x["id"]: rev_t(e, i, "approve")),
                ft.OutlinedButton(data="write", content=t("reject", lang), on_click=lambda e, i=x["id"]: rev_t(e, i, "reject")),
            ]
            if pt_doc:
                pt_btns.append(ft.OutlinedButton(content="Open ID Doc", on_click=lambda _e, dp=pt_doc: state.page.run_task(open_doc_url, state, dp)))
            pt_btns.append(
                ft.OutlinedButton(
                    content="Open",
                    on_click=lambda _e, i=x["id"]: state.extra.update({"owner_subview": ("tenant_detail", i)}) or state.page.run_task(render_owner_screen, state),
                )
            )
            controls.append(
                card(
                    [
                        ft.Text(f"Tenant: {x['full_name']} ({x.get('room_number','-')})", weight=ft.FontWeight.BOLD),
                        ft.Text(f"{t('hometown', lang)}: {x.get('hometown','-')} • Prev: {x.get('last_location','-')}", size=12, color=MUTED),
                        ft.Text(f"{id_type_label(pt_type)}: {pt_num}", size=13, weight=ft.FontWeight.W_600),
                        wrap_row(pt_btns),
                    ]
                )
            )

        for m in pend_m:
            tname = t_map.get(m["tenant_id"], {}).get("full_name", "-")
            def rev_m(_e: ft.ControlEvent, mid: str = m["id"], dec: str = "approve") -> None:
                def mutate(c: Dict[str, Any]) -> None:
                    for row in c["members"]:
                        if row["id"] == mid:
                            if dec == "approve" and row.get("status") == "pending_remove":
                                row["is_active"] = False
                            row["status"] = "approved" if dec == "approve" else "rejected"
                _run_optimistic_owner(state, mutate, lambda: state.api.rpc("owner_review_member", state.access_token, {"p_member_id": mid, "p_decision": dec, "p_note": ""}), "Co-resident review saved!")

            pm_btns: List[ft.Control] = [
                ft.FilledButton(data="write", content=t("approve", lang), bgcolor=GREEN, color="#FFFFFF", on_click=lambda e, i=m["id"]: rev_m(e, i, "approve")),
                ft.OutlinedButton(data="write", content=t("reject", lang), on_click=lambda e, i=m["id"]: rev_m(e, i, "reject")),
            ]
            if m.get("id_doc_path"):
                pm_btns.append(ft.OutlinedButton(content="Open ID Doc", on_click=lambda _e, dp=m["id_doc_path"]: state.page.run_task(open_doc_url, state, dp)))
            pm_lines: List[ft.Control] = [
                ft.Text(f"Co-Resident ({m['status']}): {m['full_name']} ({m.get('relation','')}) for {tname}", weight=ft.FontWeight.BOLD),
                ft.Text(f"{id_type_label(m.get('id_type', ''))}: {m.get('id_number', '-')}", size=13, weight=ft.FontWeight.W_600),
            ]
            payload = m.get("pending_payload")
            if m.get("status") == "pending_edit" and isinstance(payload, dict):
                pm_lines.append(
                    ft.Text(
                        f"Proposed Edit: {payload.get('full_name', m['full_name'])} — {id_type_label(payload.get('id_type', m.get('id_type','')))}: {payload.get('id_number', m.get('id_number',''))}",
                        size=12,
                        color=AMBER,
                    )
                )
                if payload.get("id_doc_path"):
                    pm_btns.append(ft.OutlinedButton(content="Proposed ID Doc", on_click=lambda _e, dp=payload["id_doc_path"]: state.page.run_task(open_doc_url, state, dp)))
            pm_lines.append(wrap_row(pm_btns))
            controls.append(card(pm_lines))

        for p in pend_c:
            tname = t_map.get(p["tenant_id"], {}).get("full_name", "-")
            def app_p(_e: ft.ControlEvent, pid: str = p["id"]) -> None:
                def mutate(c: Dict[str, Any]) -> None:
                    for row in c["payments"]:
                        if row["id"] == pid:
                            row["approval_status"] = "approved"
                _run_optimistic_owner(state, mutate, lambda: state.api.rpc("owner_review_payment", state.access_token, {"p_payment_id": pid, "p_decision": "approve", "p_note": ""}), "Payment approved!")

            def rej_p(_e: ft.ControlEvent, pid: str = p["id"]) -> None:
                def on_reason(rs: str) -> None:
                    def mutate(c: Dict[str, Any]) -> None:
                        for row in c["payments"]:
                            if row["id"] == pid:
                                row["approval_status"] = "rejected"
                                row["review_note"] = rs
                    _run_optimistic_owner(state, mutate, lambda: state.api.rpc("owner_review_payment", state.access_token, {"p_payment_id": pid, "p_decision": "reject", "p_note": rs}), "Payment rejected!")
                show_reason_dialog(state, t("reject", lang), t("reason_required", lang), t("reject", lang), on_reason, danger=True)

            p_btns: List[ft.Control] = [
                ft.FilledButton(data="write", content=t("approve", lang), bgcolor=GREEN, color="#FFFFFF", on_click=app_p),
                ft.OutlinedButton(data="write", content=t("reject", lang), on_click=rej_p),
                ft.OutlinedButton(content=t("view_receipt", lang), on_click=lambda _e, pay=p: state.page.run_task(show_receipt_dialog, state, pay)),
            ]
            p_sub = f"{payment_method_label(p.get('payment_method', 'cash'), lang)} • {p['billing_month']}"
            if p.get("transaction_id"):
                p_sub += f" • Txn: {p['transaction_id']}"
            controls.append(card([ft.Text(f"Pending Payment: ₹{format_inr(p['amount_paid'])} by {tname}", weight=ft.FontWeight.BOLD), ft.Text(p_sub, size=12, color=MUTED), wrap_row(p_btns)]))

        if not controls:
            controls.append(card([ft.Text("No pending approvals.", color=MUTED)]))

    elif state.owner_tab == 2:
        t_map = {x["id"]: x["full_name"] for x in active_tenants + old_tenants}
        p_month_f = text_field(t("billing_month", lang), value=month, hint="YYYY-MM")
        p_status_dd = ft.Dropdown(
            label="Status",
            value=str(state.extra.get("owner_pay_status") or "all"),
            options=[
                ft.DropdownOption(key="all", text="All"),
                ft.DropdownOption(key="pending", text="Pending"),
                ft.DropdownOption(key="approved", text="Approved"),
                ft.DropdownOption(key="rejected", text="Rejected"),
                ft.DropdownOption(key="reversed", text="Reversed"),
            ],
            expand=True,
        )
        p_q_f = text_field(t("search_hint", lang), value=str(state.extra.get("owner_pay_search") or ""))

        async def apply_pay_filter(_e: ft.ControlEvent) -> None:
            state.extra["owner_pay_month"] = (p_month_f.value or current_billing_month()).strip()
            state.extra["owner_pay_status"] = p_status_dd.value or "all"
            state.extra["owner_pay_search"] = (p_q_f.value or "").strip()
            state.extra["owner_pay_page"] = 1
            state.extra["owner_cache"] = await _fetch_owner_data(state)
            await render_owner_screen(state, from_bg=True)

        total_coll = float(totals.get("total_approved_collected_month") or 0)
        total_exp = float(totals.get("total_expected_month") or 0)
        total_due_m = float(totals.get("total_outstanding") or 0)
        total_pend_m = float(totals.get("total_pending_month") or 0)
        controls.append(
            card(
                [
                    ft.Text(f"Monthly Overview ({month})", weight=ft.FontWeight.BOLD, size=15, color=NAVY),
                    ft.Text(f"Collected: ₹{format_inr(total_coll)} / Expected: ₹{format_inr(total_exp)}", size=13, color=GREEN, weight=ft.FontWeight.W_600),
                    ft.Text(f"Balance Due: ₹{format_inr(total_due_m)} • Pending Approval: ₹{format_inr(total_pend_m)}", size=12, color=AMBER),
                    wrap_row([p_month_f, p_status_dd]),
                    p_q_f,
                    ft.FilledButton(content="Filter / Refresh", bgcolor=BLUE, color="#FFFFFF", on_click=apply_pay_filter),
                ]
            )
        )
        for p in payments:
            btns: List[ft.Control] = [
                ft.OutlinedButton(content=t("view_receipt", lang), on_click=lambda _e, pay=p: state.page.run_task(show_receipt_dialog, state, pay)),
            ]
            if p.get("approval_status") == "approved":
                def rev_row(_e: ft.ControlEvent, pid: str = p["id"]) -> None:
                    def on_rs(rs: str) -> None:
                        def mutate(c: Dict[str, Any]) -> None:
                            for row in c["payments"]:
                                if row["id"] == pid:
                                    row["approval_status"] = "reversed"
                                    row["reversal_reason"] = rs
                        _run_optimistic_owner(state, mutate, lambda: state.api.rpc("owner_reverse_payment", state.access_token, {"p_payment_id": pid, "p_reason": rs}), "Payment reversed!")
                    show_reason_dialog(state, t("reverse_payment", lang), t("reason_required", lang), t("reverse_payment", lang), on_rs, danger=False)
                btns.append(ft.OutlinedButton(data="write", content=t("reverse_payment", lang), on_click=rev_row))
            controls.append(
                card(
                    [
                        wrap_row([ft.Text(f"{p.get('tenant_name') or t_map.get(p['tenant_id'], '-')} • ₹{format_inr(p['amount_paid'])}", weight=ft.FontWeight.BOLD), status_badge(p.get("approval_status", "approved"), lang)]),
                        ft.Text(f"{p['billing_month']} • {payment_method_label(p['payment_method'], lang)} • {p.get('payment_date','')}", size=12, color=MUTED),
                        wrap_row(btns),
                    ]
                )
            )
        curr_pg = max(1, int(state.extra.get("owner_pay_page") or 1))
        total_pg = max(1, (payments_total + 24) // 25)
        if total_pg > 1:
            async def ch_pg(delta: int) -> None:
                state.extra["owner_pay_page"] = max(1, min(total_pg, curr_pg + delta))
                state.extra["owner_cache"] = await _fetch_owner_data(state)
                await render_owner_screen(state, from_bg=True)
            controls.append(wrap_row([
                ft.OutlinedButton(content="← Prev", disabled=curr_pg <= 1, on_click=lambda _: state.page.run_task(ch_pg, -1)),
                ft.Text(f"Page {curr_pg}/{total_pg} ({payments_total})", size=12, color=MUTED),
                ft.OutlinedButton(content="Next →", disabled=curr_pg >= total_pg, on_click=lambda _: state.page.run_task(ch_pg, 1)),
            ]))
        if not payments:
            controls.append(card([ft.Text("No matching payments found.", color=MUTED)]))

    else:
        controls.append(card([ft.Text("Vacated tenants retained for 6 months (login accounts deleted).", size=13, color=MUTED)]))
        for ot in old_tenants:
            def open_old(_e: ft.ControlEvent, tid_val: str = ot["id"]) -> None:
                state.extra["owner_subview"] = ("tenant_detail", tid_val)
                state.page.run_task(render_owner_screen, state)
            c = card(
                [
                    wrap_row([ft.Text(ot["full_name"], weight=ft.FontWeight.BOLD, size=16, color=NAVY), badge("Vacated", "#FCE8E6", RED)]),
                    ft.Text(f"{ot.get('room_number') or '-'} • Vacated: {str(ot.get('vacated_at') or '')[:10]} • Saved until: {str(ot.get('retention_until') or '')[:10]}", size=12, color=MUTED),
                ]
            )
            c.on_click = open_old
            controls.append(c)
        if len(controls) == 1:
            controls.append(card([ft.Text("No vacated tenants in the last 6 months.", color=MUTED)]))

    mount_screen(state, make_appbar(state, owner["property_name"]), ft.ListView(expand=True, spacing=10, controls=controls), navbar=navbar)
