-- Down for 0392 setup: remove the function that says whether letters still await their issues.
set role app_migrator;

drop function if exists app.setup_issues_awaited(uuid);

reset role;
