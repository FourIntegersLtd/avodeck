set role app_migrator;

-- `cannot_assess` has no older form: such an answer becomes no answer, never "no link".
update app.focus_ai_reads set status = 'not_read', grade = null where grade = 'cannot_assess';
alter table app.focus_ai_reads
  drop column if exists issue_results,
  drop column if exists assessed_word_ids,
  drop constraint if exists focus_ai_reads_grade_check,
  add constraint focus_ai_reads_grade_check check (grade in ('clear', 'may', 'none'));

-- `focus_run_results` is append-only, so rows holding `cannot_assess` stay and its wider check stays with them.
alter table app.focus_run_results
  drop column if exists issue_results,
  drop column if exists assessed_word_ids;

reset role;
