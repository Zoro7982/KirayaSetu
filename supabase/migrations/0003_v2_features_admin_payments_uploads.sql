-- KirayaSetu v2:
-- 1. Admin role + owner approval workflow (Admin approves new owners & can view everything)
-- 2. Cash payment approval workflow (pending until Owner approves; 18-min edit window preserved)
--    + mandatory transaction_id & screenshot for non-cash modes
-- 3. Restrict tenant-docs bucket strictly to JPG and PDF up to 2 MB

-- =====================================================================
-- 1. ADMINS TABLE & OWNER APPROVAL COLUMNS
-- =====================================================================

create table if not exists public.admins (
  id uuid primary key references auth.users(id) on delete cascade,
  full_name text not null,
  phone text not null unique check (phone ~ '^[0-9]{10}$'),
  preferred_language text not null default 'en' check (preferred_language in ('en', 'hi')),
  created_at timestamptz not null default now()
);

alter table public.admins enable row level security;

create policy admins_self_select on public.admins
  for select to authenticated
  using (
    id = (select auth.uid())
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'admin'
  );

create policy admins_self_update on public.admins
  for update to authenticated
  using (
    id = (select auth.uid())
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'admin'
  )
  with check (
    id = (select auth.uid())
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'admin'
  );

alter table public.owners
  add column if not exists approval_status text not null default 'pending'
    check (approval_status in ('pending', 'approved', 'rejected')),
  add column if not exists approval_note text not null default '',
  add column if not exists approved_at timestamptz,
  add column if not exists approved_by uuid references auth.users(id) on delete set null;

-- Mark any pre-existing owners from v1 as approved so existing data keeps working
update public.owners
set approval_status = 'approved',
    approved_at = coalesce(approved_at, now())
where approval_status = 'pending';

create index if not exists idx_owners_approval_status on public.owners (approval_status);

-- =====================================================================
-- 2. PAYMENTS: TRANSACTION ID, SCREENSHOT, CASH APPROVAL WORKFLOW
-- =====================================================================

alter table public.payments
  add column if not exists transaction_id text not null default '',
  add column if not exists screenshot_path text,
  add column if not exists approval_status text not null default 'approved'
    check (approval_status in ('pending', 'approved', 'rejected')),
  add column if not exists reviewed_by uuid references auth.users(id) on delete set null,
  add column if not exists reviewed_at timestamptz,
  add column if not exists review_note text not null default '';

create index if not exists idx_payments_approval_status on public.payments (owner_id, approval_status);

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
      new.reviewed_by := null;
      new.reviewed_at := null;
      new.review_note := '';

      if new.payment_method = 'cash' then
        new.transaction_id := '';
        new.screenshot_path := null;
        new.approval_status := 'pending';
      else
        if length(trim(coalesce(new.transaction_id, ''))) = 0 then
          raise exception 'PAYMENT_TXN_ID_REQUIRED: Transaction ID is required for non-cash payments.';
        end if;
        if length(trim(coalesce(new.screenshot_path, ''))) = 0 then
          raise exception 'PAYMENT_SCREENSHOT_REQUIRED: Payment screenshot is required for non-cash payments.';
        end if;
        new.approval_status := 'approved';
      end if;
    elsif v_role = 'owner' then
      new.logged_by_role := 'owner';
      new.logged_by_user_id := v_uid;
      new.approval_status := 'approved';
      new.reviewed_by := v_uid;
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
      or new.created_at is distinct from old.created_at
      or new.editable_until is distinct from old.editable_until
      or new.logged_by_user_id is distinct from old.logged_by_user_id
      or new.logged_by_role is distinct from old.logged_by_role
    then
      raise exception 'PAYMENT_IMMUTABLE_METADATA: Cannot alter payment identity or 18-minute lock timestamp.';
    end if;

    if v_role <> 'owner' and v_role <> 'admin' then
      if now() > old.editable_until then
        raise exception 'PAYMENT_EDIT_WINDOW_EXPIRED: 18 minutes (0.30 hr) edit window has ended. Only owner can update this payment.';
      end if;
      if old.logged_by_user_id is distinct from v_uid then
        raise exception 'PAYMENT_NOT_CREATOR: You can only edit payments you logged within 18 minutes.';
      end if;
      if old.approval_status = 'rejected' then
        raise exception 'PAYMENT_ALREADY_REVIEWED: Rejected payment cannot be edited.';
      end if;
      if new.reviewed_by is distinct from old.reviewed_by
        or new.reviewed_at is distinct from old.reviewed_at
        or new.review_note is distinct from old.review_note
      then
        raise exception 'PAYMENT_FORBIDDEN_REVIEW_FIELDS: Only owner can review cash payments.';
      end if;

      if new.payment_method = 'cash' then
        new.transaction_id := '';
        new.screenshot_path := null;
        new.approval_status := 'pending';
      else
        if length(trim(coalesce(new.transaction_id, ''))) = 0 then
          raise exception 'PAYMENT_TXN_ID_REQUIRED: Transaction ID is required for non-cash payments.';
        end if;
        if length(trim(coalesce(new.screenshot_path, ''))) = 0 then
          raise exception 'PAYMENT_SCREENSHOT_REQUIRED: Payment screenshot is required for non-cash payments.';
        end if;
        new.approval_status := 'approved';
      end if;

      new.last_edited_by_role := 'tenant';
    else
      if new.payment_method = 'cash' then
        new.transaction_id := '';
        new.screenshot_path := null;
      end if;
      new.last_edited_by_role := v_role;
    end if;

    new.last_edited_at := now();
    return new;
  end if;

  return new;
end;
$$;

-- Owner approves or rejects a pending Cash payment
create or replace function public.owner_review_payment(
  p_payment_id uuid,
  p_decision text,
  p_note text default ''
)
returns public.payments
language plpgsql
security invoker
set search_path = ''
as $$
declare
  v_row public.payments;
  v_status text;
begin
  if p_decision not in ('approve', 'reject') then
    raise exception 'Decision must be approve or reject.';
  end if;

  v_status := case when p_decision = 'approve' then 'approved' else 'rejected' end;

  update public.payments
  set approval_status = v_status,
      review_note = coalesce(p_note, ''),
      reviewed_by = (select auth.uid()),
      reviewed_at = now()
  where id = p_payment_id
    and owner_id = (select auth.uid())
  returning * into v_row;

  if v_row.id is null then
    raise exception 'Payment not found or access denied.';
  end if;

  insert into public.notifications (
    tenant_id, type, title_en, title_hi, message_en, message_hi, metadata
  ) values (
    v_row.tenant_id,
    'payment_update',
    case when p_decision = 'approve' then 'Cash Payment Approved' else 'Cash Payment Rejected' end,
    case when p_decision = 'approve' then 'नकद भुगतान मंज़ूर' else 'नकद भुगतान अस्वीकार' end,
    case
      when p_decision = 'approve'
        then format('Owner approved your cash payment of ₹%s for %s.', to_char(v_row.amount_paid, 'FM999999990'), v_row.billing_month)
      else format('Owner rejected your cash payment of ₹%s for %s.%s', to_char(v_row.amount_paid, 'FM999999990'), v_row.billing_month,
        case when coalesce(p_note, '') <> '' then ' Reason: ' || p_note else '' end)
    end,
    case
      when p_decision = 'approve'
        then format('मकान मालिक ने %s का आपका ₹%s नकद भुगतान मंज़ूर कर लिया है।', v_row.billing_month, to_char(v_row.amount_paid, 'FM999999990'))
      else format('मकान मालिक ने %s का आपका ₹%s नकद भुगतान अस्वीकार कर दिया है।%s', v_row.billing_month, to_char(v_row.amount_paid, 'FM999999990'),
        case when coalesce(p_note, '') <> '' then ' कारण: ' || p_note else '' end)
    end,
    jsonb_build_object('payment_id', v_row.id, 'decision', p_decision, 'note', coalesce(p_note, ''))
  );

  return v_row;
end;
$$;

-- Admin approves or rejects a newly registered Owner
create or replace function public.admin_review_owner(
  p_owner_id uuid,
  p_decision text,
  p_note text default ''
)
returns public.owners
language plpgsql
security invoker
set search_path = ''
as $$
declare
  v_row public.owners;
  v_role text;
begin
  v_role := coalesce((select auth.jwt()) -> 'app_metadata' ->> 'role', '');
  if v_role <> 'admin' then
    raise exception 'ADMIN_ONLY: Only admin can approve or reject owners.';
  end if;
  if p_decision not in ('approve', 'reject') then
    raise exception 'Decision must be approve or reject.';
  end if;

  update public.owners
  set approval_status = case when p_decision = 'approve' then 'approved' else 'rejected' end,
      approval_note = coalesce(p_note, ''),
      approved_at = case when p_decision = 'approve' then now() else null end,
      approved_by = (select auth.uid())
  where id = p_owner_id
  returning * into v_row;

  if v_row.id is null then
    raise exception 'Owner not found.';
  end if;

  return v_row;
end;
$$;

-- =====================================================================
-- 3. ADMIN FULL-VISIBILITY RLS POLICIES & STORAGE 2MB JPG/PDF LIMITS
-- =====================================================================

create policy owners_admin_update on public.owners
  for update to authenticated
  using (((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'admin')
  with check (((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'admin');

create policy tenants_admin_select on public.tenants
  for select to authenticated
  using (((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'admin');

create policy hm_admin_select on public.household_members
  for select to authenticated
  using (((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'admin');

create policy rent_history_admin_select on public.rent_history
  for select to authenticated
  using (((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'admin');

create policy payments_admin_select on public.payments
  for select to authenticated
  using (((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'admin');

create policy notifications_admin_select on public.notifications
  for select to authenticated
  using (((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'admin');

-- Restrict tenant-docs bucket to JPG & PDF only, max 2 MB (2097152 bytes)
update storage.buckets
set file_size_limit = 2097152,
    allowed_mime_types = array['image/jpeg', 'application/pdf']
where id = 'tenant-docs';

-- Admin can view all uploaded documents in tenant-docs
create policy tenant_docs_admin_select on storage.objects
  for select to authenticated
  using (
    bucket_id = 'tenant-docs'
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'admin'
  );
