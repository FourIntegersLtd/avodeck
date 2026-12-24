-- 9019 foundation: the period of a case's focus (decision 0048: a must-read core).
-- * `focus_settings.period_start` and `period_end`: the first and last day of the period the named expert set, while
--   it waits for the next confirm. Confirming copies both into the version's snapshot; a confirmed version never
--   changes. Either may be empty; when both are given the end is never before the start.
-- * The table's row-level security, grants and place in the purge order (0391, 9014) cover the new columns.

set role app_migrator;

alter table app.focus_settings
  add column period_start date,
  add column period_end date,
  add constraint focus_settings_period_order check (period_start <= period_end);

reset role;
