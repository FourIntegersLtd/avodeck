-- 0162 pipeline: a fact stored twice on a page is withdrawn once (FR-22).
--
-- Before answers were stored without repeats, one answer about a page could store the same fact more than once.
-- The same fact is what `repo.fact_key` and its date say: kind, value (case and spacing do not count), words, date,
-- date basis and details (blank ones do not count). One stays: the one the expert checked, else the oldest. The
-- others become `rejected` with the reason `duplicate` (0161), only while they are suggestions that no other row refers
-- to: no check, flag, note, comment, link, point, finding, citation, spot check, set-aside or line of the audit log.
-- Nothing is deleted.
--
-- The look through every table can take long. It locks only the repeats; the change to the table's rules, which locks
-- everyone out, is on its own in 0161. While it runs nobody can check a repeat or add a row whose foreign key names
-- one. Findings, spot checks, citations, comments and the audit log hold the id without a foreign key, so the lock
-- does not stop them. The look is therefore done again, for the repeats that are left, in the statement that withdraws
-- them. A line of those kinds added while that last look runs can still be missed: run it at a quiet time.
--
-- Safe to run again: a withdrawn fact is no longer compared, so a second run finds nothing. On an empty database it
-- does nothing, so it does not need the tables of later ranges to exist.

set role app_migrator;

do $$
declare
  uuid_text constant text := '[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}';
  repeats uuid[];
  named text;    -- a query for the id of every fact that a row names
  unnamed text;  -- the repeats that no row names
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
  select string_agg(format('select ' || case a.atttypid
      when 'uuid'::regtype then '%1$I'
      when 'uuid[]'::regtype then 'unnest(%1$I)'
      else $q$((regexp_matches(%1$I::text, $2, 'g'))[1])::uuid$q$
    end || ' from app.%2$I', a.attname, c.relname), ' union all ') into named
  from pg_catalog.pg_attribute a join pg_catalog.pg_class c on c.oid = a.attrelid
  where c.relnamespace = 'app'::regnamespace and c.relkind = 'r' and c.relname <> 'facts'
    and a.attnum > 0 and not a.attisdropped
    and (a.atttypid = 'jsonb'::regtype
      or (a.attname like '%fact%' and a.atttypid in ('uuid'::regtype, 'uuid[]'::regtype)));

  -- Two places name a fact in text. Comments belong to a later range, so on a new database they do not exist yet.
  named := concat_ws(' union all ', named,
    $q$select substring(target from '^fact:(' || $2 || ')$')::uuid from app.audit_log where target like 'fact:%'$q$,
    case when to_regclass('app.comments') is not null then
      $q$select substring(lower(target_id) from '^(' || $2 || ')$')::uuid from app.comments
        where target_kind = 'fact'$q$
    end);
  unnamed := 'array(select unnest($1) except (' || named || '))';

  execute 'select ' || unnamed into repeats using repeats, uuid_text;
  execute $q$update app.facts set status = 'rejected', withdrawn_reason = 'duplicate'
    where status = 'suggested' and id = any ($q$ || unnamed || ')' using repeats, uuid_text;
end
$$;

reset role;
