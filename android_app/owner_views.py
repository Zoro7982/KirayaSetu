"""Owner screens for KirayaSetu Android app."""

import asyncio
from datetime import date, datetime, timezone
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
    badge,
    card,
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
from validators import current_billing_month, format_inr, normalize_phone, parse_whole_number


async def _fetch_owner_data(state: AppState) -> Dict[str, Any]:
    now_iso = datetime.now(timezone.utc).isoformat()
    owner, active_tenants, old_tenants, members, payments = await asyncio.gather(
        state.api.select("owners", state.access_token, {"id": f"eq.{state.user_id}"}, single=True),
        state.api.select("tenants", state.access_token, {"owner_id": f"eq.{state.user_id}", "is_active": "eq.true", "lifecycle_status": "eq.active", "order": "room_number.asc,created_at.desc"}),
        state.api.select("tenants", state.access_token, {"owner_id": f"eq.{state.user_id}", "lifecycle_status": "eq.vacated", "retention_until": f"gt.{now_iso}", "order": "vacated_at.desc"}),
        state.api.select("household_members", state.access_token, {"is_active": "eq.true", "order": "created_at.asc"}),
        state.api.select("payments", state.access_token, {"owner_id": f"eq.{state.user_id}", "order": "created_at.desc", "limit": "200"}),
    )
    return {
        "owner": owner,
        "active_tenants": active_tenants,
        "old_tenants": old_tenants,
        "members": members,
        "payments": payments,
    }


def _sync_owner_bg(state: AppState) -> None:
    if state.extra.get("owner_syncing"):
        return

    async def _job() -> None:
        state.extra["owner_syncing"] = True
        try:
            fresh = await _fetch_owner_data(state)
            prev = state.extra.get("owner_cache")
            state.extra["owner_cache"] = fresh
            if state.role == "owner" and state.access_token and not state.extra.get("owner_subview") and fresh != prev:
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
    cache = state.extra.get("owner_cache")
    if cache:
        mutate_cache(cache)
    show_snack(state, success_msg)
    state.page.run_task(render_owner_screen, state, True)

    async def _bg() -> None:
        try:
            await remote_call()
            fresh = await _fetch_owner_data(state)
            state.extra["owner_cache"] = fresh
            if state.role == "owner" and state.access_token and not state.extra.get("owner_subview"):
                await render_owner_screen(state, from_bg=True)
        except Exception as exc:
            show_api_error(state, exc)
            try:
                fresh = await _fetch_owner_data(state)
                state.extra["owner_cache"] = fresh
                if state.role == "owner" and state.access_token:
                    await render_owner_screen(state, from_bg=True)
            except Exception:
                pass

    state.page.run_task(_bg)


async def _render_owner_settings(state: AppState, owner: Dict[str, Any]) -> None:
    lang = state.lang
    name_f = text_field(t("full_name", lang) + " *", value=str(owner.get("full_name", "")))
    prop_f = text_field(t("property_name", lang) + " *", value=str(owner.get("property_name", "")))
    addr_f = text_field(t("property_addr", lang), value=str(owner.get("property_address", "")), multiline=True)
    phone_f = int_field(t("mobile", lang) + " *", value=str(owner.get("phone", "")), max_length=10)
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
        p = normalize_phone(phone_f.value or "")
        try:
            await state.api.update(
                "owners",
                state.access_token,
                {"id": f"eq.{owner['id']}"},
                {
                    "full_name": name_f.value.strip(),
                    "property_name": prop_f.value.strip(),
                    "property_address": (addr_f.value or "").strip(),
                    "phone": p,
                    "approval_status": "pending",
                },
            )
            show_snack(state, "Profile updated and sent for Admin re-approval.")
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
            ft.Text("Note: Updating profile requires Admin re-approval.", size=12, color=AMBER),
            name_f,
            prop_f,
            addr_f,
            phone_f,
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
    aadhaar_f = int_field(t("aadhaar", lang) + " *", max_length=12)
    aadhaar_doc = PickedDoc()
    aadhaar_lbl = ft.Text("Optional JPG/PDF <= 2 MB" if lang == "en" else "वैकल्पिक JPG/PDF <= 2 MB", size=12, color=MUTED)
    aadhaar_box = file_upload_box(state, "Upload Aadhaar (Optional)", aadhaar_doc, aadhaar_lbl)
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

    def get_rules() -> List[FieldRule]:
        rules = [
            FieldRule("at_name", name_f, lambda: bool((name_f.value or "").strip()), "Enter tenant full name.", "किरायेदार का नाम लिखें।"),
            FieldRule("at_phone", phone_f, lambda: not (phone_f.value or "").strip() or len(normalize_phone(phone_f.value or "")) == 10, "If provided, mobile must be 10 digits.", "मोबाइल 10 अंकों का होना चाहिए।"),
            FieldRule("at_lemail", login_email_f, lambda: not (login_email_f.value or "").strip() or "@" in (login_email_f.value or ""), "Enter a valid login Email ID.", "सही लॉग इन ईमेल डालें।"),
            FieldRule("at_lpwd", login_pwd_f, lambda: not (login_email_f.value or "").strip() and not (login_pwd_f.value or "") or (bool((login_email_f.value or "").strip()) and len(login_pwd_f.value or "") >= 8), "Login password must be at least 8 characters with Email ID.", "लॉग इन के लिए ईमेल और कम से कम 8 अक्षर का पासवर्ड डालें।"),
            FieldRule("at_home", home_f, lambda: bool((home_f.value or "").strip()), "Enter hometown.", "गृहनगर लिखें।"),
            FieldRule("at_last", last_f, lambda: bool((last_f.value or "").strip()), "Enter previous address.", "पिछला पता लिखें।"),
            FieldRule("at_aadhaar", aadhaar_f, lambda: len("".join(c for c in (aadhaar_f.value or "") if c.isdigit())) == 12, "Enter 12-digit Aadhaar number.", "12 अंकों का आधार नंबर डालें।"),
            FieldRule("at_em_name", em_name_f, lambda: bool((em_name_f.value or "").strip()), "Enter emergency contact name.", "आपातकालीन संपर्क नाम लिखें।"),
            FieldRule("at_em_phone", em_phone_f, lambda: len(normalize_phone(em_phone_f.value or "")) == 10, "Enter 10-digit emergency mobile number.", "आपातकालीन 10 अंकों का नंबर डालें।"),
            FieldRule("at_rent", rent_f, lambda: (rent_f.value or "").strip().isdigit(), "Enter monthly rent (0 or more).", "मासिक किराया दर्ज करें।"),
            FieldRule("at_due", due_f, lambda: (due_f.value or "").strip().isdigit() and 1 <= int((due_f.value or "").strip()) <= 28, "Due day must be between 1 and 28.", "किराया तारीख 1 से 28 के बीच रखें।"),
            FieldRule("at_count", count_f, lambda: (count_f.value or "").strip().isdigit() and len(cores_slots) == min(20, max(0, int((count_f.value or "").strip()))), "Enter number of people living with tenant (0 or more).", "साथ रहने वालों की संख्या डालें (0 या अधिक)।"),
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
    v.bind(name_f, phone_f, login_email_f, login_pwd_f, home_f, last_f, aadhaar_f, em_name_f, em_phone_f, rent_f, due_f, count_f)
    v.refresh(update_page=False)

    async def save_tenant(e: ft.ControlEvent) -> None:
        if not await v.validate_and_scroll():
            return
        aad = "".join(c for c in (aadhaar_f.value or "") if c.isdigit())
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
        try:
            tenant = await state.api.insert(
                "tenants",
                state.access_token,
                {
                    "owner_id": owner["id"],
                    "is_literate": False,
                    "created_by_owner": True,
                    "full_name": name_f.value.strip(),
                    "room_number": (room_f.value or "").strip(),
                    "phone": t_phone,
                    "hometown": home_f.value.strip(),
                    "last_location": last_f.value.strip(),
                    "aadhaar_number": aad,
                    "emergency_contact_name": em_name_f.value.strip(),
                    "emergency_contact_relation": (em_rel_f.value or "").strip(),
                    "emergency_contact_phone": em_p,
                    "monthly_rent": rent_val,
                    "rent_due_day": due_val,
                    "approval_status": "approved",
                    "approved_by": owner["id"],
                    "move_in_date": date.today().isoformat(),
                },
            )
            tid = tenant["id"]
            if aadhaar_doc.data:
                ap = await state.api.upload_file(f"{tid}/aadhaar_{uuid.uuid4().hex[:8]}.{aadhaar_doc.ext}", state.access_token, aadhaar_doc.data, aadhaar_doc.content_type)
                await state.api.update("tenants", state.access_token, {"id": f"eq.{tid}"}, {"aadhaar_doc_path": ap})
            for slot in cores_slots:
                mp = await state.api.upload_file(f"{tid}/member_{uuid.uuid4().hex[:8]}.{slot['doc'].ext}", state.access_token, slot["doc"].data, slot["doc"].content_type)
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
                        "id_doc_path": mp,
                        "status": "approved",
                        "requested_by": owner["id"],
                        "reviewed_by": owner["id"],
                    },
                )
            if t_email and t_pwd:
                await state.api.invoke("auth-pin", {"action": "owner_provision_tenant_email_login", "tenant_id": tid, "email": t_email, "password": t_pwd}, state.access_token)
            show_snack(state, "Tenant saved!")
            state.extra.pop("owner_subview", None)
            await render_owner_screen(state)
        except Exception as exc:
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
            aadhaar_f,
            aadhaar_box,
            em_name_f,
            em_rel_f,
            em_phone_f,
            rent_f,
            due_f,
            count_f,
            cores_col,
            busy,
            save_btn,
        ]
    )
    body.controls = [c]
    mount_screen(state, make_appbar(state, t("add_tenant", lang), back_cb=go_back), body)


async def _render_tenant_detail(state: AppState, owner: Dict[str, Any], tenant_id: str) -> None:
    lang = state.lang
    tenant = await state.api.select("tenants", state.access_token, {"id": f"eq.{tenant_id}"}, single=True)
    if not tenant or tenant.get("lifecycle_status") == "deleted":
        state.extra.pop("owner_subview", None)
        await render_owner_screen(state)
        return

    members = await state.api.select("household_members", state.access_token, {"tenant_id": f"eq.{tenant_id}", "is_active": "eq.true", "order": "created_at.asc"})
    payments = await state.api.select("payments", state.access_token, {"tenant_id": f"eq.{tenant_id}", "order": "billing_month.desc,created_at.desc", "limit": "24"})
    is_vacated = tenant.get("lifecycle_status") == "vacated"

    async def go_back() -> None:
        state.extra.pop("owner_subview", None)
        await render_owner_screen(state)

    body = scroll_col([], spacing=10)
    controls: List[ft.Control] = []

    # Summary & Docs
    doc_btns: List[ft.Control] = []
    if tenant.get("aadhaar_doc_path"):
        doc_btns.append(ft.OutlinedButton(content="Aadhaar Doc", on_click=lambda _: state.page.run_task(open_doc_url, state, tenant["aadhaar_doc_path"])))
    if tenant.get("secondary_id_doc_path"):
        doc_btns.append(ft.OutlinedButton(content="Secondary ID", on_click=lambda _: state.page.run_task(open_doc_url, state, tenant["secondary_id_doc_path"])))
    if tenant.get("phone"):
        doc_btns.append(ft.OutlinedButton(content=f"Call {tenant['phone']}", icon=ft.Icons.CALL, on_click=lambda _: state.page.run_task(state.url_launcher.launch_url, f"tel:{tenant['phone']}")))

    controls.append(
        card(
            [
                wrap_row([ft.Text(f"{tenant['full_name']} ({tenant.get('tenant_code', '')})", size=18, weight=ft.FontWeight.BOLD, color=NAVY), status_badge("vacated" if is_vacated else tenant.get("approval_status", "pending"))]),
                ft.Text(f"{t('room_number', lang)}: {tenant.get('room_number') or '-'} • Rent: ₹{format_inr(tenant.get('monthly_rent'))}", size=14, weight=ft.FontWeight.W_600),
                ft.Text(f"{t('hometown', lang)}: {tenant.get('hometown', '-')} • Prev: {tenant.get('last_location', '-')}", size=13),
                ft.Text(f"Aadhaar: {tenant.get('aadhaar_number', '-')}", size=13),
                ft.Text(f"Emergency: {tenant.get('emergency_contact_name', '-')} ({tenant.get('emergency_contact_phone', '-')})", size=13),
                wrap_row(doc_btns) if doc_btns else ft.Container(height=0),
            ]
        )
    )

    if not is_vacated:
        # Rent update
        rent_f = int_field(t("monthly_rent", lang) + " *", value=str(int(float(tenant.get("monthly_rent") or 0))))
        r_reason = text_field("Rent Reason (Optional)")
        rent_btn = ft.FilledButton(content="Update Rent", bgcolor=BLUE, color="#FFFFFF")
        rent_v = FormValidator(state, body, rent_btn, BLUE, lambda: [FieldRule("td_rent", rent_f, lambda: (rent_f.value or "").strip().isdigit(), "Enter monthly rent (0 or more).", "मासिक किराया दर्ज करें।")])
        rent_v.bind(rent_f)
        rent_v.refresh(update_page=False)

        async def update_rent(e: ft.ControlEvent) -> None:
            if not await rent_v.validate_and_scroll():
                return
            try:
                val = parse_whole_number(rent_f.value or "", "Monthly rent", minimum=0)
                await state.api.rpc("owner_update_rent", state.access_token, {"p_tenant_id": tenant_id, "p_new_rent": val, "p_reason": (r_reason.value or "").strip()})
                show_snack(state, "Rent updated! Tenant notified.")
                await _render_tenant_detail(state, owner, tenant_id)
            except Exception as exc:
                show_api_error(state, exc)

        rent_btn.on_click = update_rent
        controls.append(card([ft.Text("Fix / Update Monthly Rent", weight=ft.FontWeight.BOLD), rent_f, r_reason, rent_btn]))

        # Provision Optional Email + Password Login
        p_email = text_field("Tenant Login Email *", value=str(tenant.get("email") or ""), keyboard_type=ft.KeyboardType.EMAIL)
        p_pwd = text_field("Password (min 8 chars) *", password=True)
        login_btn = ft.FilledButton(content="Save Email Login", bgcolor=NAVY, color="#FFFFFF")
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

        # Log payment
        pm_m = text_field(t("billing_month", lang) + " *", value=current_billing_month())
        pm_a = int_field(t("amount_paid", lang) + " *", value=str(int(float(tenant.get("monthly_rent") or 0)) or ""))
        pm_mode = ft.Dropdown(
            label=t("payment_method", lang),
            value="cash",
            options=[
                ft.DropdownOption(key="cash", text="Cash"),
                ft.DropdownOption(key="upi", text="UPI / Online"),
                ft.DropdownOption(key="bank_transfer", text="Bank Transfer"),
                ft.DropdownOption(key="other", text="Other Online"),
            ],
            expand=True,
        )
        pm_txn = text_field(t("txn_id", lang) + " *")
        pm_txn_box = ft.Column([pm_txn], visible=False)
        pay_btn = ft.FilledButton(content="Record Payment", bgcolor=GREEN, color="#FFFFFF")

        def pay_rules() -> List[FieldRule]:
            rules = [
                FieldRule("td_pm_m", pm_m, lambda: bool((pm_m.value or "").strip()), "Enter billing month (YYYY-MM).", "भुगतान का महीना लिखें।"),
                FieldRule("td_pm_a", pm_a, lambda: (pm_a.value or "").strip().isdigit() and int((pm_a.value or "").strip()) >= 1, "Enter paid amount (at least ₹1).", "राशि दर्ज करें (कम से कम ₹1)।"),
            ]
            if (pm_mode.value or "cash") != "cash":
                rules.append(FieldRule("td_pm_txn", pm_txn, lambda: bool((pm_txn.value or "").strip()), "Enter Transaction / Reference ID.", "ट्रांज़ैक्शन आईडी लिखें।"))
            return rules

        pay_v = FormValidator(state, body, pay_btn, GREEN, pay_rules)
        pm_mode.on_select = lambda _: setattr(pm_txn_box, "visible", pm_mode.value != "cash") or pay_v.refresh()
        pay_v.bind(pm_m, pm_a, pm_txn)
        pay_v.refresh(update_page=False)

        async def add_pay(e: ft.ControlEvent) -> None:
            if not await pay_v.validate_and_scroll():
                return
            try:
                amt = parse_whole_number(pm_a.value or "", "Amount", minimum=1)
                mode = pm_mode.value or "cash"
                txn = "" if mode == "cash" else (pm_txn.value or "").strip()
                await state.api.insert(
                    "payments",
                    state.access_token,
                    {
                        "tenant_id": tenant_id,
                        "owner_id": owner["id"],
                        "billing_month": (pm_m.value or current_billing_month()).strip(),
                        "expected_rent": int(float(tenant.get("monthly_rent") or 0)),
                        "amount_paid": amt,
                        "payment_method": mode,
                        "payment_date": date.today().isoformat(),
                        "transaction_id": txn,
                        "logged_by_user_id": owner["id"],
                        "logged_by_role": "owner",
                    },
                )
                show_snack(state, "Payment recorded!")
                await _render_tenant_detail(state, owner, tenant_id)
            except Exception as exc:
                show_api_error(state, exc)

        pay_btn.on_click = add_pay
        controls.append(card([ft.Text(t("log_payment", lang), weight=ft.FontWeight.BOLD), pm_m, pm_a, pm_mode, pm_txn_box, pay_btn]))

        # Vacate notice & Confirm Vacated (only after profile approval)
        if tenant.get("approval_status") == "approved":
            vd_f = text_field(t("vacate_date", lang), value=str(tenant.get("vacate_date") or date.today().isoformat()))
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
                                ft.OutlinedButton(content=t("set_vacate", lang), on_click=do_set_vac),
                                ft.FilledButton(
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
            "Tenant deleted! Syncing in background...",
        )

    controls.append(
        card(
            [
                ft.Text(t("delete_tenant", lang), weight=ft.FontWeight.BOLD, color=RED),
                ft.Text(t("delete_warning", lang), size=12, color=MUTED),
                ft.FilledButton(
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

    # Co-residents & Payments summary
    mem_ctrls: List[ft.Control] = [ft.Text(f"People living with tenant ({len(members)})", weight=ft.FontWeight.BOLD)]
    for m in members:
        mem_ctrls.append(ft.Text(f"• {m['full_name']} ({m.get('relation', '')}) — {id_type_label(m.get('id_type', ''))}: {m.get('id_number', '')} [{m.get('status')}]", size=13))
    controls.append(card(mem_ctrls))

    pay_ctrls: List[ft.Control] = [ft.Text(f"Payments ({len(payments)})", weight=ft.FontWeight.BOLD)]
    for p in payments[:10]:
        pay_ctrls.append(ft.Text(f"• {p['billing_month']} — ₹{format_inr(p['amount_paid'])} ({p['payment_method']}) [{p.get('approval_status')}]", size=13))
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

    if owner.get("approval_status") != "approved":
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

    if sub == "add_tenant":
        await _render_add_tenant(state, owner)
        return
    if isinstance(sub, tuple) and sub[0] == "tenant_detail":
        await _render_tenant_detail(state, owner, sub[1])
        return

    month = current_billing_month()
    active_tenants = cache["active_tenants"]
    old_tenants = cache["old_tenants"]
    members = cache["members"]
    payments = cache["payments"]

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

    navbar = ft.NavigationBar(
        selected_index=state.owner_tab,
        on_change=on_nav,
        destinations=[
            ft.NavigationBarDestination(icon=ft.Icons.APARTMENT_OUTLINED, selected_icon=ft.Icons.APARTMENT, label=t("nav_tenants", lang)),
            ft.NavigationBarDestination(icon=ft.Icons.FACT_CHECK_OUTLINED, selected_icon=ft.Icons.FACT_CHECK, label=t("nav_approvals", lang)),
            ft.NavigationBarDestination(icon=ft.Icons.PAYMENTS_OUTLINED, selected_icon=ft.Icons.PAYMENTS, label=t("nav_payments", lang)),
            ft.NavigationBarDestination(icon=ft.Icons.HISTORY_OUTLINED, selected_icon=ft.Icons.HISTORY, label=t("nav_old_tenants", lang)),
        ],
    )

    body = scroll_col([], spacing=10)
    controls: List[ft.Control] = []

    if state.owner_tab == 0:
        total_collected = sum(paid_month.values())
        controls.append(
            card(
                [
                    wrap_row(
                        [
                            ft.Text(f"{owner['property_name']} ({owner['owner_code']})", size=16, weight=ft.FontWeight.BOLD, color="#FFFFFF"),
                            ft.TextButton(content=ft.Text("Settings", color="#B9D1EE"), on_click=lambda _: state.extra.update({"owner_subview": "settings"}) or state.page.run_task(render_owner_screen, state)),
                        ]
                    ),
                    ft.Text(f"Active Tenants: {len(active_tenants)}  •  {month} Collected: ₹{format_inr(total_collected)}", size=13, color="#DCE8FA"),
                ],
                bgcolor=NAVY,
                border_color=NAVY,
            )
        )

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
                            ft.FilledButton(content=t("confirm_vacated", lang), bgcolor=RED, color="#FFFFFF", on_click=confirm_vac),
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
                paid = paid_month.get(item["id"], 0.0)
                rent = float(item.get("monthly_rent") or 0)
                m_stat = "paid" if (paid >= rent and rent > 0) else ("partial" if paid > 0 else "unpaid")
                approved_mems = sum(1 for m in m_list if m.get("status") == "approved")

                def open_t(_e: ft.ControlEvent, tid_val: str = item["id"]) -> None:
                    state.extra["owner_subview"] = ("tenant_detail", tid_val)
                    state.page.run_task(render_owner_screen, state)

                c = card(
                    [
                        wrap_row(
                            [
                                ft.Text(item["full_name"], size=16, weight=ft.FontWeight.BOLD, color=BLUE),
                                status_badge(item.get("approval_status", "pending")),
                                status_badge(m_stat),
                            ]
                        ),
                        ft.Text(f"{item.get('room_number') or '-'}  •  {item.get('tenant_code', '')}  •  People living in room: {1 + approved_mems}", size=12, color=MUTED),
                        ft.Text(f"Rent: ₹{format_inr(rent)}  •  Paid ({month}): ₹{format_inr(paid)}", size=13, weight=ft.FontWeight.W_600),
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
                    ft.FilledButton(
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
                _run_optimistic_owner(state, mutate, lambda: state.api.rpc("owner_review_tenant", state.access_token, {"p_tenant_id": tid, "p_decision": dec, "p_note": ""}), "Updated! Syncing...")
            controls.append(card([ft.Text(f"Tenant: {x['full_name']} ({x.get('room_number','-')})", weight=ft.FontWeight.BOLD), wrap_row([ft.FilledButton(content=t("approve", lang), bgcolor=GREEN, color="#FFFFFF", on_click=lambda e, i=x["id"]: rev_t(e, i, "approve")), ft.OutlinedButton(content=t("reject", lang), on_click=lambda e, i=x["id"]: rev_t(e, i, "reject"))])]))

        for m in pend_m:
            tname = t_map.get(m["tenant_id"], {}).get("full_name", "-")
            def rev_m(_e: ft.ControlEvent, mid: str = m["id"], dec: str = "approve") -> None:
                def mutate(c: Dict[str, Any]) -> None:
                    for row in c["members"]:
                        if row["id"] == mid:
                            if dec == "approve" and row.get("status") == "pending_remove":
                                row["is_active"] = False
                            row["status"] = "approved" if dec == "approve" else "rejected"
                _run_optimistic_owner(state, mutate, lambda: state.api.rpc("owner_review_member", state.access_token, {"p_member_id": mid, "p_decision": dec, "p_note": ""}), "Updated! Syncing...")
            controls.append(card([ft.Text(f"Co-Resident ({m['status']}): {m['full_name']} for {tname}", weight=ft.FontWeight.BOLD), wrap_row([ft.FilledButton(content=t("approve", lang), bgcolor=GREEN, color="#FFFFFF", on_click=lambda e, i=m["id"]: rev_m(e, i, "approve")), ft.OutlinedButton(content=t("reject", lang), on_click=lambda e, i=m["id"]: rev_m(e, i, "reject"))])]))

        for p in pend_c:
            tname = t_map.get(p["tenant_id"], {}).get("full_name", "-")
            def rev_p(_e: ft.ControlEvent, pid: str = p["id"], dec: str = "approve") -> None:
                def mutate(c: Dict[str, Any]) -> None:
                    for row in c["payments"]:
                        if row["id"] == pid:
                            row["approval_status"] = "approved" if dec == "approve" else "rejected"
                _run_optimistic_owner(state, mutate, lambda: state.api.rpc("owner_review_payment", state.access_token, {"p_payment_id": pid, "p_decision": dec, "p_note": ""}), "Updated! Syncing...")
            p_btns: List[ft.Control] = [
                ft.FilledButton(content=t("approve", lang), bgcolor=GREEN, color="#FFFFFF", on_click=lambda e, i=p["id"]: rev_p(e, i, "approve")),
                ft.OutlinedButton(content=t("reject", lang), on_click=lambda e, i=p["id"]: rev_p(e, i, "reject")),
            ]
            if p.get("screenshot_path"):
                p_btns.append(ft.OutlinedButton(content="Receipt", on_click=lambda _e, path=p["screenshot_path"]: state.page.run_task(open_doc_url, state, path)))
            p_sub = f"{payment_method_label(p.get('payment_method', 'cash'), lang)} • {p['billing_month']}"
            if p.get("transaction_id"):
                p_sub += f" • Txn: {p['transaction_id']}"
            controls.append(card([ft.Text(f"Pending Payment: ₹{format_inr(p['amount_paid'])} by {tname}", weight=ft.FontWeight.BOLD), ft.Text(p_sub, size=12, color=MUTED), wrap_row(p_btns)]))

        if not controls:
            controls.append(card([ft.Text("No pending approvals.", color=MUTED)]))

    elif state.owner_tab == 2:
        t_map = {x["id"]: x["full_name"] for x in active_tenants + old_tenants}
        for p in payments[:50]:
            btns: List[ft.Control] = []
            if p.get("screenshot_path"):
                btns.append(ft.OutlinedButton(content="Receipt", on_click=lambda _e, path=p["screenshot_path"]: state.page.run_task(open_doc_url, state, path)))
            controls.append(
                card(
                    [
                        wrap_row([ft.Text(f"{t_map.get(p['tenant_id'], '-')} • ₹{format_inr(p['amount_paid'])}", weight=ft.FontWeight.BOLD), status_badge(p.get("approval_status", "approved"))]),
                        ft.Text(f"{p['billing_month']} • {payment_method_label(p['payment_method'], lang)} • {p.get('payment_date','')}", size=12, color=MUTED),
                        wrap_row(btns) if btns else ft.Container(height=0),
                    ]
                )
            )
        if not controls:
            controls.append(card([ft.Text("No payments logged yet.", color=MUTED)]))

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
