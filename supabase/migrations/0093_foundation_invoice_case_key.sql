-- 0093 foundation: whoever may record an invoice's payment may read the case's key (rule 9, ADR 0013).
--
-- An organisation owner or admin who is not on the case may open and send its invoices (permissions:
-- `invoice.record_payment`, `invoice.send`), and an invoice's PDF is sealed under the case key, which only
-- `case.view_content` could read. The request answered 500 unless the key was already in the process's memory.
-- The key opens nothing by itself: every table of case content still asks for `case.view_content`.

set role app_migrator;
set lock_timeout = '3s';

drop policy case_keys_view on app.case_keys;
create policy case_keys_view on app.case_keys for select to app_api
  using (case_id in (select app.accessible_case_ids('case.view_content'))
         or case_id in (select app.accessible_case_ids('invoice.record_payment')));

reset lock_timeout;
reset role;
