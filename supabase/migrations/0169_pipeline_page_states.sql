-- 0169 pipeline: one state for every page, and the case's internal progress (ADR 0050 sections 2 and 4,
-- state-machines.md "Page"). States and short codes only, never text (rule 6).

set role app_migrator;

alter table app.pages
  add column state text not null default 'cut'
    check (state in ('cut', 'words_available', 'extracted', 'checked', 'failed')),
  add column state_reason text check (state_reason in ('ocr_failed', 'extraction_failed')),
  add column state_changed_at timestamptz not null default now(),
  add constraint pages_failed_has_a_reason check ((state = 'failed') = (state_reason is not null));

-- The state a page already has by what was stored for it: used once below, for the rows that exist.
create function app.page_state_from_data(p_page uuid, out state text, out reason text)
  language sql
  stable
  set search_path = ''
as $$
  select s.state, case s.state when 'failed' then s.reason end
    from app.pages p
    left join app.page_analysis a on a.page_id = p.id
   cross join lateral (
     select case
              when a.read_failure is not null or (p.unreadable and p.text_source is null) then 'failed'
              when a.entries_failed_at is not null then 'failed'
              when a.extracted_at is not null then 'extracted'
              when p.text_source is not null then 'words_available'
              else 'cut'
            end as state,
            case when a.read_failure is not null or (p.unreadable and p.text_source is null) then 'ocr_failed'
                 else 'extraction_failed' end as reason
   ) s
   where p.id = p_page
$$;
revoke all on function app.page_state_from_data(uuid) from public, app_api, app_worker;

update app.pages p
   set (state, state_reason) = (select f.state, f.reason from app.page_state_from_data(p.id) f)
 where p.text_source is not null or p.unreadable
    or exists (select 1 from app.page_analysis a where a.page_id = p.id);

create function app.pages_state_guard() returns trigger
  language plpgsql
  set search_path = ''
as $$
begin
  if session_user = 'app_api' then
    perform app.refuse('a page state is moved by the worker only');
  end if;
  if (old.state, new.state) not in (
    ('cut', 'words_available'), ('cut', 'failed'),
    ('words_available', 'extracted'), ('words_available', 'failed'),
    ('extracted', 'checked'), ('extracted', 'failed'), ('extracted', 'words_available'),
    ('checked', 'words_available'),
    ('failed', 'cut'), ('failed', 'words_available')
  ) then
    perform app.refuse(format('page state cannot change from %s to %s', old.state, new.state));
  end if;
  new.state_changed_at := clock_timestamp();
  return new;
end
$$;
create trigger pages_state_guard before update of state on app.pages
  for each row execute function app.pages_state_guard();

-- Progress of the case's processing. It never replaces `cases.status`; null for a case not processed this way.
alter table app.cases add column processing_state text check (processing_state in
  ('uploading', 'security_check', 'pages_available', 'reading', 'extracting', 'checking', 'ready',
   'attention_needed'));

create function app.cases_processing_state_guard() returns trigger
  language plpgsql
  set search_path = ''
as $$
begin
  if session_user = 'app_api' and new.processing_state is distinct from old.processing_state then
    perform app.refuse('the processing state is set by the worker only');
  end if;
  return new;
end
$$;
create trigger cases_processing_state_guard before update of processing_state on app.cases
  for each row execute function app.cases_processing_state_guard();

reset role;
