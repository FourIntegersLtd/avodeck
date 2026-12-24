-- Down for 0155: the entries' vectors removed. They are made again from the records when needed.
set role app_migrator;

drop trigger if exists record_entries_drop_stale_embedding on app.record_entries;
drop table if exists app.entry_embeddings;
drop function if exists app.entry_embeddings_drop_stale();
drop function if exists app.entry_embeddings_same_bundle();

reset role;
