set role app_migrator;

drop function if exists app.clip_rows(uuid, uuid[]);

create or replace function app.report_section_versions_keep() returns trigger
  language plpgsql
  security definer
  set search_path = ''
as $$
begin
  insert into app.report_section_versions (section_text_id, version_no, body, citation_refs, recorded_by)
    values (new.id, new.version, new.body, new.citation_refs, new.updated_by);
  return new;
end
$$;

alter table app.report_builds drop column if exists clips;
alter table app.report_section_versions drop column if exists clip_refs;
alter table app.report_section_texts drop column if exists clip_refs;

reset role;
