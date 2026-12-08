-- Undo 0084: the request no longer locks the queued job it reuses.
set role app_migrator;

drop function if exists app.lock_queued_job(uuid, text);

reset role;
