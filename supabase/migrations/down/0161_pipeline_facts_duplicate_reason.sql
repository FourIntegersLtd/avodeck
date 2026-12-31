-- 0161 down: the reason `duplicate` is no longer allowed. 0162 down, run first, leaves no row with it.

set role app_migrator;
set lock_timeout = '3s';

alter table app.facts drop constraint facts_withdrawn_reason_check;
alter table app.facts add constraint facts_withdrawn_reason_check
  check (withdrawn_reason in ('reread', 'replaced', 'split'));

reset lock_timeout;
reset role;
