drop function app.question_remove(uuid);
drop policy questions_not_removed on app.questions;
alter table app.questions drop column removed_at;
-- app.questions_guard: re-run the definition in 0037_foundation_question_scope.sql.
