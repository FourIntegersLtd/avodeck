# Bundle upload speed: checked claims and plan

31 December 2026. Status: step 1.1 is built and in pull request 471, waiting for its checks. Nothing else here has been built, switched on or changed. ChatGPT's recommendations are still to be added (last section).

It builds on [decision 0047](decisions/0047-pipeline-speed.md), which holds the only production measurement and an agreed list of candidates (a1 to b5). Its numbers are kept in brackets below.

How to read the evidence: **measured** means the one 39-page production run of 22 December 2026. **Modelled** means worked out from vendor figures and code. No code was run or timed for this document.

## 1. The short answer

- The audit describes the mechanics of the code well. Its timings do not describe production, because it used the default settings and production has different ones.
- The biggest limit still in place is the number of AI calls running at once: **4 on production**, although the provider limit is set to 50. At 4, finding the facts in 1,000 pages takes about 1 h 50 min; at 50, about 9 min (both modelled).
- A fix for that was built on 23 December but never pushed. It has been recovered, brought up to date with main and put in pull request 471.
- **Speed never costs accuracy.** No step goes live if it finds fewer facts, gets more wrong or loses a source link (section 5).
- The audit missed the largest single delay in the measured run: a crash in the picture comparison, 268 s of 887 s. That fix (PR 395) went live on 25 December, **after** the measurement, so today's real speed is unknown.
- The largest gain for the expert is to open the case once the pages are numbered and read, and let the facts arrive behind.
- For real cases, AWS has already raised the London limit for Claude Sonnet 4.6 to 20 million tokens and 40,000 requests a minute (its support reply of 9 November). The AWS limit per minute should no longer be the bottleneck. The 5 requests a minute in decisions 0036 and 0047 is out of date.

## 2. Where the measured time went

39 pages, 14 min 47 s in total, before the crash fix.

| Part | Time | State now |
|---|---|---|
| Virus scan, cutting, page pictures, reading | up to 161 s | Unchanged |
| Finding facts (AI) | about 298 s | Unchanged; 4 calls at once |
| Unknown gap | 80 s | Unknown; timing lines now live |
| Finding copies (picture crash) | 136 s | Crash fixed by PR 395 |
| Unknown gap | 80 s | Unknown; timing lines now live |
| The same crashes again | 132 s | Crash fixed by PR 395 |

If the crash fix removed all of those 268 s, the same run would take about 10 min 20 s. That is arithmetic, not a measurement.

## 3. The audit's claims, one by one

### Correct

| Claim | What I found |
|---|---|
| Database connections limit the AI calls | Yes: the pool size less 2. That is 8 by default and **4 on production**. The AI call itself holds no connection, so the limit is unnecessary. |
| Batch mode makes a single bundle slower today | Yes. The limit falls to 2 by default and 1 on production. Leave it off until step 5.4. |
| Bedrock calls do not use prompt caching | Yes. The direct Anthropic route, which production uses now, already does. This helps only once cases run on Bedrock. |
| The AI writes more than it needs to | Yes. It lists every word number, and it returns `printed_dates`, which our code appears not to use because it works dates out itself. |
| References to missing documents are checked one call at a time | Yes: one call per reference, in turn within a page, 3 pages at once. |
| Reading uses Azure's dearer Layout model | Yes, and the code uses only words, positions, angle and handwriting. Read returns all of these. UK South list price is about £1.14 per 1,000 pages against £7.63. A **speed** gain is not proven. |
| Each page is its own Azure request, with a new connection each time | Yes. |
| Pages are cut twice | Yes: once as a damage check and thrown away, then again. |
| Three files are stored per page, one after another | Yes. The storage library also allows 10 connections while we run 16 threads. |
| The browser fingerprints the whole file before sending anything | Yes, then sends 3 pieces at a time. |
| Copies are found after the AI has read them | Yes. Finding them first would save AI calls. |
| Steps wait for each other, and the case opens only at the end | Yes. |
| Words are encrypted one by one and decrypted repeatedly | Yes. The size of the gain is not measured. |

### Partly correct

| Claim | Correction |
|---|---|
| "40 to 90+ min", "90 to 120 min at 5 requests a minute" | True of the defaults, not production, which uses the direct route at 1,000 requests a minute. It no longer applies to Bedrock either: AWS raised the limit in November, and our own cap is set to 200 requests a minute. |
| Download the file once, or not at all | There are 4 full downloads after upload. The sensible target is 1: the virus scan must finish before the file is opened. |
| Word ranges are as safe as word lists | No. A slightly wrong range could still contain the right value and pass our check. The 50 to 70% saving is not measured. |
| Just raise the number of AI calls | Database writes need their own limit, and the cost guard must be checked again before each send. The unattached work does both. |
| Find copies before reading | Unsafe, because it relies on words. Do it after reading and before the AI step. |
| Remove the second identifier strip | It protects rule 7. Only possible if the code can prove the text has already been stripped. |
| Move servers to London | Railway has no London region. Decision 0021 already covers this. |
| Use the vendors' batch services | They are built for waiting, up to 24 hours. Azure's would also put patient records in a new store. Not recommended. |

### Not proven

- 1,000 pages in 3 to 8 minutes, page 1 in under 30 seconds, and "about 10 times faster" for its first phase.
- A 20% re-ask rate, 150 to 300 references per bundle, and 148 of 900 pages having typed text.
- That Azure Read matches Layout on handwriting.
- The claims about Amazon Textract, which I did not check.

### Missed by the audit

- The picture crash (fixed since).
- The direct route refuses our strict answer form: it has 72 optional fields and the limit is 16. Off-list answers then have to be asked again. A fix is live but switched off (`AI_STRICT_FLAT_NULLS`).
- Production allows one PDF process at a time (`SANDBOX_POOL_SIZE=1`), so cutting and drawing pages queue behind each other.
- Decision 0047, and the finished work on AI calls.

## 4. Only you can do these

| # | Action | Why |
|---|---|---|
| Y1 | Done: the unattached work is saved as `fix/pipeline-model-calls` | |
| Y2 | Upload one 39-page synthetic bundle to production | Gives the first timings since the crash fix, and explains the two 80 s gaps. It uses paid AI calls. |
| Y3 | In AWS, London, confirm that the Claude Sonnet 4.6 increase is live, and read the tokens-per-day limit | AWS agreed 20 million tokens and 40,000 requests a minute, above the 12 million and 300 that decision 0047 wanted. The daily limit was not raised. My login may not read quotas. |
| Y4 | Ask Azure for more Document Intelligence capacity in UK South | Today 15 pages a second at most, so 1,000 pages take at least 67 s. Decision 0047 suggests 100. |
| Y5 | Read off the worker's CPU and memory (Railway) and the pool size for `app_worker` (Supabase) | Decides how far step 1.2 can go |
| Y6 | Later, approve one paid accuracy check | Needed for everything in step 4 |

Y3 is a check, not a new request. It matters because the direct Anthropic route is for synthetic data only and must be removed before the first real bundle, so Bedrock needs a timed run of its own before launch.

## 5. The plan

### The accuracy rule, for every step

A faster pipeline that misses a record is worse than a slow one. So accuracy is a gate, not a trade-off: a step that fails it stays off, however much time it saves.

**What is compared:** the same bundle, before and after, with the same expected answers.

| Measure | Limit today (recorded tests) | Rule for a speed change |
|---|---|---|
| Facts found, against those expected | At least 90% | No lower than before, and list every fact that was found before and is now missing |
| Facts that are right (precision) | At least 95% | No lower than before |
| Source type of each page | At least 98% right | No lower than before |
| Printed dates | At least 90% right | No lower than before |
| Facts linked to the exact words on the page | Every fact (rule 2) | Every fact, no exceptions |
| Pages sent to "Pages we couldn't read" | Up to 5 points more than the baseline | No more than before |
| Handwritten, faxed and poor-quality pages | Not reported separately | Report separately, so an average cannot hide a drop |

**How each kind of change is tested:**

- **Changes that only alter timing or order** (steps 1, 3, 5.1, 5.2 and 5.4): the results must be identical on recorded answers, whichever page finishes first and however many run at once.
- **Changes to what the AI or Azure is sent or returns** (step 4): recorded answers cannot prove these. They need the approved paid run (Y6). Run the old version twice first, because the AI's answers vary a little: that shows how much difference is just noise.
- **Going live:** one change at a time, each behind its own setting, so it can be turned off without a release.
- **When limits are hit:** the pipeline waits or pauses. It never skips a page, shortens an answer or switches to a weaker model to save time.

**Gap to close first:** `make eval`, the paid accuracy check, is only a placeholder, and there is one synthetic bundle. Build the check, and add a second bundle weighted towards handwriting and poor scans, before any of step 4.

Every code step is test-first and is its own pull request. Files are under `api/app/` unless stated. "Pipeline" is `features/pipeline/service.py`.

### Step 0. Measure

Do Y2, then fill in a table of time per step from the timing lines. Those lines give whole steps only, so add times inside a page: drawing, stripping, waiting for a slot, and the AI call. Log only ids and milliseconds (rule 6).

- **Owner:** pipeline, with foundation for the AI kit. **Files:** `features/pipeline/steplog.py`, `core/ai/kit.py`.
- **Done when:** every gap over 10 s has a name.

### Step 1. Remove the main limit

**1.1 AI calls follow the provider's limit (a2).** Pull request 471.

- **In it:** calls no longer tied to the pool; the cost guard checked again before sending; a pause or one failed page no longer cancels paid calls in flight; two-digit years no longer depend on which page finishes first.
- **State:** merged with main. Full tests and a fresh review are running. The five tests that pinned the old rule are changed, as agreed.
- **Risk:** up to 52 calls (49 direct, 3 fallback) may already be past the cost guard when it trips.
- **Check:** full recorded accuracy tests, a fresh review, then repeat Y2.
- **Undo:** lower the direct route's limit on calls in flight.
- **Gain:** 1,000 pages from about 1 h 50 min to about 9 min for this step (modelled).

**1.2 Allow two PDF processes.** Set `SANDBOX_POOL_SIZE` to 2 on `worker`, after Y5. Each may use up to 3 GiB, so memory decides. Undo by setting it back to 1.

**Not needed:** raising `WORKER_DB_POOL_MAX` just to get more AI calls. Step 1.1 removes the link, and extra connections use up the Supabase limit.

### Step 2. Open the case early (b1)

Open the case when pages are numbered and read. Facts, copies and missing documents carry on behind, and the screen says so.

- **Owner:** pipeline, reader and setup. **Needs:** a decision record, and updates to `docs/spec/state-machines.md` and `docs/spec/failure-modes.md`.
- **Tests first:**
  - Suggestions stay hidden until the page is marked read (rule 3).
  - A page whose facts have not arrived says so, and never says "no facts".
  - A page later found to be a copy keeps its reading record.
  - The report cannot be signed or served while work is still running.
  - The "ready" email is sent once and says what is ready.
- **Risk:** the highest in this plan for correctness, because an expert could take "not here yet" as "not in the records".
- **Undo:** behind a feature flag.
- **Gain:** the wait becomes the reading time, about 2 minutes for 1,000 pages (modelled, decision 0047).

This comes before the smaller fixes because it helps whatever the AI limits are.

### Step 3. Small fixes that do not change results

These can be done side by side. Let the step 0 table set the order, and drop any that save too little.

| # | Change | Files | Owner | Test or risk to cover |
|---|---|---|---|---|
| 3.1 | Reuse one connection to Azure | `core/ai/azure_ocr.py` | Foundation | Closes cleanly when the worker stops |
| 3.2 | Store the three page files together; raise storage connections to match the threads | `core/storage.py`, pipeline | Foundation, pipeline | One failed file fails the page and can be retried |
| 3.3 | Strip identifiers away from the main loop | `core/ai/kit.py`, pipeline | Foundation | Exactly the same text; first confirm the library is thread-safe |
| 3.4 | Cut each page once and keep it for the next step | Pipeline, `core/pdf.py` | Pipeline | The damage check still works; temporary files always removed |
| 3.5 | Download once for scan, split and cut | Pipeline | Pipeline | Nothing opens the file before a clean scan |
| 3.6 | Send more pieces at once from the browser (3 to 6) | `web/src/foundation/lib/chunkedUpload.ts` | Foundation | Resume still works; try a slow connection |
| 3.7 | Check references for several pages at once | Pipeline | Pipeline | Same answers in the same order; do after 1.1 |

I would not shorten Azure's first check for a result (part of a5) without a measurement: Microsoft advises checking no more than once every 2 seconds.

### Step 4. Changes to what we send the AI or how we read

Each sits behind its own setting, off by default. Build them all, then test each against the same pages in **one approved paid run** (Y6), so an accuracy drop can be traced to its cause. The accuracy rule above decides: any drop beyond noise in any measure means it stays off.

| # | Change | Expected gain | Main risk |
|---|---|---|---|
| 4.1 | Switch on `AI_STRICT_FLAT_NULLS` (a3). Already built. | 1 to 2 min on 39 pages (modelled) | Provider may still refuse the form; send one call first |
| 4.2 | Find copies after reading, before the AI step | One page's AI work per copy | A wrong match would leave a page with no facts, so only skip copies already set aside today |
| 4.3 | Stop asking for `printed_dates` | Less to write; not measured | It may help the AI reason even though we ignore it |
| 4.4 | Check a page's references in one call | Fewer calls | Answers mixed up between references |
| 4.5 | Use Azure Read, not Layout | About 85% off list price; speed unknown | Handwriting and reading order |
| 4.6 | Prompt caching on Bedrock (b3) | Lower cost and quota use on Bedrock | Low; test on Bedrock itself |
| 4.7 | Send fewer than 10 pages per call on Bedrock (b4) | Fewer answers cut off and asked again. At about 2,300 tokens a page, 10 pages need about 23,000, over the 16,000 limit. | More calls, so more repeated input. The direct route already sends 3. |
| 4.8 | Word ranges in place of word lists | Possibly large; not measured | Wrong ranges passing (rule 2). Try last. |

### Step 5. Larger changes, only if still needed

| # | Change | Condition |
|---|---|---|
| 5.1 | Start the AI on pages as soon as they are read (b2) | Needs a rule for facts that depend on the next page |
| 5.2 | One pass for scan, cut, draw and store | Only if step 0 shows this part is still slow |
| 5.3 | Encrypt words per page, not per word | About 18 API files plus deletion and access rules depend on the current form. Measure first; needs a decision record. |
| 5.4 | Batch mode and more workers (a6) | After its limit is fixed, for several bundles at once or 4,000 pages |
| 5.5 | Fingerprint the file while uploading | Changes the upload interface and resume |

## 6. Order and targets

1. Save the work (Y1), then measure (Y2). Send the Azure request now, since the wait is theirs, and confirm the AWS increase.
2. Step 1, then measure again.
3. Step 2, with step 3 alongside.
4. Step 4 in one paid run.
5. Step 5 only where the numbers call for it.

| After | 39 pages | 1,000 pages |
|---|---|---|
| Steps 1 and 3, with 4.1 | 2 to 3 min | 10 to 15 min on the direct route |
| Step 2 | Ready to read in under 1 min | Ready to read in about 2 min; all facts in 2 to 9 min, depending on limits |

These are decision 0047's modelled targets, not promises. Its estimate of hours on Bedrock rested on the old limit. With 50 calls at once, Bedrock should also take roughly 9 min for the facts in 1,000 pages, using about 15 million quota tokens (modelled, if it writes as fast as the direct route). This has not been timed.

### The 5-minute target

**Target:** ready to read in under 5 minutes at any size, and all facts in under 5 minutes up to 4,000 pages, with the accuracy rule met. The clock starts when the upload finishes.

| Pages | Reading | Facts, after step 1 | AI calls at once for 5 min | AWS tokens a minute for 5 min | Azure pages a second for 5 min |
|---|---|---|---|---|---|
| Limit today | | | 50 | 20 million (agreed, not confirmed live) | 15 |
| 1,000 | about 1.5 min | about 9 min | about 150 | about 5 million | about 8 |
| 4,000 | about 5.5 min | about 36 min | about 600 | about 20 million | about 33 |
| 10,000 | about 14 min | about 1 h 30 min | about 1,500 | about 50 million | about 83 |

All modelled, in proportion to page count, allowing 2 minutes for reading and 3 for facts. Splitting, copies and saving are extra and not measured at this size.

Getting there makes 5.1 (overlap the steps) and 5.4 (batches and more workers) necessary, along with more Azure capacity (Y4) and shorter AI answers (4.3, 4.8). Above 4,000 pages it also needs a higher AWS limit. None of these is worth having if it fails the accuracy rule.

## 7. Limits of this check

- No production timings exist after 22 December that I have seen.
- I did not confirm that the AWS increase is live, or the daily limit. The figures come from the AWS email as you passed it on. I also did not confirm the Supabase pool size, or the worker's CPU and memory.
- Work in progress on `chore/sleep-when-idle` changes how the worker starts and wakes. Finish it first, and include the wake-up time in the measurement.

## 8. ChatGPT's recommendations

To be added. For each one: is it already here, does it agree with the code, and does it change the order above?
