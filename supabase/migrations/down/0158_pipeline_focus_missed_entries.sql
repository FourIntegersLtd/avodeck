-- Back to before 0158: how many entries a search could not look at is kept, which ones is not.
set role app_migrator;
alter table app.focus_route_runs drop column if exists missed_entry_ids;
reset role;
