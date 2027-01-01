-- 0094 foundation: the model lanes' quota, shared by every worker process (decision 0049).
--
-- A lane call is a row of `app.ai_request_slots` with provider `lane1`, `lane2` or `lane3`. It waits with
-- `granted_at` null; `app.ai_lane_admit` grants it and records the reservation (`input_tokens` and `max_tokens`,
-- unweighted). When the call ends the worker writes `spent_input` and `spent_output` (already weighted) and
-- `settled_at`; a released call spends nothing. An unsettled call stops counting ten minutes after its grant, as
-- slots do (0056). `polled_at` keeps a waiting row that nobody asks about any more (a crashed worker) from
-- holding up the queue. `LaneQuota` (`core/ai/lane_quota.py`) states the same rules in Python.

set role app_migrator;
set lock_timeout = '3s'; -- a busy queue is never held up: the migration fails and is run again

alter table app.ai_request_slots drop constraint ai_request_slots_provider_known;
alter table app.ai_request_slots
  add constraint ai_request_slots_provider_known
  check (provider in ('bedrock', 'anthropic', 'azure_ocr', 'lane1', 'lane2', 'lane3'));

alter table app.ai_request_slots
  add column polled_at timestamptz,
  add column input_tokens int,
  add column max_tokens int,
  add column spent_input bigint,
  add column spent_output bigint,
  add column settled_at timestamptz;

create index ai_request_slots_settled on app.ai_request_slots (provider, settled_at) where settled_at is not null;
create index ai_request_slots_waiting on app.ai_request_slots (provider) where granted_at is null;

-- Security definer: the limits count every case's rows, and the table's policy shows a job only its own. The
-- caller may only admit a waiting row of its own case, and gets back a yes or no, a wait and a reason.
create function app.ai_lane_admit(
  p_slot uuid,
  p_input int,
  p_max int,
  p_input_tpm int,
  p_output_tpm int,
  p_tokens_per_day bigint,
  p_rpm int,
  p_concurrency int,
  p_burst int,
  p_max_reservation int,
  p_max_in_flight int,
  p_now timestamptz default null
)
  returns table (granted boolean, wait_seconds double precision, reason text)
  language plpgsql
  security definer
  set search_path = ''
as $$
declare
  v_provider text;
  v_job uuid;
  v_next uuid;
  v_now timestamptz;
  v_tokens bigint := p_input::bigint + p_max;
  v_open int;
  v_open_in bigint;
  v_open_out bigint;
  v_used bigint;
  v_at timestamptz;
  v_wait double precision;
  v_longest double precision;
  v_first text;
  c record;
begin
  select s.provider, s.job_id into v_provider, v_job
    from app.ai_request_slots s
    where s.id = p_slot and s.case_id = app.current_job_case_id() and s.provider like 'lane%';
  if v_provider is null then
    raise exception 'no lane call of this case to admit';
  end if;

  -- A call the lane could never admit: no wait (null), so the caller fails at once.
  if p_output_tpm is null and v_tokens > p_input_tpm then v_first := 'tpm';
  elsif p_output_tpm is not null and (p_input > p_input_tpm or p_max > p_output_tpm) then v_first := 'tpm';
  elsif v_tokens > p_tokens_per_day then v_first := 'tokens_per_day';
  elsif v_tokens > p_max_reservation then v_first := 'reservation';
  elsif v_tokens > p_max_in_flight then v_first := 'in_flight';
  end if;
  if v_first is not null then
    return query select false, null::double precision, v_first;
    return;
  end if;

  perform pg_advisory_xact_lock(hashtextextended('app.ai_request_slots:' || v_provider, 0));
  -- Read the clock only once the lock is held: every earlier grant is then in the past.
  v_now := coalesce(p_now, clock_timestamp());
  update app.ai_request_slots set polled_at = v_now where id = p_slot and granted_at is null;
  if not found then
    raise exception 'this lane call was already admitted';
  end if;

  -- Fair order across jobs, as for every other slot: the job granted longest ago goes next.
  select s.job_id into v_next
    from app.ai_request_slots s join app.jobs j on j.id = s.job_id
    where s.provider = v_provider and s.granted_at is null and s.polled_at > v_now - interval '60 seconds'
      and j.status in ('queued', 'running')
    order by j.last_granted_at is not null, j.last_granted_at, s.requested_at
    limit 1;
  if v_next is distinct from v_job then
    return query select false, 1.0::double precision, 'queue'::text;
    return;
  end if;

  select count(*), coalesce(sum(s.input_tokens), 0), coalesce(sum(s.max_tokens), 0)
    into v_open, v_open_in, v_open_out
    from app.ai_request_slots s
    where s.provider = v_provider and s.in_flight and s.granted_at > v_now - interval '10 minutes';

  -- The token limits: one quota for input and output together, or one each; and the day's.
  for c in
    select * from (values
      ('tpm', 'both', p_input_tpm::bigint, v_tokens, interval '60 seconds', p_output_tpm is null),
      ('tpm', 'in', p_input_tpm::bigint, p_input::bigint, interval '60 seconds', p_output_tpm is not null),
      ('tpm', 'out', p_output_tpm::bigint, p_max::bigint, interval '60 seconds', p_output_tpm is not null),
      ('tokens_per_day', 'both', p_tokens_per_day, v_tokens, interval '24 hours', p_tokens_per_day is not null)
    ) as t (name, side, allowed, asked, span, applies)
    where t.applies
  loop
    select coalesce(sum(case c.side when 'in' then s.spent_input when 'out' then s.spent_output
                        else s.spent_input + s.spent_output end), 0)
      into v_used
      from app.ai_request_slots s
      where s.provider = v_provider and s.settled_at > v_now - c.span;
    v_used := v_used
      + case c.side when 'in' then v_open_in when 'out' then v_open_out else v_open_in + v_open_out end;
    if v_used + c.asked > c.allowed then
      -- Until settled charges worth the excess have left the window; a poll if they cannot.
      v_at := null;
      select q.at into v_at
        from (
          select s.settled_at as at,
                 sum(case c.side when 'in' then s.spent_input when 'out' then s.spent_output
                     else s.spent_input + s.spent_output end)
                   over (order by s.settled_at rows between unbounded preceding and current row) as gone
          from app.ai_request_slots s
          where s.provider = v_provider and s.settled_at > v_now - c.span
        ) q
        where q.gone >= v_used + c.asked - c.allowed
        order by q.at
        limit 1;
      v_wait := coalesce(extract(epoch from (v_at + c.span - v_now))::double precision, 1.0);
      v_longest := greatest(coalesce(v_longest, v_wait), v_wait);
      v_first := coalesce(v_first, c.name);
    end if;
  end loop;

  -- Calls a minute, then calls admitted within one second.
  for c in
    select * from (values
      ('rpm', p_rpm, interval '60 seconds'),
      ('burst', p_burst, interval '1 second')
    ) as t (name, allowed, span)
  loop
    v_at := null;
    select s.granted_at into v_at
      from app.ai_request_slots s
      where s.provider = v_provider and s.granted_at > v_now - c.span
      order by s.granted_at desc
      offset c.allowed - 1
      limit 1;
    if v_at is not null then
      v_wait := extract(epoch from (v_at + c.span - v_now))::double precision;
      v_longest := greatest(coalesce(v_longest, v_wait), v_wait);
      v_first := coalesce(v_first, c.name);
    end if;
  end loop;

  if v_open >= p_concurrency then
    v_longest := greatest(coalesce(v_longest, 1.0), 1.0);
    v_first := coalesce(v_first, 'concurrency');
  end if;
  if v_open_in + v_open_out + v_tokens > p_max_in_flight then
    v_longest := greatest(coalesce(v_longest, 1.0), 1.0);
    v_first := coalesce(v_first, 'in_flight');
  end if;
  if v_first is not null then
    return query select false, v_longest, v_first;
    return;
  end if;

  update app.ai_request_slots
    set granted_at = v_now, in_flight = true, input_tokens = p_input, max_tokens = p_max
    where id = p_slot;
  update app.jobs set last_granted_at = v_now where id = v_job;
  return query select true, 0.0::double precision, null::text;
end
$$;

revoke all on function app.ai_lane_admit(uuid, int, int, int, int, bigint, int, int, int, int, int, timestamptz)
  from public, app_api;
grant execute on function app.ai_lane_admit(uuid, int, int, int, int, bigint, int, int, int, int, int, timestamptz)
  to app_worker;

reset lock_timeout;
reset role;
