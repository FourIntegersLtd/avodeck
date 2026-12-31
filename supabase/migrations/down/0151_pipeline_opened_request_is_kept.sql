-- 0151 down: the opened, unconfirmed email is forgotten again.

set role app_migrator;

alter table app.case_processing drop column request_draft;

reset role;
