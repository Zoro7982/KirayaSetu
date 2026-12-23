-- KirayaSetu 0017 (Phase 3):
-- - R04: Support any approved ID type without requiring Aadhaar / masked Aadhaar
-- - C17 / R06: Atomic staged uploads + single-transaction onboarding/creation with idempotency_key
-- - J01 / D10: mask_id_number(), sensitive_access_logs, reveal_tenant_sensitive_ids(), and strict approved-owner RLS
-- - B15: Privacy notice & consent timestamps on tenants and owners
-- - R02: purge_expired_retention_data() & retention_purge_logs for 6-month / 14-day retention

begin;

-- =====================================================================
-- 1. R04 & B15 SCHEMA ADDITIONS (TENANTS, OWNERS, HOUSEHOLD MEMBERS)
-- =====================================================================

alter table public.owners
  add column if not exists consent_accepted_at timestamptz,
  add column if not exists privacy_notice_version text not null default 'v1';

alter table public.tenants
  add column if not exists primary_id_type text not null default 'aadhaar',
  add column if not exists primary_id_number text not null default '',
  add column if not exists primary_id_doc_path text,
  add column if not exists idempotency_key text not null default '',
  add column if not exists consent_accepted_at timestamptz,
  add column if not exists privacy_notice_version text not null default 'v1';

alter table public.tenants
  drop constraint if exists tenants_primary_id_type_check;
alter table public.tenants
  add constraint tenants_primary_id_type_check
  check (primary_id_type in ('aadhaar', 'voter_id', 'pan', 'driving_license', 'passport', 'ration_card'));

-- Allow nullable aadhaar_number when tenant/owner uses a non-Aadhaar approved ID (R04)
alter table public.tenants
  alter column aadhaar_number drop not null;

alter table public.tenants
  drop constraint if exists tenants_aadhaar_number_check;
alter table public.tenants
  add constraint tenants_aadhaar_number_check
  check (aadhaar_number is null or aadhaar_number ~ '^[0-9]{12}$');

-- Keep co-resident id_type aligned with approved IDs too
alter table public.household_members
  drop constraint if exists household_members_id_type_check;
alter table public.household_members
  add constraint household_members_id_type_check
  check (
    id_type in (
      'aadhaar',
      'voter_id',
      'pan',
      'driving_license',
      'passport',
      'ration_card',
      'birth_certificate',
      'school_id',
      'other'
    )
  );

-- Backfill existing rows cleanly
update public.tenants
set primary_id_number = case
      when btrim(coalesce(primary_id_number, '')) <> '' then primary_id_number
      else coalesce(aadhaar_number, '')
    end,
    primary_id_doc_path = coalesce(primary_id_doc_path, aadhaar_doc_path)
where btrim(coalesce(primary_id_number, '')) = ''
   or primary_id_doc_path is null;

-- Idempotency unique index for retries (C17, R06)
create unique index if not exists uq_tenants_owner_idempotency
  on public.tenants (owner_id, idempotency_key)
  where btrim(idempotency_key) <> '';

-- Sync primary_id_* <-> aadhaar_* atomically before column/update guards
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

revoke all on function public.sync_tenant_primary_id() from public, anon;

drop trigger if exists trg_ab_sync_tenant_primary_id on public.tenants;
create trigger trg_ab_sync_tenant_primary_id
  before insert or update on public.tenants
  for each row execute function public.sync_tenant_primary_id();

-- Allow tenant column updates for new R04 & B15 fields (still protecting consent immutability)
create or replace function public.guard_tenant_columns()
returns trigger
language plpgsql
set search_path = ''
as $$
declare
  v_allowed text[] := array[
    'full_name',
    'room_number',
    'hometown',
    'last_location',
    'primary_id_type',
    'primary_id_number',
    'primary_id_doc_path',
    'aadhaar_number',
    'aadhaar_doc_path',
    'secondary_id_type',
    'secondary_id_number',
    'secondary_id_doc_path',
    'emergency_contact_name',
    'emergency_contact_relation',
    'emergency_contact_phone',
    'preferred_language',
    'vacate_date',
    'vacate_reason',
    'vacate_requested_by',
    'vacate_requested_at',
    'consent_accepted_at',
    'privacy_notice_version',
    'updated_at'
  ];
begin
  if coalesce(auth.jwt() -> 'app_metadata' ->> 'role', '') <> 'tenant' then
    return new;
  end if;
  if pg_trigger_depth() > 1 then
    v_allowed := v_allowed || 'occupants_count'::text;
  end if;
  if (to_jsonb(new) - v_allowed) is distinct from (to_jsonb(old) - v_allowed) then
    raise exception 'TENANT_FORBIDDEN_FIELDS';
  end if;
  return new;
end;
$$;

create or replace function public.guard_tenant_update()
returns trigger
language plpgsql
set search_path = ''
as $$
declare
  v_role text;
begin
  v_role := coalesce((select auth.jwt()) -> 'app_metadata' ->> 'role', '');

  if v_role = 'tenant' then
    if new.id is distinct from old.id
      or new.auth_user_id is distinct from old.auth_user_id
      or new.owner_id is distinct from old.owner_id
      or new.tenant_code is distinct from old.tenant_code
      or new.monthly_rent is distinct from old.monthly_rent
      or new.rent_due_day is distinct from old.rent_due_day
      or new.approval_status is distinct from old.approval_status
      or new.approval_note is distinct from old.approval_note
      or new.approved_at is distinct from old.approved_at
      or new.approved_by is distinct from old.approved_by
      or new.is_active is distinct from old.is_active
      or new.created_by_owner is distinct from old.created_by_owner
      or new.lifecycle_status is distinct from old.lifecycle_status
      or new.vacated_at is distinct from old.vacated_at
      or new.retention_until is distinct from old.retention_until
      or new.deleted_at is distinct from old.deleted_at
      or new.deleted_by is distinct from old.deleted_by
      or new.restore_until is distinct from old.restore_until
      or new.pre_delete_status is distinct from old.pre_delete_status
      or new.idempotency_key is distinct from old.idempotency_key
    then
      raise exception 'TENANT_FORBIDDEN_FIELDS: Only owner can modify rent, approval status, lifecycle, or ownership.';
    end if;

    if old.consent_accepted_at is not null and new.consent_accepted_at is distinct from old.consent_accepted_at then
      raise exception 'TENANT_FORBIDDEN_FIELDS: Consent timestamp cannot be altered.';
    end if;

    if new.full_name is distinct from old.full_name
      or new.hometown is distinct from old.hometown
      or new.last_location is distinct from old.last_location
      or new.primary_id_type is distinct from old.primary_id_type
      or new.primary_id_number is distinct from old.primary_id_number
      or new.primary_id_doc_path is distinct from old.primary_id_doc_path
      or new.aadhaar_number is distinct from old.aadhaar_number
      or new.aadhaar_doc_path is distinct from old.aadhaar_doc_path
      or new.secondary_id_type is distinct from old.secondary_id_type
      or new.secondary_id_number is distinct from old.secondary_id_number
      or new.secondary_id_doc_path is distinct from old.secondary_id_doc_path
    then
      new.approval_status := 'pending';
      new.approved_at := null;
      new.approved_by := null;
    end if;
  end if;

  return new;
end;
$$;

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
      or new.property_name is distinct from old.property_name
      or new.property_address is distinct from old.property_address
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

-- =====================================================================
-- 2. STRICT OWNER SELECT RLS + STAGING STORAGE RLS (J01/D10/S07/C17)
-- =====================================================================

-- Approved, active owner only for tenant/member/payment/dues/doc reads
drop policy if exists tenants_select_owner on public.tenants;
create policy tenants_select_owner on public.tenants
  for select to authenticated
  using (
    owner_id = (select auth.uid())
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and public.is_approved_active_owner()
  );

drop policy if exists hm_select_owner on public.household_members;
create policy hm_select_owner on public.household_members
  for select to authenticated
  using (
    ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and public.is_approved_active_owner()
    and exists (
      select 1 from public.tenants t
      where t.id = household_members.tenant_id
        and t.owner_id = (select auth.uid())
    )
  );

drop policy if exists payments_select_owner on public.payments;
create policy payments_select_owner on public.payments
  for select to authenticated
  using (
    owner_id = (select auth.uid())
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and public.is_approved_active_owner()
  );

drop policy if exists rent_history_select_owner on public.rent_history;
create policy rent_history_select_owner on public.rent_history
  for select to authenticated
  using (
    owner_id = (select auth.uid())
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and public.is_approved_active_owner()
  );

drop policy if exists monthly_dues_select_owner on public.monthly_dues;
create policy monthly_dues_select_owner on public.monthly_dues
  for select to authenticated
  using (
    owner_id = (select auth.uid())
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and public.is_approved_active_owner()
  );

drop policy if exists payment_events_select_owner on public.payment_events;
create policy payment_events_select_owner on public.payment_events
  for select to authenticated
  using (
    owner_id = (select auth.uid())
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and public.is_approved_active_owner()
  );

-- Staging policies for atomic uploads before tenant_id exists
drop policy if exists tenant_docs_staging_select on storage.objects;
create policy tenant_docs_staging_select on storage.objects
  for select to authenticated
  using (
    bucket_id = 'tenant-docs'
    and (storage.foldername(name))[1] = 'staging'
    and (storage.foldername(name))[2] = (select auth.uid())::text
    and (
      ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'tenant'
      or (
        ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
        and public.is_approved_active_owner()
      )
    )
  );

drop policy if exists tenant_docs_staging_insert on storage.objects;
create policy tenant_docs_staging_insert on storage.objects
  for insert to authenticated
  with check (
    bucket_id = 'tenant-docs'
    and (storage.foldername(name))[1] = 'staging'
    and (storage.foldername(name))[2] = (select auth.uid())::text
    and (
      ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'tenant'
      or (
        ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
        and public.is_approved_active_owner()
      )
    )
  );

drop policy if exists tenant_docs_staging_delete on storage.objects;
create policy tenant_docs_staging_delete on storage.objects
  for delete to authenticated
  using (
    bucket_id = 'tenant-docs'
    and (storage.foldername(name))[1] = 'staging'
    and (storage.foldername(name))[2] = (select auth.uid())::text
    and not exists (
      select 1 from public.tenants t
      where t.primary_id_doc_path = storage.objects.name
         or t.aadhaar_doc_path = storage.objects.name
         or t.secondary_id_doc_path = storage.objects.name
    )
    and not exists (
      select 1 from public.household_members hm
      where hm.id_doc_path = storage.objects.name
         or (hm.pending_payload ->> 'id_doc_path') = storage.objects.name
    )
  );

-- Approved active owner can view tenant docs (both {tenant_id}/... and staged paths linked to their tenants)
drop policy if exists tenant_docs_owner_select on storage.objects;
create policy tenant_docs_owner_select on storage.objects
  for select to authenticated
  using (
    bucket_id = 'tenant-docs'
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and public.is_approved_active_owner()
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

-- Tenant can view their own docs (both {tenant_id}/... and staged paths linked to their row)
drop policy if exists tenant_docs_self_select on storage.objects;
create policy tenant_docs_self_select on storage.objects
  for select to authenticated
  using (
    bucket_id = 'tenant-docs'
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'tenant'
    and (
      exists (
        select 1 from public.tenants t
        where t.auth_user_id = (select auth.uid())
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
        where t.auth_user_id = (select auth.uid())
          and (
            hm.id_doc_path = storage.objects.name
            or (hm.pending_payload ->> 'id_doc_path') = storage.objects.name
          )
      )
      or exists (
        select 1
        from public.payments p
        join public.tenants t on t.id = p.tenant_id
        where t.auth_user_id = (select auth.uid())
          and p.screenshot_path = storage.objects.name
      )
    )
  );

-- =====================================================================
-- 3. C17 / R06 ATOMIC ONBOARDING & OWNER TENANT CREATION RPCS
-- =====================================================================

create or replace function public.submit_tenant_onboarding_atomic(
  p_owner_id uuid default null,
  p_full_name text default '',
  p_room_number text default '',
  p_phone text default null,
  p_email text default null,
  p_hometown text default '',
  p_last_location text default '',
  p_primary_id_type text default 'aadhaar',
  p_primary_id_number text default '',
  p_primary_id_doc_path text default null,
  p_secondary_id_type text default null,
  p_secondary_id_number text default '',
  p_secondary_id_doc_path text default null,
  p_emergency_contact_name text default '',
  p_emergency_contact_relation text default '',
  p_emergency_contact_phone text default '',
  p_preferred_language text default 'en',
  p_co_residents jsonb default '[]'::jsonb,
  p_consent_accepted boolean default false,
  p_privacy_notice_version text default 'v1',
  p_idempotency_key text default ''
)
returns public.tenants
language plpgsql
security invoker
set search_path = ''
as $$
declare
  v_role text;
  v_uid uuid;
  v_meta_owner uuid;
  v_owner_id uuid;
  v_key text;
  v_existing public.tenants;
  v_created public.tenants;
  v_lang text;
  v_elem jsonb;
  v_m_doc text;
  v_em_phone text;
begin
  v_role := coalesce((select auth.jwt()) -> 'app_metadata' ->> 'role', '');
  v_uid := (select auth.uid());
  if v_role <> 'tenant' or v_uid is null then
    raise exception 'TENANT_ONLY: Only signed-in tenant can submit onboarding.';
  end if;

  if not coalesce(p_consent_accepted, false) then
    raise exception 'PRIVACY_CONSENT_REQUIRED: Please accept the privacy & data consent notice.';
  end if;

  v_meta_owner := nullif(coalesce((select auth.jwt()) -> 'app_metadata' ->> 'owner_id', ''), '')::uuid;
  if v_meta_owner is not null then
    if p_owner_id is not null and p_owner_id <> v_meta_owner then
      raise exception 'OWNER_MISMATCH: Assigned owner does not match your account.';
    end if;
    v_owner_id := v_meta_owner;
  else
    v_owner_id := p_owner_id;
  end if;

  if v_owner_id is null or not exists (
    select 1 from public.owners o
    where o.id = v_owner_id and o.is_active = true and o.approval_status = 'approved'
  ) then
    raise exception 'OWNER_NOT_FOUND: Selected property owner is unavailable.';
  end if;

  v_key := btrim(coalesce(p_idempotency_key, ''));
  if v_key <> '' then
    select * into v_existing
    from public.tenants t
    where t.owner_id = v_owner_id
      and t.idempotency_key = v_key
      and t.auth_user_id = v_uid
    limit 1;
    if v_existing.id is not null then
      return v_existing;
    end if;
  end if;

  -- Check staged primary ID file
  if coalesce(btrim(p_primary_id_doc_path), '') = '' or not exists (
    select 1 from storage.objects o
    where o.bucket_id = 'tenant-docs'
      and o.name = p_primary_id_doc_path
      and o.name like ('staging/' || v_uid::text || '/%')
  ) then
    raise exception 'STAGED_FILE_MISSING: Valid staged primary ID document is required.';
  end if;

  -- Optional secondary ID doc check
  if coalesce(btrim(p_secondary_id_doc_path), '') <> '' and not exists (
    select 1 from storage.objects o
    where o.bucket_id = 'tenant-docs'
      and o.name = p_secondary_id_doc_path
      and o.name like ('staging/' || v_uid::text || '/%')
  ) then
    raise exception 'STAGED_FILE_MISSING: Staged secondary ID document not found.';
  end if;

  v_em_phone := regexp_replace(coalesce(p_emergency_contact_phone, ''), '[^0-9]', '', 'g');
  if length(v_em_phone) > 10 then
    v_em_phone := right(v_em_phone, 10);
  end if;
  v_lang := case when lower(coalesce(p_preferred_language, 'en')) = 'hi' then 'hi' else 'en' end;

  if jsonb_typeof(coalesce(p_co_residents, '[]'::jsonb)) <> 'array' then
    raise exception 'CO_RESIDENT_INVALID: Co-resident list must be a JSON array.';
  end if;

  insert into public.tenants (
    auth_user_id,
    owner_id,
    is_literate,
    created_by_owner,
    full_name,
    phone,
    email,
    room_number,
    hometown,
    last_location,
    primary_id_type,
    primary_id_number,
    primary_id_doc_path,
    secondary_id_type,
    secondary_id_number,
    secondary_id_doc_path,
    emergency_contact_name,
    emergency_contact_relation,
    emergency_contact_phone,
    monthly_rent,
    approval_status,
    preferred_language,
    consent_accepted_at,
    privacy_notice_version,
    idempotency_key
  ) values (
    v_uid,
    v_owner_id,
    true,
    false,
    btrim(coalesce(p_full_name, '')),
    nullif(btrim(coalesce(p_phone, '')), ''),
    nullif(lower(btrim(coalesce(p_email, ''))), ''),
    btrim(coalesce(p_room_number, '')),
    btrim(coalesce(p_hometown, '')),
    btrim(coalesce(p_last_location, '')),
    lower(btrim(coalesce(nullif(p_primary_id_type, ''), 'aadhaar'))),
    btrim(coalesce(p_primary_id_number, '')),
    p_primary_id_doc_path,
    nullif(btrim(coalesce(p_secondary_id_type, '')), ''),
    btrim(coalesce(p_secondary_id_number, '')),
    nullif(btrim(coalesce(p_secondary_id_doc_path, '')), ''),
    btrim(coalesce(p_emergency_contact_name, '')),
    btrim(coalesce(p_emergency_contact_relation, '')),
    v_em_phone,
    0,
    'pending',
    v_lang,
    now(),
    coalesce(nullif(btrim(p_privacy_notice_version), ''), 'v1'),
    v_key
  )
  returning * into v_created;

  for v_elem in select * from jsonb_array_elements(coalesce(p_co_residents, '[]'::jsonb))
  loop
    v_m_doc := nullif(btrim(coalesce(v_elem ->> 'id_doc_path', '')), '');
    if btrim(coalesce(v_elem ->> 'full_name', '')) = ''
       or btrim(coalesce(v_elem ->> 'relation', '')) = ''
       or btrim(coalesce(v_elem ->> 'id_number', '')) = ''
       or v_m_doc is null
    then
      raise exception 'CO_RESIDENT_REQUIRED: Compulsory details and ID upload are required for every co-resident.';
    end if;

    if not exists (
      select 1 from storage.objects o
      where o.bucket_id = 'tenant-docs'
        and o.name = v_m_doc
        and o.name like ('staging/' || v_uid::text || '/%')
    ) then
      raise exception 'STAGED_FILE_MISSING: Staged co-resident ID document missing.';
    end if;

    insert into public.household_members (
      tenant_id,
      full_name,
      relation,
      age,
      id_type,
      id_number,
      id_doc_path,
      status
    ) values (
      v_created.id,
      btrim(v_elem ->> 'full_name'),
      btrim(v_elem ->> 'relation'),
      nullif(btrim(coalesce(v_elem ->> 'age', '')), '')::integer,
      lower(btrim(coalesce(nullif(v_elem ->> 'id_type', ''), 'aadhaar'))),
      btrim(v_elem ->> 'id_number'),
      v_m_doc,
      'pending_add'
    );
  end loop;

  select * into v_created from public.tenants where id = v_created.id;
  return v_created;
end;
$$;

create or replace function public.owner_create_tenant_atomic(
  p_is_literate boolean default false,
  p_created_by_owner boolean default true,
  p_full_name text default '',
  p_room_number text default '',
  p_phone text default null,
  p_hometown text default '',
  p_last_location text default '',
  p_primary_id_type text default 'aadhaar',
  p_primary_id_number text default '',
  p_primary_id_doc_path text default null,
  p_secondary_id_type text default null,
  p_secondary_id_number text default '',
  p_secondary_id_doc_path text default null,
  p_emergency_contact_name text default '',
  p_emergency_contact_relation text default '',
  p_emergency_contact_phone text default '',
  p_monthly_rent numeric default 0,
  p_rent_due_day integer default 1,
  p_move_in_date date default null,
  p_co_residents jsonb default '[]'::jsonb,
  p_consent_accepted boolean default true,
  p_privacy_notice_version text default 'v1',
  p_idempotency_key text default ''
)
returns public.tenants
language plpgsql
security invoker
set search_path = ''
as $$
declare
  v_role text;
  v_uid uuid;
  v_key text;
  v_existing public.tenants;
  v_created public.tenants;
  v_elem jsonb;
  v_m_doc text;
  v_em_phone text;
  v_move date;
begin
  v_role := coalesce((select auth.jwt()) -> 'app_metadata' ->> 'role', '');
  v_uid := (select auth.uid());
  if v_role <> 'owner' or v_uid is null or not public.is_approved_active_owner() then
    raise exception 'OWNER_ONLY: Approved active owner required.';
  end if;

  if not coalesce(p_consent_accepted, false) then
    raise exception 'PRIVACY_CONSENT_REQUIRED: Privacy & consent notice confirmation is required.';
  end if;

  v_key := btrim(coalesce(p_idempotency_key, ''));
  if v_key <> '' then
    select * into v_existing
    from public.tenants t
    where t.owner_id = v_uid
      and t.idempotency_key = v_key
    limit 1;
    if v_existing.id is not null then
      return v_existing;
    end if;
  end if;

  if coalesce(btrim(p_primary_id_doc_path), '') <> '' and not exists (
    select 1 from storage.objects o
    where o.bucket_id = 'tenant-docs'
      and o.name = p_primary_id_doc_path
      and o.name like ('staging/' || v_uid::text || '/%')
  ) then
    raise exception 'STAGED_FILE_MISSING: Staged primary ID document not found.';
  end if;

  if coalesce(btrim(p_secondary_id_doc_path), '') <> '' and not exists (
    select 1 from storage.objects o
    where o.bucket_id = 'tenant-docs'
      and o.name = p_secondary_id_doc_path
      and o.name like ('staging/' || v_uid::text || '/%')
  ) then
    raise exception 'STAGED_FILE_MISSING: Staged secondary ID document not found.';
  end if;

  v_em_phone := regexp_replace(coalesce(p_emergency_contact_phone, ''), '[^0-9]', '', 'g');
  if length(v_em_phone) > 10 then
    v_em_phone := right(v_em_phone, 10);
  end if;
  v_move := coalesce(p_move_in_date, public.ks_date_ist(now()));

  if jsonb_typeof(coalesce(p_co_residents, '[]'::jsonb)) <> 'array' then
    raise exception 'CO_RESIDENT_INVALID: Co-resident list must be a JSON array.';
  end if;

  insert into public.tenants (
    owner_id,
    is_literate,
    created_by_owner,
    full_name,
    room_number,
    phone,
    hometown,
    last_location,
    primary_id_type,
    primary_id_number,
    primary_id_doc_path,
    secondary_id_type,
    secondary_id_number,
    secondary_id_doc_path,
    emergency_contact_name,
    emergency_contact_relation,
    emergency_contact_phone,
    monthly_rent,
    rent_due_day,
    approval_status,
    approved_by,
    approved_at,
    move_in_date,
    consent_accepted_at,
    privacy_notice_version,
    idempotency_key
  ) values (
    v_uid,
    coalesce(p_is_literate, false),
    coalesce(p_created_by_owner, true),
    btrim(coalesce(p_full_name, '')),
    btrim(coalesce(p_room_number, '')),
    nullif(btrim(coalesce(p_phone, '')), ''),
    btrim(coalesce(p_hometown, '')),
    btrim(coalesce(p_last_location, '')),
    lower(btrim(coalesce(nullif(p_primary_id_type, ''), 'aadhaar'))),
    btrim(coalesce(p_primary_id_number, '')),
    nullif(btrim(coalesce(p_primary_id_doc_path, '')), ''),
    nullif(btrim(coalesce(p_secondary_id_type, '')), ''),
    btrim(coalesce(p_secondary_id_number, '')),
    nullif(btrim(coalesce(p_secondary_id_doc_path, '')), ''),
    btrim(coalesce(p_emergency_contact_name, '')),
    btrim(coalesce(p_emergency_contact_relation, '')),
    v_em_phone,
    greatest(0, coalesce(p_monthly_rent, 0)),
    least(28, greatest(1, coalesce(p_rent_due_day, 1))),
    'approved',
    v_uid,
    now(),
    v_move,
    now(),
    coalesce(nullif(btrim(p_privacy_notice_version), ''), 'v1'),
    v_key
  )
  returning * into v_created;

  for v_elem in select * from jsonb_array_elements(coalesce(p_co_residents, '[]'::jsonb))
  loop
    v_m_doc := nullif(btrim(coalesce(v_elem ->> 'id_doc_path', '')), '');
    if btrim(coalesce(v_elem ->> 'full_name', '')) = ''
       or btrim(coalesce(v_elem ->> 'relation', '')) = ''
       or btrim(coalesce(v_elem ->> 'id_number', '')) = ''
       or v_m_doc is null
    then
      raise exception 'CO_RESIDENT_REQUIRED: Compulsory details and ID upload are required for every co-resident.';
    end if;

    if not exists (
      select 1 from storage.objects o
      where o.bucket_id = 'tenant-docs'
        and o.name = v_m_doc
        and o.name like ('staging/' || v_uid::text || '/%')
    ) then
      raise exception 'STAGED_FILE_MISSING: Staged co-resident ID document missing.';
    end if;

    insert into public.household_members (
      tenant_id,
      full_name,
      relation,
      age,
      id_type,
      id_number,
      id_doc_path,
      status,
      reviewed_by,
      reviewed_at
    ) values (
      v_created.id,
      btrim(v_elem ->> 'full_name'),
      btrim(v_elem ->> 'relation'),
      nullif(btrim(coalesce(v_elem ->> 'age', '')), '')::integer,
      lower(btrim(coalesce(nullif(v_elem ->> 'id_type', ''), 'aadhaar'))),
      btrim(v_elem ->> 'id_number'),
      v_m_doc,
      'approved',
      v_uid,
      now()
    );
  end loop;

  select * into v_created from public.tenants where id = v_created.id;
  return v_created;
end;
$$;

-- =====================================================================
-- 4. J01 / D10 MASKING HELPER & AUDITABLE REVEAL RPC
-- =====================================================================

create or replace function public.mask_id_number(p_val text)
returns text
language sql
immutable
set search_path = ''
as $$
  select case
    when coalesce(btrim(p_val), '') = '' then ''
    when regexp_replace(btrim(p_val), '[^0-9]', '', 'g') ~ '^[0-9]{12}$'
      then 'XXXX-XXXX-' || right(regexp_replace(btrim(p_val), '[^0-9]', '', 'g'), 4)
    when length(btrim(p_val)) <= 4 then repeat('*', length(btrim(p_val)))
    else repeat('*', greatest(4, length(btrim(p_val)) - 4)) || right(btrim(p_val), 4)
  end;
$$;

create table if not exists public.sensitive_access_logs (
  id uuid primary key default gen_random_uuid(),
  viewer_user_id uuid references auth.users(id) on delete set null,
  viewer_role text not null default '',
  tenant_id uuid references public.tenants(id) on delete cascade,
  scope text not null default 'id_reveal',
  created_at timestamptz not null default now()
);

alter table public.sensitive_access_logs enable row level security;

drop policy if exists sensitive_access_logs_admin_select on public.sensitive_access_logs;
create policy sensitive_access_logs_admin_select on public.sensitive_access_logs
  for select to authenticated
  using (((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'admin');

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
    if not public.is_approved_active_owner() or v_t.owner_id <> v_uid then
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

-- =====================================================================
-- 5. R02 SCHEDULED RETENTION PURGE
-- =====================================================================

create table if not exists public.retention_purge_logs (
  id uuid primary key default gen_random_uuid(),
  dry_run boolean not null default true,
  purged_vacated_count integer not null default 0,
  purged_deleted_count integer not null default 0,
  purged_lockouts_count integer not null default 0,
  purged_handoffs_count integer not null default 0,
  purged_ip_limits_count integer not null default 0,
  purged_abandoned_uploads_count integer not null default 0,
  purged_doc_paths jsonb not null default '[]'::jsonb,
  purged_auth_user_ids jsonb not null default '[]'::jsonb,
  executed_at timestamptz not null default now()
);

alter table public.retention_purge_logs
  add column if not exists dry_run boolean not null default true,
  add column if not exists purged_abandoned_uploads_count integer not null default 0;

alter table public.retention_purge_logs enable row level security;

drop policy if exists retention_purge_logs_admin_select on public.retention_purge_logs;
create policy retention_purge_logs_admin_select on public.retention_purge_logs
  for select to authenticated
  using (((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'admin');

drop function if exists public.purge_expired_retention_data(timestamptz);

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
  v_role text;
  v_pg_role text;
  v_dry boolean := coalesce(p_dry_run, true);
  v_expired_ids uuid[];
  v_vacated_cnt integer := 0;
  v_deleted_cnt integer := 0;
  v_lockouts_cnt integer := 0;
  v_handoffs_cnt integer := 0;
  v_ip_cnt integer := 0;
  v_abandoned_cnt integer := 0;
  v_doc_paths jsonb := '[]'::jsonb;
  v_abandoned_paths jsonb := '[]'::jsonb;
  v_auth_ids jsonb := '[]'::jsonb;
begin
  v_role := coalesce((select auth.jwt()) -> 'app_metadata' ->> 'role', '');
  v_pg_role := nullif(nullif(current_setting('role', true), ''), 'none');

  if v_role <> 'admin' and coalesce(v_pg_role, session_user) not in ('postgres', 'service_role') then
    raise exception 'PURGE_FORBIDDEN: Only scheduled service job or Admin can purge expired retention data.';
  end if;

  select coalesce(array_agg(t.id), array[]::uuid[]),
         count(*) filter (where t.lifecycle_status = 'vacated'),
         count(*) filter (where t.lifecycle_status = 'deleted')
  into v_expired_ids, v_vacated_cnt, v_deleted_cnt
  from public.tenants t
  where (t.lifecycle_status = 'vacated' and t.retention_until is not null and t.retention_until < p_now)
     or (t.lifecycle_status = 'deleted' and t.restore_until is not null and t.restore_until < p_now);

  if coalesce(array_length(v_expired_ids, 1), 0) > 0 then
    select coalesce(jsonb_agg(distinct doc_path), '[]'::jsonb)
    into v_doc_paths
    from (
      select t.primary_id_doc_path as doc_path from public.tenants t where t.id = any(v_expired_ids) and coalesce(t.primary_id_doc_path, '') <> ''
      union
      select t.aadhaar_doc_path as doc_path from public.tenants t where t.id = any(v_expired_ids) and coalesce(t.aadhaar_doc_path, '') <> ''
      union
      select t.secondary_id_doc_path as doc_path from public.tenants t where t.id = any(v_expired_ids) and coalesce(t.secondary_id_doc_path, '') <> ''
      union
      select hm.id_doc_path as doc_path from public.household_members hm where hm.tenant_id = any(v_expired_ids) and coalesce(hm.id_doc_path, '') <> ''
      union
      select (hm.pending_payload ->> 'id_doc_path') as doc_path from public.household_members hm where hm.tenant_id = any(v_expired_ids) and coalesce(hm.pending_payload ->> 'id_doc_path', '') <> ''
      union
      select p.screenshot_path as doc_path from public.payments p where p.tenant_id = any(v_expired_ids) and coalesce(p.screenshot_path, '') <> ''
    ) paths;

    select coalesce(jsonb_agg(distinct t.auth_user_id::text), '[]'::jsonb)
    into v_auth_ids
    from public.tenants t
    where t.id = any(v_expired_ids)
      and t.auth_user_id is not null;
  end if;

  select coalesce(jsonb_agg(o.name), '[]'::jsonb), count(*)
  into v_abandoned_paths, v_abandoned_cnt
  from storage.objects o
  where o.bucket_id = 'tenant-docs'
    and o.name like 'staging/%'
    and o.created_at < p_now - interval '24 hours'
    and not exists (
      select 1 from public.tenants t
      where t.primary_id_doc_path = o.name
         or t.aadhaar_doc_path = o.name
         or t.secondary_id_doc_path = o.name
    )
    and not exists (
      select 1 from public.household_members hm
      where hm.id_doc_path = o.name
         or (hm.pending_payload ->> 'id_doc_path') = o.name
    )
    and not exists (
      select 1 from public.payments p
      where p.screenshot_path = o.name
    );

  if not v_dry then
    if coalesce(array_length(v_expired_ids, 1), 0) > 0 then
      perform set_config('app.allow_dues_delete', '1', true);
      delete from public.tenants where id = any(v_expired_ids);
    end if;

    delete from public.oauth_handoffs where expires_at < p_now;
    get diagnostics v_handoffs_cnt = row_count;

    delete from public.auth_ip_rate_limits where last_attempt_at < p_now - interval '7 days';
    get diagnostics v_ip_cnt = row_count;

    delete from public.auth_lockouts where unlocked_at is not null and unlocked_at < p_now - interval '30 days';
    get diagnostics v_lockouts_cnt = row_count;
  else
    select count(*) into v_handoffs_cnt from public.oauth_handoffs where expires_at < p_now;
    select count(*) into v_ip_cnt from public.auth_ip_rate_limits where last_attempt_at < p_now - interval '7 days';
    select count(*) into v_lockouts_cnt from public.auth_lockouts where unlocked_at is not null and unlocked_at < p_now - interval '30 days';
  end if;

  insert into public.retention_purge_logs (
    dry_run,
    purged_vacated_count,
    purged_deleted_count,
    purged_lockouts_count,
    purged_handoffs_count,
    purged_ip_limits_count,
    purged_abandoned_uploads_count,
    purged_doc_paths,
    purged_auth_user_ids,
    executed_at
  ) values (
    v_dry,
    v_vacated_cnt,
    v_deleted_cnt,
    v_lockouts_cnt,
    v_handoffs_cnt,
    v_ip_cnt,
    v_abandoned_cnt,
    v_doc_paths,
    v_auth_ids,
    p_now
  );

  return jsonb_build_object(
    'dry_run', v_dry,
    'purged_vacated_count', v_vacated_cnt,
    'purged_deleted_count', v_deleted_cnt,
    'purged_lockouts_count', v_lockouts_cnt,
    'purged_handoffs_count', v_handoffs_cnt,
    'purged_ip_limits_count', v_ip_cnt,
    'purged_abandoned_uploads_count', v_abandoned_cnt,
    'purged_doc_paths', v_doc_paths,
    'abandoned_upload_paths', v_abandoned_paths,
    'purged_auth_user_ids', v_auth_ids,
    'executed_at', p_now
  );
end;
$$;

-- =====================================================================
-- 6. LEAST-PRIVILEGE GRANTS / REVOKES
-- =====================================================================

revoke all on public.sensitive_access_logs from public, anon;
grant select on public.sensitive_access_logs to authenticated;
grant all on public.sensitive_access_logs to service_role;

revoke all on public.retention_purge_logs from public, anon;
grant select on public.retention_purge_logs to authenticated;
grant all on public.retention_purge_logs to service_role;

revoke all on function public.mask_id_number(text) from public, anon;
grant execute on function public.mask_id_number(text) to authenticated, service_role;

revoke all on function public.submit_tenant_onboarding_atomic(
  uuid, text, text, text, text, text, text, text, text, text,
  text, text, text, text, text, text, text, jsonb, boolean, text, text
) from public, anon;
grant execute on function public.submit_tenant_onboarding_atomic(
  uuid, text, text, text, text, text, text, text, text, text,
  text, text, text, text, text, text, text, jsonb, boolean, text, text
) to authenticated, service_role;

revoke all on function public.owner_create_tenant_atomic(
  boolean, boolean, text, text, text, text, text, text, text, text,
  text, text, text, text, text, text, numeric, integer, date, jsonb,
  boolean, text, text
) from public, anon;
grant execute on function public.owner_create_tenant_atomic(
  boolean, boolean, text, text, text, text, text, text, text, text,
  text, text, text, text, text, text, numeric, integer, date, jsonb,
  boolean, text, text
) to authenticated, service_role;

revoke all on function public.reveal_tenant_sensitive_ids(uuid) from public, anon;
grant execute on function public.reveal_tenant_sensitive_ids(uuid) to authenticated, service_role;

revoke all on function public.purge_expired_retention_data(timestamptz, boolean) from public, anon, authenticated;
grant execute on function public.purge_expired_retention_data(timestamptz, boolean) to service_role;

commit;
