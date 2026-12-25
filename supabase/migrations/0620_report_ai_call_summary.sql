-- 0620 report (slice F): the methodology appendix's summary of a case's AI calls, with access checked once.
--
-- The SELECT policy of `app.ai_calls` (0006) calls `app.can_access_case` for every row it reads. A 900-page case has
-- thousands of calls, so the summary ran past the API's 5 second limit on one statement and `GET .../report/methodology`
-- was a 503 every time. This function decides access once, by the policy's own rule for a call that has a case
-- (`can_access_case(..., 'case.view_content')`, as `ai_calls_view`), then reads the rows. Anyone else gets no rows, as
-- from the table. It returns metadata only: `ai_calls` holds no prompt or answer (rule 6).
--
-- For the API's requests only. The worker's policy (`ai_calls_job`) is a plain comparison, so the build of a report
-- goes on reading the table, and what a draft prints does not change.

set role app_migrator;

create function app.report_ai_call_summary(p_case_id uuid)
  returns table (task_id text, model_id text, region text, prompt_version text, calls integer,
                 first_at timestamptz, last_at timestamptz)
  language plpgsql
  stable
  security definer
  set search_path = ''
as $$
begin
  if not coalesce(app.can_access_case(p_case_id, 'case.view_content'), false) then
    return;
  end if;
  return query
  select c.task_id, c.model_id, c.region, c.prompt_version, count(*)::integer, min(c.at), max(c.at)
  from app.ai_calls c
  where c.case_id = p_case_id
  group by c.task_id, c.model_id, c.region, c.prompt_version
  order by c.task_id, min(c.at), c.prompt_version;
end
$$;

revoke all on function app.report_ai_call_summary(uuid) from public, anon, authenticated, app_worker;
grant execute on function app.report_ai_call_summary(uuid) to app_api;

reset role;
