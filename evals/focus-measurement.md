# Focused review: what the screening took (P2a)

For the batch sizer (P4a) and the founder's benchmark. Counts, token numbers and timings only. Sources: sixth review D.1, ninth review 6.1 to 6.3, seventh review D.2.

## What is stored

Migration `0183`, written by the `read_focus_entries` job. A write that fails never fails the job.

`focus_job_marks`, one row per job (a rerun is a new job); each mark is written once:

| Mark | Meaning |
|---|---|
| `sorted_at` | The sort this job follows finished (the latest finish among that sort's search records) |
| `first_ai_answer_at` | This job stored its first batch with an answer (an answer whose entry changed meanwhile is not stored, and does not count) |
| `screened_at` | This job ended with every entry it is for answered, out of tries, or with no words. Empty if any is still to ask, or another job is still asking about it |
| `core_graded_at` | Every must-read entry already owed its page a read when `screened_at` was written. Empty otherwise, and when there are none. The AI does not grade these |

`focus_batch_usage`, one row per batch asked:

| Column | Meaning |
|---|---|
| `entries`, `issues` | Entries in the request, and issues asked about in it (all of them: there are no groups of ten yet) |
| `calls` | Answers the kit recorded, a second ask included |
| `input_tokens`, `output_tokens` | Summed over those answers; null with no answer |
| `thinking_tokens` | Always null: no model client reports them, and thinking is switched off |
| `estimated_input_tokens` | Characters of the instructions and request, divided by four, counted once for each answer in `calls`, so that it compares with the billed figure. Null with no answer. Not the pack context or the schema |
| `limiter_wait_ms` | Time waiting for a request slot or for room in the token quota, not the pauses between busy retries |
| `rate_limited` | Sends that failed as busy: a 429, a temporary outage, a timeout or a dropped connection, which all reach the kit as one error. An upper bound on the 429 count, not the count itself |
| `wall_ms` | The whole batch, retries and pauses included |

The report adds `input_factor` (billed input over estimated) and `output_per_entry` / `output_per_issue` (even shares of the batch's output, shown as a range when it does not divide). They are averages, not a figure for any one entry. The request count is `calls` plus `rate_limited`; a send refused for another reason is not counted. On the temporary direct API (ADR 0036, synthetic data only) billed input leaves out cached tokens, so `input_factor` reads low there.

## The numbers ninth review 6.1 to 6.3 name

| Number | On recordings |
|---|---|
| Entries per batch | Measured |
| Issues per request | Measured |
| Requests (batches, calls) | Measured |
| Estimated input tokens | Measured (an estimate by construction) |
| Billed input tokens per request, and the input factor | Not measurable on recordings |
| Output tokens per batch, per entry, per issue | Not measurable on recordings (derivable, but a recording holds no real token count) |
| Output tokens per result row (the bounds of 6.1) | Not measurable on recordings, and not stored per row |
| Thinking tokens | Not measurable on recordings |
| 429 count, limiter wait, latency | Not measurable on recordings |

## The recorded run

There are no recorded T-07d answers for the planted bundles in `evals/gb-eaw/`, so this is the recorded answer the job's tests use, `api/tests/fixtures/t07d/valid.json` (made by hand; two made-up entries, one issue, fixture pack). It shows that the figures are recorded; it says nothing about capacity. It was made before the per-issue contract (prompt `2027-01-01.1`), whose prompt is longer, so the estimate below is of the earlier request.

| job | sorted_at | first_ai_answer_at | screened_at | core_graded_at |
| --- | --- | --- | --- | --- |
| 1 | 2027-01-01T11:06:18.575+00:00 | 2027-01-01T11:06:18.720+00:00 | 2027-01-01T11:06:18.729+00:00 | not measured |

| job | entries | issues | calls | input_tokens | output_tokens | thinking_tokens | estimated_input_tokens | limiter_wait_ms | rate_limited | wall_ms | input_factor | output_per_entry | output_per_issue |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 2 | 1 | 1 | not measurable on recordings | not measurable on recordings | not measurable on recordings | 554 | not measurable on recordings | not measurable on recordings | not measurable on recordings | not measurable on recordings | not measurable on recordings | not measurable on recordings |

The mark times come from a local run with a stand-in model; the gaps between them are not latency figures.

## Reproduce

With a local Supabase and `TEST_DATABASE_*` set as `scripts/local_api_env.sh` and `api/tests/conftest.py` describe, from `api/`:

```
poetry run pytest -q -s tests/repository/test_pipeline_focus_tokens.py -k recorded   # prints case_id=...
DATABASE_URL="$TEST_DATABASE_URL" DATABASE_URL_DIRECT="$TEST_DATABASE_URL_DIRECT" \
  poetry run python -m app.features.pipeline.focus_measure <case_id> --recorded
```

On a real case leave `--recorded` off; a figure that is still missing then reads "not measured".
