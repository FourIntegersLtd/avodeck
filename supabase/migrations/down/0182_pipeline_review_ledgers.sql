-- 0182 down: the ledger goes; stale and not-eligible answers become `not_read`, their tries kept.

set role app_migrator;
set lock_timeout = '3s';

drop function if exists app.pipeline_queue_review_reconcile(text, text);
drop table if exists app.case_review_ledgers;
update app.focus_ai_reads set status = 'not_read', grade = null, reason_key = null, word_ids = '{}',
  not_eligible_reason = null where status in ('not_eligible', 'stale');
alter table app.focus_ai_reads
  drop constraint if exists focus_ai_reads_status_check,
  drop constraint if exists focus_ai_reads_read_has_a_grade,
  drop constraint if exists focus_ai_reads_not_eligible_says_why,
  drop constraint if exists focus_ai_reads_text_version_has_a_page,
  drop constraint if exists focus_ai_reads_text_version_fk,
  drop column if exists not_eligible_reason,
  drop column if exists text_version_id,
  drop column if exists page_id;
alter table app.focus_ai_reads add constraint focus_ai_reads_status_check
  check (status in ('asking', 'read', 'not_read'));
alter table app.focus_ai_reads add constraint focus_ai_reads_read_has_a_grade
  check ((status = 'read') = (grade is not null));

reset lock_timeout;
reset role;
