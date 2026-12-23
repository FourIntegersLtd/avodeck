-- 0381 down: reading a letter goes back under the case lock.

set role app_migrator;

delete from app.job_lock_scopes where kind = 'extract_questions';

reset role;
