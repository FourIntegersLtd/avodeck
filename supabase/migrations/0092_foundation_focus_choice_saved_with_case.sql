-- 0092 foundation: whether focused review is on is saved on each case when the case is made (decision 0039, amended
-- 2026-12-25; finding BLOCKS-002). Until now a case with no row in `focus_case_choices` followed the named expert's
-- account default (`people.focus_review_default`) for ever, so flipping "Focus on the issues in my new cases" changed
-- cases already under way, and a rebuilt report lost "What I reviewed".
-- * A trigger writes the row with the case, whichever way the case is made (`POST /cases`, a replacement case): the
--   named expert's default at that moment, in the named expert's name. It is a definer because an assistant may make a
--   case for an expert, and may neither read that expert's default nor write the choice.
-- * Every case without a row takes what it resolves to today, which is the same default. The staff flag stays apart:
--   it is still the kill switch above the row, so its state now is not written into any case. A deleted case is left
--   alone: its rows are gone for good.
-- * The case's own switch (0087) is then the only thing that changes the row. Safe to run again.

set role app_migrator;

create or replace function app.focus_choice_with_case() returns trigger
  language plpgsql
  security definer
  set search_path = ''
as $$
begin
  insert into app.focus_case_choices (case_id, enabled, set_by)
  select new.id, p.focus_review_default, p.id from app.people p where p.id = new.named_expert_id
  on conflict (case_id) do nothing;
  return null;
end
$$;
revoke all on function app.focus_choice_with_case() from public;

create or replace trigger focus_choice_with_case after insert on app.cases
  for each row execute function app.focus_choice_with_case();

insert into app.focus_case_choices (case_id, enabled, set_by)
select c.id, p.focus_review_default, p.id
  from app.cases c join app.people p on p.id = c.named_expert_id
 where c.status <> 'deleted'
on conflict (case_id) do nothing;

reset role;
