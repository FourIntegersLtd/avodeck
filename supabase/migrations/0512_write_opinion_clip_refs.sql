-- 0512 write (slice E): clips placed between the paragraphs of an opinion (decision 0040, flag `clips`).
-- `clip_refs` is the list of clips the text places with `[[clip:n]]` markers, in the order the markers appear:
-- {clip_id, caption?} for each, as the citations are kept next to `[[cite:n]]`. A clip is a picture the expert saved
-- from a page (app.clips, slice B), not a fact, so it has no quote. The text and the refs are checked together by
-- the API on every save (clip_problems, known_clips); the database keeps what was saved.
-- Every saved version keeps the refs it was saved with, so a restore brings them back; opinion_versions stays
-- append-only (0508) and the trigger below is the only thing that writes it.

set role app_migrator;

alter table app.opinions add column clip_refs jsonb not null default '[]'::jsonb;
alter table app.opinion_versions add column clip_refs jsonb not null default '[]'::jsonb;

create or replace function app.opinions_history() returns trigger
  language plpgsql
  security definer
  set search_path = ''
as $$
begin
  insert into app.opinion_versions
    (case_id, opinion_id, version_no, body, citation_refs, view, provisional, restored_from, saved_by, test_text,
     clip_refs)
  values
    (new.case_id, new.id, new.version, new.body, new.citation_refs, new.view, new.provisional, new.restored_from,
     new.updated_by, new.test_text, new.clip_refs);
  return null;
end
$$;
revoke all on function app.opinions_history() from public;

reset role;
