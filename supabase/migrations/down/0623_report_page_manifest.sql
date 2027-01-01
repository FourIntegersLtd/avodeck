-- Down 0623.

set role app_migrator;

drop table app.report_page_manifests;
alter table app.final_check_runs
  drop column processing_revision,
  drop column manifest_hash;

reset role;
