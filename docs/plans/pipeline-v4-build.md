# Pipeline v4: build plan and status

The single source of truth for building Part B of `docs/chatgpt-audit-review.md` with decisions 0049 and 0050. Update it after every merge. If you have lost the context, read this file and carry on from the status lines.

- The parent session plans, dispatches, reviews, fixes small findings and merges. It writes no slice code.
- Each package is one cloud session (Sonnet 5.6; P0a to P0d ran on Sonnet 5.5) on its own branch. No cap on cloud sessions (founder, 2027-01-01).
- Packages merge into `build/pipeline-v4`, not `main`. Package PRs stay drafts, so CI skips them; the parent runs each slice's tests, guards, lint and spec check before merging, with a merge commit so the test-first history survives. The full CI runs once, on the last PR from `build/pipeline-v4` to `main` (founder, 2027-01-01).
- The founder has handed every decision inside this plan to the parent (2027-01-01). Paid runs: the founder allowed them on 2027-01-01, on the direct Anthropic API only (never Bedrock), and asked for as few as possible. We do **one** run, described under Phase 3.
- Everything new sits behind `PIPELINE_LANES` and `PIPELINE_PROGRESSIVE_READY`, both off by default.
- Full briefs are in `docs/plans/pipeline-v4-briefs/`. A later package's brief is written when it is unblocked, because it depends on what was merged before it.

## Limits

- One paid live run only (Phase 3), direct Anthropic API, synthetic data, stopped at £20. A second run needs a new yes from the founder.
- Never read `.env` files or secrets, commit `supabase/config.toml`, force push, or run tests against ports 55322 or 56322. No patient text in logs. Bedrock London in-region model IDs only.
- Never change a test to make code pass. If a test looks wrong, stop that package and tell the founder.
- If one package is blocked, carry on with every package that does not depend on it.

## Settled before dispatch

1. **What the "773 recorded misses" are.** The recorded answers come from the evaluation generator, which writes them from `expected/facts.json`. No model wrote them. A direct comparison on 2027-01-01 (kind, page and the value or quote, each used once) found 4,207 of the 4,272 expected facts in the recordings and 65 absent. If the 3,499 figure still holds, about 708 of the 773 are lost after the answer: in our code or in the scoring. So this set can measure pipeline losses, the sweep's reach and whether a signal could fire. It cannot show what a live model misses. Causes such as "the model never named it" and truncation cannot be measured until run 1. P0a must state this in its output, and router observability must be measured again on run 1's misses before run 3.
2. **Order of Phase 2.** Plan section B6 puts streaming (step 6) after paid runs 2 and 3. The founder's later build order puts it before the paid-run gate, flagged off. We follow the founder's order. B9's condition that the simulation is reviewed applies to switching streaming on.
3. **Foundation paths.** `api/app/core/`, `api/app/evals/`, `api/app/worker/`, `packs/`, `evals/`, `scripts/` and the 9000 migrations belong to foundation-owner. The evaluation packages are therefore foundation-owner packages. P0b's scanner and sandbox work is split out as P0d. A pipeline package that needs a foundation file lists that file by name, and the change is made under the foundation-owner brief.

## Packages

Statuses: not started, running, in review, merged, blocked.

| Package | Branch | Owner | Needs | Status |
|---|---|---|---|---|
| P0a miss profile | `slice/0-miss-profile` | foundation-owner | none | merged into build/pipeline-v4 (PR 485) |
| P0b stage timings | `slice/a-stage-timings` | pipeline-owner, foundation-owner for the named files | none | merged into build/pipeline-v4 (PR 481) |
| P0c recall gate | `slice/0-recall-gate` | foundation-owner | none | merged into build/pipeline-v4 (PR 482) |
| P0d scanner wake and worker sandbox | `slice/0-scan-wake` | foundation-owner | none | merged into build/pipeline-v4 (PR 484) |
| P1e pack additions | `slice/0-lane-packs` | foundation-owner | none | merged into build/pipeline-v4 (PR 490) |
| P1a point, don't write | `slice/a-point-schema` | pipeline-owner | P1e's slot names | merged into build/pipeline-v4 (PR 489) |
| P1b recall sweep | `slice/a-recall-sweep` | pipeline-owner | P1e's slot names | merged into build/pipeline-v4 (PR 488) |
| P1c merge, never replace | `slice/a-merge-rules` | pipeline-owner | P1e's slot names | merged into build/pipeline-v4 (PR 486) |
| P1d lane router | `slice/a-lane-router` | pipeline-owner, foundation-owner for config | P1e's slot names | merged into build/pipeline-v4 (PR 487) |
| P1g lane calls in the AI kit | `slice/0-lane-calls` | foundation-owner | P1d | merged into build/pipeline-v4 (PR 492) |
| P1f wiring | `slice/a-lane-wiring` | pipeline-owner, foundation-owner for named files | P1a to P1e, P2s | merged into build/pipeline-v4 (PR 495) |
| P1f router share | `slice/a-router-share` | pipeline-owner | P1f | merged into build/pipeline-v4 (PR 500) |
| P1h the paid run's command | `slice/0-lane-run` | foundation-owner | P1f, P1g | merged into build/pipeline-v4 (PR 498) |
| P2s storage and page-state contract | `slice/a-page-state-contract` | pipeline-owner, foundation-owner for named files | none | merged into build/pipeline-v4 (PR 493) |
| P2a one pass from scan to page files | `slice/a-streaming` | pipeline-owner, foundation-owner for named files | P2s | Merged (#494) |
| P2e pages read and extracted as they arrive | `slice/a-page-events` | pipeline-owner | P1f, P2a | merged into build/pipeline-v4 (PR 501) |
| P2b reader states | `slice/b-page-states` | reader-owner | P2s | **Merged**, #497 |
| P2c report manifest | `slice/f-page-manifest` | report-owner | P2s, and step 1 of P2b | Merged (#496) |
| P2c-supplementary the same gate for supplementary reports | `slice/g-supplementary-gate` | after-serving-owner | P2c | #499 merged 1 Jan 2027 |
| P2d capacity simulation | `slice/0-capacity-sim` | foundation-owner | none | merged (PR 491) |

P1a to P1d are pure modules that touch no shared file, so they run at the same time, coded against the slot names in P1e's brief. P2s owns every database change. P1f then connects them in `service.py` behind `PIPELINE_LANES`. Where the file lists below differ from a brief, the brief is right.

Migration numbers: P0b 0168 and 9024; P2s 0169, 0170 and 9025; P1f 0171; P2a 0172; P2e 0174; P2b 0244, 0245 and 9026; P2c 0623, 0624 and 9027.

### P0a. Miss profile
- **Files:** `api/app/evals/miss_profile.py`, `api/app/evals/recorded_run.py`, `api/tests/unit/test_foundation_miss_profile*.py`, `evals/miss-profile.md`.
- **Tests first:** each cause is assigned from a hand-made example; each escalation signal fires and stays quiet on a hand-made page; counts add up to the total; the output holds no page text.
- **Acceptance (B9):** router observability, reported per kind, mandatory before run 3 is approved. Also the lane-0 share and the count of misses with a fact-like token on the page.

### P0b. Stage timings
- **Files:** `api/app/features/pipeline/steplog.py`, `service.py`, `repo.py`, a new `stage_timings.py`, `api/tests/*/test_pipeline_stage_timings*.py`, one `01??` migration. Foundation files: one `90??` purge-order migration, `api/app/core/contracts/case_tables.py`, and the table's entries in the documents `make check-spec` reads.
- **Tests first:** one row per stage and job with pages, ms, calls and tokens; a failed stage is still recorded; a timing that cannot be written never fails the job; the table holds no free text; the case purge removes the rows.
- **Acceptance (B9):** none of its own; it supplies "time to first use" and "time to complete".

### P0c. Recall gate
- **Files:** `api/app/evals/run.py`, a new `api/app/evals/recorded_score.py`, `api/tests/unit/test_foundation_recall_gate*.py`.
- **Tests first:** recall below 0.90 exits 1 and at 0.90 exits 0; per-kind and per-lane recall and precision; a fact matches once only; merge replay gives the same result in any page order.
- **Acceptance (B9):** fact recall at or above 0.90; precision per lane and blended at or above 0.95; recall for prescriptions, results and clinical actions each at or above 0.90. The recall gate is expected to fail today.

### P0d. Scanner wake and worker sandbox
- **Files:** `api/app/core/scan.py`, `uploads.py`, `routes/uploads.py`, `config.py`, `sandbox.py`, `api/app/worker/main.py`, `api/tests/unit/test_foundation_*`, `api/tests/http/test_foundation_upload*`, `api/.env.example`.
- **Tests first:** starting an upload wakes the scanner once without delaying or failing the request; the file is still scanned in full; the worker's sandbox settings are read separately from the API's and default to today's values.
- **Acceptance (B9):** none of its own; it supports pages visible at P95 90 s.

### P1a. Point, don't write (0049 rule 1)
- **Files:** `api/app/features/pipeline/{extract,schemas,service,provenance}*.py`, `prompts/`, pipeline tests.
- **Tests first:** occurrence segmentation; an entry anchor must come from the offered candidates; fields carry `word_ids` and no value except handwriting; the server builds the value; a span implausible for its pack field type is rejected; `printed_dates` is gone; recorded answers give the same values as today.
- **Acceptance (B9):** every fact passes provenance; field association at or above 0.97; recall and precision on the recordings not lower than before.

### P1b. Recall sweep (0049 rule 3)
- **Files:** new `api/app/features/pipeline/sweep*.py`, its call in `service.py`, pipeline tests.
- **Tests first:** each candidate class from pack vocabulary; context features; the structural completeness checks; batches of `SWEEP_BATCH_REGIONS`; every unresolved region has a reason label; the same code runs under the fixture packs.
- **Acceptance (B9):** sweep recall reported, target 0.60; sweep recovery, detector precision and lane confirmation rate reported.

### P1c. Merge, never replace (0049 rule 4)
- **Files:** new `api/app/features/pipeline/merge*.py`, `service.py`, `repo.py`, one or more `01??` migrations, pipeline tests.
- **Tests first:** every pair listed in rule 4 is a test; `possible_duplicate`; `conflict`; the continuation rule; struck words; results stored by `(page_id, stage, stage_version)`; the "wider entries" exception is gone.
- **Acceptance (B9):** recall on the recordings not lower than before; every fact passes provenance.

### P1d. Lane router (0049 rule 2)
- **Files:** new `api/app/features/pipeline/lanes*.py`, `service.py`, pipeline tests. Foundation file: `api/app/core/config.py` and its tests.
- **Tests first:** lane model IDs go through the existing in-region check; each threshold at and either side of its limit; the risk list reads page words; the sample rate is configurable; reserved quota is returned when a call fails; lane 3 is absent unless configured and takes only a `MaskedImage`.
- **Acceptance (B9):** router recall at or above 0.95 (measured at run 3); identifiers sent to AI, zero.

### P1g, P1f, P1h, P2a and P2e
Written after their inputs merged; their briefs are the whole description. P1g gives the AI kit lanes and one shared quota; P1f connects the modules; P1h is the paid run's command, proved on recorded answers; P2a is the single pass from scan to page files; P2e moves each page on by itself. P2a was split in two so that its first half need not wait for P1f.

### P1e. Pack additions
- **Files:** `packs/**`, `api/app/core/packs.py`, `api/tests/*/test_foundation_pack*.py`.
- **Tests first:** the launch and fixture packs both validate with identity fields per kind, risk list, sweep vocabularies, context-feature patterns and `value_is_not_a_span`; a pack that lacks one fails with a clear error.
- **Acceptance:** core guard tests pass under the fixture packs (rule 11).

### P2b. Reader states (0050 sections 2 and 4)
- **Files:** `api/app/features/reader/**`, `web/src/capabilities/reader/**`, `02??` migrations, reader tests, `docs/spec/glossary.md`.
- **Tests first:** the exact phrase for each state; the late-facts note is acknowledged against a revision; conflict and possible-duplicate resolution; region dispositions; the expert's-own-eyes event; 423 still holds before a page is read.
- **Acceptance:** blind-read guards and accessibility checks pass.

### P2c. Report manifest (0050 section 4)
- **Files:** `api/app/features/report/**`, `web/src/capabilities/report/**`, `06??` migrations, report tests.
- **Tests first:** the manifest covers every page; signing on a stale revision returns 409; the check and the signature are one transaction; the decision 0039 statement is generated from the manifest, which is read through endpoints and never from another slice's tables.
- **Acceptance:** served reports stay locked (rule 8).

### P2d. Capacity simulation (plan section B7)
- **Files:** `api/app/evals/capacity_sim*.py`, its unit tests, `evals/capacity-sim.md`.
- **Tests first:** a seeded run repeats exactly; with one server the result matches the worked queue by hand; quota is never exceeded.
- **Acceptance (B9):** the simulation is run and reviewed before streaming is switched on. It uses synthetic service times until run 3.

## Review and merge, for every PR

1. `reviewer` and `quality-reviewer` read the diff against the package's acceptance check and AGENTS.md.
2. `make test-slice` for the slice, the guards, `make lint` and `make check-spec`.
3. The parent fixes small findings on the branch. Structural ones go back to the same session.
4. Merge with a merge commit when nothing is open (the test-first check needs each commit), delete the branch, update this file, start the next package.

## Phase 3: founder gates

**One paid run replaces runs 1 to 4** (founder, 2027-01-01: as few as possible). It is run 4: everything on, the whole 900-page synthetic corpus, recorded OCR, direct Anthropic API, after Phases 1 and 2 are merged.

- **Cost:** about £6 to £13 (B8 modelled model and sweep spend, scaled to 900 pages). Hard stop at £20.
- **It must report:** recall and precision, per kind, per lane and blended; source type; field association; router recall from the blind sample; sweep recall; escalation rate; tokens, cost and latency per lane. One run must save every count needed, because it will not be repeated.
- **What we give up:** the baseline refresh (run 1) and the separate prompt arms (run 2). B9's gates are fixed numbers, so they can still be judged. The comparisons with run 1 cannot, and a failure is harder to pin on one part.
- **Before it:** the same command passes end to end on recorded answers. Router observability is reported from the recordings only, and is re-measured on this run's own misses.
- **Key:** asked whether the command may load `api/.env`, the founder answered that the key is there (2027-01-01). Load it for this one run only; never open or print it. If the load is refused, leave the run for the founder.
- Direct API results show accuracy and cost. They do not show Bedrock London speed or quotas.

Then tuning (step 7) from the saved results, without new paid calls.

### What the paid run showed (1 January 2027)

The run was stopped part way, so it does not settle B9's gates. **The lanes stay off.**

- **Fault.** On the direct API a strict answer writes `null` for a field it leaves out. Our check refused those answers, so 448 tasks failed twice. Fixed in b0896c1f (found on the direct API; Bedrock sends no strict schema).
- **Cost.** The ledger reads £19.87. About £11 was measured; the rest is 34 calls in flight, counted at their worst case.
- **Coverage.** Scored again without new calls, the saved answers finish 137 of 900 pages. They come from before the later pages were asked about, so they are not a fair sample.

| Figure | First re-score | Gate |
|---|---|---|
| Recall | 0.668 | 0.90, missed |
| Precision | 0.385, understated (see below) | 0.95, missed |
| Recall: prescriptions, results | 1.0, 0.958 | 0.90, met |
| Recall: clinical actions | 0.189 | 0.90, missed |
| Field association | 0.963 | 0.97, missed |
| Source type | 0.832 | 0.98, missed |
| Sweep recall | 0.809 | 0.60, met |
| Router recall | not measured | 0.95 |
| Identifiers sent to AI | 0 | 0, met |

**Why facts counted as wrong (745).** 336 are on 34 pages with no expected facts; 250 are one row stored twice by two lanes; 57 cite words that hold an expected fact of another kind; 102 are other.

**Why facts were missed (231).** Mostly tasks: 49 were not said and 60 were put inside another record. Another 35 are examinations kept in a consultation's own field. The expected file and the prompt define these kinds differently.

**The answer key has gaps.** 148 of the 900 pages have no expected facts, mostly lab reports: `evals/generator/hospital.py` records only the facts passed to it. A further 69 pages have none because they are copies, so a copy that is read still counts against precision. The precision gate is unchanged, and the report now also shows precision over the labelled pages.

**After tuning from the saved answers, with no new calls.** One row read twice by two lanes is now one record when the faulted reading adds nothing. The first version removed 97 extra facts but lost 14 true ones (13 tasks, 1 prescription), so it was made stricter: when in doubt both readings stay. Recall is unchanged at 467 of 699, precision is 0.390, and field association is 0.970, which only just meets its gate. Most of the 250 repeated rows therefore remain, in view.

**Before any second paid run**, which needs a new yes from the founder:

1. Done: the expected facts are complete (5,893, from 4,272), and the expected files and recorded answers were regenerated from them. A GP has not reviewed the key yet.
2. Done in the key: one definition each for task, consultation, examination, letter and result is in `evals/README.md`. The packs' prompts are unchanged.
3. Settle the source types that are confused, mainly letter and hospital.
4. Pass the free rehearsal. On recorded answers it still misses field association (0.953) and sweep recall (0.249).

The founder approved one paid comparison on 1 January 2027: the old pipeline and v4 on the same 150 pages. Items 3 and 4 were still open when it was approved. It ran once that day; the result is in `docs/spikes/pipeline-v4-comparison.md`. v4 did not win, so both switches stay off. Any further paid run needs a new yes.

## Before and after the merge to main

From the rehearsal (`pipeline-v4-briefs/migration-rehearsal.md`). Merging to `main` runs the migrations on production.

- **Founder, before the merge:** run the report's read-only query for duplicate pages on production. 0172's unique index fails if it finds any.
- **Founder, before the merge:** merge at a quiet time with the workers drained. 0173 holds page writes for about 1.4 s at 40,000 pages and 18 s at 400,000. On error 55P03 or 40P01 run the workflow again.
- **Before `PIPELINE_PROGRESSIVE_READY` is switched on:** repeat 0173's update in a later migration. Pages the old code processed after 0173 have stale states.
- After any down run: `supabase migration repair --status reverted <versions>`.

## Live on main (1 January 2027)

#511 merged as edf502d6. All 15 migrations were applied to production without error, so there were no duplicate pages, and the API, the workers and the web app deployed. Both switches default to off.

**The weekly acceptance job fails, and did before this merge.** Run by hand on `main` before #511 (run 53151336331) and after it (run 53149936602), the 900-page test fails the same two checks with the same figures. It last passed on 21 December.

- Recall: 3,499 of 4,272 facts are found; the test needs 90%. The miss profile puts 692 of the 773 misses down to the recordings, which cite the first printing for every repeat, so storing keeps one. Fixed with the answer key: recorded recall is now 94%.
- Dates: one fact on page 57 has a date and is marked `please_check`. The test says that mark never has a date; `dates.py` now keeps an impossible date with it. ADR 0017 and the test need to agree with the code, or the code with them.

The lanes evaluation in the same job passes.

## Tests corrected with the founder's approval

Approved 1 January 2027, with leave to correct wrongly built tests from then on and report them.

- **P1f.** `test_facts_of_words_read_again_meanwhile_are_not_stored` damaged the stored text to imitate a new reading. It now seals new words properly (946c9da6). Its assertions are unchanged.
- **Router share.** Three tests in `test_pipeline_lane_router_fifth_unit.py` were removed (39f13893): on their pages the sweep's answer was never asked for. The sixth file holds the same cases built correctly. One input shape, two values without a unit between them, is no longer used.

- **Same-row merge.** The owner corrected the setup of two of its own new tests before the code was written (c97f969b), and a type-only edit to `test_pipeline_lane_fourth_unit.py` (1c6fbe80).
- **Evaluation tests.** 81d3548d overwrote an existing file, `test_foundation_eval_lanes_fifth.py`. It was restored exactly in 5c5e84b7. A new replay test lacked the spend file every real run has (aabc87a6).
- **Focus preview.** The stand-in case in `test_foundation_focus_core_preview.py` (from `main`) lacked the `eyed` field this branch gave the real one. Setup only; its checks are unchanged.

## Merge log

Into `build/pipeline-v4`, in order. Every finding listed was fixed before the merge.

| PR | Package | What review found |
|---|---|---|
| 482 | P0c recall gate | see the PR |
| 484 | P0d scanner wake, worker sandbox | see the PR; one test commit is in `EXCUSED` |
| 486 | P1c merge | see the PR |
| 487 | P1d lane router | 6: split dates and values read as empty pages, unread ink ignored, a lane that could admit nothing passed start-up. One test had its daily limit corrected (assertions unchanged); in `EXCUSED` |
| 490 | P1e packs | 8: ordinary words matched as clinical terms, correct doses refused, local terms in the country-free layer, two broken packs loaded |
| 488 | P1b sweep | 4: half-cited regions counted as closed, a label carried into the next section, fields of another kind dropped silently |
| 489 | P1a point | 8: another record's date accepted, a field spanning two records, a date of birth leaking through a name placeholder, prose read as tables |
| 481 | P0b stage timings | 10: rows overwritten instead of added, usage miscounted, migrations could queue case writes. One test compared 18 pages with a 60-page world and was corrected; in `EXCUSED` |
| 491 | P2d capacity simulation | 15 over three rounds: quota settled at the wrong time, cut-off groups not split, the assumption behind the headline unstated. Synthetic inputs miss the 300 s gate in every case. Open, for the founder: error retries reserve the wide retry cap, which ADR 0049 keeps for truncated pages, because `test_a_retry_reserves_again` pins it; the quota test no longer covers the `settled` variant |
| 492 | P1g lane calls | 8: a temperature Haiku 5.5 refuses, a grant leaked on cancellation, a charge given back when unsure, the never-fits check duplicated. Known limits: the bytes-per-token margin is unproven (measure it in the paid run); deleted jobs drop their usage from the windows; a lane sharing the Sonnet model ID is not counted together with it; a waiting call whose job has ended polls for ever |
| 485 | P0a miss profile | 7: signals reported as measured that the run file cannot show, base rates missing, headline figures without the misses that could not be located. 764 of 773 misses come from how the recordings are written, so the paid run must re-measure |
| 493 | P2s page states | Three rounds: sibling cases' jobs could deadlock over pages, facts and revisions (fixed by one lock order, enforced by triggers), held facts could be cited, region changes missed sibling cases. Migration 0175 (validate the checks on stored rows) was withdrawn because an older test asserts they stay NOT VALID; new writes are checked. Before a feature puts a second case on an existing bundle mid-job, take one bundle lock before the per-case ones |
| 497 | P2b reader states | 17, 13, then 3: choices applied twice or to the wrong reading, words out of page order, refusals not shown, words far apart read as one value. A fact kept with its words apart is now accepted unchanged when its value is all its cited words in page order (a reading of rule 2, only with v4 on; `provenance.py` unchanged) |
| 494 | P2a one pass from scan to page files | Three rounds: pages of an infected file could stay visible, memory charged wrongly, altered files redrawn over stored pages, verdict and numbering locking in opposite orders. Files too big for the memory limit now use private scratch files on the worker, removed after use. One test still fails until P1f merges (the list of model tasks lacks `T-07s`). 0172's unique index fails if `app.pages` already holds duplicates |
| 496 | P2c page manifest and the signing gate | 19: a case never processed this way was gated, a cited fact on a failed page was not open, a change between the final check and the seal could be signed, a failed page checked by eye was still called unread, a half-broken signature left a signed file. Left: a page change can still commit between the last rebuild and the signing commit |
| 502 | Isolation harness | 1: id fields with no foreign value were skipped silently; they now fail unless listed, and two more carry a real value. T01 still fails here and is fixed on #495 |
| 499 | P2c the signing gate for supplementary reports | Merged 1 Jan 2027. Left: neither screen can take a citation out of a saved change or answer, and a page can still be set aside mid-signature because four older functions do not take the revision lock |
| 495 | P1f wiring | Seven rounds. One wrongly built test corrected, see above |
| 500 | P1f router share | Three wrongly built tests removed, see above. Known limits are in ADR 0049 |
| 498 | P1h the paid run's command | Three rounds. Left: prompts over 100,000 tokens cost five times as much on Haiku 5.5 and are not priced |
| 501 | P2e page events | Lost pages were marked before the revision lock was taken (fixed; the lock has no test of its own). Untested: a lost page with the flag off. Measure 4,000 pages end to end before switching on |
| none | Accuracy run's order | Found only with #498 and #501 together: pages were extracted as they arrived, so which pages shared a request changed from run to run. The run now extracts once every page is read. Its speed is therefore not progressive mode's speed |
| none | Evaluation fixes after the paid run | `null` for a left-out field was refused; paid answers a replay never used were missing from the cost, then counted as failed calls; a replay of a replay lost the difference |
| none | Same-row merge | Three rounds. A faulted reading could fold into another row, a narrower true value could vanish inside a wider one, a morning and an evening result could become one, replacements were counted as new finds, and a complete reading with a wider value could vanish beside one that split it |
