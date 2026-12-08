-- 0080 foundation: the three flags that carry the focused-review work (decision 0039), seeded off.
-- `verify_at_cite`, `focus_filter` and `focus_ai_terms`. Staff turn them on per person, organisation or cell; an
-- absent row also reads as off. Safe to run again.

set role app_migrator;

insert into app.feature_flags (key, scope, scope_id, enabled)
select k, 'global', null, false from unnest(array['verify_at_cite', 'focus_filter', 'focus_ai_terms']) as k
on conflict do nothing;

reset role;
