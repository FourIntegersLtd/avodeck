-- 0238 reader: the rest of the written text that can rest on a fact (decision 0042): report sections (06xx),
-- written answers and changes to a served report (07xx). Same function as 0237 with three more places looked in;
-- plpgsql for the same reason, as those tables are made by later migrations.

set role app_migrator;

create or replace function app.fact_relied_on(fact uuid) returns boolean
  language plpgsql
  stable
  security definer
  set search_path = ''
as $$
declare
  ref constant jsonb := jsonb_build_array(jsonb_build_object('fact_id', fact::text));
begin
  return exists (
    select 1 from app.facts f
    where f.id = fact and app.can_access_case(f.case_id, 'fact.verify') and (
      exists (select 1 from app.opinions o where o.case_id = f.case_id and o.citation_refs @> ref)
      or exists (select 1 from app.report_section_texts s where s.case_id = f.case_id and s.citation_refs @> ref)
      or exists (select 1 from app.written_questions w where w.case_id = f.case_id and w.citation_refs @> ref)
      or exists (select 1 from app.report_changes r where r.case_id = f.case_id and r.citation_refs @> ref)
      or exists (select 1 from app.citations c where c.fact_id = f.id)
      or exists (select 1 from app.points p where p.fact_id = f.id and p.status in ('accepted', 'stale'))
      or exists (select 1 from app.fact_flags g where g.fact_id = f.id and g.flagged_for = 'points'))
  );
end
$$;

reset role;
