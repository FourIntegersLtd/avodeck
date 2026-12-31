-- 0240 reader: undoing "Not right" (BLOCKS-001). A rejected fact goes back to the status it had before it was
-- rejected (suggested, verified or edited), read from the append-only check log. Until now the only way back was
-- "verified", so undoing a wrong press on a suggestion nobody had checked made it a checked fact. `facts_guard` is
-- the 0237 body plus the block marked 0240 and two more moves out of `rejected`; `facts_provenance_check` is the 0226
-- body plus the block marked 0240, so the log always shows the way back.

set role app_migrator;

-- What a rejected fact was before its latest "not right": the log played from the start. Null when the log does not
-- end with the fact rejected (the system withdrew it, or it is not rejected). Runs with the caller's rights: the
-- running app reads the log under row-level security, the guard as its owner.
create function app.fact_status_before_rejection(fact uuid) returns text
  language plpgsql
  stable
  set search_path = ''
as $$
declare
  act text;
  status text := 'suggested';
  before text;
begin
  for act in select v.action from app.fact_verifications v where v.fact_id = fact order by v.seq
  loop
    case act
      when 'not_right' then
        if status <> 'rejected' then
          before := status;
        end if;
        status := 'rejected';
      when 'correct' then  -- confirming a changed fact flagged "Please check" leaves it changed
        if status <> 'edited' then
          status := 'verified';
        end if;
      when 'edit' then status := 'edited';
      when 'reset' then status := 'suggested';
      when 'undo' then status := case when status = 'rejected' then before else 'suggested' end;
      else null;  -- move, remapped: the status is kept
    end case;
  end loop;
  return case when status = 'rejected' then before end;
end
$$;
revoke all on function app.fact_status_before_rejection(uuid) from public;
grant execute on function app.fact_status_before_rejection(uuid) to app_api, app_worker;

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
  -- Undoing "Not right" (0240): the named expert only, and only back to what the check log says the fact was. The one
  -- other way back is the undo of a page set aside, being made now, for the facts it lists as checked before
  -- (`prior_facts`, 0108): of every case on the page's bundle, not only the one it is undone from (ADR 0034).
  if old.status = 'rejected' and new.status <> 'rejected' and session_user in ('app_api', 'app_worker') then
    perform 1 from app.cases c where c.id = new.case_id for share;
    if not exists (
      select 1 from app.cases c where c.id = new.case_id and c.named_expert_id = app.current_person_id()
    ) then
      raise exception using errcode = '42501', message = 'only the named expert undoes a rejection';
    end if;
    if old.withdrawn_reason is not null then
      perform app.refuse('a suggestion the system withdrew stays withdrawn');
    end if;
    if new.status is distinct from app.fact_status_before_rejection(old.id) and not (
      new.status = 'verified' and exists (
        select 1 from app.page_quarantines q
          join app.pages p on p.id = q.page_id and p.quarantined
        where q.page_id = old.page_id and q.status = 'undone' and q.closed_at = now()
          and (q.prior_facts @> jsonb_build_array(jsonb_build_object('id', old.id, 'status', 'verified'))
               or q.prior_facts @> jsonb_build_array(jsonb_build_object('id', old.id, 'status', 'edited')))
      )
    ) then
      perform app.refuse('a rejected fact goes back only to the status it had');
    end if;
  end if;
  if new.status is distinct from old.status and (old.status, new.status) not in (
    ('suggested', 'verified'), ('suggested', 'edited'), ('suggested', 'rejected'),
    ('verified', 'rejected'), ('edited', 'rejected'), ('verified', 'edited'), ('verified', 'suggested'),
    ('rejected', 'suggested'), ('rejected', 'verified'), ('rejected', 'edited')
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

create or replace function app.facts_provenance_check() returns trigger
  language plpgsql
  security definer
  set search_path = ''
as $$
declare
  cur app.facts;
  was_checked boolean;
  is_checked boolean;
  status_moved boolean;
  value_moved boolean;
  fields_moved boolean;
  words_moved boolean;
  date_moved boolean;
begin
  if session_user not in ('app_api', 'app_worker') then
    return null;
  end if;
  select * into cur from app.facts f where f.id = new.id;
  if not found then
    return null;  -- deleted again in the same transaction
  end if;
  if (tg_op = 'INSERT' or cur.word_ids is distinct from old.word_ids or cur.page_id is distinct from old.page_id)
     and exists (
       select 1 from unnest(coalesce(cur.word_ids, '{}'::text[])) w
       where not exists (select 1 from app.ocr_words o where o.page_id = cur.page_id and o.word_id = w)
     ) then
    perform app.refuse('a fact cites words of its own page');
  end if;
  if tg_op <> 'UPDATE' then
    return null;
  end if;
  was_checked := old.status in ('verified', 'edited');
  is_checked := cur.status in ('verified', 'edited');
  -- 0240: a rejected fact that becomes a suggestion again says so in the log (an undo, or a new named expert).
  if old.status = 'rejected' and cur.status = 'suggested' and not exists (
    select 1 from app.fact_verifications v
    where v.fact_id = cur.id and v.at = now() and v.action in ('undo', 'reset')
  ) then
    perform app.refuse('a rejected fact goes back only with a row in the check log');
  end if;
  if not (was_checked or is_checked) then
    return null;  -- a suggestion or a rejected fact: nothing checked changes
  end if;
  status_moved := was_checked <> is_checked;
  value_moved := cur.value is distinct from old.value;
  fields_moved := cur.fields is distinct from old.fields;
  words_moved := cur.word_ids is distinct from old.word_ids;
  date_moved := cur.event_date is distinct from old.event_date or cur.date_basis is distinct from old.date_basis;
  if not (status_moved or value_moved or fields_moved or words_moved or date_moved) then
    return null;
  end if;
  if not exists (
    select 1 from app.fact_verifications v
    where v.fact_id = cur.id and v.at = now()
      and (not (status_moved or value_moved)
           or (v.old_value is not distinct from old.value and v.new_value is not distinct from cur.value))
      and (not fields_moved
           or (v.old_fields is not distinct from old.fields and v.new_fields is not distinct from cur.fields))
      and (not words_moved
           or (v.old_word_ids is not distinct from old.word_ids and v.new_word_ids is not distinct from cur.word_ids))
      and (not date_moved
           or (v.old_event_date is not distinct from old.event_date
               and v.new_event_date is not distinct from cur.event_date
               and v.old_date_basis is not distinct from old.date_basis
               and v.new_date_basis is not distinct from cur.date_basis))
  ) then
    perform app.refuse('a checked fact changes only with a row in the check log');
  end if;
  return null;
end
$$;

reset role;
