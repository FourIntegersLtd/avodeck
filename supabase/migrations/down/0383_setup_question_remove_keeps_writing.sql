-- The function as 0382 made it.

create or replace function app.question_remove(p_question uuid) returns boolean
  language plpgsql
  security definer
  set search_path = ''
as $$
declare
  q record;
begin
  select case_id, number, source, created_at into q from app.questions
    where id = p_question and removed_at is null for update;
  if not found or q.source <> 'expert' or not app.can_access_case(q.case_id, 'question.confirm') then
    return false;
  end if;
  if exists (select 1 from app.instruction_versions v
             where v.case_id = q.case_id and v.locked_at >= q.created_at) then
    return false;
  end if;
  update app.questions set removed_at = now() where id = p_question;
  update app.questions set number = number - 1
    where case_id = q.case_id and number > q.number and removed_at is null;
  return true;
end
$$;
