-- KirayaSetu 0019
-- 1) Retention purge removes IDs, files and contacts but keeps name, room, amounts and dates.
-- 2) Replaced files are tracked; file and login deletions are retried until confirmed.
-- 3) A previously approved owner keeps read-only access while pending re-approval.
--    Property name/address edits no longer reset approval.

begin;

-- =====================================================================
-- 1. OWNER READ ACCESS WHILE PENDING
-- =====================================================================

alter table public.owners add column if not exists was_approved boolean not null default false;
update public.owners set was_approved = true where approval_status = 'approved';

-- Derived from status only, so a value sent by the client is always ignored.
create or replace function public.set_owner_was_approved()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  new.was_approved := case
    when new.approval_status = 'approved' then true
    when new.approval_status = 'rejected' then false
    when tg_op = 'UPDATE' then old.was_approved
    else false
  end;
  return new;
end;
$$;
drop trigger if exists trg_zz_owner_was_approved on public.owners;
create trigger trg_zz_owner_was_approved
  before insert or update on public.owners
  for each row execute function public.set_owner_was_approved();

-- A new owner always starts as pending, whatever the client sends.
create or replace function public.guard_owner_insert()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  if coalesce((select auth.jwt()) -> 'app_metadata' ->> 'role', '') = 'owner' then
    new.approval_status := 'pending';
    new.approval_note := '';
    new.approved_at := null;
    new.approved_by := null;
  end if;
  return new;
end;
$$;
drop trigger if exists trg_a_guard_owner_insert on public.owners;
create trigger trg_a_guard_owner_insert
  before insert on public.owners
  for each row execute function public.guard_owner_insert();

create or replace function public.is_owner_read_eligible()
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select exists (
    select 1 from public.owners o
    where o.id = (select auth.uid())
      and o.is_active = true
      and (o.approval_status = 'approved' or (o.approval_status = 'pending' and o.was_approved))
  );
$$;
revoke all on function public.is_owner_read_eligible() from public, anon;
grant execute on function public.is_owner_read_eligible() to authenticated, service_role;

create or replace function public.guard_owner_update()
returns trigger
language plpgsql
set search_path = ''
as $$
declare
  v_role text;
begin
  v_role := coalesce((select auth.jwt()) -> 'app_metadata' ->> 'role', '');

  if v_role = 'owner' then
    if new.id is distinct from old.id
      or new.owner_code is distinct from old.owner_code
      or new.approval_status is distinct from old.approval_status
      or new.approval_note is distinct from old.approval_note
      or new.approved_at is distinct from old.approved_at
      or new.approved_by is distinct from old.approved_by
      or new.is_active is distinct from old.is_active
      or new.email is distinct from old.email
      or new.email_verified is distinct from old.email_verified
      or new.auth_provider is distinct from old.auth_provider
    then
      raise exception 'OWNER_FORBIDDEN_FIELDS: Only Admin can modify owner approval, active, or verification status.';
    end if;

    if old.consent_accepted_at is not null and new.consent_accepted_at is distinct from old.consent_accepted_at then
      raise exception 'OWNER_FORBIDDEN_FIELDS: Consent timestamp cannot be altered.';
    end if;

    if new.full_name is distinct from old.full_name
      or new.phone is distinct from old.phone
    then
      new.approval_status := 'pending';
      new.approval_note := '';
      new.approved_at := null;
      new.approved_by := null;
    end if;
  end if;

  return new;
end;
$$;

drop policy if exists tenants_select_owner on public.tenants;
create policy tenants_select_owner on public.tenants
  for select to authenticated
  using (
    ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and public.is_owner_read_eligible()
    and owner_id = (select auth.uid())
  );

drop policy if exists payments_select_owner on public.payments;
create policy payments_select_owner on public.payments
  for select to authenticated
  using (
    ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and public.is_owner_read_eligible()
    and owner_id = (select auth.uid())
  );

drop policy if exists rent_history_select_owner on public.rent_history;
create policy rent_history_select_owner on public.rent_history
  for select to authenticated
  using (
    ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and public.is_owner_read_eligible()
    and owner_id = (select auth.uid())
  );

drop policy if exists monthly_dues_select_owner on public.monthly_dues;
create policy monthly_dues_select_owner on public.monthly_dues
  for select to authenticated
  using (
    ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and public.is_owner_read_eligible()
    and owner_id = (select auth.uid())
  );

drop policy if exists payment_events_select_owner on public.payment_events;
create policy payment_events_select_owner on public.payment_events
  for select to authenticated
  using (
    ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and public.is_owner_read_eligible()
    and owner_id = (select auth.uid())
  );

drop policy if exists hm_select_owner on public.household_members;
create policy hm_select_owner on public.household_members
  for select to authenticated
  using (
    ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and public.is_owner_read_eligible()
    and exists (select 1 from public.tenants t where t.id = household_members.tenant_id and t.owner_id = (select auth.uid()))
  );

drop policy if exists tenant_docs_owner_select on storage.objects;
create policy tenant_docs_owner_select on storage.objects
  for select to authenticated
  using (
    bucket_id = 'tenant-docs'
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and public.is_owner_read_eligible()
    and (
      exists (
        select 1 from public.tenants t
        where t.owner_id = (select auth.uid())
          and (
            t.id::text = (storage.foldername(name))[1]
            or t.primary_id_doc_path = storage.objects.name
            or t.aadhaar_doc_path = storage.objects.name
            or t.secondary_id_doc_path = storage.objects.name
          )
      )
      or exists (
        select 1
        from public.household_members hm
        join public.tenants t on t.id = hm.tenant_id
        where t.owner_id = (select auth.uid())
          and (
            hm.id_doc_path = storage.objects.name
            or (hm.pending_payload ->> 'id_doc_path') = storage.objects.name
          )
      )
      or exists (
        select 1
        from public.payments p
        where p.owner_id = (select auth.uid())
          and p.screenshot_path = storage.objects.name
      )
    )
  );

create or replace function public.reveal_tenant_sensitive_ids(p_tenant_id uuid)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_role text;
  v_uid uuid;
  v_t public.tenants;
  v_members jsonb;
begin
  v_role := coalesce((select auth.jwt()) -> 'app_metadata' ->> 'role', '');
  v_uid := (select auth.uid());

  select * into v_t from public.tenants where id = p_tenant_id;
  if v_t.id is null then
    raise exception 'TENANT_NOT_FOUND';
  end if;

  if v_role = 'admin' then
    null;
  elsif v_role = 'owner' then
    if not public.is_owner_read_eligible() or v_t.owner_id <> v_uid then
      raise exception 'ACCESS_DENIED: Approved owner access required for this tenant.';
    end if;
  elsif v_role = 'tenant' then
    if v_t.auth_user_id <> v_uid then
      raise exception 'ACCESS_DENIED: You can only view your own IDs.';
    end if;
  else
    raise exception 'ACCESS_DENIED';
  end if;

  insert into public.sensitive_access_logs (viewer_user_id, viewer_role, tenant_id, scope)
  values (v_uid, v_role, p_tenant_id, 'id_reveal');

  select coalesce(
    jsonb_agg(
      jsonb_build_object(
        'id', hm.id,
        'full_name', hm.full_name,
        'id_type', hm.id_type,
        'id_number', hm.id_number,
        'id_doc_path', hm.id_doc_path,
        'pending_id_number', coalesce(hm.pending_payload ->> 'id_number', '')
      )
      order by hm.created_at asc
    ),
    '[]'::jsonb
  )
  into v_members
  from public.household_members hm
  where hm.tenant_id = p_tenant_id
    and hm.is_active = true;

  return jsonb_build_object(
    'tenant_id', v_t.id,
    'primary_id_type', v_t.primary_id_type,
    'primary_id_number', coalesce(nullif(v_t.primary_id_number, ''), v_t.aadhaar_number, ''),
    'aadhaar_number', coalesce(v_t.aadhaar_number, ''),
    'secondary_id_type', coalesce(v_t.secondary_id_type, ''),
    'secondary_id_number', coalesce(v_t.secondary_id_number, ''),
    'members', v_members
  );
end;
$$;

alter function public.get_tenant_ledger(uuid, text, timestamptz) rename to get_tenant_ledger_impl;
revoke all on function public.get_tenant_ledger_impl(uuid, text, timestamptz) from public, anon, authenticated, service_role;

create function public.get_tenant_ledger(p_tenant_id uuid, p_month text default null, p_as_of_ts timestamptz default null)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
begin
  if coalesce((select auth.jwt()) -> 'app_metadata' ->> 'role', '') = 'owner'
     and not public.is_owner_read_eligible() then
    raise exception 'ACCESS_DENIED: Owner account is not active.';
  end if;
  return public.get_tenant_ledger_impl(p_tenant_id, p_month, p_as_of_ts);
end;
$$;
revoke all on function public.get_tenant_ledger(uuid, text, timestamptz) from public, anon;
grant execute on function public.get_tenant_ledger(uuid, text, timestamptz) to authenticated, service_role;

alter function public.get_owner_monthly_summary(text, text, text, integer, integer, timestamptz, uuid) rename to get_owner_monthly_summary_impl;
revoke all on function public.get_owner_monthly_summary_impl(text, text, text, integer, integer, timestamptz, uuid) from public, anon, authenticated, service_role;

create function public.get_owner_monthly_summary(p_month text default null, p_search text default '', p_status text default 'all', p_limit integer default 50, p_offset integer default 0, p_as_of_ts timestamptz default null, p_owner_id uuid default null)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
begin
  if coalesce((select auth.jwt()) -> 'app_metadata' ->> 'role', '') = 'owner'
     and not public.is_owner_read_eligible() then
    raise exception 'ACCESS_DENIED: Owner account is not active.';
  end if;
  return public.get_owner_monthly_summary_impl(p_month, p_search, p_status, p_limit, p_offset, p_as_of_ts, p_owner_id);
end;
$$;
revoke all on function public.get_owner_monthly_summary(text, text, text, integer, integer, timestamptz, uuid) from public, anon;
grant execute on function public.get_owner_monthly_summary(text, text, text, integer, integer, timestamptz, uuid) to authenticated, service_role;

alter function public.get_payments_page(uuid, text, text, text, integer, integer) rename to get_payments_page_impl;
revoke all on function public.get_payments_page_impl(uuid, text, text, text, integer, integer) from public, anon, authenticated, service_role;

create function public.get_payments_page(p_tenant_id uuid default null, p_month text default null, p_status text default 'all', p_search text default '', p_limit integer default 25, p_offset integer default 0)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
begin
  if coalesce((select auth.jwt()) -> 'app_metadata' ->> 'role', '') = 'owner'
     and not public.is_owner_read_eligible() then
    raise exception 'ACCESS_DENIED: Owner account is not active.';
  end if;
  return public.get_payments_page_impl(p_tenant_id, p_month, p_status, p_search, p_limit, p_offset);
end;
$$;
revoke all on function public.get_payments_page(uuid, text, text, text, integer, integer) from public, anon;
grant execute on function public.get_payments_page(uuid, text, text, text, integer, integer) to authenticated, service_role;

-- =====================================================================
-- 2. RETENTION PURGE
-- =====================================================================

-- True only inside the purge function (which runs as the function owner).
create or replace function public.in_retention_purge()
returns boolean
language sql
stable
set search_path = ''
as $$
  select coalesce(current_setting('app.retention_purge', true), '') = '1'
     and current_user not in ('anon', 'authenticated');
$$;

create or replace function public.guard_payment_write()
returns trigger
language plpgsql
set search_path = ''
as $$
declare
  v_role text;
  v_uid uuid;
  v_t public.tenants;
  v_due public.monthly_dues;
begin
  if public.in_retention_purge() then
    return case when tg_op = 'DELETE' then old else new end;
  end if;
  v_role := coalesce((select auth.jwt()) -> 'app_metadata' ->> 'role', '');
  v_uid := (select auth.uid());

  if tg_op = 'DELETE' then
    if not exists (select 1 from public.tenants t where t.id = old.tenant_id) then
      return old;
    end if;
    if current_setting('app.allow_payment_delete', true) = '1' then
      return old;
    end if;
    raise exception 'PAYMENT_DELETE_FORBIDDEN: Payments cannot be deleted; reject pending or reverse approved payments with a reason.';
  end if;

  if tg_op = 'INSERT' then
    select * into v_t from public.tenants where id = new.tenant_id;
    if v_t.id is null or v_t.owner_id is distinct from new.owner_id then
      raise exception 'PAYMENT_INVALID_TENANT: Tenant does not belong to this owner.';
    end if;
    if v_t.lifecycle_status <> 'active' then
      raise exception 'PAYMENT_TENANT_INACTIVE: Payments cannot be logged for vacated or deleted tenants.';
    end if;
    if new.billing_month is null or new.billing_month !~ '^[0-9]{4}-(0[1-9]|1[0-2])$' then
      raise exception 'PAYMENT_BAD_MONTH: Billing month must be YYYY-MM.';
    end if;

    -- Populate immutable expected_rent from monthly_dues snapshot
    v_due := public.ensure_single_month_due(new.tenant_id, new.owner_id, new.billing_month);
    new.expected_rent := v_due.expected_rent;
    new.payment_date := coalesce(new.payment_date, public.ks_date_ist(now()));
    new.created_at := now();
    new.editable_until := new.created_at + interval '18 minutes';
    new.reversed_by := null;
    new.reversed_at := null;
    new.reversal_reason := '';

    if v_role = 'tenant' then
      new.logged_by_role := 'tenant';
      new.logged_by_user_id := v_uid;
      new.reviewed_by := null;
      new.reviewed_at := null;
      new.review_note := '';
      if new.payment_method = 'cash' then
        new.transaction_id := '';
        new.screenshot_path := null;
      else
        if length(trim(coalesce(new.transaction_id, ''))) = 0 then
          raise exception 'PAYMENT_TXN_ID_REQUIRED: Transaction ID is required for non-cash payments.';
        end if;
        if length(trim(coalesce(new.screenshot_path, ''))) = 0 then
          raise exception 'PAYMENT_SCREENSHOT_REQUIRED: Payment screenshot is required for non-cash payments.';
        end if;
      end if;
      new.approval_status := 'pending';
    elsif v_role in ('owner', 'admin') then
      new.logged_by_role := case when v_role = 'admin' then 'owner' else v_role end;
      new.logged_by_user_id := coalesce(v_uid, new.logged_by_user_id);
      new.approval_status := 'approved';
      new.reviewed_by := case when v_role = 'admin' then null else v_uid end;
      new.reviewed_at := now();
      if new.payment_method = 'cash' then
        new.transaction_id := '';
        new.screenshot_path := null;
      end if;
    end if;
    return new;
  end if;

  if tg_op = 'UPDATE' then
    if new.id is distinct from old.id
      or new.tenant_id is distinct from old.tenant_id
      or new.owner_id is distinct from old.owner_id
      or new.billing_month is distinct from old.billing_month
      or new.expected_rent is distinct from old.expected_rent
      or new.created_at is distinct from old.created_at
      or new.editable_until is distinct from old.editable_until
      or new.logged_by_user_id is distinct from old.logged_by_user_id
      or new.logged_by_role is distinct from old.logged_by_role
    then
      raise exception 'PAYMENT_IMMUTABLE_METADATA: Cannot alter payment identity, month, rent snapshot, or lock timestamp.';
    end if;

    if current_setting('app.payment_rpc', true) = '1' then
      -- Trusted state transition only: payload money fields must stay untouched
      if new.amount_paid is distinct from old.amount_paid
         or new.payment_method is distinct from old.payment_method
         or new.payment_date is distinct from old.payment_date
         or new.transaction_id is distinct from old.transaction_id
         or new.screenshot_path is distinct from old.screenshot_path
         or new.reference_note is distinct from old.reference_note
      then
        raise exception 'PAYMENT_IMMUTABLE_HISTORY: Logged payment amounts and details cannot be overwritten.';
      end if;
      new.last_edited_by_role := coalesce(nullif(v_role, ''), 'owner');
      new.last_edited_at := now();
      return new;
    end if;

    if v_role in ('owner', 'admin') then
      raise exception 'PAYMENT_IMMUTABLE_HISTORY: Payments cannot be edited silently; reject pending or reverse approved payments with a reason.';
    end if;

    -- Tenant 18-minute edit window (only while still pending)
    if old.approval_status <> 'pending' then
      raise exception 'PAYMENT_ALREADY_REVIEWED: Reviewed payment cannot be edited.';
    end if;
    if now() > old.editable_until then
      raise exception 'PAYMENT_EDIT_WINDOW_EXPIRED: 18 minutes edit window has ended. Only owner can review or reverse this payment.';
    end if;
    if old.logged_by_user_id is distinct from v_uid then
      raise exception 'PAYMENT_NOT_CREATOR: You can only edit payments you logged within 18 minutes.';
    end if;
    if new.reviewed_by is distinct from old.reviewed_by
      or new.reviewed_at is distinct from old.reviewed_at
      or new.review_note is distinct from old.review_note
      or new.reversed_by is distinct from old.reversed_by
      or new.reversed_at is distinct from old.reversed_at
      or new.reversal_reason is distinct from old.reversal_reason
    then
      raise exception 'PAYMENT_FORBIDDEN_REVIEW_FIELDS: Only owner can review or reverse payments.';
    end if;

    if new.payment_method = 'cash' then
      new.transaction_id := '';
      new.screenshot_path := null;
    else
      if length(trim(coalesce(new.transaction_id, ''))) = 0 then
        raise exception 'PAYMENT_TXN_ID_REQUIRED: Transaction ID is required for non-cash payments.';
      end if;
      if length(trim(coalesce(new.screenshot_path, ''))) = 0 then
        raise exception 'PAYMENT_SCREENSHOT_REQUIRED: Payment screenshot is required for non-cash payments.';
      end if;
    end if;
    new.approval_status := 'pending';
    new.last_edited_by_role := 'tenant';
    new.last_edited_at := now();
    return new;
  end if;

  return new;
end;
$$;

create or replace function public.guard_payment_events_append_only()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  if public.in_retention_purge() then
    return case when tg_op = 'DELETE' then old else new end;
  end if;
  if tg_op = 'DELETE' and not exists (select 1 from public.tenants t where t.id = old.tenant_id) then
    return old;
  end if;
  raise exception 'PAYMENT_EVENTS_IMMUTABLE: Payment history is append-only.';
end;
$$;

create or replace function public.log_payment_event()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_role text;
  v_uid uuid;
  v_event text;
  v_reason text := '';
  v_old_json jsonb := null;
  v_new_json jsonb;
begin
  if public.in_retention_purge() then
    return new;
  end if;
  v_role := coalesce(nullif((select auth.jwt()) -> 'app_metadata' ->> 'role', ''), new.logged_by_role, 'owner');
  v_uid := (select auth.uid());

  v_new_json := jsonb_build_object(
    'amount_paid', new.amount_paid,
    'payment_method', new.payment_method,
    'payment_date', new.payment_date,
    'billing_month', new.billing_month,
    'expected_rent', new.expected_rent,
    'transaction_id', new.transaction_id,
    'screenshot_path', new.screenshot_path,
    'reference_note', new.reference_note,
    'approval_status', new.approval_status
  );

  if tg_op = 'INSERT' then
    v_event := 'created';
  else
    v_old_json := jsonb_build_object(
      'amount_paid', old.amount_paid,
      'payment_method', old.payment_method,
      'payment_date', old.payment_date,
      'billing_month', old.billing_month,
      'expected_rent', old.expected_rent,
      'transaction_id', old.transaction_id,
      'screenshot_path', old.screenshot_path,
      'reference_note', old.reference_note,
      'approval_status', old.approval_status
    );
    if new.approval_status = 'reversed' and old.approval_status is distinct from 'reversed' then
      v_event := 'reversed';
      v_reason := coalesce(new.reversal_reason, '');
    elsif new.approval_status = 'rejected' and old.approval_status is distinct from 'rejected' then
      v_event := 'rejected';
      v_reason := coalesce(new.review_note, '');
    elsif new.approval_status = 'approved' and old.approval_status is distinct from 'approved' then
      v_event := 'approved';
      v_reason := coalesce(new.review_note, '');
    else
      v_event := 'edited';
    end if;
  end if;

  insert into public.payment_events (
    payment_id, tenant_id, owner_id, event_type, actor_user_id, actor_role, reason, old_data, new_data
  ) values (
    new.id, new.tenant_id, new.owner_id, v_event, v_uid, v_role, v_reason, v_old_json, v_new_json
  );
  return new;
end;
$$;

create or replace function public.sync_tenant_primary_id()
returns trigger
language plpgsql
set search_path = ''
as $$
declare
  v_type text;
  v_num text;
  v_digits text;
  v_doc text;
begin
  if public.in_retention_purge() then
    return new;
  end if;
  v_type := lower(btrim(coalesce(nullif(new.primary_id_type, ''), 'aadhaar')));
  new.primary_id_type := v_type;

  if v_type = 'aadhaar' then
    v_num := coalesce(nullif(btrim(new.primary_id_number), ''), btrim(coalesce(new.aadhaar_number, '')));
    v_digits := regexp_replace(v_num, '[^0-9]', '', 'g');
    if v_digits !~ '^[0-9]{12}$' then
      raise exception 'INVALID_PRIMARY_ID: A valid 12-digit Aadhaar number is required.';
    end if;
    new.aadhaar_number := v_digits;
    new.primary_id_number := v_digits;
    v_doc := coalesce(nullif(btrim(new.primary_id_doc_path), ''), nullif(btrim(new.aadhaar_doc_path), ''));
    new.primary_id_doc_path := v_doc;
    new.aadhaar_doc_path := v_doc;
  else
    v_num := regexp_replace(btrim(coalesce(new.primary_id_number, '')), '\s+', ' ', 'g');
    if length(v_num) < 4 then
      raise exception 'INVALID_PRIMARY_ID: Enter a valid ID number (minimum 4 characters).';
    end if;
    new.primary_id_number := v_num;
    -- Clear aadhaar_number when primary ID is a non-Aadhaar ID unless caller explicitly keeps valid 12 digits
    if new.aadhaar_number is not null and new.aadhaar_number !~ '^[0-9]{12}$' then
      new.aadhaar_number := null;
    end if;
    if tg_op = 'INSERT' and coalesce(btrim(new.aadhaar_number), '') = '' then
      new.aadhaar_number := null;
    elsif tg_op = 'UPDATE' and new.primary_id_type is distinct from old.primary_id_type then
      new.aadhaar_number := null;
      new.aadhaar_doc_path := null;
    end if;
    v_doc := nullif(btrim(coalesce(new.primary_id_doc_path, new.aadhaar_doc_path, '')), '');
    new.primary_id_doc_path := v_doc;
    if tg_op = 'INSERT' and new.aadhaar_number is null then
      new.aadhaar_doc_path := null;
    end if;
  end if;

  return new;
end;
$$;

alter table public.tenants add column if not exists purged_at timestamptz;
alter table public.tenants alter column emergency_contact_phone drop not null;
do $$
declare c text;
begin
  for c in select conname from pg_constraint
    where conrelid = 'public.tenants'::regclass and contype = 'c'
      and pg_get_constraintdef(oid) ilike '%lifecycle_status%'
      and pg_get_constraintdef(oid) ilike '%vacated%'
      and pg_get_constraintdef(oid) ilike '%deleted%'
  loop execute format('alter table public.tenants drop constraint %I', c); end loop;
end $$;
alter table public.tenants add constraint tenants_lifecycle_status_check
  check (lifecycle_status in ('active', 'vacated', 'deleted', 'inactive', 'purged'));

-- Paths that were replaced or removed, so they can be deleted with the tenant.
create table if not exists public.tenant_replaced_docs (
  path text not null,
  tenant_id uuid not null references public.tenants(id) on delete cascade,
  replaced_at timestamptz not null default now(),
  primary key (tenant_id, path)
);
create table if not exists public.retention_storage_deletions (
  path text primary key,
  attempts integer not null default 0,
  last_error text,
  created_at timestamptz not null default now(),
  last_attempted_at timestamptz,
  deleted_at timestamptz
);
create table if not exists public.retention_auth_deletions (
  user_id uuid primary key,
  attempts integer not null default 0,
  last_error text,
  created_at timestamptz not null default now(),
  last_attempted_at timestamptz,
  deleted_at timestamptz
);
alter table public.tenant_replaced_docs enable row level security;
alter table public.retention_storage_deletions enable row level security;
alter table public.retention_auth_deletions enable row level security;
revoke all on public.tenant_replaced_docs, public.retention_storage_deletions, public.retention_auth_deletions
  from public, anon, authenticated;
grant all on public.tenant_replaced_docs, public.retention_storage_deletions, public.retention_auth_deletions
  to service_role;

create or replace function public.track_replaced_docs()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_old jsonb := to_jsonb(old);
  v_new jsonb := case when tg_op = 'UPDATE' then to_jsonb(new) else '{}'::jsonb end;
  v_tenant uuid;
  v_key text;
  v_path text;
begin
  if public.in_retention_purge() then
    return null;
  end if;
  v_tenant := case when tg_table_name = 'tenants' then (v_old ->> 'id')::uuid else (v_old ->> 'tenant_id')::uuid end;
  if not exists (select 1 from public.tenants t where t.id = v_tenant) then
    return null;
  end if;
  foreach v_key in array array['primary_id_doc_path', 'aadhaar_doc_path', 'secondary_id_doc_path',
                               'id_doc_path', 'screenshot_path', 'pending_id_doc_path'] loop
    if v_key = 'pending_id_doc_path' then
      v_path := v_old -> 'pending_payload' ->> 'id_doc_path';
      if v_path is not distinct from (v_new -> 'pending_payload' ->> 'id_doc_path') then continue; end if;
    else
      v_path := v_old ->> v_key;
      if v_path is not distinct from (v_new ->> v_key) then continue; end if;
    end if;
    if coalesce(v_path, '') <> '' then
      insert into public.tenant_replaced_docs (path, tenant_id) values (v_path, v_tenant)
      on conflict do nothing;
    end if;
  end loop;
  return null;
end;
$$;
revoke all on function public.track_replaced_docs() from public, anon, authenticated;

drop trigger if exists trg_track_replaced_docs on public.tenants;
create trigger trg_track_replaced_docs after update on public.tenants
  for each row execute function public.track_replaced_docs();
drop trigger if exists trg_track_replaced_docs on public.household_members;
create trigger trg_track_replaced_docs after update or delete on public.household_members
  for each row execute function public.track_replaced_docs();
drop trigger if exists trg_track_replaced_docs on public.payments;
create trigger trg_track_replaced_docs after update on public.payments
  for each row execute function public.track_replaced_docs();

-- Every file path any record still knows about, with the tenant it belongs to.
create or replace view public.tenant_doc_refs with (security_invoker = true) as
  select t.id as tenant_id, v.path from public.tenants t
    cross join lateral (values (t.primary_id_doc_path), (t.aadhaar_doc_path), (t.secondary_id_doc_path)) v(path)
    where coalesce(v.path, '') <> ''
  union
  select hm.tenant_id, v.path from public.household_members hm
    cross join lateral (values (hm.id_doc_path), (hm.pending_payload ->> 'id_doc_path')) v(path)
    where coalesce(v.path, '') <> ''
  union
  select p.tenant_id, p.screenshot_path from public.payments p where coalesce(p.screenshot_path, '') <> ''
  union
  select r.tenant_id, r.path from public.tenant_replaced_docs r
  union
  select e.tenant_id, v.path from public.payment_events e
    cross join lateral (values (e.old_data ->> 'screenshot_path'), (e.new_data ->> 'screenshot_path')) v(path)
    where coalesce(v.path, '') <> '';
revoke all on public.tenant_doc_refs from public, anon, authenticated;
grant select on public.tenant_doc_refs to service_role;

create or replace function public.purge_expired_retention_data(
  p_now timestamptz default now(),
  p_dry_run boolean default true
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_role text := coalesce((select auth.jwt()) -> 'app_metadata' ->> 'role', '');
  v_pg_role text := nullif(nullif(current_setting('role', true), ''), 'none');
  v_dry boolean := coalesce(p_dry_run, true);
  v_ids uuid[];
  v_vacated integer;
  v_deleted integer;
  v_lockouts integer;
  v_handoffs integer;
  v_ip integer;
  v_doc_paths text[];
  v_abandoned text[];
  v_auth_ids uuid[];
begin
  if v_role <> 'admin' and coalesce(v_pg_role, session_user) not in ('postgres', 'service_role') then
    raise exception 'PURGE_FORBIDDEN: Only the service job or Admin can purge expired retention data.';
  end if;

  select coalesce(array_agg(t.id), '{}'),
         count(*) filter (where t.lifecycle_status = 'vacated'),
         count(*) filter (where t.lifecycle_status = 'deleted')
  into v_ids, v_vacated, v_deleted
  from public.tenants t
  where (t.lifecycle_status = 'vacated' and t.retention_until < p_now)
     or (t.lifecycle_status = 'deleted' and t.restore_until < p_now);

  -- A file goes only if it sits in this tenant's own folders (or is a staged upload they
  -- reference) and no tenant outside this purge refers to it.
  select coalesce(array_agg(distinct c.path), '{}') into v_doc_paths
  from (
    select o.name as path
    from public.tenants t
    join storage.objects o on o.bucket_id = 'tenant-docs' and (
         starts_with(o.name, t.id::text || '/')
      or (t.auth_user_id is not null and starts_with(o.name, 'staging/' || t.auth_user_id::text || '/'))
      or (btrim(t.idempotency_key) <> '' and starts_with(o.name, 'staging/' || t.owner_id::text || '/' || t.idempotency_key || '/'))
    )
    where t.id = any(v_ids)
    union
    select r.path
    from public.tenant_doc_refs r
    join storage.objects o on o.bucket_id = 'tenant-docs' and o.name = r.path
    where r.tenant_id = any(v_ids)
      and (starts_with(r.path, 'staging/') or starts_with(r.path, r.tenant_id::text || '/'))
  ) c
  where not exists (
    select 1 from public.tenant_doc_refs other
    where other.path = c.path and not (other.tenant_id = any(v_ids))
  );

  -- Staged uploads older than 24h that no record has ever referred to.
  select coalesce(array_agg(o.name), '{}') into v_abandoned
  from storage.objects o
  where o.bucket_id = 'tenant-docs'
    and starts_with(o.name, 'staging/')
    and o.created_at < p_now - interval '24 hours'
    and not exists (select 1 from public.tenant_doc_refs r where r.path = o.name)
    and not (o.name = any(v_doc_paths));

  select coalesce(array_agg(t.auth_user_id), '{}') into v_auth_ids
  from public.tenants t
  where t.id = any(v_ids) and t.auth_user_id is not null
    and not exists (select 1 from public.owners ow where ow.id = t.auth_user_id)
    and not exists (select 1 from public.admins a where a.id = t.auth_user_id);

  if v_dry then
    select count(*) into v_handoffs from public.oauth_handoffs where expires_at < p_now;
    select count(*) into v_ip from public.auth_ip_rate_limits where last_attempt_at < p_now - interval '7 days';
    select count(*) into v_lockouts from public.auth_lockouts where unlocked_at < p_now - interval '30 days';
  else
    insert into public.retention_storage_deletions (path)
    select unnest(v_doc_paths || v_abandoned)
    on conflict (path) do update set deleted_at = null;
    insert into public.retention_auth_deletions (user_id)
    select unnest(v_auth_ids)
    on conflict (user_id) do update set deleted_at = null;

    perform set_config('app.retention_purge', '1', true);

    delete from public.household_members where tenant_id = any(v_ids);
    delete from public.notifications where tenant_id = any(v_ids);
    delete from public.sensitive_access_logs where tenant_id = any(v_ids);
    delete from public.tenant_replaced_docs where tenant_id = any(v_ids);

    update public.payments set
      screenshot_path = null, reference_note = '', review_note = '', reversal_reason = '',
      logged_by_user_id = null, reviewed_by = null, reversed_by = null
    where tenant_id = any(v_ids);

    update public.payment_events set
      actor_user_id = null,
      reason = '',
      old_data = old_data - 'screenshot_path' - 'reference_note',
      new_data = new_data - 'screenshot_path' - 'reference_note'
    where tenant_id = any(v_ids);

    update public.rent_history set reason = '' where tenant_id = any(v_ids);

    update public.tenants set
      lifecycle_status = 'purged', is_active = false, purged_at = p_now,
      auth_user_id = null, phone = null, email = null, email_verified = false,
      hometown = '', last_location = '',
      primary_id_number = '', primary_id_doc_path = null,
      aadhaar_number = null, aadhaar_doc_path = null,
      secondary_id_type = null, secondary_id_number = '', secondary_id_doc_path = null,
      emergency_contact_name = '', emergency_contact_relation = '', emergency_contact_phone = null,
      approval_note = '', idempotency_key = '', vacate_reason = '',
      retention_until = null, restore_until = null
    where id = any(v_ids);

    perform set_config('app.retention_purge', '', true);

    delete from public.oauth_handoffs where expires_at < p_now;
    get diagnostics v_handoffs = row_count;
    delete from public.auth_ip_rate_limits where last_attempt_at < p_now - interval '7 days';
    get diagnostics v_ip = row_count;
    delete from public.auth_lockouts where unlocked_at < p_now - interval '30 days';
    get diagnostics v_lockouts = row_count;

    -- Work list includes anything that failed in an earlier run.
    select coalesce(array_agg(path), '{}') into v_doc_paths
    from public.retention_storage_deletions q
    where q.deleted_at is null
      and not exists (select 1 from public.tenant_doc_refs r where r.path = q.path);
    -- Never delete the login of someone who has registered again.
    delete from public.retention_auth_deletions q
    where q.deleted_at is null and exists (select 1 from public.tenants t where t.auth_user_id = q.user_id);
    select coalesce(array_agg(user_id), '{}') into v_auth_ids
    from public.retention_auth_deletions where deleted_at is null;
  end if;

  insert into public.retention_purge_logs (
    dry_run, purged_vacated_count, purged_deleted_count, purged_lockouts_count,
    purged_handoffs_count, purged_ip_limits_count, purged_abandoned_uploads_count,
    purged_doc_paths, purged_auth_user_ids, executed_at
  ) values (
    v_dry, v_vacated, v_deleted, v_lockouts, v_handoffs, v_ip, cardinality(v_abandoned),
    to_jsonb(v_doc_paths), to_jsonb(v_auth_ids), p_now
  );

  return jsonb_build_object(
    'dry_run', v_dry,
    'purged_vacated_count', v_vacated,
    'purged_deleted_count', v_deleted,
    'purged_lockouts_count', v_lockouts,
    'purged_handoffs_count', v_handoffs,
    'purged_ip_limits_count', v_ip,
    'purged_abandoned_uploads_count', cardinality(v_abandoned),
    'purged_doc_paths', to_jsonb(v_doc_paths),
    'abandoned_upload_paths', to_jsonb(v_abandoned),
    'purged_auth_user_ids', to_jsonb(v_auth_ids),
    'executed_at', p_now
  );
end;
$$;
revoke all on function public.purge_expired_retention_data(timestamptz, boolean) from public, anon, authenticated;
grant execute on function public.purge_expired_retention_data(timestamptz, boolean) to service_role;

-- Called after the delete attempts. Whatever no longer exists counts as deleted.
create or replace function public.confirm_retention_deletions(p_error text default null)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_files integer;
  v_logins integer;
begin
  update public.retention_storage_deletions q set
    attempts = q.attempts + 1,
    last_attempted_at = now(),
    deleted_at = case when exists (select 1 from storage.objects o where o.bucket_id = 'tenant-docs' and o.name = q.path)
                      then null else now() end,
    last_error = p_error
  where q.deleted_at is null;

  update public.retention_auth_deletions q set
    attempts = q.attempts + 1,
    last_attempted_at = now(),
    deleted_at = case when exists (select 1 from auth.users u where u.id = q.user_id) then null else now() end,
    last_error = p_error
  where q.deleted_at is null;

  select count(*) into v_files from public.retention_storage_deletions where deleted_at is null;
  select count(*) into v_logins from public.retention_auth_deletions where deleted_at is null;
  return jsonb_build_object('files_pending', v_files, 'logins_pending', v_logins);
end;
$$;
revoke all on function public.confirm_retention_deletions(text) from public, anon, authenticated;
grant execute on function public.confirm_retention_deletions(text) to service_role;

commit;
