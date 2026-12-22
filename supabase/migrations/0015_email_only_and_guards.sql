-- KirayaSetu 0015: S08 notification column guard trigger & email lookup indexes.
-- Note: 0013 and 0014 remain untouched as already applied.

begin;

-- S08: Defense-in-depth trigger preventing tenants/non-admins from rewriting
-- notification text or ownership even if column privileges are ever altered.
create or replace function public.guard_notification_update()
returns trigger
language plpgsql
set search_path = ''
as $$
declare
  v_role text;
begin
  v_role := coalesce(auth.jwt() -> 'app_metadata' ->> 'role', '');
  if v_role = '' and session_user in ('postgres', 'service_role') then
    return new;
  end if;
  if v_role = 'admin' then
    return new;
  end if;

  if new.id is distinct from old.id
     or new.tenant_id is distinct from old.tenant_id
     or new.type is distinct from old.type
     or new.title_en is distinct from old.title_en
     or new.title_hi is distinct from old.title_hi
     or new.message_en is distinct from old.message_en
     or new.message_hi is distinct from old.message_hi
     or new.created_at is distinct from old.created_at then
    raise exception 'NOTIFICATION_FIELDS_LOCKED: Only is_read may be updated.';
  end if;

  return new;
end;
$$;

revoke all on function public.guard_notification_update() from public, anon;

drop trigger if exists trg_guard_notification_update on public.notifications;
create trigger trg_guard_notification_update
  before update on public.notifications
  for each row execute function public.guard_notification_update();

-- Case-insensitive email lookup indexes for email-only login & reset flows
create index if not exists idx_admins_email_lower on public.admins (lower(email)) where email is not null;
create index if not exists idx_owners_email_lower on public.owners (lower(email)) where email is not null;
create index if not exists idx_tenants_active_email_lower on public.tenants (lower(email)) where lifecycle_status = 'active' and email is not null;

commit;
