-- 0241 down: nothing to undo. The repair changed data only, and putting the wrong checks back would let a report
-- cite facts nobody accepted. The rows it added to the check log are kept (the log is append-only).

select 1;
