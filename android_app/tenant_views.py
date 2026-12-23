"""Tenant screens for KirayaSetu Android app."""

import asyncio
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
    card,
    clear_session,
    date_picker_field,
    file_upload_box,
    int_field,
    make_appbar,
    mount_screen,
    nav_badge_label,
    open_doc_url,
    pick_doc,
    scroll_col,
    show_api_error,
    show_confirm,
    show_privacy_dialog,
    show_receipt_dialog,
    show_reveal_ids_dialog,
    show_snack,
    status_badge,
    text_field,
    wrap_row,
)
from validators import (
    APPROVED_PRIMARY_ID_TYPES,
    PRIVACY_NOTICE_VERSION,
    can_edit_payment,
    current_billing_month,
    format_inr,
    format_ist_timestamp,
    mask_id_number,
    normalize_phone,
    parse_whole_number,
    payment_seconds_remaining,
    today_ist_iso,
    validate_primary_id,
)


def _owner_approval_card(owner: Optional[Dict[str, Any]], tenant_status: str, lang: str, state: AppState) -> ft.Container:
    ow = owner or {}
    ow_code = ow.get("owner_code", "-")
    ow_name = ow.get("full_name", "-")
    ow_prop = ow.get("property_name", "-")
    ow_phone = ow.get("phone", "")

    async def call_owner(e: ft.ControlEvent) -> None:
        if ow_phone:
            await state.url_launcher.launch_url(f"tel:{ow_phone}")

    return card(
        [
            wrap_row(
                [
                    ft.Text(t("subject_to_approval", lang), weight=ft.FontWeight.BOLD, size=14, color=NAVY),
                    status_badge(tenant_status, lang),
                ]
            ),
            ft.Text(f"{ow_prop} — {ow_name}", size=13),
            wrap_row(
                [
                    ft.Text(f"{t('owner_id', lang)}: {ow_code}", weight=ft.FontWeight.W_600, color=BLUE, size=13),
                    ft.OutlinedButton(
                        content=f"{t('call_owner', lang)}: {ow_phone}" if ow_phone else "-",
                        icon=ft.Icons.CALL,
                        on_click=call_owner,
                        disabled=not bool(ow_phone),
                    ),
                ]
            ),
        ],
        bgcolor="#EDF4FF",
        border_color="#B7D0F8",
    )


async def _load_tenant_context(state: AppState) -> tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    tenant = await state.api.select(
        "tenants",
        state.access_token,
        {"auth_user_id": f"eq.{state.user_id}", "is_active": "eq.true", "limit": "1"},
        single=True,
    )
    owner = None
    if tenant:
        owner = await state.api.select("owners", state.access_token, {"id": f"eq.{tenant['owner_id']}"}, single=True)
    else:
        auth_u = await state.api.get_user(state.access_token)
        meta_ow = (auth_u.get("user_metadata") or {}).get("owner_id")
        if meta_ow:
            owner = await state.api.select("owners", state.access_token, {"id": f"eq.{meta_ow}"}, single=True)
    return tenant, owner


def _unapproved_delete_card(state: AppState) -> ft.Container:
    lang = state.lang

    async def do_self_delete() -> None:
        try:
            await state.api.invoke("auth-pin", {"action": "tenant_delete_unapproved_profile"}, state.access_token)
            await clear_session(state)
            show_snack(state, "Profile deleted! Register again with any Owner ID.")
            if state.render_fn:
                await state.render_fn()
        except Exception as exc:
            show_api_error(state, exc)

    return card(
        [
            ft.Text(t("tenant_delete_unapproved", lang), weight=ft.FontWeight.BOLD, color=RED),
            ft.Text(
                "Before approval, you can delete your profile to switch Owners. Removed once approved." if lang == "en" else "मंज़ूरी मिलने से पहले आप प्रोफ़ाइल हटाकर दूसरा मालिक चुन सकते हैं।",
                size=12,
                color=MUTED,
            ),
            ft.FilledButton(
                content=t("tenant_delete_unapproved", lang),
                bgcolor=RED,
                color="#FFFFFF",
                on_click=lambda _: show_confirm(
                    state,
                    t("tenant_delete_unapproved", lang),
                    t("tenant_delete_unapproved_warn", lang),
                    t("tenant_delete_unapproved", lang),
                    do_self_delete,
                    danger=True,
                ),
            ),
        ],
        bgcolor="#FFF5F5",
        border_color="#F2B8B5",
    )


async def _render_onboarding(state: AppState, owner: Optional[Dict[str, Any]]) -> None:
    lang = state.lang
    auth_u = await state.api.get_user(state.access_token)
    meta = auth_u.get("user_metadata") or {}

    name_f = text_field(t("full_name", lang) + " *", value=str(meta.get("full_name", "")))
    room_f = text_field(t("room_number", lang))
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
    aadhaar_lbl = ft.Text("Required JPG/PDF <= 2 MB" if lang == "en" else "अनिवार्य JPG/PDF (अधिकतम 2 MB)", size=12, color=MUTED)
    v_ref: Dict[str, Any] = {}
    aadhaar_box = file_upload_box(state, t("primary_id_upload", lang) + " *", aadhaar_doc, aadhaar_lbl, v_ref)
    consent_cb = ft.Checkbox(label=t("privacy_consent_label", lang), value=False)
    idem_key = uuid.uuid4().hex

    sec_dd = ft.Dropdown(
        label=t("sec_id_type", lang),
        value="",
        options=[
            ft.DropdownOption(key="", text="-- None --"),
            ft.DropdownOption(key="pan", text="PAN Card"),
            ft.DropdownOption(key="voter_id", text="Voter ID"),
            ft.DropdownOption(key="driving_license", text="Driving License"),
            ft.DropdownOption(key="passport", text="Passport"),
            ft.DropdownOption(key="ration_card", text="Ration Card"),
        ],
        expand=True,
    )
    sec_num_f = text_field(t("sec_id_num", lang))
    sec_doc = PickedDoc()
    sec_lbl = ft.Text("Optional", size=12, color=MUTED)
    sec_box = file_upload_box(state, t("pick_sec_id", lang), sec_doc, sec_lbl, v_ref)

    em_name_f = text_field(t("em_name", lang) + " *")
    em_rel_f = text_field(t("em_rel", lang))
    em_phone_f = int_field(t("em_phone", lang) + " *", max_length=10)

    count_f = int_field(t("num_people_tenant", lang) + " *", hint="0, 1, 2...", max_length=2)
    cores_col = ft.Column(spacing=10)
    cores_slots: List[Dict[str, Any]] = []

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
            mr = text_field("Relation (Wife/Child/Friend...) *")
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
                        ft.Text(f"Co-Resident #{idx + 1}", weight=ft.FontWeight.BOLD, size=14, color=NAVY),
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
    submit_btn = ft.FilledButton(content=t("save_submit", lang), bgcolor=GREEN, color="#FFFFFF", expand=True)
    body = scroll_col([])

    def _valid_primary_id() -> bool:
        try:
            validate_primary_id(str(primary_id_dd.value or "aadhaar"), primary_id_f.value or "")
            return True
        except ValueError:
            return False

    def get_rules() -> List[FieldRule]:
        rules = [
            FieldRule("ob_name", name_f, lambda: bool((name_f.value or "").strip()), "Enter your full name.", "अपना पूरा नाम लिखें।"),
            FieldRule("ob_home", home_f, lambda: bool((home_f.value or "").strip()), "Enter your hometown.", "अपना गृहनगर लिखें।"),
            FieldRule("ob_last", last_f, lambda: bool((last_f.value or "").strip()), "Enter your previous address.", "पिछला पता लिखें।"),
            FieldRule("ob_aadhaar", primary_id_f, _valid_primary_id, "Enter valid ID (12 digits for Aadhaar, or 4+ chars).", "सही पहचान पत्र नंबर डालें (आधार 12 अंक, या 4+ अक्षर)।"),
            FieldRule("ob_aadhaar_doc", aadhaar_box, lambda: bool(aadhaar_doc.data), "Upload approved ID card (JPG/PDF, max 2 MB).", "पहचान पत्र अपलोड करें (JPG/PDF, अधिकतम 2 MB)।", status_label=aadhaar_lbl),
            FieldRule("ob_em_name", em_name_f, lambda: bool((em_name_f.value or "").strip()), "Enter emergency contact name.", "आपातकालीन संपर्क का नाम लिखें।"),
            FieldRule("ob_em_phone", em_phone_f, lambda: len(normalize_phone(em_phone_f.value or "")) == 10, "Enter 10-digit emergency mobile number.", "आपातकालीन 10 अंकों का नंबर डालें।"),
            FieldRule("ob_count", count_f, lambda: (count_f.value or "").strip().isdigit() and len(cores_slots) == min(20, max(0, int((count_f.value or "").strip()))), "Enter number of people living with you (0 or more).", "साथ रहने वालों की संख्या डालें (0 या अधिक)।"),
            FieldRule("ob_consent", consent_cb, lambda: bool(consent_cb.value), "Accept Privacy & Data Consent notice.", "गोपनीयता सहमति स्वीकार करें।"),
        ]
        for idx, slot in enumerate(cores_slots):
            rules.extend(
                [
                    FieldRule(f"ob_m_{idx}_name", slot["name"], lambda s=slot: bool((s["name"].value or "").strip()), f"Enter Co-Resident #{idx + 1} name.", f"सदस्य #{idx + 1} का नाम लिखें।"),
                    FieldRule(f"ob_m_{idx}_rel", slot["rel"], lambda s=slot: bool((s["rel"].value or "").strip()), f"Enter relation for Co-Resident #{idx + 1}.", f"सदस्य #{idx + 1} का रिश्ता लिखें।"),
                    FieldRule(f"ob_m_{idx}_num", slot["id_num"], lambda s=slot: bool((s["id_num"].value or "").strip()), f"Enter ID number for Co-Resident #{idx + 1}.", f"सदस्य #{idx + 1} का पहचान पत्र नंबर डालें।"),
                    FieldRule(f"ob_m_{idx}_doc", slot["box"], lambda s=slot: bool(s["doc"].data), f"Upload ID file (JPG/PDF <= 2 MB) for Co-Resident #{idx + 1}.", f"सदस्य #{idx + 1} का पहचान पत्र अपलोड करें।", status_label=slot["lbl"]),
                ]
            )
        return rules

    validator = FormValidator(state, body, submit_btn, GREEN, get_rules)
    v_ref["v"] = validator
    validator.bind(name_f, home_f, last_f, primary_id_dd, primary_id_f, em_name_f, em_phone_f, count_f, consent_cb)
    validator.refresh(update_page=False)

    async def submit(e: ft.ControlEvent) -> None:
        if not owner:
            show_snack(state, "Linked Owner not found.", is_error=True)
            return
        if not await validator.validate_and_scroll():
            return
        clean_id_type, clean_id_num = validate_primary_id(str(primary_id_dd.value or "aadhaar"), primary_id_f.value or "")
        em_p = normalize_phone(em_phone_f.value or "")
        for idx, slot in enumerate(cores_slots):
            if (slot["age"].value or "").strip():
                try:
                    parse_whole_number(slot["age"].value, "Age", minimum=0, maximum=120)
                except ValueError as err:
                    show_snack(state, str(err), is_error=True)
                    return

        busy.visible = True
        state.page.update()
        staged_paths: List[str] = []
        committed = False
        try:
            raw_auth_email = str(auth_user.get("email") or "").strip().lower()
            real_email = raw_auth_email if (raw_auth_email and not raw_auth_email.endswith("@kirayasetu.in")) else (state.email or None)
            stage_prefix = f"staging/{state.user_id}/{idem_key}"
            p_path = await state.api.upload_file(f"{stage_prefix}/primary_{uuid.uuid4().hex[:8]}.{aadhaar_doc.ext}", state.access_token, aadhaar_doc.data, aadhaar_doc.content_type)
            staged_paths.append(p_path)
            s_path: Optional[str] = None
            if sec_doc.data:
                s_path = await state.api.upload_file(f"{stage_prefix}/secondary_{uuid.uuid4().hex[:8]}.{sec_doc.ext}", state.access_token, sec_doc.data, sec_doc.content_type)
                staged_paths.append(s_path)

            staged_members: List[Dict[str, Any]] = []
            for idx, slot in enumerate(cores_slots):
                m_path = await state.api.upload_file(f"{stage_prefix}/member_{idx}_{uuid.uuid4().hex[:8]}.{slot['doc'].ext}", state.access_token, slot["doc"].data, slot["doc"].content_type)
                staged_paths.append(m_path)
                age_val = int(slot["age"].value.strip()) if (slot["age"].value or "").strip() else None
                staged_members.append(
                    {
                        "full_name": slot["name"].value.strip(),
                        "relation": slot["rel"].value.strip(),
                        "age": age_val,
                        "id_type": slot["id_type"].value,
                        "id_number": slot["id_num"].value.strip(),
                        "id_doc_path": m_path,
                    }
                )

            await state.api.rpc(
                "submit_tenant_onboarding_atomic",
                state.access_token,
                {
                    "p_owner_id": owner["id"],
                    "p_full_name": (name_f.value or "").strip(),
                    "p_room_number": (room_f.value or "").strip(),
                    "p_phone": normalize_phone(str(meta.get("phone", ""))) or None,
                    "p_email": real_email,
                    "p_hometown": (home_f.value or "").strip(),
                    "p_last_location": (last_f.value or "").strip(),
                    "p_primary_id_type": clean_id_type,
                    "p_primary_id_number": clean_id_num,
                    "p_primary_id_doc_path": p_path,
                    "p_secondary_id_type": sec_dd.value or None,
                    "p_secondary_id_number": (sec_num_f.value or "").strip(),
                    "p_secondary_id_doc_path": s_path,
                    "p_emergency_contact_name": (em_name_f.value or "").strip(),
                    "p_emergency_contact_relation": (em_rel_f.value or "").strip(),
                    "p_emergency_contact_phone": em_p,
                    "p_preferred_language": lang,
                    "p_co_residents": staged_members,
                    "p_consent_accepted": True,
                    "p_privacy_notice_version": PRIVACY_NOTICE_VERSION,
                    "p_idempotency_key": idem_key,
                },
            )
            committed = True
            state.extra.pop("tenant_cache", None)
            show_snack(state, "Profile submitted! Sent to Owner for approval.")
            if state.render_fn:
                await state.render_fn()
        except Exception as exc:
            if not committed and staged_paths:
                await state.api.delete_files(staged_paths, state.access_token)
            busy.visible = False
            state.page.update()
            show_api_error(state, exc)

    submit_btn.on_click = submit
    form_card = card(
        [
            ft.Text("Complete Profile" if lang == "en" else "अपनी जानकारी भरें", size=18, weight=ft.FontWeight.BOLD, color=NAVY),
            name_f,
            room_f,
            home_f,
            last_f,
            primary_id_dd,
            primary_id_f,
            aadhaar_box,
            sec_dd,
            sec_num_f,
            sec_box,
            ft.Divider(height=8),
            ft.Text("Emergency Contact" if lang == "en" else "आपातकालीन संपर्क", weight=ft.FontWeight.BOLD),
            em_name_f,
            em_rel_f,
            em_phone_f,
            ft.Divider(height=8),
            count_f,
            cores_col,
            consent_cb,
            ft.TextButton(content=ft.Text(t("privacy_policy", lang), size=12, color=BLUE), on_click=lambda _: show_privacy_dialog(state)),
            busy,
            submit_btn,
        ]
    )
    body.controls = [_owner_approval_card(owner, "pending", lang, state), form_card, _unapproved_delete_card(state)]
    appbar = make_appbar(state, t("app_name", lang))
    mount_screen(state, appbar, body)


async def _fetch_tenant_data(state: AppState) -> Dict[str, Any]:
    tenant, owner = await _load_tenant_context(state)
    if not tenant:
        return {"tenant": None, "owner": owner, "members": [], "payments": [], "notifs": [], "ledger": None}
    tid = tenant["id"]
    month = current_billing_month()
    p_page = max(1, int(state.extra.get("tenant_pay_page") or 1))

    async def _safe_rpc(fn: str, args: Dict[str, Any]) -> Any:
        try:
            return await state.api.rpc(fn, state.access_token, args)
        except Exception:
            return None

    members, pay_rpc, notifs, ledger = await asyncio.gather(
        state.api.select("household_members", state.access_token, {"tenant_id": f"eq.{tid}", "is_active": "eq.true", "order": "created_at.asc"}),
        _safe_rpc("get_payments_page", {"p_tenant_id": tid, "p_limit": 25, "p_offset": (p_page - 1) * 25}),
        state.api.select("notifications", state.access_token, {"tenant_id": f"eq.{tid}", "order": "created_at.desc", "limit": "30"}),
        _safe_rpc("get_tenant_ledger", {"p_tenant_id": tid, "p_month": month}),
    )
    if isinstance(pay_rpc, dict) and "payments" in pay_rpc:
        payments = pay_rpc.get("payments") or []
        payments_total = int(pay_rpc.get("total_count") or len(payments))
    else:
        payments = await state.api.select("payments", state.access_token, {"tenant_id": f"eq.{tid}", "order": "billing_month.desc,created_at.desc", "limit": "25"})
        payments_total = len(payments)
    return {
        "tenant": tenant,
        "owner": owner,
        "members": members,
        "payments": payments,
        "payments_total": payments_total,
        "notifs": notifs,
        "ledger": ledger if isinstance(ledger, dict) else None,
    }


def _sync_tenant_bg(state: AppState) -> None:
    if state.extra.get("tenant_syncing") or state.extra.get("tenant_form_dirty"):
        return

    async def _job() -> None:
        state.extra["tenant_syncing"] = True
        try:
            fresh = await _fetch_tenant_data(state)
            prev = state.extra.get("tenant_cache")
            state.extra["tenant_cache"] = fresh
            if state.extra.get("tenant_form_dirty") or not fresh.get("tenant"):
                return
            if state.role == "tenant" and state.access_token and fresh != prev:
                await render_tenant_screen(state, from_bg=True)
        except Exception:
            pass
        finally:
            state.extra["tenant_syncing"] = False

    state.page.run_task(_job)


def _run_optimistic_tenant(
    state: AppState,
    mutate_cache: Callable[[Dict[str, Any]], None],
    remote_call: Callable[[], Any],
    success_msg: str,
) -> None:
    async def _exec() -> None:
        try:
            await remote_call()
            state.extra["tenant_form_dirty"] = False
            fresh = await _fetch_tenant_data(state)
            state.extra["tenant_cache"] = fresh
            clean_msg = success_msg.replace(" Syncing...", "")
            show_snack(state, clean_msg)
            if state.role == "tenant" and state.access_token:
                await render_tenant_screen(state, from_bg=True)
        except Exception as exc:
            show_api_error(state, exc)

    state.page.run_task(_exec)


async def render_tenant_screen(state: AppState, from_bg: bool = False) -> None:
    lang = state.lang
    cache = state.extra.get("tenant_cache")
    if cache is None:
        mount_screen(state, make_appbar(state, t("app_name", lang)), ft.Column([ft.ProgressBar(), ft.Text("Loading...", color=MUTED)], spacing=10))
        try:
            cache = await _fetch_tenant_data(state)
            state.extra["tenant_cache"] = cache
        except Exception as exc:
            show_api_error(state, exc)
            return
    elif not from_bg:
        _sync_tenant_bg(state)

    tenant = cache.get("tenant")
    owner = cache.get("owner")
    if not tenant:
        await _render_onboarding(state, owner)
        return

    tid = tenant["id"]
    month = current_billing_month()
    members = cache["members"]
    payments = cache["payments"]
    payments_total = int(cache.get("payments_total") or len(payments))
    notifs = cache["notifs"]
    ledger = cache.get("ledger") or {}

    if ledger and "net_balance_due" in ledger:
        curr_rent = float(ledger.get("current_month_rent") or 0)
        paid_this_month = float(ledger.get("current_month_approved_paid") or 0)
        pending_cash = float(ledger.get("total_pending_all") or ledger.get("current_month_pending") or 0)
        arrears_prior = float(ledger.get("arrears_prior") or 0)
        net_due = float(ledger.get("net_balance_due") or 0)
        adv_bal = float(ledger.get("advance_balance") or 0)
        m_status = str(ledger.get("month_status") or "rent_not_set")
        is_ov = bool(ledger.get("is_overdue"))
        as_of_str = str(ledger.get("as_of_ist") or today_ist_iso())
    else:
        curr_rent = float(tenant.get("monthly_rent") or 0)
        paid_this_month = sum(float(p.get("amount_paid") or 0) for p in payments if p.get("billing_month") == month and p.get("approval_status") == "approved")
        pending_cash = sum(float(p.get("amount_paid") or 0) for p in payments if p.get("billing_month") == month and p.get("approval_status") == "pending")
        arrears_prior = 0.0
        net_due = max(0.0, curr_rent - paid_this_month) if curr_rent > 0 else 0.0
        adv_bal = max(0.0, paid_this_month - curr_rent) if curr_rent > 0 else paid_this_month
        m_status = "rent_not_set" if curr_rent <= 0 else ("advance" if adv_bal > 0 else ("paid" if net_due == 0 else ("partial" if paid_this_month > 0 else "unpaid")))
        is_ov = False
        as_of_str = today_ist_iso()

    async def on_nav(e: ft.ControlEvent) -> None:
        state.tenant_tab = int(e.control.selected_index)
        await render_tenant_screen(state, from_bg=True)
        _sync_tenant_bg(state)

    unread_count = sum(1 for n in notifs if not n.get("is_read"))
    navbar = ft.NavigationBar(
        selected_index=state.tenant_tab,
        on_change=on_nav,
        destinations=[
            ft.NavigationBarDestination(icon=ft.Icons.HOME_OUTLINED, selected_icon=ft.Icons.HOME, label=t("nav_home", lang)),
            ft.NavigationBarDestination(icon=ft.Icons.PEOPLE_OUTLINE, selected_icon=ft.Icons.PEOPLE, label=t("nav_people", lang)),
            ft.NavigationBarDestination(icon=ft.Icons.PAYMENTS_OUTLINED, selected_icon=ft.Icons.PAYMENTS, label=t("nav_payments", lang)),
            ft.NavigationBarDestination(icon=ft.Icons.NOTIFICATIONS_OUTLINE, selected_icon=ft.Icons.NOTIFICATIONS, label=nav_badge_label(t("nav_alerts", lang), unread_count)),
        ],
    )

    body = scroll_col([], spacing=10)
    controls: List[ft.Control] = []

    if state.tenant_tab == 0:
        controls.append(_owner_approval_card(owner, str(tenant.get("approval_status", "pending")), lang, state))

        home_badges: List[ft.Control] = [
            ft.Text(f"{tenant['full_name']} ({tenant.get('tenant_code', '')})", size=17, weight=ft.FontWeight.BOLD, color=NAVY),
            status_badge(m_status, lang),
        ]
        if is_ov:
            home_badges.append(status_badge("overdue", lang))
        rent_disp = f"₹{format_inr(curr_rent)}" if curr_rent > 0 else t("rent_not_set", lang)
        hero_items: List[ft.Control] = [wrap_row(home_badges)]
        if m_status == "rent_not_set":
            hero_items.append(status_badge("rent_not_set", lang))
        elif net_due > 0:
            hero_items.append(ft.Text(f"{t('net_balance_due', lang)} ({month})", size=12, weight=ft.FontWeight.BOLD, color=BLUE))
            hero_items.append(ft.Text(f"₹{format_inr(net_due)}", size=28, weight=ft.FontWeight.BOLD, color=NAVY))
        elif adv_bal > 0:
            hero_items.append(ft.Text(f"{t('advance', lang)} ({month})", size=12, weight=ft.FontWeight.BOLD, color=GREEN))
            hero_items.append(ft.Text(f"₹{format_inr(adv_bal)}", size=28, weight=ft.FontWeight.BOLD, color=GREEN))
        else:
            hero_items.append(ft.Text(f"{t('monthly_rent', lang)} ({month})", size=12, weight=ft.FontWeight.BOLD, color=BLUE))
            hero_items.append(ft.Text(f"₹{format_inr(curr_rent)}", size=28, weight=ft.FontWeight.BOLD, color=NAVY))
        hero_items.append(ft.Text(f"{t('monthly_rent', lang)}: {rent_disp}  •  Approved ({month}): ₹{format_inr(paid_this_month)}", size=13, weight=ft.FontWeight.W_600, color=GREEN))
        if arrears_prior > 0:
            hero_items.append(ft.Text(f"{t('arrears_prior', lang)}: ₹{format_inr(arrears_prior)}", size=12, color=RED, weight=ft.FontWeight.BOLD))
        if pending_cash > 0:
            hero_items.append(ft.Text(f"{t('pending_approval_amt', lang)}: ₹{format_inr(pending_cash)}", size=12, color=AMBER, weight=ft.FontWeight.BOLD))
        if ledger.get("scheduled_rent_change"):
            sc = ledger["scheduled_rent_change"]
            hero_items.append(ft.Text(f"Scheduled from {sc['effective_from']}: ₹{format_inr(sc['new_rent'])}", size=12, color=BLUE, weight=ft.FontWeight.BOLD))
        hero_items.append(ft.Text(f"Updated (IST): {as_of_str}", size=11, color=MUTED))
        controls.append(card(hero_items, bgcolor="#EEF4FF", border_color="#C7DAFE"))

        p_type = str(tenant.get("primary_id_type") or "aadhaar")
        p_num = str(tenant.get("primary_id_number") or tenant.get("aadhaar_number") or "-")
        home_items: List[ft.Control] = [
            ft.Text(f"{t('hometown', lang)}: {tenant.get('hometown', '-')}", size=13),
            ft.Text(f"{t('last_location', lang)}: {tenant.get('last_location', '-')}", size=13),
            ft.Text(f"{id_type_label(p_type)}: {mask_id_number(p_num) or '-'}", size=13),
            ft.Text(f"Emergency: {tenant.get('emergency_contact_name', '-')} ({tenant.get('emergency_contact_phone', '-')})", size=13),
            wrap_row(
                [
                    ft.OutlinedButton(content=t("reveal_ids_btn", lang), on_click=lambda _: state.page.run_task(show_reveal_ids_dialog, state, tid)),
                    ft.TextButton(content=t("privacy_policy", lang), on_click=lambda _: show_privacy_dialog(state)),
                ]
            ),
        ]
        controls.append(card(home_items))

        # Room Vacate Notice card (only after profile approval)
        if tenant.get("approval_status") == "approved":
            vac_date_val = str(tenant.get("vacate_date") or "")
            vac_items: List[ft.Control] = [ft.Text(t("vacate_title", lang), size=16, weight=ft.FontWeight.BOLD, color=NAVY)]
            if vac_date_val:
                vac_items.append(ft.Text(f"{t('vacate_date', lang)}: {vac_date_val} ({tenant.get('vacate_requested_by', '')})", color=RED, weight=ft.FontWeight.BOLD))
                if tenant.get("vacate_reason"):
                    vac_items.append(ft.Text(f"Reason: {tenant['vacate_reason']}", size=13))

                def cancel_vac(e: ft.ControlEvent) -> None:
                    def mutate(c: Dict[str, Any]) -> None:
                        if c.get("tenant"):
                            c["tenant"]["vacate_date"] = None
                            c["tenant"]["vacate_reason"] = ""
                            c["tenant"]["vacate_requested_by"] = None

                    _run_optimistic_tenant(
                        state,
                        mutate,
                        lambda: state.api.rpc("cancel_vacate_notice", state.access_token, {"p_tenant_id": tid}),
                        "Vacate notice cancelled!",
                    )

                vac_items.append(ft.OutlinedButton(content=t("cancel_vacate", lang), on_click=cancel_vac))
            else:
                vd_f = text_field(t("vacate_date", lang) + " *", value=today_ist_iso(), hint="YYYY-MM-DD")
                vr_f = text_field(t("vacate_reason", lang))
                vac_btn = ft.FilledButton(content=t("set_vacate", lang), bgcolor=RED, color="#FFFFFF")
                vac_v = FormValidator(state, body, vac_btn, RED, lambda: [FieldRule("tv_date", vd_f, lambda: bool((vd_f.value or "").strip()), "Enter vacate date.", "खाली करने की तारीख डालें।")])
                vac_v.bind(vd_f)
                vac_v.refresh(update_page=False)

                async def set_vac(e: ft.ControlEvent) -> None:
                    if not await vac_v.validate_and_scroll():
                        return
                    d_val = (vd_f.value or "").strip()
                    r_val = (vr_f.value or "").strip()

                    def mutate(c: Dict[str, Any]) -> None:
                        if c.get("tenant"):
                            c["tenant"]["vacate_date"] = d_val
                            c["tenant"]["vacate_reason"] = r_val
                            c["tenant"]["vacate_requested_by"] = "tenant"

                    _run_optimistic_tenant(
                        state,
                        mutate,
                        lambda: state.api.rpc("set_vacate_notice", state.access_token, {"p_tenant_id": tid, "p_vacate_date": d_val, "p_reason": r_val}),
                        "Vacate notice sent!",
                    )

                vac_btn.on_click = set_vac
                vac_items.extend([vd_f, vr_f, vac_btn])
            controls.append(card(vac_items))
        if tenant.get("approval_status") != "approved":
            controls.append(_unapproved_delete_card(state))

    elif state.tenant_tab == 1:
        mn = text_field("Member Full Name *")
        mr = text_field("Relation *")
        ma = int_field("Age (Whole number)", max_length=3)
        mt = ft.Dropdown(
            label="ID Type *" if lang == "en" else "पहचान पत्र प्रकार *",
            value="aadhaar",
            options=[ft.DropdownOption(key=c, text=id_type_label(c, lang)) for c in CO_RESIDENT_ID_TYPES],
            expand=True,
        )
        mnum = text_field("ID Number *")
        mdoc = PickedDoc()
        mlbl = ft.Text("Required JPG/PDF <= 2 MB" if lang == "en" else "अनिवार्य JPG/PDF <= 2 MB", size=12, color=MUTED)
        mem_v_ref: Dict[str, Any] = {}
        mbox = file_upload_box(state, "Upload ID (JPG/PDF) *", mdoc, mlbl, mem_v_ref)
        mem_btn = ft.FilledButton(content=t("save_submit", lang), bgcolor=BLUE, color="#FFFFFF")
        mem_v = FormValidator(
            state,
            body,
            mem_btn,
            BLUE,
            lambda: [
                FieldRule("tm_name", mn, lambda: bool((mn.value or "").strip()), "Enter member full name.", "सदस्य का पूरा नाम लिखें।"),
                FieldRule("tm_rel", mr, lambda: bool((mr.value or "").strip()), "Enter relation.", "रिश्ता लिखें।"),
                FieldRule("tm_num", mnum, lambda: bool((mnum.value or "").strip()), "Enter ID number.", "पहचान पत्र नंबर डालें।"),
                FieldRule("tm_doc", mbox, lambda: bool(mdoc.data), "Upload ID document (JPG/PDF, max 2 MB).", "पहचान पत्र अपलोड करें (JPG/PDF, अधिकतम 2 MB)।", status_label=mlbl),
            ],
        )
        mem_v_ref["v"] = mem_v
        mem_v.bind(mn, mr, mnum)
        mem_v.refresh(update_page=False)

        async def add_mem(e: ft.ControlEvent) -> None:
            if not await mem_v.validate_and_scroll():
                return
            try:
                age_val = parse_whole_number(ma.value, "Age", minimum=0, maximum=120) if (ma.value or "").strip() else None
                path = await state.api.upload_file(f"{tid}/member_{uuid.uuid4().hex[:8]}.{mdoc.ext}", state.access_token, mdoc.data, mdoc.content_type)
                await state.api.insert(
                    "household_members",
                    state.access_token,
                    {
                        "tenant_id": tid,
                        "full_name": mn.value.strip(),
                        "relation": mr.value.strip(),
                        "age": age_val,
                        "id_type": mt.value,
                        "id_number": mnum.value.strip(),
                        "id_doc_path": path,
                        "status": "pending_add",
                        "requested_by": state.user_id,
                    },
                )
                show_snack(state, "Sent for Owner approval!")
                await render_tenant_screen(state)
            except Exception as exc:
                show_api_error(state, exc)

        mem_btn.on_click = add_mem
        controls.append(
            card(
                [
                    ft.Text("Request New Co-Resident" if lang == "en" else "नया सदस्य जोड़ें", weight=ft.FontWeight.BOLD, size=16),
                    mn,
                    mr,
                    ma,
                    mt,
                    mnum,
                    mbox,
                    mem_btn,
                ]
            )
        )

        for m in members:
            def req_remove(_e: ft.ControlEvent, mid: str = m["id"]) -> None:
                def mutate(c: Dict[str, Any]) -> None:
                    for row in c["members"]:
                        if row["id"] == mid:
                            row["status"] = "pending_remove"

                _run_optimistic_tenant(
                    state,
                    mutate,
                    lambda: state.api.update("household_members", state.access_token, {"id": f"eq.{mid}"}, {"status": "pending_remove", "requested_by": state.user_id}),
                    "Removal request sent!",
                )

            def open_mem_edit_dlg(_e: ft.ControlEvent, mem: Dict[str, Any] = m) -> None:
                em_n = text_field("Member Full Name *" if lang == "en" else "सदस्य का पूरा नाम *", value=str(mem.get("full_name") or ""))
                em_r = text_field("Relation *" if lang == "en" else "रिश्ता *", value=str(mem.get("relation") or ""))
                em_a = int_field("Age" if lang == "en" else "उम्र", value=str(mem["age"]) if mem.get("age") is not None else "", max_length=3)
                em_t = ft.Dropdown(
                    label="ID Type *" if lang == "en" else "पहचान पत्र प्रकार *",
                    value=str(mem.get("id_type") or "aadhaar"),
                    options=[ft.DropdownOption(key=c, text=id_type_label(c, lang)) for c in CO_RESIDENT_ID_TYPES],
                    expand=True,
                )
                em_num = text_field("ID Number *" if lang == "en" else "पहचान पत्र नंबर *", value=str(mem.get("id_number") or ""))
                em_doc = PickedDoc()
                em_lbl = ft.Text(
                    "Optional new JPG/PDF <= 2 MB (leave blank to keep existing)" if lang == "en" else "वैकल्पिक नई JPG/PDF <= 2 MB",
                    size=11,
                    color=MUTED,
                )
                em_box = file_upload_box(state, "Upload New ID (Optional)" if lang == "en" else "नया आईडी अपलोड (वैकल्पिक)", em_doc, em_lbl)

                async def save_mem_edit(_ev: ft.ControlEvent) -> None:
                    fn = (em_n.value or "").strip()
                    rl = (em_r.value or "").strip()
                    inum = (em_num.value or "").strip()
                    if not fn or not rl or not inum:
                        show_snack(state, "Fill member name, relation, and ID number." if lang == "en" else "नाम, रिश्ता और आईडी नंबर भरें।", is_error=True)
                        return
                    try:
                        age_v = parse_whole_number(em_a.value, "Age", minimum=0, maximum=120) if (em_a.value or "").strip() else mem.get("age")
                        doc_p = mem.get("id_doc_path")
                        if em_doc.data:
                            doc_p = await state.api.upload_file(f"{tid}/member_{uuid.uuid4().hex[:8]}.{em_doc.ext}", state.access_token, em_doc.data, em_doc.content_type)
                        payload_edit = {
                            "full_name": fn,
                            "relation": rl,
                            "age": age_v,
                            "id_type": em_t.value or "aadhaar",
                            "id_number": inum,
                            "id_doc_path": doc_p,
                        }
                        await state.api.update(
                            "household_members",
                            state.access_token,
                            {"id": f"eq.{mem['id']}"},
                            {"status": "pending_edit", "pending_payload": payload_edit, "requested_by": state.user_id},
                        )
                        state.page.pop_dialog()
                        show_snack(state, "Edit request sent to Owner!" if lang == "en" else "बदलाव अनुरोध मालिक को भेज दिया गया!")
                        state.extra["tenant_cache"] = await _fetch_tenant_data(state)
                        await render_tenant_screen(state, from_bg=True)
                    except Exception as exc:
                        state.page.pop_dialog()
                        show_api_error(state, exc)

                state.page.show_dialog(
                    ft.AlertDialog(
                        modal=True,
                        title=ft.Text(t("request_edit", lang), weight=ft.FontWeight.BOLD, size=17),
                        content=ft.Column([em_n, em_r, em_a, em_t, em_num, em_box], tight=True, scroll=ft.ScrollMode.AUTO, spacing=8),
                        actions=[
                            ft.OutlinedButton(content="Cancel" if lang == "en" else "रद्द करें", on_click=lambda _: state.page.pop_dialog()),
                            ft.FilledButton(content=t("save_submit", lang), on_click=save_mem_edit),
                        ],
                    )
                )

            btns: List[ft.Control] = []
            if m.get("id_doc_path"):
                btns.append(ft.OutlinedButton(content=t("view_id", lang), on_click=lambda _e, p=m["id_doc_path"]: state.page.run_task(open_doc_url, state, p)))
            if m.get("status") == "approved":
                btns.append(ft.OutlinedButton(content=t("request_edit", lang), on_click=open_mem_edit_dlg))
                btns.append(ft.OutlinedButton(content=t("request_remove", lang), on_click=req_remove))

            controls.append(
                card(
                    [
                        wrap_row([ft.Text(m["full_name"], weight=ft.FontWeight.BOLD, size=15), status_badge(m.get("status", "pending"), lang)]),
                        ft.Text(f"{m.get('relation', '')} • {id_type_label(m.get('id_type', ''), lang)}: {mask_id_number(m.get('id_number', ''))}", size=13, color=MUTED),
                        wrap_row(btns) if btns else ft.Container(height=0),
                    ]
                )
            )

    elif state.tenant_tab == 2:
        sugg_amt = str(int(round(net_due))) if net_due > 0 else ""
        pm_month = text_field(t("billing_month", lang) + " *", value=month)
        pm_v_ref: Dict[str, Any] = {}
        pm_date_row, pm_date = date_picker_field(
            state,
            "Payment Date (YYYY-MM-DD) *" if lang == "en" else "भुगतान की तारीख (YYYY-MM-DD) *",
            value=today_ist_iso(),
            on_pick=lambda: pm_v_ref["v"].refresh() if pm_v_ref.get("v") else state.page.update(),
        )
        pm_amt = int_field(t("amount_paid", lang) + " *", value=sugg_amt)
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
        pm_lbl = ft.Text("Required JPG/PDF <= 2 MB" if lang == "en" else "अनिवार्य JPG/PDF <= 2 MB", size=12, color=MUTED)
        pm_box = file_upload_box(state, t("pick_ss", lang) + " *", pm_doc, pm_lbl, pm_v_ref)
        pm_note = text_field(t("note", lang))
        non_cash_box = ft.Column(
            visible=False,
            spacing=8,
            controls=[pm_txn, pm_box],
        )
        cash_hint = ft.Text(
            "पहले किया गया भुगतान दर्ज करें। सभी भुगतान (नकद, यूपीआई, बैंक) मालिक की मंज़ूरी तक लंबित रहते हैं।"
            if lang == "hi"
            else "Record a payment already made. All payments (Cash, UPI, Bank) stay pending until Owner approval.",
            size=12,
            color=AMBER,
            visible=True,
        )
        pm_btn = ft.FilledButton(content=t("save_submit", lang), bgcolor=GREEN, color="#FFFFFF")

        def pm_rules() -> List[FieldRule]:
            rules = [
                FieldRule("tp_month", pm_month, lambda: bool((pm_month.value or "").strip()), "Enter billing month (YYYY-MM).", "भुगतान का महीना लिखें।"),
                FieldRule("tp_date", pm_date, lambda: len((pm_date.value or "").strip()) == 10, "Enter payment date (YYYY-MM-DD).", "भुगतान की तारीख लिखें।"),
                FieldRule("tp_amt", pm_amt, lambda: (pm_amt.value or "").strip().isdigit() and int((pm_amt.value or "").strip()) >= 1, "Enter paid amount (at least ₹1).", "राशि दर्ज करें (कम से कम ₹1)।"),
                FieldRule("tp_mode", pm_mode, lambda: (pm_mode.value or "") in ("cash", "upi", "bank_transfer", "other"), "Select payment mode.", "भुगतान का तरीका चुनें।"),
            ]
            if (pm_mode.value or "") in ("upi", "bank_transfer", "other"):
                rules.extend(
                    [
                        FieldRule("tp_txn", pm_txn, lambda: bool((pm_txn.value or "").strip()), "Enter Transaction / Reference ID.", "ट्रांज़ैक्शन आईडी लिखें।"),
                        FieldRule("tp_doc", pm_box, lambda: bool(pm_doc.data), "Upload payment screenshot (JPG/PDF, max 2 MB).", "पेमेंट स्क्रीनशॉट अपलोड करें (JPG/PDF, अधिकतम 2 MB)।", status_label=pm_lbl),
                    ]
                )
            return rules

        pm_v = FormValidator(state, body, pm_btn, GREEN, pm_rules)
        pm_v_ref["v"] = pm_v

        def on_mode_change(e: ft.ControlEvent) -> None:
            mval = pm_mode.value or ""
            non_cash_box.visible = mval not in ("", "cash")
            pm_v.refresh()

        pm_mode.on_select = on_mode_change
        pm_v.bind(pm_month, pm_date, pm_amt, pm_txn)
        pm_v.refresh(update_page=False)

        async def _submit_pay() -> None:
            try:
                amt = parse_whole_number(pm_amt.value or "", "Amount", minimum=1)
                mode = pm_mode.value or ""
                txn = ""
                ss_path = None
                if mode != "cash":
                    txn = (pm_txn.value or "").strip()
                    ss_path = await state.api.upload_file(f"{tid}/payments/{uuid.uuid4().hex[:10]}.{pm_doc.ext}", state.access_token, pm_doc.data, pm_doc.content_type)
                payload: Dict[str, Any] = {
                    "tenant_id": tid,
                    "owner_id": tenant["owner_id"],
                    "billing_month": (pm_month.value or month).strip(),
                    "expected_rent": int(curr_rent),
                    "amount_paid": amt,
                    "payment_method": mode,
                    "payment_date": (pm_date.value or today_ist_iso()).strip(),
                    "transaction_id": txn,
                    "screenshot_path": ss_path,
                    "reference_note": (pm_note.value or "").strip(),
                    "logged_by_user_id": state.user_id,
                    "logged_by_role": "tenant",
                }
                if state.extra.get("replaces_payment_id"):
                    payload["replaces_payment_id"] = state.extra.pop("replaces_payment_id")
                await state.api.insert("payments", state.access_token, payload)
                show_snack(
                    state,
                    "भुगतान दर्ज हो गया (मालिक की मंज़ूरी बाकी)! 18 मिनट तक सुधार कर सकते हैं।"
                    if lang == "hi"
                    else "Payment logged (Pending Owner approval)! Editable for 18 minutes.",
                )
                state.extra["tenant_cache"] = await _fetch_tenant_data(state)
                await render_tenant_screen(state, from_bg=True)
            except Exception as exc:
                show_api_error(state, exc)

        async def log_pay(e: ft.ControlEvent) -> None:
            if not await pm_v.validate_and_scroll():
                return
            conf_txt = f"{(pm_month.value or '').strip()} • ₹{pm_amt.value} • {payment_method_label(pm_mode.value or '', lang)} • {(pm_date.value or '').strip()}"
            show_confirm(state, "Confirm Already-Made Payment", conf_txt, t("save_submit", lang), _submit_pay, danger=False)

        pm_btn.on_click = log_pay
        controls.append(
            card(
                [
                    ft.Text(t("log_payment", lang), weight=ft.FontWeight.BOLD, size=16, color=NAVY),
                    ft.Text(t("edit_18m_note", lang), size=12, color=BLUE),
                    pm_month,
                    pm_date_row,
                    pm_amt,
                    pm_mode,
                    cash_hint,
                    non_cash_box,
                    pm_note,
                    pm_btn,
                ]
            )
        )

        for p in payments:
            secs = payment_seconds_remaining(p)
            editable = can_edit_payment(p, "tenant", state.user_id)
            row_btns: List[ft.Control] = [
                ft.OutlinedButton(content=t("view_receipt", lang), on_click=lambda _e, pay=p: state.page.run_task(show_receipt_dialog, state, pay)),
            ]
            if editable:
                async def open_edit_dlg(_e: ft.ControlEvent, pay: Dict[str, Any] = p) -> None:
                    ea = int_field(t("amount_paid", lang), value=str(int(float(pay["amount_paid"]))))
                    em = ft.Dropdown(
                        label=t("payment_method", lang),
                        value=str(pay.get("payment_method") or "cash"),
                        options=[
                            ft.DropdownOption(key="cash", text=payment_method_label("cash", lang)),
                            ft.DropdownOption(key="upi", text=payment_method_label("upi", lang)),
                            ft.DropdownOption(key="bank_transfer", text=payment_method_label("bank_transfer", lang)),
                            ft.DropdownOption(key="other", text=payment_method_label("other", lang)),
                        ],
                    )
                    et = text_field(t("txn_id", lang), value=str(pay.get("transaction_id") or ""))
                    en = text_field(t("note", lang), value=str(pay.get("reference_note", "")))
                    edoc = PickedDoc()
                    elbl = ft.Text("Keep existing or upload new JPG/PDF" if pay.get("screenshot_path") else "Screenshot required (JPG/PDF <= 2 MB)", size=11, color=MUTED)
                    ebox = ft.Column([et, file_upload_box(state, t("pick_ss", lang), edoc, elbl)], visible=(em.value != "cash"), spacing=6)
                    em.on_select = lambda _: setattr(ebox, "visible", em.value != "cash") or state.page.update()

                    async def save_edit(_ev: ft.ControlEvent) -> None:
                        if not can_edit_payment(pay, "tenant", state.user_id):
                            state.page.pop_dialog()
                            show_snack(state, "18-minute edit window ended.", is_error=True)
                            return
                        try:
                            new_amt = parse_whole_number(ea.value or "", "Amount", minimum=1)
                            mode = em.value or "cash"
                            upd: Dict[str, Any] = {"amount_paid": new_amt, "payment_method": mode, "reference_note": (en.value or "").strip()}
                            if mode == "cash":
                                upd["transaction_id"] = ""
                                upd["screenshot_path"] = None
                            else:
                                txn_v = (et.value or "").strip()
                                if not txn_v:
                                    show_snack(state, "Transaction ID required.", is_error=True)
                                    return
                                ss_v = pay.get("screenshot_path")
                                if edoc.data:
                                    ss_v = await state.api.upload_file(f"{tid}/payments/{uuid.uuid4().hex[:10]}.{edoc.ext}", state.access_token, edoc.data, edoc.content_type)
                                if not ss_v:
                                    show_snack(state, "Payment screenshot required.", is_error=True)
                                    return
                                upd["transaction_id"] = txn_v
                                upd["screenshot_path"] = ss_v
                            await state.api.update("payments", state.access_token, {"id": f"eq.{pay['id']}"}, upd)
                            state.page.pop_dialog()
                            show_snack(state, "Payment updated!")
                            state.extra["tenant_cache"] = await _fetch_tenant_data(state)
                            await render_tenant_screen(state, from_bg=True)
                        except Exception as exc:
                            state.page.pop_dialog()
                            show_api_error(state, exc)

                    state.page.show_dialog(
                        ft.AlertDialog(
                            modal=True,
                            title=ft.Text("Edit Payment"),
                            content=ft.Column([ea, em, ebox, en], tight=True, scroll=ft.ScrollMode.AUTO, spacing=8),
                            actions=[
                                ft.OutlinedButton(content="Cancel", on_click=lambda _: state.page.pop_dialog()),
                                ft.FilledButton(content="Save", on_click=save_edit),
                            ],
                        )
                    )

                row_btns.append(ft.FilledButton(content=f"Edit ({max(1, secs // 60)}m left)", bgcolor=BLUE, color="#FFFFFF", on_click=open_edit_dlg))
            elif p.get("approval_status") in ("rejected", "reversed"):
                def prefill_corr(_e: ft.ControlEvent, pay_id: str = p["id"], amt_v: str = str(int(float(p["amount_paid"]))), m_v: str = p["billing_month"]) -> None:
                    state.extra["replaces_payment_id"] = pay_id
                    pm_month.value = m_v
                    pm_amt.value = amt_v
                    show_snack(state, "Pre-filled replacement payment above.")
                row_btns.append(ft.OutlinedButton(content="Log Corrected", on_click=prefill_corr))

            reason_line = None
            if p.get("reversal_reason"):
                reason_line = ft.Text(f"Reversed: {p['reversal_reason']}", size=12, color=AMBER)
            elif p.get("review_note"):
                reason_line = ft.Text(f"Note: {p['review_note']}", size=12, color=MUTED)

            controls.append(
                card(
                    [
                        wrap_row([ft.Text(f"{p['billing_month']} — ₹{format_inr(p['amount_paid'])}", weight=ft.FontWeight.BOLD, size=15), status_badge(p.get("approval_status", "pending"), lang)]),
                        ft.Text(f"{payment_method_label(p.get('payment_method', 'cash'), lang)}  •  {p.get('payment_date', '')}", size=12, color=MUTED),
                        ft.Text(f"Txn: {p['transaction_id']}", size=12) if p.get("transaction_id") else ft.Container(height=0),
                        reason_line or ft.Container(height=0),
                        wrap_row(row_btns),
                    ]
                )
            )

        curr_pg = max(1, int(state.extra.get("tenant_pay_page") or 1))
        total_pg = max(1, (payments_total + 24) // 25)
        if total_pg > 1:
            async def ch_tp(delta: int) -> None:
                state.extra["tenant_pay_page"] = max(1, min(total_pg, curr_pg + delta))
                state.extra["tenant_cache"] = await _fetch_tenant_data(state)
                await render_tenant_screen(state, from_bg=True)
            controls.append(wrap_row([
                ft.OutlinedButton(content="← Prev", disabled=curr_pg <= 1, on_click=lambda _: state.page.run_task(ch_tp, -1)),
                ft.Text(f"Page {curr_pg}/{total_pg} ({payments_total})", size=12, color=MUTED),
                ft.OutlinedButton(content="Next →", disabled=curr_pg >= total_pg, on_click=lambda _: state.page.run_task(ch_tp, 1)),
            ]))

    else:
        if not notifs:
            controls.append(card([ft.Text(t("no_alerts", lang), color=MUTED)]))
        for n in notifs:
            def mark_read(_e: ft.ControlEvent, nid: str = n["id"]) -> None:
                def mutate(c: Dict[str, Any]) -> None:
                    for row in c["notifs"]:
                        if row["id"] == nid:
                            row["is_read"] = True

                _run_optimistic_tenant(
                    state,
                    mutate,
                    lambda: state.api.update("notifications", state.access_token, {"id": f"eq.{nid}"}, {"is_read": True}),
                    "Marked read!" if lang == "en" else "पढ़ा गया!",
                )

            ts_txt = format_ist_timestamp(n.get("created_at"), lang)
            controls.append(
                card(
                    [
                        wrap_row([ft.Text(n.get("title_hi") if lang == "hi" else n.get("title_en"), weight=ft.FontWeight.BOLD, size=14), status_badge("unread" if not n.get("is_read") else "read", lang)]),
                        ft.Text((n.get("message_hi") or n.get("body_hi") or "") if lang == "hi" else (n.get("message_en") or n.get("body_en") or ""), size=13),
                        ft.Text(ts_txt, size=11, color=MUTED) if ts_txt else ft.Container(height=0),
                        ft.OutlinedButton(content=t("mark_read", lang), on_click=mark_read) if not n.get("is_read") else ft.Container(height=0),
                    ],
                    bgcolor="#FFFDF5" if not n.get("is_read") else "#FFFFFF",
                )
            )

    appbar = make_appbar(state, t("app_name", lang))
    body.controls = controls
    mount_screen(state, appbar, body, navbar=navbar)
