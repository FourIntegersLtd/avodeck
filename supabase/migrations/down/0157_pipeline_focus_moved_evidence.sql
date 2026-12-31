-- Back to before 0157. What was removed from entries whose words moved is not brought back: it was stale.
set role app_migrator;
drop trigger if exists record_entries_drop_moved_evidence on app.record_entries;
drop function if exists app.entry_focus_drop_moved_evidence();
reset role;
