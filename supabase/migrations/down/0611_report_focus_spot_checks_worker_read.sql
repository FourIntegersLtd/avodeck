set role app_migrator;

drop policy if exists focus_spot_checks_job on app.focus_spot_checks;
revoke select on app.focus_spot_checks from app_worker;

reset role;
