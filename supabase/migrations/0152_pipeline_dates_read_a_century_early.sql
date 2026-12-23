-- 0152 pipeline: put right dates stored a century early (N-005).
--
-- A two-digit year used to be read back from the wrong day, so 03/04/24 could be stored as 1924. Where
-- the software chose the century (`printed_century`) and the same day a hundred years later is still not
-- after the day the papers were received, the corrected rule reads the later one. Only suggestions and
-- record entries move: a fact the expert has checked or corrected is theirs and is left as it is.
-- Dates that borrowed their year from a line above are not touched (they cannot be told apart from
-- dates printed in full without reading the sealed words).

set role app_migrator;

with received as (
  select bundle_id, least(current_date, max(coalesce(received_on, created_at::date))) as day
  from app.documents group by bundle_id
)
update app.facts f set event_date = (f.event_date + interval '100 years')::date
from app.cases c join received r on r.bundle_id = c.bundle_id
where c.id = f.case_id and f.status = 'suggested' and f.date_basis = 'printed_century'
  and f.withdrawn_reason is null and (f.event_date + interval '100 years')::date <= r.day;

with received as (
  select bundle_id, least(current_date, max(coalesce(received_on, created_at::date))) as day
  from app.documents group by bundle_id
)
update app.record_entries e set event_date = (e.event_date + interval '100 years')::date
from received r
where r.bundle_id = e.bundle_id and e.date_basis = 'printed_century'
  and (e.event_date + interval '100 years')::date <= r.day;

reset role;
