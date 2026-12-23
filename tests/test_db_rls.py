"""Real Postgres RLS, Trigger, Constraint, and GRANT verification suite.

Connects either to ``TEST_DATABASE_URL`` (CI ``postgres:16`` service) OR
automatically starts an ephemeral local PostgreSQL 16 instance using the
``pgserver`` binary distribution inside the virtualenv on a temporary Unix
socket in ``/tmp``. Refuses to connect to any Supabase host. Never skips.
"""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import uuid

import psycopg
import pytest

DB_URL = os.getenv("TEST_DATABASE_URL", "").strip()
MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "supabase" / "migrations"


SHIM_SQL = """
drop schema if exists public cascade;
drop schema if exists auth cascade;
drop schema if exists storage cascade;
create schema public;
create schema auth;
create schema storage;

do $$
begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then
    create role anon nologin;
  end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then
    create role authenticated nologin;
  end if;
  if not exists (select 1 from pg_roles where rolname = 'service_role') then
    create role service_role nologin bypassrls;
  end if;
end $$;

grant usage on schema public, auth, storage to anon, authenticated, service_role;

create table auth.users (
  id uuid primary key,
  email text,
  email_confirmed_at timestamptz default now(),
  raw_app_meta_data jsonb not null default '{}'::jsonb,
  raw_user_meta_data jsonb not null default '{}'::jsonb
);

create or replace function auth.uid()
returns uuid
language sql
stable
as $$
  select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid;
$$;

create or replace function auth.jwt()
returns jsonb
language sql
stable
as $$
  select coalesce(nullif(current_setting('request.jwt.claims', true), '')::jsonb, '{}'::jsonb);
$$;

create or replace function auth.role()
returns text
language sql
stable
as $$
  select coalesce(nullif(current_setting('request.jwt.claim.role', true), ''), 'anon');
$$;

create table storage.buckets (
  id text primary key,
  name text not null,
  public boolean not null default false,
  file_size_limit bigint,
  allowed_mime_types text[]
);

create table storage.objects (
  id uuid primary key default gen_random_uuid(),
  bucket_id text not null references storage.buckets(id),
  name text not null,
  owner uuid,
  metadata jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (bucket_id, name)
);

alter table storage.objects enable row level security;
grant select, insert, update, delete on storage.objects to authenticated, service_role;
grant select on storage.buckets to authenticated, service_role;

create or replace function storage.foldername(obj_name text)
returns text[]
language sql
immutable
as $$
  select case
    when position('/' in coalesce(obj_name, '')) = 0 then array[]::text[]
    else string_to_array(regexp_replace(obj_name, '/[^/]+$', ''), '/')
  end;
$$;

grant execute on function auth.uid(), auth.jwt(), auth.role(), storage.foldername(text)
  to anon, authenticated, service_role;
"""


def _set_jwt(cur, pg_role: str, user_id: str | None = None, app_role: str | None = None, extra_app_meta: dict | None = None):
    cur.execute(f"set local role {pg_role};")
    claims: dict = {}
    if user_id:
        meta = {"role": app_role or ""}
        if extra_app_meta:
            meta.update(extra_app_meta)
        claims = {"sub": user_id, "role": pg_role, "app_metadata": meta}
    cur.execute("select set_config('request.jwt.claim.sub', %s, true);", (user_id or "",))
    cur.execute("select set_config('request.jwt.claim.role', %s, true);", (pg_role,))
    cur.execute("select set_config('request.jwt.claims', %s, true);", (json.dumps(claims),))


@pytest.fixture(scope="module")
def local_pg_conn():
    if DB_URL:
        assert "supabase.co" not in DB_URL.lower(), "Refusing to run DB tests against Supabase."
        conn = psycopg.connect(DB_URL, autocommit=True)
        yield conn
        conn.close()
        return

    spec = importlib.util.find_spec("pgserver")
    if not spec or not spec.submodule_search_locations:
        raise RuntimeError("Neither TEST_DATABASE_URL nor pgserver is available for local Postgres tests.")
    pg_bin = Path(spec.submodule_search_locations[0]) / "pginstall" / "bin"
    tmp_dir = Path(tempfile.mkdtemp(prefix="ks_rls_pg_"))
    sock_dir = tmp_dir / "sock"
    sock_dir.mkdir()
    data_dir = tmp_dir / "data"
    log_file = tmp_dir / "pg.log"
    port = "55439"

    try:
        subprocess.run(
            [str(pg_bin / "initdb"), "-D", str(data_dir), "-U", "postgres", "-A", "trust", "--encoding=UTF8"],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        subprocess.run(
            [
                str(pg_bin / "pg_ctl"),
                "-D",
                str(data_dir),
                "-l",
                str(log_file),
                "-o",
                f"-k {sock_dir} -p {port} -c listen_addresses=",
                "start",
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        conn = psycopg.connect(host=str(sock_dir), port=int(port), user="postgres", dbname="postgres", autocommit=True)
        try:
            yield conn
        finally:
            conn.close()
    finally:
        subprocess.run([str(pg_bin / "pg_ctl"), "-D", str(data_dir), "stop"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        shutil.rmtree(tmp_dir, ignore_errors=True)


@pytest.fixture(scope="module")
def migrated_conn(local_pg_conn):
    with local_pg_conn.cursor() as cur:
        has_pgcrypto = cur.execute(
            "select exists(select 1 from pg_available_extensions where name = 'pgcrypto');"
        ).fetchone()[0]
        cur.execute(SHIM_SQL)
        if has_pgcrypto:
            cur.execute("create extension if not exists pgcrypto;")
        for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
            sql_text = path.read_text(encoding="utf-8")
            if not has_pgcrypto:
                sql_text = sql_text.replace("create extension if not exists pgcrypto;", "-- pgcrypto skipped on slim local pgserver (gen_random_uuid is core)")
            cur.execute(sql_text)
    return local_pg_conn


@pytest.fixture(scope="module")
def seed_ids(migrated_conn):
    admin_uid = str(uuid.uuid4())
    owner1_uid = str(uuid.uuid4())
    owner2_uid = str(uuid.uuid4())
    pending_owner_uid = str(uuid.uuid4())
    tenant1_uid = str(uuid.uuid4())
    tenant2_uid = str(uuid.uuid4())

    with migrated_conn.cursor() as cur:
        for uid, email, meta in (
            (admin_uid, "admin@example.com", {"role": "admin"}),
            (owner1_uid, "owner1@example.com", {"role": "owner"}),
            (owner2_uid, "owner2@example.com", {"role": "owner"}),
            (pending_owner_uid, "pending.owner@example.com", {"role": "owner"}),
            (tenant1_uid, "tenant1@example.com", {"role": "tenant", "owner_id": owner1_uid}),
            (tenant2_uid, "tenant2@example.com", {"role": "tenant", "owner_id": owner2_uid}),
        ):
            cur.execute(
                "insert into auth.users (id, email, raw_app_meta_data) values (%s, %s, %s::jsonb)",
                (uid, email, json.dumps(meta)),
            )

        cur.execute(
            "insert into public.admins (id, full_name, phone, email, email_verified) values (%s, 'Super Admin', '9999900000', 'admin@example.com', true)",
            (admin_uid,),
        )
        cur.execute(
            """
            insert into public.owners (id, owner_code, full_name, property_name, phone, email, email_verified, approval_status, is_active)
            values
              (%s, 'OWN-1001', 'Owner One', 'Niwas One', '9800000001', 'owner1@example.com', true, 'approved', true),
              (%s, 'OWN-1002', 'Owner Two', 'Niwas Two', '9800000002', 'owner2@example.com', true, 'approved', true),
              (%s, 'OWN-1003', 'Pending Owner', 'Niwas Pending', '9800000003', 'pending.owner@example.com', true, 'pending', true)
            """,
            (owner1_uid, owner2_uid, pending_owner_uid),
        )
        cur.execute(
            """
            insert into public.tenants (
              owner_id, auth_user_id, tenant_code, full_name, phone, email, email_verified,
              hometown, last_location, aadhaar_number, room_number, occupants_count,
              monthly_rent, emergency_contact_name, emergency_contact_phone,
              approval_status, lifecycle_status
            ) values
              (%s, %s, 'TEN-1001', 'Tenant One', '9700000001', 'tenant1@example.com', true, 'Patna', 'Delhi', '123412341234', '101', 1, 8000, 'Kin1', '9600000001', 'approved', 'active'),
              (%s, %s, 'TEN-1002', 'Tenant Two', '9700000002', 'tenant2@example.com', true, 'Jaipur', 'Kota', '432143214321', '201', 1, 9000, 'Kin2', '9600000002', 'approved', 'active')
            """,
            (owner1_uid, tenant1_uid, owner2_uid, tenant2_uid),
        )
        cur.execute("select id from public.tenants where auth_user_id = %s", (tenant1_uid,))
        tenant1_id = str(cur.fetchone()[0])
        cur.execute("select id from public.tenants where auth_user_id = %s", (tenant2_uid,))
        tenant2_id = str(cur.fetchone()[0])

        cur.execute(
            """
            insert into public.notifications (tenant_id, type, title_en, title_hi, message_en, message_hi, is_read)
            values (%s, 'general', 'Official Notice', 'आधिकारिक सूचना', 'Original immutable notice text.', 'मूल सूचना पाठ।', false)
            returning id::text
            """,
            (tenant1_id,),
        )
        notif1_id = str(cur.fetchone()[0])

    return {
        "admin_uid": admin_uid,
        "owner1_uid": owner1_uid,
        "owner2_uid": owner2_uid,
        "pending_owner_uid": pending_owner_uid,
        "tenant1_uid": tenant1_uid,
        "tenant2_uid": tenant2_uid,
        "tenant1_id": tenant1_id,
        "tenant2_id": tenant2_id,
        "notif1_id": notif1_id,
    }


def test_r01_s06_anon_blocked_from_tables_and_rpcs(migrated_conn, seed_ids):
    with migrated_conn.transaction():
        with migrated_conn.cursor() as cur:
            _set_jwt(cur, "anon")
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                cur.execute("select * from public.owners;")

    with migrated_conn.transaction():
        with migrated_conn.cursor() as cur:
            _set_jwt(cur, "anon")
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                cur.execute("select * from public.tenants;")

    with migrated_conn.transaction():
        with migrated_conn.cursor() as cur:
            _set_jwt(cur, "anon")
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                cur.execute(
                    "select public.admin_review_owner(%s::uuid, 'approve', 'hack');",
                    (seed_ids["pending_owner_uid"],),
                )


def test_s06_scoped_owners_and_s07_pending_owner_blocked(migrated_conn, seed_ids):
    # Tenant1 can ONLY see Owner1 (not Owner2 or Pending Owner)
    with migrated_conn.transaction():
        with migrated_conn.cursor() as cur:
            _set_jwt(
                cur,
                "authenticated",
                seed_ids["tenant1_uid"],
                "tenant",
                {"owner_id": seed_ids["owner1_uid"]},
            )
            cur.execute("select id::text from public.owners;")
            visible = {r[0] for r in cur.fetchall()}
            assert visible == {seed_ids["owner1_uid"]}

    # Pending owner CANNOT review a tenant or call owner RPCs
    with migrated_conn.transaction():
        with migrated_conn.cursor() as cur:
            _set_jwt(cur, "authenticated", seed_ids["pending_owner_uid"], "owner")
            with pytest.raises(psycopg.Error):
                cur.execute(
                    "select public.owner_review_tenant(%s::uuid, 'approve', 'sneak');",
                    (seed_ids["tenant1_id"],),
                )


def test_s08_tenant_cannot_edit_notification_text_only_is_read(migrated_conn, seed_ids):
    # Attack 1 (S08 column privilege): Tenant tries to rewrite notification message_en / title_en -> MUST FAIL
    with migrated_conn.transaction():
        with migrated_conn.cursor() as cur:
            _set_jwt(cur, "authenticated", seed_ids["tenant1_uid"], "tenant")
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                cur.execute(
                    "update public.notifications set message_en = 'Forged text' where id = %s::uuid;",
                    (seed_ids["notif1_id"],),
                )

    with migrated_conn.transaction():
        with migrated_conn.cursor() as cur:
            _set_jwt(cur, "authenticated", seed_ids["tenant1_uid"], "tenant")
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                cur.execute(
                    "update public.notifications set title_en = 'Forged title' where id = %s::uuid;",
                    (seed_ids["notif1_id"],),
                )

    # Normal S08: Tenant CAN mark own notification as read (is_read = true), text untouched
    with migrated_conn.transaction():
        with migrated_conn.cursor() as cur:
            _set_jwt(cur, "authenticated", seed_ids["tenant1_uid"], "tenant")
            cur.execute(
                "update public.notifications set is_read = true where id = %s::uuid returning is_read, message_en;",
                (seed_ids["notif1_id"],),
            )
            row = cur.fetchone()
            assert row == (True, "Original immutable notice text.")


def test_s04_tenant_cannot_self_promote_or_change_rent_or_owner(migrated_conn, seed_ids):
    with migrated_conn.transaction():
        with migrated_conn.cursor() as cur:
            _set_jwt(cur, "authenticated", seed_ids["tenant1_uid"], "tenant")
            with pytest.raises(psycopg.Error):
                cur.execute(
                    "update public.tenants set monthly_rent = 1 where id = %s::uuid;",
                    (seed_ids["tenant1_id"],),
                )

    with migrated_conn.transaction():
        with migrated_conn.cursor() as cur:
            _set_jwt(cur, "authenticated", seed_ids["tenant1_uid"], "tenant")
            with pytest.raises(psycopg.Error):
                cur.execute(
                    "update public.tenants set owner_id = %s::uuid where id = %s::uuid;",
                    (seed_ids["owner2_uid"], seed_ids["tenant1_id"]),
                )

    rogue_uid = str(uuid.uuid4())
    with migrated_conn.cursor() as cur:
        cur.execute(
            "insert into auth.users (id, email, raw_app_meta_data) values (%s, 'rogue@x.com', '{\"role\":\"tenant\"}'::jsonb);",
            (rogue_uid,),
        )
    with migrated_conn.transaction():
        with migrated_conn.cursor() as cur:
            _set_jwt(cur, "authenticated", rogue_uid, "tenant")
            with pytest.raises(psycopg.Error):
                cur.execute(
                    """
                    insert into public.tenants (
                      owner_id, auth_user_id, tenant_code, full_name, phone,
                      hometown, last_location, aadhaar_number, room_number,
                      occupants_count, monthly_rent, emergency_contact_name, emergency_contact_phone,
                      approval_status
                    ) values (%s, %s, 'TEN-9999', 'Rogue', '9111111111', 'X', 'Y', '111122223333', '9', 1, 1, 'K', '9111111112', 'approved')
                    """,
                    (seed_ids["owner1_uid"], rogue_uid),
                )


def test_k01_k02_s03_payment_rules_duplicate_txn_and_storage_isolation(migrated_conn, seed_ids):
    # Create tenant1 storage object + tenant2 storage object
    with migrated_conn.transaction():
        with migrated_conn.cursor() as cur:
            cur.execute(
                "insert into storage.objects (bucket_id, name, owner) values ('tenant-docs', %s, %s), ('tenant-docs', %s, %s);",
                (
                    f"{seed_ids['tenant1_id']}/aadhaar.jpg",
                    seed_ids["tenant1_uid"],
                    f"{seed_ids['tenant2_id']}/receipt.jpg",
                    seed_ids["tenant2_uid"],
                ),
            )
            cur.execute(
                "insert into storage.objects (bucket_id, name, owner) values ('tenant-docs', %s, %s);",
                (f"{seed_ids['tenant1_id']}/receipt.jpg", seed_ids["tenant1_uid"]),
            )

    # Attack S03: Tenant1 tries to reference Tenant2's receipt storage path on a payment -> MUST FAIL
    with migrated_conn.transaction():
        with migrated_conn.cursor() as cur:
            _set_jwt(cur, "authenticated", seed_ids["tenant1_uid"], "tenant")
            with pytest.raises(psycopg.Error):
                cur.execute(
                    """
                    insert into public.payments (owner_id, tenant_id, billing_month, expected_rent, amount_paid, payment_method, transaction_id, screenshot_path, logged_by_user_id, logged_by_role, approval_status)
                    values (%s, %s, '2026-12', 8000, 5000, 'upi', 'UPI-HACK-1', %s, %s, 'tenant', 'pending')
                    """,
                    (seed_ids["owner1_uid"], seed_ids["tenant1_id"], f"{seed_ids['tenant2_id']}/receipt.jpg", seed_ids["tenant1_uid"]),
                )

    # Normal K01: Tenant1 logs UPI payment with own receipt -> even if client passes 'approved', DB forces 'pending'
    with migrated_conn.transaction():
        with migrated_conn.cursor() as cur:
            _set_jwt(cur, "authenticated", seed_ids["tenant1_uid"], "tenant")
            cur.execute(
                """
                insert into public.payments (owner_id, tenant_id, billing_month, expected_rent, amount_paid, payment_method, transaction_id, screenshot_path, logged_by_user_id, logged_by_role, approval_status)
                values (%s, %s, '2026-12', 1, 5000, 'upi', 'UPI-LEGIT-101', %s, %s, 'tenant', 'approved')
                returning id::text, approval_status, expected_rent
                """,
                (seed_ids["owner1_uid"], seed_ids["tenant1_id"], f"{seed_ids['tenant1_id']}/receipt.jpg", seed_ids["tenant1_uid"]),
            )
            pay_id, app_status, exp_rent = cur.fetchone()
            assert app_status == "pending"
            assert float(exp_rent) == 8000.0

    # Attack K02: Tenant1 tries to reuse the same UPI-LEGIT-101 transaction_id
    with migrated_conn.transaction():
        with migrated_conn.cursor() as cur:
            _set_jwt(cur, "authenticated", seed_ids["tenant1_uid"], "tenant")
            with pytest.raises(psycopg.errors.UniqueViolation):
                cur.execute(
                    """
                    insert into public.payments (owner_id, tenant_id, billing_month, expected_rent, amount_paid, payment_method, transaction_id, screenshot_path, logged_by_user_id, logged_by_role, approval_status)
                    values (%s, %s, '2026-12', 8000, 5000, 'upi', 'UPI-LEGIT-101', %s, %s, 'tenant', 'pending')
                    """,
                    (seed_ids["owner1_uid"], seed_ids["tenant1_id"], f"{seed_ids['tenant1_id']}/receipt.jpg", seed_ids["tenant1_uid"]),
                )

    # Attack K01: Tenant1 tries to self-approve own payment or alter reviewed_by via direct UPDATE
    with migrated_conn.transaction():
        with migrated_conn.cursor() as cur:
            _set_jwt(cur, "authenticated", seed_ids["tenant1_uid"], "tenant")
            cur.execute(
                "update public.payments set approval_status = 'approved' where id = %s::uuid returning approval_status;",
                (pay_id,),
            )
            assert cur.fetchone()[0] == "pending"
            with pytest.raises(psycopg.Error):
                cur.execute(
                    "update public.payments set reviewed_by = %s::uuid where id = %s::uuid;",
                    (seed_ids["tenant1_uid"], pay_id),
                )

    # Attack S03: Tenant1 tries to overwrite (UPDATE) a file in storage.objects
    with migrated_conn.transaction():
        with migrated_conn.cursor() as cur:
            _set_jwt(cur, "authenticated", seed_ids["tenant1_uid"], "tenant")
            cur.execute(
                "update storage.objects set name = %s where bucket_id = 'tenant-docs' and name = %s;",
                (f"{seed_ids['tenant1_id']}/tampered.jpg", f"{seed_ids['tenant1_id']}/aadhaar.jpg"),
            )
            assert cur.rowcount == 0


def test_legitimate_owner_and_admin_lifecycle_delete_and_restore(migrated_conn, seed_ids):
    with migrated_conn.transaction():
        with migrated_conn.cursor() as cur:
            _set_jwt(cur, "authenticated", seed_ids["owner1_uid"], "owner")
            cur.execute(
                """
                insert into public.payments (owner_id, tenant_id, billing_month, expected_rent, amount_paid, payment_method, transaction_id, logged_by_user_id, logged_by_role, approval_status)
                values (%s, %s, '2026-12', 8000, 4000, 'cash', '', %s, 'owner', 'approved')
                returning id::text
                """,
                (seed_ids["owner1_uid"], seed_ids["tenant1_id"], seed_ids["owner1_uid"]),
            )
            p2 = cur.fetchone()[0]
            assert p2
            cur.execute("select public.owner_update_rent(%s::uuid, 8500, current_date, 'Annual');", (seed_ids["tenant1_id"],))

    with migrated_conn.transaction():
        with migrated_conn.cursor() as cur:
            cur.execute(
                "update public.tenants set lifecycle_status = 'deleted', pre_delete_status = 'active', is_active = false, deleted_at = now(), restore_until = now() + interval '14 days' where id = %s::uuid;",
                (seed_ids["tenant1_id"],),
            )

    with migrated_conn.transaction():
        with migrated_conn.cursor() as cur:
            _set_jwt(cur, "authenticated", seed_ids["admin_uid"], "admin")
            cur.execute("select public.admin_review_owner(%s::uuid, 'approve', 'KYC ok');", (seed_ids["pending_owner_uid"],))
            cur.execute("select public.admin_restore_tenant(%s::uuid);", (seed_ids["tenant1_id"],))


def test_phase2_rent_change_mid_year_and_immutability(migrated_conn, seed_ids):
    with migrated_conn.transaction():
        with migrated_conn.cursor() as cur:
            cur.execute(
                """
                insert into public.tenants (
                  owner_id, tenant_code, full_name, phone, hometown, last_location,
                  aadhaar_number, room_number, occupants_count, monthly_rent, rent_due_day,
                  emergency_contact_name, emergency_contact_phone, approval_status, lifecycle_status, move_in_date
                ) values (
                  %s, 'TEN-P2-MY', 'MidYear Tenant', '9611111111', 'Agra', 'Noida',
                  '555566667777', '301', 1, 5000, 5, 'KinMY', '9611111112', 'approved', 'active', '2026-01-01'
                ) returning id::text;
                """,
                (seed_ids["owner1_uid"],),
            )
            tid = cur.fetchone()[0]
            # Anchor initial rent history at 2026-01-01 cleanly
            cur.execute(
                "update public.rent_history set effective_from = '2026-01-01' where tenant_id = %s::uuid;",
                (tid,),
            )

            # Materialize Jan..Jun 2026 as of 2026-06-15 IST
            cur.execute("select public.ensure_monthly_dues(%s::uuid, %s::uuid, '2026-06', '2026-06-15 06:30:00+00'::timestamptz);", (seed_ids["owner1_uid"], tid))

            # Owner applies mid-year rent hike to ₹6,000 effective 2026-07-01
            _set_jwt(cur, "authenticated", seed_ids["owner1_uid"], "owner")
            cur.execute(
                "select public.owner_update_rent(%s::uuid, 6000, '2026-07-01'::date, 'Annual July hike');",
                (tid,),
            )

            # Owner schedules a FUTURE hike to ₹7,000 effective 2027-02-01 -> must NOT change current active rent early
            cur.execute(
                "select public.owner_update_rent(%s::uuid, 7000, '2027-02-01'::date, 'Scheduled Feb 2027');",
                (tid,),
            )
            cur.execute("select monthly_rent::numeric from public.tenants where id = %s::uuid;", (tid,))
            assert float(cur.fetchone()[0]) == 6000.0

            # Attack E01: Nobody (owner/tenant) can mutate or delete fixed monthly_dues
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with migrated_conn.transaction():
                    cur.execute("update public.monthly_dues set expected_rent = 1 where tenant_id = %s::uuid and billing_month = '2026-05';", (tid,))

            # Simulate July 15, 2026 IST via service/postgres timestamp
            cur.execute("reset role;")
            cur.execute("select set_config('request.jwt.claims', '', true);")
            cur.execute("select public.get_tenant_ledger(%s::uuid, '2026-07', '2026-07-15 06:30:00+00'::timestamptz);", (tid,))
            ledger_jul = cur.fetchone()[0]
            assert float(ledger_jul["current_month_rent"]) == 6000.0
            assert ledger_jul["scheduled_rent_change"]["effective_from"] == "2027-02-01"
            assert float(ledger_jul["scheduled_rent_change"]["new_rent"]) == 7000.0

            # Simulate Feb 10, 2027 IST -> scheduled hike takes effect automatically!
            cur.execute("select public.get_tenant_ledger(%s::uuid, '2027-02', '2027-02-10 06:30:00+00'::timestamptz);", (tid,))
            ledger_feb = cur.fetchone()[0]
            assert float(ledger_feb["current_month_rent"]) == 7000.0

            # Verify Jan..Jun 2026 remained immutably at ₹5,000, Jul..Dec 2026 at ₹6,000, and Feb 2027 at ₹7,000
            cur.execute(
                "select billing_month, expected_rent::numeric from public.monthly_dues where tenant_id = %s::uuid order by billing_month asc;",
                (tid,),
            )
            dues = {m: float(r) for m, r in cur.fetchall()}
            for m in ("2026-01", "2026-02", "2026-03", "2026-04", "2026-05", "2026-06"):
                assert dues[m] == 5000.0
            assert dues["2026-07"] == 6000.0
            assert dues["2027-02"] == 7000.0


def test_phase2_partial_advance_arrears_and_rent_not_set(migrated_conn, seed_ids):
    with migrated_conn.transaction():
        with migrated_conn.cursor() as cur:
            # Tenant with monthly_rent = 0 (D04 rent_not_set), moving in 2026-05-01
            cur.execute(
                """
                insert into public.tenants (
                  owner_id, tenant_code, full_name, phone, hometown, last_location,
                  aadhaar_number, room_number, occupants_count, monthly_rent, rent_due_day,
                  emergency_contact_name, emergency_contact_phone, approval_status, lifecycle_status, move_in_date
                ) values (
                  %s, 'TEN-P2-PA', 'Partial Adv Tenant', '9622222221', 'Kochi', 'Pune',
                  '666677778888', '302', 1, 0, 5, 'KinPA', '9622222222', 'approved', 'active', '2026-05-01'
                ) returning id::text;
                """,
                (seed_ids["owner1_uid"],),
            )
            tid = cur.fetchone()[0]

            # May 10, 2026: Rent not set -> neutral status, NEVER unpaid/overdue (D04)
            cur.execute("select public.get_tenant_ledger(%s::uuid, '2026-05', '2026-05-10 06:30:00+00'::timestamptz);", (tid,))
            l_may = cur.fetchone()[0]
            assert l_may["month_status"] == "rent_not_set"
            assert l_may["is_overdue"] is False

            # Owner sets initial rent ₹4,000 effective 2026-06-01
            _set_jwt(cur, "authenticated", seed_ids["owner1_uid"], "owner")
            cur.execute("select public.owner_update_rent(%s::uuid, 4000, '2026-06-01'::date, 'Initial rent');", (tid,))

            # Materialize through 2026-06: May stays 'not_set' (₹0), June becomes 'set' (₹4,000)
            cur.execute("reset role;")
            cur.execute("select set_config('request.jwt.claims', '', true);")
            cur.execute("select public.get_tenant_ledger(%s::uuid, '2026-06', '2026-06-06 06:30:00+00'::timestamptz);", (tid,))
            l_jun0 = cur.fetchone()[0]
            assert float(l_jun0["current_month_rent"]) == 4000.0
            assert l_jun0["month_status"] == "unpaid"

            # Insert a PENDING ₹2,500 payment in June -> pending_approval=2500, balance still 4000 (E20)
            cur.execute(
                """
                insert into public.payments (
                  tenant_id, owner_id, billing_month, expected_rent, amount_paid, payment_method,
                  payment_date, transaction_id, logged_by_user_id, logged_by_role, approval_status
                ) values (
                  %s, %s, '2026-06', 1, 2500, 'cash', '2026-06-06', '', %s, 'tenant', 'pending'
                ) returning id::text, expected_rent::numeric;
                """,
                (tid, seed_ids["owner1_uid"], seed_ids["owner1_uid"]),
            )
            p_jun_id, p_exp = cur.fetchone()
            assert float(p_exp) == 4000.0  # Snapshot resolved from monthly_dues

            cur.execute("select public.get_tenant_ledger(%s::uuid, '2026-06', '2026-06-06 06:30:00+00'::timestamptz);", (tid,))
            l_jun_pend = cur.fetchone()[0]
            assert float(l_jun_pend["current_month_pending"]) == 2500.0
            assert float(l_jun_pend["net_balance_due"]) == 4000.0

            # Approve June partial payment -> partial, net_balance_due = 1500
            _set_jwt(cur, "authenticated", seed_ids["owner1_uid"], "owner")
            cur.execute("select public.owner_review_payment(%s::uuid, 'approve', '');", (p_jun_id,))
            cur.execute("reset role;")
            cur.execute("select set_config('request.jwt.claims', '', true);")
            cur.execute("select public.get_tenant_ledger(%s::uuid, '2026-06', '2026-06-06 06:30:00+00'::timestamptz);", (tid,))
            l_jun_app = cur.fetchone()[0]
            assert l_jun_app["month_status"] == "partial"
            assert float(l_jun_app["net_balance_due"]) == 1500.0

            # Move to July 10 IST (past due_day=5): arrears_prior=1500 + July rent=4000 -> net_due=5500, is_overdue=True
            cur.execute("select public.get_tenant_ledger(%s::uuid, '2026-07', '2026-07-10 06:30:00+00'::timestamptz);", (tid,))
            l_jul0 = cur.fetchone()[0]
            assert float(l_jul0["arrears_prior"]) == 1500.0
            assert float(l_jul0["net_balance_due"]) == 5500.0
            assert l_jul0["is_overdue"] is True

            # Overpay ₹7,500 in July (covers ₹5,500 + ₹2,000 advance) AND log ₹4,000 advance specifically for 2026-08
            _set_jwt(cur, "authenticated", seed_ids["owner1_uid"], "owner")
            cur.execute(
                """
                insert into public.payments (
                  tenant_id, owner_id, billing_month, expected_rent, amount_paid, payment_method,
                  payment_date, transaction_id, logged_by_user_id, logged_by_role, approval_status
                ) values
                  (%s, %s, '2026-07', 4000, 7500, 'cash', '2026-07-10', '', %s, 'owner', 'approved'),
                  (%s, %s, '2026-08', 4000, 4000, 'cash', '2026-07-10', '', %s, 'owner', 'approved');
                """,
                (tid, seed_ids["owner1_uid"], seed_ids["owner1_uid"], tid, seed_ids["owner1_uid"], seed_ids["owner1_uid"]),
            )
            cur.execute("reset role;")
            cur.execute("select set_config('request.jwt.claims', '', true);")
            cur.execute("select public.get_tenant_ledger(%s::uuid, '2026-07', '2026-07-10 06:30:00+00'::timestamptz);", (tid,))
            l_jul_adv = cur.fetchone()[0]
            assert l_jul_adv["month_status"] == "advance"
            assert l_jul_adv["is_overdue"] is False
            assert float(l_jul_adv["net_balance_due"]) == 0.0
            assert float(l_jul_adv["advance_future_paid"]) == 4000.0
            assert float(l_jul_adv["advance_balance"]) == 6000.0


def test_phase2_first_of_month_0030_ist(migrated_conn, seed_ids):
    with migrated_conn.transaction():
        with migrated_conn.cursor() as cur:
            # 2026-07-01 00:30:00 IST == 2026-06-30 19:00:00 UTC (previous month in UTC!)
            cur.execute("select public.ks_date_ist('2026-06-30 19:00:00+00'::timestamptz), public.ks_month_ist('2026-06-30 19:00:00+00'::timestamptz);")
            d_ist, m_ist = cur.fetchone()
            assert d_ist.isoformat() == "2026-07-01"
            assert m_ist == "2026-07"

            cur.execute(
                """
                insert into public.tenants (
                  owner_id, tenant_code, full_name, phone, hometown, last_location,
                  aadhaar_number, room_number, occupants_count, monthly_rent, rent_due_day,
                  emergency_contact_name, emergency_contact_phone, approval_status, lifecycle_status, move_in_date
                ) values (
                  %s, 'TEN-P2-IST', 'IST Clock Tenant', '9633333331', 'Varanasi', 'Lucknow',
                  '777788889999', '303', 1, 5500, 1, 'KinIST', '9633333332', 'approved', 'active', '2026-06-01'
                ) returning id::text;
                """,
                (seed_ids["owner1_uid"],),
            )
            tid = cur.fetchone()[0]
            cur.execute("update public.rent_history set effective_from = '2026-06-01' where tenant_id = %s::uuid;", (tid,))
            _set_jwt(cur, "authenticated", seed_ids["owner1_uid"], "owner")
            cur.execute("select public.owner_update_rent(%s::uuid, 6200, '2026-07-01'::date, 'July revision');", (tid,))

            cur.execute("reset role;")
            cur.execute("select set_config('request.jwt.claims', '', true);")
            cur.execute("select public.get_owner_monthly_summary(null, '', 'all', 50, 0, '2026-06-30 19:00:00+00'::timestamptz, %s::uuid);", (seed_ids["owner1_uid"],))
            summary = cur.fetchone()[0]
            assert summary["billing_month"] == "2026-07"
            assert summary["current_month_ist"] == "2026-07"
            assert summary["today_ist"] == "2026-07-01"
            row = next(r for r in summary["tenants"] if r["id"] == tid)
            assert float(row["effective_rent_today"]) == 6200.0
            assert float(row["curr_rent"]) == 6200.0


def test_phase2_immutable_payment_history_reject_reverse_and_concurrency(migrated_conn, seed_ids):
    with migrated_conn.transaction():
        with migrated_conn.cursor() as cur:
            cur.execute(
                "insert into storage.objects (bucket_id, name, owner) values ('tenant-docs', %s, %s);",
                (f"{seed_ids['tenant1_id']}/rev_proof.jpg", seed_ids["tenant1_uid"]),
            )
            _set_jwt(cur, "authenticated", seed_ids["tenant1_uid"], "tenant")
            cur.execute(
                """
                insert into public.payments (
                  owner_id, tenant_id, billing_month, expected_rent, amount_paid, payment_method,
                  transaction_id, screenshot_path, logged_by_user_id, logged_by_role, approval_status
                ) values (%s, %s, '2026-10', 8000, 3000, 'upi', 'TXN-REV-1', %s, %s, 'tenant', 'pending')
                returning id::text;
                """,
                (seed_ids["owner1_uid"], seed_ids["tenant1_id"], f"{seed_ids['tenant1_id']}/rev_proof.jpg", seed_ids["tenant1_uid"]),
            )
            pid = cur.fetchone()[0]

            # Tenant edits within 18-minute window -> appends 'edited' event
            cur.execute(
                "update public.payments set amount_paid = 3500 where id = %s::uuid;",
                (pid,),
            )

            # Owner attacks: silent UPDATE or DELETE -> MUST FAIL; blank-reason reject -> MUST FAIL
            _set_jwt(cur, "authenticated", seed_ids["owner1_uid"], "owner")
            with pytest.raises(psycopg.Error, match="PAYMENT_IMMUTABLE_HISTORY"):
                with migrated_conn.transaction():
                    cur.execute("update public.payments set amount_paid = 1 where id = %s::uuid;", (pid,))
            with pytest.raises(psycopg.Error, match="PAYMENT_DELETE_FORBIDDEN"):
                with migrated_conn.transaction():
                    cur.execute("delete from public.payments where id = %s::uuid;", (pid,))
            with pytest.raises(psycopg.Error, match="PAYMENT_REASON_REQUIRED"):
                with migrated_conn.transaction():
                    cur.execute("select public.owner_review_payment(%s::uuid, 'reject', '   ');", (pid,))

            # Approve payment, then test blank reverse fails, then reverse with reason succeeds
            cur.execute("select public.owner_review_payment(%s::uuid, 'approve', 'Confirmed');", (pid,))
            with pytest.raises(psycopg.Error, match="PAYMENT_REASON_REQUIRED"):
                with migrated_conn.transaction():
                    cur.execute("select public.owner_reverse_payment(%s::uuid, '');", (pid,))

            cur.execute("select public.owner_reverse_payment(%s::uuid, 'UTR bounced by bank');", (pid,))
            cur.execute("select approval_status, reversal_reason from public.payments where id = %s::uuid;", (pid,))
            assert cur.fetchone() == ("reversed", "UTR bounced by bank")

            # Verify full append-only audit trail exists and cannot be updated/deleted
            cur.execute("select event_type, (old_data->>'amount_paid'), (new_data->>'amount_paid') from public.payment_events where payment_id = %s::uuid order by created_at asc;", (pid,))
            ev_rows = cur.fetchall()
            assert [r[0] for r in ev_rows] == ["created", "edited", "approved", "reversed"]
            assert float(ev_rows[1][1]) == 3000.0 and float(ev_rows[1][2]) == 3500.0

            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with migrated_conn.transaction():
                    cur.execute("delete from public.payment_events where payment_id = %s::uuid;", (pid,))

            # Reversed payment unlocks TXN-REV-1 for corrected replacement payment
            _set_jwt(cur, "authenticated", seed_ids["tenant1_uid"], "tenant")
            with pytest.raises(psycopg.Error, match="PAYMENT_ALREADY_REVIEWED"):
                with migrated_conn.transaction():
                    cur.execute("update public.payments set amount_paid = 9999 where id = %s::uuid;", (pid,))
            cur.execute(
                """
                insert into public.payments (
                  owner_id, tenant_id, billing_month, expected_rent, amount_paid, payment_method,
                  transaction_id, screenshot_path, logged_by_user_id, logged_by_role, approval_status, replaces_payment_id
                ) values (%s, %s, '2026-10', 8000, 3500, 'upi', 'TXN-REV-1', %s, %s, 'tenant', 'pending', %s::uuid);
                """,
                (seed_ids["owner1_uid"], seed_ids["tenant1_id"], f"{seed_ids['tenant1_id']}/rev_proof.jpg", seed_ids["tenant1_uid"], pid),
            )

            # Concurrency / idempotency of ensure_monthly_dues repeated invocation
            cur.execute("select public.ensure_monthly_dues(null, %s::uuid, '2026-10');", (seed_ids["tenant1_id"],))
            cur.execute("select public.ensure_monthly_dues(null, %s::uuid, '2026-10');", (seed_ids["tenant1_id"],))


def test_phase2_500_tenants_sql_aggregates_and_pagination(migrated_conn):
    scale_owner_uid = str(uuid.uuid4())
    with migrated_conn.transaction():
        with migrated_conn.cursor() as cur:
            cur.execute(
                "insert into auth.users (id, email, raw_app_meta_data) values (%s, 'scale@example.com', '{\"role\":\"owner\"}'::jsonb);",
                (scale_owner_uid,),
            )
            cur.execute(
                "insert into public.owners (id, owner_code, full_name, property_name, phone, email, email_verified, approval_status, is_active) values (%s, 'OWN-9500', 'Scale Owner', 'Mega Complex', '9500000001', 'scale@example.com', true, 'approved', true);",
                (scale_owner_uid,),
            )
            # 500 active tenants: 450 @ ₹5,000, 50 @ ₹0 (rent_not_set) + 5 vacated before 2026-11
            cur.execute(
                """
                insert into public.tenants (
                  owner_id, tenant_code, full_name, phone, hometown, last_location,
                  aadhaar_number, room_number, occupants_count, monthly_rent, rent_due_day,
                  emergency_contact_name, emergency_contact_phone, approval_status, lifecycle_status, move_in_date
                )
                select
                  %s::uuid,
                  'TEN-SC-' || g::text,
                  'Scale Tenant ' || lpad(g::text, 3, '0'),
                  '8' || lpad(g::text, 9, '0'),
                  'Delhi',
                  'Noida',
                  lpad((100000000000 + g)::text, 12, '0'),
                  lpad(g::text, 3, '0'),
                  1,
                  case when g <= 450 then 5000 else 0 end,
                  5,
                  'Kin',
                  '7' || lpad(g::text, 9, '0'),
                  'approved',
                  'active',
                  '2026-11-01'::date
                from generate_series(1, 500) as g;
                """,
                (scale_owner_uid,),
            )
            cur.execute(
                """
                insert into public.tenants (
                  owner_id, tenant_code, full_name, phone, hometown, last_location,
                  aadhaar_number, room_number, occupants_count, monthly_rent, rent_due_day,
                  emergency_contact_name, emergency_contact_phone, approval_status, lifecycle_status,
                  move_in_date, vacated_at, vacate_date, is_active
                )
                select
                  %s::uuid, 'TEN-VAC-' || g::text, 'Vacated ' || g::text, null, 'A', 'B',
                  '99990000111' || g::text, 'V' || g::text, 1, 5000, 5, 'K', '911122233' || g::text,
                  'approved', 'vacated', '2026-06-01'::date, '2026-09-15 10:00:00+00'::timestamptz, '2026-09-15'::date, false
                from generate_series(1, 5) as g;
                """,
                (scale_owner_uid,),
            )

            # Seed 1,200 approved payments in 2026-11 across those tenants (exceeds 200 / 500 / 1000 limits!)
            cur.execute(
                """
                with t400 as (
                  select id, row_number() over (order by room_number) as rn
                  from public.tenants
                  where owner_id = %s::uuid and lifecycle_status = 'active' and monthly_rent > 0
                  limit 400
                ),
                copies as (select 1 as c union all select 2 union all select 3)
                insert into public.payments (
                  tenant_id, owner_id, billing_month, expected_rent, amount_paid, payment_method,
                  payment_date, transaction_id, logged_by_user_id, logged_by_role, approval_status
                )
                select
                  t.id, %s::uuid, '2026-11', 5000, 1500, 'cash',
                  '2026-11-03'::date, '', %s::uuid, 'owner', 'approved'
                from t400 t cross join copies cp;
                """,
                (scale_owner_uid, scale_owner_uid, scale_owner_uid),
            )

            _set_jwt(cur, "authenticated", scale_owner_uid, "owner")
            cur.execute("select public.get_owner_monthly_summary('2026-11', '', 'all', 50, 0);")
            page1 = cur.fetchone()[0]
            assert page1["total_matched"] == 500
            assert len(page1["tenants"]) == 50
            totals = page1["totals"]
            assert totals["active_tenants"] == 500
            assert totals["rent_not_set_count"] == 50
            assert float(totals["total_expected_month"]) == 450 * 5000.0
            assert float(totals["total_approved_collected_month"]) == 1200 * 1500.0  # 1,800,000 exact!

            # Page 10 (offset 450..499)
            cur.execute("select public.get_owner_monthly_summary('2026-11', '', 'all', 50, 450);")
            page10 = cur.fetchone()[0]
            assert len(page10["tenants"]) == 50
            assert all(r["month_status"] == "rent_not_set" for r in page10["tenants"])

            # Paged payments across 1,200 payments
            cur.execute("select public.get_payments_page(null, '2026-11', 'approved', '', 25, 100);")
            pay_pg = cur.fetchone()[0]
            assert pay_pg["total_count"] == 1200
            assert len(pay_pg["payments"]) == 25

            # Vacated tenants stopped billing at 2026-09 (no 2026-11 dues row)
            cur.execute(
                """
                select count(*) from public.monthly_dues md
                join public.tenants t on t.id = md.tenant_id
                where t.owner_id = %s::uuid and t.lifecycle_status = 'vacated' and md.billing_month > '2026-09';
                """,
                (scale_owner_uid,),
            )
            assert cur.fetchone()[0] == 0


def test_phase3_atomic_onboarding_r04_masking_and_approved_owner_access(migrated_conn, seed_ids):
    tenant2_uid = str(uuid.uuid4())
    owner_t_uid = str(uuid.uuid4())
    owner_t_email = "owner_tenant@example.com"

    with migrated_conn.transaction():
        with migrated_conn.cursor() as cur:
            cur.execute("set local role postgres;")
            cur.execute("select setval('public.tenant_code_seq', 2000, true);")
            cur.execute(
                "insert into auth.users (id, email) values (%s::uuid, 't2@example.com'), (%s::uuid, %s);",
                (tenant2_uid, owner_t_uid, owner_t_email),
            )

    # C17 negative cases: missing consent, unstaged file, or incomplete co-resident must roll back completely
    for bad_sql, bad_args in (
        (
            "select public.submit_tenant_onboarding_atomic(%s::uuid, 'Bad Consent', '10', '9800001001', 't2@example.com', 'Patna', 'Gaya', 'pan', 'ABCDE1234F', 'staging/missing.jpg', null, '', null, 'Kin', 'Bro', '9800001002', 'en', '[]'::jsonb, false, 'v1', 'idem-0');",
            (seed_ids["owner1_uid"],),
        ),
        (
            "select public.submit_tenant_onboarding_atomic(%s::uuid, 'No Stage', '10', '9800001001', 't2@example.com', 'Patna', 'Gaya', 'pan', 'ABCDE1234F', 'staging/not-there.jpg', null, '', null, 'Kin', 'Bro', '9800001002', 'en', '[]'::jsonb, true, 'v1', 'idem-0');",
            (seed_ids["owner1_uid"],),
        ),
    ):
        with pytest.raises(psycopg.Error):
            with migrated_conn.transaction():
                with migrated_conn.cursor() as cur:
                    _set_jwt(cur, "authenticated", tenant2_uid, "tenant", {"owner_id": seed_ids["owner1_uid"]})
                    cur.execute(bad_sql, bad_args)

    # Stage real objects for tenant2_uid in tenant-docs storage.objects
    doc_primary = f"staging/{tenant2_uid}/idem-ok/primary.jpg"
    doc_member = f"staging/{tenant2_uid}/idem-ok/member.jpg"
    with migrated_conn.transaction():
        with migrated_conn.cursor() as cur:
            _set_jwt(cur, "authenticated", tenant2_uid, "tenant", {"owner_id": seed_ids["owner1_uid"]})
            cur.execute(
                "insert into storage.objects (bucket_id, name, owner) values ('tenant-docs', %s, %s::uuid), ('tenant-docs', %s, %s::uuid);",
                (doc_primary, tenant2_uid, doc_member, tenant2_uid),
            )

            # Bad co-resident missing doc rolls back BOTH tenant & member rows atomically
            with pytest.raises(psycopg.Error, match="CO_RESIDENT_REQUIRED"):
                with migrated_conn.transaction():
                    cur.execute(
                        """
                        select public.submit_tenant_onboarding_atomic(
                          %s::uuid, 'Rollback Tenant', '22', '9800001001', 't2@example.com',
                          'Patna', 'Gaya', 'pan', 'ABCDE1234F', %s,
                          null, '', null, 'Kin', 'Bro', '9800001002', 'en',
                          '[{"full_name":"Mem","relation":"Bro","age":20,"id_type":"voter_id","id_number":"VOT12345","id_doc_path":""}]'::jsonb,
                          true, 'v1', 'idem-fail'
                        );
                        """,
                        (seed_ids["owner1_uid"], doc_primary),
                    )

            cur.execute("select count(*) from public.tenants where auth_user_id = %s::uuid;", (tenant2_uid,))
            assert cur.fetchone()[0] == 0

            # Valid atomic onboarding with PAN (R04 non-Aadhaar ID without masked Aadhaar) + co-resident
            cur.execute(
                """
                select (public.submit_tenant_onboarding_atomic(
                  %s::uuid, 'Rohan PAN', '22', '9800001001', 't2@example.com',
                  'Patna', 'Gaya', 'pan', 'ABCDE1234F', %s,
                  null, '', null, 'Kin', 'Bro', '9800001002', 'en',
                  %s::jsonb, true, 'v1', 'idem-ok'
                )).id;
                """,
                (
                    seed_ids["owner1_uid"],
                    doc_primary,
                    json.dumps([{"full_name": "Suresh Mem", "relation": "Brother", "age": 24, "id_type": "voter_id", "id_number": "VOT998877", "id_doc_path": doc_member}]),
                ),
            )
            created_tid = str(cur.fetchone()[0])

            # Retry with same idempotency_key returns SAME tenant ID without duplicating
            cur.execute(
                """
                select (public.submit_tenant_onboarding_atomic(
                  %s::uuid, 'Rohan PAN', '22', '9800001001', 't2@example.com',
                  'Patna', 'Gaya', 'pan', 'ABCDE1234F', %s,
                  null, '', null, 'Kin', 'Bro', '9800001002', 'en',
                  %s::jsonb, true, 'v1', 'idem-ok'
                )).id;
                """,
                (
                    seed_ids["owner1_uid"],
                    doc_primary,
                    json.dumps([{"full_name": "Suresh Mem", "relation": "Brother", "age": 24, "id_type": "voter_id", "id_number": "VOT998877", "id_doc_path": doc_member}]),
                ),
            )
            assert str(cur.fetchone()[0]) == created_tid
            cur.execute("select primary_id_type, primary_id_number, aadhaar_number, consent_accepted_at is not null from public.tenants where id = %s::uuid;", (created_tid,))
            row = cur.fetchone()
            assert row[0] == "pan" and row[1] == "ABCDE1234F" and row[2] is None and row[3] is True

    # Approved Owner1 sees FULL unmasked IDs and ID documents of own tenant & co-residents directly
    with migrated_conn.transaction():
        with migrated_conn.cursor() as cur:
            _set_jwt(cur, "authenticated", seed_ids["owner1_uid"], "owner")
            cur.execute("select primary_id_number, aadhaar_number, primary_id_doc_path from public.tenants where id = %s::uuid;", (created_tid,))
            t_vis = cur.fetchone()
            assert t_vis == ("ABCDE1234F", None, doc_primary)

            cur.execute("select id_number, id_doc_path from public.household_members where tenant_id = %s::uuid;", (created_tid,))
            m_vis = cur.fetchone()
            assert m_vis == ("VOT998877", doc_member)

            cur.execute("select name from storage.objects where bucket_id = 'tenant-docs' and name in (%s, %s);", (doc_primary, doc_member))
            assert {r[0] for r in cur.fetchall()} == {doc_primary, doc_member}

            # Also check Owner1's existing Aadhaar tenant (tenant1_id)
            cur.execute("select aadhaar_number from public.tenants where id = %s::uuid;", (seed_ids["tenant1_id"],))
            assert cur.fetchone()[0] == "123412341234"

    # Different approved owner (Owner2) and pending/unapproved owner CANNOT see Owner1's tenant, member, docs, or reveal RPC
    for outsider_uid in (seed_ids["owner2_uid"], seed_ids["pending_owner_uid"]):
        with migrated_conn.transaction():
            with migrated_conn.cursor() as cur:
                _set_jwt(cur, "authenticated", outsider_uid, "owner")
                cur.execute("select count(*) from public.tenants where owner_id = %s::uuid;", (seed_ids["owner1_uid"],))
                assert cur.fetchone()[0] == 0
                cur.execute("select count(*) from public.household_members where tenant_id = %s::uuid;", (created_tid,))
                assert cur.fetchone()[0] == 0
                cur.execute("select count(*) from storage.objects where bucket_id = 'tenant-docs' and name in (%s, %s);", (doc_primary, doc_member))
                assert cur.fetchone()[0] == 0
                with pytest.raises(psycopg.Error, match="ACCESS_DENIED"):
                    with migrated_conn.transaction():
                        cur.execute("select public.reveal_tenant_sensitive_ids(%s::uuid);", (created_tid,))

    # J01 / D10 masking helper & logged reveal by tenant self + admin audit check
    with migrated_conn.transaction():
        with migrated_conn.cursor() as cur:
            _set_jwt(cur, "authenticated", tenant2_uid, "tenant")
            cur.execute("select public.mask_id_number('123456789012'), public.mask_id_number('ABCDE1234F');")
            assert cur.fetchone() == ("XXXX-XXXX-9012", "******234F")
            cur.execute("select public.reveal_tenant_sensitive_ids(%s::uuid);", (created_tid,))
            rev = cur.fetchone()[0]
            assert rev["primary_id_number"] == "ABCDE1234F"
            assert rev["members"][0]["id_number"] == "VOT998877"

            _set_jwt(cur, "authenticated", seed_ids["admin_uid"], "admin")
            cur.execute("select count(*) from public.sensitive_access_logs where tenant_id = %s::uuid and viewer_user_id = %s::uuid;", (created_tid, tenant2_uid))
            assert cur.fetchone()[0] == 1


def test_phase3_retention_purge_schedule_r02(migrated_conn, seed_ids):
    active_keep_id = str(uuid.uuid4())
    exp_vac_id = str(uuid.uuid4())
    keep_vac_id = str(uuid.uuid4())
    null_ret_vac_id = str(uuid.uuid4())
    exp_del_id = str(uuid.uuid4())
    keep_del_id = str(uuid.uuid4())
    null_res_del_id = str(uuid.uuid4())
    old_abandoned_path = f"staging/{seed_ids['owner1_uid']}/idem-old/abandoned.jpg"
    fresh_staging_path = f"staging/{seed_ids['owner1_uid']}/idem-fresh/recent.jpg"
    ref_staging_path = f"staging/{seed_ids['owner1_uid']}/idem-ref/referenced.jpg"

    with migrated_conn.transaction():
        with migrated_conn.cursor() as cur:
            cur.execute("set local role postgres;")
            cur.execute("select setval('public.tenant_code_seq', 2500, true);")
            cur.execute(
                """
                insert into public.tenants (
                  id, owner_id, full_name, hometown, last_location, aadhaar_number, aadhaar_doc_path,
                  emergency_contact_name, emergency_contact_phone, monthly_rent, approval_status,
                  lifecycle_status, is_active, vacated_at, retention_until, deleted_at, restore_until
                ) values
                  (%s::uuid, %s::uuid, 'Active Kept', 'A', 'B', '111122223331', %s, 'Kin', '9800002000', 5000, 'approved', 'active', true, null, null, null, null),
                  (%s::uuid, %s::uuid, 'Expired Vacated', 'A', 'B', '111122223333', %s, 'Kin', '9800002001', 5000, 'approved', 'active', true, null, null, null, null),
                  (%s::uuid, %s::uuid, 'Fresh Vacated', 'A', 'B', '111122223334', 'keep/vac.jpg', 'Kin', '9800002002', 5000, 'approved', 'vacated', false, now() - interval '10 days', now() + interval '170 days', null, null),
                  (%s::uuid, %s::uuid, 'Null Retention Vacated', 'A', 'B', '111122223337', 'keep/vac_null.jpg', 'Kin', '9800002005', 5000, 'approved', 'vacated', false, now() - interval '200 days', null, null, null),
                  (%s::uuid, %s::uuid, 'Expired Deleted', 'A', 'B', '111122223335', %s, 'Kin', '9800002003', 5000, 'approved', 'deleted', false, null, null, now() - interval '20 days', now() - interval '2 days'),
                  (%s::uuid, %s::uuid, 'Fresh Deleted', 'A', 'B', '111122223336', 'keep/del.jpg', 'Kin', '9800002004', 5000, 'approved', 'deleted', false, null, null, now() - interval '2 days', now() + interval '12 days'),
                  (%s::uuid, %s::uuid, 'Null Restore Deleted', 'A', 'B', '111122223338', 'keep/del_null.jpg', 'Kin', '9800002006', 5000, 'approved', 'deleted', false, null, null, now() - interval '20 days', null);
                """,
                (
                    active_keep_id, seed_ids["owner1_uid"], ref_staging_path,
                    exp_vac_id, seed_ids["owner1_uid"], f"{exp_vac_id}/vac.jpg",
                    keep_vac_id, seed_ids["owner1_uid"],
                    null_ret_vac_id, seed_ids["owner1_uid"],
                    exp_del_id, seed_ids["owner1_uid"], f"{exp_del_id}/del.jpg",
                    keep_del_id, seed_ids["owner1_uid"],
                    null_res_del_id, seed_ids["owner1_uid"],
                ),
            )
            # Log due + payment while active, then vacate cleanly past 6-month retention
            cur.execute("select public.ensure_single_month_due(%s::uuid, %s::uuid, '2026-06');", (exp_vac_id, seed_ids["owner1_uid"]))
            cur.execute(
                "insert into public.payments (tenant_id, owner_id, billing_month, expected_rent, amount_paid, payment_method, logged_by_role, approval_status) values (%s::uuid, %s::uuid, '2026-06', 5000, 5000, 'cash', 'owner', 'approved');",
                (exp_vac_id, seed_ids["owner1_uid"]),
            )
            cur.execute(
                "update public.tenants set lifecycle_status = 'vacated', is_active = false, vacated_at = now() - interval '190 days', retention_until = now() - interval '1 day' where id = %s::uuid;",
                (exp_vac_id,),
            )
            for name in (f"{exp_vac_id}/vac.jpg", f"{exp_del_id}/del.jpg"):
                cur.execute("insert into storage.objects (bucket_id, name) values ('tenant-docs', %s);", (name,))
            # Handoffs, IP limits, lockouts: mix of expired (must purge) and active/recent (MUST NOT purge)
            cur.execute(
                """
                insert into public.oauth_handoffs (id, payload, expires_at) values
                  ('old-h1', '{}'::jsonb, now() - interval '1 hour'),
                  ('keep-h2', '{}'::jsonb, now() + interval '1 hour');
                """
            )
            cur.execute(
                """
                insert into public.auth_ip_rate_limits (ip_key, failures, last_attempt_at) values
                  ('old_ip_h', 5, now() - interval '8 days'),
                  ('recent_ip_h', 2, now() - interval '1 day');
                """
            )
            cur.execute(
                """
                insert into public.auth_lockouts (identifier, consecutive_failures, unlocked_at) values
                  ('old_unlocked', 3, now() - interval '35 days'),
                  ('recent_unlocked', 3, now() - interval '5 days'),
                  ('still_locked', 3, null);
                """
            )
            cur.execute(
                """
                insert into storage.objects (bucket_id, name, created_at) values
                  ('tenant-docs', %s, now() - interval '30 hours'),
                  ('tenant-docs', %s, now() - interval '2 hours'),
                  ('tenant-docs', %s, now() - interval '30 hours');
                """,
                (old_abandoned_path, fresh_staging_path, ref_staging_path),
            )

    # Non-service/non-admin user cannot execute purge_expired_retention_data
    with pytest.raises(psycopg.Error):
        with migrated_conn.transaction():
            with migrated_conn.cursor() as cur:
                _set_jwt(cur, "authenticated", seed_ids["owner1_uid"], "owner")
                cur.execute("select public.purge_expired_retention_data(now());")

    # Dry run is the DEFAULT (single-arg call & p_dry_run=true): previews counts/paths without deleting ANYTHING
    with migrated_conn.transaction():
        with migrated_conn.cursor() as cur:
            _set_jwt(cur, "service_role")
            cur.execute("select public.purge_expired_retention_data(now());")
            dry_summary = cur.fetchone()[0]
            assert dry_summary["dry_run"] is True
            assert dry_summary["purged_vacated_count"] == 1
            assert dry_summary["purged_deleted_count"] == 1
            assert dry_summary["purged_handoffs_count"] >= 1
            assert dry_summary["purged_ip_limits_count"] >= 1
            assert dry_summary["purged_lockouts_count"] >= 1
            assert dry_summary["purged_abandoned_uploads_count"] == 1
            assert old_abandoned_path in dry_summary["abandoned_upload_paths"]
            assert fresh_staging_path not in dry_summary["abandoned_upload_paths"]
            assert ref_staging_path not in dry_summary["abandoned_upload_paths"]

            # Everything still exists in tables after dry run!
            cur.execute(
                "select count(*) from public.tenants where id in (%s::uuid, %s::uuid, %s::uuid, %s::uuid, %s::uuid, %s::uuid, %s::uuid);",
                (active_keep_id, exp_vac_id, keep_vac_id, null_ret_vac_id, exp_del_id, keep_del_id, null_res_del_id),
            )
            assert cur.fetchone()[0] == 7
            cur.execute("select count(*) from public.oauth_handoffs where id in ('old-h1', 'keep-h2');")
            assert cur.fetchone()[0] == 2
            cur.execute("select count(*) from public.auth_ip_rate_limits where ip_key in ('old_ip_h', 'recent_ip_h');")
            assert cur.fetchone()[0] == 2
            cur.execute("select count(*) from public.auth_lockouts where identifier in ('old_unlocked', 'recent_unlocked', 'still_locked');")
            assert cur.fetchone()[0] == 3

    # Explicit apply (p_dry_run = false) deletes ONLY expired rows and preserves all non-expired rows
    with migrated_conn.transaction():
        with migrated_conn.cursor() as cur:
            _set_jwt(cur, "service_role")
            cur.execute("select public.purge_expired_retention_data(now(), false);")
            summary = cur.fetchone()[0]
            assert summary["dry_run"] is False
            assert summary["purged_vacated_count"] == 1
            assert summary["purged_deleted_count"] == 1
            assert summary["purged_handoffs_count"] >= 1
            assert summary["purged_abandoned_uploads_count"] == 1
            assert set(summary["purged_doc_paths"]) >= {f"{exp_vac_id}/vac.jpg", f"{exp_del_id}/del.jpg"}
            assert summary["abandoned_upload_paths"] == [old_abandoned_path]

            cur.execute(
                "select id::text from public.tenants where id in (%s::uuid, %s::uuid, %s::uuid, %s::uuid, %s::uuid, %s::uuid, %s::uuid);",
                (active_keep_id, exp_vac_id, keep_vac_id, null_ret_vac_id, exp_del_id, keep_del_id, null_res_del_id),
            )
            remaining = {r[0] for r in cur.fetchall()}
            # Expired rows are scrubbed, not deleted, so payment history survives.
            assert len(remaining) == 7
            cur.execute("select id::text from public.tenants where lifecycle_status = 'purged';")
            assert {r[0] for r in cur.fetchall()} == {exp_vac_id, exp_del_id}

            cur.execute("select id from public.oauth_handoffs where id in ('old-h1', 'keep-h2');")
            assert [r[0] for r in cur.fetchall()] == ["keep-h2"]
            cur.execute("select ip_key from public.auth_ip_rate_limits where ip_key in ('old_ip_h', 'recent_ip_h');")
            assert [r[0] for r in cur.fetchall()] == ["recent_ip_h"]
            cur.execute("select identifier from public.auth_lockouts where identifier in ('old_unlocked', 'recent_unlocked', 'still_locked') order by identifier;")
            assert [r[0] for r in cur.fetchall()] == ["recent_unlocked", "still_locked"]


def test_0017_internal_ledger_helpers_locked_down(migrated_conn, seed_ids):
    # 0017: effective_rent_record(uuid, date) is revoked from public, anon, authenticated
    for role_args in (("anon", None, None), ("authenticated", seed_ids["owner1_uid"], "owner"), ("authenticated", seed_ids["tenant1_uid"], "tenant")):
        with pytest.raises(psycopg.Error, match="permission denied"):
            with migrated_conn.transaction():
                with migrated_conn.cursor() as cur:
                    _set_jwt(cur, *role_args)
                    cur.execute("select public.effective_rent_record(%s::uuid, current_date);", (seed_ids["tenant1_id"],))

    # ensure_single_month_due rejects other owners / other tenants / wrong owner_id
    with pytest.raises(psycopg.Error, match="ACCESS_DENIED"):
        with migrated_conn.transaction():
            with migrated_conn.cursor() as cur:
                _set_jwt(cur, "authenticated", seed_ids["owner2_uid"], "owner")
                cur.execute("select public.ensure_single_month_due(%s::uuid, %s::uuid, '2026-08');", (seed_ids["tenant1_id"], seed_ids["owner1_uid"]))

    with pytest.raises(psycopg.Error, match="ACCESS_DENIED"):
        with migrated_conn.transaction():
            with migrated_conn.cursor() as cur:
                _set_jwt(cur, "authenticated", seed_ids["tenant2_uid"], "tenant")
                cur.execute("select public.ensure_single_month_due(%s::uuid, %s::uuid, '2026-08');", (seed_ids["tenant1_id"], seed_ids["owner1_uid"]))

    # Tenant calling outside allowed billing month window [-24, +2] fails with PAYMENT_BAD_MONTH
    with pytest.raises(psycopg.Error, match="PAYMENT_BAD_MONTH"):
        with migrated_conn.transaction():
            with migrated_conn.cursor() as cur:
                _set_jwt(cur, "authenticated", seed_ids["tenant1_uid"], "tenant")
                cur.execute("select public.ensure_single_month_due(%s::uuid, %s::uuid, '2099-01');", (seed_ids["tenant1_id"], seed_ids["owner1_uid"]))

    # Assigned approved owner succeeds for their own tenant
    with migrated_conn.transaction():
        with migrated_conn.cursor() as cur:
            _set_jwt(cur, "authenticated", seed_ids["owner1_uid"], "owner")
            cur.execute("select public.ensure_single_month_due(%s::uuid, %s::uuid, '2026-08');", (seed_ids["tenant1_id"], seed_ids["owner1_uid"]))
            assert cur.fetchone()[0] is not None


def test_owner_keeps_access_after_editing_settings(migrated_conn, seed_ids):
    # Owner updates non-identity settings (preferred_language, initial consent, and no-op save)
    # and MUST keep approval_status = 'approved', is_approved_active_owner() = true, and tenant access.
    with migrated_conn.transaction():
        with migrated_conn.cursor() as cur:
            _set_jwt(cur, "authenticated", seed_ids["owner1_uid"], "owner")
            cur.execute(
                """
                update public.owners
                set full_name = full_name,
                    phone = phone,
                    property_name = property_name,
                    property_address = property_address,
                    preferred_language = 'hi',
                    consent_accepted_at = now(),
                    privacy_notice_version = '2026-04-v1'
                where id = %s::uuid
                returning approval_status, preferred_language;
                """,
                (seed_ids["owner1_uid"],),
            )
            status_after, lang_after = cur.fetchone()
            assert status_after == "approved"
            assert lang_after == "hi"

            cur.execute("select public.is_approved_active_owner();")
            assert cur.fetchone()[0] is True

            cur.execute("select count(*) from public.tenants where owner_id = %s::uuid;", (seed_ids["owner1_uid"],))
            assert cur.fetchone()[0] >= 1

            # Trying to submit approval_status directly (old Android bug) is rejected by DB trigger
            with pytest.raises(psycopg.Error, match="OWNER_FORBIDDEN_FIELDS"):
                with migrated_conn.transaction():
                    cur.execute("update public.owners set approval_status = 'pending' where id = %s::uuid;", (seed_ids["owner1_uid"],))




def _as(conn, sql, args=(), role="postgres", uid=None, app=None):
    """Run one statement as a given caller; returns rows or rowcount."""
    with conn.transaction():
        with conn.cursor() as cur:
            if role != "postgres":
                _set_jwt(cur, role, uid, app)
            cur.execute(sql, args)
            rows = cur.fetchall() if cur.description else cur.rowcount
            cur.execute("reset role;")
            return rows


def _new_owner_and_tenant(conn, phone_o, phone_t, idem=""):
    owner, user, tid = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    for uid, role in ((owner, "owner"), (user, "tenant")):
        _as(conn, "insert into auth.users (id, email, raw_app_meta_data) values (%s, %s, %s::jsonb)",
            (uid, f"{uid}@example.com", json.dumps({"role": role})))
    _as(conn, "insert into public.owners (id, owner_code, full_name, property_name, phone, email, approval_status, is_active) "
        "values (%s, %s, 'Owner X', 'Home', %s, %s, 'approved', true)", (owner, f"OWN-T{phone_o}", phone_o, f"{owner}@example.com"))
    _as(conn, """insert into public.tenants (id, owner_id, auth_user_id, full_name, phone, email, room_number, hometown,
          last_location, aadhaar_number, aadhaar_doc_path, secondary_id_type, secondary_id_number, secondary_id_doc_path,
          emergency_contact_name, emergency_contact_relation, emergency_contact_phone, monthly_rent,
          approval_status, idempotency_key)
        values (%s, %s, %s, 'Full Name', %s, %s, '7B', 'Home Town', 'Last Place', '123456789012', %s, 'pan',
          'ABCDE1234F', %s, 'Kin Name', 'Brother', '9600000009', 7000, 'approved', %s)""",
        (tid, owner, user, phone_t, f"{user}@example.com", f"{tid}/id.jpg", f"{tid}/pan.jpg", idem))
    return owner, user, tid


def _file(conn, name, age="0 hours"):
    _as(conn, "insert into storage.objects (bucket_id, name, created_at) values ('tenant-docs', %s, now() - %s::interval)",
        (name, age))


def test_0019_purge_keeps_money_history_and_removes_personal_data(migrated_conn, seed_ids):
    c = migrated_conn
    owner, user, tid = _new_owner_and_tenant(c, "9111100001", "9111100002", idem="k1")
    other_owner, other_user, other = _new_owner_and_tenant(c, "9111100003", "9111100004")
    replaced = f"staging/{user}/old/replaced.jpg"
    member_file = f"{tid}/member.jpg"
    proof = f"{tid}/proof.jpg"
    staged = f"staging/{owner}/k1/extra.jpg"
    foreign = f"{other}/id.jpg"
    for name in (f"{tid}/id.jpg", f"{tid}/pan.jpg", f"{tid}/unlisted.jpg", member_file, proof, staged, foreign):
        _file(c, name)
    _file(c, replaced, "30 days")

    # A replaced staged file must survive the 24h sweep during retention.
    _as(c, "update public.tenants set secondary_id_doc_path = %s where id = %s", (replaced, tid))
    _as(c, "update public.tenants set secondary_id_doc_path = %s where id = %s", (f"{tid}/pan.jpg", tid))
    preview = _as(c, "select public.purge_expired_retention_data(now(), true)", role="service_role")[0][0]
    assert replaced not in preview["abandoned_upload_paths"]

    _as(c, "insert into public.household_members (tenant_id, full_name, relation, id_type, id_number, id_doc_path, status) "
        "values (%s, 'Member', 'Son', 'other', 'M-1234', %s, 'approved')", (tid, member_file))
    _as(c, "insert into public.payments (tenant_id, owner_id, billing_month, expected_rent, amount_paid, payment_method, "
        "transaction_id, screenshot_path, reference_note, logged_by_role) values (%s, %s, "
        "to_char(now(), 'YYYY-MM'), 7000, 7000, 'upi', 'TXN-PURGE-1', %s, 'called me on 9111100002', 'owner')",
        (tid, owner, proof), "authenticated", owner, "owner")
    # A record that points at someone else's file must not get that file deleted.
    _as(c, "update public.tenants set primary_id_doc_path = %s, aadhaar_doc_path = %s where id = %s", (foreign, foreign, tid))
    _as(c, "update public.tenants set lifecycle_status = 'vacated', is_active = false, vacated_at = now() - interval '200 days', "
        "retention_until = now() - interval '1 day' where id = %s", (tid,))

    res = _as(c, "select public.purge_expired_retention_data(now(), false)", role="service_role")[0][0]
    assert {f"{tid}/id.jpg", f"{tid}/pan.jpg", f"{tid}/unlisted.jpg", member_file, proof, staged, replaced} <= set(res["purged_doc_paths"])
    assert foreign not in res["purged_doc_paths"]
    assert user in res["purged_auth_user_ids"]

    row = _as(c, "select full_name, room_number, lifecycle_status, phone, email, aadhaar_number, primary_id_number, "
                 "secondary_id_number, emergency_contact_phone, hometown, auth_user_id from public.tenants where id = %s", (tid,))[0]
    assert row == ("Full Name", "7B", "purged", None, None, None, "", "", None, "", None)
    pay = _as(c, "select amount_paid, transaction_id, screenshot_path, reference_note from public.payments where tenant_id = %s", (tid,))[0]
    assert (float(pay[0]), pay[1], pay[2], pay[3]) == (7000.0, "TXN-PURGE-1", None, "")
    assert _as(c, "select count(*) from public.payment_events where tenant_id = %s and "
                  "(new_data ? 'screenshot_path' or new_data ? 'reference_note')", (tid,))[0][0] == 0
    assert _as(c, "select count(*) from public.payment_events where tenant_id = %s", (tid,))[0][0] >= 1
    assert _as(c, "select count(*) from public.monthly_dues where tenant_id = %s", (tid,))[0][0] >= 1
    assert _as(c, "select count(*) from public.rent_history where tenant_id = %s", (tid,))[0][0] >= 1
    assert _as(c, "select count(*) from public.household_members where tenant_id = %s", (tid,))[0][0] == 0
    # Owner still sees the history; a second run does not purge the row again.
    assert _as(c, "select count(*) from public.payments", (), "authenticated", owner, "owner")[0][0] == 1
    again = _as(c, "select public.purge_expired_retention_data(now(), false)", role="service_role")[0][0]
    assert again["purged_vacated_count"] == 0

    # Nothing was actually removed yet, so everything stays queued for retry.
    assert proof in again["purged_doc_paths"] and user in again["purged_auth_user_ids"]
    state = _as(c, "select public.confirm_retention_deletions('boom')", role="service_role")[0][0]
    assert state["files_pending"] >= 7 and state["logins_pending"] >= 1
    _as(c, "delete from storage.objects where name = any(%s)", (again["purged_doc_paths"],))
    _as(c, "delete from auth.users where id = %s", (user,))
    state = _as(c, "select public.confirm_retention_deletions()", role="service_role")[0][0]
    assert state == {"files_pending": 0, "logins_pending": 0}
    assert _as(c, "select count(*) from storage.objects where name = %s", (foreign,))[0][0] == 1


def test_0019_purge_helpers_are_not_reachable_by_users(migrated_conn, seed_ids):
    c = migrated_conn
    for sql in ("select public.confirm_retention_deletions()",
                "select public.purge_expired_retention_data(now(), false)",
                "select * from public.retention_storage_deletions",
                "select * from public.tenant_doc_refs",
                "select public.get_tenant_ledger_impl(null::uuid, null, null)"):
        with pytest.raises(psycopg.Error, match="permission denied"):
            _as(c, sql, (), "authenticated", seed_ids["owner1_uid"], "owner")
    # Setting the purge flag does not switch the guards off for a normal user.
    with pytest.raises(psycopg.Error):
        with c.transaction():
            with c.cursor() as cur:
                _set_jwt(cur, "authenticated", seed_ids["owner1_uid"], "owner")
                cur.execute("select set_config('app.retention_purge', '1', true)")
                cur.execute("update public.payments set amount_paid = 1")
                assert cur.rowcount == 0
                raise psycopg.DataError("no rows were visible to change")


def test_0019_pending_owner_can_read_but_not_write(migrated_conn, seed_ids):
    c = migrated_conn
    owner, user, tid = _new_owner_and_tenant(c, "9222200001", "9222200002")
    _file(c, f"{tid}/id.jpg")
    who = ("authenticated", owner, "owner")
    status = lambda: _as(c, "select approval_status from public.owners where id = %s", (owner,))[0][0]

    _as(c, "update public.owners set property_name = 'Renamed', property_address = 'New road' where id = %s", (owner,), *who)
    assert status() == "approved"
    _as(c, "update public.owners set full_name = 'New Name' where id = %s", (owner,), *who)
    assert status() == "pending"

    def visible():
        return (_as(c, "select count(*) from public.tenants", (), *who)[0][0],
                _as(c, "select count(*) from storage.objects where name = %s", (f"{tid}/id.jpg",), *who)[0][0])

    assert visible() == (1, 1)
    assert _as(c, "select public.get_tenant_ledger(%s::uuid)", (tid,), *who)[0][0]
    assert _as(c, "select public.reveal_tenant_sensitive_ids(%s::uuid)", (tid,), *who)[0][0]
    assert _as(c, "update public.tenants set room_number = '9' where id = %s", (tid,), *who) == 0
    with pytest.raises(psycopg.Error):
        _as(c, "select public.owner_update_rent(%s::uuid, 1::numeric)", (tid,), *who)

    for blocked in ("update public.owners set approval_status = 'rejected' where id = %s",
                    "update public.owners set approval_status = 'approved', is_active = false where id = %s"):
        _as(c, blocked, (owner,))
        assert visible() == (0, 0)
        for rpc in ("select public.get_tenant_ledger(%s::uuid)", "select public.reveal_tenant_sensitive_ids(%s::uuid)"):
            with pytest.raises(psycopg.Error, match="ACCESS_DENIED"):
                _as(c, rpc, (tid,), *who)
        with pytest.raises(psycopg.Error, match="ACCESS_DENIED"):
            _as(c, "select public.get_payments_page()", (), *who)


def test_0019_owner_cannot_grant_themselves_read_access(migrated_conn, seed_ids):
    c = migrated_conn
    uid = str(uuid.uuid4())
    _as(c, "insert into auth.users (id, email, raw_app_meta_data) values (%s, %s, '{\"role\":\"owner\"}'::jsonb)",
        (uid, f"{uid}@example.com"))
    # Sign up while claiming to be approved already.
    _as(c, "insert into public.owners (id, owner_code, full_name, property_name, phone, email, approval_status, is_active, was_approved) "
        "values (%s, 'OWN-SELF', 'Self', 'Home', '9333300001', %s, 'approved', true, true)",
        (uid, f"{uid}@example.com"), "authenticated", uid, "owner")
    assert _as(c, "select approval_status, was_approved from public.owners where id = %s", (uid,))[0] == ("pending", False)
    _as(c, "update public.owners set was_approved = true where id = %s", (uid,), "authenticated", uid, "owner")
    assert _as(c, "select public.is_owner_read_eligible()", (), "authenticated", uid, "owner")[0][0] is False
    assert _as(c, "select public.is_approved_active_owner()", (), "authenticated", uid, "owner")[0][0] is False


def test_0019_keeps_the_inactive_tenant_status(migrated_conn, seed_ids):
    c = migrated_conn
    _, _, tid = _new_owner_and_tenant(c, "9444400001", "9444400002")
    for value in ("inactive", "active"):
        assert _as(c, "update public.tenants set lifecycle_status = %s where id = %s", (value, tid), role="service_role") == 1
