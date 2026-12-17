-- KirayaSetu v4:
-- 1. Vacate notice workflow (Owner <-> Tenant alert, Owner confirmation deletes tenant auth account, keeps data in Old Tenants for 6 months)
-- 2. Owner soft-delete tenant (deletes tenant auth account, removes from Owner view, keeps for Admin restore for 2 weeks / 14 days)

alter table public.tenants
  add column if not exists lifecycle_status text not null default 'active'
    check (lifecycle_status in ('active', 'vacated', 'deleted')),
  add column if not exists vacate_requested_by text
    check (vacate_requested_by is null or vacate_requested_by in ('owner', 'tenant')),
  add column if not exists vacate_date date,
  add column if not exists vacate_reason text not null default '',
  add column if not exists vacate_requested_at timestamptz,
  add column if not exists vacated_at timestamptz,
  add column if not exists retention_until timestamptz,
  add column if not exists deleted_at timestamptz,
  add column if not exists deleted_by uuid references auth.users(id) on delete set null,
  add column if not exists restore_until timestamptz,
  add column if not exists pre_delete_status text;

create index if not exists idx_tenants_lifecycle on public.tenants (owner_id, lifecycle_status);
create index if not exists idx_tenants_restore_until on public.tenants (restore_until) where lifecycle_status = 'deleted';

-- Update guard_tenant_update to protect lifecycle/vacate/delete columns from direct tampering by tenants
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
    then
      raise exception 'TENANT_FORBIDDEN_FIELDS: Only owner can modify rent, approval status, lifecycle, or ownership.';
    end if;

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

-- Allow Admin to update tenants (for restoring deleted tenants within 2 weeks)
create policy tenants_admin_update on public.tenants
  for update to authenticated
  using (((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'admin')
  with check (((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'admin');

-- Allow tenants & owners to schedule or cancel a vacate notice and notify each other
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
  if p_vacate_date is null then
    raise exception 'Vacate date is required.';
  end if;

  update public.tenants
  set vacate_requested_by = v_role,
      vacate_date = p_vacate_date,
      vacate_reason = coalesce(p_reason, ''),
      vacate_requested_at = now()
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

create or replace function public.admin_restore_tenant(p_tenant_id uuid)
returns public.tenants
language plpgsql
security invoker
set search_path = ''
as $$
declare
  v_role text;
  v_row public.tenants;
  v_target_status text;
begin
  v_role := coalesce((select auth.jwt()) -> 'app_metadata' ->> 'role', '');
  if v_role <> 'admin' then
    raise exception 'ADMIN_ONLY: Only Admin can restore deleted tenants.';
  end if;

  select * into v_row from public.tenants where id = p_tenant_id;
  if v_row.id is null then
    raise exception 'Tenant not found.';
  end if;
  if v_row.lifecycle_status <> 'deleted' then
    raise exception 'Tenant is not deleted.';
  end if;
  if v_row.restore_until is null or now() > v_row.restore_until then
    raise exception 'RESTORE_WINDOW_EXPIRED: The 2-week restoration window has expired.';
  end if;

  v_target_status := case when v_row.pre_delete_status = 'vacated' then 'vacated' else 'active' end;

  update public.tenants
  set lifecycle_status = v_target_status,
      is_active = (v_target_status = 'active'),
      deleted_at = null,
      deleted_by = null,
      restore_until = null,
      pre_delete_status = null
  where id = p_tenant_id
  returning * into v_row;

  return v_row;
end;
$$;
