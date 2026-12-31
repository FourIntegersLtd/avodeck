-- 0094 foundation: may a worker go quiet? (Railway Serverless, docs/runbooks/railway.md "Sleep when idle").
--
-- A worker with WORKER_IDLE_SECONDS closes its database connections only while this is false, so it is true for
-- everything that only a running worker would ever finish: a queue row waiting (also one deferred for later) or
-- being worked on, in any queue a worker serves; deferred work still to be delivered; a `running` job with no
-- queue row (a page-batch parent, moved by the sweeps) and a `busy_processing` pause (re-queued by a sweep),
-- unless its case is on hold or deleted. A job waiting for a person (on hold, paused) has no row and does not
-- count. It reads no payload and returns only yes or no. Granted to the worker only.

set role app_migrator;

create function app.worker_has_outstanding_work(p_queues text[])
  returns boolean
  language sql
  stable
  security definer
  set search_path = procrastinate, pg_catalog
as $$
  select exists (
      select 1 from procrastinate_jobs pj
       where pj.status in ('todo', 'doing') and pj.queue_name = any (p_queues)
    ) or exists (
      select 1 from app.deferred_work d where d.status = 'pending' and d.expires_at > now()
    ) or exists (
      select 1 from app.jobs j join app.cases c on c.id = j.case_id
       where (j.status = 'running' or (j.status = 'paused' and j.error_code = 'busy_processing'))
         and not c.on_hold and c.status <> 'deleted'
    )
$$;

revoke execute on function app.worker_has_outstanding_work(text[]) from public, app_api, app_worker;
grant execute on function app.worker_has_outstanding_work(text[]) to app_worker;

reset role;
