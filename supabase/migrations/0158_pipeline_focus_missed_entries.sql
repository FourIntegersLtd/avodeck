-- 0158 pipeline: a search's run record remembers which entries it could not look at (decision 0048, R10-02).
--
-- * The counts leave out the pages set aside, so a search that missed only an entry on such a page `ran`. When the
--   page comes back the search must say again that it missed the entry, also when today's packs no longer describe the
--   search and it cannot look again. That needs the entries, not only how many there were.
-- * Ids only, never text. Null: not recorded (a record from before this migration, and the AI read, which keeps an
--   answer for each entry in `focus_ai_reads`). The row's own rights, policies and purge order (0154) cover it.

set role app_migrator;

alter table app.focus_route_runs add column missed_entry_ids uuid[];

reset role;
