-- 0082 foundation: tell a pack word the issue's new wording took away from one the expert unticked.
-- When the named expert rewords an issue, the pack's words for the old wording go back to unticked (status
-- removed). Rewording back must bring them back, but a word the expert unticked themselves must stay unticked, and
-- both read `removed`. `retired` marks the first kind (set by the setup slice on a reword, cleared on any tick or
-- untick by the expert). It is not part of what a term keeps for good (the guard of 0078 is unchanged), and it never
-- changes what a focus version holds (only accepted words count). Safe to run again.

set role app_migrator;

alter table app.focus_terms add column if not exists retired boolean not null default false;

reset role;
