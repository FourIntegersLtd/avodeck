-- Slice C (screen 06, N-004 and N-008). A question the expert added is theirs: its words can be corrected, and it
-- can be taken out again. Taking out is a soft removal (questions are never hard-deleted outside the case purge):
-- the row stays, and a restrictive policy hides it from every reader in the API and the worker. A question that
-- was part of a confirmed set is kept, because what was written about it hangs from it.

alter table app.questions add column removed_at timestamptz;

create policy questions_not_removed on app.questions as restrictive for select to app_api, app_worker
  using (removed_at is null);

-- The guard of 0037, except that a question the expert added may change its words.
create or replace function app.questions_guard() returns trigger
  language plpgsql
  set search_path = ''
as $$
declare
  reopened boolean := false;
begin
  if tg_op = 'INSERT' then
    if new.status <> 'suggested' then
      perform app.refuse('a new question starts suggested');
    end if;
    new.version := 1;
    return new;
  end if;
  if new.case_id is distinct from old.case_id
     or (old.source <> 'expert' and new.text_verbatim is distinct from old.text_verbatim) then
    perform app.refuse('a question keeps its exact words');
  end if;
  if new.source_instruction_version_id is distinct from old.source_instruction_version_id then
    perform app.refuse('a question keeps its source letter');
  end if;
  if new.source is distinct from old.source then
    perform app.refuse('a question keeps its source');
  end if;
  if old.status in ('confirmed', 'edited') and new.status = 'suggested'
     and new.instruction_version_id is distinct from old.instruction_version_id
     and not app.case_ever_served(old.case_id) then
    reopened := coalesce((select v.version_no from app.instruction_versions v where v.id = new.instruction_version_id)
                         > coalesce((select v.version_no from app.instruction_versions v
                                     where v.id = old.instruction_version_id), 0), false);
  end if;
  if new.status is distinct from old.status and not reopened
     and (old.status, new.status) not in (('suggested', 'confirmed'), ('suggested', 'edited')) then
    perform app.refuse(format('question status cannot change from %s to %s', old.status, new.status));
  end if;
  if old.status in ('confirmed', 'edited') and not reopened
     and (new.answer_parts is distinct from old.answer_parts
          or new.outside_expertise_source is distinct from old.outside_expertise_source) then
    perform app.refuse('a confirmed question keeps its answer parts and expertise source');
  end if;
  new.version := old.version + 1;
  new.updated_at := now();
  return new;
end
$$;

create function app.question_remove(p_question uuid) returns boolean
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

revoke execute on function app.question_remove(uuid) from public, app_api, app_worker;
grant execute on function app.question_remove(uuid) to app_api;
