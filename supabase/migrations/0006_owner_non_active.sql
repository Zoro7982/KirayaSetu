-- KirayaSetu v5:
-- Admin "Non-Active Users" lifecycle for Owners and their linked Tenants,
-- allowing deactivation -> restore OR permanent deletion of Owner + all linked data.

alter table public.owners
  add column if not exists is_active boolean not null default true,
  add column if not exists deactivated_at timestamptz,
  add column if not exists deactivated_by uuid references auth.users(id) on delete set null;

create index if not exists idx_owners_is_active on public.owners (is_active, created_at desc);

alter table public.tenants drop constraint if exists tenants_lifecycle_status_check;
alter table public.tenants
  add constraint tenants_lifecycle_status_check
    check (lifecycle_status in ('active', 'vacated', 'deleted', 'inactive')),
  add column if not exists pre_inactive_status text;
