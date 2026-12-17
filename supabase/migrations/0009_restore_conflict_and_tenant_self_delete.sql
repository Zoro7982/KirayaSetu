-- KirayaSetu v8:
-- Handle restore conflict when a soft-deleted tenant's mobile number already re-registered:
-- restores the old record into Owner's Old Tenants (vacated/read-only history) with phone string preserved.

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
  v_has_phone_conflict boolean := false;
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

  if v_target_status = 'active' and v_row.phone is not null then
    v_has_phone_conflict :=
      exists (select 1 from public.tenants t where t.id <> p_tenant_id and t.phone = v_row.phone and t.lifecycle_status = 'active')
      or exists (select 1 from public.owners o where o.phone = v_row.phone)
      or exists (select 1 from public.admins a where a.phone = v_row.phone);

    if v_has_phone_conflict then
      v_target_status := 'vacated';
    end if;
  end if;

  update public.tenants
  set lifecycle_status = v_target_status,
      is_active = (v_target_status = 'active'),
      vacated_at = case when v_target_status = 'vacated' then coalesce(v_row.vacated_at, now()) else v_row.vacated_at end,
      retention_until = case when v_target_status = 'vacated' then coalesce(v_row.retention_until, now() + interval '183 days') else v_row.retention_until end,
      deleted_at = null,
      deleted_by = null,
      restore_until = null,
      pre_delete_status = null
  where id = p_tenant_id
  returning * into v_row;

  return v_row;
end;
$$;
