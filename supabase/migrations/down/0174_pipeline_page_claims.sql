set role app_migrator;
set lock_timeout = '3s';

alter table app.pages
  drop column extract_claimed_at,
  drop column extract_job;

reset lock_timeout;
reset role;
