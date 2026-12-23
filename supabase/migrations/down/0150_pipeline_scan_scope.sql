-- 0150 down: the scan goes back under the case lock, on the bulk queue.

set role app_migrator;

delete from app.job_lock_scopes where kind = 'scan_document';

update app.job_kind_actions set interactive = false where kind = 'scan_document';

reset role;
