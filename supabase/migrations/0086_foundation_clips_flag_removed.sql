-- 0086 foundation: the `clips` flag is removed (decision 0040, founder's decision of 2026-11-17). Clips are always on
-- for everyone, so every `clips` row goes, whatever its scope. 0085 stays as it was; `app.case_expert_flag` stays.
-- Safe to run again.

set role app_migrator;

delete from app.feature_flags where key = 'clips';

reset role;
