# Focused review: bundles with planted hard cases

One file per topic key in the specialty pack (decision 0048, point 10). Each is a list of invented record entries for one issue: some are **planted** (they bear on the issue and are hard to find) and the rest are ordinary. A search is tested by whether it raises the planted rows assigned to it.

**What this proves.** That known kinds of hard case, planted on purpose, are handled. It never gives a miss rate, a recall figure or any other claim about real records. Report raises and misses as counts and row ids, never as a percentage.

## Format

Schema: `evals/schema/focus_bundle.schema.json`. Checks: `api/tests/unit/test_foundation_eval_focus_bundles.py`. The row extends the shape of `api/tests/fixtures/focus/recall_bundle.json`. A small twin in the fixture pack's made-up words is at `api/tests/fixtures/focus/zz_alpha_topic.json`.

The file holds `topic`, `pack`, `issue_text` (the issue as an instruction letter would put it), `period` (`start`, `end`) and `entries`.

| Field | Rows | Meaning |
|---|---|---|
| `id` | all | Unique across every bundle: `crc-p01` is planted, `crc-n001` is irrelevant. Never reused |
| `kind`, `source_type` | all | Entry kind and source type, as keys of the pack |
| `event_date` | all | Date of the entry, or null |
| `text` | all | The words on the page |
| `planted` | all | True when the entry bears on the issue |
| `core` | all | True when the expert must read it anyway: dated inside the period, undated, or a kind or source the pack always shows. A test recomputes it from the pack |
| `hard_case` | planted | One of the twelve kinds below |
| `must_raise` | planted | Every route that must raise the row: `words`, `codes`, `meaning`, `rules`, `ai_read` |
| `mention` | planted | The label expected on the mention: `none`, `negated`, `historical`, `family` |
| `relevant_words` | planted | The exact words in `text` that carry the relevance |
| `ocr_confidence`, `handwriting` | some planted | Set on poor scans. Handwriting, or a confidence below the pack's floor, makes a row unreadable |
| `lookalike` | irrelevant | True when it shares words with the topic but does not bear on the issue |

## How routes were assigned

By the kind of hard case, before looking at what any search does:

| Hard case | Routes |
|---|---|
| `abnormal_result_no_comment`, `drug_implies_issue`, `missed_appointment` | `rules` |
| `relevant_negative`, `abbreviation`, `old_outside_period`, `family_or_past_history` | `words` |
| `mixed_page`, `different_wording` | `meaning` |
| `code_only` | `codes` only |
| `misspelling`, `poor_scan` | `ai_read` only |

- Every planted row that is readable and outside the core also has `ai_read`, except `code_only`. For `ai_read` the assignment means "raises it when given it", because in use it is only given rows no other route raised.
- A `must_raise` of `[]` appears only on rows that are core or unreadable. Those are shown to the expert whatever the searches do.
- `code_only` rows use invented codes (`ZZ`, a letter, three digits), not from any code list. The launch pack has no licensed list, so the harness must supply these codes itself.

## Size

Six main topics (`colorectal_cancer`, `sepsis`, `opiate_dependence`, `ischaemic_heart_disease`, `cauda_equina`, `pulmonary_embolism`) have 36 planted rows, three of each kind, and 154 irrelevant rows: 40 lookalikes written for the topic and 114 ordinary entries. The other topics have 12 planted rows, one of each kind, and 20 irrelevant rows: 8 lookalikes and 12 ordinary entries. The ordinary entries come from one shared list of 114, so the same text appears in several files with different ids and dates. Do not add them up across topics as if they were separate evidence.

## Running it

`make eval-focus` (`api/app/evals/focus_routes.py`) runs each search over every bundle through the product's own scoring: no network, no paid model, no database. A search that is not built, or has nothing to run on, is listed as not run. `BASELINE.md` is the position before Stage 3, and again with the codes, meaning and rules searches.

`vectors.npz` holds the vectors of every row and of each question the meaning search asks, made once by the pinned local model. A row or pack word changed since has no vector, so run `make -C api eval-focus-vectors` and commit the file.

## Rules

1. **Independence.** Whoever writes these rows does not write the pack's words, questions, rules or codes, and does not read them to shape the wording. Whoever writes the pack does not copy wording from here to make a row pass.
2. **Frozen when Stage 3 starts.** Rows may be added. Removing or changing one needs a stated reason in the commit message and in the list below.
3. **Invented only.** No real person, place, number or record. Named people and places come from the short list in the test.
4. **A miss is a finding.** Fix the search or record the miss; do not reword the row.

## Answers for the AI read

`ai_read/<topic>.json` beside the bundles holds the model's own answers, so the harness never calls a model: `{"model_id", "prompt_version", "batches": [{"rows": [row ids in the order sent], "answer": {...}}]}`. They go through the product's own checks, and answers to another version of the prompt are not used. **There are none yet**, so the search is listed as not run. Only a real model's answers may be stored here, and making them costs money: ask first. Never write one by hand.

## Changes since the freeze

None. The bundles are not frozen yet.
