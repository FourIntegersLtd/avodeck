-- 0172 pipeline: what the one pass from scan to page files keeps (P2a, ADR 0050 section 1). Digests, sizes,
-- page numbers and milliseconds only, never text (rule 6).

set role app_migrator;
-- Give up soon rather than queue every later write behind a table lock; then run it again.
set lock_timeout = '3s';

-- What the scanner was sent, so a later read can be refused if it differs; and the document's first page number,
-- fixed before any of its pages is drawn, so a job that stops part-way carries on with the same numbers.
alter table app.document_scans
  add column sha256 text,
  add column size_bytes bigint,
  add column first_page_no int,
  add constraint document_scans_size_check check (size_bytes >= 0) not valid,
  add constraint document_scans_first_page_check check (first_page_no > 0) not valid;

alter table app.stage_timings
  add column first_page_ms int,
  add column last_page_ms int,
  add constraint stage_timings_page_times_check check (first_page_ms >= 0 and last_page_ms >= first_page_ms) not valid;

-- A records file the one pass was left to scan and cut: it finishes that way even if the flag is turned off.
alter table app.documents add column one_pass boolean not null default false;

-- One row for each page of a file, whichever run or path writes it.
create unique index if not exists pages_document_source_page on app.pages (document_id, source_page_index)
  where source_page_index is not null;  -- partial, so the planner keeps pages_bundle_document_idx for reads

-- A records file the one pass was left to scan and cut: it finishes that way even if the flag is turned off.
alter table app.documents add column one_pass boolean not null default false;

-- One row for each page of a file, whichever run or path writes it.
create unique index if not exists pages_document_source_page on app.pages (document_id, source_page_index)
  where source_page_index is not null;  -- partial, so the planner keeps pages_bundle_document_idx for reads

reset lock_timeout;
reset role;
