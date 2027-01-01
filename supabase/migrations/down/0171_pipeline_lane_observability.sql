-- Down 0171. Rows of the new stages go first, so the older check can be put back.

set role app_migrator;

delete from app.stage_timings where stage in ('lane1', 'lane2', 'lane3', 'sweep');
alter table app.stage_timings
  drop constraint stage_timings_stage_check,
  add constraint stage_timings_stage_check
    check (stage in ('split', 'ocr', 'sort', 'duplicates', 'missing', 'embed'));
alter table app.page_stage_results
  drop constraint if exists page_stage_results_report_check,
  drop column if exists report;

reset role;
