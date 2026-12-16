-- KirayaSetu: Bilingual Tenant & Rent Management Schema
-- Enforces strict RLS, 18-minute (0.30 hr) tenant payment edit lock,
-- owner approval workflow for co-residents & profiles, and rent increase notifications.

create extension if not exists pgcrypto;

-- Sequences for human-friendly IDs (easy for non-technical users)
create sequence if not exists public.owner_code_seq start with 1001;
create sequence if not exists public.tenant_code_seq start with 1001;

-- =====================================================================
-- 1. TABLES
-- =====================================================================

create table if not exists public.owners (
  id uuid primary key references auth.users(id) on delete cascade,
  owner_code text not null unique default ('OWN-' || nextval('public.owner_code_seq')::text),
  full_name text not null,
  phone text not null unique check (phone ~ '^[0-9]{10}$'),
  property_name text not null default 'Rental Property',
  property_address text not null default '',
  preferred_language text not null default 'en' check (preferred_language in ('en', 'hi')),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists public.tenants (
  id uuid primary key default gen_random_uuid(),
  auth_user_id uuid unique references auth.users(id) on delete set null,
  owner_id uuid not null references public.owners(id) on delete restrict,
  tenant_code text not null unique default ('TEN-' || nextval('public.tenant_code_seq')::text),
  is_literate boolean not null default true,
  created_by_owner boolean not null default false,
  full_name text not null,
  phone text unique check (phone is null or phone ~ '^[0-9]{10}$'),
  room_number text not null default '',
  hometown text not null,
  last_location text not null,
  aadhaar_number text not null check (aadhaar_number ~ '^[0-9]{12}$'),
  aadhaar_doc_path text,
  secondary_id_type text check (
    secondary_id_type is null or
    secondary_id_type in ('voter_id', 'pan', 'driving_license', 'ration_card', 'passport', 'other')
  ),
  secondary_id_number text not null default '',
  secondary_id_doc_path text,
  emergency_contact_name text not null,
  emergency_contact_relation text not null default '',
  emergency_contact_phone text not null check (emergency_contact_phone ~ '^[0-9]{10}$'),
  occupants_count integer not null default 1 check (occupants_count >= 1),
  monthly_rent numeric(10,2) not null default 0 check (monthly_rent >= 0),
  rent_due_day integer not null default 1 check (rent_due_day between 1 and 28),
  approval_status text not null default 'pending' check (approval_status in ('pending', 'approved', 'rejected')),
  approval_note text not null default '',
  approved_at timestamptz,
  approved_by uuid references public.owners(id) on delete set null,
  preferred_language text not null default 'en' check (preferred_language in ('en', 'hi')),
  is_active boolean not null default true,
  move_in_date date not null default current_date,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists public.household_members (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references public.tenants(id) on delete cascade,
  full_name text not null,
  relation text not null,
  age integer check (age is null or (age >= 0 and age <= 120)),
  phone text check (phone is null or phone = '' or phone ~ '^[0-9]{10}$'),
  id_type text not null check (
    id_type in ('aadhaar', 'voter_id', 'pan', 'driving_license', 'birth_certificate', 'school_id', 'other')
  ),
  id_number text not null,
  id_doc_path text,
  status text not null default 'pending_add' check (
    status in ('approved', 'pending_add', 'pending_edit', 'pending_remove', 'rejected')
  ),
  pending_payload jsonb,
  rejection_reason text not null default '',
  reviewed_by uuid references public.owners(id) on delete set null,
  reviewed_at timestamptz,
  is_active boolean not null default true,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists public.rent_history (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references public.tenants(id) on delete cascade,
  owner_id uuid not null references public.owners(id) on delete restrict,
  old_rent numeric(10,2) not null,
  new_rent numeric(10,2) not null,
  effective_from date not null default current_date,
  reason text not null default '',
  created_at timestamptz not null default now()
);

create table if not exists public.payments (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references public.tenants(id) on delete cascade,
  owner_id uuid not null references public.owners(id) on delete restrict,
  billing_month text not null check (billing_month ~ '^[0-9]{4}-(0[1-9]|1[0-2])$'),
  expected_rent numeric(10,2) not null check (expected_rent >= 0),
  amount_paid numeric(10,2) not null check (amount_paid > 0),
  payment_method text not null default 'cash' check (payment_method in ('cash', 'upi', 'bank_transfer', 'other')),
  payment_date date not null default current_date,
  reference_note text not null default '',
  logged_by_user_id uuid references auth.users(id) on delete set null,
  logged_by_role text not null check (logged_by_role in ('owner', 'tenant')),
  editable_until timestamptz not null default (now() + interval '18 minutes'),
  last_edited_by_role text,
  last_edited_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists public.notifications (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references public.tenants(id) on delete cascade,
  type text not null check (type in ('rent_increase', 'rent_change', 'approval_update', 'payment_update', 'general')),
  title_en text not null,
  title_hi text not null,
  message_en text not null,
  message_hi text not null,
  metadata jsonb not null default '{}'::jsonb,
  is_read boolean not null default false,
  read_at timestamptz,
  created_at timestamptz not null default now()
);

-- =====================================================================
-- 2. INDEXES (Foreign Keys + RLS + Common Filters)
-- =====================================================================

create index if not exists idx_tenants_auth_user_id on public.tenants (auth_user_id);
create index if not exists idx_tenants_owner_id on public.tenants (owner_id);
create index if not exists idx_tenants_approval_status on public.tenants (owner_id, approval_status) where is_active = true;
create index if not exists idx_tenants_approved_by on public.tenants (approved_by);

create index if not exists idx_household_members_tenant_id on public.household_members (tenant_id);
create index if not exists idx_household_members_status on public.household_members (status) where is_active = true;
create index if not exists idx_household_members_reviewed_by on public.household_members (reviewed_by);

create index if not exists idx_rent_history_tenant_id on public.rent_history (tenant_id, created_at desc);
create index if not exists idx_rent_history_owner_id on public.rent_history (owner_id);

create index if not exists idx_payments_tenant_month on public.payments (tenant_id, billing_month);
create index if not exists idx_payments_owner_month on public.payments (owner_id, billing_month);
create index if not exists idx_payments_logged_by on public.payments (logged_by_user_id);

create index if not exists idx_notifications_tenant_unread on public.notifications (tenant_id, is_read, created_at desc);

-- =====================================================================
-- 3. TRIGGER FUNCTIONS (Business Rules & Security Guards)
-- =====================================================================

create or replace function public.set_updated_at()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  new.updated_at := now();
  return new;
end;
$$;

create trigger trg_owners_updated_at
  before update on public.owners
  for each row execute function public.set_updated_at();

create trigger trg_tenants_updated_at
  before update on public.tenants
  for each row execute function public.set_updated_at();

create trigger trg_household_members_updated_at
  before update on public.household_members
  for each row execute function public.set_updated_at();

create trigger trg_payments_updated_at
  before update on public.payments
  for each row execute function public.set_updated_at();

-- Recalculate occupants_count on tenants whenever active approved household members change
create or replace function public.sync_occupants_count()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_tenant_id uuid;
  v_extra integer;
begin
  v_tenant_id := coalesce(new.tenant_id, old.tenant_id);

  select count(*)::integer
  into v_extra
  from public.household_members
  where tenant_id = v_tenant_id
    and is_active = true
    and status in ('approved', 'pending_edit', 'pending_remove');

  update public.tenants
  set occupants_count = 1 + coalesce(v_extra, 0)
  where id = v_tenant_id;

  return null;
end;
$$;

create trigger trg_sync_occupants_count
  after insert or update or delete on public.household_members
  for each row execute function public.sync_occupants_count();

-- Guard tenant updates: tenants cannot alter rent, approval_status, owner_id, etc.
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
    then
      raise exception 'TENANT_FORBIDDEN_FIELDS: Only owner can modify rent, approval status, or ownership.';
    end if;

    -- Re-trigger owner approval if identity or ID proof changed
    if new.full_name is distinct from old.full_name
      or new.hometown is distinct from old.hometown
      or new.last_location is distinct from old.last_location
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

create trigger trg_guard_tenant_update
  before update on public.tenants
  for each row execute function public.guard_tenant_update();

-- Guard household member writes: tenants cannot self-approve
create or replace function public.guard_household_member_write()
returns trigger
language plpgsql
set search_path = ''
as $$
declare
  v_role text;
begin
  v_role := coalesce((select auth.jwt()) -> 'app_metadata' ->> 'role', '');

  if v_role = 'tenant' then
    if tg_op = 'INSERT' then
      new.status := 'pending_add';
      new.reviewed_by := null;
      new.reviewed_at := null;
      new.rejection_reason := '';
      new.pending_payload := null;
      new.is_active := true;
    elsif tg_op = 'UPDATE' then
      if new.status = 'approved' and old.status <> 'approved' then
        raise exception 'MEMBER_APPROVAL_REQUIRED: Only owner can approve household members.';
      end if;
      if new.status not in ('pending_add', 'pending_edit', 'pending_remove') then
        raise exception 'MEMBER_INVALID_STATUS: Tenant can only submit pending requests.';
      end if;
      -- Preserve approved primary columns while pending_edit awaits owner review
      if old.status = 'approved' and new.status = 'pending_edit' then
        if new.pending_payload is null then
          raise exception 'MEMBER_PENDING_PAYLOAD_REQUIRED: Proposed edits must be placed in pending_payload.';
        end if;
        new.full_name := old.full_name;
        new.relation := old.relation;
        new.age := old.age;
        new.phone := old.phone;
        new.id_type := old.id_type;
        new.id_number := old.id_number;
        new.id_doc_path := old.id_doc_path;
      end if;
      new.reviewed_by := null;
      new.reviewed_at := null;
    end if;
  end if;

  return new;
end;
$$;

create trigger trg_guard_household_member_write
  before insert or update on public.household_members
  for each row execute function public.guard_household_member_write();

-- Automatically log rent_history and create bilingual notification when rent increases
create or replace function public.on_tenant_rent_change()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_reason text;
  v_effective date;
  v_diff numeric(10,2);
begin
  if current_setting('app.skip_rent_trigger', true) = '1' then
    return new;
  end if;

  if new.monthly_rent is distinct from old.monthly_rent then
    v_reason := coalesce(nullif(current_setting('app.rent_reason', true), ''), '');
    v_effective := coalesce(nullif(current_setting('app.rent_effective_from', true), '')::date, current_date);

    insert into public.rent_history (tenant_id, owner_id, old_rent, new_rent, effective_from, reason)
    values (new.id, new.owner_id, old.monthly_rent, new.monthly_rent, v_effective, v_reason);

    if new.monthly_rent > old.monthly_rent then
      v_diff := new.monthly_rent - old.monthly_rent;
      insert into public.notifications (
        tenant_id, type, title_en, title_hi, message_en, message_hi, metadata
      ) values (
        new.id,
        'rent_increase',
        'Rent Increased',
        'किराया बढ़ाया गया है',
        format(
          'Your monthly rent has increased from ₹%s to ₹%s (+₹%s), effective %s.%s',
          to_char(old.monthly_rent, 'FM999999990'),
          to_char(new.monthly_rent, 'FM999999990'),
          to_char(v_diff, 'FM999999990'),
          to_char(v_effective, 'DD Mon YYYY'),
          case when v_reason <> '' then ' Reason: ' || v_reason else '' end
        ),
        format(
          'आपका मासिक किराया ₹%s से बढ़कर ₹%s (+₹%s) हो गया है, लागू तिथि: %s।%s',
          to_char(old.monthly_rent, 'FM999999990'),
          to_char(new.monthly_rent, 'FM999999990'),
          to_char(v_diff, 'FM999999990'),
          to_char(v_effective, 'DD-MM-YYYY'),
          case when v_reason <> '' then ' कारण: ' || v_reason else '' end
        ),
        jsonb_build_object(
          'old_rent', old.monthly_rent,
          'new_rent', new.monthly_rent,
          'diff', v_diff,
          'effective_from', v_effective,
          'reason', v_reason
        )
      );
    elsif old.monthly_rent > 0 and new.monthly_rent < old.monthly_rent then
      insert into public.notifications (
        tenant_id, type, title_en, title_hi, message_en, message_hi, metadata
      ) values (
        new.id,
        'rent_change',
        'Rent Updated',
        'किराया अपडेट किया गया',
        format(
          'Your monthly rent has been updated from ₹%s to ₹%s, effective %s.',
          to_char(old.monthly_rent, 'FM999999990'),
          to_char(new.monthly_rent, 'FM999999990'),
          to_char(v_effective, 'DD Mon YYYY')
        ),
        format(
          'आपका मासिक किराया ₹%s से बदलकर ₹%s कर दिया गया है, लागू तिथि: %s।',
          to_char(old.monthly_rent, 'FM999999990'),
          to_char(new.monthly_rent, 'FM999999990'),
          to_char(v_effective, 'DD-MM-YYYY')
        ),
        jsonb_build_object(
          'old_rent', old.monthly_rent,
          'new_rent', new.monthly_rent,
          'effective_from', v_effective,
          'reason', v_reason
        )
      );
    end if;
  end if;

  return new;
end;
$$;

create trigger trg_on_tenant_rent_change
  after update of monthly_rent on public.tenants
  for each row execute function public.on_tenant_rent_change();

-- Guard payment insert/update: enforce 18-minute (0.30 hour) edit window for non-owners
create or replace function public.guard_payment_write()
returns trigger
language plpgsql
set search_path = ''
as $$
declare
  v_role text;
  v_uid uuid;
begin
  v_role := coalesce((select auth.jwt()) -> 'app_metadata' ->> 'role', '');
  v_uid := (select auth.uid());

  if tg_op = 'INSERT' then
    new.created_at := now();
    new.editable_until := new.created_at + interval '18 minutes';
    if v_role = 'tenant' then
      new.logged_by_role := 'tenant';
      new.logged_by_user_id := v_uid;
    elsif v_role = 'owner' then
      new.logged_by_role := 'owner';
      new.logged_by_user_id := v_uid;
    end if;
    return new;
  end if;

  if tg_op = 'UPDATE' then
    if new.id is distinct from old.id
      or new.tenant_id is distinct from old.tenant_id
      or new.owner_id is distinct from old.owner_id
      or new.created_at is distinct from old.created_at
      or new.editable_until is distinct from old.editable_until
      or new.logged_by_user_id is distinct from old.logged_by_user_id
      or new.logged_by_role is distinct from old.logged_by_role
    then
      raise exception 'PAYMENT_IMMUTABLE_METADATA: Cannot alter payment identity or 18-minute lock timestamp.';
    end if;

    if v_role <> 'owner' then
      if now() > old.editable_until then
        raise exception 'PAYMENT_EDIT_WINDOW_EXPIRED: 18 minutes (0.30 hr) edit window has ended. Only owner can update this payment.';
      end if;
      if old.logged_by_user_id is distinct from v_uid then
        raise exception 'PAYMENT_NOT_CREATOR: You can only edit payments you logged within 18 minutes.';
      end if;
      new.last_edited_by_role := 'tenant';
    else
      new.last_edited_by_role := 'owner';
    end if;

    new.last_edited_at := now();
    return new;
  end if;

  return new;
end;
$$;

create trigger trg_guard_payment_write
  before insert or update on public.payments
  for each row execute function public.guard_payment_write();

-- =====================================================================
-- 4. RPC FUNCTIONS (SECURITY INVOKER — respect RLS!)
-- =====================================================================

create or replace function public.owner_update_rent(
  p_tenant_id uuid,
  p_new_rent numeric,
  p_effective_from date default current_date,
  p_reason text default ''
)
returns public.tenants
language plpgsql
security invoker
set search_path = ''
as $$
declare
  v_row public.tenants;
begin
  perform set_config('app.rent_reason', coalesce(p_reason, ''), true);
  perform set_config('app.rent_effective_from', coalesce(p_effective_from, current_date)::text, true);

  update public.tenants
  set monthly_rent = p_new_rent
  where id = p_tenant_id
  returning * into v_row;

  if v_row.id is null then
    raise exception 'Tenant not found or access denied.';
  end if;

  return v_row;
end;
$$;

create or replace function public.owner_review_tenant(
  p_tenant_id uuid,
  p_decision text,
  p_note text default ''
)
returns public.tenants
language plpgsql
security invoker
set search_path = ''
as $$
declare
  v_row public.tenants;
  v_status text;
begin
  if p_decision not in ('approve', 'reject') then
    raise exception 'Decision must be approve or reject.';
  end if;

  v_status := case when p_decision = 'approve' then 'approved' else 'rejected' end;

  update public.tenants
  set approval_status = v_status,
      approval_note = coalesce(p_note, ''),
      approved_at = case when p_decision = 'approve' then now() else null end,
      approved_by = (select auth.uid())
  where id = p_tenant_id
    and owner_id = (select auth.uid())
  returning * into v_row;

  if v_row.id is null then
    raise exception 'Tenant not found or access denied.';
  end if;

  insert into public.notifications (
    tenant_id, type, title_en, title_hi, message_en, message_hi, metadata
  ) values (
    v_row.id,
    'approval_update',
    case when p_decision = 'approve' then 'Profile Approved' else 'Profile Needs Correction' end,
    case when p_decision = 'approve' then 'प्रोफ़ाइल मंज़ूर हो गई' else 'प्रोफ़ाइल में सुधार आवश्यक है' end,
    case
      when p_decision = 'approve' then 'The owner has approved your tenant profile and ID details.'
      else 'The owner requested changes to your profile.' || case when coalesce(p_note, '') <> '' then ' Note: ' || p_note else '' end
    end,
    case
      when p_decision = 'approve' then 'मकान मालिक ने आपकी प्रोफ़ाइल और पहचान पत्र को मंज़ूरी दे दी है।'
      else 'मकान मालिक ने आपकी प्रोफ़ाइल में सुधार के लिए कहा है।' || case when coalesce(p_note, '') <> '' then ' टिप्पणी: ' || p_note else '' end
    end,
    jsonb_build_object('decision', p_decision, 'note', coalesce(p_note, ''))
  );

  return v_row;
end;
$$;

create or replace function public.owner_review_member(
  p_member_id uuid,
  p_decision text,
  p_reason text default ''
)
returns public.household_members
language plpgsql
security invoker
set search_path = ''
as $$
declare
  v_member public.household_members;
  v_tenant public.tenants;
  v_action_en text;
  v_action_hi text;
begin
  if p_decision not in ('approve', 'reject') then
    raise exception 'Decision must be approve or reject.';
  end if;

  select * into v_member
  from public.household_members
  where id = p_member_id;

  if v_member.id is null then
    raise exception 'Household member not found or access denied.';
  end if;

  select * into v_tenant
  from public.tenants
  where id = v_member.tenant_id
    and owner_id = (select auth.uid());

  if v_tenant.id is null then
    raise exception 'Access denied.';
  end if;

  if p_decision = 'approve' then
    if v_member.status = 'pending_add' then
      update public.household_members
      set status = 'approved',
          rejection_reason = '',
          reviewed_by = (select auth.uid()),
          reviewed_at = now()
      where id = p_member_id
      returning * into v_member;
      v_action_en := format('New co-resident %s has been approved.', v_member.full_name);
      v_action_hi := format('नए सह-निवासी %s को मंज़ूरी मिल गई है।', v_member.full_name);
    elsif v_member.status = 'pending_edit' then
      update public.household_members
      set full_name = coalesce(nullif(v_member.pending_payload->>'full_name', ''), v_member.full_name),
          relation = coalesce(nullif(v_member.pending_payload->>'relation', ''), v_member.relation),
          age = case when v_member.pending_payload ? 'age' and (v_member.pending_payload->>'age') ~ '^[0-9]+$'
                     then (v_member.pending_payload->>'age')::integer else v_member.age end,
          phone = coalesce(v_member.pending_payload->>'phone', v_member.phone),
          id_type = coalesce(nullif(v_member.pending_payload->>'id_type', ''), v_member.id_type),
          id_number = coalesce(nullif(v_member.pending_payload->>'id_number', ''), v_member.id_number),
          id_doc_path = coalesce(nullif(v_member.pending_payload->>'id_doc_path', ''), v_member.id_doc_path),
          pending_payload = null,
          status = 'approved',
          rejection_reason = '',
          reviewed_by = (select auth.uid()),
          reviewed_at = now()
      where id = p_member_id
      returning * into v_member;
      v_action_en := format('Updated details for %s have been approved.', v_member.full_name);
      v_action_hi := format('%s की बदली हुई जानकारी को मंज़ूरी मिल गई है।', v_member.full_name);
    elsif v_member.status = 'pending_remove' then
      update public.household_members
      set is_active = false,
          status = 'approved',
          pending_payload = null,
          rejection_reason = '',
          reviewed_by = (select auth.uid()),
          reviewed_at = now()
      where id = p_member_id
      returning * into v_member;
      v_action_en := format('Removal of %s from your room list has been approved.', v_member.full_name);
      v_action_hi := format('%s को कमरे के सदस्यों की सूची से हटाने की मंज़ूरी मिल गई है।', v_member.full_name);
    end if;
  else
    if v_member.status = 'pending_add' then
      update public.household_members
      set status = 'rejected',
          is_active = false,
          rejection_reason = coalesce(p_reason, ''),
          reviewed_by = (select auth.uid()),
          reviewed_at = now()
      where id = p_member_id
      returning * into v_member;
    else
      update public.household_members
      set status = 'approved',
          pending_payload = null,
          rejection_reason = coalesce(p_reason, ''),
          reviewed_by = (select auth.uid()),
          reviewed_at = now()
      where id = p_member_id
      returning * into v_member;
    end if;
    v_action_en := format('Co-resident change for %s was not approved.%s', v_member.full_name,
      case when coalesce(p_reason, '') <> '' then ' Reason: ' || p_reason else '' end);
    v_action_hi := format('%s के लिए सदस्य बदलाव अनुरोध अस्वीकार किया गया।%s', v_member.full_name,
      case when coalesce(p_reason, '') <> '' then ' कारण: ' || p_reason else '' end);
  end if;

  if v_action_en is not null then
    insert into public.notifications (
      tenant_id, type, title_en, title_hi, message_en, message_hi, metadata
    ) values (
      v_tenant.id,
      'approval_update',
      case when p_decision = 'approve' then 'Co-resident Request Approved' else 'Co-resident Request Rejected' end,
      case when p_decision = 'approve' then 'सदस्य अनुरोध मंज़ूर' else 'सदस्य अनुरोध अस्वीकार' end,
      v_action_en,
      v_action_hi,
      jsonb_build_object('member_id', v_member.id, 'decision', p_decision, 'reason', coalesce(p_reason, ''))
    );
  end if;

  return v_member;
end;
$$;

-- =====================================================================
-- 5. ROW LEVEL SECURITY (RLS)
-- =====================================================================

alter table public.owners enable row level security;
alter table public.tenants enable row level security;
alter table public.household_members enable row level security;
alter table public.rent_history enable row level security;
alter table public.payments enable row level security;
alter table public.notifications enable row level security;

-- OWNERS
create policy owners_select_authenticated on public.owners
  for select to authenticated
  using (true);

create policy owners_insert_self on public.owners
  for insert to authenticated
  with check (
    id = (select auth.uid())
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
  );

create policy owners_update_self on public.owners
  for update to authenticated
  using (
    id = (select auth.uid())
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
  )
  with check (
    id = (select auth.uid())
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
  );

-- TENANTS
create policy tenants_select_owner on public.tenants
  for select to authenticated
  using (
    owner_id = (select auth.uid())
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
  );

create policy tenants_select_self on public.tenants
  for select to authenticated
  using (auth_user_id = (select auth.uid()));

create policy tenants_insert_owner on public.tenants
  for insert to authenticated
  with check (
    owner_id = (select auth.uid())
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
  );

create policy tenants_insert_self on public.tenants
  for insert to authenticated
  with check (
    auth_user_id = (select auth.uid())
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'tenant'
    and created_by_owner = false
    and is_literate = true
    and monthly_rent = 0
    and approval_status = 'pending'
  );

create policy tenants_update_owner on public.tenants
  for update to authenticated
  using (
    owner_id = (select auth.uid())
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
  )
  with check (
    owner_id = (select auth.uid())
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
  );

create policy tenants_update_self on public.tenants
  for update to authenticated
  using (auth_user_id = (select auth.uid()))
  with check (auth_user_id = (select auth.uid()));

-- HOUSEHOLD MEMBERS
create policy hm_select_owner on public.household_members
  for select to authenticated
  using (
    ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and exists (
      select 1 from public.tenants t
      where t.id = household_members.tenant_id
        and t.owner_id = (select auth.uid())
    )
  );

create policy hm_select_tenant on public.household_members
  for select to authenticated
  using (
    exists (
      select 1 from public.tenants t
      where t.id = household_members.tenant_id
        and t.auth_user_id = (select auth.uid())
    )
  );

create policy hm_insert_owner on public.household_members
  for insert to authenticated
  with check (
    ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and exists (
      select 1 from public.tenants t
      where t.id = household_members.tenant_id
        and t.owner_id = (select auth.uid())
    )
  );

create policy hm_insert_tenant on public.household_members
  for insert to authenticated
  with check (
    ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'tenant'
    and exists (
      select 1 from public.tenants t
      where t.id = household_members.tenant_id
        and t.auth_user_id = (select auth.uid())
    )
  );

create policy hm_update_owner on public.household_members
  for update to authenticated
  using (
    ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and exists (
      select 1 from public.tenants t
      where t.id = household_members.tenant_id
        and t.owner_id = (select auth.uid())
    )
  )
  with check (
    ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and exists (
      select 1 from public.tenants t
      where t.id = household_members.tenant_id
        and t.owner_id = (select auth.uid())
    )
  );

create policy hm_update_tenant on public.household_members
  for update to authenticated
  using (
    ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'tenant'
    and exists (
      select 1 from public.tenants t
      where t.id = household_members.tenant_id
        and t.auth_user_id = (select auth.uid())
    )
  )
  with check (
    ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'tenant'
    and exists (
      select 1 from public.tenants t
      where t.id = household_members.tenant_id
        and t.auth_user_id = (select auth.uid())
    )
  );

create policy hm_delete_owner on public.household_members
  for delete to authenticated
  using (
    ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and exists (
      select 1 from public.tenants t
      where t.id = household_members.tenant_id
        and t.owner_id = (select auth.uid())
    )
  );

-- RENT HISTORY
create policy rent_history_select_owner on public.rent_history
  for select to authenticated
  using (
    owner_id = (select auth.uid())
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
  );

create policy rent_history_select_tenant on public.rent_history
  for select to authenticated
  using (
    exists (
      select 1 from public.tenants t
      where t.id = rent_history.tenant_id
        and t.auth_user_id = (select auth.uid())
    )
  );

create policy rent_history_insert_owner on public.rent_history
  for insert to authenticated
  with check (
    owner_id = (select auth.uid())
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
  );

-- PAYMENTS
create policy payments_select_owner on public.payments
  for select to authenticated
  using (
    owner_id = (select auth.uid())
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
  );

create policy payments_select_tenant on public.payments
  for select to authenticated
  using (
    exists (
      select 1 from public.tenants t
      where t.id = payments.tenant_id
        and t.auth_user_id = (select auth.uid())
    )
  );

create policy payments_insert_owner on public.payments
  for insert to authenticated
  with check (
    owner_id = (select auth.uid())
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
  );

create policy payments_insert_tenant on public.payments
  for insert to authenticated
  with check (
    ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'tenant'
    and exists (
      select 1 from public.tenants t
      where t.id = payments.tenant_id
        and t.owner_id = payments.owner_id
        and t.auth_user_id = (select auth.uid())
    )
  );

create policy payments_update_owner on public.payments
  for update to authenticated
  using (
    owner_id = (select auth.uid())
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
  )
  with check (
    owner_id = (select auth.uid())
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
  );

create policy payments_update_tenant on public.payments
  for update to authenticated
  using (
    ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'tenant'
    and logged_by_user_id = (select auth.uid())
    and now() <= editable_until
    and exists (
      select 1 from public.tenants t
      where t.id = payments.tenant_id
        and t.auth_user_id = (select auth.uid())
    )
  )
  with check (
    ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'tenant'
    and logged_by_user_id = (select auth.uid())
    and now() <= editable_until
  );

create policy payments_delete_owner on public.payments
  for delete to authenticated
  using (
    owner_id = (select auth.uid())
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
  );

-- NOTIFICATIONS
create policy notifications_select_owner on public.notifications
  for select to authenticated
  using (
    ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and exists (
      select 1 from public.tenants t
      where t.id = notifications.tenant_id
        and t.owner_id = (select auth.uid())
    )
  );

create policy notifications_select_tenant on public.notifications
  for select to authenticated
  using (
    exists (
      select 1 from public.tenants t
      where t.id = notifications.tenant_id
        and t.auth_user_id = (select auth.uid())
    )
  );

create policy notifications_insert_owner on public.notifications
  for insert to authenticated
  with check (
    ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and exists (
      select 1 from public.tenants t
      where t.id = notifications.tenant_id
        and t.owner_id = (select auth.uid())
    )
  );

create policy notifications_update_tenant on public.notifications
  for update to authenticated
  using (
    exists (
      select 1 from public.tenants t
      where t.id = notifications.tenant_id
        and t.auth_user_id = (select auth.uid())
    )
  )
  with check (
    exists (
      select 1 from public.tenants t
      where t.id = notifications.tenant_id
        and t.auth_user_id = (select auth.uid())
    )
  );

-- =====================================================================
-- 6. PRIVATE STORAGE BUCKET & STORAGE RLS POLICIES
-- =====================================================================

insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values (
  'tenant-docs',
  'tenant-docs',
  false,
  5242880,
  array['image/jpeg', 'image/png', 'image/webp', 'application/pdf']
)
on conflict (id) do update
set public = excluded.public,
    file_size_limit = excluded.file_size_limit,
    allowed_mime_types = excluded.allowed_mime_types;

-- Owner can manage docs for all their tenants (folder[1] = tenant.id)
create policy tenant_docs_owner_select on storage.objects
  for select to authenticated
  using (
    bucket_id = 'tenant-docs'
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and exists (
      select 1 from public.tenants t
      where t.id::text = (storage.foldername(name))[1]
        and t.owner_id = (select auth.uid())
    )
  );

create policy tenant_docs_owner_insert on storage.objects
  for insert to authenticated
  with check (
    bucket_id = 'tenant-docs'
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and exists (
      select 1 from public.tenants t
      where t.id::text = (storage.foldername(name))[1]
        and t.owner_id = (select auth.uid())
    )
  );

create policy tenant_docs_owner_update on storage.objects
  for update to authenticated
  using (
    bucket_id = 'tenant-docs'
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and exists (
      select 1 from public.tenants t
      where t.id::text = (storage.foldername(name))[1]
        and t.owner_id = (select auth.uid())
    )
  )
  with check (
    bucket_id = 'tenant-docs'
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
  );

create policy tenant_docs_owner_delete on storage.objects
  for delete to authenticated
  using (
    bucket_id = 'tenant-docs'
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and exists (
      select 1 from public.tenants t
      where t.id::text = (storage.foldername(name))[1]
        and t.owner_id = (select auth.uid())
    )
  );

-- Tenant can view/upload/upsert docs in their own <tenant_id>/ folder
create policy tenant_docs_self_select on storage.objects
  for select to authenticated
  using (
    bucket_id = 'tenant-docs'
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'tenant'
    and exists (
      select 1 from public.tenants t
      where t.id::text = (storage.foldername(name))[1]
        and t.auth_user_id = (select auth.uid())
    )
  );

create policy tenant_docs_self_insert on storage.objects
  for insert to authenticated
  with check (
    bucket_id = 'tenant-docs'
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'tenant'
    and exists (
      select 1 from public.tenants t
      where t.id::text = (storage.foldername(name))[1]
        and t.auth_user_id = (select auth.uid())
    )
  );

create policy tenant_docs_self_update on storage.objects
  for update to authenticated
  using (
    bucket_id = 'tenant-docs'
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'tenant'
    and exists (
      select 1 from public.tenants t
      where t.id::text = (storage.foldername(name))[1]
        and t.auth_user_id = (select auth.uid())
    )
  )
  with check (
    bucket_id = 'tenant-docs'
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'tenant'
  );
