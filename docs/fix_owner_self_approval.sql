-- A new owner always starts as pending, whatever the client sends.
create or replace function public.guard_owner_insert()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  if coalesce((select auth.jwt()) -> 'app_metadata' ->> 'role', '') = 'owner' then
    new.approval_status := 'pending';
    new.approval_note := '';
    new.approved_at := null;
    new.approved_by := null;
  end if;
  return new;
end;
$$;
drop trigger if exists trg_a_guard_owner_insert on public.owners;
create trigger trg_a_guard_owner_insert
  before insert on public.owners
  for each row execute function public.guard_owner_insert();

