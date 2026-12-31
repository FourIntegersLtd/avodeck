-- 0155 pipeline: one vector for each record entry, for the meaning search of focused review (decision 0048,
-- architecture 4.1 and 7).
--
-- * `entry_embeddings`: the vector of an entry's text after identifiers are stripped (rule 7), with the embedder that
--   made it. An entry embedded by an older model is embedded again; only vectors of the current model are compared.
--   Ids and numbers only, never text (rule 6).
-- * It belongs to the bundle like the entry it describes (ADR 0034), and goes with it. When a card is split, its row
--   in `record_entries` keeps its id and covers fewer words: the trigger removes the vector so it is made again.
-- * Access repeats `page_embeddings`: the worker writes inside a job on a case of the bundle, people read with
--   `case.view_content` and never write.
--
-- The purge order and the purge's list of bundle tables are changed by 9021.

set role app_migrator;

create table app.entry_embeddings (
  entry_id uuid primary key references app.record_entries (id) on delete cascade,
  bundle_id uuid not null references app.bundles (id) on delete cascade,
  model text not null check (model ~ '^[a-z0-9][a-z0-9._:-]{0,99}$'),
  embedding extensions.vector(384) not null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create index entry_embeddings_bundle on app.entry_embeddings (bundle_id, model);

create function app.entry_embeddings_same_bundle() returns trigger
  language plpgsql
  security definer
  set search_path = ''
as $$
begin
  if not exists (
    select 1 from app.record_entries e where e.id = new.entry_id and e.bundle_id = new.bundle_id
  ) then
    raise exception 'entry belongs to another bundle' using errcode = 'check_violation';
  end if;
  return new;
end
$$;
revoke execute on function app.entry_embeddings_same_bundle() from public;

create trigger entry_embeddings_same_bundle before insert or update on app.entry_embeddings
  for each row execute function app.entry_embeddings_same_bundle();

create function app.entry_embeddings_drop_stale() returns trigger
  language plpgsql
  security definer
  set search_path = ''
as $$
begin
  delete from app.entry_embeddings where entry_id = new.id;
  return null;
end
$$;
revoke execute on function app.entry_embeddings_drop_stale() from public;

create trigger record_entries_drop_stale_embedding after update of page_id, first_n, last_n on app.record_entries
  for each row
  when ((old.page_id, old.first_n, old.last_n) is distinct from (new.page_id, new.first_n, new.last_n))
  execute function app.entry_embeddings_drop_stale();

alter table app.entry_embeddings enable row level security;
revoke all on app.entry_embeddings from app_api, app_worker;
grant select on app.entry_embeddings to app_api;
grant select, insert, update on app.entry_embeddings to app_worker;

create policy entry_embeddings_view on app.entry_embeddings for select to app_api
  using (app.can_access_bundle(bundle_id, 'case.view_content'));
create policy entry_embeddings_job_view on app.entry_embeddings for select to app_worker
  using (bundle_id = (select c.bundle_id from app.cases c where c.id = app.current_job_case_id()));
create policy entry_embeddings_job_write on app.entry_embeddings for insert to app_worker
  with check (bundle_id = (select c.bundle_id from app.cases c where c.id = app.current_job_case_id()));
create policy entry_embeddings_job_update on app.entry_embeddings for update to app_worker
  using (bundle_id = (select c.bundle_id from app.cases c where c.id = app.current_job_case_id()))
  with check (bundle_id = (select c.bundle_id from app.cases c where c.id = app.current_job_case_id()));

select app.use_accessible_id_sets();

reset role;
