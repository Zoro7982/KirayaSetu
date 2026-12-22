"""KirayaSetu (किरायासेतु) — Native Android App built with Flet."""

import time
import flet as ft
from flet_secure_storage import SecureStorage

from admin_views import render_admin_screen
from auth_views import (
    render_complete_google_screen,
    render_login_screen,
    render_register_owner_screen,
    render_register_tenant_screen,
    render_verify_email_screen,
)
from owner_views import render_owner_screen
from supabase_api import SupabaseApi
from tenant_views import render_tenant_screen
from ui_helpers import AppState, clear_session, show_snack


async def main(page: ft.Page) -> None:
    page.title = "KirayaSetu"
    page.theme_mode = ft.ThemeMode.LIGHT
    page.theme = ft.Theme(color_scheme_seed="#0F62FE", use_material3=True)
    page.padding = 0

    file_picker = ft.FilePicker()
    url_launcher = ft.UrlLauncher()
    prefs = ft.SharedPreferences()
    secure_storage = SecureStorage()
    page.services.extend([file_picker, url_launcher, prefs, secure_storage])

    api = SupabaseApi()
    state = AppState(
        page=page,
        api=api,
        file_picker=file_picker,
        url_launcher=url_launcher,
        prefs=prefs,
        secure_storage=secure_storage,
    )

    saved_lang = await prefs.get("ks_lang")
    if saved_lang in ("en", "hi"):
        state.lang = saved_lang

    saved_refresh = await secure_storage.get("ks_refresh_token")
    if not saved_refresh:
        legacy_refresh = await prefs.get("ks_refresh_token")
        if legacy_refresh:
            saved_refresh = legacy_refresh
            await prefs.remove("ks_refresh_token")
    saved_role = await prefs.get("ks_role")
    saved_email = await prefs.get("ks_email")
    saved_ev = await prefs.get("ks_email_verified")
    if saved_refresh and saved_role and api.is_configured():
        try:
            refreshed = await api.refresh_session(str(saved_refresh))
            if refreshed and refreshed.get("access_token"):
                state.access_token = refreshed["access_token"]
                state.refresh_token = refreshed.get("refresh_token", str(saved_refresh))
                state.role = str(saved_role)
                state.user_id = str((refreshed.get("user") or {}).get("id", ""))
                state.email = str(saved_email or "")
                state.email_verified = saved_ev == "1"
                try:
                    st = await api.invoke("auth-pin", {"action": "check_email_status"}, state.access_token)
                    state.email_verified = bool(st.get("email_verified"))
                    if st.get("email"):
                        state.email = str(st["email"])
                    await prefs.set("ks_email_verified", "1" if state.email_verified else "0")
                except Exception:
                    pass
                await secure_storage.set("ks_refresh_token", state.refresh_token)
            else:
                await clear_session(state)
        except Exception:
            await clear_session(state)

    auth_route: dict = {"mode": "login", "pending_email": "", "google_payload": None}

    async def render() -> None:
        if not api.is_configured():
            page.controls = [
                ft.SafeArea(
                    expand=True,
                    content=ft.Container(
                        padding=16,
                        content=ft.Text("Supabase config.json is missing. Copy config.example.json to config.json.", color="#C5221F"),
                    ),
                )
            ]
            page.update()
            return

        if state.access_token:
            if not state.email_verified and not state.extra.get("admin_backup"):
                await render_verify_email_screen(state, state.email, go_login)
                return
            if state.role == "admin":
                await render_admin_screen(state)
                return
            if state.role == "owner":
                await render_owner_screen(state)
                return
            await render_tenant_screen(state)
            return

        mode = auth_route["mode"]
        if mode == "verify_email":
            await render_verify_email_screen(state, str(auth_route.get("pending_email") or ""), go_login)
        elif mode == "complete_google" and auth_route.get("google_payload"):
            await render_complete_google_screen(state, auth_route["google_payload"], go_login)
        elif mode == "register_tenant":
            await render_register_tenant_screen(state, go_login, go_verify_email, go_complete_google)
        elif mode == "register_owner":
            await render_register_owner_screen(state, go_login, go_verify_email, go_complete_google)
        else:
            await render_login_screen(
                state,
                go_register_tenant,
                go_register_owner,
                go_verify_email,
                go_complete_google,
            )

    async def set_auth_mode(mode: str) -> None:
        auth_route["mode"] = mode
        await render()

    async def go_login() -> None:
        await set_auth_mode("login")

    async def go_register_tenant() -> None:
        await set_auth_mode("register_tenant")

    async def go_register_owner() -> None:
        await set_auth_mode("register_owner")

    async def go_verify_email(email: str = "") -> None:
        auth_route["pending_email"] = email
        await set_auth_mode("verify_email")

    async def go_complete_google(payload: dict) -> None:
        auth_route["google_payload"] = payload
        await set_auth_mode("complete_google")

    back_ts = {"t": 0.0}

    async def handle_system_back(e: ft.ControlEvent) -> None:
        view = e.control
        if not state.access_token:
            if auth_route["mode"] != "login":
                auth_route["mode"] = "login"
                await view.confirm_pop(False)
                await render()
                return
        else:
            if state.role == "owner":
                if state.extra.get("owner_subview"):
                    state.extra.pop("owner_subview", None)
                    await view.confirm_pop(False)
                    await render()
                    return
                if state.owner_tab != 0:
                    state.owner_tab = 0
                    await view.confirm_pop(False)
                    await render()
                    return
            elif state.role == "tenant":
                if state.tenant_tab != 0:
                    state.tenant_tab = 0
                    await view.confirm_pop(False)
                    await render()
                    return
            elif state.role == "admin":
                if state.extra.get("admin_subview"):
                    state.extra.pop("admin_subview", None)
                    await view.confirm_pop(False)
                    await render()
                    return
                if state.admin_tab != 0:
                    state.admin_tab = 0
                    await view.confirm_pop(False)
                    await render()
                    return

        now = time.monotonic()
        if now - back_ts["t"] <= 2.5:
            await view.confirm_pop(True)
            return
        back_ts["t"] = now
        await view.confirm_pop(False)
        show_snack(
            state,
            "बाहर निकलने के लिए फिर से बैक दबाएँ।" if state.lang == "hi" else "Press Back again to exit.",
        )

    if page.views:
        page.views[0].can_pop = False
        page.views[0].on_confirm_pop = handle_system_back

    state.render_fn = render
    await render()


if __name__ == "__main__":
    ft.run(main)
