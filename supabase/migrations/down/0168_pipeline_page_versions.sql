-- 0168 down: the page versions go. Run after 0170 and 0169 down.

set role app_migrator;

drop table if exists app.page_text_versions;
drop table if exists app.page_source_versions;
drop function if exists app.backfill_page_source_versions();
drop function if exists app.page_in_case();

reset role;
