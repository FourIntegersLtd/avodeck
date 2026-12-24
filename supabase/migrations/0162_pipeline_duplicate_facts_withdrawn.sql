-- 0162 pipeline: a fact stored twice on a page is withdrawn once (FR-22).
--
-- Before answers were stored without repeats, one answer about a page could store the same fact more than once.
-- The same fact is what `repo.fact_key` and its date say: kind, value (case and spacing do not count), words, date,
-- date basis and details (blank ones do not count). One stays: the one the expert checked, else the oldest. The
-- others become `rejected` with the reason `duplicate` (0161), only while they are suggestions that no other row refers
-- to: no check, flag, note, comment, link, point, finding, citation, spot check, set-aside or line of the audit log.
-- Nothing is deleted.
--
-- The look through every table can take long. It locks only the repeats, so nobody can cite or check one meanwhile;
-- the change to the table's rules, which locks everyone out, is on its own in 0161.
--
-- Safe to run again: a withdrawn fact is no longer compared, so a second run finds nothing. On an empty database it
-- does nothing, so it does not need the tables of later ranges to exist.

set role app_migrator;

do $$
declare
  uuid_text constant text := '[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}';
  repeats uuid[];
  place record;
begin
  select array_agg(id) into repeats from (
    select f.id, f.status, row_number() over (
      partition by f.case_id, f.page_id, f.kind, f.event_date, f.date_basis,
        lower(btrim(regexp_replace(f.value, '\s+', ' ', 'g'))),
        array(select distinct w from unnest(f.word_ids) w order by w),
        (select jsonb_object_agg(d.key, d.value) from jsonb_each(f.fields) d
          where d.value not in ('null'::jsonb, '""'::jsonb))::text
      order by f.status = 'suggested', f.created_at, f.id
    ) as place
    from app.facts f where f.status <> 'rejected' and f.value is not null
  ) same where same.place > 1 and same.status = 'suggested';

  if repeats is null then
    return;
  end if;
  perform 1 from app.facts where id = any (repeats) order by id for update;

  -- Every place that can name a fact: a fact column, a list of facts, or an id inside a json value (citations).
  for place in
    select c.relname as tab, a.attname as col, a.atttypid::regtype::text as kind
    from pg_catalog.pg_attribute a join pg_catalog.pg_class c on c.oid = a.attrelid
    where c.relnamespace = 'app'::regnamespace and c.relkind = 'r' and c.relname <> 'facts'
      and a.attnum > 0 and not a.attisdropped
      and (a.atttypid = 'jsonb'::regtype
        or (a.attname like '%fact%' and a.atttypid in ('uuid'::regtype, 'uuid[]'::regtype)))
  loop
    execute format(
      'select array(select unnest($1) except select ' || case place.kind
        when 'uuid' then '%1$I'
        when 'uuid[]' then 'unnest(%1$I)'
        else '((regexp_matches(%1$I::text, $2, ''g''))[1])::uuid'
      end || ' from app.%2$I)', place.col, place.tab
    ) into repeats using repeats, uuid_text;
  end loop;

  -- Two places name a fact in text. Comments belong to a later range, so on a new database they do not exist yet.
  repeats := array(select unnest(repeats) except
    select substring(target from '^fact:(' || uuid_text || ')$')::uuid from app.audit_log where target like 'fact:%');
  if to_regclass('app.comments') is not null then
    repeats := array(select r from unnest(repeats) r where not exists (
      select from app.comments c where c.target_kind = 'fact' and lower(c.target_id) = r::text));
  end if;

  update app.facts set status = 'rejected', withdrawn_reason = 'duplicate'
  where id = any (repeats) and status = 'suggested';
end
$$;

reset role;
