-- Undo 0242. The sealed values are lost: run only where none were written (`value_sealed` empty).

set role app_migrator;
set lock_timeout = '3s';

do $$
begin
  if exists (select 1 from app.facts where value_sealed is not null)
     or exists (select 1 from app.fact_verifications where coalesce(old_value_sealed, new_value_sealed) is not null)
  then
    raise exception 'sealed fact values exist; this cannot be undone';
  end if;
end
$$;

delete from app.job_kind_actions where kind = 'seal_fact_values';
drop function app.cases_with_plain_fact_values();
drop trigger facts_guard_update on app.facts;
drop trigger facts_guard on app.facts;
create trigger facts_guard before insert or update on app.facts
  for each row execute function app.facts_guard();
drop trigger facts_provenance on app.facts;
create constraint trigger facts_provenance
  after insert or update of word_ids, page_id, value, fields, status, event_date, date_basis on app.facts
  deferrable initially deferred
  for each row execute function app.facts_provenance_check();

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

create or replace function app.fact_verifications_hash(r app.fact_verifications) returns text
  language sql immutable
  set search_path = ''
as $$
  select encode(sha256(convert_to(concat_ws(chr(31),
    r.id::text, r.case_id::text, r.fact_id::text, coalesce(r.person_id::text, ''), r.seq::text, r.action,
    coalesce(r.old_value, ''), coalesce(r.new_value, ''), coalesce(r.old_fields::text, ''),
    coalesce(r.new_fields::text, ''), coalesce(r.old_word_ids::text, ''), coalesce(r.new_word_ids::text, ''),
    coalesce(r.old_page_id::text, ''), coalesce(r.new_page_id::text, ''), coalesce(r.reason, ''),
    ((extract(epoch from r.at) * 1000000)::bigint)::text,
    r.correction_id::text,  -- concat_ws skips a null: rows without one hash as they did (0211)
    -- the same for a row with no dates: nothing is appended, so rows written before 0227 still verify
    case when r.old_event_date is null and r.new_event_date is null
              and r.old_date_basis is null and r.new_date_basis is null then null
         else concat_ws(chr(30), coalesce(to_char(r.old_event_date, 'YYYY-MM-DD'), ''),
                        coalesce(to_char(r.new_event_date, 'YYYY-MM-DD'), ''),
                        coalesce(r.old_date_basis, ''), coalesce(r.new_date_basis, ''))
    end,
    r.prev_hash), 'UTF8')), 'hex')
$$;

create or replace function app.cases_named_expert_reset() returns trigger
  language plpgsql
  security definer
  set search_path = ''
as $$
declare
  f record;
  last_reset bigint;
  edit_seq bigint;
  s_value text;
  s_fields jsonb;
  s_words text[];
begin
  if app.case_ever_served(new.id) then
    perform app.refuse('the named expert cannot change after serving');
  end if;
  perform set_config('app.fact_checks_reset', new.id::text, true);
  for f in select * from app.facts where case_id = new.id and status <> 'suggested' order by created_at, id
  loop
    select coalesce(max(r.seq), -1) into last_reset
    from app.fact_verifications r where r.fact_id = f.id and r.action = 'reset';
    edit_seq := null;
    select r.seq, r.old_value, coalesce(r.old_fields, f.fields), r.old_word_ids into edit_seq, s_value, s_fields, s_words
    from app.fact_verifications r
    where r.fact_id = f.id and r.action = 'edit' and r.seq > last_reset and r.old_word_ids is not null
    order by r.seq limit 1;
    if edit_seq is null or exists (
      select 1 from app.fact_verifications r
      where r.fact_id = f.id and r.seq > edit_seq and r.action in ('remapped', 'move')) then
      s_value := f.value;
      s_fields := f.fields;
      s_words := f.word_ids;
    end if;
    update app.facts set
      status = 'suggested',
      value = s_value,
      fields = s_fields,
      word_ids = s_words,
      bbox = case when s_words = f.word_ids then f.bbox else app.word_box(f.page_id, s_words) end
    where id = f.id;
    insert into app.fact_verifications (case_id, fact_id, person_id, action, old_value, new_value, old_fields,
                                        new_fields, old_word_ids, new_word_ids)
    values (f.case_id, f.id, null, 'reset', f.value, s_value, f.fields, s_fields, f.word_ids, s_words);
    delete from app.fact_flags g where g.fact_id = f.id and g.flagged_for = 'recheck';
  end loop;
  perform set_config('app.fact_checks_reset', '', true);
  return null;
end
$$;

create or replace function app.purge_quarantined_page(p_quarantine_id uuid) returns text
  language plpgsql
  security definer
  set search_path = ''
as $$
declare
  q record;
  doc uuid;
  path text;
begin
  select pq.id, pq.case_id, pq.page_id, pq.status into q
    from app.page_quarantines pq where pq.id = p_quarantine_id for update;
  if not found or q.status <> 'confirmed' then
    perform app.refuse('only a confirmed quarantine is deleted');
  end if;
  delete from app.ocr_words where page_id = q.page_id;
  delete from app.word_corrections where page_id = q.page_id;
  update app.page_analysis set extraction = null, minhash = null, phash = null, printed_dates = '{}'
    where page_id = q.page_id;
  update app.facts set value = null, fields = '{}', bbox = null,
      status = 'rejected'
    where page_id = q.page_id;
  update app.pages set image_path = null, transcribed_by_expert_text = null where id = q.page_id;
  update app.page_quarantines set status = 'purged', purged_at = now() where id = q.id;
  insert into app.audit_log (organisation_id, case_id, action, target)
    select c.organisation_id, q.case_id, 'page.quarantine_purged', 'page:' || q.page_id
    from app.cases c where c.id = q.case_id;
  select p.document_id into doc from app.pages p where p.id = q.page_id;
  if doc is not null and not exists (
    select 1 from app.pages p
    where p.document_id = doc
      and not exists (select 1 from app.page_quarantines x where x.page_id = p.id and x.status = 'purged')
  ) then
    select d.storage_path into path from app.documents d where d.id = doc;
    update app.documents set storage_path = null where id = doc;
  end if;
  return path;
end
$$;

drop function app.fact_only_sealed(app.facts, app.facts);
alter table app.fact_verifications drop column old_value_sealed, drop column new_value_sealed;
alter table app.facts drop constraint facts_value_once, drop column value_sealed;

reset lock_timeout;
reset role;
