-- 0616 report (slice F): the title page, the conflicts statement and what the expert added to the declaration are
-- printed when a draft is built. `front_matter_sha` is a hash of those lines (never the words), so the final check
-- and signing can refuse a draft that now names something else. Null (drafts built before this) counts as current.
set role app_migrator;

alter table app.report_builds add column front_matter_sha text;

reset role;
