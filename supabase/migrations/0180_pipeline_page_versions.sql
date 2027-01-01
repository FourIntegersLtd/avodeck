-- 0180 pipeline: the two version histories of a page (focused review, ninth review 1.1 to 1.4 and 4.1).
--
-- * `page_source_versions`: the picture the expert sees. `page_text_versions`: the words the AI reads. A new picture
--   needs a new expert read; new words on the same picture do not. Only `superseded_at` is ever changed.
-- * `words_fingerprint` (HMAC under a key from the case data key) and `picture_sha256` are patient-class data:
--   never in a log (rule 6).
-- * `app.pages` has no `case_id` (a page belongs to a bundle, ADR 0034), so the page-and-case pair is held by a
--   trigger, not a composite foreign key: the page must be in the case's bundle.
-- * Backfill: one legacy source version per existing page, dated now. Fingerprints need the case key, which SQL
--   cannot open, so the text versions are written by the reconciliation job (0182).
-- * The purge order is spliced in by a later 9000-range migration (P1c).

set role app_migrator;
set lock_timeout = '3s';

create table app.page_source_versions (
  id uuid primary key default gen_random_uuid(),
  case_id uuid not null,
  page_id uuid not null references app.pages (id) on delete restrict,
  picture_sha256 bytea check (octet_length(picture_sha256) = 32),
  rotation smallint not null default 0,
  straightened boolean not null default false,
  source_event text not null check (length(source_event) <= 100),
  legacy boolean not null default false,
  from_at timestamptz not null default now(),
  superseded_at timestamptz,
  created_at timestamptz not null default now(),
  unique (id, page_id, case_id),
  unique (page_id, source_event),
  foreign key (case_id) references app.cases (id) on delete restrict
);
create unique index page_source_versions_current on app.page_source_versions (page_id) where superseded_at is null;
create index page_source_versions_case on app.page_source_versions (case_id);

create table app.page_text_versions (
  id uuid primary key default gen_random_uuid(),
  case_id uuid not null,
  page_id uuid not null references app.pages (id) on delete restrict,
  source_version_id uuid not null,
  words_fingerprint bytea not null check (octet_length(words_fingerprint) = 32),
  word_count integer not null check (word_count >= 0),
  source_event text not null check (length(source_event) <= 100),
  from_at timestamptz not null default now(),
  superseded_at timestamptz,
  created_at timestamptz not null default now(),
  unique (id, page_id, case_id),
  unique (page_id, source_event),
  foreign key (case_id) references app.cases (id) on delete restrict,
  foreign key (source_version_id, page_id, case_id)
    references app.page_source_versions (id, page_id, case_id) on delete restrict
);
create unique index page_text_versions_current on app.page_text_versions (page_id) where superseded_at is null;
create index page_text_versions_case on app.page_text_versions (case_id);

-- The page is in the case's bundle; anything else is refused as a broken reference.
create function app.page_in_case() returns trigger
  language plpgsql
  security definer
  set search_path = ''
as $$
begin
  if not exists (
    select 1 from app.pages p join app.cases c on c.bundle_id = p.bundle_id
     where p.id = new.page_id and c.id = new.case_id
  ) then
    raise exception 'the page is not a page of the case' using errcode = '23503';
  end if;
  return new;
end
$$;
revoke execute on function app.page_in_case() from public;

create trigger page_source_versions_in_case before insert on app.page_source_versions
  for each row execute function app.page_in_case();
create trigger page_text_versions_in_case before insert on app.page_text_versions
  for each row execute function app.page_in_case();

alter table app.page_source_versions enable row level security;
alter table app.page_text_versions enable row level security;
revoke all on app.page_source_versions, app.page_text_versions from app_api, app_worker;
grant select on app.page_source_versions, app.page_text_versions to app_api, app_worker;
grant insert, update (superseded_at) on app.page_source_versions, app.page_text_versions to app_worker;

create policy page_source_versions_view on app.page_source_versions for select to app_api
  using (case_id in (select app.accessible_case_ids('case.view_content')));
create policy page_source_versions_job on app.page_source_versions to app_worker
  using (case_id = app.current_job_case_id()) with check (case_id = app.current_job_case_id());
create policy page_text_versions_view on app.page_text_versions for select to app_api
  using (case_id in (select app.accessible_case_ids('case.view_content')));
create policy page_text_versions_job on app.page_text_versions to app_worker
  using (case_id = app.current_job_case_id()) with check (case_id = app.current_job_case_id());

-- Backfill (4.1). A page of a bundle shared by several cases goes to the case that stored its picture, else the
-- oldest. Safe to run again.
create function app.backfill_page_source_versions() returns integer
  language plpgsql
  security definer
  set search_path = ''
as $$
declare
  v_count integer;
begin
  insert into app.page_source_versions (case_id, page_id, rotation, straightened, source_event, legacy)
  select c.id, p.id, p.rotation, p.straightened, 'backfill:0180', true
    from app.pages p
    join lateral (
      select k.id from app.cases k
       where k.bundle_id = p.bundle_id and k.status <> 'deleted'
       order by (k.id::text is not distinct from split_part(p.image_path, '/', 2)) desc, k.created_at, k.id
       limit 1
    ) c on true
   where not exists (select 1 from app.page_source_versions v where v.page_id = p.id)
  on conflict do nothing;
  get diagnostics v_count = row_count;
  return v_count;
end
$$;
revoke execute on function app.backfill_page_source_versions() from public, app_api, app_worker;

select app.backfill_page_source_versions();

reset lock_timeout;
reset role;
