-- 0611 report: the worker reads the spot check of the current focus (decision 0039, flag `focus_filter`).
--
-- The "What I reviewed" appendix (built by the worker) and the final check `spot_check_done` say how many entries the
-- expert looked at in the records that did not match the issues, and how they marked them. The reader (slice B) owns
-- `app.focus_spot_checks` and grants the worker nothing, so without this the build and the final check are refused.
-- Select only, for the job's own case; the worker never writes the spot check. Rule 9 (only the named expert marks).

set role app_migrator;

grant select on app.focus_spot_checks to app_worker;

create policy focus_spot_checks_job on app.focus_spot_checks for select to app_worker
  using (case_id = app.current_job_case_id());

reset role;
