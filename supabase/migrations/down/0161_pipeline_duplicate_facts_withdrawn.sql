-- 0161 down: the withdrawn repeats stay withdrawn (a rejected fact does not become a suggestion again); their reason
-- becomes `replaced`, the nearest one the earlier rule knows.

set role app_migrator;

update app.facts set withdrawn_reason = 'replaced' where withdrawn_reason = 'duplicate';
alter table app.facts drop constraint facts_withdrawn_reason_check;
alter table app.facts add constraint facts_withdrawn_reason_check
  check (withdrawn_reason in ('reread', 'replaced', 'split'));

reset role;
