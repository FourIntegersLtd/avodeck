-- Down for 0341 setup: removes the suggestions of the added fields, then narrows the field list again.
set role app_migrator;

delete from app.prefill_suggestions where field not in
  ('instructing_party_name', 'instructing_party_type', 'party_role', 'due_date',
    'court_track');
alter table app.prefill_suggestions drop constraint prefill_suggestions_field_check;
alter table app.prefill_suggestions add constraint prefill_suggestions_field_check check (field in
  ('instructing_party_name', 'instructing_party_type', 'party_role', 'due_date',
    'court_track'));

reset role;
