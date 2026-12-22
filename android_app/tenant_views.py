"""Tenant screens for KirayaSetu Android app."""

import asyncio
from datetime import date
from typing import Any, Callable, Dict, List, Optional
import uuid
import flet as ft

from i18n_app import id_type_label, payment_method_label, t
from ui_helpers import (
    AMBER,
    BLUE,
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
    file_upload_box,
    int_field,
    make_appbar,
    mount_screen,
    open_doc_url,
    pick_doc,
    scroll_col,
    show_api_error,
    show_confirm,
    show_snack,
    status_badge,
    text_field,
    wrap_row,
)
from validators import (
    can_edit_payment,
    current_billing_month,
    format_inr,
    normalize_phone,
    parse_whole_number,
    payment_seconds_remaining,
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
    aadhaar_f = int_field(t("aadhaar", lang) + " *", max_length=12)
    aadhaar_doc = PickedDoc()
    aadhaar_lbl = ft.Text("Required JPG/PDF <= 2 MB" if lang == "en" else "अनिवार्य JPG/PDF (अधिकतम 2 MB)", size=12, color=MUTED)
    v_ref: Dict[str, Any] = {}
    aadhaar_box = file_upload_box(state, t("pick_aadhaar", lang) + " *", aadhaar_doc, aadhaar_lbl, v_ref)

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
                options=[
                    ft.DropdownOption(key="aadhaar", text="Aadhaar"),
                    ft.DropdownOption(key="pan", text="PAN Card"),
                    ft.DropdownOption(key="voter_id", text="Voter ID"),
                    ft.DropdownOption(key="school_id", text="School/College ID"),
                ],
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

    def get_rules() -> List[FieldRule]:
        rules = [
            FieldRule("ob_name", name_f, lambda: bool((name_f.value or "").strip()), "Enter your full name.", "अपना पूरा नाम लिखें।"),
            FieldRule("ob_home", home_f, lambda: bool((home_f.value or "").strip()), "Enter your hometown.", "अपना गृहनगर लिखें।"),
            FieldRule("ob_last", last_f, lambda: bool((last_f.value or "").strip()), "Enter your previous address.", "पिछला पता लिखें।"),
            FieldRule("ob_aadhaar", aadhaar_f, lambda: len("".join(c for c in (aadhaar_f.value or "") if c.isdigit())) == 12, "Enter 12-digit Aadhaar number.", "12 अंकों का आधार नंबर डालें।"),
            FieldRule("ob_aadhaar_doc", aadhaar_box, lambda: bool(aadhaar_doc.data), "Upload Aadhaar card (JPG/PDF, max 2 MB).", "आधार कार्ड अपलोड करें (JPG/PDF, अधिकतम 2 MB)।", status_label=aadhaar_lbl),
            FieldRule("ob_em_name", em_name_f, lambda: bool((em_name_f.value or "").strip()), "Enter emergency contact name.", "आपातकालीन संपर्क का नाम लिखें।"),
            FieldRule("ob_em_phone", em_phone_f, lambda: len(normalize_phone(em_phone_f.value or "")) == 10, "Enter 10-digit emergency mobile number.", "आपातकालीन 10 अंकों का नंबर डालें।"),
            FieldRule("ob_count", count_f, lambda: (count_f.value or "").strip().isdigit() and len(cores_slots) == min(20, max(0, int((count_f.value or "").strip()))), "Enter number of people living with you (0 or more).", "साथ रहने वालों की संख्या डालें (0 या अधिक)।"),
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
    validator.bind(name_f, home_f, last_f, aadhaar_f, em_name_f, em_phone_f, count_f)
    validator.refresh(update_page=False)

    async def submit(e: ft.ControlEvent) -> None:
        if not owner:
            show_snack(state, "Linked Owner not found.", is_error=True)
            return
        if not await validator.validate_and_scroll():
            return
        aad = "".join(c for c in (aadhaar_f.value or "") if c.isdigit())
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
        try:
            raw_auth_email = str(auth_user.get("email") or "").strip().lower()
            real_email = raw_auth_email if (raw_auth_email and not raw_auth_email.endswith("@kirayasetu.in")) else (state.email or None)
            email_ok = bool(state.email_verified or (auth_user.get("email_confirmed_at") and real_email))
            inserted = await state.api.insert(
                "tenants",
                state.access_token,
                {
                    "owner_id": owner["id"],
                    "auth_user_id": state.user_id,
                    "is_literate": True,
                    "created_by_owner": False,
                    "full_name": (name_f.value or "").strip(),
                    "room_number": (room_f.value or "").strip(),
                    "phone": normalize_phone(str(meta.get("phone", ""))),
                    "email": real_email,
                    "email_verified": email_ok,
                    "hometown": (home_f.value or "").strip(),
                    "last_location": (last_f.value or "").strip(),
                    "aadhaar_number": aad,
                    "secondary_id_type": sec_dd.value or None,
                    "secondary_id_number": (sec_num_f.value or "").strip(),
                    "emergency_contact_name": (em_name_f.value or "").strip(),
                    "emergency_contact_relation": (em_rel_f.value or "").strip(),
                    "emergency_contact_phone": em_p,
                    "approval_status": "pending",
                    "move_in_date": date.today().isoformat(),
                },
            )
            tid = inserted["id"]
            a_path = await state.api.upload_file(f"{tid}/aadhaar_{uuid.uuid4().hex[:8]}.{aadhaar_doc.ext}", state.access_token, aadhaar_doc.data, aadhaar_doc.content_type)
            updates: Dict[str, Any] = {"aadhaar_doc_path": a_path}
            if sec_doc.data:
                s_path = await state.api.upload_file(f"{tid}/secondary_{uuid.uuid4().hex[:8]}.{sec_doc.ext}", state.access_token, sec_doc.data, sec_doc.content_type)
                updates["secondary_id_doc_path"] = s_path
            await state.api.update("tenants", state.access_token, {"id": f"eq.{tid}"}, updates)

            for slot in cores_slots:
                m_path = await state.api.upload_file(f"{tid}/member_{uuid.uuid4().hex[:8]}.{slot['doc'].ext}", state.access_token, slot["doc"].data, slot["doc"].content_type)
                age_val = int(slot["age"].value.strip()) if (slot["age"].value or "").strip() else None
                await state.api.insert(
                    "household_members",
                    state.access_token,
                    {
                        "tenant_id": tid,
                        "full_name": slot["name"].value.strip(),
                        "relation": slot["rel"].value.strip(),
                        "age": age_val,
                        "id_type": slot["id_type"].value,
                        "id_number": slot["id_num"].value.strip(),
                        "id_doc_path": m_path,
                        "status": "pending_add",
                        "requested_by": state.user_id,
                    },
                )
            show_snack(state, "Profile submitted! Sent to Owner for approval.")
            if state.render_fn:
                await state.render_fn()
        except Exception as exc:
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
            aadhaar_f,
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
        return {"tenant": None, "owner": owner, "members": [], "payments": [], "notifs": []}
    tid = tenant["id"]
    members, payments, notifs = await asyncio.gather(
        state.api.select("household_members", state.access_token, {"tenant_id": f"eq.{tid}", "is_active": "eq.true", "order": "created_at.asc"}),
        state.api.select("payments", state.access_token, {"tenant_id": f"eq.{tid}", "order": "billing_month.desc,created_at.desc", "limit": "36"}),
        state.api.select("notifications", state.access_token, {"tenant_id": f"eq.{tid}", "order": "created_at.desc", "limit": "30"}),
    )
    return {"tenant": tenant, "owner": owner, "members": members, "payments": payments, "notifs": notifs}


def _sync_tenant_bg(state: AppState) -> None:
    if state.extra.get("tenant_syncing"):
        return

    async def _job() -> None:
        state.extra["tenant_syncing"] = True
        try:
            fresh = await _fetch_tenant_data(state)
            prev = state.extra.get("tenant_cache")
            state.extra["tenant_cache"] = fresh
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
    cache = state.extra.get("tenant_cache")
    if cache:
        mutate_cache(cache)
    show_snack(state, success_msg)
    state.page.run_task(render_tenant_screen, state, True)

    async def _bg() -> None:
        try:
            await remote_call()
            fresh = await _fetch_tenant_data(state)
            state.extra["tenant_cache"] = fresh
            if state.role == "tenant" and state.access_token:
                await render_tenant_screen(state, from_bg=True)
        except Exception as exc:
            show_api_error(state, exc)
            try:
                fresh = await _fetch_tenant_data(state)
                state.extra["tenant_cache"] = fresh
                if state.role == "tenant" and state.access_token:
                    await render_tenant_screen(state, from_bg=True)
            except Exception:
                pass

    state.page.run_task(_bg)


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
    notifs = cache["notifs"]

    paid_this_month = sum(float(p.get("amount_paid") or 0) for p in payments if p.get("billing_month") == month and p.get("approval_status") == "approved")
    pending_cash = sum(float(p.get("amount_paid") or 0) for p in payments if p.get("billing_month") == month and p.get("approval_status") == "pending")

    async def on_nav(e: ft.ControlEvent) -> None:
        state.tenant_tab = int(e.control.selected_index)
        await render_tenant_screen(state, from_bg=True)
        _sync_tenant_bg(state)

    navbar = ft.NavigationBar(
        selected_index=state.tenant_tab,
        on_change=on_nav,
        destinations=[
            ft.NavigationBarDestination(icon=ft.Icons.HOME_OUTLINED, selected_icon=ft.Icons.HOME, label=t("nav_home", lang)),
            ft.NavigationBarDestination(icon=ft.Icons.PEOPLE_OUTLINE, selected_icon=ft.Icons.PEOPLE, label=t("nav_people", lang)),
            ft.NavigationBarDestination(icon=ft.Icons.PAYMENTS_OUTLINED, selected_icon=ft.Icons.PAYMENTS, label=t("nav_payments", lang)),
            ft.NavigationBarDestination(icon=ft.Icons.NOTIFICATIONS_OUTLINE, selected_icon=ft.Icons.NOTIFICATIONS, label=t("nav_alerts", lang)),
        ],
    )

    body = scroll_col([], spacing=10)
    controls: List[ft.Control] = []

    if state.tenant_tab == 0:
        controls.append(_owner_approval_card(owner, str(tenant.get("approval_status", "pending")), lang, state))

        controls.append(
            card(
                [
                    wrap_row(
                        [
                            ft.Text(f"{tenant['full_name']} ({tenant.get('tenant_code', '')})", size=17, weight=ft.FontWeight.BOLD, color=NAVY),
                            status_badge("paid" if paid_this_month >= float(tenant.get("monthly_rent") or 0) > 0 else ("partial" if paid_this_month > 0 else "unpaid")),
                        ]
                    ),
                    ft.Text(f"{t('monthly_rent', lang)}: ₹{format_inr(tenant.get('monthly_rent'))}  •  Paid ({month}): ₹{format_inr(paid_this_month)}", size=14, weight=ft.FontWeight.W_600, color=GREEN),
                    ft.Text(f"Pending Owner Approval: ₹{format_inr(pending_cash)}", size=12, color=AMBER) if pending_cash > 0 else ft.Container(height=0),
                    ft.Divider(height=8),
                    ft.Text(f"{t('hometown', lang)}: {tenant.get('hometown', '-')}", size=13),
                    ft.Text(f"{t('last_location', lang)}: {tenant.get('last_location', '-')}", size=13),
                    ft.Text(f"Aadhaar: {tenant.get('aadhaar_number', '-')}", size=13),
                    ft.Text(f"Emergency: {tenant.get('emergency_contact_name', '-')} ({tenant.get('emergency_contact_phone', '-')})", size=13),
                ]
            )
        )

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
                        "Vacate notice cancelled! Syncing...",
                    )

                vac_items.append(ft.OutlinedButton(content=t("cancel_vacate", lang), on_click=cancel_vac))
            else:
                vd_f = text_field(t("vacate_date", lang) + " *", value=date.today().isoformat(), hint="YYYY-MM-DD")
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
                        "Vacate notice sent! Syncing...",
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
            label="ID Type *",
            value="aadhaar",
            options=[
                ft.DropdownOption(key="aadhaar", text="Aadhaar"),
                ft.DropdownOption(key="pan", text="PAN Card"),
                ft.DropdownOption(key="voter_id", text="Voter ID"),
                ft.DropdownOption(key="school_id", text="School/College ID"),
            ],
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
                    "Removal request sent! Syncing...",
                )

            btns: List[ft.Control] = []
            if m.get("id_doc_path"):
                btns.append(ft.OutlinedButton(content="View ID", on_click=lambda _e, p=m["id_doc_path"]: state.page.run_task(open_doc_url, state, p)))
            if m.get("status") == "approved":
                btns.append(ft.OutlinedButton(content="Request Remove", on_click=req_remove))

            controls.append(
                card(
                    [
                        wrap_row([ft.Text(m["full_name"], weight=ft.FontWeight.BOLD, size=15), status_badge(m.get("status", "pending"))]),
                        ft.Text(f"{m.get('relation', '')} • {id_type_label(m.get('id_type', ''))}: {m.get('id_number', '')}", size=13, color=MUTED),
                        wrap_row(btns) if btns else ft.Container(height=0),
                    ]
                )
            )

    elif state.tenant_tab == 2:
        pm_month = text_field(t("billing_month", lang) + " *", value=month)
        pm_amt = int_field(t("amount_paid", lang) + " *", value=str(int(float(tenant.get("monthly_rent") or 0)) or ""))
        pm_mode = ft.Dropdown(
            label=t("payment_method", lang),
            value="cash",
            options=[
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
        pm_v_ref: Dict[str, Any] = {}
        pm_box = file_upload_box(state, t("pick_ss", lang) + " *", pm_doc, pm_lbl, pm_v_ref)
        pm_note = text_field(t("note", lang))
        non_cash_box = ft.Column(
            visible=False,
            spacing=8,
            controls=[pm_txn, pm_box],
        )
        cash_hint = ft.Text(
            "सभी भुगतान (नकद, यूपीआई, बैंक) मालिक की मंज़ूरी तक लंबित रहते हैं।"
            if lang == "hi"
            else "All payments (Cash, UPI, Bank) stay pending until Owner approval.",
            size=12,
            color=AMBER,
            visible=True,
        )
        pm_btn = ft.FilledButton(content=t("save_submit", lang), bgcolor=GREEN, color="#FFFFFF")

        def pm_rules() -> List[FieldRule]:
            rules = [
                FieldRule("tp_month", pm_month, lambda: bool((pm_month.value or "").strip()), "Enter billing month (YYYY-MM).", "भुगतान का महीना लिखें।"),
                FieldRule("tp_amt", pm_amt, lambda: (pm_amt.value or "").strip().isdigit() and int((pm_amt.value or "").strip()) >= 1, "Enter paid amount (at least ₹1).", "राशि दर्ज करें (कम से कम ₹1)।"),
            ]
            if (pm_mode.value or "cash") != "cash":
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
            is_cash = pm_mode.value == "cash"
            non_cash_box.visible = not is_cash
            pm_v.refresh()

        pm_mode.on_select = on_mode_change
        pm_v.bind(pm_month, pm_amt, pm_txn)
        pm_v.refresh(update_page=False)

        async def log_pay(e: ft.ControlEvent) -> None:
            if not await pm_v.validate_and_scroll():
                return
            try:
                amt = parse_whole_number(pm_amt.value or "", "Amount", minimum=1)
                mode = pm_mode.value or "cash"
                txn = ""
                ss_path = None
                if mode != "cash":
                    txn = (pm_txn.value or "").strip()
                    ss_path = await state.api.upload_file(f"{tid}/payments/{uuid.uuid4().hex[:10]}.{pm_doc.ext}", state.access_token, pm_doc.data, pm_doc.content_type)
                await state.api.insert(
                    "payments",
                    state.access_token,
                    {
                        "tenant_id": tid,
                        "owner_id": tenant["owner_id"],
                        "billing_month": (pm_month.value or month).strip(),
                        "expected_rent": int(float(tenant.get("monthly_rent") or 0)),
                        "amount_paid": amt,
                        "payment_method": mode,
                        "payment_date": date.today().isoformat(),
                        "transaction_id": txn,
                        "screenshot_path": ss_path,
                        "reference_note": (pm_note.value or "").strip(),
                        "logged_by_user_id": state.user_id,
                        "logged_by_role": "tenant",
                    },
                )
                show_snack(
                    state,
                    "भुगतान दर्ज हो गया (मालिक की मंज़ूरी बाकी)! 18 मिनट तक सुधार कर सकते हैं।"
                    if lang == "hi"
                    else "Payment logged (Pending Owner approval)! Editable for 18 minutes.",
                )
                await render_tenant_screen(state)
            except Exception as exc:
                show_api_error(state, exc)

        pm_btn.on_click = log_pay
        controls.append(
            card(
                [
                    ft.Text(t("log_payment", lang), weight=ft.FontWeight.BOLD, size=16, color=NAVY),
                    ft.Text(t("edit_18m_note", lang), size=12, color=BLUE),
                    pm_month,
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
            row_btns: List[ft.Control] = []
            if p.get("screenshot_path"):
                row_btns.append(ft.OutlinedButton(content="Receipt", on_click=lambda _e, path=p["screenshot_path"]: state.page.run_task(open_doc_url, state, path)))
            if editable:
                async def open_edit_dlg(_e: ft.ControlEvent, pay: Dict[str, Any] = p) -> None:
                    ea = int_field(t("amount_paid", lang), value=str(int(float(pay["amount_paid"]))))
                    en = text_field(t("note", lang), value=str(pay.get("reference_note", "")))

                    async def save_edit(_ev: ft.ControlEvent) -> None:
                        try:
                            new_amt = parse_whole_number(ea.value or "", "Amount", minimum=1)
                            await state.api.update("payments", state.access_token, {"id": f"eq.{pay['id']}"}, {"amount_paid": new_amt, "reference_note": (en.value or "").strip()})
                            state.page.pop_dialog()
                            show_snack(state, "Payment updated!")
                            await render_tenant_screen(state)
                        except Exception as exc:
                            state.page.pop_dialog()
                            show_api_error(state, exc)

                    state.page.show_dialog(
                        ft.AlertDialog(
                            modal=True,
                            title=ft.Text("Edit Payment"),
                            content=ft.Column([ea, en], tight=True, spacing=8),
                            actions=[
                                ft.OutlinedButton(content="Cancel", on_click=lambda _: state.page.pop_dialog()),
                                ft.FilledButton(content="Save", on_click=save_edit),
                            ],
                        )
                    )

                row_btns.append(ft.FilledButton(content=f"Edit ({max(1, secs // 60)}m left)", bgcolor=BLUE, color="#FFFFFF", on_click=open_edit_dlg))

            controls.append(
                card(
                    [
                        wrap_row([ft.Text(f"{p['billing_month']} — ₹{format_inr(p['amount_paid'])}", weight=ft.FontWeight.BOLD, size=15), status_badge(p.get("approval_status", "approved"))]),
                        ft.Text(f"{payment_method_label(p.get('payment_method', 'cash'), lang)}  •  {p.get('payment_date', '')}", size=12, color=MUTED),
                        ft.Text(f"Txn: {p['transaction_id']}", size=12) if p.get("transaction_id") else ft.Container(height=0),
                        wrap_row(row_btns) if row_btns else ft.Container(height=0),
                    ]
                )
            )

    else:
        if not notifs:
            controls.append(card([ft.Text("No alerts yet.", color=MUTED)]))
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
                    "Marked read!",
                )

            controls.append(
                card(
                    [
                        wrap_row([ft.Text(n.get("title_hi") if lang == "hi" else n.get("title_en"), weight=ft.FontWeight.BOLD, size=14), status_badge("unread" if not n.get("is_read") else "read")]),
                        ft.Text((n.get("message_hi") or n.get("body_hi") or "") if lang == "hi" else (n.get("message_en") or n.get("body_en") or ""), size=13),
                        ft.OutlinedButton(content="Mark Read", on_click=mark_read) if not n.get("is_read") else ft.Container(height=0),
                    ],
                    bgcolor="#FFFDF5" if not n.get("is_read") else "#FFFFFF",
                )
            )

    appbar = make_appbar(state, t("app_name", lang))
    body.controls = controls
    mount_screen(state, appbar, body, navbar=navbar)
