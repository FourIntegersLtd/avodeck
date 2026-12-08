-- 0393 setup (slice C): which issue a confirmed question has already given (decision 0039, amended).
-- While focused review is on, each confirmed question is also offered as an issue; this column remembers the
-- issue it gave, or the one that already stood for the same words, so the question is never made an issue twice
-- (switching off and on, a reworded or reopened question) and an issue the expert removed stays removed.
-- Null: not yet looked at. No foreign key: the issue table is the focus tables' own, purged with the case.

set role app_migrator;

alter table app.questions add column seeded_issue_id uuid;

reset role;
