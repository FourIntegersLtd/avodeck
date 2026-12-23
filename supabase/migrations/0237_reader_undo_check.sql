-- 0237 reader: undoing a check (decision 0042). A verified fact may go back to suggested until something
-- written rests on it: an opinion or report citation, a point, or the Points against flag. `facts_guard` is the
-- 0219 body plus that move; the check log takes the action `undo` (the 0226 provenance rule still applies).

set role app_migrator;

alter table app.fact_verifications drop constraint fact_verifications_action_check;
alter table app.fact_verifications add constraint fact_verifications_action_check
  check (action in ('correct', 'not_right', 'edit', 'move', 'remapped', 'reset', 'undo'));

-- A suggested or dismissed point is not yet (or no longer) the expert's, so it holds nothing.
-- plpgsql, not sql: the points, opinions and citations tables are created by later (05xx, 06xx) migrations, so
-- the names are looked up when the function runs, not when it is made.
create function app.fact_relied_on(fact uuid) returns boolean
  language plpgsql
  stable
  security definer
  set search_path = ''
as $$
begin
  return exists (
    select 1 from app.facts f
    where f.id = fact and app.can_access_case(f.case_id, 'fact.verify') and (
      exists (select 1 from app.opinions o where o.case_id = f.case_id
              and o.citation_refs @> jsonb_build_array(jsonb_build_object('fact_id', f.id::text)))
      or exists (select 1 from app.citations c where c.fact_id = f.id)
      or exists (select 1 from app.points p where p.fact_id = f.id and p.status in ('accepted', 'stale'))
      or exists (select 1 from app.fact_flags g where g.fact_id = f.id and g.flagged_for = 'points'))
  );
end
$$;
revoke all on function app.fact_relied_on(uuid) from public;
grant execute on function app.fact_relied_on(uuid) to app_api, app_worker;

create or replace function app.facts_guard() returns trigger
  language plpgsql
  security definer
  set search_path = ''
as $$
begin
  if tg_op = 'INSERT' then
    if new.status <> 'suggested' then
      perform app.refuse('a new fact starts suggested');
    end if;
    if not exists (
      select 1 from app.pages p
        join app.cases c on c.bundle_id = p.bundle_id
      where p.id = new.page_id and c.id = new.case_id
    ) then
      perform app.refuse('a fact cites a page of its own case');
    end if;
    new.version := 1;
    return new;
  end if;
  if new.case_id is distinct from old.case_id then
    perform app.refuse('a fact stays on its page');
  end if;
  if new.page_id is distinct from old.page_id and not exists (
    select 1 from app.pages p where p.id = old.page_id and p.superseded_by_page_id = new.page_id
  ) then
    perform app.refuse('a fact stays on its page');
  end if;
  -- Reassignment (0031): only from inside cases_named_expert_reset, for the case it names.
  if new.status = 'suggested' and old.status <> 'suggested'
     and current_setting('app.fact_checks_reset', true) = new.case_id::text and pg_trigger_depth() > 1 then
    new.version := old.version + 1;
    new.updated_at := now();
    return new;
  end if;
  -- A check and a reassignment never cross (0031): hold the case row while the check is made.
  -- The person must hold a role named in the case's verification_duty_roles (default: named_expert
  -- only, matching every launch pack exactly). named_expert always carries verification duty
  -- (enforced by the pack loader), so this is never a way to turn verification off.
  if new.status is distinct from old.status and new.status <> 'suggested' then
    perform 1 from app.cases c where c.id = new.case_id for share;
    if session_user = 'app_api' and not exists (
      select 1 from (
        select c.named_expert_id as pid, 'named_expert'::text as role
          from app.cases c where c.id = new.case_id
        union all
        select cm.person_id, cm.case_role
          from app.case_members cm where cm.case_id = new.case_id and cm.removed_at is null
      ) people
      where people.pid = app.current_person_id()
        and (select c2.verification_duty_roles from app.cases c2 where c2.id = new.case_id) @> array[people.role]
    ) then
      raise exception using errcode = '42501', message = 'only a role with verification duty checks facts';
    end if;
  end if;
  -- Undoing a check (decision 0042): the named expert only, whatever the pack's duty roles, and never once
  -- something written rests on the fact.
  if old.status = 'verified' and new.status = 'suggested' then
    perform 1 from app.cases c where c.id = new.case_id for share;
    if session_user in ('app_api', 'app_worker') then
      if not exists (
        select 1 from app.cases c where c.id = new.case_id and c.named_expert_id = app.current_person_id()
      ) then
        raise exception using errcode = '42501', message = 'only the named expert undoes a check';
      end if;
      if app.fact_relied_on(old.id) then
        perform app.refuse('a fact that is relied on stays checked');
      end if;
    end if;
  end if;
  if new.status is distinct from old.status and (old.status, new.status) not in (
    ('suggested', 'verified'), ('suggested', 'edited'), ('suggested', 'rejected'),
    ('verified', 'rejected'), ('edited', 'rejected'), ('rejected', 'verified'), ('verified', 'edited'), ('verified', 'suggested')
  ) then
    perform app.refuse(format('fact status cannot change from %s to %s', old.status, new.status));
  end if;
  -- app.set_fact_availability() alone may change when an entry reached the clinician without a new version.
  if current_setting('app.fact_availability_write', true) = new.id::text
     and (to_jsonb(new) - '{available_at,availability_basis}'::text[])
         = (to_jsonb(old) - '{available_at,availability_basis}'::text[]) then
    return new;
  end if;
  new.version := old.version + 1;
  new.updated_at := now();
  return new;
end
$$;

reset role;
