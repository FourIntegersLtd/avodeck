-- P2e: one claim on a page's extraction, so two workers cannot both send it to a model. A claim a dead worker
-- left behind lapses (repo.claim_pages). Ids and times only (rule 6).
set role app_migrator;
set lock_timeout = '3s';

alter table app.pages
  add column extract_job uuid,
  add column extract_claimed_at timestamptz;

-- The latest date printed anywhere in the bundle, worked out once the whole of it has been read.
alter table app.case_processing add column date_anchor date;

reset lock_timeout;
reset role;
