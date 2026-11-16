-- Back to before 0148: remove the focus scores table and the scoring job kind.
set role app_migrator;
delete from app.job_kind_actions where kind = 'score_focus';
drop table if exists app.entry_focus_scores cascade;
drop function if exists app.entry_focus_scores_same_case();
reset role;
