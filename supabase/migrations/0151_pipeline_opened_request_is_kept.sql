-- 0151 pipeline: the email to the instructing party that the expert opened and has not yet said they
-- sent (screen 08b), so "I've sent it" is still there when they come back. One per case, sealed with
-- the case key; cleared when a request is recorded as sent. The case_processing policies already let
-- the people who may draft one (named expert, assistant) write it.

set role app_migrator;

alter table app.case_processing add column request_draft bytea;

reset role;
