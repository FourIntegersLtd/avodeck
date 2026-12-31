-- 0165 down: a fact no longer keeps the words that print its date.

set role app_migrator;
set lock_timeout = '3s';

alter table app.facts drop column if exists date_word_ids;

reset lock_timeout;
reset role;
