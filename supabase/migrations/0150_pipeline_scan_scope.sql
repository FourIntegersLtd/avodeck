-- 0150 pipeline: a letter is scanned while the records are being read (U-069). `scan_document` takes its own case
-- lock and runs on the interactive queue. It writes `document_scans` and the audit log only, which the bundle jobs
-- never write; it then queues the bundle job, which keeps the case lock.

set role app_migrator;

insert into app.job_lock_scopes (kind, scope) values ('scan_document', 'scan');

update app.job_kind_actions set interactive = true where kind = 'scan_document';

reset role;
