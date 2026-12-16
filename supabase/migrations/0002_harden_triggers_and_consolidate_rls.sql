-- Switch trigger helper functions to SECURITY INVOKER (RLS already grants callers needed write permissions)

create or replace function public.sync_occupants_count()
returns trigger
language plpgsql
security invoker
set search_path = ''
as $$
declare
  v_tenant_id uuid;
  v_extra integer;
begin
  v_tenant_id := coalesce(new.tenant_id, old.tenant_id);

  select count(*)::integer
  into v_extra
  from public.household_members
  where tenant_id = v_tenant_id
    and is_active = true
    and status in ('approved', 'pending_edit', 'pending_remove');

  update public.tenants
  set occupants_count = 1 + coalesce(v_extra, 0)
  where id = v_tenant_id;

  return null;
end;
$$;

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
begin
  if current_setting('app.skip_rent_trigger', true) = '1' then
    return new;
  end if;

  if new.monthly_rent is distinct from old.monthly_rent then
    v_reason := coalesce(nullif(current_setting('app.rent_reason', true), ''), '');
    v_effective := coalesce(nullif(current_setting('app.rent_effective_from', true), '')::date, current_date);

    insert into public.rent_history (tenant_id, owner_id, old_rent, new_rent, effective_from, reason)
    values (new.id, new.owner_id, old.monthly_rent, new.monthly_rent, v_effective, v_reason);

    if new.monthly_rent > old.monthly_rent then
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
    elsif old.monthly_rent > 0 and new.monthly_rent < old.monthly_rent then
      insert into public.notifications (
        tenant_id, type, title_en, title_hi, message_en, message_hi, metadata
      ) values (
        new.id,
        'rent_change',
        'Rent Updated',
        'किराया अपडेट किया गया',
        format(
          'Your monthly rent has been updated from ₹%s to ₹%s, effective %s.',
          to_char(old.monthly_rent, 'FM999999990'),
          to_char(new.monthly_rent, 'FM999999990'),
          to_char(v_effective, 'DD Mon YYYY')
        ),
        format(
          'आपका मासिक किराया ₹%s से बदलकर ₹%s कर दिया गया है, लागू तिथि: %s।',
          to_char(old.monthly_rent, 'FM999999990'),
          to_char(new.monthly_rent, 'FM999999990'),
          to_char(v_effective, 'DD-MM-YYYY')
        ),
        jsonb_build_object(
          'old_rent', old.monthly_rent,
          'new_rent', new.monthly_rent,
          'effective_from', v_effective,
          'reason', v_reason
        )
      );
    end if;
  end if;

  return new;
end;
$$;
