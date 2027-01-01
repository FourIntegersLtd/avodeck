-- 0169 down: the obligation ledger goes. Run after 0170 down.

set role app_migrator;

drop table if exists app.page_review_dispositions;
drop table if exists app.page_review_obligation_transfers;
drop table if exists app.page_review_obligations;
drop function if exists app.page_review_disposition_allowed();
drop function if exists app.page_review_append_only();

reset role;
