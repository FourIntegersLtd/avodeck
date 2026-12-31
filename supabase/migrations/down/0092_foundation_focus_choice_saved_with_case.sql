-- Back to before 0092: a new case gets no row. The rows written stay: they say what each case resolved to, and nothing
-- marks them apart from a choice the expert made since.
set role app_migrator;
drop trigger focus_choice_with_case on app.cases;
drop function app.focus_choice_with_case();
reset role;
