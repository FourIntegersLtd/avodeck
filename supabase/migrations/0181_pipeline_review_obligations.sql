-- 0181 pipeline: what the named expert has to read and why (ninth review 2.1 to 2.4).
--
-- * Append-only: obligations, their transfers and their dispositions are never changed or removed (only the purge of
--   a deleted case removes them). "Open" is computed, never stored.
-- * An obligation has no foreign key to `record_entries`: entries are deleted when a page is extracted again, so it
--   keeps the entry's id and a snapshot of it.
-- * A disposition `transferred` needs a transfer row first. `page_removed` is the named expert's, with MFA done in
--   the last 10 minutes (rule 10).

set role app_migrator;
set lock_timeout = '3s';

create table app.page_review_obligations (
  id uuid primary key default gen_random_uuid(),
  case_id uuid not null,
  page_id uuid not null references app.pages (id) on delete restrict,
  source_version_id uuid not null,
  origin text not null check (origin in ('core', 'processing_exception', 'ai_positive')),
  label_key text not null check (label_key ~ '^[a-z][a-z0-9_.]{0,79}$'),
  issue_id uuid,
  run_id uuid,
  entry_id uuid,
  entry_kind text,
  entry_first_n integer,
  entry_last_n integer,
  text_version_id uuid,
  created_at timestamptz not null default now(),
  unique (id, case_id),
  foreign key (case_id) references app.cases (id) on delete restrict,
  foreign key (source_version_id, page_id, case_id)
    references app.page_source_versions (id, page_id, case_id) on delete restrict,
  foreign key (text_version_id, page_id, case_id)
    references app.page_text_versions (id, page_id, case_id) on delete restrict
);
create unique index page_review_obligations_once on app.page_review_obligations (
  source_version_id,
  origin,
  coalesce(issue_id, '00000000-0000-0000-0000-000000000000'::uuid),
  coalesce(entry_id, '00000000-0000-0000-0000-000000000000'::uuid),
  coalesce(text_version_id, '00000000-0000-0000-0000-000000000000'::uuid)
);
create index page_review_obligations_case on app.page_review_obligations (case_id, page_id);

create table app.page_review_obligation_transfers (
  id uuid primary key default gen_random_uuid(),
  case_id uuid not null,
  from_obligation_id uuid not null,
  to_obligation_id uuid not null,
  kind text not null check (kind in ('carried_to_new_version', 'carried_to_split', 'transferred_to_duplicate')),
  at timestamptz not null default now(),
  unique (to_obligation_id),
  foreign key (case_id) references app.cases (id) on delete restrict,
  foreign key (from_obligation_id, case_id)
    references app.page_review_obligations (id, case_id) on delete restrict,
  foreign key (to_obligation_id, case_id)
    references app.page_review_obligations (id, case_id) on delete restrict
);
create index page_review_obligation_transfers_from on app.page_review_obligation_transfers (from_obligation_id);

create table app.page_review_dispositions (
  obligation_id uuid primary key,
  case_id uuid not null,
  kind text not null check (kind in ('transferred', 'page_removed')),
  by_person_id uuid references app.people (id) on delete restrict,
  at timestamptz not null default now(),
  check ((kind = 'page_removed') = (by_person_id is not null)),
  foreign key (case_id) references app.cases (id) on delete restrict,
  foreign key (obligation_id, case_id) references app.page_review_obligations (id, case_id) on delete restrict
);
create index page_review_dispositions_case on app.page_review_dispositions (case_id);

create function app.page_review_disposition_allowed() returns trigger
  language plpgsql
  security definer
  set search_path = ''
as $$
begin
  if new.kind = 'transferred' then
    if not exists (
      select 1 from app.page_review_obligation_transfers t where t.from_obligation_id = new.obligation_id
    ) then
      perform app.refuse('a transferred obligation needs a transfer');
    end if;
  elsif new.by_person_id is distinct from app.current_person_id() or not exists (
    select 1 from app.sessions s
     where s.person_id = new.by_person_id and s.revoked_at is null
       and s.mfa_verified_at > now() - interval '10 minutes'
  ) then
    perform app.refuse('confirm your sign-in code again to remove a page');
  end if;
  return new;
end
$$;
revoke execute on function app.page_review_disposition_allowed() from public;

create trigger page_review_dispositions_allowed before insert on app.page_review_dispositions
  for each row execute function app.page_review_disposition_allowed();

-- Only the purge of a deleted case removes rows. `app.case_is_purging` arrives with 9010, which runs after this file
-- on a new database; the body is not resolved until a row is deleted. (`app.append_only_log`, 0202, is later too.)
create function app.page_review_append_only() returns trigger
  language plpgsql
  set search_path = ''
as $$
begin
  if tg_op = 'DELETE' and app.case_is_purging(old.case_id) then
    return old;
  end if;
  perform app.refuse(format('%s is append-only', tg_table_name));
  return null;
end
$$;

create trigger page_review_obligations_append_only before update or delete on app.page_review_obligations
  for each row execute function app.page_review_append_only();
create trigger page_review_obligation_transfers_append_only
  before update or delete on app.page_review_obligation_transfers
  for each row execute function app.page_review_append_only();
create trigger page_review_dispositions_append_only before update or delete on app.page_review_dispositions
  for each row execute function app.page_review_append_only();

alter table app.page_review_obligations enable row level security;
alter table app.page_review_obligation_transfers enable row level security;
alter table app.page_review_dispositions enable row level security;
revoke all on app.page_review_obligations, app.page_review_obligation_transfers, app.page_review_dispositions
  from app_api, app_worker;
grant select on app.page_review_obligations, app.page_review_obligation_transfers, app.page_review_dispositions
  to app_api, app_worker;
grant insert on app.page_review_obligations, app.page_review_obligation_transfers, app.page_review_dispositions
  to app_worker;
grant insert on app.page_review_dispositions to app_api;

create policy page_review_obligations_view on app.page_review_obligations for select to app_api
  using (case_id in (select app.accessible_case_ids('case.view_content')));
create policy page_review_obligations_job on app.page_review_obligations to app_worker
  using (case_id = app.current_job_case_id()) with check (case_id = app.current_job_case_id());
create policy page_review_obligation_transfers_view on app.page_review_obligation_transfers for select to app_api
  using (case_id in (select app.accessible_case_ids('case.view_content')));
create policy page_review_obligation_transfers_job on app.page_review_obligation_transfers to app_worker
  using (case_id = app.current_job_case_id()) with check (case_id = app.current_job_case_id());
create policy page_review_dispositions_view on app.page_review_dispositions for select to app_api
  using (case_id in (select app.accessible_case_ids('case.view_content')));
create policy page_review_dispositions_add on app.page_review_dispositions for insert to app_api
  with check (
    kind = 'page_removed'
    and by_person_id = app.current_person_id()
    and exists (select 1 from app.cases c where c.id = case_id and c.named_expert_id = app.current_person_id())
  );
create policy page_review_dispositions_job on app.page_review_dispositions to app_worker
  using (case_id = app.current_job_case_id()) with check (case_id = app.current_job_case_id());

reset lock_timeout;
reset role;
