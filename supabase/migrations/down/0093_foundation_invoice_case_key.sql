-- Back to before 0093: only `case.view_content` reads the case key (the form 9000 gave the policy).
set role app_migrator;
set lock_timeout = '3s';
drop policy case_keys_view on app.case_keys;
create policy case_keys_view on app.case_keys for select to app_api
  using (case_id in (select app.accessible_case_ids('case.view_content')));
reset lock_timeout;
reset role;
