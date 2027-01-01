set role app_migrator;
-- Give up soon rather than queue every later write behind a table lock; then run it again.
set lock_timeout = '3s';
drop index if exists app.pages_document_source_page;
alter table app.documents drop column if exists one_pass;
alter table app.stage_timings drop column if exists first_page_ms, drop column if exists last_page_ms;
alter table app.document_scans
  drop column if exists sha256, drop column if exists size_bytes, drop column if exists first_page_no;
reset lock_timeout;
reset role;
