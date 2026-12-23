-- 0514 write (slice E): whether a saved opinion has any words, so Today can count answered questions by the
-- write screen's rule without opening the sealed text (N-041). Null = saved before this column: taken as words.

set role app_migrator;

alter table app.opinions add column has_words boolean;

reset role;
