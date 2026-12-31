set role app_migrator;

drop function if exists app.report_opened_page_ids(uuid, uuid);

reset role;
