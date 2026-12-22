-- 0615 report (slice F): "Check my report" builds a stale draft before it checks it, as one job. A job has no
-- payload, so the request notes on the case's report settings which queued `final_check` is to build first.
set role app_migrator;

alter table app.report_settings add column build_for_job uuid;

reset role;
