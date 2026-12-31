set role app_migrator;

alter table app.report_builds drop column if exists front_matter_sha;

reset role;
