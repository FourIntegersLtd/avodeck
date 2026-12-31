-- 0617 report (slice F, R6-04): `writing_sha` is a hash (never the words) of the opinions and report sections as a
-- draft was built from them, so signing compares what was written, not when. Null (drafts built before this) leaves
-- only the time check.
set role app_migrator;

alter table app.report_builds add column writing_sha text;

reset role;
