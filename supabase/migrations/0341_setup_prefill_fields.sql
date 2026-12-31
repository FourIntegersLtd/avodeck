-- 0341 setup (slice C): N-018. The letter prefill also suggests the firm, the other side, who the case is about
-- and their date of birth (found by the identifier strip, never by the model). Widens the field list only.

set role app_migrator;

alter table app.prefill_suggestions drop constraint prefill_suggestions_field_check;
alter table app.prefill_suggestions add constraint prefill_suggestions_field_check check (field in
  ('instructing_party_name', 'instructing_party_type', 'party_role', 'due_date',
    'court_track', 'instructing_party_firm', 'other_side_name', 'subject_name', 'subject_date_of_birth'));

reset role;
