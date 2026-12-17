"""Shared UI helpers, SafeArea wrapper, dialogs, and FilePicker utilities for Flet 1.1.4."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
import flet as ft

from i18n_app import t
from supabase_api import ApiError, SupabaseApi
from validators import validate_doc_bytes

NAVY = "#0B2545"
BLUE = "#0F62FE"
GREEN = "#137333"
RED = "#C5221F"
AMBER = "#B06000"
BG = "#F4F6FA"
CARD_BG = "#FFFFFF"
BORDER = "#D9E1EC"
MUTED = "#5C6878"


@dataclass
class PickedDoc:
    data: Optional[bytes] = None
    content_type: str = ""
    ext: str = ""
    filename: str = ""

    def clear(self) -> None:
        self.data = None
        self.content_type = ""
        self.ext = ""
        self.filename = ""


@dataclass
class AppState:
    page: ft.Page
    api: SupabaseApi
    file_picker: ft.FilePicker
    url_launcher: ft.UrlLauncher
    prefs: ft.SharedPreferences
    lang: str = "en"
    access_token: str = ""
    refresh_token: str = ""
    role: str = ""
    user_id: str = ""
    owner_tab: int = 0
    tenant_tab: int = 0
    admin_tab: int = 0
    render_fn: Optional[Callable[[], Any]] = None
    extra: Dict[str, Any] = field(default_factory=dict)


def show_snack(state: AppState, message: str, is_error: bool = False) -> None:
    sb = ft.SnackBar(
        content=ft.Text(message, color="#FFFFFF", size=14),
        bgcolor=RED if is_error else GREEN,
        duration=3500,
    )
    state.page.show_dialog(sb)


def show_api_error(state: AppState, exc: Exception) -> None:
    if isinstance(exc, ApiError):
        msg = exc.hi if state.lang == "hi" else exc.en
    else:
        msg = str(exc)
    show_snack(state, msg, is_error=True)


def show_confirm(
    state: AppState,
    title: str,
    body: str,
    confirm_label: str,
    on_confirm: Callable[[], Any],
    danger: bool = False,
) -> None:
    async def handle_yes(e: ft.ControlEvent) -> None:
        state.page.pop_dialog()
        res = on_confirm()
        if hasattr(res, "__await__"):
            await res

    def handle_no(e: ft.ControlEvent) -> None:
        state.page.pop_dialog()

    dlg = ft.AlertDialog(
        modal=True,
        title=ft.Text(title, weight=ft.FontWeight.BOLD, size=18),
        content=ft.Text(body, size=14),
        actions=[
            ft.OutlinedButton(content="Cancel" if state.lang == "en" else "रद्द करें", on_click=handle_no),
            ft.FilledButton(
                content=confirm_label,
                bgcolor=RED if danger else BLUE,
                color="#FFFFFF",
                on_click=handle_yes,
            ),
        ],
        actions_alignment=ft.MainAxisAlignment.END,
    )
    state.page.show_dialog(dlg)


async def pick_doc(state: AppState, target: PickedDoc, status_label: ft.Text) -> None:
    files = await state.file_picker.pick_files(
        dialog_title="Select JPG or PDF (max 2 MB)",
        file_type=ft.FilePickerFileType.CUSTOM,
        allowed_extensions=["jpg", "jpeg", "pdf"],
        allow_multiple=False,
        with_data=True,
    )
    if not files:
        return
    f = files[0]
    raw = f.bytes
    if raw is None and f.path:
        try:
            raw = Path(f.path).read_bytes()
        except Exception:
            raw = None
    if not raw:
        show_snack(state, "Could not read selected file.", is_error=True)
        return
    try:
        valid_bytes, ct, ext = validate_doc_bytes(raw, f.name)
    except ValueError as err:
        show_snack(state, str(err), is_error=True)
        return
    target.data = valid_bytes
    target.content_type = ct
    target.ext = ext
    target.filename = f.name
    size_kb = max(1, len(valid_bytes) // 1024)
    status_label.value = f"{f.name} ({size_kb} KB)"
    status_label.color = GREEN
    state.page.update()


def card(controls: List[ft.Control], bgcolor: str = CARD_BG, border_color: str = BORDER) -> ft.Container:
    return ft.Container(
        bgcolor=bgcolor,
        border=ft.Border.all(1, border_color),
        border_radius=12,
        padding=12,
        content=ft.Column(controls=controls, spacing=8, tight=True),
    )


def badge(text: str, bg: str = "#E8F0FE", fg: str = BLUE) -> ft.Container:
    return ft.Container(
        bgcolor=bg,
        border_radius=20,
        padding=ft.Padding(10, 4, 10, 4),
        content=ft.Text(text, color=fg, size=12, weight=ft.FontWeight.W_600),
    )


def status_badge(status: str, lang: str = "en") -> ft.Container:
    s = (status or "pending").lower()
    if s in ("approved", "paid"):
        return badge(s.upper(), "#E6F4EA", GREEN)
    if s in ("rejected", "unpaid", "vacated"):
        return badge(s.upper(), "#FCE8E6", RED)
    return badge(s.upper(), "#FEF7E0", AMBER)


def int_field(
    label: str,
    value: str = "",
    hint: str = "",
    max_length: Optional[int] = None,
    password: bool = False,
    on_change: Optional[Callable[[ft.ControlEvent], Any]] = None,
) -> ft.TextField:
    return ft.TextField(
        label=label,
        value=value,
        hint_text=hint or None,
        keyboard_type=ft.KeyboardType.NUMBER,
        input_filter=ft.NumbersOnlyInputFilter(),
        max_length=max_length,
        password=password,
        can_reveal_password=password,
        border_radius=10,
        dense=True,
        bgcolor="#FFFFFF",
        on_change=on_change,
    )


def text_field(
    label: str,
    value: str = "",
    hint: str = "",
    multiline: bool = False,
) -> ft.TextField:
    return ft.TextField(
        label=label,
        value=value,
        hint_text=hint or None,
        multiline=multiline,
        min_lines=2 if multiline else 1,
        max_lines=3 if multiline else 1,
        border_radius=10,
        dense=True,
        bgcolor="#FFFFFF",
    )


def wrap_row(controls: List[ft.Control], spacing: int = 8) -> ft.Row:
    return ft.Row(controls=controls, wrap=True, spacing=spacing, run_spacing=spacing)


async def open_doc_url(state: AppState, path: str) -> None:
    if not path:
        return
    try:
        signed = await state.api.signed_url(path, state.access_token)
        await state.url_launcher.launch_url(signed)
    except Exception as exc:
        show_api_error(state, exc)


async def save_session(state: AppState, session: Dict[str, Any], role: str) -> None:
    state.access_token = session["access_token"]
    state.refresh_token = session.get("refresh_token", "")
    state.role = role
    user = session.get("user") or {}
    state.user_id = str(user.get("id", ""))
    await state.prefs.set("ks_refresh_token", state.refresh_token)
    await state.prefs.set("ks_role", role)
    await state.prefs.set("ks_lang", state.lang)


async def clear_session(state: AppState) -> None:
    state.access_token = ""
    state.refresh_token = ""
    state.role = ""
    state.user_id = ""
    state.owner_tab = 0
    state.tenant_tab = 0
    state.admin_tab = 0
    state.extra.clear()
    await state.prefs.remove("ks_refresh_token")
    await state.prefs.remove("ks_role")


def make_appbar(
    state: AppState,
    title_text: str,
    show_logout: bool = True,
    on_title_long_press: Optional[Callable[[ft.ControlEvent], Any]] = None,
    back_cb: Optional[Callable[[], Any]] = None,
) -> ft.AppBar:
    async def toggle_lang(e: ft.ControlEvent) -> None:
        state.lang = "hi" if state.lang == "en" else "en"
        await state.prefs.set("ks_lang", state.lang)
        if state.render_fn:
            await state.render_fn()

    async def do_logout(e: ft.ControlEvent) -> None:
        await clear_session(state)
        if state.render_fn:
            await state.render_fn()

    title_ctrl: ft.Control = ft.Text(title_text, color="#FFFFFF", weight=ft.FontWeight.BOLD, size=18)
    if on_title_long_press:
        title_ctrl = ft.GestureDetector(
            content=title_ctrl,
            on_long_press_start=on_title_long_press,
        )

    leading = None
    if back_cb:
        async def go_back(e: ft.ControlEvent) -> None:
            r = back_cb()
            if hasattr(r, "__await__"):
                await r
        leading = ft.IconButton(icon=ft.Icons.ARROW_BACK, icon_color="#FFFFFF", on_click=go_back)

    actions: List[ft.Control] = [
        ft.TextButton(
            content="हिन्दी" if state.lang == "en" else "EN",
            style=ft.ButtonStyle(color="#FFFFFF"),
            on_click=toggle_lang,
        )
    ]
    if show_logout and state.access_token:
        actions.append(ft.IconButton(icon=ft.Icons.LOGOUT, icon_color="#FFFFFF", tooltip=t("logout", state.lang), on_click=do_logout))

    return ft.AppBar(
        leading=leading,
        title=title_ctrl,
        bgcolor=NAVY,
        center_title=False,
        actions=actions,
    )


def mount_screen(
    state: AppState,
    appbar: ft.AppBar,
    body: ft.Control,
    navbar: Optional[ft.NavigationBar] = None,
) -> None:
    """Wrap every screen in SafeArea so content never overlaps Android status bar or nav bars."""
    page = state.page
    page.bgcolor = BG
    page.padding = 0
    page.appbar = appbar
    page.navigation_bar = navbar
    page.controls = [
        ft.SafeArea(
            expand=True,
            minimum_padding=ft.Padding(10, 6, 10, 8),
            content=body,
        )
    ]
    page.update()
