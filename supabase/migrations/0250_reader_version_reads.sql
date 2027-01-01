-- 0250 reader: a read says which picture was read, and a picture is sent only with a receipt (focused review,
-- ninth review 3.1 and 3.2).
--
-- * `page_reads.source_version_id`: the page's source version the person was sent. Null on reads written before, and on
--   a read of a page whose current picture this person was never sent (the transcript). The hash covers it only when it
--   is set, so every earlier row hashes as it did. Its key is (version, page), not (version, page, case): cases that
--   share a bundle share its pages, and a page's versions are held by one of them (0180).
-- * `page_pictures_served` is rebuilt as the receipt: one row for each person and version of a page. `case_id` is the
--   case that holds the version. Only the API writes it, and nobody changes it. It goes with its page or version
--   (cascade); 9032 puts it in the purge order, so a deleted case's receipts are counted like its other rows.
-- * `app.page_source_version_for(case, page, version)`: the page's version (the current one when `version` is null)
--   for a person who may read the case's content, also when another case on the bundle holds the versions.
-- * Earlier receipts named no version. One is carried to the page's backfilled version only when the picture sent must
--   have been that one: the version is still the backfilled one, the page was never turned or straightened and was
--   never replaced. The rest are dropped: the picture is sent, and noted, again at the next opening.

set role app_migrator;
set lock_timeout = '3s';

alter table app.page_source_versions add constraint page_source_versions_id_page unique (id, page_id);

alter table app.page_reads add column source_version_id uuid;
alter table app.page_reads add constraint page_reads_source_version_fkey
  foreign key (source_version_id, page_id) references app.page_source_versions (id, page_id) on delete restrict;

create or replace function app.page_reads_hash(r app.page_reads) returns text
  language sql immutable
  set search_path = ''
as $$
  select encode(sha256(convert_to(concat_ws(chr(31),
    r.id::text, r.case_id::text, r.page_id::text, r.person_id::text, r.seq::text,
    ((extract(epoch from r.at) * 1000000)::bigint)::text, r.dwell_seconds::text,
    r.counts_for_citing::text, r.prev_hash,
    case when r.via = 'page' then null else r.via end,
    r.source_version_id::text), 'UTF8')), 'hex')
$$;

alter table app.page_pictures_served rename to page_pictures_served_0233;
alter table app.page_pictures_served_0233 rename constraint page_pictures_served_pkey to page_pictures_served_0233_pkey;

create table app.page_pictures_served (
  page_id uuid not null references app.pages (id) on delete cascade,
  case_id uuid not null,
  person_id uuid not null references app.people (id),
  source_version_id uuid not null,
  first_served_at timestamptz not null default now(),
  created_at timestamptz not null default now(),
  primary key (page_id, person_id, source_version_id),
  foreign key (source_version_id, page_id, case_id)
    references app.page_source_versions (id, page_id, case_id) on delete cascade
);

insert into app.page_pictures_served (page_id, case_id, person_id, source_version_id, first_served_at, created_at)
select o.page_id, v.case_id, o.person_id, v.id, o.created_at, o.created_at
  from app.page_pictures_served_0233 o
  join app.pages p on p.id = o.page_id
  join app.page_source_versions v on v.page_id = o.page_id and v.superseded_at is null and v.legacy
 where p.rotation = 0 and not p.straightened
   and not exists (select 1 from app.page_replacements r where r.page_id = o.page_id);

alter table app.page_pictures_served enable row level security;
revoke all on app.page_pictures_served from app_api, app_worker;
grant select, insert on app.page_pictures_served to app_api;

create policy page_pictures_served_own on app.page_pictures_served for select to app_api
  using (person_id = app.current_person_id()
    and exists (select 1 from app.pages p
                where p.id = page_id and app.can_access_bundle(p.bundle_id, 'case.view_content')));
create policy page_pictures_served_add on app.page_pictures_served for insert to app_api
  with check (person_id = app.current_person_id()
    and exists (select 1 from app.pages p
                where p.id = page_id and app.can_access_bundle(p.bundle_id, 'case.view_content')));

-- The worker's read of it is 0612's, which runs after this file on a new database and before it on one already
-- running: carried over only when it is there.
do $$
begin
  if exists (select 1 from pg_catalog.pg_policies where schemaname = 'app' and tablename = 'page_pictures_served_0233'
             and policyname = 'page_pictures_served_job') then
    grant select on app.page_pictures_served to app_worker;
    create policy page_pictures_served_job on app.page_pictures_served for select to app_worker
      using (exists (
        select 1 from app.pages p join app.cases c on c.bundle_id = p.bundle_id
        where p.id = page_id and c.id = app.current_job_case_id()));
  end if;
end
$$;

drop table app.page_pictures_served_0233;

create function app.page_source_version_for(p_case_id uuid, p_page_id uuid, p_version_id uuid)
  returns table (id uuid, case_id uuid, is_current boolean, legacy boolean)
  language sql stable
  security definer
  set search_path = ''
as $$
  select v.id, v.case_id, v.superseded_at is null, v.legacy
    from app.page_source_versions v
    join app.pages p on p.id = v.page_id
    join app.cases c on c.bundle_id = p.bundle_id and c.id = p_case_id
   where v.page_id = p_page_id
     and case when p_version_id is null then v.superseded_at is null else v.id = p_version_id end
     and app.can_access_case(p_case_id, 'case.view_content')
$$;
revoke all on function app.page_source_version_for(uuid, uuid, uuid) from public, anon, authenticated, app_worker;
grant execute on function app.page_source_version_for(uuid, uuid, uuid) to app_api;

reset lock_timeout;
reset role;
