-- Down 0384: the marks go; the words stay unticked. Ticking them again would put words in use that the expert never
-- chose, and the audit rows are append only.
set role app_migrator;
alter table app.focus_terms drop column if exists unticked_for_you;
reset role;
