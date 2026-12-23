-- 0091 foundation: one flag for each new search of focused review (decision 0048), seeded off.
-- `focus_codes`, `focus_meaning`, `focus_rules` and `focus_ai_read` each work only beneath `focus_filter`: while that
-- one is off they change nothing. Staff turn them on per person, organisation or cell; an absent row also reads as
-- off. Safe to run again.

set role app_migrator;

insert into app.feature_flags (key, scope, scope_id, enabled)
select k, 'global', null, false
from unnest(array['focus_codes', 'focus_meaning', 'focus_rules', 'focus_ai_read']) as k
on conflict do nothing;

reset role;
