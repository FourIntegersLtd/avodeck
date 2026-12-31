-- 0165 pipeline: the words on the page that print a fact's date (BLOCKS-004, rule 2).
--
-- `word_ids` cite the fact's value. Its date is often printed at the head of the entry, some lines above, so the date
-- cites words of its own: the reader can then say that a date was read from handwriting. Empty for a date with no
-- words of its own (stored before this, typed by the expert, or the page was read again since).

set role app_migrator;
set lock_timeout = '3s';

alter table app.facts add column if not exists date_word_ids text[] not null default '{}';

reset lock_timeout;
reset role;
