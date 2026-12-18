-- 0010: First-time rent says "Your monthly rent is ₹...", subsequent edits say Increase/Decrease;
-- and guard room vacate notice so it is only allowed after profile approval.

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
begin
  if current_setting('app.skip_rent_trigger', true) = '1' then
    return new;
  end if;

  v_reason := coalesce(nullif(current_setting('app.rent_reason', true), ''), '');
  v_effective := coalesce(nullif(current_setting('app.rent_effective_from', true), '')::date, current_date);

  if TG_OP = 'INSERT' then
    if coalesce(new.monthly_rent, 0) > 0 then
      insert into public.rent_history (tenant_id, owner_id, old_rent, new_rent, effective_from, reason)
      values (new.id, new.owner_id, 0, new.monthly_rent, v_effective, v_reason);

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

    insert into public.rent_history (tenant_id, owner_id, old_rent, new_rent, effective_from, reason)
    values (new.id, new.owner_id, old.monthly_rent, new.monthly_rent, v_effective, v_reason);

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
    elsif new.monthly_rent < old.monthly_rent then
      v_diff := old.monthly_rent - new.monthly_rent;
      insert into public.notifications (
        tenant_id, type, title_en, title_hi, message_en, message_hi, metadata
      ) values (
        new.id,
        'rent_change',
        'Rent Decreased',
        'किराया कम किया गया है',
        format(
          'Your monthly rent has decreased from ₹%s to ₹%s (-₹%s), effective %s.%s',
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

drop trigger if exists trg_on_tenant_rent_insert on public.tenants;
create trigger trg_on_tenant_rent_insert
  after insert on public.tenants
  for each row execute function public.on_tenant_rent_change();

create or replace function public.set_vacate_notice(
  p_tenant_id uuid,
  p_vacate_date date,
  p_reason text default ''
)
returns public.tenants
language plpgsql
security invoker
set search_path = ''
as $$
declare
  v_role text;
  v_uid uuid;
  v_row public.tenants;
begin
  v_role := coalesce((select auth.jwt()) -> 'app_metadata' ->> 'role', '');
  v_uid := (select auth.uid());

  if v_role not in ('owner', 'tenant') then
    raise exception 'Only owner or tenant can set a vacate notice.';
  end if;
  if p_vacate_date is null then
    raise exception 'Vacate date is required.';
  end if;

  select * into v_row
  from public.tenants
  where id = p_tenant_id
    and lifecycle_status = 'active'
    and (
      (v_role = 'owner' and owner_id = v_uid)
      or (v_role = 'tenant' and auth_user_id = v_uid)
    );

  if v_row.id is null then
    raise exception 'Active tenant not found or access denied.';
  end if;
  if v_row.approval_status <> 'approved' then
    raise exception 'Room vacate option is only available after the tenant profile is approved.';
  end if;

  update public.tenants
  set vacate_requested_by = v_role,
      vacate_date = p_vacate_date,
      vacate_reason = coalesce(p_reason, ''),
      vacate_requested_at = now()
  where id = p_tenant_id
    and lifecycle_status = 'active'
    and approval_status = 'approved'
  returning * into v_row;

  if v_role = 'owner' then
    insert into public.notifications (
      tenant_id, type, title_en, title_hi, message_en, message_hi, metadata
    ) values (
      v_row.id,
      'general',
      'Vacate Notice from Owner',
      'मकान मालिक द्वारा खाली करने की सूचना',
      format(
        'The Owner has set your room vacate date to %s.%s',
        to_char(p_vacate_date, 'DD Mon YYYY'),
        case when coalesce(p_reason, '') <> '' then ' Note: ' || p_reason else '' end
      ),
      format(
        'मकान मालिक ने कमरा खाली करने की तारीख %s तय की है।%s',
        to_char(p_vacate_date, 'DD-MM-YYYY'),
        case when coalesce(p_reason, '') <> '' then ' टिप्पणी: ' || p_reason else '' end
      ),
      jsonb_build_object('vacate_date', p_vacate_date, 'by', 'owner', 'reason', coalesce(p_reason, ''))
    );
  end if;

  return v_row;
end;
$$;
