-- 0244 reader: what the expert records about a page's states (ADR 0050 sections 2 and 4, ADR 0049 rule 4).
-- Four append-only event tables. Ids, word ids, short codes and hashes only; the one piece of the expert's own text
-- (the limitation of an own-eyes check) is sealed with the case key (rule 6).

set role app_migrator;
set lock_timeout = '3s';

-- How many times the system (never the expert) has changed what a fact says or what is open on it. An
-- acknowledgement or a resolution is made against it, so the expert's own check does not undo either.
alter table app.facts add column result_version integer not null default 1;

create function app.facts_result_version() returns trigger
  language plpgsql
  set search_path = ''
as $$
begin
  if tg_op = 'INSERT' then
    new.result_version := 1;
    return new;
  end if;
  new.result_version := old.result_version;
  if session_user = 'app_api' or app.fact_only_sealed(old, new) then
    return new;
  end if;
  if (new.value, new.value_sealed, new.fields, new.word_ids, new.event_date, new.date_basis, new.page_id,
      new.withdrawn_reason, new.conflict_word_ids)
       is distinct from
     (old.value, old.value_sealed, old.fields, old.word_ids, old.event_date, old.date_basis, old.page_id,
      old.withdrawn_reason, old.conflict_word_ids)
     or not new.needs_resolution <@ old.needs_resolution then
    new.result_version := old.result_version + 1;
  end if;
  return new;
end
$$;
-- Named to run after `facts_resolution_guard`, which may add "late".
create trigger facts_result_version before insert or update on app.facts
  for each row execute function app.facts_result_version();

-- The events ----------------------------------------------------------------------------------------

create table app.late_fact_acknowledgements (
  id uuid primary key default gen_random_uuid(),
  case_id uuid not null references app.cases (id),
  page_id uuid not null references app.pages (id),
  person_id uuid not null references app.people (id),
  revision integer not null check (revision >= 0),
  at timestamptz not null default clock_timestamp(),
  fact_ids uuid[] not null,  -- empty when the system has since withdrawn every fact the note was about
  fact_versions integer[] not null,
  result_hash text not null check (result_hash ~ '^[0-9a-f]{64}$'),
  check (cardinality(fact_versions) = cardinality(fact_ids))
);

create table app.fact_resolutions (
  id uuid primary key default gen_random_uuid(),
  case_id uuid not null references app.cases (id),
  page_id uuid not null references app.pages (id),
  person_id uuid not null references app.people (id),
  revision integer not null check (revision >= 0),
  at timestamptz not null default clock_timestamp(),
  fact_id uuid not null references app.facts (id),
  result_version integer not null,
  item text not null check (item in ('incomplete', 'conflict', 'possible_duplicate')),
  field text check (field ~ '^[a-z][a-z0-9_]{0,39}$'),
  choice text not null check (choice in ('keep_first', 'keep_other', 'both_stand', 'same_record', 'complete_as_is')),
  word_ids text[] not null default '{}',
  check ((item = 'conflict') = (field is not null)),
  check (case item
           when 'conflict' then choice in ('keep_first', 'keep_other')
           when 'possible_duplicate' then choice in ('both_stand', 'same_record')
           else choice = 'complete_as_is'
         end)
);

create table app.region_dispositions (
  id uuid primary key default gen_random_uuid(),
  case_id uuid not null references app.cases (id),
  page_id uuid not null references app.pages (id),
  person_id uuid not null references app.people (id),
  revision integer not null check (revision >= 0),
  at timestamptz not null default clock_timestamp(),
  region_id uuid not null references app.page_regions (id),
  disposition text not null check (disposition in
    ('fact_extracted', 'no_fact', 'illegible', 'duplicate_or_struck', 'unresolved_disclosed'))
);

create table app.own_eyes_checks (
  id uuid primary key default gen_random_uuid(),
  case_id uuid not null references app.cases (id),
  page_id uuid not null references app.pages (id),
  person_id uuid not null references app.people (id),
  revision integer not null check (revision >= 0),
  at timestamptz not null default clock_timestamp(),
  image_sha256 text not null check (image_sha256 ~ '^[0-9a-f]{64}$'),
  region_id uuid references app.page_regions (id),  -- null: the whole page
  outcome text not null check (outcome in ('legible', 'partly_legible', 'illegible', 'no_relevant_information')),
  fact_ids uuid[] not null default '{}',
  region_ids uuid[] not null default '{}',
  limitation_sealed bytea
);

create index late_fact_acknowledgements_page on app.late_fact_acknowledgements (case_id, page_id);
create index fact_resolutions_fact on app.fact_resolutions (case_id, fact_id);
create index region_dispositions_page on app.region_dispositions (case_id, page_id);
create index own_eyes_checks_page on app.own_eyes_checks (case_id, page_id);

-- A page of the case's bundle, and a fact or region of that page.
create function app.page_review_guard() returns trigger
  language plpgsql
  security definer
  set search_path = ''
as $$
begin
  if not exists (select 1 from app.cases c join app.pages p on p.bundle_id = c.bundle_id
                  where c.id = new.case_id and p.id = new.page_id) then
    perform app.refuse('an event names a page of its case');
  end if;
  if tg_table_name = 'fact_resolutions' and not exists (
    select 1 from app.facts f
     where f.id = (to_jsonb(new) ->> 'fact_id')::uuid and f.case_id = new.case_id and f.page_id = new.page_id
  ) then
    perform app.refuse('a resolution names a fact of its page');
  end if;
  if to_jsonb(new) ->> 'region_id' is not null and not exists (
    select 1 from app.page_regions r
     where r.id = (to_jsonb(new) ->> 'region_id')::uuid and r.page_id = new.page_id
  ) then
    perform app.refuse('an event names a region of its page');
  end if;
  return new;
end
$$;

do $do$
declare
  t text;
  action text;
begin
  foreach t in array array['late_fact_acknowledgements', 'fact_resolutions', 'region_dispositions', 'own_eyes_checks']
  loop
    -- Anyone who may read the page may record what they saw; the rest follows verifying.
    action := case t when 'own_eyes_checks' then 'page.read' else 'fact.verify' end;
    execute format('create trigger %I before insert on app.%I for each row execute function app.page_review_guard()',
                   t || '_guard', t);
    execute format('create trigger %I before update or delete on app.%I for each row'
                   ' execute function app.append_only_log()', t || '_append_only', t);
    execute format('alter table app.%I enable row level security', t);
    execute format('revoke all on app.%I from public, app_api, app_worker', t);
    execute format('grant select, insert on app.%I to app_api', t);
    execute format('grant select on app.%I to app_worker', t);
    execute format('create policy %I on app.%I for select to app_api'
                   ' using (app.can_access_case(case_id, ''case.view_content''))', t || '_view', t);
    execute format('create policy %I on app.%I for insert to app_api'
                   ' with check (app.can_access_case(case_id, %L) and person_id = app.current_person_id())',
                   t || '_add', t, action);
    execute format('create policy %I on app.%I for select to app_worker using (case_id = app.current_job_case_id())',
                   t || '_job', t);
  end loop;
end
$do$;

select app.use_accessible_id_sets();

-- The P2s hook: an item is settled only by the event that answers it as the fact now stands.
create or replace function app.fact_resolution_settled(p_fact uuid, p_item text) returns boolean
  language sql stable
  set search_path = ''
as $$
  select exists (
    select 1 from app.facts f
     where f.id = p_fact and case
       when p_item = 'late' then exists (
         select 1 from app.late_fact_acknowledgements a
          where a.case_id = f.case_id and a.page_id = f.page_id and f.id = any(a.fact_ids)
            and a.fact_versions[array_position(a.fact_ids, f.id)] = f.result_version)
       else exists (
         select 1 from app.fact_resolutions r
          where r.case_id = f.case_id and r.fact_id = f.id and r.item = p_item
            and r.result_version = f.result_version)
         and (p_item <> 'conflict' or not exists (
           select 1 from jsonb_object_keys(f.conflict_word_ids) k
            where not exists (
              select 1 from app.fact_resolutions r
               where r.case_id = f.case_id and r.fact_id = f.id and r.item = 'conflict' and r.field = k
                 and r.result_version = f.result_version)))
     end)
$$;

reset lock_timeout;
reset role;
