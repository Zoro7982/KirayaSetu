"""Authentication screens (Login, Tenant Register, Owner Register, Hidden Admin Login/Setup)."""

from typing import Callable, Awaitable, List
import flet as ft

from i18n_app import t
from ui_helpers import (
    BLUE,
    GREEN,
    MUTED,
    NAVY,
    AppState,
    FieldRule,
    FormValidator,
    card,
    int_field,
    make_appbar,
    mount_screen,
    save_session,
    scroll_col,
    show_api_error,
    show_snack,
    text_field,
    wrap_row,
)
from validators import normalize_phone


async def open_hidden_admin_dialog(state: AppState) -> None:
    admin_exists = True
    try:
        res = await state.api.invoke("auth-pin", {"action": "check_admin_bootstrap"})
        admin_exists = bool(res.get("admin_exists", True))
    except Exception:
        pass

    name_f = text_field("Admin Name" if state.lang == "en" else "एडमिन नाम")
    phone_f = int_field(t("mobile", state.lang), max_length=10)
    pin_f = int_field(t("pin", state.lang), max_length=4, password=True)
    status_txt = ft.Text("", size=12, color=MUTED)

    fields: List[ft.Control] = []
    if not admin_exists:
        fields.append(ft.Text("First-time Admin setup", size=13, color=MUTED))
        fields.append(name_f)
    fields.extend([phone_f, pin_f, status_txt])

    async def submit_admin(e: ft.ControlEvent) -> None:
        p = normalize_phone(phone_f.value or "")
        pin = (pin_f.value or "").strip()
        if len(p) != 10 or len(pin) != 4:
            status_txt.value = "Enter 10-digit mobile and 4-digit PIN."
            status_txt.color = "#C5221F"
            state.page.update()
            return
        try:
            if admin_exists:
                out = await state.api.invoke("auth-pin", {"action": "login", "phone": p, "pin": pin})
                if out.get("role") != "admin":
                    status_txt.value = "Only Admin accounts can sign in here."
                    status_txt.color = "#C5221F"
                    state.page.update()
                    return
            else:
                if not (name_f.value or "").strip():
                    status_txt.value = "Enter Admin Name."
                    state.page.update()
                    return
                out = await state.api.invoke(
                    "auth-pin",
                    {
                        "action": "register_admin",
                        "full_name": (name_f.value or "").strip(),
                        "phone": p,
                        "pin": pin,
                        "preferred_language": state.lang,
                    },
                )
            state.page.pop_dialog()
            await save_session(state, out["session"], "admin")
            if state.render_fn:
                await state.render_fn()
        except Exception as exc:
            state.page.pop_dialog()
            show_api_error(state, exc)

    dlg = ft.AlertDialog(
        modal=True,
        title=ft.Text("Admin Console", weight=ft.FontWeight.BOLD),
        content=ft.Column(controls=fields, tight=True, spacing=8),
        actions=[
            ft.OutlinedButton(content="Cancel", on_click=lambda _: state.page.pop_dialog()),
            ft.FilledButton(content="Enter", bgcolor=NAVY, color="#FFFFFF", on_click=submit_admin),
        ],
    )
    state.page.show_dialog(dlg)


async def render_login_screen(
    state: AppState,
    go_register_tenant: Callable[[], Awaitable[None]],
    go_register_owner: Callable[[], Awaitable[None]],
) -> None:
    lang = state.lang
    phone_f = int_field(t("mobile", lang), max_length=10)
    pin_f = int_field(t("pin", lang), max_length=4, password=True)
    busy_bar = ft.ProgressBar(visible=False)
    login_btn = ft.FilledButton(content=t("login", lang), bgcolor=BLUE, color="#FFFFFF", expand=True)
    body = scroll_col([])

    validator = FormValidator(
        state,
        body,
        login_btn,
        BLUE,
        lambda: [
            FieldRule("login_phone", phone_f, lambda: len(normalize_phone(phone_f.value or "")) == 10, "Enter 10-digit mobile number.", "10 अंकों का मोबाइल नंबर डालें।"),
            FieldRule("login_pin", pin_f, lambda: len((pin_f.value or "").strip()) == 4, "Enter 4-digit PIN.", "4 अंकों का पिन डालें।"),
        ],
    )
    validator.bind(phone_f, pin_f)
    validator.refresh(update_page=False)

    async def do_login(e: ft.ControlEvent) -> None:
        if not await validator.validate_and_scroll():
            return
        p = normalize_phone(phone_f.value or "")
        pin = (pin_f.value or "").strip()
        busy_bar.visible = True
        state.page.update()
        try:
            res = await state.api.invoke("auth-pin", {"action": "login", "phone": p, "pin": pin})
            role = res.get("role", "tenant")
            if role == "admin":
                show_snack(state, "Invalid mobile or 4-digit PIN.", is_error=True)
                busy_bar.visible = False
                state.page.update()
                return
            await save_session(state, res["session"], role)
            if state.render_fn:
                await state.render_fn()
        except Exception as exc:
            busy_bar.visible = False
            state.page.update()
            show_api_error(state, exc)

    login_btn.on_click = do_login

    async def on_long_press_logo(e: ft.ControlEvent) -> None:
        await open_hidden_admin_dialog(state)

    hero = ft.GestureDetector(
        on_long_press_start=on_long_press_logo,
        content=card(
            [
                ft.Text(t("app_name", lang), size=24, weight=ft.FontWeight.BOLD, color="#FFFFFF"),
                ft.Text(t("tagline", lang), size=13, color="#B9D1EE"),
            ],
            bgcolor=NAVY,
            border_color=NAVY,
        ),
    )

    login_card = card(
        [
            ft.Text(t("login", lang), size=18, weight=ft.FontWeight.BOLD, color=NAVY),
            phone_f,
            pin_f,
            busy_bar,
            login_btn,
            ft.Divider(height=12),
            ft.OutlinedButton(
                content=t("register_tenant", lang),
                expand=True,
                on_click=lambda _: state.page.run_task(go_register_tenant),
            ),
            ft.Row(
                alignment=ft.MainAxisAlignment.CENTER,
                controls=[
                    ft.TextButton(
                        content=ft.Text(t("owner_reg_link", lang), size=12, color=MUTED),
                        on_click=lambda _: state.page.run_task(go_register_owner),
                    )
                ],
            ),
        ]
    )

    body.controls = [hero, login_card]
    appbar = make_appbar(state, t("app_name", lang), show_logout=False, on_title_long_press=on_long_press_logo)
    mount_screen(state, appbar, body)


async def render_register_tenant_screen(state: AppState, go_login: Callable[[], Awaitable[None]]) -> None:
    lang = state.lang
    owners = []
    try:
        owners = await state.api.select(
            "owners",
            None,
            {"approval_status": "eq.approved", "select": "id,owner_code,property_name,full_name", "order": "created_at.asc"},
        )
    except Exception:
        pass

    owner_opts = [
        ft.DropdownOption(key=o["id"], text=f"{o['owner_code']} - {o['property_name']} ({o['full_name']})")
        for o in owners
    ]
    owner_dd = ft.Dropdown(
        label=t("select_owner", lang),
        options=owner_opts,
        value=owners[0]["id"] if owners else None,
        expand=True,
    )
    name_f = text_field(t("full_name", lang) + " *")
    phone_f = int_field(t("mobile", lang) + " *", max_length=10)
    pin_f = int_field(t("pin", lang) + " *", max_length=4, password=True)
    busy = ft.ProgressBar(visible=False)
    submit_btn = ft.FilledButton(content=t("save_submit", lang), bgcolor=GREEN, color="#FFFFFF")
    body = scroll_col([])

    validator = FormValidator(
        state,
        body,
        submit_btn,
        GREEN,
        lambda: [
            FieldRule("rt_owner", owner_dd, lambda: bool(owner_dd.value), "Select a Property Owner.", "मकान मालिक चुनें।"),
            FieldRule("rt_name", name_f, lambda: bool((name_f.value or "").strip()), "Enter your full name.", "अपना पूरा नाम लिखें।"),
            FieldRule("rt_phone", phone_f, lambda: len(normalize_phone(phone_f.value or "")) == 10, "Enter 10-digit mobile number.", "10 अंकों का मोबाइल नंबर डालें।"),
            FieldRule("rt_pin", pin_f, lambda: len((pin_f.value or "").strip()) == 4, "Enter 4-digit PIN.", "4 अंकों का पिन डालें।"),
        ],
    )
    validator.bind(owner_dd, name_f, phone_f, pin_f)
    validator.refresh(update_page=False)

    async def submit(e: ft.ControlEvent) -> None:
        if not await validator.validate_and_scroll():
            return
        p = normalize_phone(phone_f.value or "")
        pin = (pin_f.value or "").strip()
        busy.visible = True
        state.page.update()
        try:
            res = await state.api.invoke(
                "auth-pin",
                {
                    "action": "register_tenant",
                    "owner_id": owner_dd.value,
                    "full_name": (name_f.value or "").strip(),
                    "phone": p,
                    "pin": pin,
                    "preferred_language": lang,
                },
            )
            await save_session(state, res["session"], "tenant")
            show_snack(state, "Registered! Complete your details.")
            if state.render_fn:
                await state.render_fn()
        except Exception as exc:
            busy.visible = False
            state.page.update()
            show_api_error(state, exc)

    submit_btn.on_click = submit
    form_card = card(
        [
            ft.Text(t("register_tenant", lang), size=18, weight=ft.FontWeight.BOLD, color=NAVY),
            owner_dd,
            name_f,
            phone_f,
            pin_f,
            busy,
            wrap_row(
                [
                    submit_btn,
                    ft.OutlinedButton(content="Back", on_click=lambda _: state.page.run_task(go_login)),
                ]
            ),
        ]
    )
    body.controls = [form_card]
    appbar = make_appbar(state, t("register_tenant", lang), show_logout=False, back_cb=go_login)
    mount_screen(state, appbar, body)


async def render_register_owner_screen(state: AppState, go_login: Callable[[], Awaitable[None]]) -> None:
    lang = state.lang
    name_f = text_field(t("full_name", lang) + " *")
    prop_f = text_field(t("property_name", lang) + " *")
    addr_f = text_field(t("property_addr", lang), multiline=True)
    phone_f = int_field(t("mobile", lang) + " *", max_length=10)
    pin_f = int_field(t("pin", lang) + " *", max_length=4, password=True)
    busy = ft.ProgressBar(visible=False)
    submit_btn = ft.FilledButton(content=t("save_submit", lang), bgcolor=BLUE, color="#FFFFFF")
    body = scroll_col([])

    validator = FormValidator(
        state,
        body,
        submit_btn,
        BLUE,
        lambda: [
            FieldRule("ro_name", name_f, lambda: bool((name_f.value or "").strip()), "Enter your full name.", "अपना पूरा नाम लिखें।"),
            FieldRule("ro_prop", prop_f, lambda: bool((prop_f.value or "").strip()), "Enter building/property name.", "घर / बिल्डिंग का नाम लिखें।"),
            FieldRule("ro_phone", phone_f, lambda: len(normalize_phone(phone_f.value or "")) == 10, "Enter 10-digit mobile number.", "10 अंकों का मोबाइल नंबर डालें।"),
            FieldRule("ro_pin", pin_f, lambda: len((pin_f.value or "").strip()) == 4, "Enter 4-digit PIN.", "4 अंकों का पिन डालें।"),
        ],
    )
    validator.bind(name_f, prop_f, phone_f, pin_f)
    validator.refresh(update_page=False)

    async def submit(e: ft.ControlEvent) -> None:
        if not await validator.validate_and_scroll():
            return
        p = normalize_phone(phone_f.value or "")
        pin = (pin_f.value or "").strip()
        busy.visible = True
        state.page.update()
        try:
            res = await state.api.invoke(
                "auth-pin",
                {
                    "action": "register_owner",
                    "full_name": (name_f.value or "").strip(),
                    "property_name": (prop_f.value or "").strip(),
                    "property_address": (addr_f.value or "").strip(),
                    "phone": p,
                    "pin": pin,
                    "preferred_language": lang,
                },
            )
            await save_session(state, res["session"], "owner")
            show_snack(state, "Owner registration submitted for Admin approval.")
            if state.render_fn:
                await state.render_fn()
        except Exception as exc:
            busy.visible = False
            state.page.update()
            show_api_error(state, exc)

    submit_btn.on_click = submit
    form_card = card(
        [
            ft.Text(t("register_owner", lang), size=18, weight=ft.FontWeight.BOLD, color=NAVY),
            name_f,
            prop_f,
            addr_f,
            phone_f,
            pin_f,
            busy,
            wrap_row(
                [
                    submit_btn,
                    ft.OutlinedButton(content="Back", on_click=lambda _: state.page.run_task(go_login)),
                ]
            ),
        ]
    )
    body.controls = [form_card]
    appbar = make_appbar(state, t("register_owner", lang), show_logout=False, back_cb=go_login)
    mount_screen(state, appbar, body)
