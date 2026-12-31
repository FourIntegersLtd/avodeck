-- 0162 down: the withdrawn repeats stay withdrawn (a rejected fact does not become a suggestion again); their reason
-- becomes `replaced`, the nearest one the rule before 0161 knows.

set role app_migrator;

update app.facts set withdrawn_reason = 'replaced' where withdrawn_reason = 'duplicate';

reset role;
