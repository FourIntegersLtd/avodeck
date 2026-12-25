-- 0622 report (slice F, ROUGH-016): `printed_sha` is a hash (never the words) of everything a draft printed: its
-- words, citations, figures, headings, citation style, template and layout marker. "Check my report" builds a new draft
-- only when the report would now print something else. Null (drafts built before this) counts as changed: one more draft
-- is then built.
set role app_migrator;

alter table app.report_builds add column printed_sha text;

reset role;
