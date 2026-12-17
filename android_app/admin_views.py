"""Admin Console screens for KirayaSetu Android app."""

from datetime import datetime, timezone
from typing import Any, Dict, List
import flet as ft

from i18n_app import id_type_label, t
from ui_helpers import (
    BLUE,
    GREEN,
    MUTED,
    NAVY,
    RED,
    AppState,
    card,
    make_appbar,
    mount_screen,
    open_doc_url,
    show_api_error,
    show_confirm,
    show_snack,
    status_badge,
    text_field,
    wrap_row,
)
from validators import format_inr


def _confirm_admin_delete(state: AppState, tid: str, label: str) -> None:
    lang = state.lang

    async def do_perm_delete() -> None:
        try:
            await state.api.invoke("auth-pin", {"action": "admin_delete_tenant", "tenant_id": tid}, state.access_token)
            show_snack(state, "Tenant and all data permanently deleted.")
            await render_admin_screen(state)
        except Exception as exc:
            show_api_error(state, exc)

    show_confirm(
        state,
        f"{t('admin_delete_tenant', lang)}: {label}",
        t("admin_delete_warning", lang),
        t("admin_delete_tenant", lang),
        do_perm_delete,
        danger=True,
    )


def _tenant_tile(state: AppState, item: Dict[str, Any], members_by_t: Dict[str, List[Dict[str, Any]]]) -> ft.ExpansionTile:
    mems = members_by_t.get(item["id"], [])
    approved_mems = [m for m in mems if m.get("status") == "approved"]
    detail_controls: List[ft.Control] = [
        ft.Text(f"Phone: {item.get('phone') or '-'} • Rent: ₹{format_inr(item.get('monthly_rent'))} • Aadhaar: {item.get('aadhaar_number', '-')}", size=12),
        ft.Text(f"People living in tenant room: {1 + len(approved_mems)}", size=12, weight=ft.FontWeight.W_600),
    ]
    if item.get("aadhaar_doc_path"):
        detail_controls.append(ft.OutlinedButton(content="Aadhaar Doc", on_click=lambda _e, p=item["aadhaar_doc_path"]: state.page.run_task(open_doc_url, state, p)))
    for m in mems:
        detail_controls.append(ft.Text(f"• {m['full_name']} ({m.get('relation','')}) — {id_type_label(m.get('id_type',''))}: {m.get('id_number','')} [{m.get('status')}]", size=12, color=MUTED))
    detail_controls.append(
        ft.FilledButton(
            content=t("admin_delete_tenant", state.lang),
            bgcolor=RED,
            color="#FFFFFF",
            on_click=lambda _e, tid=item["id"], lbl=item["full_name"]: _confirm_admin_delete(state, tid, lbl),
        )
    )
    return ft.ExpansionTile(
        title=ft.Text(f"{item['full_name']} ({item.get('room_number') or item.get('tenant_code', '')})", weight=ft.FontWeight.W_600, size=14, color=BLUE),
        subtitle=ft.Text(f"Status: {item.get('approval_status')} • {item.get('lifecycle_status', 'active')}", size=12),
        controls=detail_controls,
        controls_padding=ft.Padding(12, 4, 12, 8),
        expanded_cross_axis_alignment=ft.CrossAxisAlignment.START,
    )


async def render_admin_screen(state: AppState) -> None:
    lang = state.lang
    try:
        owners = await state.api.select("owners", state.access_token, {"order": "created_at.desc"})
        tenants = await state.api.select("tenants", state.access_token, {"order": "created_at.desc"})
        members = await state.api.select("household_members", state.access_token, {"is_active": "eq.true", "order": "created_at.asc"})
        payments = await state.api.select("payments", state.access_token, {"order": "created_at.desc", "limit": "500"})
    except Exception as exc:
        show_api_error(state, exc)
        return

    now_iso = datetime.now(timezone.utc).isoformat()
    owner_map = {o["id"]: o for o in owners}
    for ow in owners:
        ow["tenants"] = []
        ow["payments"] = []

    mem_by_t: Dict[str, List[Dict[str, Any]]] = {}
    for m in members:
        mem_by_t.setdefault(m["tenant_id"], []).append(m)

    deleted_tenants: List[Dict[str, Any]] = []
    t_map: Dict[str, Dict[str, Any]] = {}
    for item in tenants:
        t_map[item["id"]] = item
        if item.get("lifecycle_status") == "deleted":
            if str(item.get("restore_until") or "") > now_iso:
                deleted_tenants.append(item)
            continue
        if item["owner_id"] in owner_map:
            owner_map[item["owner_id"]]["tenants"].append(item)

    for p in payments:
        if p["owner_id"] in owner_map:
            owner_map[p["owner_id"]]["payments"].append(p)

    async def on_nav(e: ft.ControlEvent) -> None:
        state.admin_tab = int(e.control.selected_index)
        await render_admin_screen(state)

    navbar = ft.NavigationBar(
        selected_index=state.admin_tab,
        on_change=on_nav,
        destinations=[
            ft.NavigationBarDestination(icon=ft.Icons.DASHBOARD_OUTLINED, selected_icon=ft.Icons.DASHBOARD, label="All"),
            ft.NavigationBarDestination(icon=ft.Icons.PERSON_SEARCH_OUTLINED, selected_icon=ft.Icons.PERSON_SEARCH, label="By Owner"),
            ft.NavigationBarDestination(icon=ft.Icons.VERIFIED_USER_OUTLINED, selected_icon=ft.Icons.VERIFIED_USER, label="Approvals"),
            ft.NavigationBarDestination(icon=ft.Icons.RESTORE_FROM_TRASH_OUTLINED, selected_icon=ft.Icons.RESTORE_FROM_TRASH, label="Deleted 2w"),
        ],
    )

    controls: List[ft.Control] = []

    if state.admin_tab == 0:
        search_f = text_field("Search Owner, Tenant, Co-Resident, Room, Phone...")
        results_col = ft.Column(spacing=10)

        def build_all(query_str: str = "") -> None:
            q = query_str.strip().lower()
            results_col.controls.clear()
            for ow in owners:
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
                    ft.Text(f"Phone: {ow.get('phone')} • Tenants: {len(ow['tenants'])} • Payments: {len(ow['payments'])}", size=12, color=MUTED),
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
                results_col.controls.append(card([ft.Text("No matches found.", color=MUTED)]))

        search_f.on_change = lambda e: (build_all(e.control.value or ""), state.page.update())
        build_all("")
        controls.extend([search_f, results_col])

    elif state.admin_tab == 1:
        sel_id = str(state.extra.get("admin_sel_owner") or (owners[0]["id"] if owners else ""))
        dd = ft.Dropdown(
            label="Select Registered Owner",
            value=sel_id if sel_id else None,
            options=[ft.DropdownOption(key=o["id"], text=f"{o['full_name']} ({o['owner_code']} — {o['property_name']})") for o in owners],
            expand=True,
        )

        async def on_sel(e: ft.ControlEvent) -> None:
            state.extra["admin_sel_owner"] = dd.value
            await render_admin_screen(state)

        dd.on_select = on_sel
        controls.append(card([dd]))
        ow = owner_map.get(sel_id)
        if ow:
            t_ctrls: List[ft.Control] = [ft.Text(f"Tenants under {ow['full_name']} ({len(ow['tenants'])})", weight=ft.FontWeight.BOLD)]
            for it in ow["tenants"]:
                t_ctrls.append(_tenant_tile(state, it, mem_by_t))
            controls.append(card(t_ctrls))
            p_ctrls: List[ft.Control] = [ft.Text(f"Payments ({len(ow['payments'])})", weight=ft.FontWeight.BOLD)]
            for p in ow["payments"][:30]:
                tn = t_map.get(p["tenant_id"], {}).get("full_name", "-")
                p_ctrls.append(ft.Text(f"• {tn} • {p['billing_month']} • ₹{format_inr(p['amount_paid'])} ({p['payment_method']}) [{p.get('approval_status')}]", size=12))
            controls.append(card(p_ctrls))

    elif state.admin_tab == 2:
        pend = [o for o in owners if o.get("approval_status") == "pending"]
        for ow in pend:
            async def rev_ow(_e: ft.ControlEvent, oid: str = ow["id"], dec: str = "approve") -> None:
                await state.api.rpc("admin_review_owner", state.access_token, {"p_owner_id": oid, "p_decision": dec, "p_note": ""})
                show_snack(state, "Updated Owner status!")
                await render_admin_screen(state)

            controls.append(
                card(
                    [
                        wrap_row([ft.Text(f"{ow['full_name']} ({ow['owner_code']})", weight=ft.FontWeight.BOLD, size=16), status_badge("pending")]),
                        ft.Text(f"{ow['property_name']} — {ow.get('property_address', '')}", size=13),
                        ft.Text(f"Phone: {ow.get('phone')}", size=13, color=MUTED),
                        wrap_row(
                            [
                                ft.FilledButton(content=t("approve", lang), bgcolor=GREEN, color="#FFFFFF", on_click=lambda e, i=ow["id"]: state.page.run_task(rev_ow, e, i, "approve")),
                                ft.OutlinedButton(content=t("reject", lang), on_click=lambda e, i=ow["id"]: state.page.run_task(rev_ow, e, i, "reject")),
                            ]
                        ),
                    ]
                )
            )
        if not pend:
            controls.append(card([ft.Text("No pending owner registrations.", color=MUTED)]))

    else:
        controls.append(card([ft.Text("Tenants deleted by Owner remain recoverable here for 2 weeks.", size=13, color=MUTED)]))
        for dt in deleted_tenants:
            ow = owner_map.get(dt["owner_id"], {})

            async def restore_t(_e: ft.ControlEvent, tid: str = dt["id"]) -> None:
                try:
                    await state.api.rpc("admin_restore_tenant", state.access_token, {"p_tenant_id": tid})
                    show_snack(state, "Tenant restored to Owner records!")
                    await render_admin_screen(state)
                except Exception as exc:
                    show_api_error(state, exc)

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
                                    on_click=lambda _e, tid=dt["id"], lbl=dt["full_name"]: _confirm_admin_delete(state, tid, lbl),
                                ),
                            ]
                        ),
                    ]
                )
            )
        if not deleted_tenants:
            controls.append(card([ft.Text("No deleted tenants in the 2-week recovery window.", color=MUTED)]))

    mount_screen(state, make_appbar(state, "Admin Console"), ft.ListView(expand=True, spacing=10, controls=controls), navbar=navbar)
