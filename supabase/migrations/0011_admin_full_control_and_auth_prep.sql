-- 0011:
-- 1) Allow Admin to restore both 'deleted' and 'vacated' tenants cleanly back to 'active'
-- 2) Grant Admin INSERT RLS on rent_history so Admin profile edits changing rent record history cleanly
-- 3) Add nullable email + auth_provider columns on owners/tenants/admins for future Google Sign-In & OTP login

drop policy if exists rent_history_admin_insert on public.rent_history;
create policy rent_history_admin_insert on public.rent_history
  for insert to authenticated
  with check (((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'admin');

alter table public.owners
  add column if not exists email text,
  add column if not exists auth_provider text not null default 'pin';

alter table public.tenants
  add column if not exists email text,
  add column if not exists auth_provider text not null default 'pin';

alter table public.admins
  add column if not exists email text,
  add column if not exists auth_provider text not null default 'pin';

create unique index if not exists idx_owners_email_unique
  on public.owners (lower(email)) where email is not null;

create unique index if not exists idx_tenants_active_email_unique
  on public.tenants (lower(email)) where email is not null and lifecycle_status = 'active';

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
    raise exception 'ADMIN_ONLY: Only Admin can restore tenants.';
  end if;

  select * into v_row from public.tenants where id = p_tenant_id;
  if v_row.id is null then
    raise exception 'Tenant not found.';
  end if;

  if v_row.lifecycle_status = 'vacated' then
    if v_row.phone is not null then
      v_has_phone_conflict :=
        exists (select 1 from public.tenants t where t.id <> p_tenant_id and t.phone = v_row.phone and t.lifecycle_status = 'active')
        or exists (select 1 from public.owners o where o.phone = v_row.phone)
        or exists (select 1 from public.admins a where a.phone = v_row.phone);

      if v_has_phone_conflict then
        raise exception 'PHONE_CONFLICT: Another active account already uses mobile %. Edit the vacated tenant phone number first before restoring to Active.', v_row.phone;
      end if;
    end if;

    update public.tenants
    set lifecycle_status = 'active',
        is_active = true,
        vacated_at = null,
        vacate_date = null,
        vacate_reason = '',
        vacate_requested_by = null,
        vacate_requested_at = null,
        retention_until = null
    where id = p_tenant_id
    returning * into v_row;

    return v_row;
  end if;

  if v_row.lifecycle_status <> 'deleted' then
    raise exception 'Tenant is already active.';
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
