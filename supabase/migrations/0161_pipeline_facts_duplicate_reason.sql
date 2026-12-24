-- 0161 pipeline: a suggestion can be withdrawn because the same fact stands on the page already (FR-22).
--
-- On its own because it locks the whole table of facts: the lock ends with this short migration, before 0162 looks
-- through every table that can name a fact.

set role app_migrator;

alter table app.facts drop constraint if exists facts_withdrawn_reason_check;
alter table app.facts add constraint facts_withdrawn_reason_check
  check (withdrawn_reason in ('reread', 'replaced', 'split', 'duplicate'));

reset role;
