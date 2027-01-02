# P1e. Pack additions for lanes, sweep and merge

Branch `slice/0-lane-packs`. Act as foundation-owner (`.claude/agents/foundation-owner.md`).

## Goal
Give the packs the slots that decision 0049 says belong to them: identity fields, span shapes, the risk list, sweep vocabularies, context patterns and clause splitting. Four later packages read these slots, so the names and shapes below are a contract: build them exactly as written.

## Read first
- `docs/decisions/0049-escalation-by-verification.md`: "1. The model points, the server reads", "2. Cheap first, escalate on verification" (the risk list), "3. The recall sweep", "4. Merge, never replace" (rule 1's starting lists).
- `docs/architecture.md`: sections 3.2, 3.5 and 3.7. `packs/README.md`, `packs/schema/README.md`.
- `evals/miss-profile.md`: the largest causes and any signal it could not compute for want of pack data.
- `api/app/core/packs.py`: `REQUIRED`, `OPTIONAL`, `_validate`, `MergedPack._check_kinds`, `MergedPack.prompt_context`.

## Files you may change
- `packs/specialty/general-practice/`, `packs/overlay/gb-eaw/general-practice/`, `packs/_fixtures/specialty/`, `packs/_fixtures/overlay/`, `packs/schema/`
- `api/app/core/packs.py`; new `api/app/core/pack_extraction.py`
- new `api/tests/unit/test_foundation_packs_extraction*.py`
- `docs/architecture.md`: only the list of pack files in section 3

Every other path is off limits. Do not touch pipeline code, prompts or `facts.yaml` fields: a new field would change what the model is asked for.

## Build
1. A new pack file, `extraction.yaml`, allowed in the specialty and overlay layers, with schema `packs/schema/extraction.schema.json` (`additionalProperties: false` throughout). It is optional. Where a specialty has it, the merged pack must hold every slot below. Overlay lists add to specialty lists.

```yaml
identity_fields:            # every key in fact_kinds; fields of that kind, at least one each
  prescription: [drug, dose, date, repeat]
mandatory_fields:           # every key in fact_kinds; a fact without one is incomplete
  prescription: [drug]
value_is_not_a_span: []     # "kind.field" entries; none today
span_shapes:                # "kind.field": has_number | date_like | words
  prescription.dose: has_number
high_stakes:                # the risk list; `sample_rate` is from 0 to 1
  - {kind: prescription, sample_rate: 0.1}
action_kinds: [referral]    # kinds the evaluation counts as clinical actions
clause_splitters: ["and then", ";"]      # literal text, never a regular expression
sweep:
  terms:                    # class: words or phrases, matched on whole words, case ignored
    drug: []
    dose_unit: []
    frequency: []
    investigation: []
    procedure: []
    result_unit: []
    result_flag: []
    action: []
    referral: []
    alert: []
    symptom: []
    diagnosis: []
    examination: []
    history: []
    treatment_decision: []
    safety_netting: []
    consent: []
    hospital_event: []
    conclusion: []
    follow_up: []
  kinds: {drug: [prescription]}          # each class: the fact kinds it may signal
  not_a_fact: {administrative: [], allergy_list: [], past_medication_list: [], furniture: []}
context:                    # feature: value: cue words
  polarity: {negated: []}
  temporality: {historical: [], planned: []}
  attribution: {relative: [], third_party: []}
  action_status: {requested: [], done: [], declined: [], considered: [], not_indicated: []}
```

2. `pack_extraction.py`: a frozen dataclass `ExtractionRules` holding these slots as tuples and mappings, built once. `MergedPack.extraction_rules()` returns it, and raises `PackError` naming the specialty when the file is absent.
3. Checks when the pack loads, each raising `PackError` with the file and key: an unknown kind or field; a kind missing from `identity_fields` or `mandatory_fields`; a class in `terms` missing from `kinds`; `date_like` on a field that is not a date; a sample rate outside 0 to 1; an empty class in a merged specialty that has the file.
4. Launch content. Identity fields start from rule 4's lists, cut down to fields `facts.yaml` has. In the PR, list every field rule 4 names that `facts.yaml` lacks. High stakes: prescription, result, referral, and the kinds holding clinical actions. Terms: plain general-practice vocabulary in UK spelling, with common abbreviations. Country-specific terms go in the overlay. Write it from general knowledge. **Never build or trim a list by looking at `evals/**/expected/`, the recordings or the generator's word lists**: that would make the evaluation measure itself. Do not copy a licensed drug dictionary; common generic names are enough. Mark the file "clinical adviser to confirm", as `drug_monitoring.yaml` does.
5. Fixture content: every slot filled with `zz` words for `zz-specialty`, using its own kinds. Leave `zz-coded` without the file, to prove it is optional.
6. Bump `version` in each changed pack's `pack.yaml`.

## Tests to write first
In `api/tests/unit/test_foundation_packs_extraction.py`:
- `test_the_launch_pack_and_the_fixture_pack_both_fill_every_slot`
- `test_a_specialty_without_the_file_loads_and_says_so_when_asked`
- `test_each_bad_entry_is_refused_with_the_file_and_key` (one case per check in step 3)
- `test_the_overlay_adds_to_the_specialty_lists`
- `test_every_fact_kind_has_identity_and_mandatory_fields`
- `test_the_new_slots_never_reach_a_prompt` (`prompt_context()` is the same with and without the file)

## Acceptance check
The core guard tests pass under the fixture packs (rule 11), `make -C api packs` passes, and `make lint` and `make check-spec` pass.

## AGENTS.md rules that matter most here
1 (no opinion), 2 (provenance), 11 (nothing hard-coded).

## Rules for this session

- Work only on the branch named above, created from `origin/build/pipeline-v4`. Use the `tdd-feature` skill.
- **Test first.** Write the tests, run them and see them fail for the right reason, and commit as `test(foundation): …`. Then write the smallest code that passes and commit as `feat(foundation): …`. Never edit a test to make it pass. If a test looks wrong, stop and say why in the PR.
- Test against recorded answers, never a live model call. Do not run `make eval`, and never pass `--confirm-paid`.
- Never read `.env` files or secrets, commit `supabase/config.toml`, force push, or run tests against ports 55322 or 56322. For a local database follow `scripts/local_api_env.sh`.
- Do not merge. Commit small, push, open a **draft** PR to `build/pipeline-v4` with `docs/spec/reviewer-checklist.md` copied in and ticked, then report the PR number.
- If something cannot be done as written, do the rest and say exactly what is missing in the PR. Never report a number you did not measure.
