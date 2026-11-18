-- Down for 0087 foundation: remove the focused-review choice (the case table, the account default, the read function)
-- and take the table out of the purge order.
set role app_migrator;

do $do$
declare
  kept text[];
begin
  select coalesce(array_agg(t order by n), '{}') into kept
    from unnest(app.case_purge_order()) with ordinality as u (t, n)
    where t <> all (array['focus_case_choices']);
  execute format(
    'create or replace function app.case_purge_order() returns text[] language sql immutable parallel safe'
    ' set search_path = '''' as $f$ select %L::text[] $f$',
    kept
  );
end
$do$;

drop function if exists app.case_expert_focus_default(uuid);
drop table if exists app.focus_case_choices;
drop function if exists app.focus_case_choices_touch();
alter table app.people drop column if exists focus_review_default;

reset role;
