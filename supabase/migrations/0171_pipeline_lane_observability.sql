-- 0171 pipeline: what the lanes did with each page (decision 0049, work package P1f), and the lane and sweep stages
-- of the stage timings. One `page_stage_results` row for the page (`extract` or `extract_failed`) and one for each
-- lane that was asked (`lane<n>` or `lane<n>_failed`). Every new column is a number, a value of a closed list, an id
-- or a word id: none can hold page text (rule 6). The table's existing grants, policies and purge cover them.

set role app_migrator;
set lock_timeout = '3s';

create type app.lane_action as enum ('accept', 'escalate', 'stop');
create type app.lane_reason as enum (
  'refused_value', 'rejected_share', 'coverage', 'refused_with_candidates', 'truncated', 'schema', 'provider_error',
  'unresolved', 'risk', 'qa_sample', 'refused');
create type app.lane_reason_group as enum ('check_failure', 'risk', 'qa', 'sweep');

alter table app.page_stage_results
  add column lane smallint,
  add column action app.lane_action,
  add column reasons app.lane_reason[],
  add column reason_groups app.lane_reason_group[],
  add column facts integer,
  add column added integer,
  add column regions_raised integer,
  add column regions_open integer,
  add column sweep_recovered integer,
  add column sweep_answer_ids uuid[],
  add column flagged_word_ids text[],
  add column failed boolean,
  add column lane_reached smallint,
  add constraint page_stage_results_lane_check check (lane between 1 and 3 and lane_reached between 0 and 3)
    not valid,
  add constraint page_stage_results_counts_check
    check (least(facts, added, regions_raised, regions_open, sweep_recovered) >= 0) not valid,
  add constraint page_stage_results_flagged_check check (app.are_word_ids(to_jsonb(flagged_word_ids))) not valid;

alter table app.stage_timings
  drop constraint stage_timings_stage_check,
  add constraint stage_timings_stage_check
    check (stage in ('split', 'ocr', 'sort', 'duplicates', 'missing', 'embed', 'lane1', 'lane2', 'lane3', 'sweep'))
    not valid;

-- A new reading of a page's words (or a new extraction the expert asked for) supersedes what was stored for the old
-- one without touching it (the table stays append-only): the page counts its readings, each result row names the one
-- it belongs to, and only the current one is looked at.
alter table app.pages add column reading smallint not null default 1;
alter table app.page_stage_results
  add column reading smallint not null default 1,
  drop constraint page_stage_results_page_id_stage_stage_version_key,
  add constraint page_stage_results_page_stage_reading_key unique (page_id, stage, stage_version, reading);

-- The entry a fact was read under, when that is the page's first: linking over a page break moves `entry_anchor`, and
-- is worked out again from this each time. A word id, like `entry_anchor`.
alter table app.facts
  add column opening_anchor text,
  add constraint facts_opening_anchor_check check (app.is_word_id(opening_anchor)) not valid;

reset lock_timeout;
reset role;
