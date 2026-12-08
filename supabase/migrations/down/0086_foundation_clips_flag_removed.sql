-- Back to before 0086: the global `clips` row exists again, off (as 0085 seeded it).
set role app_migrator;
insert into app.feature_flags (key, scope, scope_id, enabled)
values ('clips', 'global', null, false)
on conflict do nothing;
reset role;
