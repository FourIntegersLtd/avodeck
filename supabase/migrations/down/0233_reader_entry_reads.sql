-- 0233 down: drop the served-pictures table and put the read-way check back (it fails if an `entry` read exists:
-- the read log is append-only and is never rewritten).
set role app_migrator;
drop table if exists app.page_pictures_served cascade;
alter table app.page_reads drop constraint page_reads_via_check;
alter table app.page_reads add constraint page_reads_via_check check (via in ('page', 'transcript'));
reset role;
