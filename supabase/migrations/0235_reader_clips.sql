-- 0235 reader: clips (`clips`, decision 0040, behind the flag `clips`).
--
-- A clip is a picture of part of one page, chosen by the named expert or their assistant while reading, kept so it
-- can be placed in the report later. It belongs to the case, not to a person (`created_by` is recorded), so
-- everyone who may see the case's pages may list and open it (`case.view_content`) and everyone who may read pages
-- (`page.read`) may make, rename or remove one.
--
-- * `region` is x0, y0, x1, y1 as fractions 0..1 of the page as it was shown when the clip was made, after the
--   viewer's turn (`rotation` records that turn, clockwise degrees). Each side is at least 2% of the page.
-- * The picture is made by the server from the stored page and sealed under `image_path`
--   (cases/<case>/clips/<clip>.jpg); `sha256` is the hash of the plain JPEG. Region, picture, hash and page never
--   change after saving (trigger); only `label` (sealed with the case key, never logged) and `removed_at` do.
-- * Removing a clip only sets `removed_at`: a figure already placed in a report still needs its picture.
-- * No delete grant and no worker grant: a clip never reaches an AI task, and the rows go with their case
--   (`app.purge_case`, order spliced in by 9015; the stored pictures sit under the case's prefix, which closing
--   a case deletes whole).

set role app_migrator;

create table app.clips (
  id uuid primary key default gen_random_uuid(),
  case_id uuid not null references app.cases (id) on delete cascade,
  page_id uuid not null references app.pages (id) on delete cascade,
  region real[] not null,
  rotation smallint not null default 0 check (rotation in (0, 90, 180, 270)),
  label bytea,
  image_path text not null,
  sha256 text not null check (sha256 ~ '^[0-9a-f]{64}$'),
  width_px integer not null check (width_px > 0),
  height_px integer not null check (height_px > 0),
  created_by uuid not null,
  created_at timestamptz not null default now(),
  removed_at timestamptz,
  check (
    array_length(region, 1) = 4
    and region[1] >= 0 and region[1] < region[3] and region[3] <= 1
    and region[2] >= 0 and region[2] < region[4] and region[4] <= 1
    and region[3] - region[1] >= 0.02 - 0.00001 and region[4] - region[2] >= 0.02 - 0.00001  -- single precision
  )
);
-- No foreign key on created_by: the clip outlives the person's account (as audit rows do).

create index clips_case on app.clips (case_id, created_at desc);
create index clips_page on app.clips (page_id);

create function app.clips_guard() returns trigger
  language plpgsql
  security definer
  set search_path = ''
as $$
begin
  if tg_op = 'INSERT' then
    if not exists (
      select 1 from app.pages p join app.cases c on c.bundle_id = p.bundle_id
       where p.id = new.page_id and c.id = new.case_id
    ) then
      raise exception 'page belongs to another case' using errcode = 'check_violation';
    end if;
    return new;
  end if;
  if new.id <> old.id or new.case_id <> old.case_id or new.page_id <> old.page_id
     or new.region is distinct from old.region or new.rotation <> old.rotation
     or new.image_path <> old.image_path or new.sha256 <> old.sha256
     or new.width_px <> old.width_px or new.height_px <> old.height_px
     or new.created_by <> old.created_by or new.created_at <> old.created_at then
    raise exception 'a clip keeps its page, region and picture' using errcode = 'check_violation';
  end if;
  return new;
end
$$;
create trigger clips_guard before insert or update on app.clips
  for each row execute function app.clips_guard();

alter table app.clips enable row level security;
revoke all on app.clips from app_api, app_worker;  -- the schema's default grants, narrowed below
grant select, insert on app.clips to app_api;
grant update (label, removed_at) on app.clips to app_api;

create policy clips_view on app.clips for select to app_api
  using (app.can_access_case(case_id, 'case.view_content'));
create policy clips_add on app.clips for insert to app_api
  with check (created_by = app.current_person_id() and app.can_access_case(case_id, 'page.read'));
create policy clips_change on app.clips for update to app_api
  using (app.can_access_case(case_id, 'page.read'))
  with check (app.can_access_case(case_id, 'page.read'));

select app.use_accessible_id_sets();

reset role;
