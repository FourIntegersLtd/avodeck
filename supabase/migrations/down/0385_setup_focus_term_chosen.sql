-- Down 0385: how a word was chosen is read from where it came from again.
set role app_migrator;
alter table app.focus_terms drop column if exists chosen;
reset role;
