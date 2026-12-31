-- Slice C (screen 06). A question with the expert's opinion or range note on it (slice E's tables, only read here)
-- is kept: hiding it would hide their words while a draft built from them could still be signed.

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
  -- the row lock above holds back a first opinion or range note (their foreign key) until this is decided
  if exists (select 1 from app.opinions o where o.question_id = p_question)
     or exists (select 1 from app.range_notes r where r.question_id = p_question) then
    perform app.refuse('question_has_writing');
  end if;
  update app.questions set removed_at = now() where id = p_question;
  update app.questions set number = number - 1
    where case_id = q.case_id and number > q.number and removed_at is null;
  return true;
end
$$;

