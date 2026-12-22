-- 0088 foundation: a job kind can take a narrower case lock (U-050, U-069).
--
-- Jobs that change a case share the queue lock `case:<id>`, so reading a letter waited behind preparing the whole
-- bundle. A kind listed here takes `case:<id>:<scope>` instead: one at a time per case within its scope, alongside the
-- case's other jobs. Kinds that write the same rows must be given the same scope, and a kind that writes rows a
-- case-lock job also writes must not be listed. A slice adds its row in its own migration after asking foundation.
--
-- A before-insert trigger, not a change inside `enqueue_job`, because retries, resumes and the orphan sweep also make
-- queue rows with the case lock; one place covers them all. A row with no lock, or one already narrowed, is left.

set role app_migrator;

create table app.job_lock_scopes (
  kind text primary key check (kind ~ '^[a-z][a-z0-9_]{0,39}$'),
  scope text not null check (scope ~ '^[a-z][a-z0-9_]{0,39}$'),
  created_at timestamptz not null default now()
);

alter table app.job_lock_scopes enable row level security;
revoke insert, update, delete on app.job_lock_scopes from app_api, app_worker;
create policy job_lock_scopes_read on app.job_lock_scopes for select to app_api, app_worker using (true);

create function app.queue_lock_scope() returns trigger
  language plpgsql
  security definer
  set search_path = pg_catalog
as $$
declare
  v_scope text;
begin
  if new.lock is distinct from 'case:' || (new.args ->> 'case_id') then
    return new;
  end if;
  select s.scope into v_scope
    from app.jobs j join app.job_lock_scopes s on s.kind = j.kind
   where j.id = (new.args ->> 'job_id')::uuid;
  if v_scope is not null then
    new.lock := new.lock || ':' || v_scope;
  end if;
  return new;
end
$$;

revoke execute on function app.queue_lock_scope() from public;

create trigger procrastinate_jobs_lock_scope
  before insert on procrastinate.procrastinate_jobs
  for each row execute function app.queue_lock_scope();

reset role;
