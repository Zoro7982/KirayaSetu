-- KirayaSetu 0013: fixes for forged payments, tenant tampering and missing grants.
-- Try on a staging project first.
begin;

-- 1. Table access, stated explicitly (row level security still applies)
grant usage on schema public to authenticated, service_role;
grant select, insert, update, delete on public.owners, public.tenants, public.household_members,
  public.payments, public.rent_history to authenticated;
grant select, insert on public.notifications to authenticated;
revoke update on public.notifications from authenticated;
grant update (is_read) on public.notifications to authenticated;
grant select, update on public.admins to authenticated;
grant select on public.auth_lockouts to authenticated;
grant all on public.owners, public.tenants, public.household_members, public.payments,
  public.rent_history, public.notifications, public.admins, public.auth_lockouts,
  public.oauth_handoffs to service_role;
grant usage on all sequences in schema public to authenticated, service_role;

-- 2. Tenants can no longer overwrite stored files
drop policy if exists tenant_docs_self_update on storage.objects;

-- 3. Every tenant-logged payment waits for the owner
create or replace function public.guard_tenant_payment()
returns trigger language plpgsql set search_path = '' as $$
declare
  v_this_month date := date_trunc('month', now() at time zone 'Asia/Kolkata')::date;
begin
  if coalesce(auth.jwt() -> 'app_metadata' ->> 'role', '') <> 'tenant' then
    return new;
  end if;

  if tg_op = 'INSERT' then
    select t.monthly_rent into new.expected_rent from public.tenants t where t.id = new.tenant_id;
    if new.billing_month !~ '^\d{4}-(0[1-9]|1[0-2])$' then
      raise exception 'PAYMENT_BAD_MONTH';
    end if;
    if to_date(new.billing_month, 'YYYY-MM') not between v_this_month - interval '24 months'
                                                     and v_this_month + interval '2 months' then
      raise exception 'PAYMENT_BAD_MONTH';
    end if;
  else
    new.expected_rent := old.expected_rent;
    new.billing_month := old.billing_month;
  end if;

  if new.payment_method <> 'cash' and not exists (
       select 1 from storage.objects o
       where o.bucket_id = 'tenant-docs' and o.name = new.screenshot_path
         and o.name like new.tenant_id::text || '/%') then
    raise exception 'PAYMENT_PROOF_MISSING';
  end if;

  new.approval_status := 'pending';
  return new;
end $$;
-- "zz" makes it run after the existing payment guard
drop trigger if exists trg_zz_guard_tenant_payment on public.payments;
create trigger trg_zz_guard_tenant_payment before insert or update on public.payments
  for each row execute function public.guard_tenant_payment();

create unique index if not exists uq_payments_owner_txn
  on public.payments (owner_id, lower(btrim(transaction_id)))
  where btrim(transaction_id) <> '' and approval_status <> 'rejected';

-- 4. Tenants may change only listed profile columns
create or replace function public.guard_tenant_columns()
returns trigger language plpgsql set search_path = '' as $$
declare
  v_allowed text[] := array['full_name','room_number','hometown','last_location','aadhaar_number',
    'aadhaar_doc_path','secondary_id_type','secondary_id_number','secondary_id_doc_path',
    'emergency_contact_name','emergency_contact_relation','emergency_contact_phone',
    'preferred_language','vacate_date','vacate_reason','vacate_requested_by',
    'vacate_requested_at','updated_at'];
begin
  if coalesce(auth.jwt() -> 'app_metadata' ->> 'role', '') <> 'tenant' then
    return new;
  end if;
  -- the co-resident counter trigger updates this one from inside the database
  if pg_trigger_depth() > 1 then
    v_allowed := v_allowed || 'occupants_count'::text;
  end if;
  if (to_jsonb(new) - v_allowed) is distinct from (to_jsonb(old) - v_allowed) then
    raise exception 'TENANT_FORBIDDEN_FIELDS';
  end if;
  return new;
end $$;
-- "trg_a..." runs before the existing guard, which may itself reset approval_status
drop trigger if exists trg_a_guard_tenant_columns on public.tenants;
create trigger trg_a_guard_tenant_columns before update on public.tenants
  for each row execute function public.guard_tenant_columns();

-- On sign-up the database, not the app, decides whether the email is verified
create or replace function public.guard_tenant_insert()
returns trigger language plpgsql security definer set search_path = '' as $$
begin
  if coalesce(auth.jwt() -> 'app_metadata' ->> 'role', '') = 'tenant' then
    new.email_verified := exists (select 1 from auth.users u where u.id = auth.uid()
      and u.email_confirmed_at is not null and lower(u.email) = lower(new.email));
    new.occupants_count := 1;
  end if;
  return new;
end $$;
drop trigger if exists trg_guard_tenant_insert on public.tenants;
create trigger trg_guard_tenant_insert before insert on public.tenants
  for each row execute function public.guard_tenant_insert();

-- 5. Approved co-residents cannot be rewritten or removed by the tenant
create or replace function public.guard_approved_member()
returns trigger language plpgsql set search_path = '' as $$
declare
  v_locked text[] := array['tenant_id','full_name','relation','age','phone','id_type',
    'id_number','id_doc_path','is_active'];
  k text;
begin
  if coalesce(auth.jwt() -> 'app_metadata' ->> 'role', '') = 'tenant'
     and old.status in ('approved','pending_edit','pending_remove') then
    if new.status not in ('pending_edit','pending_remove') then
      raise exception 'MEMBER_LOCKED';
    end if;
    foreach k in array v_locked loop
      if to_jsonb(new) -> k is distinct from to_jsonb(old) -> k then
        raise exception 'MEMBER_LOCKED';
      end if;
    end loop;
  end if;
  return new;
end $$;
drop trigger if exists trg_a_guard_approved_member on public.household_members;
create trigger trg_a_guard_approved_member before update on public.household_members
  for each row execute function public.guard_approved_member();

commit;
