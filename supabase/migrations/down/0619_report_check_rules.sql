set role app_migrator;

alter table app.final_check_runs drop column if exists rules_sha;

reset role;
