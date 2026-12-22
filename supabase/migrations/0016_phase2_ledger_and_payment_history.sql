-- KirayaSetu 0016: Phase 2 — IST Clocks, Immutable Monthly Dues, Effective-Date Rent Schedule,
-- Append-Only Payment History (Reject/Reverse with Reason), and SQL Aggregates (500-tenant scale).
begin;

-- =====================================================================
-- 1. Asia/Kolkata (IST) Date & Month Helpers + Table Default Fixes (K04)
-- =====================================================================
create or replace function public.ks_date_ist(p_ts timestamptz default now())
returns date
language sql
stable
set search_path = ''
as $$
  select (coalesce(p_ts, now()) at time zone 'Asia/Kolkata')::date;
$$;

create or replace function public.ks_month_ist(p_ts timestamptz default now())
returns text
language sql
stable
set search_path = ''
as $$
  select to_char((coalesce(p_ts, now()) at time zone 'Asia/Kolkata')::date, 'YYYY-MM');
$$;

create or replace function public.ks_month_due_date(p_month text, p_due_day integer default 1)
returns date
language plpgsql
immutable
set search_path = ''
as $$
declare
  v_start date;
  v_last_day integer;
  v_day integer;
begin
  if p_month is null or p_month !~ '^[0-9]{4}-(0[1-9]|1[0-2])$' then
    raise exception 'PAYMENT_BAD_MONTH: Billing month must be YYYY-MM.';
  end if;
  v_start := to_date(p_month || '-01', 'YYYY-MM-DD');
  v_last_day := extract(day from (v_start + interval '1 month - 1 day')::date)::integer;
  v_day := least(greatest(coalesce(p_due_day, 1), 1), v_last_day);
  return (v_start + (v_day - 1) * interval '1 day')::date;
end;
$$;

alter table public.tenants alter column move_in_date set default public.ks_date_ist(now());
alter table public.rent_history alter column effective_from set default public.ks_date_ist(now());
alter table public.payments alter column payment_date set default public.ks_date_ist(now());

-- =====================================================================
-- 2. Rent Schedule (E02, E18) & Effective-Date Resolution
-- =====================================================================
alter table public.rent_history
  add column if not exists created_by_user_id uuid references auth.users(id) on delete set null,
  add column if not exists created_by_role text not null default 'owner';

create index if not exists idx_rent_history_effective
  on public.rent_history (tenant_id, effective_from desc, created_at desc, id desc);

create or replace function public.effective_rent_record(
  p_tenant_id uuid,
  p_as_of date
)
returns table (
  expected_rent numeric(10,2),
  rent_status text,
  source_rent_history_id uuid
)
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  v_rh record;
  v_future record;
  v_tenant_rent numeric(10,2);
begin
  select rh.id, rh.new_rent
    into v_rh
  from public.rent_history rh
  where rh.tenant_id = p_tenant_id
    and rh.effective_from <= p_as_of
  order by rh.effective_from desc, rh.created_at desc, rh.id desc
  limit 1;

  if found then
    if coalesce(v_rh.new_rent, 0) > 0 then
      return query select v_rh.new_rent, 'set'::text, v_rh.id;
    else
      return query select 0::numeric(10,2), 'not_set'::text, v_rh.id;
    end if;
    return;
  end if;

  -- If only future changes exist after p_as_of, recover prior rent from the earliest scheduled change.
  select rh.old_rent
    into v_future
  from public.rent_history rh
  where rh.tenant_id = p_tenant_id
  order by rh.effective_from asc, rh.created_at asc, rh.id asc
  limit 1;

  if found then
    if coalesce(v_future.old_rent, 0) > 0 then
      return query select v_future.old_rent, 'set'::text, null::uuid;
    else
      return query select 0::numeric(10,2), 'not_set'::text, null::uuid;
    end if;
    return;
  end if;

  select coalesce(t.monthly_rent, 0)::numeric(10,2)
    into v_tenant_rent
  from public.tenants t
  where t.id = p_tenant_id;

  if coalesce(v_tenant_rent, 0) > 0 then
    return query select v_tenant_rent, 'set'::text, null::uuid;
  else
    return query select 0::numeric(10,2), 'not_set'::text, null::uuid;
  end if;
end;
$$;

-- =====================================================================
-- 3. Immutable Monthly Rent Records (public.monthly_dues) (E01, D04)
-- =====================================================================
create table if not exists public.monthly_dues (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references public.tenants(id) on delete cascade,
  owner_id uuid not null references public.owners(id) on delete restrict,
  billing_month text not null check (billing_month ~ '^[0-9]{4}-(0[1-9]|1[0-2])$'),
  expected_rent numeric(10,2) not null check (expected_rent >= 0),
  rent_status text not null check (rent_status in ('set', 'not_set')),
  due_date date not null,
  source_rent_history_id uuid references public.rent_history(id) on delete set null,
  created_at timestamptz not null default now(),
  unique (tenant_id, billing_month)
);

create index if not exists idx_monthly_dues_owner_month
  on public.monthly_dues (owner_id, billing_month, tenant_id);
create index if not exists idx_monthly_dues_tenant_month
  on public.monthly_dues (tenant_id, billing_month desc);

alter table public.monthly_dues enable row level security;

drop policy if exists monthly_dues_select_owner on public.monthly_dues;
create policy monthly_dues_select_owner on public.monthly_dues
  for select to authenticated
  using (owner_id = (select auth.uid()));

drop policy if exists monthly_dues_select_tenant on public.monthly_dues;
create policy monthly_dues_select_tenant on public.monthly_dues
  for select to authenticated
  using (
    exists (
      select 1 from public.tenants t
      where t.id = monthly_dues.tenant_id
        and t.auth_user_id = (select auth.uid())
    )
  );

drop policy if exists monthly_dues_select_admin on public.monthly_dues;
create policy monthly_dues_select_admin on public.monthly_dues
  for select to authenticated
  using (((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'admin');

revoke all on public.monthly_dues from public, anon;
grant select on public.monthly_dues to authenticated;
grant all on public.monthly_dues to service_role;

create or replace function public.guard_monthly_dues_immutable()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  if tg_op = 'DELETE' then
    -- Allow FK cascade when permanently purging a tenant row.
    if not exists (select 1 from public.tenants t where t.id = old.tenant_id) then
      return old;
    end if;
    if current_setting('app.allow_dues_delete', true) = '1' then
      return old;
    end if;
    raise exception 'MONTHLY_DUES_IMMUTABLE: Monthly rent records cannot be deleted.';
  end if;

  if tg_op = 'UPDATE' then
    -- Allow single resolution from rent_status='not_set' -> 'set' only by trusted writer RPC.
    if old.rent_status = 'not_set'
       and new.rent_status = 'set'
       and current_setting('app.dues_writer', true) = '1'
       and new.id = old.id
       and new.tenant_id = old.tenant_id
       and new.owner_id = old.owner_id
       and new.billing_month = old.billing_month
    then
      return new;
    end if;
    raise exception 'MONTHLY_DUES_IMMUTABLE: Monthly rent records are fixed once created.';
  end if;

  return new;
end;
$$;

drop trigger if exists trg_guard_monthly_dues_immutable on public.monthly_dues;
create trigger trg_guard_monthly_dues_immutable
  before update or delete on public.monthly_dues
  for each row execute function public.guard_monthly_dues_immutable();

create or replace function public.ensure_single_month_due(
  p_tenant_id uuid,
  p_owner_id uuid,
  p_month text
)
returns public.monthly_dues
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_row public.monthly_dues;
  v_due_day integer;
  v_month_end date;
  v_eff record;
begin
  if p_month is null or p_month !~ '^[0-9]{4}-(0[1-9]|1[0-2])$' then
    raise exception 'PAYMENT_BAD_MONTH: Billing month must be YYYY-MM.';
  end if;

  select * into v_row
  from public.monthly_dues
  where tenant_id = p_tenant_id
    and billing_month = p_month;

  if found then
    return v_row;
  end if;

  select coalesce(t.rent_due_day, 1) into v_due_day
  from public.tenants t
  where t.id = p_tenant_id;

  v_month_end := (to_date(p_month || '-01', 'YYYY-MM-DD') + interval '1 month - 1 day')::date;
  select * into v_eff from public.effective_rent_record(p_tenant_id, v_month_end);

  insert into public.monthly_dues (
    tenant_id, owner_id, billing_month, expected_rent, rent_status, due_date, source_rent_history_id
  ) values (
    p_tenant_id,
    p_owner_id,
    p_month,
    coalesce(v_eff.expected_rent, 0),
    coalesce(v_eff.rent_status, 'not_set'),
    public.ks_month_due_date(p_month, coalesce(v_due_day, 1)),
    v_eff.source_rent_history_id
  )
  on conflict (tenant_id, billing_month) do nothing;

  select * into v_row
  from public.monthly_dues
  where tenant_id = p_tenant_id
    and billing_month = p_month;

  return v_row;
end;
$$;

create or replace function public.ensure_monthly_dues(
  p_owner_id uuid default null,
  p_tenant_id uuid default null,
  p_through_month text default null,
  p_as_of_ts timestamptz default null
)
returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_role text;
  v_uid uuid;
  v_caller_role text;
  v_now timestamptz;
  v_curr_month text;
  v_through text;
  v_inserted integer := 0;
begin
  v_role := coalesce((select auth.jwt()) -> 'app_metadata' ->> 'role', '');
  v_uid := (select auth.uid());
  v_caller_role := coalesce(nullif(nullif(current_setting('role', true), ''), 'none'), session_user);

  if v_role = '' and v_caller_role in ('postgres', 'service_role') then
    v_now := coalesce(p_as_of_ts, now());
  elsif v_role in ('owner', 'tenant', 'admin') then
    -- Authenticated callers cannot spoof server time.
    v_now := now();
  else
    raise exception 'ACCESS_DENIED: Authentication required.';
  end if;

  if v_role = 'owner' then
    p_owner_id := v_uid;
  elsif v_role = 'tenant' then
    select t.id, t.owner_id into p_tenant_id, p_owner_id
    from public.tenants t
    where t.auth_user_id = v_uid
    limit 1;
    if p_tenant_id is null then
      return 0;
    end if;
  end if;

  v_curr_month := public.ks_month_ist(v_now);
  v_through := least(coalesce(nullif(btrim(p_through_month), ''), v_curr_month), v_curr_month);
  if v_through !~ '^[0-9]{4}-(0[1-9]|1[0-2])$' then
    v_through := v_curr_month;
  end if;

  with target_tenants as (
    select
      t.id as tenant_id,
      t.owner_id,
      t.rent_due_day,
      to_date(to_char(coalesce(t.move_in_date, public.ks_date_ist(t.created_at)), 'YYYY-MM') || '-01', 'YYYY-MM-DD') as start_m,
      case
        when t.lifecycle_status = 'vacated' then
          least(
            to_date(v_through || '-01', 'YYYY-MM-DD'),
            to_date(to_char(coalesce(public.ks_date_ist(t.vacated_at), t.vacate_date, public.ks_date_ist(v_now)), 'YYYY-MM') || '-01', 'YYYY-MM-DD')
          )
        else
          to_date(v_through || '-01', 'YYYY-MM-DD')
      end as end_m
    from public.tenants t
    where t.approval_status = 'approved'
      and t.lifecycle_status in ('active', 'vacated')
      and (p_owner_id is null or t.owner_id = p_owner_id)
      and (p_tenant_id is null or t.id = p_tenant_id)
  ),
  month_grid as (
    select
      tt.tenant_id,
      tt.owner_id,
      tt.rent_due_day,
      to_char(gs.m_start::date, 'YYYY-MM') as billing_month,
      (gs.m_start::date + interval '1 month - 1 day')::date as month_end
    from target_tenants tt
    cross join lateral generate_series(tt.start_m, tt.end_m, interval '1 month') as gs(m_start)
    where tt.start_m <= tt.end_m
  ),
  missing_months as (
    select mg.*
    from month_grid mg
    where not exists (
      select 1 from public.monthly_dues md
      where md.tenant_id = mg.tenant_id
        and md.billing_month = mg.billing_month
    )
  )
  insert into public.monthly_dues (
    tenant_id, owner_id, billing_month, expected_rent, rent_status, due_date, source_rent_history_id
  )
  select
    mm.tenant_id,
    mm.owner_id,
    mm.billing_month,
    eff.expected_rent,
    eff.rent_status,
    public.ks_month_due_date(mm.billing_month, mm.rent_due_day),
    eff.source_rent_history_id
  from missing_months mm
  cross join lateral public.effective_rent_record(mm.tenant_id, mm.month_end) eff
  on conflict (tenant_id, billing_month) do nothing;

  get diagnostics v_inserted = row_count;
  return v_inserted;
end;
$$;

-- =====================================================================
-- 4. Rent Triggers & Effective-Date Schedule RPC (E02, K04, D04)
-- =====================================================================
create or replace function public.on_tenant_rent_change()
returns trigger
language plpgsql
security invoker
set search_path = ''
as $$
declare
  v_reason text;
  v_effective date;
  v_diff numeric(10,2);
  v_had_prior_rent boolean;
  v_uid uuid;
  v_role text;
begin
  if current_setting('app.skip_rent_trigger', true) = '1' then
    return new;
  end if;

  v_uid := (select auth.uid());
  v_role := coalesce(nullif((select auth.jwt()) -> 'app_metadata' ->> 'role', ''), 'owner');
  v_reason := coalesce(nullif(current_setting('app.rent_reason', true), ''), '');
  v_effective := coalesce(nullif(current_setting('app.rent_effective_from', true), '')::date, least(public.ks_date_ist(now()), coalesce(new.move_in_date, public.ks_date_ist(now()))));

  if TG_OP = 'INSERT' then
    if coalesce(new.monthly_rent, 0) > 0 then
      insert into public.rent_history (tenant_id, owner_id, old_rent, new_rent, effective_from, reason, created_by_user_id, created_by_role)
      values (new.id, new.owner_id, 0, new.monthly_rent, v_effective, v_reason, v_uid, v_role);

      insert into public.notifications (
        tenant_id, type, title_en, title_hi, message_en, message_hi, metadata
      ) values (
        new.id,
        'rent_change',
        'Monthly Rent Set',
        'मासिक किराया तय हुआ',
        format(
          'Your monthly rent is ₹%s, effective %s.%s',
          to_char(new.monthly_rent, 'FM999999990'),
          to_char(v_effective, 'DD Mon YYYY'),
          case when v_reason <> '' then ' Note: ' || v_reason else '' end
        ),
        format(
          'आपका मासिक किराया ₹%s है, लागू तिथि: %s।%s',
          to_char(new.monthly_rent, 'FM999999990'),
          to_char(v_effective, 'DD-MM-YYYY'),
          case when v_reason <> '' then ' टिप्पणी: ' || v_reason else '' end
        ),
        jsonb_build_object(
          'old_rent', 0,
          'new_rent', new.monthly_rent,
          'diff', new.monthly_rent,
          'effective_from', v_effective,
          'reason', v_reason
        )
      );
    end if;
    return new;
  end if;

  if new.monthly_rent is distinct from old.monthly_rent then
    v_had_prior_rent := exists (
      select 1 from public.rent_history rh
      where rh.tenant_id = new.id
        and rh.new_rent > 0
    );

    insert into public.rent_history (tenant_id, owner_id, old_rent, new_rent, effective_from, reason, created_by_user_id, created_by_role)
    values (new.id, new.owner_id, old.monthly_rent, new.monthly_rent, v_effective, v_reason, v_uid, v_role);

    if coalesce(old.monthly_rent, 0) = 0 and not v_had_prior_rent and new.monthly_rent > 0 then
      insert into public.notifications (
        tenant_id, type, title_en, title_hi, message_en, message_hi, metadata
      ) values (
        new.id,
        'rent_change',
        'Monthly Rent Set',
        'मासिक किराया तय हुआ',
        format(
          'Your monthly rent is ₹%s, effective %s.%s',
          to_char(new.monthly_rent, 'FM999999990'),
          to_char(v_effective, 'DD Mon YYYY'),
          case when v_reason <> '' then ' Note: ' || v_reason else '' end
        ),
        format(
          'आपका मासिक किराया ₹%s है, लागू तिथि: %s।%s',
          to_char(new.monthly_rent, 'FM999999990'),
          to_char(v_effective, 'DD-MM-YYYY'),
          case when v_reason <> '' then ' टिप्पणी: ' || v_reason else '' end
        ),
        jsonb_build_object(
          'old_rent', old.monthly_rent,
          'new_rent', new.monthly_rent,
          'diff', new.monthly_rent,
          'effective_from', v_effective,
          'reason', v_reason
        )
      );
    elsif new.monthly_rent > old.monthly_rent then
      v_diff := new.monthly_rent - old.monthly_rent;
      insert into public.notifications (
        tenant_id, type, title_en, title_hi, message_en, message_hi, metadata
      ) values (
        new.id,
        'rent_increase',
        'Rent Increased',
        'किराया बढ़ाया गया है',
        format(
          'Your monthly rent has increased from ₹%s to ₹%s (+₹%s), effective %s.%s',
          to_char(old.monthly_rent, 'FM999999990'),
          to_char(new.monthly_rent, 'FM999999990'),
          to_char(v_diff, 'FM999999990'),
          to_char(v_effective, 'DD Mon YYYY'),
          case when v_reason <> '' then ' Reason: ' || v_reason else '' end
        ),
        format(
          'आपका मासिक किराया ₹%s से बढ़कर ₹%s (+₹%s) हो गया है, लागू तिथि: %s।%s',
          to_char(old.monthly_rent, 'FM999999990'),
          to_char(new.monthly_rent, 'FM999999990'),
          to_char(v_diff, 'FM999999990'),
          to_char(v_effective, 'DD-MM-YYYY'),
          case when v_reason <> '' then ' कारण: ' || v_reason else '' end
        ),
        jsonb_build_object(
          'old_rent', old.monthly_rent,
          'new_rent', new.monthly_rent,
          'diff', v_diff,
          'effective_from', v_effective,
          'reason', v_reason
        )
      );
    else
      v_diff := old.monthly_rent - new.monthly_rent;
      insert into public.notifications (
        tenant_id, type, title_en, title_hi, message_en, message_hi, metadata
      ) values (
        new.id,
        'rent_change',
        'Rent Updated',
        'किराया बदला गया है',
        format(
          'Your monthly rent changed from ₹%s to ₹%s (-₹%s), effective %s.%s',
          to_char(old.monthly_rent, 'FM999999990'),
          to_char(new.monthly_rent, 'FM999999990'),
          to_char(v_diff, 'FM999999990'),
          to_char(v_effective, 'DD Mon YYYY'),
          case when v_reason <> '' then ' Reason: ' || v_reason else '' end
        ),
        format(
          'आपका मासिक किराया ₹%s से घटकर ₹%s (-₹%s) हो गया है, लागू तिथि: %s।%s',
          to_char(old.monthly_rent, 'FM999999990'),
          to_char(new.monthly_rent, 'FM999999990'),
          to_char(v_diff, 'FM999999990'),
          to_char(v_effective, 'DD-MM-YYYY'),
          case when v_reason <> '' then ' कारण: ' || v_reason else '' end
        ),
        jsonb_build_object(
          'old_rent', old.monthly_rent,
          'new_rent', new.monthly_rent,
          'diff', -v_diff,
          'effective_from', v_effective,
          'reason', v_reason
        )
      );
    end if;
  end if;

  return new;
end;
$$;

create or replace function public.owner_update_rent(
  p_tenant_id uuid,
  p_new_rent numeric,
  p_effective_from date default null,
  p_reason text default ''
)
returns public.tenants
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_role text;
  v_uid uuid;
  v_caller_role text;
  v_today_ist date;
  v_eff date;
  v_reason text;
  v_row public.tenants;
  v_old_rent numeric(10,2);
  v_had_prior_rent boolean;
  v_rh_id uuid;
  v_diff numeric(10,2);
  v_type text;
  v_title_en text;
  v_title_hi text;
  v_msg_en text;
  v_msg_hi text;
begin
  v_role := coalesce((select auth.jwt()) -> 'app_metadata' ->> 'role', '');
  v_uid := (select auth.uid());
  v_caller_role := coalesce(nullif(nullif(current_setting('role', true), ''), 'none'), session_user);

  if v_role = 'owner' then
    if not public.is_approved_active_owner() then
      raise exception 'OWNER_NOT_APPROVED: Only approved and active owners can update rent.';
    end if;
  elsif v_role <> 'admin' and not (v_role = '' and v_caller_role in ('postgres', 'service_role')) then
    raise exception 'ACCESS_DENIED: Only owner or admin can update rent.';
  end if;

  if p_new_rent is null or p_new_rent < 0 then
    raise exception 'Monthly rent must be 0 or greater.';
  end if;

  v_today_ist := public.ks_date_ist(now());
  v_eff := coalesce(p_effective_from, v_today_ist);
  v_reason := coalesce(btrim(p_reason), '');

  select * into v_row
  from public.tenants
  where id = p_tenant_id
    and lifecycle_status = 'active'
    and (
      v_role = 'admin'
      or (v_role = '' and v_caller_role in ('postgres', 'service_role'))
      or owner_id = v_uid
    )
  for update;

  if v_row.id is null then
    raise exception 'Tenant not found, vacated, or access denied.';
  end if;

  -- Resolve current active rent as of today IST
  select coalesce((select er.expected_rent from public.effective_rent_record(p_tenant_id, v_today_ist) er), v_row.monthly_rent, 0)
    into v_old_rent;

  v_had_prior_rent := exists (
    select 1 from public.rent_history rh
    where rh.tenant_id = p_tenant_id
      and rh.new_rent > 0
  );

  -- Record schedule entry directly (single source of truth; skip trigger duplication)
  insert into public.rent_history (
    tenant_id, owner_id, old_rent, new_rent, effective_from, reason, created_by_user_id, created_by_role
  ) values (
    v_row.id,
    v_row.owner_id,
    v_old_rent,
    p_new_rent,
    v_eff,
    v_reason,
    v_uid,
    coalesce(nullif(v_role, ''), 'owner')
  )
  returning id into v_rh_id;

  perform set_config('app.skip_rent_trigger', '1', true);

  if v_eff <= v_today_ist then
    update public.tenants
    set monthly_rent = p_new_rent
    where id = v_row.id
    returning * into v_row;

    -- Resolve any already-created 'not_set' monthly_dues rows covered by this effective date (never touches 'set' rows)
    if p_new_rent > 0 then
      perform set_config('app.dues_writer', '1', true);
      update public.monthly_dues md
      set expected_rent = p_new_rent,
          rent_status = 'set',
          source_rent_history_id = v_rh_id
      where md.tenant_id = v_row.id
        and md.rent_status = 'not_set'
        and (to_date(md.billing_month || '-01', 'YYYY-MM-DD') + interval '1 month - 1 day')::date >= v_eff;
      perform set_config('app.dues_writer', '0', true);
    end if;
  end if;

  -- Send explicit English/Hindi notification showing effective date (scheduled or active)
  if coalesce(v_old_rent, 0) = 0 and not v_had_prior_rent and p_new_rent > 0 then
    v_type := 'rent_change';
    v_title_en := 'Monthly Rent Set';
    v_title_hi := 'मासिक किराया तय हुआ';
    v_msg_en := format('Your monthly rent is ₹%s, effective %s.%s', to_char(p_new_rent, 'FM999999990'), to_char(v_eff, 'DD Mon YYYY'), case when v_reason <> '' then ' Note: ' || v_reason else '' end);
    v_msg_hi := format('आपका मासिक किराया ₹%s है, लागू तिथि: %s।%s', to_char(p_new_rent, 'FM999999990'), to_char(v_eff, 'DD-MM-YYYY'), case when v_reason <> '' then ' टिप्पणी: ' || v_reason else '' end);
  elsif p_new_rent > v_old_rent then
    v_diff := p_new_rent - v_old_rent;
    v_type := 'rent_increase';
    v_title_en := case when v_eff > v_today_ist then 'Scheduled Rent Increase' else 'Rent Increased' end;
    v_title_hi := case when v_eff > v_today_ist then 'किराया बढ़ोतरी तय हुई' else 'किराया बढ़ाया गया है' end;
    v_msg_en := format('Your monthly rent will change from ₹%s to ₹%s (+₹%s), effective %s.%s', to_char(v_old_rent, 'FM999999990'), to_char(p_new_rent, 'FM999999990'), to_char(v_diff, 'FM999999990'), to_char(v_eff, 'DD Mon YYYY'), case when v_reason <> '' then ' Reason: ' || v_reason else '' end);
    v_msg_hi := format('आपका मासिक किराया ₹%s से बढ़कर ₹%s (+₹%s) होगा, लागू तिथि: %s।%s', to_char(v_old_rent, 'FM999999990'), to_char(p_new_rent, 'FM999999990'), to_char(v_diff, 'FM999999990'), to_char(v_eff, 'DD-MM-YYYY'), case when v_reason <> '' then ' कारण: ' || v_reason else '' end);
  else
    v_diff := greatest(0, v_old_rent - p_new_rent);
    v_type := 'rent_change';
    v_title_en := case when v_eff > v_today_ist then 'Scheduled Rent Update' else 'Rent Updated' end;
    v_title_hi := case when v_eff > v_today_ist then 'किराया बदलाव तय हुआ' else 'किराया बदला गया है' end;
    v_msg_en := format('Your monthly rent changed from ₹%s to ₹%s (-₹%s), effective %s.%s', to_char(v_old_rent, 'FM999999990'), to_char(p_new_rent, 'FM999999990'), to_char(v_diff, 'FM999999990'), to_char(v_eff, 'DD Mon YYYY'), case when v_reason <> '' then ' Reason: ' || v_reason else '' end);
    v_msg_hi := format('आपका मासिक किराया ₹%s से घटकर ₹%s (-₹%s) हुआ है, लागू तिथि: %s।%s', to_char(v_old_rent, 'FM999999990'), to_char(p_new_rent, 'FM999999990'), to_char(v_diff, 'FM999999990'), to_char(v_eff, 'DD-MM-YYYY'), case when v_reason <> '' then ' कारण: ' || v_reason else '' end);
  end if;

  insert into public.notifications (
    tenant_id, type, title_en, title_hi, message_en, message_hi, metadata
  ) values (
    v_row.id,
    v_type,
    v_title_en,
    v_title_hi,
    v_msg_en,
    v_msg_hi,
    jsonb_build_object('old_rent', v_old_rent, 'new_rent', p_new_rent, 'effective_from', v_eff, 'reason', v_reason, 'scheduled', (v_eff > v_today_ist))
  );

  perform set_config('app.skip_rent_trigger', '0', true);
  return v_row;
end;
$$;

-- =====================================================================
-- 5. Payments Reversal + Immutable Append-Only History (K03, E01)
-- =====================================================================
do $$
declare
  v_con text;
begin
  for v_con in
    select conname
    from pg_constraint
    where conrelid = 'public.payments'::regclass
      and contype = 'c'
      and pg_get_constraintdef(oid) ilike '%approval_status%'
  loop
    execute format('alter table public.payments drop constraint %I', v_con);
  end loop;
end $$;

alter table public.payments
  add constraint payments_approval_status_check
  check (approval_status in ('pending', 'approved', 'rejected', 'reversed'));

alter table public.payments
  add column if not exists reversed_by uuid references auth.users(id) on delete set null,
  add column if not exists reversed_at timestamptz,
  add column if not exists reversal_reason text not null default '',
  add column if not exists replaces_payment_id uuid references public.payments(id) on delete set null;

drop index if exists public.uq_payments_owner_txn;
create unique index uq_payments_owner_txn
  on public.payments (owner_id, lower(btrim(transaction_id)))
  where btrim(transaction_id) <> '' and approval_status not in ('rejected', 'reversed');

create index if not exists idx_payments_owner_month_status
  on public.payments (owner_id, billing_month, approval_status);

create table if not exists public.payment_events (
  id uuid primary key default gen_random_uuid(),
  payment_id uuid not null references public.payments(id) on delete cascade,
  tenant_id uuid not null references public.tenants(id) on delete cascade,
  owner_id uuid not null references public.owners(id) on delete restrict,
  event_type text not null check (event_type in ('created', 'edited', 'approved', 'rejected', 'reversed')),
  actor_user_id uuid references auth.users(id) on delete set null,
  actor_role text not null,
  reason text not null default '',
  old_data jsonb,
  new_data jsonb not null,
  created_at timestamptz not null default now()
);

create index if not exists idx_payment_events_payment_id on public.payment_events (payment_id, created_at asc);
create index if not exists idx_payment_events_tenant_id on public.payment_events (tenant_id, created_at desc);

alter table public.payment_events enable row level security;

drop policy if exists payment_events_select_owner on public.payment_events;
create policy payment_events_select_owner on public.payment_events
  for select to authenticated
  using (owner_id = (select auth.uid()));

drop policy if exists payment_events_select_tenant on public.payment_events;
create policy payment_events_select_tenant on public.payment_events
  for select to authenticated
  using (
    exists (
      select 1 from public.tenants t
      where t.id = payment_events.tenant_id
        and t.auth_user_id = (select auth.uid())
    )
  );

drop policy if exists payment_events_select_admin on public.payment_events;
create policy payment_events_select_admin on public.payment_events
  for select to authenticated
  using (((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'admin');

revoke all on public.payment_events from public, anon;
grant select on public.payment_events to authenticated;
grant all on public.payment_events to service_role;

create or replace function public.guard_payment_events_append_only()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  if tg_op = 'DELETE' and not exists (select 1 from public.tenants t where t.id = old.tenant_id) then
    return old;
  end if;
  raise exception 'PAYMENT_EVENTS_IMMUTABLE: Payment history is append-only.';
end;
$$;

drop trigger if exists trg_guard_payment_events_append_only on public.payment_events;
create trigger trg_guard_payment_events_append_only
  before update or delete on public.payment_events
  for each row execute function public.guard_payment_events_append_only();

-- Consolidated strict payment write guard (K01, K03, E01, S03)
create or replace function public.guard_payment_write()
returns trigger
language plpgsql
set search_path = ''
as $$
declare
  v_role text;
  v_uid uuid;
  v_t public.tenants;
  v_due public.monthly_dues;
begin
  v_role := coalesce((select auth.jwt()) -> 'app_metadata' ->> 'role', '');
  v_uid := (select auth.uid());

  if tg_op = 'DELETE' then
    if not exists (select 1 from public.tenants t where t.id = old.tenant_id) then
      return old;
    end if;
    if current_setting('app.allow_payment_delete', true) = '1' then
      return old;
    end if;
    raise exception 'PAYMENT_DELETE_FORBIDDEN: Payments cannot be deleted; reject pending or reverse approved payments with a reason.';
  end if;

  if tg_op = 'INSERT' then
    select * into v_t from public.tenants where id = new.tenant_id;
    if v_t.id is null or v_t.owner_id is distinct from new.owner_id then
      raise exception 'PAYMENT_INVALID_TENANT: Tenant does not belong to this owner.';
    end if;
    if v_t.lifecycle_status <> 'active' then
      raise exception 'PAYMENT_TENANT_INACTIVE: Payments cannot be logged for vacated or deleted tenants.';
    end if;
    if new.billing_month is null or new.billing_month !~ '^[0-9]{4}-(0[1-9]|1[0-2])$' then
      raise exception 'PAYMENT_BAD_MONTH: Billing month must be YYYY-MM.';
    end if;

    -- Populate immutable expected_rent from monthly_dues snapshot
    v_due := public.ensure_single_month_due(new.tenant_id, new.owner_id, new.billing_month);
    new.expected_rent := v_due.expected_rent;
    new.payment_date := coalesce(new.payment_date, public.ks_date_ist(now()));
    new.created_at := now();
    new.editable_until := new.created_at + interval '18 minutes';
    new.reversed_by := null;
    new.reversed_at := null;
    new.reversal_reason := '';

    if v_role = 'tenant' then
      new.logged_by_role := 'tenant';
      new.logged_by_user_id := v_uid;
      new.reviewed_by := null;
      new.reviewed_at := null;
      new.review_note := '';
      if new.payment_method = 'cash' then
        new.transaction_id := '';
        new.screenshot_path := null;
      else
        if length(trim(coalesce(new.transaction_id, ''))) = 0 then
          raise exception 'PAYMENT_TXN_ID_REQUIRED: Transaction ID is required for non-cash payments.';
        end if;
        if length(trim(coalesce(new.screenshot_path, ''))) = 0 then
          raise exception 'PAYMENT_SCREENSHOT_REQUIRED: Payment screenshot is required for non-cash payments.';
        end if;
      end if;
      new.approval_status := 'pending';
    elsif v_role in ('owner', 'admin') then
      new.logged_by_role := case when v_role = 'admin' then 'owner' else v_role end;
      new.logged_by_user_id := coalesce(v_uid, new.logged_by_user_id);
      new.approval_status := 'approved';
      new.reviewed_by := case when v_role = 'admin' then null else v_uid end;
      new.reviewed_at := now();
      if new.payment_method = 'cash' then
        new.transaction_id := '';
        new.screenshot_path := null;
      end if;
    end if;
    return new;
  end if;

  if tg_op = 'UPDATE' then
    if new.id is distinct from old.id
      or new.tenant_id is distinct from old.tenant_id
      or new.owner_id is distinct from old.owner_id
      or new.billing_month is distinct from old.billing_month
      or new.expected_rent is distinct from old.expected_rent
      or new.created_at is distinct from old.created_at
      or new.editable_until is distinct from old.editable_until
      or new.logged_by_user_id is distinct from old.logged_by_user_id
      or new.logged_by_role is distinct from old.logged_by_role
    then
      raise exception 'PAYMENT_IMMUTABLE_METADATA: Cannot alter payment identity, month, rent snapshot, or lock timestamp.';
    end if;

    if current_setting('app.payment_rpc', true) = '1' then
      -- Trusted state transition only: payload money fields must stay untouched
      if new.amount_paid is distinct from old.amount_paid
         or new.payment_method is distinct from old.payment_method
         or new.payment_date is distinct from old.payment_date
         or new.transaction_id is distinct from old.transaction_id
         or new.screenshot_path is distinct from old.screenshot_path
         or new.reference_note is distinct from old.reference_note
      then
        raise exception 'PAYMENT_IMMUTABLE_HISTORY: Logged payment amounts and details cannot be overwritten.';
      end if;
      new.last_edited_by_role := coalesce(nullif(v_role, ''), 'owner');
      new.last_edited_at := now();
      return new;
    end if;

    if v_role in ('owner', 'admin') then
      raise exception 'PAYMENT_IMMUTABLE_HISTORY: Payments cannot be edited silently; reject pending or reverse approved payments with a reason.';
    end if;

    -- Tenant 18-minute edit window (only while still pending)
    if old.approval_status <> 'pending' then
      raise exception 'PAYMENT_ALREADY_REVIEWED: Reviewed payment cannot be edited.';
    end if;
    if now() > old.editable_until then
      raise exception 'PAYMENT_EDIT_WINDOW_EXPIRED: 18 minutes edit window has ended. Only owner can review or reverse this payment.';
    end if;
    if old.logged_by_user_id is distinct from v_uid then
      raise exception 'PAYMENT_NOT_CREATOR: You can only edit payments you logged within 18 minutes.';
    end if;
    if new.reviewed_by is distinct from old.reviewed_by
      or new.reviewed_at is distinct from old.reviewed_at
      or new.review_note is distinct from old.review_note
      or new.reversed_by is distinct from old.reversed_by
      or new.reversed_at is distinct from old.reversed_at
      or new.reversal_reason is distinct from old.reversal_reason
    then
      raise exception 'PAYMENT_FORBIDDEN_REVIEW_FIELDS: Only owner can review or reverse payments.';
    end if;

    if new.payment_method = 'cash' then
      new.transaction_id := '';
      new.screenshot_path := null;
    else
      if length(trim(coalesce(new.transaction_id, ''))) = 0 then
        raise exception 'PAYMENT_TXN_ID_REQUIRED: Transaction ID is required for non-cash payments.';
      end if;
      if length(trim(coalesce(new.screenshot_path, ''))) = 0 then
        raise exception 'PAYMENT_SCREENSHOT_REQUIRED: Payment screenshot is required for non-cash payments.';
      end if;
    end if;
    new.approval_status := 'pending';
    new.last_edited_by_role := 'tenant';
    new.last_edited_at := now();
    return new;
  end if;

  return new;
end;
$$;

drop trigger if exists trg_guard_payment_write on public.payments;
create trigger trg_guard_payment_write
  before insert or update or delete on public.payments
  for each row execute function public.guard_payment_write();

create or replace function public.guard_tenant_payment()
returns trigger
language plpgsql
set search_path = ''
as $$
declare
  v_this_month date := date_trunc('month', now() at time zone 'Asia/Kolkata')::date;
begin
  if coalesce(auth.jwt() -> 'app_metadata' ->> 'role', '') <> 'tenant' then
    return new;
  end if;

  if tg_op = 'INSERT' then
    if new.billing_month !~ '^\d{4}-(0[1-9]|1[0-2])$' then
      raise exception 'PAYMENT_BAD_MONTH';
    end if;
    if to_date(new.billing_month, 'YYYY-MM') not between v_this_month - interval '24 months'
                                                     and v_this_month + interval '2 months' then
      raise exception 'PAYMENT_BAD_MONTH';
    end if;
  end if;

  if new.payment_method <> 'cash' and not exists (
       select 1 from storage.objects o
       where o.bucket_id = 'tenant-docs' and o.name = new.screenshot_path
         and o.name like new.tenant_id::text || '/%') then
    raise exception 'PAYMENT_PROOF_MISSING';
  end if;

  new.approval_status := 'pending';
  return new;
end;
$$;

create or replace function public.log_payment_event()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_role text;
  v_uid uuid;
  v_event text;
  v_reason text := '';
  v_old_json jsonb := null;
  v_new_json jsonb;
begin
  v_role := coalesce(nullif((select auth.jwt()) -> 'app_metadata' ->> 'role', ''), new.logged_by_role, 'owner');
  v_uid := (select auth.uid());

  v_new_json := jsonb_build_object(
    'amount_paid', new.amount_paid,
    'payment_method', new.payment_method,
    'payment_date', new.payment_date,
    'billing_month', new.billing_month,
    'expected_rent', new.expected_rent,
    'transaction_id', new.transaction_id,
    'screenshot_path', new.screenshot_path,
    'reference_note', new.reference_note,
    'approval_status', new.approval_status
  );

  if tg_op = 'INSERT' then
    v_event := 'created';
  else
    v_old_json := jsonb_build_object(
      'amount_paid', old.amount_paid,
      'payment_method', old.payment_method,
      'payment_date', old.payment_date,
      'billing_month', old.billing_month,
      'expected_rent', old.expected_rent,
      'transaction_id', old.transaction_id,
      'screenshot_path', old.screenshot_path,
      'reference_note', old.reference_note,
      'approval_status', old.approval_status
    );
    if new.approval_status = 'reversed' and old.approval_status is distinct from 'reversed' then
      v_event := 'reversed';
      v_reason := coalesce(new.reversal_reason, '');
    elsif new.approval_status = 'rejected' and old.approval_status is distinct from 'rejected' then
      v_event := 'rejected';
      v_reason := coalesce(new.review_note, '');
    elsif new.approval_status = 'approved' and old.approval_status is distinct from 'approved' then
      v_event := 'approved';
      v_reason := coalesce(new.review_note, '');
    else
      v_event := 'edited';
    end if;
  end if;

  insert into public.payment_events (
    payment_id, tenant_id, owner_id, event_type, actor_user_id, actor_role, reason, old_data, new_data
  ) values (
    new.id, new.tenant_id, new.owner_id, v_event, v_uid, v_role, v_reason, v_old_json, v_new_json
  );
  return new;
end;
$$;

drop trigger if exists trg_log_payment_event on public.payments;
create trigger trg_log_payment_event
  after insert or update on public.payments
  for each row execute function public.log_payment_event();

-- Update owner_review_payment (requires reason on reject, row locking, state transition only)
create or replace function public.owner_review_payment(
  p_payment_id uuid,
  p_decision text,
  p_note text default ''::text
)
returns public.payments
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_row public.payments;
  v_existing public.payments;
  v_status text;
  v_role text;
  v_uid uuid;
  v_caller_role text;
  v_note text;
  v_method_en text;
  v_method_hi text;
begin
  v_role := coalesce((select auth.jwt()) -> 'app_metadata' ->> 'role', '');
  v_uid := (select auth.uid());
  v_caller_role := coalesce(nullif(nullif(current_setting('role', true), ''), 'none'), session_user);

  if v_role = 'owner' then
    if not public.is_approved_active_owner() then
      raise exception 'OWNER_NOT_APPROVED: Only approved and active owners can review payments.';
    end if;
  elsif v_role <> 'admin' and not (v_role = '' and v_caller_role in ('postgres', 'service_role')) then
    raise exception 'ACCESS_DENIED: Only owner or admin can review payments.';
  end if;

  if p_decision not in ('approve', 'reject') then
    raise exception 'Decision must be approve or reject.';
  end if;

  v_note := btrim(coalesce(p_note, ''));
  if p_decision = 'reject' and length(v_note) = 0 then
    raise exception 'PAYMENT_REASON_REQUIRED: A reason is required when rejecting a payment.';
  end if;

  select * into v_existing
  from public.payments
  where id = p_payment_id
    and (
      v_role = 'admin'
      or (v_role = '' and v_caller_role in ('postgres', 'service_role'))
      or owner_id = v_uid
    )
  for update;

  if v_existing.id is null then
    raise exception 'Payment not found or access denied.';
  end if;
  if v_existing.approval_status <> 'pending' then
    raise exception 'PAYMENT_ALREADY_REVIEWED: Only pending payments can be approved or rejected.';
  end if;

  v_status := case when p_decision = 'approve' then 'approved' else 'rejected' end;

  perform set_config('app.payment_rpc', '1', true);
  update public.payments
  set approval_status = v_status,
      review_note = v_note,
      reviewed_by = case when v_role = 'admin' then null else v_uid end,
      reviewed_at = now()
  where id = p_payment_id
  returning * into v_row;
  perform set_config('app.payment_rpc', '0', true);

  v_method_en := case v_row.payment_method
    when 'cash' then 'cash'
    when 'upi' then 'UPI / online'
    when 'bank_transfer' then 'bank transfer'
    else 'online'
  end;
  v_method_hi := case v_row.payment_method
    when 'cash' then 'नकद'
    when 'upi' then 'यूपीआई / ऑनलाइन'
    when 'bank_transfer' then 'बैंक ट्रांसफर'
    else 'ऑनलाइन'
  end;

  insert into public.notifications (
    tenant_id, type, title_en, title_hi, message_en, message_hi, metadata
  ) values (
    v_row.tenant_id,
    'payment_update',
    case when p_decision = 'approve' then 'Payment Approved' else 'Payment Rejected' end,
    case when p_decision = 'approve' then 'भुगतान मंज़ूर' else 'भुगतान अस्वीकार' end,
    case
      when p_decision = 'approve'
        then format('Approved your %s payment of ₹%s for %s.', v_method_en, to_char(v_row.amount_paid, 'FM999999990'), v_row.billing_month)
      else format('Rejected your %s payment of ₹%s for %s. Reason: %s', v_method_en, to_char(v_row.amount_paid, 'FM999999990'), v_row.billing_month, v_note)
    end,
    case
      when p_decision = 'approve'
        then format('%s का आपका ₹%s %s भुगतान मंज़ूर कर लिया गया है।', v_row.billing_month, to_char(v_row.amount_paid, 'FM999999990'), v_method_hi)
      else format('%s का आपका ₹%s %s भुगतान अस्वीकार कर दिया गया है। कारण: %s', v_row.billing_month, to_char(v_row.amount_paid, 'FM999999990'), v_method_hi, v_note)
    end,
    jsonb_build_object('payment_id', v_row.id, 'decision', p_decision, 'note', v_note, 'method', v_row.payment_method)
  );

  return v_row;
end;
$$;

-- New RPC: Reverse an approved payment with mandatory reason (K03)
create or replace function public.owner_reverse_payment(
  p_payment_id uuid,
  p_reason text
)
returns public.payments
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_existing public.payments;
  v_row public.payments;
  v_role text;
  v_uid uuid;
  v_caller_role text;
  v_reason text;
begin
  v_role := coalesce((select auth.jwt()) -> 'app_metadata' ->> 'role', '');
  v_uid := (select auth.uid());
  v_caller_role := coalesce(nullif(nullif(current_setting('role', true), ''), 'none'), session_user);

  if v_role = 'owner' then
    if not public.is_approved_active_owner() then
      raise exception 'OWNER_NOT_APPROVED: Only approved and active owners can reverse payments.';
    end if;
  elsif v_role <> 'admin' and not (v_role = '' and v_caller_role in ('postgres', 'service_role')) then
    raise exception 'ACCESS_DENIED: Only owner or admin can reverse payments.';
  end if;

  v_reason := btrim(coalesce(p_reason, ''));
  if length(v_reason) = 0 then
    raise exception 'PAYMENT_REASON_REQUIRED: A reason is required when reversing a payment.';
  end if;

  select * into v_existing
  from public.payments
  where id = p_payment_id
    and (
      v_role = 'admin'
      or (v_role = '' and v_caller_role in ('postgres', 'service_role'))
      or owner_id = v_uid
    )
  for update;

  if v_existing.id is null then
    raise exception 'Payment not found or access denied.';
  end if;
  if v_existing.approval_status <> 'approved' then
    raise exception 'PAYMENT_NOT_APPROVED: Only approved payments can be reversed.';
  end if;

  perform set_config('app.payment_rpc', '1', true);
  update public.payments
  set approval_status = 'reversed',
      reversed_by = case when v_role = 'admin' then null else v_uid end,
      reversed_at = now(),
      reversal_reason = v_reason
  where id = p_payment_id
  returning * into v_row;
  perform set_config('app.payment_rpc', '0', true);

  insert into public.notifications (
    tenant_id, type, title_en, title_hi, message_en, message_hi, metadata
  ) values (
    v_row.tenant_id,
    'payment_update',
    'Payment Reversed',
    'भुगतान निरस्त (रिवर्स)',
    format('Your ₹%s payment for %s was reversed by Owner. Reason: %s', to_char(v_row.amount_paid, 'FM999999990'), v_row.billing_month, v_reason),
    format('%s का ₹%s भुगतान मालिक द्वारा निरस्त किया गया। कारण: %s', v_row.billing_month, to_char(v_row.amount_paid, 'FM999999990'), v_reason),
    jsonb_build_object('payment_id', v_row.id, 'decision', 'reverse', 'reason', v_reason)
  );

  return v_row;
end;
$$;

-- =====================================================================
-- 6. SQL Ledger, Balance, Partial/Advance/Arrears & 500-Tenant Aggregates (D03, D04, E01-E04, K04, K05)
-- =====================================================================
create or replace function public.get_tenant_ledger(
  p_tenant_id uuid,
  p_month text default null,
  p_as_of_ts timestamptz default null
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_role text;
  v_uid uuid;
  v_caller_role text;
  v_now timestamptz;
  v_today_ist date;
  v_curr_month text;
  v_month text;
  v_t public.tenants;
  v_eff record;
  v_sched record;
  v_rent_before numeric(10,2) := 0;
  v_rent_curr numeric(10,2) := 0;
  v_curr_rent_status text := 'not_set';
  v_curr_due_date date;
  v_paid_before numeric(10,2) := 0;
  v_paid_curr numeric(10,2) := 0;
  v_paid_future numeric(10,2) := 0;
  v_pending_curr numeric(10,2) := 0;
  v_pending_all numeric(10,2) := 0;
  v_arrears_prior numeric(10,2) := 0;
  v_advance_prior numeric(10,2) := 0;
  v_net_due numeric(10,2) := 0;
  v_advance_credit numeric(10,2) := 0;
  v_status text := 'rent_not_set';
  v_is_overdue boolean := false;
  v_statement jsonb := '[]'::jsonb;
begin
  v_role := coalesce((select auth.jwt()) -> 'app_metadata' ->> 'role', '');
  v_uid := (select auth.uid());
  v_caller_role := coalesce(nullif(nullif(current_setting('role', true), ''), 'none'), session_user);

  if v_role = '' and v_caller_role in ('postgres', 'service_role') then
    v_now := coalesce(p_as_of_ts, now());
  elsif v_role in ('owner', 'tenant', 'admin') then
    v_now := now();
  else
    raise exception 'ACCESS_DENIED';
  end if;

  select * into v_t from public.tenants where id = p_tenant_id;
  if v_t.id is null then
    raise exception 'Tenant not found.';
  end if;
  if v_role = 'tenant' and v_t.auth_user_id is distinct from v_uid then
    raise exception 'ACCESS_DENIED';
  elsif v_role = 'owner' and v_t.owner_id is distinct from v_uid then
    raise exception 'ACCESS_DENIED';
  end if;

  v_today_ist := public.ks_date_ist(v_now);
  v_curr_month := public.ks_month_ist(v_now);
  v_month := coalesce(nullif(btrim(p_month), ''), v_curr_month);
  if v_month !~ '^[0-9]{4}-(0[1-9]|1[0-2])$' then
    raise exception 'PAYMENT_BAD_MONTH';
  end if;

  perform public.ensure_monthly_dues(null, v_t.id, least(v_month, v_curr_month), v_now);

  -- Effective rent today IST + any upcoming scheduled revision
  select * into v_eff from public.effective_rent_record(v_t.id, v_today_ist);
  select rh.new_rent, rh.effective_from, rh.reason
    into v_sched
  from public.rent_history rh
  where rh.tenant_id = v_t.id
    and rh.effective_from > v_today_ist
  order by rh.effective_from asc, rh.created_at desc
  limit 1;

  select
    coalesce(sum(md.expected_rent) filter (where md.billing_month < v_month and md.rent_status = 'set'), 0),
    coalesce(max(md.expected_rent) filter (where md.billing_month = v_month), null),
    coalesce(max(md.rent_status) filter (where md.billing_month = v_month), null),
    coalesce(max(md.due_date) filter (where md.billing_month = v_month), public.ks_month_due_date(v_month, v_t.rent_due_day))
  into v_rent_before, v_rent_curr, v_curr_rent_status, v_curr_due_date
  from public.monthly_dues md
  where md.tenant_id = v_t.id
    and md.billing_month <= v_month;

  if v_curr_rent_status is null then
    -- Unapproved or pre-move-in or future month fallback from schedule
    select er.expected_rent, er.rent_status
      into v_rent_curr, v_curr_rent_status
    from public.effective_rent_record(
      v_t.id,
      (to_date(v_month || '-01', 'YYYY-MM-DD') + interval '1 month - 1 day')::date
    ) er;
  end if;
  v_rent_curr := coalesce(v_rent_curr, 0);
  v_curr_rent_status := coalesce(v_curr_rent_status, case when v_rent_curr > 0 then 'set' else 'not_set' end);

  select
    coalesce(sum(p.amount_paid) filter (where p.approval_status = 'approved' and p.billing_month < v_month), 0),
    coalesce(sum(p.amount_paid) filter (where p.approval_status = 'approved' and p.billing_month = v_month), 0),
    coalesce(sum(p.amount_paid) filter (where p.approval_status = 'approved' and p.billing_month > v_month), 0),
    coalesce(sum(p.amount_paid) filter (where p.approval_status = 'pending' and p.billing_month = v_month), 0),
    coalesce(sum(p.amount_paid) filter (where p.approval_status = 'pending'), 0)
  into v_paid_before, v_paid_curr, v_paid_future, v_pending_curr, v_pending_all
  from public.payments p
  where p.tenant_id = v_t.id;

  v_arrears_prior := greatest(0, v_rent_before - v_paid_before);
  v_advance_prior := greatest(0, v_paid_before - v_rent_before);
  v_net_due := greatest(0, (case when v_curr_rent_status = 'set' then v_rent_curr else 0 end) + v_arrears_prior - v_paid_curr - v_advance_prior);
  v_advance_credit := greatest(0, (v_paid_before + v_paid_curr) - (v_rent_before + case when v_curr_rent_status = 'set' then v_rent_curr else 0 end)) + v_paid_future;

  if v_curr_rent_status = 'not_set' then
    v_status := 'rent_not_set';
    v_is_overdue := (v_t.lifecycle_status = 'active' and v_arrears_prior > 0 and v_today_ist > v_curr_due_date);
  elsif v_net_due = 0 then
    v_status := case when v_advance_credit > 0 then 'advance' else 'paid' end;
    v_is_overdue := false;
  elsif (v_paid_curr + v_advance_prior) > 0 then
    v_status := 'partial';
    v_is_overdue := (v_t.lifecycle_status = 'active' and v_today_ist > v_curr_due_date);
  else
    v_status := 'unpaid';
    v_is_overdue := (v_t.lifecycle_status = 'active' and v_today_ist > v_curr_due_date);
  end if;

  with dues_m as (
    select md.billing_month, md.expected_rent, md.rent_status, md.due_date
    from public.monthly_dues md
    where md.tenant_id = v_t.id
      and md.billing_month <= greatest(v_month, v_curr_month)
  ),
  pay_m as (
    select
      p.billing_month,
      coalesce(sum(p.amount_paid) filter (where p.approval_status = 'approved'), 0) as approved_paid,
      coalesce(sum(p.amount_paid) filter (where p.approval_status = 'pending'), 0) as pending_paid
    from public.payments p
    where p.tenant_id = v_t.id
    group by p.billing_month
  ),
  combined as (
    select
      coalesce(d.billing_month, pm.billing_month) as billing_month,
      coalesce(d.expected_rent, 0) as expected_rent,
      coalesce(d.rent_status, 'not_set') as rent_status,
      coalesce(d.due_date, public.ks_month_due_date(coalesce(d.billing_month, pm.billing_month), v_t.rent_due_day)) as due_date,
      coalesce(pm.approved_paid, 0) as approved_paid,
      coalesce(pm.pending_paid, 0) as pending_paid
    from dues_m d
    full outer join pay_m pm on pm.billing_month = d.billing_month
  ),
  running as (
    select
      c.*,
      sum(case when c.rent_status = 'set' then c.expected_rent else 0 end) over (order by c.billing_month) as cum_due,
      sum(c.approved_paid) over (order by c.billing_month) as cum_paid
    from combined c
  )
  select coalesce(
    jsonb_agg(
      jsonb_build_object(
        'billing_month', r.billing_month,
        'expected_rent', r.expected_rent,
        'rent_status', r.rent_status,
        'due_date', r.due_date,
        'approved_paid', r.approved_paid,
        'pending_paid', r.pending_paid,
        'running_balance_due', greatest(0, r.cum_due - r.cum_paid),
        'running_advance_credit', greatest(0, r.cum_paid - r.cum_due)
      )
      order by r.billing_month desc
    ),
    '[]'::jsonb
  )
  into v_statement
  from (select * from running order by billing_month desc limit 24) r;

  return jsonb_build_object(
    'tenant_id', v_t.id,
    'billing_month', v_month,
    'current_month_ist', v_curr_month,
    'today_ist', v_today_ist,
    'as_of_ist', to_char(v_now at time zone 'Asia/Kolkata', 'YYYY-MM-DD HH24:MI'),
    'rent_status', v_curr_rent_status,
    'current_month_rent', v_rent_curr,
    'effective_rent_today', coalesce(v_eff.expected_rent, 0),
    'due_date', v_curr_due_date,
    'arrears_prior', v_arrears_prior,
    'advance_prior', v_advance_prior,
    'current_month_approved_paid', v_paid_curr,
    'current_month_pending', v_pending_curr,
    'total_pending_all', v_pending_all,
    'advance_future_paid', v_paid_future,
    'net_balance_due', v_net_due,
    'advance_balance', v_advance_credit,
    'month_status', v_status,
    'is_overdue', v_is_overdue,
    'scheduled_rent_change', case when v_sched.effective_from is not null then jsonb_build_object('new_rent', v_sched.new_rent, 'effective_from', v_sched.effective_from, 'reason', coalesce(v_sched.reason, '')) else null end,
    'statement', v_statement
  );
end;
$$;

create or replace function public.get_owner_monthly_summary(
  p_month text default null,
  p_search text default '',
  p_status text default 'all',
  p_limit integer default 50,
  p_offset integer default 0,
  p_as_of_ts timestamptz default null,
  p_owner_id uuid default null
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_role text;
  v_uid uuid;
  v_owner_id uuid;
  v_caller_role text;
  v_now timestamptz;
  v_today_ist date;
  v_curr_month text;
  v_month text;
  v_search text;
  v_status text;
  v_limit integer;
  v_offset integer;
  v_result jsonb;
begin
  v_role := coalesce((select auth.jwt()) -> 'app_metadata' ->> 'role', '');
  v_uid := (select auth.uid());
  v_caller_role := coalesce(nullif(nullif(current_setting('role', true), ''), 'none'), session_user);

  if v_role = '' and v_caller_role in ('postgres', 'service_role') then
    if p_owner_id is null then
      raise exception 'OWNER_ID_REQUIRED: Specify p_owner_id for internal call.';
    end if;
    v_owner_id := p_owner_id;
    v_now := coalesce(p_as_of_ts, now());
  elsif v_role = 'owner' then
    v_owner_id := v_uid;
    v_now := now();
  elsif v_role = 'admin' then
    if p_owner_id is null then
      raise exception 'OWNER_ID_REQUIRED: Specify p_owner_id for admin call.';
    end if;
    v_owner_id := p_owner_id;
    v_now := now();
  else
    raise exception 'ACCESS_DENIED';
  end if;

  v_today_ist := public.ks_date_ist(v_now);
  v_curr_month := public.ks_month_ist(v_now);
  v_month := coalesce(nullif(btrim(p_month), ''), v_curr_month);
  if v_month !~ '^[0-9]{4}-(0[1-9]|1[0-2])$' then
    raise exception 'PAYMENT_BAD_MONTH';
  end if;

  v_search := lower(btrim(coalesce(p_search, '')));
  v_status := coalesce(nullif(btrim(p_status), ''), 'all');
  v_limit := least(greatest(coalesce(p_limit, 50), 1), 100);
  v_offset := greatest(coalesce(p_offset, 0), 0);

  perform public.ensure_monthly_dues(v_owner_id, null, least(v_month, v_curr_month), v_now);

  with active_t as (
    select t.*
    from public.tenants t
    where t.owner_id = v_owner_id
      and t.is_active = true
      and t.lifecycle_status = 'active'
  ),
  dues_agg as (
    select
      md.tenant_id,
      coalesce(sum(md.expected_rent) filter (where md.billing_month < v_month and md.rent_status = 'set'), 0) as rent_before,
      coalesce(max(md.expected_rent) filter (where md.billing_month = v_month), null) as curr_rent,
      coalesce(max(md.rent_status) filter (where md.billing_month = v_month), null) as curr_rent_status,
      coalesce(max(md.due_date) filter (where md.billing_month = v_month), null) as curr_due_date
    from public.monthly_dues md
    where md.owner_id = v_owner_id
      and md.billing_month <= v_month
    group by md.tenant_id
  ),
  pay_agg as (
    select
      p.tenant_id,
      coalesce(sum(p.amount_paid) filter (where p.approval_status = 'approved' and p.billing_month < v_month), 0) as paid_before,
      coalesce(sum(p.amount_paid) filter (where p.approval_status = 'approved' and p.billing_month = v_month), 0) as paid_curr,
      coalesce(sum(p.amount_paid) filter (where p.approval_status = 'approved' and p.billing_month > v_month), 0) as paid_future,
      coalesce(sum(p.amount_paid) filter (where p.approval_status = 'pending' and p.billing_month = v_month), 0) as pending_curr,
      coalesce(sum(p.amount_paid) filter (where p.approval_status = 'pending'), 0) as pending_all,
      count(*) filter (where p.approval_status = 'pending') as pending_count
    from public.payments p
    where p.owner_id = v_owner_id
    group by p.tenant_id
  ),
  ledgers as (
    select
      t.id,
      t.tenant_code,
      t.full_name,
      t.phone,
      t.room_number,
      t.aadhaar_number,
      t.occupants_count,
      t.approval_status,
      t.created_by_owner,
      t.vacate_date,
      t.vacate_requested_by,
      t.rent_due_day,
      coalesce(eff.expected_rent, t.monthly_rent, 0) as effective_rent_today,
      coalesce(d.rent_before, 0) as rent_before,
      coalesce(d.curr_rent, eff.expected_rent, t.monthly_rent, 0) as curr_rent,
      coalesce(d.curr_rent_status, case when coalesce(eff.expected_rent, t.monthly_rent, 0) > 0 then 'set' else 'not_set' end) as rent_status,
      coalesce(d.curr_due_date, public.ks_month_due_date(v_month, t.rent_due_day)) as due_date,
      coalesce(pa.paid_before, 0) as paid_before,
      coalesce(pa.paid_curr, 0) as paid_curr,
      coalesce(pa.paid_future, 0) as paid_future,
      coalesce(pa.pending_curr, 0) as pending_curr,
      coalesce(pa.pending_all, 0) as pending_all,
      coalesce(pa.pending_count, 0) as pending_count,
      greatest(0, coalesce(d.rent_before, 0) - coalesce(pa.paid_before, 0)) as arrears_prior,
      greatest(0, coalesce(pa.paid_before, 0) - coalesce(d.rent_before, 0)) as advance_prior
    from active_t t
    left join dues_agg d on d.tenant_id = t.id
    left join pay_agg pa on pa.tenant_id = t.id
    cross join lateral public.effective_rent_record(t.id, v_today_ist) eff
  ),
  computed as (
    select
      l.*,
      greatest(0, (case when l.rent_status = 'set' then l.curr_rent else 0 end) + l.arrears_prior - l.paid_curr - l.advance_prior) as net_balance_due,
      greatest(0, (l.paid_before + l.paid_curr) - (l.rent_before + case when l.rent_status = 'set' then l.curr_rent else 0 end)) + l.paid_future as advance_balance,
      case
        when l.rent_status = 'not_set' then 'rent_not_set'
        when greatest(0, l.curr_rent + l.arrears_prior - l.paid_curr - l.advance_prior) = 0
          then case when (greatest(0, (l.paid_before + l.paid_curr) - (l.rent_before + l.curr_rent)) + l.paid_future) > 0 then 'advance' else 'paid' end
        when (l.paid_curr + l.advance_prior) > 0 then 'partial'
        else 'unpaid'
      end as month_status,
      (
        l.rent_status = 'set'
        and greatest(0, l.curr_rent + l.arrears_prior - l.paid_curr - l.advance_prior) > 0
        and v_today_ist > l.due_date
      ) or (
        l.rent_status = 'not_set' and l.arrears_prior > 0 and v_today_ist > l.due_date
      ) as is_overdue
    from ledgers l
  ),
  totals_cte as (
    select
      count(*)::int as active_tenants,
      count(*) filter (where c.rent_status = 'not_set')::int as rent_not_set_count,
      count(*) filter (where c.month_status = 'paid')::int as paid_count,
      count(*) filter (where c.month_status = 'advance')::int as advance_count,
      count(*) filter (where c.month_status = 'partial')::int as partial_count,
      count(*) filter (where c.month_status = 'unpaid')::int as unpaid_count,
      count(*) filter (where c.is_overdue)::int as overdue_count,
      coalesce(sum(c.curr_rent) filter (where c.rent_status = 'set'), 0)::numeric(12,2) as total_expected_month,
      coalesce(sum(c.paid_curr), 0)::numeric(12,2) as total_approved_collected_month,
      coalesce(sum(c.pending_curr), 0)::numeric(12,2) as total_pending_month,
      coalesce(sum(c.pending_all), 0)::numeric(12,2) as total_pending_all,
      coalesce(sum(c.arrears_prior), 0)::numeric(12,2) as total_arrears_prior,
      coalesce(sum(c.net_balance_due), 0)::numeric(12,2) as total_outstanding,
      coalesce(sum(c.advance_balance), 0)::numeric(12,2) as total_advance_credit,
      coalesce(sum(c.pending_count), 0)::int as pending_payments_count
    from computed c
  ),
  filtered as (
    select c.*
    from computed c
    where (
      v_search = ''
      or lower(c.full_name) like '%' || v_search || '%'
      or lower(c.room_number) like '%' || v_search || '%'
      or lower(coalesce(c.phone, '')) like '%' || v_search || '%'
      or lower(c.tenant_code) like '%' || v_search || '%'
      or right(c.aadhaar_number, 4) like '%' || v_search || '%'
    )
    and (
      v_status = 'all'
      or (v_status = 'pending' and c.approval_status = 'pending')
      or (v_status = 'owner_filled' and c.created_by_owner = true)
      or (v_status = 'unpaid' and c.month_status in ('unpaid', 'partial'))
      or (v_status = 'overdue' and c.is_overdue)
      or (v_status = 'rent_not_set' and c.month_status = 'rent_not_set')
      or (v_status = 'paid' and c.month_status in ('paid', 'advance'))
      or (v_status = 'pending_payment' and c.pending_all > 0)
    )
    order by c.room_number asc, c.full_name asc
  ),
  matched_cnt as (
    select count(*)::int as cnt from filtered
  ),
  paged as (
    select * from filtered limit v_limit offset v_offset
  )
  select jsonb_build_object(
    'billing_month', v_month,
    'current_month_ist', v_curr_month,
    'today_ist', v_today_ist,
    'as_of_ist', to_char(v_now at time zone 'Asia/Kolkata', 'YYYY-MM-DD HH24:MI'),
    'limit', v_limit,
    'offset', v_offset,
    'total_matched', (select cnt from matched_cnt),
    'totals', (select to_jsonb(t) from totals_cte t),
    'tenants', coalesce((select jsonb_agg(to_jsonb(p)) from paged p), '[]'::jsonb)
  ) into v_result;

  return v_result;
end;
$$;

create or replace function public.get_admin_overview_summary(
  p_month text default null,
  p_as_of_ts timestamptz default null
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_role text;
  v_caller_role text;
  v_now timestamptz;
  v_curr_month text;
  v_month text;
  v_res jsonb;
begin
  v_role := coalesce((select auth.jwt()) -> 'app_metadata' ->> 'role', '');
  v_caller_role := coalesce(nullif(nullif(current_setting('role', true), ''), 'none'), session_user);
  if v_role = '' and v_caller_role in ('postgres', 'service_role') then
    v_now := coalesce(p_as_of_ts, now());
  elsif v_role = 'admin' then
    v_now := now();
  else
    raise exception 'ACCESS_DENIED';
  end if;

  v_curr_month := public.ks_month_ist(v_now);
  v_month := coalesce(nullif(btrim(p_month), ''), v_curr_month);
  perform public.ensure_monthly_dues(null, null, least(v_month, v_curr_month), v_now);

  select jsonb_build_object(
    'billing_month', v_month,
    'as_of_ist', to_char(v_now at time zone 'Asia/Kolkata', 'YYYY-MM-DD HH24:MI'),
    'active_owners', (select count(*) from public.owners where is_active = true),
    'non_active_owners', (select count(*) from public.owners where is_active = false),
    'active_tenants', (select count(*) from public.tenants where lifecycle_status = 'active'),
    'vacated_tenants', (select count(*) from public.tenants where lifecycle_status = 'vacated'),
    'deleted_tenants', (select count(*) from public.tenants where lifecycle_status = 'deleted' and restore_until > v_now),
    'total_approved_payments_all_time', (select coalesce(sum(amount_paid), 0)::numeric(14,2) from public.payments where approval_status = 'approved'),
    'total_approved_payments_month', (select coalesce(sum(amount_paid), 0)::numeric(14,2) from public.payments where approval_status = 'approved' and billing_month = v_month),
    'total_pending_payments_all_time', (select coalesce(sum(amount_paid), 0)::numeric(14,2) from public.payments where approval_status = 'pending'),
    'total_reversed_payments_all_time', (select coalesce(sum(amount_paid), 0)::numeric(14,2) from public.payments where approval_status = 'reversed'),
    'total_expected_month', (
      select coalesce(sum(md.expected_rent), 0)::numeric(14,2)
      from public.monthly_dues md
      join public.tenants t on t.id = md.tenant_id
      where md.billing_month = v_month
        and md.rent_status = 'set'
        and t.lifecycle_status = 'active'
    )
  ) into v_res;

  return v_res;
end;
$$;

create or replace function public.get_payments_page(
  p_tenant_id uuid default null,
  p_month text default null,
  p_status text default 'all',
  p_search text default '',
  p_limit integer default 25,
  p_offset integer default 0
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_role text;
  v_uid uuid;
  v_caller_role text;
  v_month text;
  v_status text;
  v_search text;
  v_limit integer;
  v_offset integer;
  v_res jsonb;
begin
  v_role := coalesce((select auth.jwt()) -> 'app_metadata' ->> 'role', '');
  v_uid := (select auth.uid());
  v_caller_role := coalesce(nullif(nullif(current_setting('role', true), ''), 'none'), session_user);
  if v_role = '' and v_caller_role not in ('postgres', 'service_role') then
    raise exception 'ACCESS_DENIED';
  end if;

  v_month := nullif(btrim(coalesce(p_month, '')), '');
  v_status := coalesce(nullif(btrim(p_status), ''), 'all');
  v_search := lower(btrim(coalesce(p_search, '')));
  v_limit := least(greatest(coalesce(p_limit, 25), 1), 100);
  v_offset := greatest(coalesce(p_offset, 0), 0);

  with scoped as (
    select
      p.*,
      t.full_name as tenant_name,
      t.room_number as tenant_room,
      t.tenant_code as tenant_code
    from public.payments p
    join public.tenants t on t.id = p.tenant_id
    where (
      v_role = 'admin'
      or (v_role = '' and v_caller_role in ('postgres', 'service_role'))
      or (v_role = 'owner' and p.owner_id = v_uid)
      or (v_role = 'tenant' and t.auth_user_id = v_uid)
    )
    and (p_tenant_id is null or p.tenant_id = p_tenant_id)
    and (v_month is null or p.billing_month = v_month)
    and (v_status = 'all' or p.approval_status = v_status)
    and (
      v_search = ''
      or lower(t.full_name) like '%' || v_search || '%'
      or lower(t.room_number) like '%' || v_search || '%'
      or lower(p.transaction_id) like '%' || v_search || '%'
      or lower(p.reference_note) like '%' || v_search || '%'
      or lower(p.billing_month) like '%' || v_search || '%'
    )
  ),
  cnt as (select count(*)::int as total_count from scoped),
  pg as (
    select * from scoped
    order by billing_month desc, created_at desc
    limit v_limit offset v_offset
  )
  select jsonb_build_object(
    'total_count', (select total_count from cnt),
    'limit', v_limit,
    'offset', v_offset,
    'payments', coalesce((select jsonb_agg(to_jsonb(pg)) from pg), '[]'::jsonb)
  ) into v_res;

  return v_res;
end;
$$;

-- Least-privilege execute grants (R01)
revoke all on function public.ks_date_ist(timestamptz) from public;
grant execute on function public.ks_date_ist(timestamptz) to authenticated, service_role;

revoke all on function public.ks_month_ist(timestamptz) from public;
grant execute on function public.ks_month_ist(timestamptz) to authenticated, service_role;

revoke all on function public.ks_month_due_date(text, integer) from public;
grant execute on function public.ks_month_due_date(text, integer) to authenticated, service_role;

revoke all on function public.effective_rent_record(uuid, date) from public, anon;
grant execute on function public.effective_rent_record(uuid, date) to authenticated, service_role;

revoke all on function public.guard_monthly_dues_immutable() from public, anon;
revoke all on function public.guard_payment_events_append_only() from public, anon;
revoke all on function public.log_payment_event() from public, anon;

revoke all on function public.ensure_single_month_due(uuid, uuid, text) from public, anon;
grant execute on function public.ensure_single_month_due(uuid, uuid, text) to authenticated, service_role;

revoke all on function public.ensure_monthly_dues(uuid, uuid, text, timestamptz) from public, anon;
grant execute on function public.ensure_monthly_dues(uuid, uuid, text, timestamptz) to authenticated, service_role;

revoke all on function public.owner_update_rent(uuid, numeric, date, text) from public, anon;
grant execute on function public.owner_update_rent(uuid, numeric, date, text) to authenticated, service_role;

revoke all on function public.owner_review_payment(uuid, text, text) from public, anon;
grant execute on function public.owner_review_payment(uuid, text, text) to authenticated, service_role;

revoke all on function public.owner_reverse_payment(uuid, text) from public, anon;
grant execute on function public.owner_reverse_payment(uuid, text) to authenticated, service_role;

revoke all on function public.get_tenant_ledger(uuid, text, timestamptz) from public, anon;
grant execute on function public.get_tenant_ledger(uuid, text, timestamptz) to authenticated, service_role;

revoke all on function public.get_owner_monthly_summary(text, text, text, integer, integer, timestamptz, uuid) from public, anon;
grant execute on function public.get_owner_monthly_summary(text, text, text, integer, integer, timestamptz, uuid) to authenticated, service_role;

revoke all on function public.get_admin_overview_summary(text, timestamptz) from public, anon;
grant execute on function public.get_admin_overview_summary(text, timestamptz) to authenticated, service_role;

revoke all on function public.get_payments_page(uuid, text, text, text, integer, integer) from public, anon;
grant execute on function public.get_payments_page(uuid, text, text, text, integer, integer) to authenticated, service_role;

commit;
