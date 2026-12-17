"""KirayaSetu (किरायासेतु) — Native Android App built with Flet."""

import flet as ft

from admin_views import render_admin_screen
from auth_views import (
    render_login_screen,
    render_register_owner_screen,
    render_register_tenant_screen,
)
from owner_views import render_owner_screen
from supabase_api import SupabaseApi
from tenant_views import render_tenant_screen
from ui_helpers import AppState, clear_session


async def main(page: ft.Page) -> None:
    page.title = "KirayaSetu"
    page.theme_mode = ft.ThemeMode.LIGHT
    page.theme = ft.Theme(color_scheme_seed="#0F62FE", use_material3=True)
    page.padding = 0

    file_picker = ft.FilePicker()
    url_launcher = ft.UrlLauncher()
    prefs = ft.SharedPreferences()
    page.services.extend([file_picker, url_launcher, prefs])

    api = SupabaseApi()
    state = AppState(
        page=page,
        api=api,
        file_picker=file_picker,
        url_launcher=url_launcher,
        prefs=prefs,
    )

    saved_lang = await prefs.get("ks_lang")
    if saved_lang in ("en", "hi"):
        state.lang = saved_lang

    saved_refresh = await prefs.get("ks_refresh_token")
    saved_role = await prefs.get("ks_role")
    if saved_refresh and saved_role and api.is_configured():
        try:
            refreshed = await api.refresh_session(str(saved_refresh))
            if refreshed and refreshed.get("access_token"):
                state.access_token = refreshed["access_token"]
                state.refresh_token = refreshed.get("refresh_token", str(saved_refresh))
                state.role = str(saved_role)
                state.user_id = str((refreshed.get("user") or {}).get("id", ""))
                await prefs.set("ks_refresh_token", state.refresh_token)
            else:
                await clear_session(state)
        except Exception:
            await clear_session(state)

    auth_route = {"mode": "login"}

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
            if state.role == "admin":
                await render_admin_screen(state)
                return
            if state.role == "owner":
                await render_owner_screen(state)
                return
            await render_tenant_screen(state)
            return

        mode = auth_route["mode"]
        if mode == "register_tenant":
            await render_register_tenant_screen(state, go_login)
        elif mode == "register_owner":
            await render_register_owner_screen(state, go_login)
        else:
            await render_login_screen(
                state,
                go_register_tenant,
                go_register_owner,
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

    state.render_fn = render
    await render()


if __name__ == "__main__":
    ft.run(main)
