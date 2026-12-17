-- KirayaSetu v7:
-- Allow Admin to view and approve/reject all Pending Approvals (Owners, Tenants, Co-Residents, Cash Payments).

create policy hm_admin_update on public.household_members
  for update to authenticated
  using (((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'admin')
  with check (((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'admin');

create policy payments_admin_update on public.payments
  for update to authenticated
  using (((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'admin')
  with check (((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'admin');

create policy notifications_admin_insert on public.notifications
  for insert to authenticated
  with check (((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'admin');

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
begin
  v_role := coalesce((select auth.jwt()) -> 'app_metadata' ->> 'role', '');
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

  insert into public.notifications (
    tenant_id, type, title_en, title_hi, message_en, message_hi, metadata
  ) values (
    v_row.tenant_id,
    'payment_update',
    case when p_decision = 'approve' then 'Cash Payment Approved' else 'Cash Payment Rejected' end,
    case when p_decision = 'approve' then 'नकद भुगतान मंज़ूर' else 'नकद भुगतान अस्वीकार' end,
    case
      when p_decision = 'approve'
        then format('Approved your cash payment of ₹%s for %s.', to_char(v_row.amount_paid, 'FM999999990'), v_row.billing_month)
      else format('Rejected your cash payment of ₹%s for %s.%s', to_char(v_row.amount_paid, 'FM999999990'), v_row.billing_month,
        case when coalesce(p_note, '') <> '' then ' Reason: ' || p_note else '' end)
    end,
    case
      when p_decision = 'approve'
        then format('%s का आपका ₹%s नकद भुगतान मंज़ूर कर लिया गया है।', v_row.billing_month, to_char(v_row.amount_paid, 'FM999999990'))
      else format('%s का आपका ₹%s नकद भुगतान अस्वीकार कर दिया गया है।%s', v_row.billing_month, to_char(v_row.amount_paid, 'FM999999990'),
        case when coalesce(p_note, '') <> '' then ' कारण: ' || p_note else '' end)
    end,
    jsonb_build_object('payment_id', v_row.id, 'decision', p_decision, 'note', coalesce(p_note, ''))
  );

  return v_row;
end;
$$;
