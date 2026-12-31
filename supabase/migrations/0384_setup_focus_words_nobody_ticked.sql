-- 0384 setup: pack words a confirm ticked by itself go back to unticked (audit row FR-02).
-- Until now confirming the issues accepted every pack word still waiting, shown to the expert or not. A tick by the
-- expert always left an audit row naming the word (`focus.term_changed`); that step left none, so an accepted pack
-- word with no such row was never chosen by anyone. The one exception is a word the expert typed in a spot check
-- while it was already ticked: that left no row either, but the spot check holds it, so it stays.
-- * The words are unticked, and the case then says that a change is waiting to be confirmed. Recorded versions are
--   append only and stay as they are, so the records stay sorted by the last one until the expert confirms.
-- * `focus_terms.unticked_for_you` marks the words, so a screen can say why they are unticked. The next confirm on
--   "Issues in this case" clears it.
-- * One audit row for each case touched, `focus.words_unticked`, with no person: the system did it. No word in it.
-- Safe to run again.

set role app_migrator;

alter table app.focus_terms add column if not exists unticked_for_you boolean not null default false;

with unticked as (
  update app.focus_terms t set status = 'removed', unticked_for_you = true
    where t.origin = 'pack' and t.status = 'accepted'
      and not exists (
        select 1 from app.audit_log a
        where a.case_id = t.case_id and a.action = 'focus.term_changed' and a.target = 'focus_term:' || t.id
      )
      and not exists (
        select 1 from app.focus_spot_checks s, unnest(s.words) as w (word)
        where s.case_id = t.case_id and s.words_applied_at is not null
          and lower(regexp_replace(btrim(w.word), '\s+', ' ', 'g')) = lower(t.term)
      )
    returning t.case_id
)
insert into app.audit_log (organisation_id, case_id, action, target)
  select c.organisation_id, c.id, 'focus.words_unticked', 'case:' || c.id
  from app.cases c where c.id in (select u.case_id from unticked u);

reset role;
