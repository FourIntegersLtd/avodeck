-- 0149 down: the sweep goes; cases it already opened stay open.

set role app_migrator;

drop function app.pipeline_settle_cases(text[]);

reset role;
