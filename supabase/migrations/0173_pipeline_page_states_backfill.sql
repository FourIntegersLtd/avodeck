-- 0173 pipeline: the state of the pages that already exist (0169), apart from the schema change so that no table
-- lock is held while rows are rewritten. `pages_state_guard` lets the migration role set a state out of turn.

set role app_migrator;
set lock_timeout = '3s';

update app.pages p
   set (state, state_reason) = (select f.state, f.reason from app.page_state_from_data(p.id) f)
 where p.state = 'cut'
   and (p.text_source is not null or p.unreadable
        or exists (select 1 from app.page_analysis a where a.page_id = p.id));


reset lock_timeout;
reset role;
