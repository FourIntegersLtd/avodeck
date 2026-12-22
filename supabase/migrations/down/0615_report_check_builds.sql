set role app_migrator;

alter table app.report_settings drop column if exists build_for_job;

reset role;
