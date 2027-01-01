-- Undo 9032: the code before it reads `page_reads` itself.
set role app_migrator;
drop function app.current_read_page_ids(uuid, uuid, integer);
reset role;
