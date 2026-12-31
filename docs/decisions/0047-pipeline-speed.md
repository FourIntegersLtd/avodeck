# 0047 Pipeline speed: where the time goes and the order we remove it

Date: 2026-12-23 · Status: proposed (work in progress; tables are filled in as each group is measured) · Decided by: the founder · Builds on: ADR 0036 (direct provider, temporary), ADR 0037 (capacity plan), ADR 0038 (page-batch jobs), rules 2, 3, 5, 6, 7 and 11

**Problem.** A 39-page bundle takes about 16 minutes on production (25 seconds a page). The aim is 1,000 pages ready to read in 1 to 2 minutes, with no accuracy metric lower than before. Nothing had been measured: the step timing lines in `steplog.py` are written at INFO, which the production worker did not emit.

Every number below is marked **production** (read from the live worker log), **local** (scratch stack, recorded answers, so our own code only) or **modelled**.

## Baseline

One 39-page synthetic run, production, 22 Dec 2026, 21:53:07 to 22:07:54 (14 min 47 s). Read from the timestamps of warning lines, so step edges are approximate until the step lines are live.

| Window | Seconds | Share | What |
|---|---|---|---|
| 21:53:07 to 21:55:48 | up to 161 | 18% | scan, split, render, reading (edges not visible) |
| 21:55:48 to about 22:00:46 | about 298 | 34% | extraction; one call takes about 80 s for about 7,000 output tokens (3 pages) |
| 22:00:46 to 22:02:06 | 80 | 9% | not yet known |
| 22:02:06 to 22:04:22 | 136 | 15% | copies: the picture hash crashed on all 39 pages, one every 3.6 s |
| 22:04:22 to 22:05:42 | 80 | 9% | not yet known |
| 22:05:42 to 22:07:54 | 132 | 15% | the same 39 crashes a second time |

Causes found (production evidence, code read):

1. The picture hash crashes in the sandbox child on every page (`service.py` `_duplicates`), about 3.6 s each, twice a run. No picture hash is stored, so re-scanned copies are not matched by picture on production. This is an accuracy fault as well as 30% of the run.
2. Model calls in flight are limited by the worker's database pool, not by the provider: `min(50, WORKER_DB_POOL_MAX - 2)` is 4 with the pool at 6. Thirteen calls, four at a time, 80 s each, is about 4.5 minutes.
3. The direct API refuses the strict form of the extraction schema, so every call is sent without it; answers then carry fact kinds that are not on the list, fail the check and are asked again (80 s each; one batch failed twice).
4. Steps run strictly one after another; no extraction starts until every page has been read.

Accuracy baseline: the recorded 900-page acceptance run (`RUN_SLOW=1 pytest tests/repository/test_pipeline_acceptance.py`). `make eval` is a stub today and returns "needs cloud accounts". The founder decided on 23 Dec 2026 that paid live runs are not part of testing, so a change that alters what is sent to a model cannot be proved here: it ships behind a setting that stays off until a live run is approved.

## The floor (modelled, with vendor figures as read on 23 Dec 2026)

- **Reading (Azure Document Intelligence, S0):** 15 submits a second by default, so 1,000 one-page submits take at least 67 s, plus one call's latency (median about 4 to 5 s). About 1.5 minutes. Faster needs a quota rise.
- **Extraction:** about 2,300 output tokens a page at about 87 tokens a second is about 26 s a page and 2.3 million output tokens for 1,000 pages. Two minutes needs about 220 calls in flight and 1.15 million output tokens a minute.
  - Direct API: the code allows 50 in flight, which is about 9 minutes whatever the pages per call. The provider's published output limits for this model class are 400,000, 1 million and 2 million tokens a minute by tier; ADR 0036 records the organisation as on the top tier, which would allow about 1.2 to 2.5 minutes if the in-flight limit were raised and the ramp agreed. Not yet confirmed for this model.
  - Bedrock London, in-region: 5 requests a minute by default on our account, so hours. Output counts five to ten times against the token quota, and each request reserves its whole `max_tokens`. Provisioned throughput is not offered for current models in London. This route needs a quota rise before any real bundle.
- **So:** every fact for 1,000 pages in 1 to 2 minutes is not reachable on Bedrock London without a large quota rise, and on the direct route only with the in-flight limit raised. "Ready to read in about 2 minutes, facts arriving behind" is reachable on both, because blind read (rule 3) already hides a page's facts until the page is read.

## Candidates

Saving is for 39 pages / 1,000 pages. Risk is to accuracy.

| # | Change | Saving | Risk | Cost | Rule touched | Owner |
|---|---|---|---|---|---|---|
| 0.1 | Step timing lines reach the worker log | none (measurement) | none | none | 6 | foundation |
| a1 | Picture hash no longer crashes; a failed hash is not retried in the run | 4.5 min / about 2 h | none (restores matching) | none | none | pipeline |
| a2 | Model calls in flight follow the provider limit, not the pool | 3.5 min / large | none | none | none | pipeline, foundation |
| a3 | Strict schema accepted (same fields and lists) | 1 to 2 min / fewer re-asks | needs proof (request changes) | none | 1 | foundation |
| a4 | The two 80 s windows | up to 2.5 min | none if idle | none | none | pipeline |
| a5 | One thread hop per page for word encryption; shorter first poll on reading | seconds / minutes | none | none | none | pipeline, foundation |
| a6 | Page-batch jobs on (ADR 0038), slots and replicas raised | none / main lever | none | Railway spend | none | lead |
| b1 | Case opens for reading when numbering and reading are done | wait falls to the reading time | needs proof (ordering, blind read) | none | 3 | pipeline, reader, setup |
| b2 | Extraction starts per batch as its reading finishes | overlap of two steps | needs proof (neighbour pages) | none | 2 | pipeline |
| b3 | Prompt caching of the shared prompt and pack context | input quota and cost | needs proof (identical answers) | lower | none | foundation |
| b4 | Pages per call tuned per route | quota use | needs proof (recall on dense pages) | none | none | pipeline |
| b5 | A byte-identical page reuses its reading | share of exact copies | needs proof (near-copies kept) | lower | 2 | pipeline |

Rejected: a smaller model, a shorter prompt, lower reading quality, skipping pages, dropping the thin-page re-ask (all trade accuracy); the model batch interfaces (answers within the hour, not an interactive wait); cross-region or global model profiles (rule 5); using a scanned page's embedded text layer without a trust check (it may be someone's old, poor reading); reusing facts on a perceptual (not exact) picture match.

## The two-stage idea

Recommended. The expert's wait is then the reading time (about 2 minutes for 1,000 pages), not the extraction time. Blind read already makes facts invisible until a page is read, so the only new state is "facts still arriving for this page", which the server reports. Work across pages (copies, gaps, missing documents) completes behind and is shown as still running.

## Targets (modelled until measured)

| After | 39 pages | 1,000 pages |
|---|---|---|
| Today | 15 to 16 min (production) | about 7 h at the same rate (modelled) |
| Group (a) | 2 to 3 min | 10 to 15 min on the direct route |
| Group (b) | ready to read in under 1 min | ready to read in about 2 min; all facts in 2 to 9 min by quota |

## Settings changed on Railway

| Setting | Service | Old | New | When | Measured effect | To put back |
|---|---|---|---|---|---|---|
| (none yet) | | | | | | |

## Requests only the founder can make

- **Azure:** Document Intelligence transactions a second, analyze and get-result, UK South, through the "Foundry Tools quota increase request" form with the resource ID (portal, resource, Resource Management, Properties). Target: 100 analyze and 200 get-result a second.
- **AWS:** Service Quotas, London (eu-west-2), "On-demand InvokeModel tokens per minute" and "InvokeModel requests per minute" for the in-region model in the cell config. Target for 1,000 pages in 2 minutes: 12 million tokens a minute (output counts five to ten times) and 300 requests a minute. `BEDROCK_*` stay as they are until a quota is confirmed.
- **Model provider (direct route):** confirm the output-tokens-a-minute limit for the extraction model and agree a ramp, since a sharp burst can be refused under the limit.

## Consequences

Filled in as each group merges: measured before and after, anything rejected at the gate, anything that went wrong in production and how it was put right.

## Findings on 23 Dec 2026

Measured or reproduced unless marked otherwise.

- **Picture hash (a1), cause found.** The maths libraries (OpenBLAS, through numpy and scipy) start one thread per host CPU. Together they pass the parser child's 3 GiB address-space limit and the child exits with status 1. Reproduced in the image's dependency stage with 48 CPUs; at 12 CPUs it does not crash. With one thread per child, peak memory falls from over 3 GB to about 430 MB, and the pinned hash value is unchanged. Pull request 395. Review also found an older fault: a page whose hash failed was still marked as compared, so it was never checked as a copy once hashed. Fixed in the same pull request. Why the step ran twice in the 22 Dec run is not yet known (a resume or a second job); the step lines will show it.
- **Model calls in flight (a2).** The model call already holds no database connection (`kit.run_detached`). The cap of pool less two is a deliberate rule pinned by five tests. Two routes: raise `WORKER_DB_POOL_MAX` (no code; needs the database's connection limit), or lift the rule in code (branch `fix/pipeline-model-width`, built, not merged; needs the founder's agreement to change those five tests). Either way more calls can be in flight when the cost guard trips: about 50 calls rather than 4 may already be past it (modelled, about 1M tokens).
- **Strict schema (a3), cause found.** The strict copy of the extraction schema for the launch packs has 72 nullable parameters; the provider's documented limit is 16. The fixture packs have 9, so tests do not show it. Smallest reshaping: send those fields as required strings with an empty value meaning absent, and map them back before our own validation, which stays the same. Counted by script, not yet tried against the provider. It changes the request, so it stays behind a setting that is off until a paid live check is approved.
- **Timing lines (0.1).** Pull request 394. Tests, coverage and the red-then-green check pass.
- **Blocked.** The dependency audit fails on every pull request since 22 Dec: advisory GHSA-rr9w-vmjp-9cg9 on Pillow `ImageMath`, with no fixed release. `ImageMath` is not used by our code or dependencies. Pull request 396 adds the audit entry; it waits for the founder to merge or approve.
- **Railway.** Read on 23 Dec, nothing changed: `worker` `WORKER_CONCURRENCY=4`, `WORKER_DB_POOL_MAX=6`, `WORKER_QUEUE_POOL_MAX=2`, `WORKER_QUEUES=interactive,bulk`; `worker-interactive` 2, 2, 2, `interactive`; `BEDROCK_RPM_LIMIT=200`, `BEDROCK_CONCURRENCY=50` on all three; the page-batch and OCR settings are unset (defaults).

## Status on 23 Dec 2026, evening

- PR #395 (picture hash) is now the crash fix only: one maths thread per parser child, and a page whose hash failed is not retried in the same job. The late-comparison change was taken out with revert commits after the second review found it would add about 32 s per 1,000 pages (modelled, 8 ms round trip) and could leave a copy pointing at a copy. It stays an open accuracy fault: a page whose hash failed in an earlier job is never checked as a copy once hashed. To be redone separately.
- Recorded accuracy check (900 synthetic pages, recorded answers, local): 14 passed on `main` plus the audit entry, and 14 passed on the final PR #395 tree (`57f8d5ac`). The tests assert thresholds (source types at least 98%, precision at least 0.95); they print no per-metric numbers.
- CI on PR #394 and PR #395: every step passes except `pip-audit`, which fails on every pull request since the Pillow advisory of 22 Dec (GHSA-rr9w-vmjp-9cg9, no fixed release). PR #396 adds the audit entry. Nothing is merged until it is, so nothing has been deployed or measured on production after a change, and no Railway setting has been changed.

## Status on 23 Dec 2026, later

Merged to `main` and deployed (Railway `api`, `worker`, `worker-interactive` all finished; the API answers on `/v1/cell`):

| Pull request | What | Merge commit | Behaviour change on production |
|---|---|---|---|
| 396 | Audit entry for the Pillow `ImageMath` advisory (founder approved) | `f1e39d23` | none |
| 394 | Step timing lines reach the production log | `d446c351` | log lines only (ids, step names, milliseconds) |
| 397 | Strict output form that fits the provider's limits, behind `AI_STRICT_FLAT_NULLS` | `b975ae35` | none: the setting is off |

- **Not yet measured on production.** No bundle has run since the timing lines went live, so there is still no per-step table. The founder has been asked to upload one 39-page synthetic bundle. PR #395 (picture hash, CI green) is held until that "before" run exists.
- **PR #397 before merge.** Recorded accuracy check on its final tree: 14 passed (with the 30 strict-form unit tests, 44 passed, local scratch database). The reviewer confirmed that with the setting off the request is byte-identical for all 19 task schemas. With it on, the launch extraction schema has 1 union-typed field (73 before) and the request grows from 9,294 to 13,352 bytes because each reshaped field carries a note that an empty value means "not given". The first CI run failed on an unrelated sign-in test that recomputes a one-time code from the clock (`tests/http/test_foundation_auth_mfa_hardening.py:41`, a 30-second boundary flake); the re-run passed.
- **`AI_STRICT_FLAT_NULLS` stays off** until one paid check of about 150 synthetic pages (approved by the founder) shows no metric lower with it on. One call is sent first; if the provider still refuses the form (an unpublished size limit is possible), the check stops there.
- **Model calls in flight (branch `fix/pipeline-model-calls`).** Review found, and the branch now fixes: the century of a two-digit year depended on which page finished first once more calls ran at once (`main` since reads it back from the day the bundle was received, which no finish order can change, so the branch's own fix was dropped); a pause cancelled paid calls in flight (they now finish and are kept); calls waiting for a slot were sent after the cost guard tripped (the guard is checked again once a slot is granted, and a call keeps its slot until its usage row is written). Worst case past the allowance is now the calls already past the check: 49 on the direct route plus 3 on the fallback route. Recorded accuracy check on the branch: 14 passed. Second review: no must-fix; its one should-fix is built (an error other than a pause on one page no longer cancels the other paid calls in flight: they finish and are recorded).
- **Shared test database.** A guard test (`test_foundation_case_purge.py`) fails now and then when several sessions use one scratch database, because a shared fixture empties `ai_request_slots`. Reproduced on `main` with a loop deleting those rows; it is not caused by any branch here.
- **Still open, separate from speed:** a page whose picture hash arrives late is not compared against earlier pages (accuracy fault that predates this work; the first fix was rejected for cost and reverted).
