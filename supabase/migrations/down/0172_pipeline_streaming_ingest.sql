set role app_migrator;
alter table app.stage_timings drop column if exists first_page_ms, drop column if exists last_page_ms;
alter table app.document_scans
  drop column if exists sha256, drop column if exists size_bytes, drop column if exists first_page_no;
reset role;
