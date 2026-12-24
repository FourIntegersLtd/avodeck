-- 0619 report (slice F): `rules_sha` is a hash (never the words) of the required contents and page limits a final check
-- ran with, so a check made before the pack asked for more is out of date until it is run again. Null (runs made before
-- this) counts as older. A run of a locked version is never compared.
set role app_migrator;

alter table app.final_check_runs add column rules_sha text;

reset role;
