-- 0381 setup: a letter is read while the records are being prepared (U-050). `extract_questions` takes its own case
-- lock. It writes the questions, assumptions, issues and instruction versions, which no job under the case lock
-- writes; two readings of one case share the scope, so they still run one at a time. `prefill_case` is queued with
-- no case lock at all (`changes_case=False`), so it needs no row.

set role app_migrator;

insert into app.job_lock_scopes (kind, scope) values ('extract_questions', 'letter');

reset role;
