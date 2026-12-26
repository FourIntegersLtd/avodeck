-- 0243 reader: the rule of 0242 (never both a plain and a sealed value) holds for every stored fact, not only for the
-- rows written since. On its own because it reads the whole table. It holds only a lock that readers and writers do
-- not wait for.

set role app_migrator;

alter table app.facts validate constraint facts_value_once;

reset role;
