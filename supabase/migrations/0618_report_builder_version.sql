-- 0618 report (slice F, FR-08): `builder_version` is a hash (never the words) of the wording and layout a draft was
-- built with, so a draft made by an older version is out of date until it is built again. Null (drafts built before
-- this) counts as older. A locked version is never compared.
set role app_migrator;

alter table app.report_builds add column builder_version text;

reset role;
