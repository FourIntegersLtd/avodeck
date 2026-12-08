-- 0614 report: clips as figures in the report (decision 0040, behind the flag `clips`).
--
-- * `report_section_texts.clip_refs` and `report_section_versions.clip_refs`: the clips placed in a section, beside
--   `citation_refs` (`[{clip_id, caption?}]`; the n-th ref is the marker `[[clip:n]]`). The history keeps what was
--   placed with each saved text.
-- * `report_builds.clips`: the figures a draft printed (`figures`: number, clip id, picture hash, page, region, where
--   it sits; `unresolved`: markers that printed `[?]`, as section keys and numbers only). Signing and the final check
--   use this, so they judge what was printed. It is never given a caption or any text of the report. Rows of a locked
--   version are already refused by `report_builds_locked` (0610).
-- * `app.clip_rows(case, ids)`: the worker has no grant on `app.clips` (a clip never reaches an AI task), so the report
--   build reads the clips it prints through this function. It answers for the job's own case (the worker role with
--   `app.job_case_id` set to that case, as `app.case_expert_flag` does) or for a person who may view the case's content
--   (the API role). Removed clips are included: a figure keeps its picture. It returns the clip's page number in the
--   bundle, region, the stored picture's path and hash and size; never the label.

set role app_migrator;

alter table app.report_section_texts
  add column clip_refs jsonb not null default '[]' check (jsonb_typeof(clip_refs) = 'array');
alter table app.report_section_versions
  add column clip_refs jsonb not null default '[]' check (jsonb_typeof(clip_refs) = 'array');
alter table app.report_builds
  add column clips jsonb not null default '{"figures": [], "unresolved": []}' check (jsonb_typeof(clips) = 'object');

create or replace function app.report_section_versions_keep() returns trigger
  language plpgsql
  security definer
  set search_path = ''
as $$
begin
  insert into app.report_section_versions (section_text_id, version_no, body, citation_refs, clip_refs, recorded_by)
    values (new.id, new.version, new.body, new.citation_refs, new.clip_refs, new.updated_by);
  return new;
end
$$;

create function app.clip_rows(p_case_id uuid, p_ids uuid[])
  returns table (
    id uuid, page_id uuid, page_no integer, region real[], image_path text, sha256 text,
    width_px integer, height_px integer, removed boolean
  )
  language sql stable
  security definer
  set search_path = ''
as $$
  select c.id, c.page_id, p.bundle_page_no, c.region, c.image_path, c.sha256, c.width_px, c.height_px,
         c.removed_at is not null
  from app.clips c join app.pages p on p.id = c.page_id
  where c.case_id = p_case_id and c.id = any (p_ids)
    and (coalesce(session_user = 'app_worker' and app.current_job_case_id() = p_case_id, false)
         or app.can_access_case(p_case_id, 'case.view_content'))
$$;

revoke all on function app.clip_rows(uuid, uuid[]) from public;
grant execute on function app.clip_rows(uuid, uuid[]) to app_api, app_worker;

reset role;
