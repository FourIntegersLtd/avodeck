-- 0166 down: the guard and its function go.

set role app_migrator;

drop trigger if exists page_analysis_confirm_guard on app.page_analysis;
drop function if exists app.page_analysis_confirm_guard();

reset role;
