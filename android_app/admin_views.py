"""Admin Console screens with Non-Active Users lifecycle, optimistic UI, and background sync."""

import asyncio
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional
import flet as ft

from i18n_app import id_type_label, t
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
    badge,
    card,
    int_field,
    make_appbar,
    mount_screen,
    open_doc_url,
    scroll_col,
    show_api_error,
    show_confirm,
    show_reason_dialog,
    show_receipt_dialog,
    show_reveal_ids_dialog,
    show_snack,
    status_badge,
    text_field,
    wrap_row,
)
from validators import (
    APPROVED_PRIMARY_ID_TYPES,
    current_billing_month,
    format_inr,
    mask_id_number,
    normalize_phone,
    parse_whole_number,
    validate_primary_id,
)


async def _fetch_admin_data(state: AppState) -> Dict[str, Any]:
    async def _safe_lockouts() -> List[Dict[str, Any]]:
        try:
            return await state.api.select("auth_lockouts", state.access_token, {"order": "last_attempt_at.desc"})
        except Exception:
            return []

    async def _safe_summary() -> Optional[Dict[str, Any]]:
        try:
            res = await state.api.rpc("get_admin_overview_summary", state.access_token, {"p_month": current_billing_month()})
            return res if isinstance(res, dict) else None
        except Exception:
            return None

    owners, tenants, members, payments, lockouts, summary = await asyncio.gather(
        state.api.select("owners", state.access_token, {"order": "created_at.desc"}),
        state.api.select("tenants", state.access_token, {"order": "created_at.desc"}),
        state.api.select("household_members", state.access_token, {"is_active": "eq.true", "order": "created_at.asc"}),
        state.api.select("payments", state.access_token, {"order": "created_at.desc", "limit": "500"}),
        _safe_lockouts(),
        _safe_summary(),
    )
    return {"owners": owners, "tenants": tenants, "members": members, "payments": payments, "lockouts": lockouts, "summary": summary}


def _sync_admin_bg(state: AppState) -> None:
    if state.extra.get("admin_syncing") or state.extra.get("admin_subview") or state.extra.get("admin_form_dirty"):
        return

    async def _job() -> None:
        state.extra["admin_syncing"] = True
        try:
            fresh = await _fetch_admin_data(state)
            prev = state.extra.get("admin_cache")
            state.extra["admin_cache"] = fresh
            if state.extra.get("admin_subview") or state.extra.get("admin_form_dirty"):
                return
            if state.role == "admin" and state.access_token and fresh != prev:
                await render_admin_screen(state, from_bg=True)
        except Exception:
            pass
        finally:
            state.extra["admin_syncing"] = False

    state.page.run_task(_job)


def _run_optimistic_admin(
    state: AppState,
    mutate_cache: Callable[[Dict[str, Any]], None],
    remote_call: Callable[[], Any],
    success_msg: str,
) -> None:
    async def _exec() -> None:
        try:
            await remote_call()
            state.extra["admin_form_dirty"] = False
            fresh = await _fetch_admin_data(state)
            state.extra["admin_cache"] = fresh
            clean_msg = success_msg.replace(" Syncing in background...", "").replace(" Syncing...", "")
            show_snack(state, clean_msg)
            if state.role == "admin" and state.access_token and not state.extra.get("admin_subview"):
                await render_admin_screen(state, from_bg=True)
        except Exception as exc:
            show_api_error(state, exc)

    state.page.run_task(_exec)


def _confirm_admin_delete_tenant(state: AppState, tid: str, label: str) -> None:
    lang = state.lang

    def do_perm_delete() -> None:
        def mutate(c: Dict[str, Any]) -> None:
            c["tenants"] = [x for x in c["tenants"] if x["id"] != tid]
            c["payments"] = [p for p in c["payments"] if p["tenant_id"] != tid]
            c["members"] = [m for m in c["members"] if m["tenant_id"] != tid]

        _run_optimistic_admin(
            state,
            mutate,
            lambda: state.api.invoke("auth-pin", {"action": "admin_delete_tenant", "tenant_id": tid}, state.access_token),
            "Tenant deleted!",
        )

    show_confirm(
        state,
        f"{t('admin_delete_tenant', lang)}: {label}",
        t("admin_delete_warning", lang),
        t("admin_delete_tenant", lang),
        do_perm_delete,
        danger=True,
    )


def _confirm_deactivate_owner(state: AppState, oid: str, label: str) -> None:
    lang = state.lang

    def do_deactivate() -> None:
        def mutate(c: Dict[str, Any]) -> None:
            for ow in c["owners"]:
                if ow["id"] == oid:
                    ow["is_active"] = False
            for tn in c["tenants"]:
                if tn["owner_id"] == oid and tn.get("lifecycle_status") != "deleted":
                    tn["pre_inactive_status"] = tn.get("lifecycle_status", "active")
                    tn["lifecycle_status"] = "inactive"
                    tn["is_active"] = False

        _run_optimistic_admin(
            state,
            mutate,
            lambda: state.api.invoke("auth-pin", {"action": "admin_deactivate_owner", "owner_id": oid}, state.access_token),
            "Moved Owner & tenants to Non-Active!",
        )

    show_confirm(
        state,
        f"{t('admin_remove_owner', lang)}: {label}",
        t("admin_remove_owner_warn", lang),
        t("admin_remove_owner", lang),
        do_deactivate,
        danger=True,
    )


def _confirm_perm_delete_owner(state: AppState, oid: str, label: str) -> None:
    lang = state.lang

    def do_perm_delete_owner() -> None:
        def mutate(c: Dict[str, Any]) -> None:
            c["owners"] = [o for o in c["owners"] if o["id"] != oid]
            c["tenants"] = [t_row for t_row in c["tenants"] if t_row["owner_id"] != oid]
            c["payments"] = [p for p in c["payments"] if p["owner_id"] != oid]

        _run_optimistic_admin(
            state,
            mutate,
            lambda: state.api.invoke("auth-pin", {"action": "admin_delete_owner_permanently", "owner_id": oid}, state.access_token),
            "Owner & all linked data deleted!",
        )

    show_confirm(
        state,
        f"{t('admin_perm_delete_owner', lang)}: {label}",
        t("admin_perm_delete_owner_warn", lang),
        t("admin_perm_delete_owner", lang),
        do_perm_delete_owner,
        danger=True,
    )


def _tenant_tile(state: AppState, item: Dict[str, Any], members_by_t: Dict[str, List[Dict[str, Any]]]) -> ft.ExpansionTile:
    mems = members_by_t.get(item["id"], [])
    approved_mems = [m for m in mems if m.get("status") == "approved"]
    p_type = str(item.get("primary_id_type") or "aadhaar")
    p_num = str(item.get("primary_id_number") or item.get("aadhaar_number") or "")
    p_doc = item.get("primary_id_doc_path") or item.get("aadhaar_doc_path")
    detail_controls: List[ft.Control] = [
        ft.Text(f"Phone: {item.get('phone') or '-'} • Rent: ₹{format_inr(item.get('monthly_rent'))} • {id_type_label(p_type)}: {mask_id_number(p_num) or '-'}", size=12),
        ft.Text(f"People living in tenant room: {1 + len(approved_mems)}", size=12, weight=ft.FontWeight.W_600),
    ]
    if p_doc:
        detail_controls.append(ft.OutlinedButton(content="ID Doc", on_click=lambda _e, p=p_doc: state.page.run_task(open_doc_url, state, p)))
    for m in mems:
        detail_controls.append(ft.Text(f"• {m['full_name']} ({m.get('relation','')}) — {id_type_label(m.get('id_type',''))}: {mask_id_number(m.get('id_number',''))} [{m.get('status')}]", size=12, color=MUTED))
    act_btns: List[ft.Control] = [
        ft.OutlinedButton(
            content=t("reveal_ids_btn", state.lang),
            on_click=lambda _e, tid=item["id"]: state.page.run_task(show_reveal_ids_dialog, state, tid),
        ),
        ft.OutlinedButton(
            content="Edit Profile",
            on_click=lambda _e, tid=item["id"]: state.extra.update({"admin_subview": ("edit_tenant", tid)}) or state.page.run_task(render_admin_screen, state, True),
        ),
    ]
    if item.get("lifecycle_status") == "vacated":
        def restore_vac(_e: ft.ControlEvent, tid: str = item["id"]) -> None:
            def mutate(c: Dict[str, Any]) -> None:
                for tn in c["tenants"]:
                    if tn["id"] == tid:
                        tn["lifecycle_status"] = "active"
                        tn["is_active"] = True
            _run_optimistic_admin(
                state,
                mutate,
                lambda: state.api.rpc("admin_restore_tenant", state.access_token, {"p_tenant_id": tid}),
                "Restoring vacated tenant to Active...",
            )
        act_btns.append(ft.FilledButton(content="Restore Active", bgcolor=GREEN, color="#FFFFFF", on_click=restore_vac))
    elif item.get("auth_user_id"):
        act_btns.append(
            ft.FilledButton(
                content="Impersonate",
                bgcolor=BLUE,
                color="#FFFFFF",
                on_click=lambda _e, tid=item["id"]: state.page.run_task(_impersonate_user, state, "tenant", tid),
            )
        )
    act_btns.append(
        ft.FilledButton(
            content=t("admin_delete_tenant", state.lang),
            bgcolor=RED,
            color="#FFFFFF",
            on_click=lambda _e, tid=item["id"], lbl=item["full_name"]: _confirm_admin_delete_tenant(state, tid, lbl),
        )
    )
    detail_controls.append(wrap_row(act_btns))
    return ft.ExpansionTile(
        title=ft.Text(f"{item['full_name']} ({item.get('room_number') or item.get('tenant_code', '')})", weight=ft.FontWeight.W_600, size=14, color=BLUE),
        subtitle=ft.Text(f"Status: {item.get('approval_status')} • {item.get('lifecycle_status', 'active')}", size=12),
        controls=detail_controls,
        controls_padding=ft.Padding(12, 4, 12, 8),
        expanded_cross_axis_alignment=ft.CrossAxisAlignment.START,
    )


async def _impersonate_user(state: AppState, target_role: str, target_id: str) -> None:
    try:
        res = await state.api.invoke(
            "auth-pin",
            {"action": "admin_impersonate", "target_role": target_role, "target_id": target_id},
            state.access_token,
        )
        state.extra["admin_backup"] = {
            "access_token": state.access_token,
            "refresh_token": state.refresh_token,
            "user_id": state.user_id,
            "label": res.get("label", target_role),
        }
        sess = res["session"]
        state.access_token = sess["access_token"]
        state.refresh_token = sess.get("refresh_token", "")
        state.role = str(res.get("role", target_role))
        state.user_id = str((sess.get("user") or {}).get("id") or "")
        state.owner_tab = 0
        state.tenant_tab = 0
        state.extra.pop("owner_cache", None)
        state.extra.pop("owner_subview", None)
        state.extra.pop("tenant_cache", None)
        await state.prefs.set("ks_refresh_token", state.refresh_token)
        await state.prefs.set("ks_role", state.role)
        show_snack(state, f"Impersonating {res.get('label', target_role)}")
        if state.render_fn:
            await state.render_fn()
    except Exception as exc:
        show_api_error(state, exc)


async def _render_admin_owner_form(state: AppState, owner: Optional[Dict[str, Any]] = None) -> None:
    lang = state.lang
    is_edit = owner is not None
    name_f = text_field("Owner Full Name *", value=str(owner.get("full_name", "")) if owner else "")
    prop_f = text_field("Property Name *", value=str(owner.get("property_name", "")) if owner else "")
    addr_f = text_field("Property Address", value=str(owner.get("property_address", "")) if owner else "", multiline=True)
    phone_f = int_field("Mobile Number *", value=str(owner.get("phone", "")) if owner else "", max_length=10)
    status_dd = ft.Dropdown(
        label="Approval Status *",
        value=str(owner.get("approval_status", "approved")) if owner else "approved",
        options=[
            ft.DropdownOption(key="approved", text="Approved"),
            ft.DropdownOption(key="pending", text="Pending"),
            ft.DropdownOption(key="rejected", text="Rejected"),
        ],
        expand=True,
    )
    email_f = text_field("Owner Email (Optional on Edit)" if is_edit else "Owner Email *", value=str(owner.get("email") or "") if owner else "", keyboard_type=ft.KeyboardType.EMAIL)
    pwd_f = text_field("Password (Optional, min 8 chars)", password=True)
    save_btn = ft.FilledButton(content="Save Owner", bgcolor=BLUE, color="#FFFFFF")
    body = scroll_col([])

    def get_rules() -> List[FieldRule]:
        rules = [
            FieldRule("ao_name", name_f, lambda: bool((name_f.value or "").strip()), "Enter full name.", "नाम लिखें।"),
            FieldRule("ao_prop", prop_f, lambda: bool((prop_f.value or "").strip()), "Enter property name.", "बिल्डिंग का नाम लिखें।"),
            FieldRule("ao_phone", phone_f, lambda: len(normalize_phone(phone_f.value or "")) == 10, "Enter 10-digit phone.", "10 अंकों का नंबर डालें।"),
        ]
        if not is_edit:
            rules.append(FieldRule("ao_email", email_f, lambda: "@" in (email_f.value or "") and "." in (email_f.value or "").split("@")[-1], "Enter valid Email ID.", "सही ईमेल डालें।"))
        else:
            rules.append(FieldRule("ao_email", email_f, lambda: not (email_f.value or "").strip() or ("@" in (email_f.value or "") and "." in (email_f.value or "").split("@")[-1]), "Enter valid Email ID.", "सही ईमेल डालें।"))
        rules.append(FieldRule("ao_pwd", pwd_f, lambda: not (pwd_f.value or "") or len(pwd_f.value or "") >= 8, "Password must be at least 8 characters.", "पासवर्ड कम से कम 8 अक्षर का होना चाहिए।"))
        return rules

    v = FormValidator(state, body, save_btn, BLUE, get_rules)
    v.bind(name_f, prop_f, phone_f, email_f, pwd_f)
    v.refresh(update_page=False)

    async def save(_e: ft.ControlEvent) -> None:
        if not await v.validate_and_scroll():
            return
        try:
            payload: Dict[str, Any] = {
                "action": "admin_update_owner" if is_edit else "admin_create_owner",
                "full_name": name_f.value.strip(),
                "property_name": prop_f.value.strip(),
                "property_address": (addr_f.value or "").strip(),
                "phone": normalize_phone(phone_f.value or ""),
                "email": (email_f.value or "").strip().lower(),
                "approval_status": status_dd.value or "approved",
                "password": pwd_f.value or "",
            }
            if is_edit and owner:
                payload["owner_id"] = owner["id"]
            await state.api.invoke("auth-pin", payload, state.access_token)
            state.extra.pop("admin_subview", None)
            state.extra.pop("admin_cache", None)
            show_snack(state, "Owner saved!")
            await render_admin_screen(state)
        except Exception as exc:
            show_api_error(state, exc)

    save_btn.on_click = save

    async def go_back() -> None:
        state.extra.pop("admin_subview", None)
        await render_admin_screen(state, from_bg=True)

    body.controls = [card([ft.Text("Edit Owner" if is_edit else "Create Owner", size=18, weight=ft.FontWeight.BOLD, color=NAVY), name_f, prop_f, addr_f, phone_f, email_f, status_dd, pwd_f, save_btn])]
    mount_screen(state, make_appbar(state, "Owner Profile" if is_edit else "Create Owner", back_cb=go_back), body)


async def _render_admin_tenant_form(
    state: AppState,
    active_owners: List[Dict[str, Any]],
    tenant: Optional[Dict[str, Any]] = None,
    members: Optional[List[Dict[str, Any]]] = None,
) -> None:
    is_edit = tenant is not None
    owner_dd = ft.Dropdown(
        label="Owner *",
        value=active_owners[0]["id"] if active_owners else None,
        options=[ft.DropdownOption(key=o["id"], text=f"{o['owner_code']} - {o['full_name']} ({o['property_name']})") for o in active_owners],
        expand=True,
    )
    name_f = text_field("Tenant Full Name *", value=str(tenant.get("full_name", "")) if tenant else "")
    room_f = text_field("Room Number", value=str(tenant.get("room_number", "")) if tenant else "")
    phone_f = int_field("Mobile (Optional, 10 digits)", value=str(tenant.get("phone") or "") if tenant else "", max_length=10)
    home_f = text_field("Hometown *", value=str(tenant.get("hometown", "")) if tenant else "")
    last_f = text_field("Previous Address *", value=str(tenant.get("last_location", "")) if tenant else "")
    primary_id_dd = ft.Dropdown(
        label="Approved ID Type *",
        value=str(tenant.get("primary_id_type") or "aadhaar") if tenant else "aadhaar",
        options=[ft.DropdownOption(key=c, text=id_type_label(c)) for c in APPROVED_PRIMARY_ID_TYPES],
        expand=True,
    )
    primary_id_f = text_field(
        "ID Number *",
        value=str(tenant.get("primary_id_number") or tenant.get("aadhaar_number") or "") if tenant else "",
        hint="12 digits for Aadhaar or ID",
    )
    em_name_f = text_field("Emergency Contact Name *", value=str(tenant.get("emergency_contact_name", "")) if tenant else "")
    em_rel_f = text_field("Emergency Relation", value=str(tenant.get("emergency_contact_relation", "")) if tenant else "")
    em_phone_f = int_field("Emergency Phone (10 digits) *", value=str(tenant.get("emergency_contact_phone", "")) if tenant else "", max_length=10)
    rent_f = int_field("Monthly Rent *", value=str(int(float(tenant.get("monthly_rent") or 0))) if tenant else "0")
    due_f = int_field("Rent Due Day (1-28) *", value=str(tenant.get("rent_due_day") or 1) if tenant else "1", max_length=2)
    status_dd = ft.Dropdown(
        label="Approval Status *",
        value=str(tenant.get("approval_status", "approved")) if tenant else "approved",
        options=[ft.DropdownOption(key="approved", text="Approved"), ft.DropdownOption(key="pending", text="Pending"), ft.DropdownOption(key="rejected", text="Rejected")],
        expand=True,
    )
    email_f = text_field("Login Email (Optional)", value=str(tenant.get("email") or "") if tenant else "", keyboard_type=ft.KeyboardType.EMAIL)
    pwd_f = text_field("New Password (Optional, min 8 chars)", password=True)
    save_btn = ft.FilledButton(content="Save Tenant", bgcolor=GREEN, color="#FFFFFF")
    body = scroll_col([])

    def _valid_adm_id() -> bool:
        try:
            validate_primary_id(str(primary_id_dd.value or "aadhaar"), primary_id_f.value or "")
            return True
        except ValueError:
            return False

    def get_rules() -> List[FieldRule]:
        rules = [
            FieldRule("at_name", name_f, lambda: bool((name_f.value or "").strip()), "Enter full name.", "नाम लिखें।"),
            FieldRule("at_phone", phone_f, lambda: not (phone_f.value or "").strip() or len(normalize_phone(phone_f.value or "")) == 10, "If provided, mobile must be 10 digits.", "मोबाइल 10 अंकों का होना चाहिए।"),
            FieldRule("at_home", home_f, lambda: bool((home_f.value or "").strip()), "Enter hometown.", "गृहनगर लिखें।"),
            FieldRule("at_last", last_f, lambda: bool((last_f.value or "").strip()), "Enter previous address.", "पिछला पता लिखें।"),
            FieldRule("at_aad", primary_id_f, _valid_adm_id, "Enter valid approved ID.", "सही पहचान पत्र नंबर डालें।"),
            FieldRule("at_em_n", em_name_f, lambda: bool((em_name_f.value or "").strip()), "Enter emergency contact name.", "आपातकालीन नाम लिखें।"),
            FieldRule("at_em_p", em_phone_f, lambda: len(normalize_phone(em_phone_f.value or "")) == 10, "Enter 10-digit emergency phone.", "आपातकालीन 10 अंकों का नंबर डालें।"),
            FieldRule("at_rent", rent_f, lambda: (rent_f.value or "").strip().isdigit(), "Enter monthly rent.", "मासिक किराया दर्ज करें।"),
            FieldRule("at_due", due_f, lambda: (due_f.value or "").strip().isdigit() and 1 <= int((due_f.value or "").strip()) <= 28, "Due day 1-28.", "तारीख 1-28 रखें।"),
            FieldRule("at_email", email_f, lambda: not (email_f.value or "").strip() or "@" in (email_f.value or ""), "Enter valid Email ID.", "सही ईमेल डालें।"),
            FieldRule("at_pwd", pwd_f, lambda: not (pwd_f.value or "") or (len(pwd_f.value or "") >= 8 and bool((email_f.value or "").strip())), "Password must be min 8 chars with Email ID.", "पासवर्ड के लिए ईमेल और कम से कम 8 अक्षर लिखें।"),
        ]
        if not is_edit:
            rules.insert(0, FieldRule("at_ow", owner_dd, lambda: bool(owner_dd.value), "Select Owner.", "मालिक चुनें।"))
        return rules

    v = FormValidator(state, body, save_btn, GREEN, get_rules)
    v.bind(owner_dd, name_f, phone_f, email_f, home_f, last_f, primary_id_dd, primary_id_f, em_name_f, em_phone_f, rent_f, due_f, pwd_f)
    v.refresh(update_page=False)

    async def save(_e: ft.ControlEvent) -> None:
        if not await v.validate_and_scroll():
            return
        try:
            clean_id_type, clean_id_num = validate_primary_id(str(primary_id_dd.value or "aadhaar"), primary_id_f.value or "")
            payload: Dict[str, Any] = {
                "action": "admin_update_tenant" if is_edit else "admin_create_tenant",
                "full_name": name_f.value.strip(),
                "room_number": (room_f.value or "").strip(),
                "phone": normalize_phone(phone_f.value or "") if (phone_f.value or "").strip() else "",
                "email": (email_f.value or "").strip().lower(),
                "hometown": home_f.value.strip(),
                "last_location": last_f.value.strip(),
                "primary_id_type": clean_id_type,
                "primary_id_number": clean_id_num,
                "aadhaar_number": clean_id_num if clean_id_type == "aadhaar" else "",
                "emergency_contact_name": em_name_f.value.strip(),
                "emergency_contact_relation": (em_rel_f.value or "").strip(),
                "emergency_contact_phone": normalize_phone(em_phone_f.value or ""),
                "monthly_rent": parse_whole_number(rent_f.value or "0", "Monthly rent", minimum=0),
                "rent_due_day": parse_whole_number(due_f.value or "1", "Due day", minimum=1, maximum=28),
                "approval_status": status_dd.value or "approved",
                "password": pwd_f.value or "",
            }
            if is_edit and tenant:
                payload["tenant_id"] = tenant["id"]
            else:
                payload["owner_id"] = owner_dd.value
            await state.api.invoke("auth-pin", payload, state.access_token)
            state.extra.pop("admin_subview", None)
            state.extra.pop("admin_cache", None)
            show_snack(state, "Tenant saved!")
            await render_admin_screen(state)
        except Exception as exc:
            show_api_error(state, exc)

    save_btn.on_click = save

    async def go_back() -> None:
        state.extra.pop("admin_subview", None)
        await render_admin_screen(state, from_bg=True)

    form_items: List[ft.Control] = [ft.Text("Edit Tenant" if is_edit else "Create Tenant", size=18, weight=ft.FontWeight.BOLD, color=NAVY)]
    if not is_edit:
        form_items.append(owner_dd)
    form_items.extend([name_f, room_f, phone_f, email_f, home_f, last_f, primary_id_dd, primary_id_f, em_name_f, em_rel_f, em_phone_f, rent_f, due_f, status_dd, pwd_f, save_btn])
    items: List[ft.Control] = [card(form_items)]
    if is_edit and members:
        items.append(card([ft.Text(f"Co-Residents ({len(members)})", weight=ft.FontWeight.BOLD), *[ft.Text(f"• {m['full_name']} ({m.get('relation','')})", size=12) for m in members]]))
    body.controls = items
    mount_screen(state, make_appbar(state, "Tenant Profile" if is_edit else "Create Tenant", back_cb=go_back), body)


async def render_admin_screen(state: AppState, from_bg: bool = False) -> None:
    lang = state.lang
    cache = state.extra.get("admin_cache")
    if cache is None:
        mount_screen(state, make_appbar(state, "Admin Console"), ft.Column([ft.ProgressBar(), ft.Text("Loading...", color=MUTED)], spacing=10))
        try:
            cache = await _fetch_admin_data(state)
            state.extra["admin_cache"] = cache
        except Exception as exc:
            show_api_error(state, exc)
            return
    elif not from_bg:
        _sync_admin_bg(state)

    sub = state.extra.get("admin_subview")
    if sub:
        all_ows = [o for o in cache["owners"] if o.get("is_active", True)]
        if sub == "create_owner":
            await _render_admin_owner_form(state, None)
            return
        if sub == "create_tenant":
            await _render_admin_tenant_form(state, all_ows, None, None)
            return
        if isinstance(sub, tuple) and sub[0] == "edit_owner":
            ow = next((o for o in cache["owners"] if o["id"] == sub[1]), None)
            if ow:
                await _render_admin_owner_form(state, ow)
                return
        if isinstance(sub, tuple) and sub[0] == "edit_tenant":
            tn = next((t_r for t_r in cache["tenants"] if t_r["id"] == sub[1]), None)
            if tn:
                mems = [m for m in cache["members"] if m["tenant_id"] == tn["id"]]
                await _render_admin_tenant_form(state, all_ows, tn, mems)
                return
        state.extra.pop("admin_subview", None)

    raw_owners = cache["owners"]
    raw_tenants = cache["tenants"]
    raw_members = cache["members"]
    raw_payments = cache["payments"]

    now_iso = datetime.now(timezone.utc).isoformat()
    owner_map: Dict[str, Dict[str, Any]] = {}
    for o in raw_owners:
        copy_o = dict(o)
        copy_o["tenants"] = []
        copy_o["payments"] = []
        owner_map[copy_o["id"]] = copy_o

    mem_by_t: Dict[str, List[Dict[str, Any]]] = {}
    for m in raw_members:
        mem_by_t.setdefault(m["tenant_id"], []).append(m)

    deleted_tenants: List[Dict[str, Any]] = []
    t_map: Dict[str, Dict[str, Any]] = {}
    for item in raw_tenants:
        t_map[item["id"]] = item
        if item.get("lifecycle_status") == "purged":
            continue
        if item.get("lifecycle_status") == "deleted":
            if str(item.get("restore_until") or "") > now_iso:
                deleted_tenants.append(item)
            continue
        if item["owner_id"] in owner_map:
            owner_map[item["owner_id"]]["tenants"].append(item)

    for p in raw_payments:
        if p["owner_id"] in owner_map:
            owner_map[p["owner_id"]]["payments"].append(p)

    all_owners = list(owner_map.values())
    active_owners = [o for o in all_owners if o.get("is_active", True)]
    non_active_owners = [o for o in all_owners if not o.get("is_active", True)]

    async def on_nav(e: ft.ControlEvent) -> None:
        state.admin_tab = int(e.control.selected_index)
        await render_admin_screen(state, from_bg=True)
        _sync_admin_bg(state)

    navbar = ft.NavigationBar(
        selected_index=state.admin_tab,
        on_change=on_nav,
        destinations=[
            ft.NavigationBarDestination(icon=ft.Icons.DASHBOARD_OUTLINED, selected_icon=ft.Icons.DASHBOARD, label="All"),
            ft.NavigationBarDestination(icon=ft.Icons.PERSON_SEARCH_OUTLINED, selected_icon=ft.Icons.PERSON_SEARCH, label="By Owner"),
            ft.NavigationBarDestination(icon=ft.Icons.VERIFIED_USER_OUTLINED, selected_icon=ft.Icons.VERIFIED_USER, label="Approvals"),
            ft.NavigationBarDestination(icon=ft.Icons.PERSON_OFF_OUTLINED, selected_icon=ft.Icons.PERSON_OFF, label=t("nav_non_active", lang)),
            ft.NavigationBarDestination(icon=ft.Icons.RESTORE_FROM_TRASH_OUTLINED, selected_icon=ft.Icons.RESTORE_FROM_TRASH, label="Deleted 2w"),
        ],
    )

    controls: List[ft.Control] = [
        wrap_row(
            [
                ft.FilledButton(
                    content="+ Create Owner",
                    bgcolor=BLUE,
                    color="#FFFFFF",
                    on_click=lambda _: state.extra.update({"admin_subview": "create_owner"}) or state.page.run_task(render_admin_screen, state, True),
                ),
                ft.FilledButton(
                    content="+ Create Tenant",
                    bgcolor=GREEN,
                    color="#FFFFFF",
                    on_click=lambda _: state.extra.update({"admin_subview": "create_tenant"}) or state.page.run_task(render_admin_screen, state, True),
                ),
            ]
        )
    ]

    if state.admin_tab == 0:
        adm_sum = data.get("summary") or {}
        if adm_sum:
            controls.append(
                card(
                    [
                        ft.Text(f"Platform Totals ({adm_sum.get('billing_month', '')})", weight=ft.FontWeight.BOLD, size=14, color=NAVY),
                        ft.Text(f"₹{format_inr(adm_sum.get('total_approved_payments_all_time', 0))}", size=26, weight=ft.FontWeight.BOLD, color=GREEN),
                        ft.Text(
                            f"Approved All-Time • Month: ₹{format_inr(adm_sum.get('total_approved_payments_month', 0))}",
                            size=12,
                            color=NAVY,
                        ),
                        ft.Text(
                            f"Pending: ₹{format_inr(adm_sum.get('total_pending_payments_all_time', 0))} • Reversed: ₹{format_inr(adm_sum.get('total_reversed_payments_all_time', 0))} • {adm_sum.get('as_of_ist', '')} IST",
                            size=11,
                            color=MUTED,
                        ),
                    ],
                    bgcolor="#EEF4FF",
                    border_color="#C7DAFE",
                )
            )
        search_f = text_field("Search Owner, Tenant, Co-Resident, Room, Phone...", value=str(state.extra.get("admin_q", "")))
        results_col = ft.Column(spacing=10)

        def build_all(query_str: str = "") -> None:
            q = query_str.strip().lower()
            state.extra["admin_q"] = query_str
            results_col.controls.clear()
            for ow in active_owners:
                ow_blob = f"{ow.get('full_name','')} {ow.get('owner_code','')} {ow.get('property_name','')} {ow.get('phone','')}".lower()
                matched_tenants = []
                for it in ow["tenants"]:
                    m_txt = " ".join(m.get("full_name", "") for m in mem_by_t.get(it["id"], []))
                    it_blob = f"{it.get('full_name','')} {it.get('room_number','')} {it.get('phone','')} {it.get('tenant_code','')} {m_txt}".lower()
                    if not q or q in ow_blob or q in it_blob:
                        matched_tenants.append(it)
                if q and q not in ow_blob and not matched_tenants:
                    continue
                ow_children: List[ft.Control] = [
                    wrap_row(
                        [
                            ft.Text(f"Phone: {ow.get('phone')} • Tenants: {len(ow['tenants'])} • Payments: {len(ow['payments'])}", size=12, color=MUTED),
                            ft.OutlinedButton(
                                content="Edit Owner",
                                on_click=lambda _e, oid=ow["id"]: state.extra.update({"admin_subview": ("edit_owner", oid)}) or state.page.run_task(render_admin_screen, state, True),
                            ),
                            ft.FilledButton(
                                content="Impersonate",
                                bgcolor=BLUE,
                                color="#FFFFFF",
                                on_click=lambda _e, oid=ow["id"]: state.page.run_task(_impersonate_user, state, "owner", oid),
                            ),
                            ft.OutlinedButton(
                                content=t("admin_remove_owner", lang),
                                on_click=lambda _e, oid=ow["id"], lbl=f"{ow['full_name']} ({ow['owner_code']})": _confirm_deactivate_owner(state, oid, lbl),
                            ),
                        ]
                    ),
                ]
                for it in (matched_tenants if q else ow["tenants"]):
                    ow_children.append(_tenant_tile(state, it, mem_by_t))
                for p in ow["payments"][:10]:
                    tn = t_map.get(p["tenant_id"], {}).get("full_name", "-")
                    ow_children.append(ft.Text(f"Pay: {tn} • {p['billing_month']} • ₹{format_inr(p['amount_paid'])} ({p['payment_method']}) [{p.get('approval_status')}]", size=12))
                results_col.controls.append(
                    card(
                        [
                            ft.ExpansionTile(
                                title=ft.Text(f"{ow['full_name']} ({ow['owner_code']})", weight=ft.FontWeight.BOLD, size=15, color=NAVY),
                                subtitle=ft.Text(f"{ow['property_name']} • {ow.get('approval_status')}", size=12),
                                controls=ow_children,
                                expanded=bool(q),
                                expanded_cross_axis_alignment=ft.CrossAxisAlignment.START,
                            )
                        ]
                    )
                )
            if not results_col.controls:
                results_col.controls.append(card([ft.Text("No active owners or matches found.", color=MUTED)]))

        search_f.on_change = lambda e: (build_all(e.control.value or ""), state.page.update())
        build_all(str(state.extra.get("admin_q", "")))
        controls.extend([search_f, results_col])

    elif state.admin_tab == 1:
        sel_id = str(state.extra.get("admin_sel_owner") or (active_owners[0]["id"] if active_owners else ""))
        if active_owners and sel_id not in [o["id"] for o in active_owners]:
            sel_id = active_owners[0]["id"]
        dd = ft.Dropdown(
            label="Select Registered Owner",
            value=sel_id if sel_id else None,
            options=[ft.DropdownOption(key=o["id"], text=f"{o['full_name']} ({o['owner_code']} — {o['property_name']})") for o in active_owners],
            expand=True,
        )

        async def on_sel(e: ft.ControlEvent) -> None:
            state.extra["admin_sel_owner"] = dd.value
            await render_admin_screen(state, from_bg=True)

        dd.on_select = on_sel
        controls.append(card([dd]))
        ow = owner_map.get(sel_id) if sel_id in [o["id"] for o in active_owners] else None
        if ow:
            controls.append(
                card(
                    [
                        wrap_row(
                            [
                                ft.Text(f"{ow['full_name']} ({ow['owner_code']})", weight=ft.FontWeight.BOLD, size=15),
                                ft.OutlinedButton(
                                    content="Edit Owner",
                                    on_click=lambda _e, oid=ow["id"]: state.extra.update({"admin_subview": ("edit_owner", oid)}) or state.page.run_task(render_admin_screen, state, True),
                                ),
                                ft.FilledButton(
                                    content="Impersonate",
                                    bgcolor=BLUE,
                                    color="#FFFFFF",
                                    on_click=lambda _e, oid=ow["id"]: state.page.run_task(_impersonate_user, state, "owner", oid),
                                ),
                                ft.OutlinedButton(
                                    content=t("admin_remove_owner", lang),
                                    on_click=lambda _e, oid=ow["id"], lbl=f"{ow['full_name']} ({ow['owner_code']})": _confirm_deactivate_owner(state, oid, lbl),
                                ),
                            ]
                        )
                    ]
                )
            )
            act_t = [it for it in ow["tenants"] if it.get("lifecycle_status") != "vacated"]
            vac_t = [it for it in ow["tenants"] if it.get("lifecycle_status") == "vacated"]
            t_ctrls: List[ft.Control] = [ft.Text(f"Active Tenants under {ow['full_name']} ({len(act_t)})", weight=ft.FontWeight.BOLD)]
            for it in act_t:
                t_ctrls.append(_tenant_tile(state, it, mem_by_t))
            controls.append(card(t_ctrls))
            v_ctrls: List[ft.Control] = [ft.Text(f"Vacated Tenants ({len(vac_t)})", weight=ft.FontWeight.BOLD, color=RED)]
            for it in vac_t:
                v_ctrls.append(_tenant_tile(state, it, mem_by_t))
            if not vac_t:
                v_ctrls.append(ft.Text("No vacated tenants under this owner.", size=12, color=MUTED))
            controls.append(card(v_ctrls))
            p_ctrls: List[ft.Control] = [ft.Text(f"Payments ({len(ow['payments'])})", weight=ft.FontWeight.BOLD)]
            for p in ow["payments"][:30]:
                tn = t_map.get(p["tenant_id"], {}).get("full_name", "-")
                p_ctrls.append(ft.Text(f"• {tn} • {p['billing_month']} • ₹{format_inr(p['amount_paid'])} ({p['payment_method']}) [{p.get('approval_status')}]", size=12))
            controls.append(card(p_ctrls))

    elif state.admin_tab == 2:
        raw_lockouts = data.get("lockouts", [])
        now_dt = datetime.now(timezone.utc)
        lockouts = []
        for lk in raw_lockouts:
            rem_s = 0
            if lk.get("locked_until"):
                try:
                    lu_dt = datetime.fromisoformat(str(lk["locked_until"]).replace("Z", "+00:00"))
                    rem_s = max(0, int((lu_dt - now_dt).total_seconds()))
                except ValueError:
                    rem_s = 0
            if lk.get("requires_admin_unlock") or rem_s > 0 or int(lk.get("consecutive_failures") or 0) > 0:
                lockouts.append((lk, rem_s))

        controls.append(ft.Text(f"Locked Accounts ({len(lockouts)})", weight=ft.FontWeight.BOLD, size=15, color=RED))
        for lk, rem_s in lockouts:
            def do_unlock(_e: ft.ControlEvent, ident: str = lk["identifier"]) -> None:
                def mutate(c: Dict[str, Any]) -> None:
                    c["lockouts"] = [row for row in c.get("lockouts", []) if row.get("identifier") != ident]

                _run_optimistic_admin(
                    state,
                    mutate,
                    lambda: state.api.invoke("auth-pin", {"action": "admin_unlock_account", "identifier": ident}, state.access_token),
                    "Lock removed!",
                )

            status_txt = (
                "24h Lock — Admin Unlock Only"
                if lk.get("requires_admin_unlock")
                else (f"Cooldown: {rem_s}s left" if rem_s > 0 else f"Failures: {lk.get('consecutive_failures', 0)}")
            )
            controls.append(
                card(
                    [
                        wrap_row(
                            [
                                ft.Text(f"{lk.get('display_name') or lk.get('identifier')}", weight=ft.FontWeight.BOLD, size=15),
                                badge(status_txt, "#FCE8E6", RED),
                            ]
                        ),
                        ft.Text(f"{lk.get('email') or lk.get('phone') or '-'} • Stage {lk.get('stage', 0)}/5 • Failures: {lk.get('consecutive_failures', 0)}", size=12, color=MUTED),
                        ft.FilledButton(content=t("remove_lock", lang), bgcolor=GREEN, color="#FFFFFF", on_click=lambda e, i=lk["identifier"]: do_unlock(e, i)),
                    ]
                )
            )
        if not lockouts:
            controls.append(card([ft.Text("No locked accounts.", color=MUTED)]))

        pend = [o for o in active_owners if o.get("approval_status") == "pending"]
        pend_t = [x for x in raw_tenants if x.get("approval_status") == "pending" and x.get("lifecycle_status") == "active" and owner_map.get(x["owner_id"], {}).get("is_active", True)]
        pend_m = [
            m for m in raw_members
            if m.get("status") in ("pending_add", "pending_edit", "pending_remove")
            and t_map.get(m["tenant_id"], {}).get("lifecycle_status") == "active"
            and owner_map.get(t_map.get(m["tenant_id"], {}).get("owner_id", ""), {}).get("is_active", True)
        ]
        pend_c = [
            p for p in raw_payments
            if p.get("approval_status") == "pending"
            and owner_map.get(p["owner_id"], {}).get("is_active", True)
            and t_map.get(p["tenant_id"], {}).get("lifecycle_status") != "deleted"
        ]

        controls.append(ft.Text(f"Pending Owners ({len(pend)})", weight=ft.FontWeight.BOLD, size=15, color=NAVY))
        for ow in pend:
            def rev_ow(_e: ft.ControlEvent, oid: str = ow["id"], dec: str = "approve") -> None:
                def mutate(c: Dict[str, Any]) -> None:
                    for x in c["owners"]:
                        if x["id"] == oid:
                            x["approval_status"] = "approved" if dec == "approve" else "rejected"

                _run_optimistic_admin(
                    state,
                    mutate,
                    lambda: state.api.rpc("admin_review_owner", state.access_token, {"p_owner_id": oid, "p_decision": dec, "p_note": ""}),
                    "Owner approved!" if dec == "approve" else "Owner rejected.",
                )

            controls.append(
                card(
                    [
                        wrap_row([ft.Text(f"{ow['full_name']} ({ow['owner_code']})", weight=ft.FontWeight.BOLD, size=16), status_badge("pending")]),
                        ft.Text(f"{ow['property_name']} — {ow.get('property_address', '')}", size=13),
                        ft.Text(f"Phone: {ow.get('phone')}", size=13, color=MUTED),
                        wrap_row(
                            [
                                ft.FilledButton(content=t("approve", lang), bgcolor=GREEN, color="#FFFFFF", on_click=lambda e, i=ow["id"]: rev_ow(e, i, "approve")),
                                ft.OutlinedButton(content=t("reject", lang), on_click=lambda e, i=ow["id"]: rev_ow(e, i, "reject")),
                            ]
                        ),
                    ]
                )
            )
        if not pend:
            controls.append(card([ft.Text("No pending owner registrations.", color=MUTED)]))

        controls.append(ft.Text(f"Pending Tenant Profiles ({len(pend_t)})", weight=ft.FontWeight.BOLD, size=15, color=NAVY))
        for tn in pend_t:
            ow = owner_map.get(tn["owner_id"], {})
            def rev_t(_e: ft.ControlEvent, tid: str = tn["id"], dec: str = "approve") -> None:
                def mutate(c: Dict[str, Any]) -> None:
                    for row in c["tenants"]:
                        if row["id"] == tid:
                            row["approval_status"] = "approved" if dec == "approve" else "rejected"
                _run_optimistic_admin(state, mutate, lambda: state.api.rpc("owner_review_tenant", state.access_token, {"p_tenant_id": tid, "p_decision": dec, "p_note": ""}), "Tenant reviewed!")
            controls.append(
                card(
                    [
                        wrap_row([ft.Text(f"{tn['full_name']} ({tn.get('room_number') or tn.get('tenant_code','')})", weight=ft.FontWeight.BOLD, size=15), status_badge("pending")]),
                        ft.Text(f"Owner: {ow.get('full_name','-')} ({ow.get('owner_code','-')}) • {tn.get('phone') or '-'}", size=12, color=MUTED),
                        wrap_row(
                            [
                                ft.FilledButton(content=t("approve", lang), bgcolor=GREEN, color="#FFFFFF", on_click=lambda e, i=tn["id"]: rev_t(e, i, "approve")),
                                ft.OutlinedButton(content=t("reject", lang), on_click=lambda e, i=tn["id"]: rev_t(e, i, "reject")),
                            ]
                        ),
                    ]
                )
            )
        if not pend_t:
            controls.append(card([ft.Text("No pending tenant profiles.", color=MUTED)]))

        controls.append(ft.Text(f"Pending Co-Residents ({len(pend_m)})", weight=ft.FontWeight.BOLD, size=15, color=NAVY))
        for m in pend_m:
            t_row = t_map.get(m["tenant_id"], {})
            ow = owner_map.get(t_row.get("owner_id", ""), {})
            def rev_m(_e: ft.ControlEvent, mid: str = m["id"], dec: str = "approve") -> None:
                def mutate(c: Dict[str, Any]) -> None:
                    for row in c["members"]:
                        if row["id"] == mid:
                            if dec == "approve" and row.get("status") == "pending_remove":
                                row["is_active"] = False
                            row["status"] = "approved" if dec == "approve" else "rejected"
                _run_optimistic_admin(state, mutate, lambda: state.api.rpc("owner_review_member", state.access_token, {"p_member_id": mid, "p_decision": dec, "p_reason": ""}), "Co-resident reviewed!")
            controls.append(
                card(
                    [
                        wrap_row([ft.Text(f"{m['full_name']} ({m.get('relation','')})", weight=ft.FontWeight.BOLD, size=15), status_badge(m.get("status", "pending"))]),
                        ft.Text(f"Tenant: {t_row.get('full_name','-')} • Owner: {ow.get('owner_code','-')}", size=12, color=MUTED),
                        wrap_row(
                            [
                                ft.FilledButton(content=t("approve", lang), bgcolor=GREEN, color="#FFFFFF", on_click=lambda e, i=m["id"]: rev_m(e, i, "approve")),
                                ft.OutlinedButton(content=t("reject", lang), on_click=lambda e, i=m["id"]: rev_m(e, i, "reject")),
                            ]
                        ),
                    ]
                )
            )
        if not pend_m:
            controls.append(card([ft.Text("No pending co-resident requests.", color=MUTED)]))

        controls.append(ft.Text(f"Pending Payment Approvals ({len(pend_c)})", weight=ft.FontWeight.BOLD, size=15, color=NAVY))
        for p in pend_c:
            t_row = t_map.get(p["tenant_id"], {})
            ow = owner_map.get(p["owner_id"], {})
            def app_p(_e: ft.ControlEvent, pid: str = p["id"]) -> None:
                def mutate(c: Dict[str, Any]) -> None:
                    for row in c["payments"]:
                        if row["id"] == pid:
                            row["approval_status"] = "approved"
                _run_optimistic_admin(state, mutate, lambda: state.api.rpc("owner_review_payment", state.access_token, {"p_payment_id": pid, "p_decision": "approve", "p_note": ""}), "Payment approved!")

            def rej_p(_e: ft.ControlEvent, pid: str = p["id"]) -> None:
                def on_reason(rs: str) -> None:
                    def mutate(c: Dict[str, Any]) -> None:
                        for row in c["payments"]:
                            if row["id"] == pid:
                                row["approval_status"] = "rejected"
                                row["review_note"] = rs
                    _run_optimistic_admin(state, mutate, lambda: state.api.rpc("owner_review_payment", state.access_token, {"p_payment_id": pid, "p_decision": "reject", "p_note": rs}), "Payment rejected!")
                show_reason_dialog(state, t("reject", lang), t("reason_required", lang), t("reject", lang), on_reason, danger=True)

            p_actions: List[ft.Control] = [
                ft.FilledButton(content=t("approve", lang), bgcolor=GREEN, color="#FFFFFF", on_click=app_p),
                ft.OutlinedButton(content=t("reject", lang), on_click=rej_p),
                ft.OutlinedButton(content=t("view_receipt", lang), on_click=lambda _e, pay=p: state.page.run_task(show_receipt_dialog, state, pay)),
            ]
            p_meta = f"Owner: {ow.get('full_name','-')} ({ow.get('owner_code','-')}) • {p.get('payment_method','cash')} • {p.get('payment_date','')}"
            if p.get("transaction_id"):
                p_meta += f" • Txn: {p['transaction_id']}"
            controls.append(
                card(
                    [
                        wrap_row([ft.Text(f"₹{format_inr(p['amount_paid'])} • {t_row.get('full_name','-')} ({p['billing_month']})", weight=ft.FontWeight.BOLD, size=15), status_badge("pending")]),
                        ft.Text(p_meta, size=12, color=MUTED),
                        wrap_row(p_actions),
                    ]
                )
            )
        if not pend_c:
            controls.append(card([ft.Text("No pending payments.", color=MUTED)]))

    elif state.admin_tab == 3:
        controls.append(card([ft.Text("Non-Active Owners & linked tenants. Restore or permanently delete all linked data.", size=13, color=MUTED)]))
        for ow in non_active_owners:
            def restore_ow(_e: ft.ControlEvent, oid: str = ow["id"]) -> None:
                def mutate(c: Dict[str, Any]) -> None:
                    for x in c["owners"]:
                        if x["id"] == oid:
                            x["is_active"] = True
                    for tn in c["tenants"]:
                        if tn["owner_id"] == oid and tn.get("lifecycle_status") == "inactive":
                            tn["lifecycle_status"] = tn.get("pre_inactive_status") or "active"
                            tn["is_active"] = tn["lifecycle_status"] == "active"

                _run_optimistic_admin(
                    state,
                    mutate,
                    lambda: state.api.invoke("auth-pin", {"action": "admin_restore_owner", "owner_id": oid}, state.access_token),
                    "Restoring Owner & tenants in background...",
                )

            tn_lines = [ft.Text(f"• {tn['full_name']} ({tn.get('tenant_code','')}) — ₹{format_inr(tn.get('monthly_rent'))}", size=12, color=MUTED) for tn in ow["tenants"][:10]]
            controls.append(
                card(
                    [
                        wrap_row([ft.Text(f"{ow['full_name']} ({ow['owner_code']})", weight=ft.FontWeight.BOLD, size=16), badge("Non-Active", "#FCE8E6", RED)]),
                        ft.Text(f"{ow['property_name']} • Tenants: {len(ow['tenants'])} • Payments: {len(ow['payments'])}", size=12, color=MUTED),
                        *tn_lines,
                        wrap_row(
                            [
                                ft.FilledButton(content=t("admin_restore_owner", lang), bgcolor=GREEN, color="#FFFFFF", on_click=restore_ow),
                                ft.FilledButton(
                                    content=t("admin_perm_delete_owner", lang),
                                    bgcolor=RED,
                                    color="#FFFFFF",
                                    on_click=lambda _e, oid=ow["id"], lbl=f"{ow['full_name']} ({len(ow['tenants'])} tenants)": _confirm_perm_delete_owner(state, oid, lbl),
                                ),
                            ]
                        ),
                    ]
                )
            )
        if not non_active_owners:
            controls.append(card([ft.Text("No non-active owners or linked users right now.", color=MUTED)]))

    else:
        controls.append(card([ft.Text("Tenants deleted by Owner remain recoverable here for 2 weeks.", size=13, color=MUTED)]))
        for dt in deleted_tenants:
            ow = owner_map.get(dt["owner_id"], {})

            def restore_t(_e: ft.ControlEvent, tid: str = dt["id"]) -> None:
                def mutate(c: Dict[str, Any]) -> None:
                    for tn in c["tenants"]:
                        if tn["id"] == tid:
                            desired = tn.get("pre_delete_status") or "active"
                            phone_val = tn.get("phone")
                            conflict = bool(
                                desired == "active"
                                and phone_val
                                and (
                                    any(x["id"] != tid and x.get("phone") == phone_val and x.get("lifecycle_status") == "active" for x in c["tenants"])
                                    or any(o.get("phone") == phone_val for o in c["owners"])
                                )
                            )
                            tn["lifecycle_status"] = "vacated" if conflict else desired
                            tn["is_active"] = tn["lifecycle_status"] == "active"

                _run_optimistic_admin(
                    state,
                    mutate,
                    lambda: state.api.rpc("admin_restore_tenant", state.access_token, {"p_tenant_id": tid}),
                    "Restoring tenant (to Old Tenants if phone already active elsewhere)...",
                )

            controls.append(
                card(
                    [
                        wrap_row([ft.Text(f"{dt['full_name']} ({dt.get('tenant_code', '')})", weight=ft.FontWeight.BOLD, size=16), status_badge("deleted")]),
                        ft.Text(f"Owner: {ow.get('full_name', '-')} ({ow.get('owner_code', '-')}) • Phone: {dt.get('phone') or '-'}", size=12),
                        ft.Text(f"Deleted: {str(dt.get('deleted_at') or '')[:10]} • Restore before: {str(dt.get('restore_until') or '')[:10]}", size=12, color=RED),
                        wrap_row(
                            [
                                ft.FilledButton(content=t("restore_tenant", lang), bgcolor=GREEN, color="#FFFFFF", on_click=restore_t),
                                ft.FilledButton(
                                    content=t("admin_delete_tenant", lang),
                                    bgcolor=RED,
                                    color="#FFFFFF",
                                    on_click=lambda _e, tid=dt["id"], lbl=dt["full_name"]: _confirm_admin_delete_tenant(state, tid, lbl),
                                ),
                            ]
                        ),
                    ]
                )
            )
        if not deleted_tenants:
            controls.append(card([ft.Text("No deleted tenants in the 2-week recovery window.", color=MUTED)]))

    mount_screen(state, make_appbar(state, "Admin Console"), ft.ListView(expand=True, spacing=10, controls=controls), navbar=navbar)
