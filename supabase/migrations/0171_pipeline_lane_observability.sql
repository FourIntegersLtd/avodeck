-- 0171 pipeline: what the lanes did with each page (decision 0049, work package P1f), and the lane and sweep stages
-- of the stage timings. `report` holds counts, closed codes, lane numbers, ids and word ids only, never page text
-- (rule 6). The column is covered by the table's existing grants, policies and purge.

set role app_migrator;
set lock_timeout = '3s';

alter table app.page_stage_results
  add column report jsonb,
  add constraint page_stage_results_report_check check (jsonb_typeof(report) = 'object') not valid;

alter table app.stage_timings
  drop constraint stage_timings_stage_check,
  add constraint stage_timings_stage_check
    check (stage in ('split', 'ocr', 'sort', 'duplicates', 'missing', 'embed', 'lane1', 'lane2', 'lane3', 'sweep'))
    not valid;

reset lock_timeout;
reset role;
