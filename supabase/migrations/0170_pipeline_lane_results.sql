-- 0170 pipeline: processing revisions, lane results and facts that need the expert (ADR 0049 rules 3 and 4,
-- ADR 0050 section 2). Every new column holds ids, word ids, field names or short codes, never page text (rule 6).

set role app_migrator;
-- Give up soon rather than queue every later write behind a table lock; checks on `facts` are not scanned.
set lock_timeout = '3s';

-- Shapes -----------------------------------------------------------------------------------------

create function app.is_word_id(p text) returns boolean
  language sql immutable strict parallel safe
  set search_path = ''
as $$ select p ~ '^[a-z]{1,2}[0-9]{1,6}([a-z]{1,2}[0-9]{1,6})?$' $$;

create function app.are_word_ids(p jsonb) returns boolean
  language sql immutable parallel safe
  set search_path = ''
as $$
  select case when jsonb_typeof(p) <> 'array' then false else not exists (
    select 1 from jsonb_array_elements(p) e
     where jsonb_typeof(e) <> 'string' or not app.is_word_id(e #>> '{}')) end
$$;

-- {field name: [word id]}, or with `p_spans` {field name: [[word id]]} (one list for each other answer).
create function app.is_field_word_ids(p jsonb, p_spans boolean) returns boolean
  language sql immutable parallel safe
  set search_path = ''
as $$
  select case when jsonb_typeof(p) <> 'object' then false else not exists (
    select 1 from jsonb_each(p) f
     where f.key !~ '^[a-z][a-z0-9_]{0,39}$'
        or case
             when not p_spans then not app.are_word_ids(f.value)
             when jsonb_typeof(f.value) <> 'array' then true
             else exists (select 1 from jsonb_array_elements(f.value) s where not app.are_word_ids(s))
           end) end
$$;
grant execute on function app.is_word_id(text), app.are_word_ids(jsonb), app.is_field_word_ids(jsonb, boolean)
  to app_api, app_worker;

-- Facts ------------------------------------------------------------------------------------------

alter table app.facts
  add column occurrence_id text,
  add column entry_anchor text,
  add column field_word_ids jsonb not null default '{}',
  add column alternate_word_ids jsonb not null default '{}',
  add column conflict_word_ids jsonb not null default '{}',
  add column answer_ids uuid[] not null default '{}',
  add column needs_resolution text[] not null default '{}',
  add constraint facts_occurrence_id_check
    check (occurrence_id ~ '^[a-z]{0,3}[0-9]{1,9}([_.:-]?[a-z]{0,3}[0-9]{1,9}){0,3}$') not valid,
  add constraint facts_entry_anchor_check check (app.is_word_id(entry_anchor)) not valid,
  add constraint facts_field_word_ids_check check (app.is_field_word_ids(field_word_ids, false)) not valid,
  add constraint facts_alternate_word_ids_check check (app.is_field_word_ids(alternate_word_ids, true)) not valid,
  add constraint facts_conflict_word_ids_check check (app.is_field_word_ids(conflict_word_ids, true)) not valid,
  add constraint facts_needs_resolution_check
    check (needs_resolution <@ array['incomplete', 'conflict', 'possible_duplicate', 'late']
           and cardinality(needs_resolution) <= 4) not valid;

-- The hook for the event that settles an item. The reader package replaces this function to look for its own
-- event (the acknowledgement, or the resolution the expert recorded). Until then nothing is settled.
create function app.fact_resolution_settled(p_fact uuid, p_item text) returns boolean
  language sql stable
  set search_path = ''
as $$ select false $$;

create function app.facts_resolution_guard() returns trigger
  language plpgsql
  security definer
  set search_path = ''
as $$
declare
  changed boolean := true;
begin
  if session_user not in ('app_api', 'app_worker') then
    return new;
  end if;
  if tg_op = 'UPDATE' then
    if session_user = 'app_api'
       and (new.occurrence_id, new.entry_anchor, new.field_word_ids, new.alternate_word_ids, new.conflict_word_ids,
            new.answer_ids)
           is distinct from (old.occurrence_id, old.entry_anchor, old.field_word_ids, old.alternate_word_ids,
                             old.conflict_word_ids, old.answer_ids) then
      perform app.refuse('how a fact was read is written by the worker only');
    end if;
    if exists (select 1 from unnest(old.needs_resolution) i
                where i <> all (new.needs_resolution) and not app.fact_resolution_settled(old.id, i)) then
      perform app.refuse('an item is cleared only with the event that settles it');
    end if;
    changed := (new.value, new.fields, new.word_ids, new.event_date, new.date_basis)
                 is distinct from (old.value, old.fields, old.word_ids, old.event_date, old.date_basis)
               or new.value_sealed is distinct from old.value_sealed;
    changed := changed and not app.fact_only_sealed(old, new);
  end if;
  -- "late": the system added or changed a fact on a page the named expert had already read. Only for a case
  -- processed progressively (`processing_state` set), so nothing changes for the others.
  if session_user = 'app_worker' and changed and 'late' <> all (new.needs_resolution) and exists (
    select 1 from app.cases c where c.id = new.case_id and c.processing_state is not null
  ) then
    -- Wait for a read being recorded now (the lock of `page_reads_chain`), then look in a new statement. The
    -- revision lock comes first, everywhere, so that the two cannot deadlock.
    perform pg_advisory_xact_lock(hashtextextended('processing_revision:' || new.case_id::text, 0));
    perform pg_advisory_xact_lock(7410202, hashtext(new.case_id::text));
    if exists (
      select 1 from app.cases c
        join app.page_reads r on r.case_id = c.id and r.person_id = c.named_expert_id
       where c.id = new.case_id and r.page_id = new.page_id
    ) then
      new.needs_resolution := array_append(new.needs_resolution, 'late');
    end if;
  end if;
  -- Undoing "Not right" or a set-aside page puts back a check made before the item arose (`facts_guard` allows
  -- no other way out of `rejected`); the fact keeps the item, so it is still not citable.
  if tg_op = 'UPDATE' and old.status <> 'rejected' and new.status in ('verified', 'edited')
     and cardinality(new.needs_resolution) > 0 and (
       new.status is distinct from old.status
       or (session_user = 'app_api' and new.needs_resolution = old.needs_resolution
           -- a check again, or a change of what was checked; not `app.set_fact_availability`
           and (changed or coalesce(current_setting('app.fact_availability_write', true), '') <> new.id::text))
     ) then
    perform app.refuse('a fact that needs resolving cannot be verified');
  end if;
  return new;
end
$$;
create trigger facts_resolution_guard before insert or update on app.facts
  for each row execute function app.facts_resolution_guard();

-- The one order for a job: the revision lock of every live case on its bundle, in id order, before it locks any
-- page, region or fact row. A sibling's job takes the same ones, so the two take turns.
create function app.lock_bundle_revisions() returns void
  language plpgsql
  security definer
  set search_path = ''
as $$
declare
  the_case uuid;
begin
  for the_case in
    select c.id from app.cases c
     where c.bundle_id = (select j.bundle_id from app.cases j where j.id = app.current_job_case_id())
       and c.status <> 'deleted'
     order by c.id
  loop
    perform pg_advisory_xact_lock(hashtextextended('processing_revision:' || the_case::text, 0));
  end loop;
end
$$;
revoke all on function app.lock_bundle_revisions() from public, app_api, app_worker;
grant execute on function app.lock_bundle_revisions() to app_worker;

-- A job's page or fact write takes those locks before it locks any row. Only for a case processed progressively.
create function app.job_revision_lock() returns trigger
  language plpgsql
  set search_path = ''
as $$
begin
  if session_user = 'app_worker' and exists (
    select 1 from app.cases c where c.id = app.current_job_case_id() and c.processing_state is not null
  ) then
    perform app.lock_bundle_revisions();
  end if;
  return null;
end
$$;
create trigger facts_revision_lock before insert or update on app.facts
  for each statement execute function app.job_revision_lock();
create trigger pages_revision_lock before update on app.pages
  for each statement execute function app.job_revision_lock();

-- Processing revisions ---------------------------------------------------------------------------

create table app.processing_revisions (
  case_id uuid not null references app.cases (id) on delete cascade,
  number integer not null check (number > 0),
  hash text not null check (hash ~ '^[0-9a-f]{64}$'),
  created_at timestamptz not null default now(),
  primary key (case_id, number)
);

create function app.processing_revisions_guard() returns trigger
  language plpgsql
  security definer
  set search_path = ''
as $$
begin
  perform pg_advisory_xact_lock(hashtextextended('processing_revision:' || new.case_id::text, 0));
  if new.number is distinct from
     (select coalesce(max(r.number), 0) + 1 from app.processing_revisions r where r.case_id = new.case_id) then
    perform app.refuse('a revision takes the next number');
  end if;
  return new;
end
$$;
create trigger processing_revisions_guard before insert on app.processing_revisions
  for each row execute function app.processing_revisions_guard();

-- A page move, as a revision of every live case on the bundle. A job sees only its own case (RLS), so this runs as
-- the owner, limited to pages of the job's own bundle. The hash is chained: sha256 of the case's previous hash
-- and one `page_id:state` line for each move. The full manifest hash is `record_revision`'s.
create function app.record_page_moves(p_pages uuid[]) returns void
  language plpgsql
  security definer
  set search_path = ''
as $$
declare
  job_bundle uuid := (select c.bundle_id from app.cases c where c.id = app.current_job_case_id());
  moves text;
  the_case uuid;
  last_number integer;
  last_hash text;
begin
  if job_bundle is null or exists (
    select 1 from unnest(p_pages) m(page_id)
     where not exists (select 1 from app.pages p where p.id = m.page_id and p.bundle_id = job_bundle)
  ) then
    perform app.refuse('a job records the moves of its own bundle only');
  end if;
  select string_agg(p.id::text || ':' || p.state, E'\n' order by m.ord) into moves
    from unnest(p_pages) with ordinality m(page_id, ord)
    join app.pages p on p.id = m.page_id;
  if moves is null then
    return;
  end if;
  perform app.lock_bundle_revisions();
  for the_case in
    select c.id from app.cases c where c.bundle_id = job_bundle and c.status <> 'deleted' order by c.id
  loop
    last_number := 0;
    last_hash := '';
    select r.number, r.hash into last_number, last_hash
      from app.processing_revisions r where r.case_id = the_case order by r.number desc limit 1;
    insert into app.processing_revisions (case_id, number, hash)
    values (the_case, coalesce(last_number, 0) + 1,
            encode(sha256(convert_to(coalesce(last_hash, '') || E'\n' || moves, 'UTF8')), 'hex'));
  end loop;
end
$$;
revoke all on function app.record_page_moves(uuid[]) from public, app_api, app_worker;
grant execute on function app.record_page_moves(uuid[]) to app_worker;

-- The same for regions added or superseded: they belong to the bundle, so every case on it reads them. One
-- `r:region_id` line for each, with `:superseded` once it is.
create function app.record_region_changes(p_regions uuid[]) returns void
  language plpgsql
  security definer
  set search_path = ''
as $$
declare
  job_bundle uuid := (select c.bundle_id from app.cases c where c.id = app.current_job_case_id());
  changes text;
  the_case uuid;
  last_number integer;
  last_hash text;
begin
  if job_bundle is null or exists (
    select 1 from unnest(p_regions) m(region_id)
     where not exists (select 1 from app.page_regions r where r.id = m.region_id and r.bundle_id = job_bundle)
  ) then
    perform app.refuse('a job records the regions of its own bundle only');
  end if;
  select string_agg('r:' || r.id::text || case when r.superseded_at is null then '' else ':superseded' end,
                    E'\n' order by m.ord) into changes
    from unnest(p_regions) with ordinality m(region_id, ord)
    join app.page_regions r on r.id = m.region_id;
  if changes is null then
    return;
  end if;
  perform app.lock_bundle_revisions();
  for the_case in
    select c.id from app.cases c where c.bundle_id = job_bundle and c.status <> 'deleted' order by c.id
  loop
    last_number := 0;
    last_hash := '';
    select r.number, r.hash into last_number, last_hash
      from app.processing_revisions r where r.case_id = the_case order by r.number desc limit 1;
    insert into app.processing_revisions (case_id, number, hash)
    values (the_case, coalesce(last_number, 0) + 1,
            encode(sha256(convert_to(coalesce(last_hash, '') || E'\n' || changes, 'UTF8')), 'hex'));
  end loop;
end
$$;
revoke all on function app.record_region_changes(uuid[]) from public, app_api, app_worker;
grant execute on function app.record_region_changes(uuid[]) to app_worker;

-- Lane results: page children, so they belong to the page's bundle (ADR 0034) -------------------------

create function app.page_child_bundle() returns trigger
  language plpgsql
  set search_path = ''
as $$
begin
  new.bundle_id := (select p.bundle_id from app.pages p where p.id = new.page_id);
  return new;
end
$$;

create table app.page_stage_results (
  id uuid primary key default gen_random_uuid(),
  bundle_id uuid not null references app.bundles (id),
  page_id uuid not null references app.pages (id) on delete cascade,
  stage text not null check (stage ~ '^[a-z][a-z0-9_]{0,39}$'),
  stage_version integer not null check (stage_version > 0),
  answer_ids uuid[] not null default '{}',
  created_at timestamptz not null default now(),
  unique (page_id, stage, stage_version)
);
create index page_stage_results_bundle on app.page_stage_results (bundle_id);
create trigger page_stage_results_bundle before insert on app.page_stage_results
  for each row execute function app.page_child_bundle();

create table app.page_regions (
  id uuid primary key default gen_random_uuid(),
  bundle_id uuid not null references app.bundles (id),
  page_id uuid not null references app.pages (id) on delete cascade,
  word_ids text[] not null check (cardinality(word_ids) > 0),
  reason text not null check (reason in
    ('no_fact', 'unreadable', 'struck', 'not_asked', 'conflict', 'unresolved_after_escalation')),
  created_at timestamptz not null default now(),
  superseded_at timestamptz
);
create index page_regions_page on app.page_regions (page_id) where superseded_at is null;
create index page_regions_bundle on app.page_regions (bundle_id);
create trigger page_regions_bundle before insert on app.page_regions
  for each row execute function app.page_child_bundle();

create function app.page_regions_guard() returns trigger
  language plpgsql
  set search_path = ''
as $$
begin
  if tg_op = 'INSERT' then
    if exists (select 1 from unnest(new.word_ids) w where not exists
                 (select 1 from app.ocr_words o where o.page_id = new.page_id and o.word_id = w)) then
      perform app.refuse('a region names words of its own page');
    end if;
  elsif old.superseded_at is not null and new.superseded_at is distinct from old.superseded_at then
    perform app.refuse('a superseded region stays superseded');
  end if;
  return new;
end
$$;
create trigger page_regions_guard before insert or update on app.page_regions
  for each row execute function app.page_regions_guard();

-- Possible duplicates ------------------------------------------------------------------------------

create table app.fact_possible_duplicates (
  case_id uuid not null references app.cases (id) on delete cascade,
  fact_id uuid not null references app.facts (id) on delete cascade,
  other_fact_id uuid not null references app.facts (id) on delete cascade,
  created_at timestamptz not null default now(),
  resolved_at timestamptz,
  primary key (fact_id, other_fact_id),
  check (fact_id <> other_fact_id)
);
create index fact_possible_duplicates_case on app.fact_possible_duplicates (case_id);
create index fact_possible_duplicates_other on app.fact_possible_duplicates (other_fact_id);

create function app.fact_possible_duplicates_guard() returns trigger
  language plpgsql
  set search_path = ''
as $$
begin
  if (select count(*) from app.facts f
       where f.id in (new.fact_id, new.other_fact_id) and f.case_id = new.case_id) <> 2 then
    perform app.refuse('a pair joins two facts of one case');
  end if;
  return new;
end
$$;
create trigger fact_possible_duplicates_guard before insert on app.fact_possible_duplicates
  for each row execute function app.fact_possible_duplicates_guard();

-- Access -------------------------------------------------------------------------------------------

alter table app.processing_revisions enable row level security;
alter table app.page_stage_results enable row level security;
alter table app.page_regions enable row level security;
alter table app.fact_possible_duplicates enable row level security;
revoke all on app.processing_revisions, app.page_stage_results, app.page_regions, app.fact_possible_duplicates
  from public, app_api, app_worker;

grant select, insert on app.processing_revisions to app_api, app_worker;
grant select on app.page_stage_results, app.page_regions, app.fact_possible_duplicates to app_api, app_worker;
grant insert on app.page_stage_results, app.page_regions, app.fact_possible_duplicates to app_worker;
grant update (superseded_at) on app.page_regions to app_worker;
grant update (resolved_at) on app.fact_possible_duplicates to app_api;

create policy processing_revisions_view on app.processing_revisions for select to app_api
  using (app.can_access_case(case_id, 'case.view_content'));
create policy processing_revisions_add on app.processing_revisions for insert to app_api
  with check (app.can_access_case(case_id, 'fact.verify'));
create policy processing_revisions_job on app.processing_revisions to app_worker
  using (case_id = app.current_job_case_id()) with check (case_id = app.current_job_case_id());

create policy page_stage_results_view on app.page_stage_results for select to app_api
  using (app.can_access_bundle(bundle_id, 'case.view_content'));
create policy page_stage_results_job on app.page_stage_results to app_worker
  using (bundle_id = (select c.bundle_id from app.cases c where c.id = app.current_job_case_id()))
  with check (bundle_id = (select c.bundle_id from app.cases c where c.id = app.current_job_case_id()));

create policy page_regions_view on app.page_regions for select to app_api
  using (app.can_access_bundle(bundle_id, 'case.view_content'));
create policy page_regions_job on app.page_regions to app_worker
  using (bundle_id = (select c.bundle_id from app.cases c where c.id = app.current_job_case_id()))
  with check (bundle_id = (select c.bundle_id from app.cases c where c.id = app.current_job_case_id()));

create policy fact_possible_duplicates_view on app.fact_possible_duplicates for select to app_api
  using (app.can_access_case(case_id, 'case.view_content'));
create policy fact_possible_duplicates_change on app.fact_possible_duplicates for update to app_api
  using (app.can_access_case(case_id, 'fact.verify')) with check (app.can_access_case(case_id, 'fact.verify'));
create policy fact_possible_duplicates_job on app.fact_possible_duplicates to app_worker
  using (case_id = app.current_job_case_id()) with check (case_id = app.current_job_case_id());

select app.use_accessible_id_sets();

reset lock_timeout;
reset role;
