-- 0089 foundation: the court or claim number of a case (N-039). Optional, typed by the expert, printed on the
-- report; the jurisdiction pack names it (vocabulary `court_number`). 9018 has the purge clear it.

alter table app.cases add column if not exists court_number text
  check (char_length(court_number) <= 100);
