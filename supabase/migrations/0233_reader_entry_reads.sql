-- 0233 reader: reading an entry from the groups (decision 0039, flag `focus_filter`).
--
-- * `page_reads.via` may also be `entry`: the page was read from a group of entries after the expert opened it. The
--   hash already covers any `via` other than `page` (0215), so the hash of every earlier read is unchanged and the
--   report slice, which reads this log, sees the way each page was read.
-- * `page_pictures_served`: which person was sent which page's picture at full size (the first time). Reading an entry
--   needs it: the server will not log "read" for a page whose picture this person was never sent. One row for each
--   person and page, never changed. It holds ids and a time only (rule 6). Like `page_turns` (0213) it has no `case_id`: row-level security finds the bundle through `pages`, and the rows go with their page when a case is deleted.

set role app_migrator;

alter table app.page_reads drop constraint page_reads_via_check;
alter table app.page_reads add constraint page_reads_via_check check (via in ('page', 'transcript', 'entry'));

create table app.page_pictures_served (
  page_id uuid not null references app.pages (id) on delete cascade,
  person_id uuid not null references app.people (id),
  created_at timestamptz not null default now(),
  primary key (page_id, person_id)
);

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

reset role;
