-- 0385 setup: how the expert chose each search word, kept when they choose it (decision 0039, audit row FR-02).
-- `focus_terms.chosen`: `typed` or `ticked`, set with each tick and cleared by an untick. Until now a version worked it
-- out from where the word came from, so a word the pack or the model had offered and the expert then typed was called
-- ticked. Null for a word chosen before this: such a word is still read from where it came from, except one that only
-- a spot check holds (0384), which was typed. Safe to run again.

set role app_migrator;

alter table app.focus_terms add column if not exists chosen text check (chosen in ('typed', 'ticked'));

update app.focus_terms t set chosen = 'typed'
  where t.origin <> 'expert' and t.status = 'accepted' and t.chosen is null
    and not exists (
      select 1 from app.audit_log a
      where a.case_id = t.case_id and a.action = 'focus.term_changed' and a.target = 'focus_term:' || t.id
    )
    and exists (
      select 1 from app.focus_spot_checks s, unnest(s.words) as w (word)
      where s.case_id = t.case_id and s.words_applied_at is not null
        and lower(regexp_replace(btrim(w.word), '\s+', ' ', 'g')) = lower(t.term)
    );

reset role;
