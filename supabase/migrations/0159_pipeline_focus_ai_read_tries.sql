-- 0159 pipeline: how many sorts asked the AI read about an entry (decision 0048, T-07d).
--
-- * Every decision about a page sorts the focus version again, and each sort asked again, for money, about every entry
--   without a usable answer. The count lets the job stop: after two sorts the entry stays `not_read`, counted as not
--   covered, until its words change or a new version is confirmed.
-- * Only a call the model was there for counts. Rows from before this start at 0, so they have their two tries.

set role app_migrator;

alter table app.focus_ai_reads add column times_asked integer not null default 0 check (times_asked >= 0);

reset role;
