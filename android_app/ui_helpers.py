"""Shared UI helpers, SafeArea wrapper, dialogs, and FilePicker utilities for Flet 1.1.4."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
import flet as ft

from i18n_app import id_type_label, payment_method_label, t
from supabase_api import ApiError, SupabaseApi
from validators import MAX_UPLOAD_BYTES, format_inr, format_ist_timestamp, today_ist_iso, validate_doc_bytes

CO_RESIDENT_ID_TYPES = [
    "aadhaar",
    "voter_id",
    "pan",
    "driving_license",
    "passport",
    "ration_card",
    "birth_certificate",
    "school_id",
    "other",
]

NAVY = "#0B2545"
BLUE = "#0F62FE"
GREEN = "#137333"
RED = "#C5221F"
AMBER = "#8A4B00"
INACTIVE_BTN_BG = "#94A3B8"
BG = "#F2F4F7"
CARD_BG = "#FFFFFF"
BORDER = "#DCE3EC"
MUTED = "#4B5C6E"
HERO_BG = "#EEF4FF"
HERO_BORDER = "#C7DAFE"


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
    secure_storage: Any = None
    lang: str = "en"
    access_token: str = ""
    refresh_token: str = ""
    role: str = ""
    user_id: str = ""
    email: str = ""
    email_verified: bool = False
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


def show_reason_dialog(
    state: AppState,
    title: str,
    hint: str,
    confirm_label: str,
    on_submit: Callable[[str], Any],
    danger: bool = True,
) -> None:
    reason_f = ft.TextField(label=hint, multiline=True, min_lines=2, border_radius=10)
    err_lbl = ft.Text("", size=12, color=RED, visible=False)

    async def handle_yes(e: ft.ControlEvent) -> None:
        val = (reason_f.value or "").strip()
        if not val:
            err_lbl.value = t("reason_required", state.lang)
            err_lbl.visible = True
            state.page.update()
            return
        state.page.pop_dialog()
        res = on_submit(val)
        if hasattr(res, "__await__"):
            await res

    dlg = ft.AlertDialog(
        modal=True,
        title=ft.Text(title, weight=ft.FontWeight.BOLD, size=18),
        content=ft.Column([reason_f, err_lbl], tight=True, spacing=6),
        actions=[
            ft.OutlinedButton(content="Cancel" if state.lang == "en" else "रद्द करें", on_click=lambda _: state.page.pop_dialog()),
            ft.FilledButton(content=confirm_label, bgcolor=RED if danger else AMBER, color="#FFFFFF", on_click=handle_yes),
        ],
        actions_alignment=ft.MainAxisAlignment.END,
    )
    state.page.show_dialog(dlg)


async def show_receipt_dialog(state: AppState, payment: Dict[str, Any]) -> None:
    lang = state.lang
    events: List[Dict[str, Any]] = []
    try:
        events = await state.api.select(
            "payment_events",
            state.access_token,
            {"payment_id": f"eq.{payment['id']}", "order": "created_at.asc"},
        )
    except Exception:
        events = []

    items: List[ft.Control] = [
        ft.Text(f"ID: {str(payment.get('id', ''))[:16]}...", size=11, color=MUTED),
        ft.Text(f"{payment.get('billing_month', '')}  •  ₹{format_inr(payment.get('amount_paid'))}", size=18, weight=ft.FontWeight.BOLD, color=GREEN),
        status_badge(str(payment.get("approval_status", "pending")), lang),
        ft.Text(f"{t('payment_method', lang)}: {payment_method_label(str(payment.get('payment_method', '')), lang)}", size=13),
        ft.Text(f"Payment Date: {payment.get('payment_date', '')}  •  Month Rent: ₹{format_inr(payment.get('expected_rent'))}", size=12, color=MUTED),
    ]
    if payment.get("transaction_id"):
        items.append(ft.Text(f"Txn ID: {payment['transaction_id']}", size=13))
    if payment.get("reference_note"):
        items.append(ft.Text(f"Note: {payment['reference_note']}", size=12))
    if payment.get("review_note"):
        items.append(ft.Text(f"Review: {payment['review_note']}", size=12, color=NAVY))
    if payment.get("reversal_reason"):
        items.append(ft.Text(f"Reversed: {payment['reversal_reason']}", size=12, color=RED))
    if payment.get("screenshot_path"):
        items.append(
            ft.OutlinedButton(
                content="View Screenshot" if lang == "en" else "स्क्रीनशॉट देखें",
                on_click=lambda _e, path=payment["screenshot_path"]: state.page.run_task(open_doc_url, state, path),
            )
        )
    items.append(ft.Divider(height=8))
    items.append(ft.Text("Payment History" if lang == "en" else "भुगतान इतिहास", weight=ft.FontWeight.BOLD, size=14, color=NAVY))
    if not events:
        items.append(ft.Text("No extra events logged." if lang == "en" else "कोई अतिरिक्त इतिहास नहीं।", size=12, color=MUTED))
    for ev in events:
        rs = f" — {ev['reason']}" if ev.get("reason") else ""
        items.append(ft.Text(f"• {str(ev.get('event_type', '')).upper()} ({ev.get('actor_role', '')}){rs} [{str(ev.get('created_at', ''))[:16]}]", size=11, color=MUTED))

    dlg = ft.AlertDialog(
        modal=True,
        title=ft.Text(t("view_receipt", lang), weight=ft.FontWeight.BOLD, size=17),
        content=ft.Column(items, tight=True, scroll=ft.ScrollMode.AUTO, spacing=6),
        actions=[ft.FilledButton(content="Close" if lang == "en" else "बंद करें", on_click=lambda _: state.page.pop_dialog())],
    )
    state.page.show_dialog(dlg)


def show_privacy_dialog(state: AppState) -> None:
    lang = state.lang
    body_text = (
        "1. संग्रहित डेटा: नाम, मोबाइल, ईमेल, मूल निवास, पिछला पता, आपातकालीन संपर्क व मान्य पहचान पत्र (बिना मास्क आधार की अनिवार्यता के — आधार, वोटर आईडी, पैन, डीएल, पासपोर्ट या राशन कार्ड, JPG/PDF अधिकतम 2 MB)। अपलोड फोटो से EXIF/लोकेशन हटाया जाता है।\n\n"
        "2. किसके लिए सुलभ: केवल आपके मंज़ूर मकान मालिक और एडमिन आपका रिकॉर्ड व दस्तावेज़ देख सकते हैं।\n\n"
        "3. स्वतः हटाना (Scheduled Purge): कमरा खाली करने के 6 महीने बाद और हटाए जाने के 14 दिन बाद डेटा व दस्तावेज़ स्थायी रूप से मिटा दिए जाते हैं।"
        if lang == "hi"
        else
        "1. Data Collected: Name, email, mobile, hometown, previous address, emergency contact, and any approved ID (Aadhaar, Voter ID, PAN, Driving License, Passport, or Ration Card — JPG/PDF <= 2 MB, EXIF location stripped automatically).\n\n"
        "2. Who Sees It: Only your Admin-approved active Property Owner and authorized Admins can review your profile & documents.\n\n"
        "3. Scheduled Purge: Vacated records are purged after 6 months; deleted records after 14 days. Unapproved profiles can be deleted immediately."
    )
    dlg = ft.AlertDialog(
        modal=True,
        title=ft.Text(t("privacy_policy", lang), weight=ft.FontWeight.BOLD, size=17),
        content=ft.Column([ft.Text(body_text, size=13)], tight=True, scroll=ft.ScrollMode.AUTO, width=360),
        actions=[ft.FilledButton(content="Close" if lang == "en" else "बंद करें", on_click=lambda _: state.page.pop_dialog())],
    )
    state.page.show_dialog(dlg)


async def show_reveal_ids_dialog(state: AppState, tenant_id: str) -> None:
    lang = state.lang
    try:
        res = await state.api.rpc("reveal_tenant_sensitive_ids", state.access_token, {"p_tenant_id": tenant_id})
        data = res if isinstance(res, dict) else {}
        lines: List[ft.Control] = [
            ft.Text(
                f"{id_type_label(str(data.get('primary_id_type') or 'aadhaar'))}: {data.get('primary_id_number') or data.get('aadhaar_number') or '-'}",
                size=14,
                weight=ft.FontWeight.BOLD,
            )
        ]
        if data.get("secondary_id_number"):
            lines.append(
                ft.Text(f"{id_type_label(str(data.get('secondary_id_type') or 'other'))}: {data['secondary_id_number']}", size=13)
            )
        members = data.get("members") or []
        if members:
            lines.append(ft.Divider(height=8))
            for m in members:
                lines.append(
                    ft.Text(f"• {m.get('full_name', '')} ({id_type_label(str(m.get('id_type') or ''))}): {m.get('id_number', '-')}", size=13)
                )
        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text(t("reveal_ids_btn", lang), weight=ft.FontWeight.BOLD, size=16),
            content=ft.Column(lines, tight=True, scroll=ft.ScrollMode.AUTO, spacing=6),
            actions=[ft.FilledButton(content="Close" if lang == "en" else "बंद करें", on_click=lambda _: state.page.pop_dialog())],
        )
        state.page.show_dialog(dlg)
    except Exception as exc:
        show_api_error(state, exc)


async def pick_doc(
    state: AppState,
    target: PickedDoc,
    status_label: ft.Text,
    box: Optional[ft.Container] = None,
    on_change: Optional[Callable[[], Any]] = None,
) -> None:
    files = await state.file_picker.pick_files(
        dialog_title="JPG या PDF चुनें (अधिकतम 2 MB)" if state.lang == "hi" else "Select JPG or PDF (max 2 MB)",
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
        target.clear()
        status_label.value = "Could not read selected file." if state.lang == "en" else "चुनी गई फ़ाइल पढ़ी नहीं जा सकी।"
        status_label.color = RED
        status_label.weight = ft.FontWeight.BOLD
        if box is not None:
            box.border = ft.Border.all(2.5, RED)
            box.bgcolor = "#FFF5F5"
        if on_change:
            on_change()
        else:
            state.page.update()
        return

    if len(raw) > MAX_UPLOAD_BYTES:
        mb = len(raw) / (1024 * 1024)
        target.clear()
        status_label.value = (
            f"फ़ाइल का आकार 2 MB से अधिक है ({mb:.2f} MB)। कृपया छोटी फ़ाइल चुनें।"
            if state.lang == "hi"
            else f"File size exceeds 2 MB limit ({mb:.2f} MB). Please choose a smaller file."
        )
        status_label.color = RED
        status_label.weight = ft.FontWeight.BOLD
        if box is not None:
            box.border = ft.Border.all(2.5, RED)
            box.bgcolor = "#FFF5F5"
        if on_change:
            on_change()
        else:
            state.page.update()
        return

    try:
        valid_bytes, ct, ext = validate_doc_bytes(raw, f.name)
    except ValueError as err:
        target.clear()
        status_label.value = (
            "केवल JPG या PDF फ़ाइल ही अपलोड करें।"
            if state.lang == "hi"
            else str(err)
        )
        status_label.color = RED
        status_label.weight = ft.FontWeight.BOLD
        if box is not None:
            box.border = ft.Border.all(2.5, RED)
            box.bgcolor = "#FFF5F5"
        if on_change:
            on_change()
        else:
            state.page.update()
        return

    target.data = valid_bytes
    target.content_type = ct
    target.ext = ext
    target.filename = f.name
    size_kb = max(1, len(valid_bytes) // 1024)
    status_label.value = f"✓ {f.name} ({size_kb} KB)"
    status_label.color = GREEN
    status_label.weight = ft.FontWeight.W_600
    if box is not None:
        box.border = ft.Border.all(1, BORDER)
        box.bgcolor = "#F8FAFC"
    if on_change:
        on_change()
    else:
        state.page.update()


def file_upload_box(
    state: AppState,
    button_text: str,
    target: PickedDoc,
    status_label: ft.Text,
    validator_ref: Optional[Dict[str, Any]] = None,
) -> ft.Container:
    """Container holding file pick button + inline error/success status label directly under it."""
    box = ft.Container(
        bgcolor="#F8FAFC",
        border=ft.Border.all(1, BORDER),
        border_radius=10,
        padding=10,
    )

    async def on_pick(_e: ft.ControlEvent) -> None:
        cb = None
        if validator_ref and validator_ref.get("v"):
            cb = lambda: validator_ref["v"].on_field_edit(box)
        await pick_doc(state, target, status_label, box=box, on_change=cb)

    box.content = ft.Column(
        spacing=6,
        tight=True,
        controls=[
            ft.OutlinedButton(content=button_text, icon=ft.Icons.UPLOAD_FILE, on_click=on_pick),
            status_label,
        ],
    )
    return box


@dataclass
class FieldRule:
    key: str
    control: ft.Control
    check: Callable[[], bool]
    msg_en: str
    msg_hi: str
    status_label: Optional[ft.Text] = None


class FormValidator:
    """Keeps submit muted until mandatory fields are filled; clicking early bolds unfilled fields & scrolls to first."""

    def __init__(
        self,
        state: AppState,
        scroll_view: Any,
        submit_btn: ft.FilledButton,
        active_bgcolor: str,
        rules_provider: Callable[[], List[FieldRule]],
    ) -> None:
        self.state = state
        self.scroll_view = scroll_view
        self.submit_btn = submit_btn
        self.active_bgcolor = active_bgcolor
        self.rules_provider = rules_provider
        self._last_failed: set = set()

    def _apply_rule_error(self, rule: FieldRule, has_error: bool) -> None:
        ctrl = rule.control
        ctrl.key = rule.key
        msg = rule.msg_hi if self.state.lang == "hi" else rule.msg_en
        if isinstance(ctrl, ft.TextField):
            if has_error:
                ctrl.error = msg
                ctrl.border_color = RED
                ctrl.border_width = 2.5
                ctrl.label_style = ft.TextStyle(weight=ft.FontWeight.BOLD, color=RED)
            else:
                ctrl.error = None
                ctrl.border_color = None
                ctrl.border_width = None
                ctrl.label_style = None
        elif isinstance(ctrl, ft.Dropdown):
            if has_error:
                ctrl.error_text = msg
                ctrl.border_color = RED
                ctrl.border_width = 2.5
                ctrl.label_style = ft.TextStyle(weight=ft.FontWeight.BOLD, color=RED)
            else:
                ctrl.error_text = None
                ctrl.border_color = None
                ctrl.border_width = None
                ctrl.label_style = None
        elif isinstance(ctrl, ft.Container):
            if has_error:
                ctrl.border = ft.Border.all(2.5, RED)
                ctrl.bgcolor = "#FFF5F5"
                if rule.status_label is not None:
                    cur = rule.status_label.value or ""
                    if "exceeds 2 MB" not in cur and "अधिक है" not in cur and "Only JPG" not in cur and "केवल JPG" not in cur:
                        rule.status_label.value = msg
                    rule.status_label.color = RED
                    rule.status_label.weight = ft.FontWeight.BOLD
            else:
                ctrl.border = ft.Border.all(1, BORDER)
                ctrl.bgcolor = "#F8FAFC"
        elif isinstance(ctrl, ft.Checkbox):
            if has_error:
                ctrl.label_style = ft.TextStyle(weight=ft.FontWeight.BOLD, color=RED)
            else:
                ctrl.label_style = None

    def bind(self, *controls: ft.Control) -> None:
        for ctrl in controls:
            if isinstance(ctrl, ft.TextField):
                prev = ctrl.on_change
                def _on_tf(e: ft.ControlEvent, p: Any = prev, c: ft.Control = ctrl) -> None:
                    if p:
                        p(e)
                    self.on_field_edit(c)
                ctrl.on_change = _on_tf
            elif isinstance(ctrl, ft.Dropdown):
                prev = ctrl.on_select
                def _on_dd(e: ft.ControlEvent, p: Any = prev, c: ft.Control = ctrl) -> None:
                    if p:
                        p(e)
                    self.on_field_edit(c)
                ctrl.on_select = _on_dd
            elif isinstance(ctrl, ft.Checkbox):
                prev = ctrl.on_change
                def _on_cb(e: ft.ControlEvent, p: Any = prev, c: ft.Control = ctrl) -> None:
                    if p:
                        p(e)
                    self.on_field_edit(c)
                ctrl.on_change = _on_cb

    def on_field_edit(self, edited: Optional[ft.Control] = None) -> None:
        rules = self.rules_provider()
        all_ok = True
        for rule in rules:
            ok = bool(rule.check())
            if not ok:
                all_ok = False
            elif rule.control is edited or rule.key in self._last_failed:
                self._apply_rule_error(rule, False)
                self._last_failed.discard(rule.key)
        self.submit_btn.bgcolor = self.active_bgcolor if all_ok else INACTIVE_BTN_BG
        self.state.page.update()

    def refresh(self, update_page: bool = True) -> None:
        rules = self.rules_provider()
        all_ok = all(bool(r.check()) for r in rules)
        self.submit_btn.bgcolor = self.active_bgcolor if all_ok else INACTIVE_BTN_BG
        if update_page:
            self.state.page.update()

    async def validate_and_scroll(self) -> bool:
        rules = self.rules_provider()
        missing: List[FieldRule] = []
        self._last_failed.clear()
        for rule in rules:
            rule.control.key = rule.key
            ok = bool(rule.check())
            if not ok:
                missing.append(rule)
                self._last_failed.add(rule.key)
                self._apply_rule_error(rule, True)
            else:
                self._apply_rule_error(rule, False)
        self.submit_btn.bgcolor = self.active_bgcolor if not missing else INACTIVE_BTN_BG
        self.state.page.update()
        if not missing:
            return True
        first = missing[0]
        if self.scroll_view is not None:
            try:
                await self.scroll_view.scroll_to(scroll_key=first.key, duration=350)
            except Exception:
                pass
        if isinstance(first.control, ft.TextField):
            try:
                await first.control.focus()
            except Exception:
                pass
        return False


def scroll_col(controls: List[ft.Control], spacing: int = 12) -> ft.Column:
    """Eagerly built scrollable Column supporting reliable scroll_to(scroll_key=...)."""
    return ft.Column(expand=True, scroll=ft.ScrollMode.AUTO, spacing=spacing, controls=controls)


def card(controls: List[ft.Control], bgcolor: str = CARD_BG, border_color: str = BORDER) -> ft.Container:
    return ft.Container(
        bgcolor=bgcolor,
        border=ft.Border.all(1, border_color),
        border_radius=16,
        padding=14,
        content=ft.Column(controls=controls, spacing=8, tight=True),
    )


def hero_card(controls: List[ft.Control]) -> ft.Container:
    return card(controls, bgcolor=HERO_BG, border_color=HERO_BORDER)


def badge(text: str, bg: str = "#E8F0FE", fg: str = BLUE) -> ft.Container:
    return ft.Container(
        bgcolor=bg,
        border_radius=20,
        padding=ft.Padding(10, 4, 10, 4),
        content=ft.Text(text, color=fg, size=12, weight=ft.FontWeight.W_600),
    )


def status_badge(status: str, lang: str = "en") -> ft.Container:
    s = (status or "pending").lower()
    hi_map = {
        "approved": "मंज़ूर",
        "paid": "भुगतान पूर्ण",
        "advance": "अग्रिम जमा",
        "pending": "लंबित",
        "pending_add": "जोड़ना लंबित",
        "pending_edit": "बदलाव लंबित",
        "pending_remove": "हटाना लंबित",
        "partial": "आंशिक भुगतान",
        "rejected": "अस्वीकृत",
        "unpaid": "बाकी",
        "overdue": "तिथि से बकाया",
        "vacated": "खाली",
        "reversed": "निरस्त",
        "rent_not_set": "किराया तय नहीं",
        "unread": "नई",
        "read": "पढ़ी हुई",
        "neutral": "सामान्य",
        "locked": "लॉक",
    }
    label = hi_map.get(s, s.replace("_", " ").upper()) if lang == "hi" else (
        "RENT NOT SET" if s == "rent_not_set" else ("ADVANCE CREDIT" if s == "advance" else s.replace("_", " ").upper())
    )
    if s in ("rent_not_set", "neutral", "locked", "read"):
        return badge(label, "#E8EDF3", "#334155")
    if s in ("approved", "paid", "advance"):
        return badge(label, "#E6F4EA", GREEN)
    if s in ("rejected", "unpaid", "vacated", "overdue"):
        return badge(label, "#FCE8E6", RED)
    return badge(label, "#FEF7E0", AMBER)


def nav_badge_label(base: str, count: int) -> str:
    if count <= 0:
        return base
    cap = "99+" if count > 99 else str(count)
    return f"{base} ({cap})"


def date_picker_field(
    state: AppState,
    label: str,
    value: str = "",
    hint: str = "YYYY-MM-DD",
    on_pick: Optional[Callable[[], Any]] = None,
) -> Tuple[ft.Row, ft.TextField]:
    tf = text_field(label, value=value, hint=hint)
    tf.expand = True

    def handle_pick(e: ft.ControlEvent) -> None:
        raw = getattr(e.control, "value", None)
        if raw is not None:
            tf.value = str(raw)[:10]
            if on_pick:
                on_pick()
            else:
                state.page.update()

    def open_cal(_e: ft.ControlEvent) -> None:
        dp = ft.DatePicker(on_change=handle_pick)
        state.page.show_dialog(dp)

    cal_btn = ft.IconButton(
        icon=ft.Icons.CALENDAR_MONTH,
        icon_color=BLUE,
        tooltip=t("pick_date", state.lang),
        on_click=open_cal,
    )
    row = ft.Row(controls=[tf, cal_btn], spacing=6, alignment=ft.MainAxisAlignment.START)
    return row, tf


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
    password: bool = False,
    visible: bool = True,
    keyboard_type: Optional[ft.KeyboardType] = None,
) -> ft.TextField:
    return ft.TextField(
        label=label,
        value=value,
        hint_text=hint or None,
        multiline=multiline and not password,
        min_lines=2 if (multiline and not password) else 1,
        max_lines=3 if (multiline and not password) else 1,
        password=password,
        can_reveal_password=password,
        visible=visible,
        keyboard_type=keyboard_type,
        border_radius=10,
        dense=False,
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


async def save_session(
    state: AppState,
    session: Dict[str, Any],
    role: str,
    email: str = "",
    email_verified: bool = False,
) -> None:
    state.access_token = session["access_token"]
    state.refresh_token = session.get("refresh_token", "")
    state.role = role
    user = session.get("user") or {}
    state.user_id = str(user.get("id", ""))
    raw_email = str(email or user.get("email") or "").strip().lower()
    if raw_email.endswith("@kirayasetu.in"):
        raw_email = ""
    state.email = raw_email
    state.email_verified = bool(email_verified)
    if state.secure_storage is not None:
        await state.secure_storage.set("ks_refresh_token", state.refresh_token)
        await state.prefs.remove("ks_refresh_token")
    else:
        await state.prefs.set("ks_refresh_token", state.refresh_token)
    await state.prefs.set("ks_role", role)
    await state.prefs.set("ks_email", state.email)
    await state.prefs.set("ks_email_verified", "1" if state.email_verified else "0")
    await state.prefs.set("ks_lang", state.lang)


async def clear_session(state: AppState) -> None:
    if state.access_token:
        await state.api.sign_out(state.access_token)
    state.access_token = ""
    state.refresh_token = ""
    state.role = ""
    state.user_id = ""
    state.email = ""
    state.email_verified = False
    state.owner_tab = 0
    state.tenant_tab = 0
    state.admin_tab = 0
    state.extra.clear()
    if state.secure_storage is not None:
        try:
            await state.secure_storage.remove("ks_refresh_token")
        except Exception:
            pass
    await state.prefs.remove("ks_refresh_token")
    await state.prefs.remove("ks_role")
    await state.prefs.remove("ks_email")
    await state.prefs.remove("ks_email_verified")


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

    title_ctrl: ft.Control = ft.Text(title_text, color=NAVY, weight=ft.FontWeight.BOLD, size=18)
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
        leading = ft.IconButton(icon=ft.Icons.ARROW_BACK, icon_color=NAVY, on_click=go_back)

    actions: List[ft.Control] = [
        ft.TextButton(
            content="हिन्दी" if state.lang == "en" else "EN",
            style=ft.ButtonStyle(color=BLUE),
            on_click=toggle_lang,
        )
    ]
    if show_logout and state.access_token:
        actions.append(ft.IconButton(icon=ft.Icons.LOGOUT, icon_color=NAVY, tooltip=t("logout", state.lang), on_click=do_logout))

    return ft.AppBar(
        leading=leading,
        title=title_ctrl,
        bgcolor="#FFFFFF",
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

    content_ctrl: ft.Control = body
    backup = state.extra.get("admin_backup")
    if backup:
        async def exit_imp(_e: ft.ControlEvent) -> None:
            b = state.extra.pop("admin_backup", None)
            if not b:
                return
            state.access_token = b["access_token"]
            state.refresh_token = b["refresh_token"]
            state.role = "admin"
            state.user_id = b["user_id"]
            state.extra.pop("owner_cache", None)
            state.extra.pop("owner_subview", None)
            state.extra.pop("tenant_cache", None)
            state.extra.pop("admin_cache", None)
            if state.secure_storage is not None:
                await state.secure_storage.set("ks_refresh_token", state.refresh_token)
                await state.prefs.remove("ks_refresh_token")
            else:
                await state.prefs.set("ks_refresh_token", state.refresh_token)
            await state.prefs.set("ks_role", "admin")
            if state.render_fn:
                await state.render_fn()

        banner = ft.Container(
            bgcolor="#FEF7E0",
            border=ft.Border.all(1.5, AMBER),
            border_radius=10,
            padding=8,
            content=wrap_row(
                [
                    ft.Text(f"Impersonating: {backup.get('label', '')}", size=12, weight=ft.FontWeight.BOLD, color=AMBER),
                    ft.FilledButton(content="Back to Admin", bgcolor=NAVY, color="#FFFFFF", on_click=exit_imp),
                ]
            ),
        )
        content_ctrl = ft.Column(expand=True, spacing=8, controls=[banner, body])

    page.controls = [
        ft.SafeArea(
            expand=True,
            minimum_padding=ft.Padding(10, 6, 10, 8),
            content=content_ctrl,
        )
    ]
    page.update()
