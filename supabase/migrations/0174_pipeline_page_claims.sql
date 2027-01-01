-- P2e: one claim on a page's extraction, so two workers cannot both send it to a model. A claim a dead worker
-- left behind lapses (repo.claim_pages). Ids and times only (rule 6).
set role app_migrator;
set lock_timeout = '3s';

alter table app.pages
  add column extract_job uuid,
  add column extract_claimed_at timestamptz;

-- The latest date printed anywhere in the bundle, worked out once the whole of it has been read.
alter table app.case_processing add column date_anchor date;

-- The cases of a bundle share its pages. A job that reads or extracts them again takes the other `ready` cases out of
-- `ready`, and puts back those it moved once no page is waiting. Both return nothing: no case learns of another.
alter table app.case_processing add column reopened_with_bundle boolean not null default false;
grant update (reopened_with_bundle) on app.case_processing to app_worker;

create function app.reopen_bundle_siblings() returns void
  language plpgsql
  security definer
  set search_path = ''
as $$
begin
  perform app.lock_bundle_revisions();
  with moved as (
    update app.cases c set processing_state = 'extracting'
     where c.bundle_id = (select j.bundle_id from app.cases j where j.id = app.current_job_case_id())
       and c.id <> app.current_job_case_id() and c.status <> 'deleted' and c.processing_state = 'ready'
    returning c.id
  )
  insert into app.case_processing (case_id, reopened_with_bundle) select id, true from moved
  on conflict (case_id) do update set reopened_with_bundle = true, updated_at = now();
end
$$;
revoke all on function app.reopen_bundle_siblings() from public, app_api, app_worker;
grant execute on function app.reopen_bundle_siblings() to app_worker;

create function app.close_bundle_siblings() returns void
  language plpgsql
  security definer
  set search_path = ''
as $$
begin
  perform app.lock_bundle_revisions();
  with done as (
    update app.case_processing p set reopened_with_bundle = false, updated_at = now() from app.cases c
     where c.id = p.case_id and p.reopened_with_bundle and c.id <> app.current_job_case_id()
       and c.bundle_id = (select j.bundle_id from app.cases j where j.id = app.current_job_case_id())
    returning c.id
  )
  update app.cases c set processing_state = 'ready' from done
   where c.id = done.id and c.processing_state = 'extracting';
end
$$;
revoke all on function app.close_bundle_siblings() from public, app_api, app_worker;
grant execute on function app.close_bundle_siblings() to app_worker;

reset lock_timeout;
reset role;
