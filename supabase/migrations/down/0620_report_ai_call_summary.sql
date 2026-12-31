set role app_migrator;

drop function if exists app.report_ai_call_summary(uuid);

reset role;
