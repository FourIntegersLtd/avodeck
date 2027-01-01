-- 0185 pipeline: what the screening said about each issue (focused review P2c, seventh review B).
--
-- * `issue_results`: one item per confirmed issue asked about: issue id, grade, reason key and the ids of the words the
--   answer rests on. `assessed_word_ids`: every word the entry was asked about with. Ids and closed keys only, never a
--   word (rule 6). `grade`, `reason_key` and `word_ids` beside them are the entry's strongest issue.
-- * `cannot_assess` is a grade: the model could not tell. It is never "no link".
-- * Both tables keep their grants and policies; `focus_run_results` stays append-only.

set role app_migrator;
set lock_timeout = '3s';

alter table app.focus_ai_reads
  add column issue_results jsonb not null default '[]' check (jsonb_typeof(issue_results) = 'array'),
  add column assessed_word_ids text[] not null default '{}',
  drop constraint focus_ai_reads_grade_check,
  add constraint focus_ai_reads_grade_check check (grade in ('clear', 'may', 'none', 'cannot_assess'));

alter table app.focus_run_results
  add column issue_results jsonb not null default '[]' check (jsonb_typeof(issue_results) = 'array'),
  add column assessed_word_ids text[] not null default '{}',
  drop constraint focus_run_results_grade_check,
  add constraint focus_run_results_grade_check check (grade in ('clear', 'may', 'none', 'cannot_assess'));

reset lock_timeout;
reset role;
