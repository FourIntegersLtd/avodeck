-- 0241 reader: facts the old Undo left checked (BLOCKS-001). Before 0240, undoing "Not right" sent "correct", so a
-- fact came back "verified" whatever it had been: nobody had accepted it and a report could cite it, or a changed
-- fact lost that it was changed. This puts such facts back.
--
-- Each fact's check log is played from the start, reading a "correct" made on a rejected fact as the undo it was meant
-- to be. Not every such row was an Undo: before #421 the "1" or "c" key could also send "correct" on a rejected fact.
-- Such a fact goes back to "not checked yet", so the expert is asked about it again: the safe direction. A decision the expert has made since (change, confirm, undo) counts as theirs, so only what still rests on
-- the old Undo changes:
--   * checked now, never accepted: back to "not checked yet", with an "undo" row in the log;
--   * checked now, was "changed": back to "changed", with an "edit" row;
--   * marked "not right" again since: stays so, with rows that make Undo give back the right status;
--   * a page set aside that lists it as checked: the list says what it really was.
-- Points resting on a fact that changes go stale (0504), and the final check asks for it to be checked again. Served
-- reports are copies and do not change. Each repaired fact gets one audit row (ids only). The log row carries the
-- person whose press is being corrected; `reason` says it was this repair.
--
-- Safe to run again: a repaired fact's status and log agree, so nothing more is written.

set role app_migrator;

do $$
declare
  f record;
  v record;
  truth text;
  before text;
  mistaken uuid;  -- who pressed the old Undo; null when the log shows none
  to_add text[];
  step text;
  repaired jsonb := '[]';  -- audited after every case's log is written, so the two locks are taken in the app's order
begin
  -- Every fact that may change is held before the first row is written: a write to the check log or the audit trail
  -- takes a lock that lasts to the end, and someone holding a fact may be waiting for it.
  perform 1 from app.facts x
   where x.status in ('verified', 'edited', 'rejected') and x.withdrawn_reason is null
     and exists (select 1 from app.fact_verifications l where l.fact_id = x.id and l.action = 'not_right')
   order by x.id
     for update;

  for f in
    select x.id, x.case_id, x.status, x.value, x.fields, x.word_ids, x.event_date, x.date_basis, c.organisation_id
      from app.facts x join app.cases c on c.id = x.case_id
     where x.status in ('verified', 'edited', 'rejected') and x.withdrawn_reason is null
       and exists (select 1 from app.fact_verifications l where l.fact_id = x.id and l.action = 'not_right')
     order by x.id
  loop
    truth := 'suggested';
    before := null;
    mistaken := null;
    for v in select action, reason, person_id from app.fact_verifications where fact_id = f.id order by seq
    loop
      case v.action
        when 'not_right' then
          if truth <> 'rejected' then
            before := truth;
          end if;
          truth := 'rejected';
        when 'correct' then
          if truth = 'rejected' then
            truth := before;
            -- Putting a page back checks its facts again on purpose; it only passes on what was wrong before.
            if v.reason is distinct from 'quarantine_undone' then
              mistaken := v.person_id;
            end if;
          elsif truth <> 'edited' then
            truth := 'verified';
          end if;
        when 'edit' then truth := 'edited';
        when 'reset' then truth := 'suggested';
        when 'undo' then truth := case when truth = 'rejected' then before else 'suggested' end;
        else null;  -- move, remapped: the status is kept
      end case;
    end loop;
    continue when mistaken is null;

    to_add := '{}';
    if f.status in ('verified', 'edited') then
      if truth = 'suggested' then
        to_add := '{undo}';
      elsif truth = 'edited' and f.status = 'verified' then
        to_add := '{edit}';
      end if;
    elsif truth = 'rejected' and app.fact_status_before_rejection(f.id) is distinct from before then
      to_add := case before when 'edited' then '{edit,not_right}'::text[] else '{reset,not_right}'::text[] end;
    end if;

    if truth = 'rejected' then
      update app.page_quarantines q
         set prior_facts = (
               select jsonb_agg(case when e ->> 'id' = f.id::text then jsonb_set(e, '{status}', to_jsonb(before)) else e end)
                 from jsonb_array_elements(q.prior_facts) e)
       where q.status = 'confirmed'
         and q.prior_facts @> jsonb_build_array(jsonb_build_object('id', f.id))
         and not q.prior_facts @> jsonb_build_array(jsonb_build_object('id', f.id, 'status', before));
    end if;

    continue when to_add = '{}';
    if f.status <> 'rejected' then
      update app.facts set status = truth where id = f.id;
      if truth = 'suggested' then  -- "Please check" is about a check, as Undo leaves it
        delete from app.fact_flags where fact_id = f.id and flagged_for = 'recheck';
      end if;
    end if;
    foreach step in array to_add
    loop
      insert into app.fact_verifications (case_id, fact_id, person_id, action, old_value, new_value, old_fields,
          new_fields, old_word_ids, new_word_ids, old_event_date, new_event_date, old_date_basis, new_date_basis, reason)
        values (f.case_id, f.id, mistaken, step, f.value, f.value, f.fields, f.fields, f.word_ids, f.word_ids,
          f.event_date, f.event_date, f.date_basis, f.date_basis, 'repair_0241');
    end loop;
    repaired := repaired || jsonb_build_object('org', f.organisation_id, 'case', f.case_id, 'fact', f.id);
  end loop;

  insert into app.audit_log (organisation_id, case_id, action, target)
    select (r ->> 'org')::uuid, (r ->> 'case')::uuid, 'fact.check_repaired', 'fact:' || (r ->> 'fact')
      from jsonb_array_elements(repaired) r;
end
$$;

reset role;
