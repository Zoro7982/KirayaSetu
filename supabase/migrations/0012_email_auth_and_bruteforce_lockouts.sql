-- 0012:
-- 1) Track email verification status on owners, tenants, admins (old users must link & verify email before continuing)
-- 2) Persistent progressive brute-force lockout table (3 fails -> 1m -> 2m -> 4m -> 1h -> 24h admin-only unlock)
-- 3) Single-use OAuth handoff table for seamless Android Chrome -> APK Google Sign-In

alter table public.owners
  add column if not exists email_verified boolean not null default false;

alter table public.tenants
  add column if not exists email_verified boolean not null default false;

alter table public.admins
  add column if not exists email_verified boolean not null default false;

create unique index if not exists idx_admins_email_unique
  on public.admins (lower(email)) where email is not null;

create table if not exists public.auth_lockouts (
  identifier text primary key,
  user_id uuid references auth.users(id) on delete cascade,
  role text not null default 'unknown',
  display_name text not null default '',
  email text,
  phone text,
  consecutive_failures integer not null default 0,
  stage integer not null default 0,
  locked_until timestamptz,
  requires_admin_unlock boolean not null default false,
  last_attempt_at timestamptz not null default now(),
  unlocked_at timestamptz,
  unlocked_by uuid references auth.users(id) on delete set null
);

alter table public.auth_lockouts enable row level security;

drop policy if exists auth_lockouts_admin_select on public.auth_lockouts;
create policy auth_lockouts_admin_select on public.auth_lockouts
  for select to authenticated
  using (((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'admin');

create table if not exists public.oauth_handoffs (
  id text primary key,
  payload jsonb not null,
  expires_at timestamptz not null default (now() + interval '5 minutes'),
  created_at timestamptz not null default now()
);

alter table public.oauth_handoffs enable row level security;
