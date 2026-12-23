"""Authentication screens: Google Sign-In, Email+Password, Mobile+PIN (old users), Email Gate & Lockouts."""

import asyncio
from typing import Any, Awaitable, Callable, Dict, List, Optional
import uuid
import flet as ft

from i18n_app import t
from supabase_api import ApiError, load_web_url
from ui_helpers import (
    BLUE,
    GREEN,
    INACTIVE_BTN_BG,
    MUTED,
    NAVY,
    RED,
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
    show_privacy_dialog,
    show_snack,
    text_field,
    wrap_row,
)
from validators import PRIVACY_NOTICE_VERSION, normalize_phone


def _is_valid_email(val: str) -> bool:
    s = val.strip().lower()
    return "@" in s and "." in s.split("@")[-1]


async def _fetch_public_owners(state: AppState) -> List[Dict[str, Any]]:
    """Fetch approved, active owners via auth-pin check_bootstrap (anon-safe)."""
    try:
        boot = await state.api.invoke("auth-pin", {"action": "check_bootstrap"})
        rows = boot.get("owners") or []
        if isinstance(rows, list):
            return [r for r in rows if isinstance(r, dict) and r.get("owner_code")]
    except Exception:
        pass
    return []


def _owner_option_text(o: Dict[str, Any]) -> str:
    code = str(o.get("owner_code") or "").strip()
    prop = str(o.get("property_name") or "").strip()
    name = str(o.get("full_name") or "").strip()
    if prop and name:
        return f"{code} — {prop} ({name})"
    return f"{code} — {prop or name}".strip(" —")


async def _build_owner_picker(
    state: AppState,
    lang: str,
    on_updated: Optional[Callable[[], Any]] = None,
) -> tuple[ft.Dropdown, ft.Row, ft.Text]:
    """Build an anon-safe Owner ID dropdown with live selected-owner info and reload button."""
    owners = await _fetch_public_owners(state)
    owners_by_code: Dict[str, Dict[str, Any]] = {str(o["owner_code"]): o for o in owners}

    owner_dd = ft.Dropdown(
        label=t("select_owner", lang),
        hint_text="Tap to choose Owner ID" if lang == "en" else "मकान मालिक चुनने के लिए टैप करें",
        options=[ft.DropdownOption(key=str(o["owner_code"]), text=_owner_option_text(o)) for o in owners],
        value=str(owners[0]["owner_code"]) if owners else None,
        expanded_insets=ft.Padding.zero,
        menu_height=280,
        enable_search=False,
        editable=False,
        expand=True,
    )
    owner_info_txt = ft.Text(size=12, color=BLUE if owners else RED)

    def sync_info() -> None:
        sel = owners_by_code.get(str(owner_dd.value or ""))
        if sel:
            owner_info_txt.value = (
                f"चयनित मकान मालिक: {_owner_option_text(sel)}"
                if lang == "hi"
                else f"Selected Owner: {_owner_option_text(sel)}"
            )
            owner_info_txt.color = BLUE
        elif owners:
            owner_info_txt.value = (
                "कृपया सूची से मकान मालिक चुनें।"
                if lang == "hi"
                else "Tap the box above to select your Property Owner."
            )
            owner_info_txt.color = MUTED
        else:
            owner_info_txt.value = (
                "मकान मालिक सूची लोड नहीं हो सकी। रीलोड दबाएं।"
                if lang == "hi"
                else "Could not load owners list. Tap reload beside the box."
            )
            owner_info_txt.color = RED

    sync_info()

    async def reload_owners(_e: ft.ControlEvent) -> None:
        fresh = await _fetch_public_owners(state)
        owners.clear()
        owners.extend(fresh)
        owners_by_code.clear()
        for o in owners:
            owners_by_code[str(o["owner_code"])] = o
        owner_dd.options = [
            ft.DropdownOption(key=str(o["owner_code"]), text=_owner_option_text(o))
            for o in owners
        ]
        if owners and (not owner_dd.value or owner_dd.value not in owners_by_code):
            owner_dd.value = str(owners[0]["owner_code"])
        sync_info()
        if on_updated:
            on_updated()
        else:
            state.page.update()
        if not owners:
            show_snack(state, "Could not load approved owners. Check internet connection.", is_error=True)

    owner_dd.on_select = lambda _e: (sync_info(), state.page.update())
    owner_row = ft.Row(
        spacing=6,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
        controls=[
            owner_dd,
            ft.IconButton(
                icon=ft.Icons.REFRESH,
                tooltip="Reload owners",
                icon_color=NAVY,
                on_click=lambda e: state.page.run_task(reload_owners, e),
            ),
        ],
    )
    return owner_dd, owner_row, owner_info_txt


def _fmt_lock(secs: int) -> str:
    h = secs // 3600
    m = (secs % 3600) // 60
    s = secs % 60
    if h > 0:
        return f"{h:02d}h {m:02d}m {s:02d}s"
    if m > 0:
        return f"{m:02d}m {s:02d}s"
    return f"{s:02d}s"


async def _start_google_oauth_flow(
    state: AppState,
    on_success_payload: Callable[[Dict[str, Any]], Awaitable[None]],
    link_old: bool = False,
    mode: str = "login",
) -> None:
    hid = uuid.uuid4().hex
    q_mode = "&mode=admin_setup" if mode == "admin_setup" else ("&mode=link_old" if link_old else "")
    url = f"{load_web_url()}/auth/google?client=android&handoff={hid}{q_mode}"
    try:
        await state.url_launcher.launch_url(url)
    except Exception as exc:
        show_snack(state, f"Could not open browser: {exc}", is_error=True)
        return

    cancelled = {"flag": False}
    status_txt = ft.Text(
        "Complete Google Sign-In in your browser, then return here..."
        if state.lang == "en"
        else "ब्राउज़र में Google साइन-इन पूरा करें और वापस ऐप में आएँ...",
        size=14,
    )

    def cancel(_e: ft.ControlEvent) -> None:
        cancelled["flag"] = True
        state.page.pop_dialog()

    dlg = ft.AlertDialog(
        modal=True,
        title=ft.Text(t("continue_google", state.lang), weight=ft.FontWeight.BOLD),
        content=ft.Column(controls=[status_txt, ft.ProgressBar()], tight=True, spacing=12),
        actions=[ft.OutlinedButton(content="Cancel", on_click=cancel)],
    )
    state.page.show_dialog(dlg)

    async def poll_loop() -> None:
        for _ in range(90):
            if cancelled["flag"]:
                return
            await asyncio.sleep(2.0)
            if cancelled["flag"]:
                return
            try:
                res = await state.api.invoke("auth-pin", {"action": "oauth_handoff_pop", "handoff_id": hid})
                if res.get("ready") and res.get("payload"):
                    cancelled["flag"] = True
                    try:
                        state.page.pop_dialog()
                    except Exception:
                        pass
                    await on_success_payload(res["payload"])
                    return
            except Exception:
                pass
        if not cancelled["flag"]:
            status_txt.value = "Timed out waiting for browser. Please try again."
            state.page.update()

    state.page.run_task(poll_loop)


async def open_hidden_admin_dialog(state: AppState) -> None:
    admin_exists = True
    try:
        res = await state.api.invoke("auth-pin", {"action": "check_admin_bootstrap"})
        admin_exists = bool(res.get("admin_exists", True))
    except Exception:
        pass

    name_f = text_field("Admin Name" if state.lang == "en" else "एडमिन नाम")
    phone_f = int_field(t("mobile", state.lang), max_length=10)
    ident_f = text_field(t("email_addr", state.lang))
    cred_f = text_field("Password (min 8 chars)" if (not admin_exists and state.lang == "en") else ("पासवर्ड (कम से कम 8 अक्षर)" if not admin_exists else ("Password" if state.lang == "en" else "पासवर्ड")), password=True)
    status_txt = ft.Text("", size=12, color=MUTED)
    enter_btn = ft.FilledButton(content="Enter", bgcolor=NAVY, color="#FFFFFF")
    closed = {"flag": False}

    async def run_lock_countdown(rem: int, req_admin: bool) -> None:
        if req_admin:
            enter_btn.disabled = True
            status_txt.value = "Locked for 24h — contact system admin."
            status_txt.color = RED
            state.page.update()
            return
        left = rem
        enter_btn.disabled = True
        while left > 0 and not closed["flag"]:
            status_txt.value = f"Locked: wait {_fmt_lock(left)}"
            status_txt.color = RED
            state.page.update()
            await asyncio.sleep(1.0)
            left -= 1
        if not closed["flag"]:
            enter_btn.disabled = False
            status_txt.value = "Timer finished — try again."
            status_txt.color = GREEN
            state.page.update()

    fields: List[ft.Control] = []
    if not admin_exists:
        async def setup_admin_google(_e: ft.ControlEvent) -> None:
            async def on_admin_google(payload: Dict[str, Any]) -> None:
                sess = payload.get("session") or {}
                tok = str(sess.get("access_token") or "")
                if not tok:
                    show_snack(state, "Google Sign-In did not return a session.", is_error=True)
                    return
                if payload.get("status") == "authenticated" and payload.get("role") == "admin":
                    await save_session(state, sess, "admin", email=str(payload.get("email") or ""), email_verified=True)
                    if state.render_fn:
                        await state.render_fn()
                    return
                g_name = text_field("Admin Name *", value=str(payload.get("full_name") or ""))
                g_phone = int_field(t("mobile", state.lang) + " *", max_length=10)
                g_err = ft.Text("", size=12, color=RED)

                async def save_g_admin(_ev: ft.ControlEvent) -> None:
                    p = normalize_phone(g_phone.value or "")
                    if not (g_name.value or "").strip() or len(p) != 10:
                        g_err.value = "Enter Admin Name and 10-digit mobile."
                        state.page.update()
                        return
                    try:
                        out = await state.api.invoke(
                            "auth-pin",
                            {
                                "action": "register_admin_oauth",
                                "access_token": tok,
                                "full_name": (g_name.value or "").strip(),
                                "phone": p,
                                "preferred_language": state.lang,
                            },
                        )
                        state.page.pop_dialog()
                        await save_session(state, out.get("session") or sess, "admin", email=str(out.get("email") or payload.get("email") or ""), email_verified=True)
                        if state.render_fn:
                            await state.render_fn()
                    except Exception as ex:
                        g_err.value = str(ex)
                        state.page.update()

                state.page.show_dialog(
                    ft.AlertDialog(
                        modal=True,
                        title=ft.Text("Complete Admin Google Setup", weight=ft.FontWeight.BOLD),
                        content=ft.Column(controls=[g_name, g_phone, g_err], tight=True, spacing=8),
                        actions=[ft.OutlinedButton(content="Cancel", on_click=lambda _: state.page.pop_dialog()), ft.FilledButton(content="Save Admin", bgcolor=NAVY, color="#FFFFFF", on_click=save_g_admin)],
                    )
                )

            closed["flag"] = True
            state.page.pop_dialog()
            await _start_google_oauth_flow(state, on_admin_google, mode="admin_setup")

        fields.append(ft.Text("First-time Admin setup (Google or Email + Password)", size=13, color=MUTED))
        fields.append(ft.OutlinedButton(content=t("continue_google", state.lang), on_click=lambda e: state.page.run_task(setup_admin_google, e)))
        fields.append(ft.Text("— OR —", size=11, color=MUTED))
        fields.extend([name_f, phone_f])
    fields.extend([ident_f, cred_f, status_txt])

    async def submit_admin(_e: ft.ControlEvent) -> None:
        ident = (ident_f.value or "").strip()
        cred = (cred_f.value or "").strip()
        if not ident or not cred:
            status_txt.value = "Enter credentials."
            status_txt.color = RED
            state.page.update()
            return
        try:
            if admin_exists:
                out = await state.api.invoke(
                    "auth-pin",
                    {"action": "login", "identifier": ident, "credential": cred, "expected_role": "admin"},
                )
                if out.get("role") != "admin":
                    status_txt.value = "Invalid login credentials."
                    status_txt.color = RED
                    state.page.update()
                    return
            else:
                p = normalize_phone(phone_f.value or "")
                em = ident.lower()
                if not (name_f.value or "").strip() or len(p) != 10 or not _is_valid_email(em) or len(cred) < 8:
                    status_txt.value = "Enter Admin Name, 10-digit mobile, Email ID, and Password (min 8 chars)."
                    status_txt.color = RED
                    state.page.update()
                    return
                out = await state.api.invoke(
                    "auth-pin",
                    {
                        "action": "register_admin",
                        "full_name": (name_f.value or "").strip(),
                        "phone": p,
                        "email": em,
                        "password": cred,
                        "preferred_language": state.lang,
                    },
                )
            closed["flag"] = True
            state.page.pop_dialog()
            await save_session(
                state,
                out["session"],
                "admin",
                email=str(out.get("email") or ""),
                email_verified=bool(out.get("email_verified", not admin_exists)),
            )
            if state.render_fn:
                await state.render_fn()
        except Exception as exc:
            if isinstance(exc, ApiError) and (exc.payload.get("remaining_seconds") or exc.payload.get("requires_admin_unlock")):
                state.page.run_task(
                    run_lock_countdown,
                    int(exc.payload.get("remaining_seconds") or 0),
                    bool(exc.payload.get("requires_admin_unlock")),
                )
                return
            status_txt.value = exc.hi if (isinstance(exc, ApiError) and state.lang == "hi") else str(exc)
            status_txt.color = RED
            state.page.update()

    enter_btn.on_click = submit_admin

    def close_dlg(_e: ft.ControlEvent) -> None:
        closed["flag"] = True
        state.page.pop_dialog()

    dlg = ft.AlertDialog(
        modal=True,
        title=ft.Text("Admin Console", weight=ft.FontWeight.BOLD),
        content=ft.Column(controls=fields, tight=True, spacing=8),
        actions=[
            ft.OutlinedButton(content="Cancel", on_click=close_dlg),
            enter_btn,
        ],
    )
    state.page.show_dialog(dlg)


async def render_login_screen(
    state: AppState,
    go_register_tenant: Callable[[], Awaitable[None]],
    go_register_owner: Callable[[], Awaitable[None]],
    open_verify_email: Optional[Callable[[str], Awaitable[None]]] = None,
    open_complete_google: Optional[Callable[[Dict[str, Any]], Awaitable[None]]] = None,
) -> None:
    lang = state.lang
    ident_f = text_field(t("email_or_mobile", lang))
    cred_f = text_field(t("password_or_pin", lang), password=True)
    busy_bar = ft.ProgressBar(visible=False)
    lock_txt = ft.Text("", size=13, weight=ft.FontWeight.BOLD, color=RED)
    lock_box = ft.Container(
        visible=False,
        padding=10,
        border_radius=10,
        bgcolor="#FCE8E6",
        border=ft.border.all(1, "#F4B8B5"),
        content=ft.Column([lock_txt, ft.Text(t("lockout_recovery_help", lang), size=12, color=NAVY)], tight=True, spacing=4),
    )
    login_btn = ft.FilledButton(content=t("login", lang), bgcolor=BLUE, color="#FFFFFF", expand=True)
    google_btn = ft.OutlinedButton(
        content=ft.Row(
            alignment=ft.MainAxisAlignment.CENTER,
            controls=[ft.Icon(ft.Icons.ACCOUNT_CIRCLE, color=NAVY), ft.Text(t("continue_google", lang), weight=ft.FontWeight.BOLD, color=NAVY)],
        ),
        expand=True,
    )
    body = scroll_col([])
    screen_active = {"flag": True}

    def _valid_ident() -> bool:
        return _is_valid_email(ident_f.value or "")

    validator = FormValidator(
        state,
        body,
        login_btn,
        BLUE,
        lambda: [
            FieldRule("login_ident", ident_f, _valid_ident, "Enter a valid Email ID.", "सही ईमेल पता डालें।"),
            FieldRule("login_cred", cred_f, lambda: bool((cred_f.value or "").strip()), "Enter your Password.", "पासवर्ड डालें।"),
        ],
    )
    validator.bind(ident_f, cred_f)
    validator.refresh(update_page=False)

    async def start_lock_timer(rem: int, req_admin: bool, base_msg: str) -> None:
        lock_box.visible = True
        if req_admin:
            login_btn.disabled = True
            login_btn.bgcolor = INACTIVE_BTN_BG
            lock_txt.value = base_msg
            state.page.update()
            return
        left = rem
        login_btn.disabled = True
        login_btn.bgcolor = INACTIVE_BTN_BG
        while left > 0 and screen_active["flag"]:
            prefix = "प्रतीक्षा समय: " if lang == "hi" else "Locked — Wait: "
            lock_txt.value = f"{prefix}{_fmt_lock(left)}"
            state.page.update()
            await asyncio.sleep(1.0)
            left -= 1
        if screen_active["flag"]:
            lock_box.visible = False
            login_btn.disabled = False
            validator.refresh(update_page=True)

    async def handle_google_payload(payload: Dict[str, Any]) -> None:
        screen_active["flag"] = False
        if payload.get("status") == "needs_registration":
            if open_complete_google:
                await open_complete_google(payload)
            return
        sess = payload.get("session")
        if sess:
            await save_session(
                state,
                sess,
                str(payload.get("role") or "tenant"),
                email=str(payload.get("email") or ""),
                email_verified=True,
            )
            if state.render_fn:
                await state.render_fn()

    google_btn.on_click = lambda _: state.page.run_task(_start_google_oauth_flow, state, handle_google_payload)

    async def do_login(_e: ft.ControlEvent) -> None:
        if not await validator.validate_and_scroll():
            return
        ident = (ident_f.value or "").strip()
        cred = (cred_f.value or "").strip()
        busy_bar.visible = True
        state.page.update()
        try:
            res = await state.api.invoke("auth-pin", {"action": "login", "identifier": ident, "credential": cred})
            role = res.get("role", "tenant")
            if role == "admin":
                show_snack(state, "Invalid credentials.", is_error=True)
                busy_bar.visible = False
                state.page.update()
                return
            screen_active["flag"] = False
            await save_session(
                state,
                res["session"],
                role,
                email=str(res.get("email") or ""),
                email_verified=bool(res.get("email_verified")),
            )
            if state.render_fn:
                await state.render_fn()
        except Exception as exc:
            busy_bar.visible = False
            if isinstance(exc, ApiError):
                pl = exc.payload or {}
                if pl.get("email_verification_pending") and open_verify_email:
                    screen_active["flag"] = False
                    show_snack(state, exc.hi if lang == "hi" else exc.en, is_error=False)
                    await open_verify_email(str(pl.get("email") or ident))
                    return
                rem = int(pl.get("remaining_seconds") or 0)
                req_adm = bool(pl.get("requires_admin_unlock"))
                if rem > 0 or req_adm:
                    show_api_error(state, exc)
                    state.page.run_task(start_lock_timer, rem, req_adm, exc.hi if lang == "hi" else exc.en)
                    return
            state.page.update()
            show_api_error(state, exc)

    login_btn.on_click = do_login

    async def open_forgot_password(_e: ft.ControlEvent) -> None:
        fp_email = text_field(t("email_addr", lang) + " *", value=(ident_f.value or "").strip(), keyboard_type=ft.KeyboardType.EMAIL)
        fp_err = ft.Text("", size=12, color=RED)

        async def send_reset(_ev: ft.ControlEvent) -> None:
            em = (fp_email.value or "").strip().lower()
            if not _is_valid_email(em):
                fp_err.value = "Enter a valid Email ID." if lang == "en" else "सही ईमेल पता डालें।"
                state.page.update()
                return
            try:
                res = await state.api.invoke(
                    "auth-pin",
                    {"action": "request_password_reset", "email": em, "redirect_to": f"{load_web_url()}/auth/callback"},
                )
                state.page.pop_dialog()
                show_snack(state, res.get("message_hi" if lang == "hi" else "message", "Reset link sent if account exists."))
            except Exception as exc:
                fp_err.value = str(exc)
                state.page.update()

        state.page.show_dialog(
            ft.AlertDialog(
                modal=True,
                title=ft.Text(t("forgot_password", lang), weight=ft.FontWeight.BOLD),
                content=ft.Column(controls=[fp_email, fp_err], tight=True, spacing=8),
                actions=[
                    ft.OutlinedButton(content="Cancel", on_click=lambda _: state.page.pop_dialog()),
                    ft.FilledButton(content="Send Reset Link", bgcolor=BLUE, color="#FFFFFF", on_click=lambda ev: state.page.run_task(send_reset, ev)),
                ],
            )
        )

    async def on_long_press_logo(_e: ft.ControlEvent) -> None:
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
            google_btn,
            ft.Row(alignment=ft.MainAxisAlignment.CENTER, controls=[ft.Text("— OR —", size=12, color=MUTED)]),
            lock_box,
            ident_f,
            cred_f,
            busy_bar,
            login_btn,
            ft.Row(
                alignment=ft.MainAxisAlignment.END,
                controls=[
                    ft.TextButton(
                        content=ft.Text(t("forgot_password", lang), size=12, color=BLUE),
                        on_click=lambda ev: state.page.run_task(open_forgot_password, ev),
                    )
                ],
            ),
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
            ft.Row(
                alignment=ft.MainAxisAlignment.CENTER,
                controls=[
                    ft.TextButton(
                        content=ft.Text(t("privacy_policy", lang), size=11, color=BLUE),
                        on_click=lambda _: show_privacy_dialog(state),
                    )
                ],
            ),
        ]
    )

    body.controls = [hero, login_card]
    appbar = make_appbar(state, t("app_name", lang), show_logout=False, on_title_long_press=on_long_press_logo)
    mount_screen(state, appbar, body)


async def render_register_tenant_screen(
    state: AppState,
    go_login: Callable[[], Awaitable[None]],
    open_verify_email: Optional[Callable[[str], Awaitable[None]]] = None,
    open_complete_google: Optional[Callable[[Dict[str, Any]], Awaitable[None]]] = None,
) -> None:
    lang = state.lang
    validator_holder: Dict[str, Optional[FormValidator]] = {"v": None}
    owner_dd, owner_row, owner_info_txt = await _build_owner_picker(
        state,
        lang,
        on_updated=lambda: validator_holder["v"].refresh(update_page=True) if validator_holder["v"] else state.page.update(),
    )
    name_f = text_field(t("full_name", lang) + " *")
    phone_f = int_field(t("mobile", lang) + " *", max_length=10)
    email_f = text_field(t("email_addr", lang) + " *")
    pwd_f = text_field(t("password_min6", lang) + " *", password=True)
    consent_cb = ft.Checkbox(label=t("privacy_consent_label", lang), value=False)
    busy = ft.ProgressBar(visible=False)
    submit_btn = ft.FilledButton(content=t("save_submit", lang), bgcolor=GREEN, color="#FFFFFF")
    body = scroll_col([])

    async def handle_google_payload(payload: Dict[str, Any]) -> None:
        if payload.get("status") == "needs_registration" and open_complete_google:
            await open_complete_google(payload)
            return
        sess = payload.get("session")
        if sess:
            await save_session(state, sess, str(payload.get("role") or "tenant"), email=str(payload.get("email") or ""), email_verified=True)
            if state.render_fn:
                await state.render_fn()

    google_btn = ft.OutlinedButton(
        content=ft.Row(
            alignment=ft.MainAxisAlignment.CENTER,
            controls=[ft.Icon(ft.Icons.ACCOUNT_CIRCLE, color=NAVY), ft.Text(t("continue_google", lang), weight=ft.FontWeight.BOLD, color=NAVY)],
        ),
        expand=True,
        on_click=lambda _: state.page.run_task(_start_google_oauth_flow, state, handle_google_payload),
    )

    validator = FormValidator(
        state,
        body,
        submit_btn,
        GREEN,
        lambda: [
            FieldRule("rt_owner", owner_dd, lambda: bool(owner_dd.value), "Select a Property Owner.", "मकान मालिक चुनें।"),
            FieldRule("rt_name", name_f, lambda: bool((name_f.value or "").strip()), "Enter your full name.", "अपना पूरा नाम लिखें।"),
            FieldRule("rt_phone", phone_f, lambda: len(normalize_phone(phone_f.value or "")) == 10, "Enter 10-digit mobile number.", "10 अंकों का मोबाइल नंबर डालें।"),
            FieldRule("rt_email", email_f, lambda: _is_valid_email(email_f.value or ""), "Enter a valid Email ID.", "सही ईमेल पता डालें।"),
            FieldRule("rt_pwd", pwd_f, lambda: len((pwd_f.value or "")) >= 8, "Password must be at least 8 characters.", "पासवर्ड कम से कम 8 अक्षरों का हो।"),
            FieldRule("rt_consent", consent_cb, lambda: bool(consent_cb.value), "Accept Privacy & Data Consent notice.", "गोपनीयता सहमति स्वीकार करें।"),
        ],
    )
    validator_holder["v"] = validator
    validator.bind(owner_dd, name_f, phone_f, email_f, pwd_f, consent_cb)
    validator.refresh(update_page=False)

    async def submit(_e: ft.ControlEvent) -> None:
        if not await validator.validate_and_scroll():
            return
        em = (email_f.value or "").strip().lower()
        busy.visible = True
        state.page.update()
        try:
            res = await state.api.invoke(
                "auth-pin",
                {
                    "action": "register_email_tenant",
                    "owner_code": str(owner_dd.value or ""),
                    "full_name": (name_f.value or "").strip(),
                    "phone": normalize_phone(phone_f.value or ""),
                    "email": em,
                    "password": pwd_f.value or "",
                    "redirect_to": f"{load_web_url()}/auth/callback",
                    "consent_accepted": True,
                    "privacy_notice_version": PRIVACY_NOTICE_VERSION,
                },
            )
            show_snack(state, res.get("message_hi" if lang == "hi" else "message", "Verification link sent!"))
            state.extra["pending_pwd"] = pwd_f.value or ""
            if open_verify_email:
                await open_verify_email(res.get("email") or em)
            else:
                await go_login()
        except Exception as exc:
            busy.visible = False
            state.page.update()
            show_api_error(state, exc)

    submit_btn.on_click = submit
    form_card = card(
        [
            ft.Text(t("register_tenant", lang), size=18, weight=ft.FontWeight.BOLD, color=NAVY),
            google_btn,
            ft.Row(alignment=ft.MainAxisAlignment.CENTER, controls=[ft.Text("— OR —", size=12, color=MUTED)]),
            owner_row,
            owner_info_txt,
            name_f,
            phone_f,
            email_f,
            pwd_f,
            consent_cb,
            ft.TextButton(content=ft.Text(t("privacy_policy", lang), size=12, color=BLUE), on_click=lambda _: show_privacy_dialog(state)),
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


async def render_register_owner_screen(
    state: AppState,
    go_login: Callable[[], Awaitable[None]],
    open_verify_email: Optional[Callable[[str], Awaitable[None]]] = None,
    open_complete_google: Optional[Callable[[Dict[str, Any]], Awaitable[None]]] = None,
) -> None:
    lang = state.lang
    name_f = text_field(t("full_name", lang) + " *")
    prop_f = text_field(t("property_name", lang) + " *")
    addr_f = text_field(t("property_addr", lang), multiline=True)
    phone_f = int_field(t("mobile", lang) + " *", max_length=10)
    email_f = text_field(t("email_addr", lang) + " *")
    pwd_f = text_field(t("password_min6", lang) + " *", password=True)
    consent_cb = ft.Checkbox(label=t("privacy_consent_label", lang), value=False)
    busy = ft.ProgressBar(visible=False)
    submit_btn = ft.FilledButton(content=t("save_submit", lang), bgcolor=BLUE, color="#FFFFFF")
    body = scroll_col([])

    async def handle_google_payload(payload: Dict[str, Any]) -> None:
        if payload.get("status") == "needs_registration" and open_complete_google:
            await open_complete_google(payload)
            return
        sess = payload.get("session")
        if sess:
            await save_session(state, sess, str(payload.get("role") or "owner"), email=str(payload.get("email") or ""), email_verified=True)
            if state.render_fn:
                await state.render_fn()

    google_btn = ft.OutlinedButton(
        content=ft.Row(
            alignment=ft.MainAxisAlignment.CENTER,
            controls=[ft.Icon(ft.Icons.ACCOUNT_CIRCLE, color=NAVY), ft.Text(t("continue_google", lang), weight=ft.FontWeight.BOLD, color=NAVY)],
        ),
        expand=True,
        on_click=lambda _: state.page.run_task(_start_google_oauth_flow, state, handle_google_payload),
    )

    validator = FormValidator(
        state,
        body,
        submit_btn,
        BLUE,
        lambda: [
            FieldRule("ro_name", name_f, lambda: bool((name_f.value or "").strip()), "Enter your full name.", "अपना पूरा नाम लिखें।"),
            FieldRule("ro_prop", prop_f, lambda: bool((prop_f.value or "").strip()), "Enter building/property name.", "घर / बिल्डिंग का नाम लिखें।"),
            FieldRule("ro_phone", phone_f, lambda: len(normalize_phone(phone_f.value or "")) == 10, "Enter 10-digit mobile number.", "10 अंकों का मोबाइल नंबर डालें।"),
            FieldRule("ro_email", email_f, lambda: _is_valid_email(email_f.value or ""), "Enter a valid Email ID.", "सही ईमेल पता डालें।"),
            FieldRule("ro_pwd", pwd_f, lambda: len((pwd_f.value or "")) >= 8, "Password must be at least 8 characters.", "पासवर्ड कम से कम 8 अक्षरों का हो।"),
            FieldRule("ro_consent", consent_cb, lambda: bool(consent_cb.value), "Accept Privacy & Data Consent notice.", "गोपनीयता सहमति स्वीकार करें।"),
        ],
    )
    validator.bind(name_f, prop_f, phone_f, email_f, pwd_f, consent_cb)
    validator.refresh(update_page=False)

    async def submit(_e: ft.ControlEvent) -> None:
        if not await validator.validate_and_scroll():
            return
        em = (email_f.value or "").strip().lower()
        busy.visible = True
        state.page.update()
        try:
            res = await state.api.invoke(
                "auth-pin",
                {
                    "action": "register_email_owner",
                    "full_name": (name_f.value or "").strip(),
                    "property_name": (prop_f.value or "").strip(),
                    "property_address": (addr_f.value or "").strip(),
                    "phone": normalize_phone(phone_f.value or ""),
                    "email": em,
                    "password": pwd_f.value or "",
                    "preferred_language": lang,
                    "redirect_to": f"{load_web_url()}/auth/callback",
                    "consent_accepted": True,
                    "privacy_notice_version": PRIVACY_NOTICE_VERSION,
                },
            )
            show_snack(state, res.get("message_hi" if lang == "hi" else "message", "Verification link sent!"))
            state.extra["pending_pwd"] = pwd_f.value or ""
            if open_verify_email:
                await open_verify_email(res.get("email") or em)
            else:
                await go_login()
        except Exception as exc:
            busy.visible = False
            state.page.update()
            show_api_error(state, exc)

    submit_btn.on_click = submit
    form_card = card(
        [
            ft.Text(t("register_owner", lang), size=18, weight=ft.FontWeight.BOLD, color=NAVY),
            google_btn,
            ft.Row(alignment=ft.MainAxisAlignment.CENTER, controls=[ft.Text("— OR —", size=12, color=MUTED)]),
            name_f,
            prop_f,
            addr_f,
            phone_f,
            email_f,
            pwd_f,
            consent_cb,
            ft.TextButton(content=ft.Text(t("privacy_policy", lang), size=12, color=BLUE), on_click=lambda _: show_privacy_dialog(state)),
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


async def render_verify_email_screen(
    state: AppState,
    pending_email: str = "",
    go_login: Optional[Callable[[], Awaitable[None]]] = None,
) -> None:
    lang = state.lang
    is_old_user = bool(state.access_token and not state.email_verified)
    cur_email = {"val": (pending_email or state.email or "").strip().lower()}
    pending_pwd = str(state.extra.get("pending_pwd") or "")
    screen_active = {"flag": True}

    if is_old_user:
        try:
            st = await state.api.invoke("auth-pin", {"action": "check_email_status"}, state.access_token)
            if st.get("email_verified"):
                screen_active["flag"] = False
                await save_session(
                    state,
                    {"access_token": state.access_token, "refresh_token": state.refresh_token, "user": {"id": state.user_id, "email": st.get("email", "")}},
                    state.role,
                    email=str(st.get("email") or ""),
                    email_verified=True,
                )
                if state.render_fn:
                    await state.render_fn()
                return
            if st.get("email"):
                cur_email["val"] = str(st["email"]).strip().lower()
        except Exception:
            pass

    email_f = text_field(t("email_addr", lang) + " *", value=cur_email["val"], keyboard_type=ft.KeyboardType.EMAIL)
    new_pwd_f = text_field("New Password (optional, min 8)" if lang == "en" else "नया पासवर्ड (वैकल्पिक, कम से कम 8)", password=True)
    busy = ft.ProgressBar(visible=False)
    info_txt = ft.Text(
        ("Verification link sent to " + cur_email["val"] + ". Open your inbox and click the link — the app will log you in.")
        if cur_email["val"]
        else "",
        size=13,
        weight=ft.FontWeight.BOLD,
        color=BLUE,
    )

    async def link_google(_e: ft.ControlEvent) -> None:
        async def on_g(payload: Dict[str, Any]) -> None:
            g_sess = payload.get("session") or {}
            g_tok = g_sess.get("access_token")
            if not g_tok:
                show_snack(state, "Google linking failed.", is_error=True)
                return
            try:
                res = await state.api.invoke(
                    "auth-pin",
                    {"action": "oauth_link_old_user", "old_access_token": state.access_token, "google_access_token": g_tok},
                )
                screen_active["flag"] = False
                await save_session(
                    state,
                    res.get("session") or {"access_token": state.access_token, "refresh_token": state.refresh_token, "user": {"id": state.user_id}},
                    str(res.get("role") or state.role),
                    email=str(res.get("email") or ""),
                    email_verified=True,
                )
                show_snack(state, "Google email linked & verified!")
                if state.render_fn:
                    await state.render_fn()
            except Exception as exc:
                show_api_error(state, exc)

        await _start_google_oauth_flow(state, on_g)

    async def register_old_email(_e: ft.ControlEvent) -> None:
        em = (email_f.value or "").strip().lower()
        npwd = (new_pwd_f.value or "")
        if not _is_valid_email(em):
            show_snack(state, "Enter a valid Email Address.", is_error=True)
            return
        if npwd and len(npwd) < 8:
            show_snack(state, "New password must be at least 8 characters.", is_error=True)
            return
        busy.visible = True
        state.page.update()
        try:
            res = await state.api.invoke(
                "auth-pin",
                {
                    "action": "old_user_register_email",
                    "email": em,
                    "new_password": npwd,
                    "redirect_to": f"{load_web_url()}/auth/callback",
                },
                state.access_token,
            )
            cur_email["val"] = em
            state.email = em
            await state.prefs.set("ks_email", em)
            info_txt.value = f"Verification link sent to {em}. Click the link in your email — then tap Continue below."
            busy.visible = False
            show_snack(state, res.get("message_hi" if lang == "hi" else "message", "Verification link sent!"))
            state.page.update()
        except Exception as exc:
            busy.visible = False
            state.page.update()
            show_api_error(state, exc)

    async def _try_complete_verification(quiet: bool = False) -> bool:
        em = cur_email["val"]
        if not em:
            return False
        if is_old_user:
            try:
                st = await state.api.invoke("auth-pin", {"action": "check_email_status"}, state.access_token)
                if st.get("email_verified"):
                    screen_active["flag"] = False
                    await save_session(
                        state,
                        {"access_token": state.access_token, "refresh_token": state.refresh_token, "user": {"id": state.user_id, "email": st.get("email", "")}},
                        state.role,
                        email=str(st.get("email") or em),
                        email_verified=True,
                    )
                    show_snack(state, "Email verified!")
                    if state.render_fn:
                        await state.render_fn()
                    return True
            except Exception as exc:
                if not quiet:
                    show_api_error(state, exc)
                return False
            if not quiet:
                show_snack(state, "Not verified yet — please click the verification link in your inbox.", is_error=True)
            return False

        if pending_pwd:
            try:
                res = await state.api.invoke(
                    "auth-pin",
                    {"action": "login", "identifier": em, "credential": pending_pwd},
                )
                if res.get("email_verified"):
                    screen_active["flag"] = False
                    state.extra.pop("pending_pwd", None)
                    await save_session(
                        state,
                        res["session"],
                        str(res.get("role") or "tenant"),
                        email=str(res.get("email") or em),
                        email_verified=True,
                    )
                    show_snack(state, "Email verified & signed in!")
                    if state.render_fn:
                        await state.render_fn()
                    return True
            except Exception as exc:
                if not quiet:
                    show_api_error(state, exc)
                return False
        elif not quiet and go_login:
            screen_active["flag"] = False
            await go_login()
        return False

    async def resend_email(_e: ft.ControlEvent) -> None:
        em = cur_email["val"] or (email_f.value or "").strip().lower()
        if not _is_valid_email(em):
            show_snack(state, "Enter your email first.", is_error=True)
            return
        try:
            res = await state.api.invoke(
                "auth-pin",
                {"action": "resend_verification_email", "email": em, "redirect_to": f"{load_web_url()}/auth/callback"},
            )
            show_snack(state, res.get("message", "Verification link resent!"))
        except Exception as exc:
            show_api_error(state, exc)

    async def check_now(_e: ft.ControlEvent) -> None:
        await _try_complete_verification(quiet=False)

    async def poll_verification_loop() -> None:
        for _ in range(60):
            await asyncio.sleep(4.0)
            if not screen_active["flag"]:
                return
            if cur_email["val"] and (is_old_user or pending_pwd):
                done = await _try_complete_verification(quiet=True)
                if done:
                    return

    if cur_email["val"] and (is_old_user or pending_pwd):
        state.page.run_task(poll_verification_loop)

    controls: List[ft.Control] = [
        ft.Text(t("verify_email_title", lang), size=18, weight=ft.FontWeight.BOLD, color=NAVY),
        ft.Text(
            "Register and verify your email link (or link Google) to continue using KirayaSetu."
            if is_old_user
            else "Open your email inbox and click the verification link — we'll sign you in automatically.",
            size=13,
            color=MUTED,
        ),
    ]
    if is_old_user:
        controls.extend(
            [
                ft.OutlinedButton(
                    content=ft.Row(
                        alignment=ft.MainAxisAlignment.CENTER,
                        controls=[ft.Icon(ft.Icons.ACCOUNT_CIRCLE, color=NAVY), ft.Text("Verify with Google" if lang == "en" else "Google से सत्यापित करें", color=NAVY)],
                    ),
                    expand=True,
                    on_click=link_google,
                ),
                ft.Divider(height=8),
                email_f,
                new_pwd_f,
                ft.FilledButton(content="Send Verification Link" if lang == "en" else "सत्यापन लिंक भेजें", bgcolor=BLUE, color="#FFFFFF", on_click=register_old_email),
            ]
        )

    controls.extend(
        [
            info_txt,
            busy,
            wrap_row(
                [
                    ft.FilledButton(
                        content="I Clicked the Link — Log In" if lang == "en" else "लिंक खोल लिया — लॉग इन करें",
                        bgcolor=GREEN,
                        color="#FFFFFF",
                        on_click=check_now,
                    ),
                    ft.OutlinedButton(content="Resend Link" if lang == "en" else "दोबारा भेजें", on_click=resend_email),
                ]
            ),
        ]
    )
    if not is_old_user and go_login:
        controls.append(
            ft.OutlinedButton(
                content="Back to Login",
                on_click=lambda _: screen_active.update({"flag": False}) or state.page.run_task(go_login),
            )
        )

    body = scroll_col([card(controls)])
    appbar = make_appbar(state, t("verify_email_title", lang), show_logout=is_old_user)
    mount_screen(state, appbar, body)


async def render_complete_google_screen(
    state: AppState,
    payload: Dict[str, Any],
    go_login: Callable[[], Awaitable[None]],
) -> None:
    lang = state.lang
    sess = payload.get("session") or {}
    g_token = str(sess.get("access_token") or "")

    role_dd = ft.Dropdown(
        label="I am registering as",
        options=[
            ft.DropdownOption(key="tenant", text="Tenant"),
            ft.DropdownOption(key="owner", text="Property Owner"),
        ],
        value="tenant",
        expanded_insets=ft.Padding.zero,
        enable_search=False,
        editable=False,
        expand=True,
    )
    name_f = text_field(t("full_name", lang) + " *", value=str(payload.get("full_name") or ""))
    phone_f = int_field(t("mobile", lang) + " *", max_length=10)
    owner_dd, owner_row, owner_info_txt = await _build_owner_picker(state, lang)
    prop_f = text_field(t("property_name", lang) + " *", visible=False)
    addr_f = text_field(t("property_addr", lang), multiline=True, visible=False)
    busy = ft.ProgressBar(visible=False)

    def on_role_change(_e: ft.ControlEvent) -> None:
        is_owner = role_dd.value == "owner"
        owner_row.visible = not is_owner
        owner_info_txt.visible = not is_owner
        prop_f.visible = is_owner
        addr_f.visible = is_owner
        state.page.update()

    role_dd.on_select = on_role_change

    async def finish(_e: ft.ControlEvent) -> None:
        nm = (name_f.value or "").strip()
        ph = normalize_phone(phone_f.value or "")
        if not nm or len(ph) != 10:
            show_snack(state, "Enter full name and 10-digit mobile number.", is_error=True)
            return
        if role_dd.value == "owner" and not (prop_f.value or "").strip():
            show_snack(state, "Enter property name.", is_error=True)
            return
        busy.visible = True
        state.page.update()
        try:
            res = await state.api.invoke(
                "auth-pin",
                {
                    "action": "oauth_complete_registration",
                    "access_token": g_token,
                    "role_choice": role_dd.value,
                    "full_name": nm,
                    "phone": ph,
                    "owner_code": str(owner_dd.value or ""),
                    "property_name": (prop_f.value or "Rental Property").strip(),
                    "property_address": (addr_f.value or "").strip(),
                    "preferred_language": lang,
                },
            )
            await save_session(
                state,
                res.get("session") or sess,
                str(res.get("role") or role_dd.value),
                email=str(res.get("email") or payload.get("email") or ""),
                email_verified=True,
            )
            show_snack(state, "Google registration complete!")
            if state.render_fn:
                await state.render_fn()
        except Exception as exc:
            busy.visible = False
            state.page.update()
            show_api_error(state, exc)

    body = scroll_col(
        [
            card(
                [
                    ft.Text("Complete Google Registration", size=18, weight=ft.FontWeight.BOLD, color=NAVY),
                    ft.Text(f"Google Email: {payload.get('email', '')}", size=13, color=BLUE),
                    role_dd,
                    name_f,
                    phone_f,
                    owner_row,
                    owner_info_txt,
                    prop_f,
                    addr_f,
                    busy,
                    wrap_row(
                        [
                            ft.FilledButton(content="Complete Registration", bgcolor=BLUE, color="#FFFFFF", on_click=finish),
                            ft.OutlinedButton(content="Cancel", on_click=lambda _: state.page.run_task(go_login)),
                        ]
                    ),
                ]
            )
        ]
    )
    appbar = make_appbar(state, "Google Sign-In", show_logout=False, back_cb=go_login)
    mount_screen(state, appbar, body)
