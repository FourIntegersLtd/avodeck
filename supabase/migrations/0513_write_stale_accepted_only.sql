-- 0513 write (slice E): only an accepted point goes `stale` when its fact changes, so `stale` always means
-- "was accepted" (app.fact_relied_on, 0237, counts it). Suggested and dismissed points keep their status; the
-- expert cannot accept one while its fact is unchecked. Witness claims are unchanged (0504).

set role app_migrator;

create or replace function app.write_mark_stale() returns trigger
  language plpgsql
  security definer
  set search_path = ''
as $$
begin
  update app.points set status = 'stale'
   where fact_id = new.id and status = 'accepted';
  update app.witness_claims set status = 'stale'
   where case_id = new.case_id and new.id = any (fact_ids) and status <> 'stale';
  return null;
end
$$;

-- Points made stale before this change that were never accepted go back to what they were. The guard does not
-- allow these moves to a person, so it is off for this statement only.
alter table app.points disable trigger points_guard;
update app.points
   set status = case when dismissed_reason is not null then 'dismissed' else 'suggested' end,
       version = version + 1, updated_at = now()
 where status = 'stale' and (dismissed_reason is not null or decided_by is null);
alter table app.points enable trigger points_guard;

reset role;
