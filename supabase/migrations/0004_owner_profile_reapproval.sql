-- Require Admin re-approval whenever an Owner updates their profile details
-- (name, phone, property_name, property_address). Language changes do not reset approval.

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
    then
      raise exception 'OWNER_FORBIDDEN_FIELDS: Only Admin can modify owner approval status.';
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

create trigger trg_guard_owner_update
  before update on public.owners
  for each row execute function public.guard_owner_update();
