-- 0250 down: the served note is one row for each person and page again, and reads name no version. It stops when a read
-- names one: the read log is append-only and hash-chained, so its column cannot be taken away.
set role app_migrator;

do $$
begin
  if exists (select 1 from app.page_reads where source_version_id is not null) then
    raise exception '0250 cannot be undone: reads name a page version';
  end if;
end
$$;

drop function if exists app.page_source_version_for(uuid, uuid, uuid);

alter table app.page_pictures_served rename to page_pictures_served_0250;
alter table app.page_pictures_served_0250 rename constraint page_pictures_served_pkey to page_pictures_served_0250_pkey;
create table app.page_pictures_served (
  page_id uuid not null references app.pages (id) on delete cascade,
  person_id uuid not null references app.people (id),
  created_at timestamptz not null default now(),
  primary key (page_id, person_id)
);
insert into app.page_pictures_served (page_id, person_id, created_at)
select page_id, person_id, min(first_served_at) from app.page_pictures_served_0250 group by page_id, person_id;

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
  if exists (select 1 from pg_catalog.pg_policies where schemaname = 'app' and tablename = 'page_pictures_served_0250'
             and policyname = 'page_pictures_served_job') then
    grant select on app.page_pictures_served to app_worker;
    create policy page_pictures_served_job on app.page_pictures_served for select to app_worker
      using (exists (
        select 1 from app.pages p join app.cases c on c.bundle_id = p.bundle_id
        where p.id = page_id and c.id = app.current_job_case_id()));
  end if;
end
$$;

drop table app.page_pictures_served_0250;

create or replace function app.page_reads_hash(r app.page_reads) returns text
  language sql immutable
  set search_path = ''
as $$
  select encode(sha256(convert_to(concat_ws(chr(31),
    r.id::text, r.case_id::text, r.page_id::text, r.person_id::text, r.seq::text,
    ((extract(epoch from r.at) * 1000000)::bigint)::text, r.dwell_seconds::text,
    r.counts_for_citing::text, r.prev_hash,
    case when r.via = 'page' then null else r.via end), 'UTF8')), 'hex')
$$;
alter table app.page_reads drop constraint page_reads_source_version_fkey;
alter table app.page_reads drop column source_version_id;
alter table app.page_source_versions drop constraint page_source_versions_id_page;

reset role;
