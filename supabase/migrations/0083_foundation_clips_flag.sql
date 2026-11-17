-- 0083 foundation: the `clips` flag (decision 0040), seeded off. Staff turn it on per person, organisation or cell;
-- an absent row also reads as off. Safe to run again.

set role app_migrator;

insert into app.feature_flags (key, scope, scope_id, enabled)
values ('clips', 'global', null, false)
on conflict do nothing;

reset role;
