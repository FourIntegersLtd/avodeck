-- Down for 0393 setup: drops the question's link to the issue it gave.
set role app_migrator;
alter table app.questions drop column if exists seeded_issue_id;
reset role;
