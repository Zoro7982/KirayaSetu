-- KirayaSetu 0014:
-- 1) S06: Scope public.owners SELECT RLS (own row, assigned tenant's owner via tenants or untamperable app_metadata.owner_id, or admin)
-- 2) S07: Require approval_status = 'approved' AND is_active = true on all Owner write policies, storage policies, and owner RPCs
-- 3) K01: Generalize owner_review_payment notifications beyond Cash-only (UPI / Bank / Other / Cash)
-- 4) S02: Add auth_ip_rate_limits table for per-IP throttling alongside account lockouts
-- 5) S14: Add admin_audit_logs table for impersonation & sensitive admin action audit trails
-- 6) R01: Add explicit EXECUTE grants for public RPC functions

create or replace function public.is_approved_active_owner()
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select exists (
    select 1
    from public.owners o
    where o.id = (select auth.uid())
      and o.approval_status = 'approved'
      and o.is_active = true
  );
$$;

-- S06: Scope owners SELECT RLS (replace permissive using (true))
drop policy if exists owners_select_authenticated on public.owners;
drop policy if exists owners_select_self on public.owners;
drop policy if exists owners_select_admin on public.owners;
drop policy if exists owners_select_assigned_tenant on public.owners;

create policy owners_select_self on public.owners
  for select to authenticated
  using (
    id = (select auth.uid())
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
  );

create policy owners_select_admin on public.owners
  for select to authenticated
  using (((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'admin');

create policy owners_select_assigned_tenant on public.owners
  for select to authenticated
  using (
    ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'tenant'
    and (
      exists (
        select 1 from public.tenants t
        where t.owner_id = owners.id
          and t.auth_user_id = (select auth.uid())
      )
      or owners.id::text = coalesce((select auth.jwt()) -> 'app_metadata' ->> 'owner_id', '')
    )
  );

-- Harden owners_update_self & guard_owner_update against self-tampering
drop policy if exists owners_update_self on public.owners;
create policy owners_update_self on public.owners
  for update to authenticated
  using (
    id = (select auth.uid())
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and is_active = true
  )
  with check (
    id = (select auth.uid())
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and is_active = true
  );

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

-- S07: Require approved & active owner in all Owner write policies
drop policy if exists tenants_insert_owner on public.tenants;
create policy tenants_insert_owner on public.tenants
  for insert to authenticated
  with check (
    owner_id = (select auth.uid())
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and public.is_approved_active_owner()
  );

drop policy if exists tenants_update_owner on public.tenants;
create policy tenants_update_owner on public.tenants
  for update to authenticated
  using (
    owner_id = (select auth.uid())
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and public.is_approved_active_owner()
  )
  with check (
    owner_id = (select auth.uid())
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and public.is_approved_active_owner()
  );

drop policy if exists hm_insert_owner on public.household_members;
create policy hm_insert_owner on public.household_members
  for insert to authenticated
  with check (
    ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and public.is_approved_active_owner()
    and exists (
      select 1 from public.tenants t
      where t.id = household_members.tenant_id
        and t.owner_id = (select auth.uid())
    )
  );

drop policy if exists hm_update_owner on public.household_members;
create policy hm_update_owner on public.household_members
  for update to authenticated
  using (
    ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and public.is_approved_active_owner()
    and exists (
      select 1 from public.tenants t
      where t.id = household_members.tenant_id
        and t.owner_id = (select auth.uid())
    )
  )
  with check (
    ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and public.is_approved_active_owner()
    and exists (
      select 1 from public.tenants t
      where t.id = household_members.tenant_id
        and t.owner_id = (select auth.uid())
    )
  );

drop policy if exists hm_delete_owner on public.household_members;
create policy hm_delete_owner on public.household_members
  for delete to authenticated
  using (
    ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and public.is_approved_active_owner()
    and exists (
      select 1 from public.tenants t
      where t.id = household_members.tenant_id
        and t.owner_id = (select auth.uid())
    )
  );

drop policy if exists rent_history_insert_owner on public.rent_history;
create policy rent_history_insert_owner on public.rent_history
  for insert to authenticated
  with check (
    owner_id = (select auth.uid())
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and public.is_approved_active_owner()
  );

drop policy if exists payments_insert_owner on public.payments;
create policy payments_insert_owner on public.payments
  for insert to authenticated
  with check (
    owner_id = (select auth.uid())
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and public.is_approved_active_owner()
  );

drop policy if exists payments_update_owner on public.payments;
create policy payments_update_owner on public.payments
  for update to authenticated
  using (
    owner_id = (select auth.uid())
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and public.is_approved_active_owner()
  )
  with check (
    owner_id = (select auth.uid())
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and public.is_approved_active_owner()
  );

drop policy if exists payments_delete_owner on public.payments;
create policy payments_delete_owner on public.payments
  for delete to authenticated
  using (
    owner_id = (select auth.uid())
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and public.is_approved_active_owner()
  );

drop policy if exists notifications_insert_owner on public.notifications;
create policy notifications_insert_owner on public.notifications
  for insert to authenticated
  with check (
    ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and public.is_approved_active_owner()
    and exists (
      select 1 from public.tenants t
      where t.id = notifications.tenant_id
        and t.owner_id = (select auth.uid())
    )
  );

-- S07 + S03: Owner storage write policies require approved & active owner
drop policy if exists tenant_docs_owner_insert on storage.objects;
create policy tenant_docs_owner_insert on storage.objects
  for insert to authenticated
  with check (
    bucket_id = 'tenant-docs'
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and public.is_approved_active_owner()
    and exists (
      select 1 from public.tenants t
      where t.id::text = (storage.foldername(name))[1]
        and t.owner_id = (select auth.uid())
    )
  );

drop policy if exists tenant_docs_owner_update on storage.objects;
create policy tenant_docs_owner_update on storage.objects
  for update to authenticated
  using (
    bucket_id = 'tenant-docs'
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and public.is_approved_active_owner()
    and exists (
      select 1 from public.tenants t
      where t.id::text = (storage.foldername(name))[1]
        and t.owner_id = (select auth.uid())
    )
  )
  with check (
    bucket_id = 'tenant-docs'
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and public.is_approved_active_owner()
    and exists (
      select 1 from public.tenants t
      where t.id::text = (storage.foldername(name))[1]
        and t.owner_id = (select auth.uid())
    )
  );

drop policy if exists tenant_docs_owner_delete on storage.objects;
create policy tenant_docs_owner_delete on storage.objects
  for delete to authenticated
  using (
    bucket_id = 'tenant-docs'
    and ((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'owner'
    and public.is_approved_active_owner()
    and exists (
      select 1 from public.tenants t
      where t.id::text = (storage.foldername(name))[1]
        and t.owner_id = (select auth.uid())
    )
  );

-- S07 + K01: Enforce approved active owner in owner RPCs & update payment notifications for all payment methods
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
  if not public.is_approved_active_owner() then
    raise exception 'OWNER_NOT_APPROVED: Only approved and active owners can update rent.';
  end if;

  perform set_config('app.rent_reason', coalesce(p_reason, ''), true);
  perform set_config('app.rent_effective_from', coalesce(p_effective_from::text, current_date::text), true);

  update public.tenants
  set monthly_rent = p_new_rent
  where id = p_tenant_id
    and owner_id = (select auth.uid())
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
  p_note text default ''::text
)
returns public.tenants
language plpgsql
set search_path = ''
as $$
declare
  v_row public.tenants;
  v_status text;
  v_role text;
begin
  v_role := coalesce((select auth.jwt()) -> 'app_metadata' ->> 'role', '');
  if v_role = 'owner' and not public.is_approved_active_owner() then
    raise exception 'OWNER_NOT_APPROVED: Only approved and active owners can review tenants.';
  end if;
  if p_decision not in ('approve', 'reject') then
    raise exception 'Decision must be approve or reject.';
  end if;

  v_status := case when p_decision = 'approve' then 'approved' else 'rejected' end;

  update public.tenants
  set approval_status = v_status,
      approval_note = coalesce(p_note, ''),
      approved_at = case when p_decision = 'approve' then now() else null end,
      approved_by = case when v_role = 'admin' then null else (select auth.uid()) end
  where id = p_tenant_id
    and (v_role = 'admin' or owner_id = (select auth.uid()))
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
      when p_decision = 'approve' then 'Your tenant profile and ID details have been approved.'
      else 'Changes were requested to your profile.' || case when coalesce(p_note, '') <> '' then ' Note: ' || p_note else '' end
    end,
    case
      when p_decision = 'approve' then 'आपकी प्रोफ़ाइल और पहचान पत्र को मंज़ूरी दे दी गई है।'
      else 'आपकी प्रोफ़ाइल में सुधार के लिए कहा गया है।' || case when coalesce(p_note, '') <> '' then ' टिप्पणी: ' || p_note else '' end
    end,
    jsonb_build_object('decision', p_decision, 'note', coalesce(p_note, ''))
  );

  return v_row;
end;
$$;

create or replace function public.owner_review_member(
  p_member_id uuid,
  p_decision text,
  p_reason text default ''::text
)
returns public.household_members
language plpgsql
set search_path = ''
as $$
declare
  v_member public.household_members;
  v_tenant public.tenants;
  v_action_en text;
  v_action_hi text;
  v_role text;
  v_reviewer uuid;
begin
  v_role := coalesce((select auth.jwt()) -> 'app_metadata' ->> 'role', '');
  if v_role = 'owner' and not public.is_approved_active_owner() then
    raise exception 'OWNER_NOT_APPROVED: Only approved and active owners can review co-residents.';
  end if;
  v_reviewer := case when v_role = 'admin' then null else (select auth.uid()) end;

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
    and (v_role = 'admin' or owner_id = (select auth.uid()));

  if v_tenant.id is null then
    raise exception 'Access denied.';
  end if;

  if p_decision = 'approve' then
    if v_member.status = 'pending_add' then
      update public.household_members
      set status = 'approved',
          rejection_reason = '',
          reviewed_by = v_reviewer,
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
          reviewed_by = v_reviewer,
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
          reviewed_by = v_reviewer,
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
          reviewed_by = v_reviewer,
          reviewed_at = now()
      where id = p_member_id
      returning * into v_member;
    else
      update public.household_members
      set status = 'approved',
          pending_payload = null,
          rejection_reason = coalesce(p_reason, ''),
          reviewed_by = v_reviewer,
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

create or replace function public.owner_review_payment(
  p_payment_id uuid,
  p_decision text,
  p_note text default ''::text
)
returns public.payments
language plpgsql
set search_path = ''
as $$
declare
  v_row public.payments;
  v_status text;
  v_role text;
  v_method_en text;
  v_method_hi text;
begin
  v_role := coalesce((select auth.jwt()) -> 'app_metadata' ->> 'role', '');
  if v_role = 'owner' and not public.is_approved_active_owner() then
    raise exception 'OWNER_NOT_APPROVED: Only approved and active owners can review payments.';
  end if;
  if p_decision not in ('approve', 'reject') then
    raise exception 'Decision must be approve or reject.';
  end if;

  v_status := case when p_decision = 'approve' then 'approved' else 'rejected' end;

  update public.payments
  set approval_status = v_status,
      review_note = coalesce(p_note, ''),
      reviewed_by = case when v_role = 'admin' then null else (select auth.uid()) end,
      reviewed_at = now()
  where id = p_payment_id
    and (v_role = 'admin' or owner_id = (select auth.uid()))
  returning * into v_row;

  if v_row.id is null then
    raise exception 'Payment not found or access denied.';
  end if;

  v_method_en := case v_row.payment_method
    when 'cash' then 'cash'
    when 'upi' then 'UPI / online'
    when 'bank_transfer' then 'bank transfer'
    else 'online'
  end;
  v_method_hi := case v_row.payment_method
    when 'cash' then 'नकद'
    when 'upi' then 'यूपीआई / ऑनलाइन'
    when 'bank_transfer' then 'बैंक ट्रांसफर'
    else 'ऑनलाइन'
  end;

  insert into public.notifications (
    tenant_id, type, title_en, title_hi, message_en, message_hi, metadata
  ) values (
    v_row.tenant_id,
    'payment_update',
    case when p_decision = 'approve' then 'Payment Approved' else 'Payment Rejected' end,
    case when p_decision = 'approve' then 'भुगतान मंज़ूर' else 'भुगतान अस्वीकार' end,
    case
      when p_decision = 'approve'
        then format('Approved your %s payment of ₹%s for %s.', v_method_en, to_char(v_row.amount_paid, 'FM999999990'), v_row.billing_month)
      else format('Rejected your %s payment of ₹%s for %s.%s', v_method_en, to_char(v_row.amount_paid, 'FM999999990'), v_row.billing_month,
        case when coalesce(p_note, '') <> '' then ' Reason: ' || p_note else '' end)
    end,
    case
      when p_decision = 'approve'
        then format('%s का आपका ₹%s %s भुगतान मंज़ूर कर लिया गया है।', v_row.billing_month, to_char(v_row.amount_paid, 'FM999999990'), v_method_hi)
      else format('%s का आपका ₹%s %s भुगतान अस्वीकार कर दिया गया है।%s', v_row.billing_month, to_char(v_row.amount_paid, 'FM999999990'), v_method_hi,
        case when coalesce(p_note, '') <> '' then ' कारण: ' || p_note else '' end)
    end,
    jsonb_build_object('payment_id', v_row.id, 'decision', p_decision, 'note', coalesce(p_note, ''), 'method', v_row.payment_method)
  );

  return v_row;
end;
$$;

create or replace function public.set_vacate_notice(
  p_tenant_id uuid,
  p_vacate_date date,
  p_reason text default ''
)
returns public.tenants
language plpgsql
security invoker
set search_path = ''
as $$
declare
  v_role text;
  v_uid uuid;
  v_row public.tenants;
begin
  v_role := coalesce((select auth.jwt()) -> 'app_metadata' ->> 'role', '');
  v_uid := (select auth.uid());

  if v_role not in ('owner', 'tenant') then
    raise exception 'Only owner or tenant can set a vacate notice.';
  end if;
  if v_role = 'owner' and not public.is_approved_active_owner() then
    raise exception 'OWNER_NOT_APPROVED: Only approved and active owners can set a vacate notice.';
  end if;
  if p_vacate_date is null then
    raise exception 'Vacate date is required.';
  end if;

  select * into v_row
  from public.tenants
  where id = p_tenant_id
    and lifecycle_status = 'active'
    and (
      (v_role = 'owner' and owner_id = v_uid)
      or (v_role = 'tenant' and auth_user_id = v_uid)
    );

  if v_row.id is null then
    raise exception 'Active tenant not found or access denied.';
  end if;
  if v_row.approval_status <> 'approved' then
    raise exception 'Room vacate option is only available after the tenant profile is approved.';
  end if;

  update public.tenants
  set vacate_requested_by = v_role,
      vacate_date = p_vacate_date,
      vacate_reason = coalesce(p_reason, ''),
      vacate_requested_at = now()
  where id = p_tenant_id
    and lifecycle_status = 'active'
    and approval_status = 'approved'
  returning * into v_row;

  if v_role = 'owner' then
    insert into public.notifications (
      tenant_id, type, title_en, title_hi, message_en, message_hi, metadata
    ) values (
      v_row.id,
      'general',
      'Vacate Notice from Owner',
      'मकान मालिक द्वारा खाली करने की सूचना',
      format(
        'The Owner has set your room vacate date to %s.%s',
        to_char(p_vacate_date, 'DD Mon YYYY'),
        case when coalesce(p_reason, '') <> '' then ' Note: ' || p_reason else '' end
      ),
      format(
        'मकान मालिक ने कमरा खाली करने की तारीख %s तय की है।%s',
        to_char(p_vacate_date, 'DD-MM-YYYY'),
        case when coalesce(p_reason, '') <> '' then ' टिप्पणी: ' || p_reason else '' end
      ),
      jsonb_build_object('vacate_date', p_vacate_date, 'by', 'owner', 'reason', coalesce(p_reason, ''))
    );
  end if;

  return v_row;
end;
$$;

create or replace function public.cancel_vacate_notice(p_tenant_id uuid)
returns public.tenants
language plpgsql
security invoker
set search_path = ''
as $$
declare
  v_role text;
  v_uid uuid;
  v_row public.tenants;
begin
  v_role := coalesce((select auth.jwt()) -> 'app_metadata' ->> 'role', '');
  v_uid := (select auth.uid());

  if v_role = 'owner' and not public.is_approved_active_owner() then
    raise exception 'OWNER_NOT_APPROVED: Only approved and active owners can cancel vacate notices.';
  end if;

  update public.tenants
  set vacate_requested_by = null,
      vacate_date = null,
      vacate_reason = '',
      vacate_requested_at = null
  where id = p_tenant_id
    and lifecycle_status = 'active'
    and (
      (v_role = 'owner' and owner_id = v_uid)
      or (v_role = 'tenant' and auth_user_id = v_uid)
    )
  returning * into v_row;

  if v_row.id is null then
    raise exception 'Active tenant not found or access denied.';
  end if;

  return v_row;
end;
$$;

-- S02: Per-IP rate limit tracking for auth-pin
create table if not exists public.auth_ip_rate_limits (
  ip_key text primary key,
  failures integer not null default 0,
  stage integer not null default 0,
  window_started_at timestamptz not null default now(),
  locked_until timestamptz,
  last_attempt_at timestamptz not null default now()
);
alter table public.auth_ip_rate_limits enable row level security;
grant all on public.auth_ip_rate_limits to service_role;

-- S14: Admin impersonation audit logs
create table if not exists public.admin_audit_logs (
  id uuid primary key default gen_random_uuid(),
  admin_user_id uuid references auth.users(id) on delete set null,
  action text not null,
  target_role text not null default '',
  target_id uuid,
  target_label text not null default '',
  reason text not null default '',
  ip_address text not null default '',
  created_at timestamptz not null default now()
);
alter table public.admin_audit_logs enable row level security;
drop policy if exists admin_audit_logs_admin_select on public.admin_audit_logs;
create policy admin_audit_logs_admin_select on public.admin_audit_logs
  for select to authenticated
  using (((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'admin');

grant select on public.admin_audit_logs to authenticated;
grant all on public.admin_audit_logs to service_role;

-- R01: Explicit function execute grants (least privilege)
revoke all on function public.is_approved_active_owner() from public, anon;
grant execute on function public.is_approved_active_owner() to authenticated, service_role;

revoke all on function public.owner_update_rent(uuid, numeric, date, text) from public, anon;
grant execute on function public.owner_update_rent(uuid, numeric, date, text) to authenticated, service_role;

revoke all on function public.owner_review_tenant(uuid, text, text) from public, anon;
grant execute on function public.owner_review_tenant(uuid, text, text) to authenticated, service_role;

revoke all on function public.owner_review_member(uuid, text, text) from public, anon;
grant execute on function public.owner_review_member(uuid, text, text) to authenticated, service_role;

revoke all on function public.owner_review_payment(uuid, text, text) from public, anon;
grant execute on function public.owner_review_payment(uuid, text, text) to authenticated, service_role;

revoke all on function public.set_vacate_notice(uuid, date, text) from public, anon;
grant execute on function public.set_vacate_notice(uuid, date, text) to authenticated, service_role;

revoke all on function public.cancel_vacate_notice(uuid) from public, anon;
grant execute on function public.cancel_vacate_notice(uuid) to authenticated, service_role;

revoke all on function public.admin_review_owner(uuid, text, text) from public, anon;
grant execute on function public.admin_review_owner(uuid, text, text) to authenticated, service_role;

revoke all on function public.admin_restore_tenant(uuid) from public, anon;
grant execute on function public.admin_restore_tenant(uuid) to authenticated, service_role;
