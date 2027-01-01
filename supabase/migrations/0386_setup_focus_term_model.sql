-- 0386 setup: the term model of the records search (P3a).
-- A search word is now one row for each issue, topic and word: a word two topics share is two rows, each with the
-- attributes its own topic gives it. The pack's attributes (`auto`, `strength`, `strength_conditions`, `guards`)
-- and the topic never change after insert. The expert's own words are `weak`, with no guards or conditions.
-- `enabled_by_expert` is the tick, read from `status`, so there is no second thing to write. No strength is computed
-- across topics. RLS and grants are unchanged. Safe to run again.

set role app_migrator;

alter table app.focus_terms add column if not exists auto boolean not null default false;
alter table app.focus_terms add column if not exists strength text not null default 'moderate'
  constraint focus_terms_strength check (strength in ('strong', 'moderate', 'weak'));
-- No column default from here on: the guard below gives a row that names none the one for its origin.
alter table app.focus_terms alter column strength drop default;
alter table app.focus_terms add column if not exists strength_conditions jsonb not null default '{}'
  constraint focus_terms_strength_conditions check (jsonb_typeof(strength_conditions) = 'object');
alter table app.focus_terms add column if not exists guards jsonb not null default '{}'
  constraint focus_terms_guards check (jsonb_typeof(guards) = 'object');
alter table app.focus_terms add column if not exists enabled_by_expert boolean
  generated always as (status = 'accepted') stored;

-- The backfill is not a change anyone made, so it does not move a row's version.
alter table app.focus_terms disable trigger focus_terms_guard;
update app.focus_terms set strength = 'weak' where origin = 'expert' and strength <> 'weak';
alter table app.focus_terms enable trigger focus_terms_guard;

drop index if exists app.focus_terms_issue_term;
create unique index if not exists focus_terms_issue_topic_term
  on app.focus_terms (issue_id, coalesce(pack_topic_key, ''), lower(term));

create or replace function app.focus_terms_guard() returns trigger
  language plpgsql
  set search_path = ''
as $$
begin
  if tg_op = 'INSERT' then
    if new.strength is null then
      new.strength := case when new.origin = 'expert' then 'weak' else 'moderate' end;
    end if;
    if new.origin = 'expert' then
      if new.strength <> 'weak' or new.auto or new.guards <> '{}'::jsonb
         or new.strength_conditions <> '{}'::jsonb then
        perform app.refuse('the expert''s own word is weak, with no guards or conditions');
      end if;
      new.status := 'accepted';
    elsif new.status <> 'suggested' then
      perform app.refuse('a suggested term starts suggested');
    end if;
    new.version := 1;
    return new;
  end if;
  if new.case_id is distinct from old.case_id or new.issue_id is distinct from old.issue_id
     or new.term is distinct from old.term or new.origin is distinct from old.origin
     or new.pack_topic_key is distinct from old.pack_topic_key or new.auto is distinct from old.auto
     or new.strength is distinct from old.strength
     or new.strength_conditions is distinct from old.strength_conditions
     or new.guards is distinct from old.guards then
    perform app.refuse('a term keeps its words, its issue, where it came from and what the pack says of it');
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

reset role;
