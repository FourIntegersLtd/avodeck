-- Down for 0514 write.
set role app_migrator;

alter table app.opinions drop column if exists has_words;

reset role;
