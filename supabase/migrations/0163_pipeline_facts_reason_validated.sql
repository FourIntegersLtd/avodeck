-- 0163 pipeline: the rule of 0161 holds for every stored fact, not only for the rows written since.
--
-- On its own because it reads the whole table. It holds only a lock that readers and writers do not wait for.

set role app_migrator;

alter table app.facts validate constraint facts_withdrawn_reason_check;

reset role;
