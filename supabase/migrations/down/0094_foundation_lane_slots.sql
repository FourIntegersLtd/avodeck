-- Undo 0094: no lane quota; slots are for Bedrock, the direct Anthropic API and Azure OCR only.
set role app_migrator;

drop function if exists app.ai_lane_admit(uuid, int, int, int, int, bigint, int, int, int, int, int, timestamptz);
delete from app.ai_request_slots where provider in ('lane1', 'lane2', 'lane3');
drop index if exists app.ai_request_slots_settled;
drop index if exists app.ai_request_slots_waiting;
alter table app.ai_request_slots
  drop column if exists polled_at,
  drop column if exists input_tokens,
  drop column if exists max_tokens,
  drop column if exists spent_input,
  drop column if exists spent_output,
  drop column if exists settled_at;
alter table app.ai_request_slots drop constraint if exists ai_request_slots_provider_known;
alter table app.ai_request_slots
  add constraint ai_request_slots_provider_known check (provider in ('bedrock', 'anthropic', 'azure_ocr'));

reset role;
