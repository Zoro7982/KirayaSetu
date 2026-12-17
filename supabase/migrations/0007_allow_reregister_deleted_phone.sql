-- KirayaSetu v6:
-- Allow previously deleted/vacated tenant mobile numbers to re-register cleanly
-- while preserving archived records and active-tenant uniqueness.

alter table public.tenants drop constraint if exists tenants_phone_key;

create unique index if not exists idx_tenants_active_phone_unique
  on public.tenants (phone)
  where phone is not null and lifecycle_status = 'active';

create or replace function public.find_stale_auth_user_by_email(p_email text)
returns uuid
language sql
security definer
set search_path = ''
as $$
  select u.id
  from auth.users u
  where lower(u.email) = lower(p_email)
    and not exists (select 1 from public.admins a where a.id = u.id)
    and not exists (select 1 from public.owners o where o.id = u.id)
    and not exists (
      select 1 from public.tenants t
      where t.auth_user_id = u.id and t.lifecycle_status = 'active'
    )
  limit 1;
$$;

revoke all on function public.find_stale_auth_user_by_email(text) from public, anon, authenticated;
grant execute on function public.find_stale_auth_user_by_email(text) to service_role;
