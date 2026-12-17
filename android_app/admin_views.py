"""Admin Console screens with Non-Active Users lifecycle, optimistic UI, and background sync."""

import asyncio
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List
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
    badge,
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


async def _fetch_admin_data(state: AppState) -> Dict[str, Any]:
    owners, tenants, members, payments = await asyncio.gather(
        state.api.select("owners", state.access_token, {"order": "created_at.desc"}),
        state.api.select("tenants", state.access_token, {"order": "created_at.desc"}),
        state.api.select("household_members", state.access_token, {"is_active": "eq.true", "order": "created_at.asc"}),
        state.api.select("payments", state.access_token, {"order": "created_at.desc", "limit": "500"}),
    )
    return {"owners": owners, "tenants": tenants, "members": members, "payments": payments}


def _sync_admin_bg(state: AppState) -> None:
    if state.extra.get("admin_syncing"):
        return

    async def _job() -> None:
        state.extra["admin_syncing"] = True
        try:
            fresh = await _fetch_admin_data(state)
            prev = state.extra.get("admin_cache")
            state.extra["admin_cache"] = fresh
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
    cache = state.extra.get("admin_cache")
    if cache:
        mutate_cache(cache)
    show_snack(state, success_msg)
    state.page.run_task(render_admin_screen, state, True)

    async def _bg() -> None:
        try:
            await remote_call()
            fresh = await _fetch_admin_data(state)
            state.extra["admin_cache"] = fresh
            if state.role == "admin" and state.access_token:
                await render_admin_screen(state, from_bg=True)
        except Exception as exc:
            show_api_error(state, exc)
            try:
                fresh = await _fetch_admin_data(state)
                state.extra["admin_cache"] = fresh
                if state.role == "admin" and state.access_token:
                    await render_admin_screen(state, from_bg=True)
            except Exception:
                pass

    state.page.run_task(_bg)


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
            "Tenant deleted! Syncing in background...",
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
            "Moved Owner & tenants to Non-Active! Syncing...",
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
            "Owner & all linked data deleted! Syncing...",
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
            on_click=lambda _e, tid=item["id"], lbl=item["full_name"]: _confirm_admin_delete_tenant(state, tid, lbl),
        )
    )
    return ft.ExpansionTile(
        title=ft.Text(f"{item['full_name']} ({item.get('room_number') or item.get('tenant_code', '')})", weight=ft.FontWeight.W_600, size=14, color=BLUE),
        subtitle=ft.Text(f"Status: {item.get('approval_status')} • {item.get('lifecycle_status', 'active')}", size=12),
        controls=detail_controls,
        controls_padding=ft.Padding(12, 4, 12, 8),
        expanded_cross_axis_alignment=ft.CrossAxisAlignment.START,
    )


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

    controls: List[ft.Control] = []

    if state.admin_tab == 0:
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
                                    content=t("admin_remove_owner", lang),
                                    on_click=lambda _e, oid=ow["id"], lbl=f"{ow['full_name']} ({ow['owner_code']})": _confirm_deactivate_owner(state, oid, lbl),
                                ),
                            ]
                        )
                    ]
                )
            )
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
                _run_optimistic_admin(state, mutate, lambda: state.api.rpc("owner_review_tenant", state.access_token, {"p_tenant_id": tid, "p_decision": dec, "p_note": ""}), "Tenant reviewed! Syncing...")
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
                _run_optimistic_admin(state, mutate, lambda: state.api.rpc("owner_review_member", state.access_token, {"p_member_id": mid, "p_decision": dec, "p_reason": ""}), "Co-resident reviewed! Syncing...")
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

        controls.append(ft.Text(f"Pending Cash Payments ({len(pend_c)})", weight=ft.FontWeight.BOLD, size=15, color=NAVY))
        for p in pend_c:
            t_row = t_map.get(p["tenant_id"], {})
            ow = owner_map.get(p["owner_id"], {})
            def rev_p(_e: ft.ControlEvent, pid: str = p["id"], dec: str = "approve") -> None:
                def mutate(c: Dict[str, Any]) -> None:
                    for row in c["payments"]:
                        if row["id"] == pid:
                            row["approval_status"] = "approved" if dec == "approve" else "rejected"
                _run_optimistic_admin(state, mutate, lambda: state.api.rpc("owner_review_payment", state.access_token, {"p_payment_id": pid, "p_decision": dec, "p_note": ""}), "Payment reviewed! Syncing...")
            controls.append(
                card(
                    [
                        wrap_row([ft.Text(f"₹{format_inr(p['amount_paid'])} • {t_row.get('full_name','-')} ({p['billing_month']})", weight=ft.FontWeight.BOLD, size=15), status_badge("pending")]),
                        ft.Text(f"Owner: {ow.get('full_name','-')} ({ow.get('owner_code','-')}) • {p.get('payment_date','')}", size=12, color=MUTED),
                        wrap_row(
                            [
                                ft.FilledButton(content=t("approve", lang), bgcolor=GREEN, color="#FFFFFF", on_click=lambda e, i=p["id"]: rev_p(e, i, "approve")),
                                ft.OutlinedButton(content=t("reject", lang), on_click=lambda e, i=p["id"]: rev_p(e, i, "reject")),
                            ]
                        ),
                    ]
                )
            )
        if not pend_c:
            controls.append(card([ft.Text("No pending cash payments.", color=MUTED)]))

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
