-- 0342 setup (slice C): R4-11 (rule 7). The model is no longer asked who the case is about, so the letter
-- suggests neither their name nor their date of birth. Stored ones are deleted and the field list narrows.

set role app_migrator;

delete from app.prefill_suggestions where field in ('subject_name', 'subject_date_of_birth');
alter table app.prefill_suggestions drop constraint prefill_suggestions_field_check;
alter table app.prefill_suggestions add constraint prefill_suggestions_field_check check (field in
  ('instructing_party_name', 'instructing_party_type', 'party_role', 'due_date',
    'court_track', 'instructing_party_firm', 'other_side_name'));

reset role;
