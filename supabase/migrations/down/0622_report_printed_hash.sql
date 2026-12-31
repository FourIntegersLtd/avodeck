set role app_migrator;

alter table app.report_builds drop column if exists printed_sha;

reset role;
