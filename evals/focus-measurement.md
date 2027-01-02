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

## The live benchmark

Run once, on 1 January 2027, with the command in PR #524: made-up entries, 10 issues, Bedrock London, Sonnet 4.6. 33 of the 60 calls allowed, $0.7517 of the $10 allowed.

| Entries | Accepted | Latency, median / worst (s) | Input tokens, median / worst | Output tokens, median / worst | Output tokens per entry, median / worst |
| --- | --- | --- | --- | --- | --- |
| 1 | 5 of 5 | 1.9 / 2.1 | 3,181 / 3,199 | 243 / 326 | 243 / 326 |
| 3 | 5 of 5 | 3.4 / 4.1 | 3,451 / 3,564 | 659 / 935 | 220 / 312 |
| 5 | 5 of 5 | 4.9 / 6.5 | 3,704 / 3,876 | 1,120 / 1,615 | 224 / 323 |
| 10 | 5 of 5 | 8.4 / 8.4 | 4,199 / 4,529 | 2,108 / 2,128 | 211 / 213 |

- Eight requests at once: all accepted, none rate limited. No answer was cut off or refused.
- **Haiku 5.5 was not measured.** Its first test call was accepted, then Bedrock refused access (403). The token-count call was refused for both models.
- The worst latency leaves out any request that timed out, a known fault of the command.

**Decision: the production limits stay at their defaults** (`FocusBatchSettings`, `api/app/core/config.py`), and `AI_LIMITER_TPM` stays unset. The defaults allow 814 output tokens for an entry with 10 issues before the margin; the most seen was 326, so no batch is at risk of being cut off. Five requests of each size are too few to justify packing batches tighter, and batches over 10 entries were not tried.

## Reproduce

With a local Supabase and `TEST_DATABASE_*` set as `scripts/local_api_env.sh` and `api/tests/conftest.py` describe, from `api/`:

```
poetry run pytest -q -s tests/repository/test_pipeline_focus_tokens.py -k recorded   # prints case_id=...
DATABASE_URL="$TEST_DATABASE_URL" DATABASE_URL_DIRECT="$TEST_DATABASE_URL_DIRECT" \
  poetry run python -m app.features.pipeline.focus_measure <case_id> --recorded
```

On a real case leave `--recorded` off; a figure that is still missing then reads "not measured".

## The live benchmark (P8)

`make -C api bench-focus` asks the real screening request of the made-up records in the planted bundles and measures what the production limiter and the output cap need. **It costs money and is run only by the person the founder approved.** It uses no database and takes no case.

```
make -C api bench-focus ARGS="--dry-run --price sonnet=IN,OUT --price haiku=IN,OUT --price-source '<where, when>'"
make -C api bench-focus ARGS="--confirm-paid --max-calls 60 --max-usd 10 \
  --price sonnet=IN,OUT --price haiku=IN,OUT --price-source '<where, when>' --out bench.json"
```

- `IN,OUT` are US dollars a million tokens for the model in the cell's region, read from the provider's price page at the time. The command holds no price of its own.
- `--out` is relative to `api/`, must be a new `.json` file, and gets a `.md` table beside it. Both are rewritten after every result.
- Nothing is sent without `--confirm-paid`, past `--max-calls`, or when the spend so far, plus every request in flight at its worst (a token a character of input and the whole output cap), plus the next one, would pass `--max-usd`. A bound reached leaves a report marked partial and exit code 1. So does a run that reached its end with any arm (a model at one number of entries) left unanswered, with a model lost after it had answered, or with nothing measured at all; the report's `incomplete` names what is missing and why.
- Each model has 30 calls at the defaults: a token count probe, one request at a 16,384 output cap, five requests at each of 1, 3, 5 and 10 entries, and a burst of 8 at once past the limiter. `--repeats` and `--issues` change the arms. The output cap and the issues in a request are the job's own (`FOCUS_BATCH_OUTPUT_CAP_TOKENS`, default 8,192; `FOCUS_BATCH_ISSUE_GROUP_SIZE`, default 10), and the limiter is admitted on the job's high estimate (`limiter_estimate_tokens`). At those defaults the job puts at most 8 entries in a call of 10 issues, so the 10-entry arm is a size it would not send.
- The limiter keeps `BEDROCK_RPM_LIMIT` (default 5), `BEDROCK_CONCURRENCY` and `AI_LIMITER_TPM` from `api/.env`, so at the defaults each model takes several minutes.
- Sonnet is `BEDROCK_SONNET_MODEL_ID`. There is no Haiku setting: Haiku runs when an in-region Haiku ID is a model lane's (`BEDROCK_LANE<n>_MODEL_ID`, ADR 0049) and lanes are on (`PIPELINE_LANES`, with that lane's quota settings), since the cell may call a lane's model only then. Set them for this run only if production is not to use lanes. Without a Haiku ID the command says so and runs Sonnet.
- The direct API (ADR 0036) is not measured, whatever `AI_PRIMARY_PROVIDER` says.
- `thinking_tokens` is empty unless the service reports them; Converse names none today, and they are billed inside the output tokens.
- `429` counts only a throttling code or status; other busy answers are counted apart. A request the service refused is counted at no cost, and one that timed out at its worst case. A timeout (the client's read timeout or the model's own) is counted as `timed_out`, and the time until it gave up counts in the median and worst latency. A dropped connection is counted as `dropped`, at its worst cost, and is left out of latency: how soon it dropped says nothing about the model.

### Results

Not run yet.
