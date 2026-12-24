-- 0384 setup: pack words a confirm ticked by itself go back to unticked (audit row FR-02).
-- Until now confirming the issues accepted every pack word still waiting, shown to the expert or not. A tick by the
-- expert always left an audit row naming the word (`focus.term_changed`); that step left none, so an accepted pack
-- word with no such row was never chosen by anyone. It is unticked here and the case then says that a change is
-- waiting to be confirmed. Recorded versions are append only and stay as they are. Safe to run again.

set role app_migrator;

update app.focus_terms t set status = 'removed'
  where t.origin = 'pack' and t.status = 'accepted'
    and not exists (
      select 1 from app.audit_log a
      where a.case_id = t.case_id and a.action = 'focus.term_changed' and a.target = 'focus_term:' || t.id
    );

reset role;
