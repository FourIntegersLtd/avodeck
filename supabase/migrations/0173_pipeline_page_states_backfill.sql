-- 0173 pipeline: the state of the pages that already exist (0169), apart from the schema change so that no table
-- lock is held while rows are rewritten. The trigger allows only one move at a time, so it is off for this.

set role app_migrator;
set lock_timeout = '3s';

alter table app.pages disable trigger pages_state_guard;

update app.pages p
   set (state, state_reason) = (select f.state, f.reason from app.page_state_from_data(p.id) f)
 where p.state = 'cut'
   and (p.text_source is not null or p.unreadable
        or exists (select 1 from app.page_analysis a where a.page_id = p.id));

alter table app.pages enable trigger pages_state_guard;

reset lock_timeout;
reset role;
