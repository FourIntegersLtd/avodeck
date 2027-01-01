-- Down 0386: one row for each issue and word again, without the term model's attributes. Where a word has a row
-- under more than one topic, one is kept: a ticked one first, then the first stored.
set role app_migrator;

delete from app.focus_terms where id in (
  select id from (
    select id, row_number() over (
      partition by issue_id, lower(term) order by (status = 'accepted') desc, created_at, id) as n
    from app.focus_terms
  ) ranked where ranked.n > 1
);

drop index if exists app.focus_terms_issue_topic_term;
create unique index if not exists focus_terms_issue_term on app.focus_terms (issue_id, lower(term));

create or replace function app.focus_terms_guard() returns trigger
  language plpgsql
  set search_path = ''
as $$
begin
  if tg_op = 'INSERT' then
    if new.origin = 'expert' then
      new.status := 'accepted';
    elsif new.status <> 'suggested' then
      perform app.refuse('a suggested term starts suggested');
    end if;
    new.version := 1;
    return new;
  end if;
  if new.case_id is distinct from old.case_id or new.issue_id is distinct from old.issue_id
     or new.term is distinct from old.term or new.origin is distinct from old.origin
     or new.pack_topic_key is distinct from old.pack_topic_key then
    perform app.refuse('a term keeps its words, its issue and where it came from');
  end if;
  if new.status is distinct from old.status and (old.status, new.status) not in (
       ('suggested', 'accepted'), ('suggested', 'removed'), ('accepted', 'removed'), ('removed', 'accepted')) then
    perform app.refuse(format('term status cannot change from %s to %s', old.status, new.status));
  end if;
  new.version := old.version + 1;
  new.updated_at := now();
  return new;
end
$$;

alter table app.focus_terms drop column if exists enabled_by_expert;
alter table app.focus_terms drop column if exists auto;
alter table app.focus_terms drop column if exists strength;
alter table app.focus_terms drop column if exists strength_conditions;
alter table app.focus_terms drop column if exists guards;

reset role;
