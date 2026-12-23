-- Close direct API access to internal ledger helpers. Run after 0016.
begin;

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
  -- 0017: a signed-in caller must be this tenant, this tenant's owner, or admin
  if auth.uid() is not null
     and coalesce(auth.jwt() -> 'app_metadata' ->> 'role', '') <> 'admin'
     and not exists (
       select 1 from public.tenants t
       where t.id = p_tenant_id and t.owner_id = p_owner_id
         and (t.owner_id = auth.uid() or t.auth_user_id = auth.uid())) then
    raise exception 'ACCESS_DENIED';
  end if;
  -- 0017: tenants cannot create dues far outside the payment window
  if coalesce(auth.jwt() -> 'app_metadata' ->> 'role', '') = 'tenant'
     and p_month ~ '^[0-9]{4}-(0[1-9]|1[0-2])$'
     and to_date(p_month, 'YYYY-MM') not between
         date_trunc('month', now() at time zone 'Asia/Kolkata') - interval '24 months'
     and date_trunc('month', now() at time zone 'Asia/Kolkata') + interval '2 months' then
    raise exception 'PAYMENT_BAD_MONTH';
  end if;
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

revoke execute on function public.effective_rent_record(uuid, date) from public, anon, authenticated;

commit;
