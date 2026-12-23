-- 0238 down: back to the 0237 function.

set role app_migrator;

create or replace function app.fact_relied_on(fact uuid) returns boolean
  language plpgsql
  stable
  security definer
  set search_path = ''
as $$
begin
  return exists (
    select 1 from app.facts f
    where f.id = fact and app.can_access_case(f.case_id, 'fact.verify') and (
      exists (select 1 from app.opinions o where o.case_id = f.case_id
              and o.citation_refs @> jsonb_build_array(jsonb_build_object('fact_id', f.id::text)))
      or exists (select 1 from app.citations c where c.fact_id = f.id)
      or exists (select 1 from app.points p where p.fact_id = f.id and p.status in ('accepted', 'stale'))
      or exists (select 1 from app.fact_flags g where g.fact_id = f.id and g.flagged_for = 'points'))
  );
end
$$;

reset role;
