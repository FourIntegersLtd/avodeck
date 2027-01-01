-- Down 0171. Rows of the new stages go first, so the older check can be put back.

set role app_migrator;

delete from app.stage_timings where stage in ('lane1', 'lane2', 'lane3', 'sweep');
alter table app.stage_timings
  drop constraint stage_timings_stage_check,
  add constraint stage_timings_stage_check
    check (stage in ('split', 'ocr', 'sort', 'duplicates', 'missing', 'embed'));
delete from app.page_stage_results r using app.page_stage_results later
 where later.page_id = r.page_id and later.stage = r.stage and later.stage_version = r.stage_version
   and later.reading > r.reading;
alter table app.page_stage_results
  drop constraint if exists page_stage_results_page_stage_reading_key,
  add constraint page_stage_results_page_id_stage_stage_version_key unique (page_id, stage, stage_version),
  drop column if exists reading,
  drop constraint if exists page_stage_results_lane_check,
  drop constraint if exists page_stage_results_counts_check,
  drop constraint if exists page_stage_results_flagged_check,
  drop column if exists lane,
  drop column if exists action,
  drop column if exists reasons,
  drop column if exists reason_groups,
  drop column if exists facts,
  drop column if exists added,
  drop column if exists regions_raised,
  drop column if exists regions_open,
  drop column if exists sweep_recovered,
  drop column if exists sweep_answer_ids,
  drop column if exists flagged_word_ids,
  drop column if exists failed,
  drop column if exists lane_reached;
alter table app.pages drop column if exists reading;
alter table app.facts drop column if exists opening_anchor;
drop type if exists app.lane_action;
drop type if exists app.lane_reason;
drop type if exists app.lane_reason_group;

reset role;
