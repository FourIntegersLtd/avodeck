# Focused review: final clarifications (second reviewer, sixth round)

Date: 1 January 2027. Basis: `main` at `d1ddfad3`. Design clarification only: no code, pack, migration or configuration changed; no model called; no tests run. Labels **measured**, **estimated**, **unverified** as before. Only the five requested sections follow.

---

## A. AI-positive findings and sign-off: recommendation

**Recommendation: policy B.** An AI `clear` grade on a non-core entry makes its page `must_read`; `may` stays a prioritised candidate whose non-review is disclosed. I withdraw the rule-1 argument: a relevance grade is a retrieval decision about whether words bear on an issue, which rule 1 permits, and the model still says nothing about what the record means for breach. The argument that a model failure should not change the expert's duty survives only in one direction, and policy B respects it: the AI can add to the mandatory set and can never remove from it, so the only failure mode it introduces is over-inclusion, which costs reading time, never coverage.

**A.1 Three origins of mandatory review, kept apart.** `must_read` on a page is a set of origins, not a flag:

| Origin | Set by | Queue label | Check fix code |
|---|---|---|---|
| `core` | pack rules (always_show, period, undated) | core records | S09 (existing) |
| `processing_exception` | page flags (unreadable, OCR failed, extraction failed, nothing listed, no words, see C) and run-end entry states (`failed*`, `not_returned`, `cannot_assess`) | pages we couldn't read / list / check | new, one per label |
| `ai_positive` | a `clear` grade on any entry of the page in the latest completed screening run, for any confirmed issue | likely relevant to [issue], found by the screening | new |

A page may carry several origins; the UI shows the highest in the order above, the sign-off screen and appendix count every origin separately, and the appendix names, for `ai_positive` pages, the issue and that the screening found it. Before the blind read the queue shows the page, the issue and the origin only; never the reason key or the words (rule 3 unchanged).

**A.2 Sign-off model.** The check blocks while any `must_read` page of any origin is unread. Opening the page is the only way to satisfy it, for every origin, exactly as for `nothing_listed`; there is no "dismiss" action, because a dismissal would be a judgement the product would then have to record and defend. `may` pages are not blocking; the sign-off screen states, by issue, how many the expert did not open, and the appendix lists them. Whether `may` also blocks is a pack setting (`ai_screening.requires_read: [clear]` by default, `[clear, may]` if the founder prefers), so the policy is changeable without code.

**A.3 Runs.** The latest completed run decides `ai_positive` origins. A page read under an earlier run stays read. A page flagged `clear` by an earlier run and not by the latest (after a rerun caused by source or configuration change) loses the origin but is listed in the appendix as "flagged by an earlier screening, not by the final one", so nothing the expert was once shown disappears from the record. Within one run nothing ever lowers (unchanged).

**A.4 Workload.** On synthetic-mrs-a the mandatory set is already large before any AI: 540 of 644 listed pages are core by the pack rules and all 174 unlisted pages are exceptions (**measured**, fourth round), so at most 104 pages there could gain `ai_positive`. That fixture is letter- and result-heavy; a bundle with a larger share of GP consultation entries has a smaller core and the AI's contribution to workload is correspondingly larger. I cannot give a rate: the planted bundles may not be used for recall figures and there are no recorded `clear` grades yet. PR 11 (spot check on recorded answers) reports the `clear` count per bundle and per issue; until then the expected workload is **unverified**.

**A.5 False positives.** A false `clear` costs one page opened and set aside by the expert; a false `none` under policy A costs a relevant page unread at sign-off. The asymmetry favours B. Two guards against an over-inclusive run, neither of which removes an origin: the run record stores the `clear` share of screened entries, and when it exceeds a pack threshold (`ai_screening.clear_share_warning`, default to be set after PR 11) the sign-off screen and the appendix say so in plain words, and the founder is alerted through the usual job warning. No automatic lowering, no blocking.

Deltas to the fifth-round PR plan: PR 5 gains the origin set and the `ai_positive` origin; PR 8 gains the pack settings above and the appendix rows; PR 1 is unchanged.

---

## B. Final issue-assessment output contract

**B.1 Shape.** Accepted as proposed, with the grade enum and the server checks made explicit. Per entry:

```json
{"entry": "e07",
 "assessed_issue_ids": ["i1", "i2", "i3", "i4", "i5"],
 "positive_results": [
   {"issue": "i1", "grade": "clear", "reason": "symptom", "supporting_word_ids": ["p12w40", "p12w41"]}
 ]}
```

or `{"entry": "e07", "cannot_assess": true}` and nothing else.

Schema (Bedrock structured output, enumerated from the batch and the case): `entry` enum `e1…eK` for the batch's K entries; `assessed_issue_ids` items enum `i1…iN`, `minItems: N`, `maxItems: N`; `positive_results` items with `issue` enum `i1…iN`, `grade` enum `clear | may`, `reason` enum of the pack's reason keys, `supporting_word_ids` 1 to 12 strings. `cannot_assess` is a separate branch (`oneOf`) so an entry cannot carry both. Whether constrained decoding honours `uniqueItems` is **unverified**, so the server does not rely on it.

**B.2 Server checks, in order, per entry.** Each failure is `failed(schema)` for that entry only, retried once in a later batch as in the fifth round, then terminal and a processing exception for its page.

1. `entry` label maps to an entry of this batch; each label appears once in the response; a label absent from the response is `not_returned`.
2. `assessed_issue_ids` as a set equals the confirmed issue set supplied; no duplicate, no unknown id. Only when this passes does an issue absent from `positive_results` become `none`.
3. Every `positive_results.issue` is in `assessed_issue_ids` and appears at most once.
4. `supporting_word_ids` non-empty and a subset of the entry's own sent words (existing check, `focus_read.py:173`); `reason` a pack key.
5. `assessed_word_ids` recorded server-side from the words sent (unchanged). For `none` the provenance is `assessed_word_ids` alone; for `clear` and `may` both sets.

A response that ends with `stop_reason = max_tokens` is treated as truncated regardless of whether it parses: every entry of the batch not already stored is `not_returned`, the batch is re-dispatched split in two, and the run record counts the truncation. Truncation never produces a `none`.

**B.3 Alternative considered.** A dense array of N graded results per entry makes completeness structural (`minItems = maxItems = N`) and needs no id list, but costs roughly N × 12 extra output tokens per entry for the `none` rows (B.4). Sparse with `assessed_issue_ids` is as reliable after check 2 and cheaper above N = 2, so it is the contract. The two are interchangeable behind the same server checks if measurement says otherwise.

**B.4 Output tokens by number of issues.** Token counts below are **estimated** from the JSON shapes, not measured; PR 2 measures them. Per entry: fixed framing ≈ 15 tokens, each assessed id ≈ 3, each positive result ≈ 35 (issue, grade, reason key, two to four word ids). Positive results per entry: expected case 0.1 per issue (one issue in ten positive), worst case every issue positive.

| Confirmed issues N | Sparse, expected (tokens) | Sparse, worst case | Dense, expected | Dense, worst case |
|---|---|---|---|---|
| 1 | 21 | 53 | 30 | 47 |
| 3 | 34 | 129 | 61 | 141 |
| 5 | 48 | 205 | 92 | 235 |
| 10 | 80 | 395 | 170 | 470 |

Dense = 15 + N × 12 for the `none` rows + positives × 23 extra. The fifth round's "≈ 40 per entry" was the three-issue expected case and is not a sizing constant; batch sizing in D uses the worst case.

---

## C. Zero-word and processing-exception invariant

**C.1 What the code does today (read, not run).** An entry's words are the OCR words whose `n` lies in `first_n..last_n` on its page (`focus_text.words_of`). The AI read job builds the batch's items and drops any entry whose range holds no words before the request is made (`focus_read_job.py:227-236`, "one with no words has nothing to ask about"). The entry is not claimed, not sent, and is stored as `not_read` with no grade (`focus_read_repo.store_batch`). Its only visible effect is that the route's run counts it in `not_covered`, so the route reads `partial`. Nothing marks the page, nothing lists the entry, and the word routes also find nothing in it because there are no words to match. That is the silent bypass the review asks about, and it exists.

**C.2 Can the state occur?** The database does not rule it out. `record_entries` enforces `first_n > 0` and `first_n <= last_n` (migration 0121) and `ocr_words` has `unique (page_id, n)` (migration 0100), but there is no constraint linking an entry's range to existing word numbers, and a page's words can be replaced after its entries were extracted (re-OCR after `needs_clearer_copy`, straightening, a split). Whether re-OCR deletes or re-extracts the page's entries is **unverified**; the `extraction_version` column and the "words changed since they were read" skip in `store_batch` suggest the designers expected drift. A cross-table check constraint cannot express "at least one word in range", so the proof the review asks for is not available from constraints alone. The invariant must be enforced by the accounting and proven by tests.

**C.3 Invariant.** *Every live entry on a page that is not set aside is in exactly one of: screened (a `completed` processing state for the latest run), excluded by a rule that makes its page `must_read`, or core.* Concretely, an entry with no usable words gets processing state `not_eligible(no_words)` for the run, and its page gains the `processing_exception` origin with the label "pages with entries we couldn't read", unless the page already carries `unreadable`, `ocr_failed` or `extraction_failed`, which subsume it. The same state covers an entry whose words are all below the pack's `min_ocr_confidence` and that the deterministic sort did not already place in `unreadable` (today it does; the state is a belt for the braces). `not_eligible(no_words)` is neither a failure nor a classification and is counted on its own line in the appendix.

**C.4 Tests that must fail first (PR 1).** (a) An entry whose range holds no OCR words on a page with no other flag makes the page `must_read` with the new label and blocks sign-off until read. (b) After the page's words are replaced so the range is empty, a rerun moves the entry to `not_eligible(no_words)` and the page gains the origin; the earlier run's rows are untouched. (c) Accounting test over the synthetic fixture: every live entry not set aside is core, `completed`, or on a `must_read` page; the test enumerates the three sets and asserts they cover the entries with no remainder. (d) A database test that `words_of` over every fixture entry is non-empty, so the fixtures themselves do not hide the state. Also in PR 1: the AI read job must stop dropping wordless entries silently and record the state instead; today's `not_read` row without a grade is where the state is written until PR 8 replaces the table's status set.

---

## D. Revised performance and progressive-state definition

**D.1 Four marks, recorded per run and shown to the expert as they happen.**

| Mark | Meaning | Target | Status of the claim |
|---|---|---|---|
| 1 `sorted_at` | deterministic sort done: core, exceptions, typed evidence, meaning order; every page has a queue | under 5 minutes from ingest complete | estimated seconds to low tens of seconds for 4,000 pages; untimed |
| 2 `first_ai_answer_at` | first screening batch stored | under 5 minutes | mark 1 plus one batch latency; latency **unverified** |
| 3 `screened_at` | every eligible entry `completed`, `failed*`, `not_returned`-final or `not_eligible`; run is `screened` or `screened_with_exceptions` | as fast as capacity allows, with every entry and every issue assessed | estimated below; needs a live benchmark |
| 4 `core_graded_at` | optional core grading done | none | non-gating |

Marks 1 and 2 are availability targets. Sign-off depends on mark 3 and on the expert's reading, never on marks 1 and 2 alone; until mark 3 the sign-off screen says screening is still running and shows the count of entries still `pending`. The five-minute objective is met only by marks 1 and 2, and never by narrowing the population, dropping an issue, or accepting an incomplete entry.

**D.2 Batch sizing.** Sized per batch at dispatch, never a constant, from: N confirmed issues, each candidate entry's token length (target entry only), the input budget, the output budget and the model's maximum output. Output per entry is the worst case from B.4, `o_max(N) = 15 + 3N + 35N`, so no valid response can be truncated by the model's limit; the expected case is not used for sizing because a truncated batch costs more than the entries saved. With `MAX_TOKENS = 8192` and a 15 percent margin the output budget is 6,963 tokens. Entries per batch `K = min(60, floor(6963 / o_max(N)), floor(input_budget / mean entry tokens))`, and a batch also closes at the existing page limit. The input budget is not binding at target-only input (≈ 120 tokens per entry, **estimated**; 60 entries ≈ 7,200 plus ≈ 2,000 cached system).

| N | `o_max` | K (entries per batch) | Requests for 4,510 non-core entries |
|---|---|---|---|
| 1 | 53 | 60 (cap) | 76 |
| 3 | 129 | 53 | 86 |
| 5 | 205 | 33 | 137 |
| 10 | 395 | 17 | 266 |

Once PR 2 has measured output per entry on recorded answers, a pack or cell setting may replace the worst case with a measured upper percentile; the truncation rule in B.2 stays as the backstop either way.

**D.3 Time to mark 3.** Model from the fifth round, T ≈ max(requests / R, requests × L / (60 × C)) + L + one retry tail, all inputs **unverified** (R is the kit's rpm, C its concurrency, L batch latency). One case alone, R = 19, C = 8, L = 20 s, retry tail 40 s:

| N | Requests | Dispatch-bound (min) | Mark 3 ≈ (min) | At kit defaults R = 5, C = 3 (min) |
|---|---|---|---|---|
| 1 | 76 | 4.0 | 5.0 | 16 |
| 3 | 86 | 4.5 | 5.5 | 18 |
| 5 | 137 | 7.2 | 8.2 | 28 |
| 10 | 266 | 14.0 | 15.0 | 54 |

So mark 3 scales with the number of confirmed issues, roughly doubling from three to ten issues, and doubles again per concurrent 4,000-page case sharing the limiter, and shares the lane with entry extraction (≈ 400 calls per 4,000-page ingest) while a bundle is being processed. At the as-built cap of 30 entries per call the N = 1 and N = 3 rows become 151 requests and about 9 minutes. Quota: at the worst-case output the N = 10 row is ≈ 266 × (9,200 + 10 × 395 × 17) ≈ 20M quota tokens, which at an unverified 3M TPM is a 7-minute floor by itself; the expected case is about a third of that. None of these rows is a promise; the live benchmark in E.4 turns them into one or corrects them.

**D.4 Expert-facing wording.** "Your records are sorted and the first likely-relevant pages are ready" at mark 2; "Screening finished; N pages were found likely relevant that you have not yet opened" at mark 3; "Screening still running: N entries to go" in between. Sign-off wording states marks 3's result and the unread counts by origin.

Deltas to the PR plan: PR 7 gains the dynamic batch sizer and the truncation rule; PR 2 records the four marks and output tokens per entry and per issue; PR 8 uses the contract in B.

---

## E. Remaining founder decisions

1. **Adopt policy B**: AI `clear` makes the page mandatory under a distinct `ai_positive` origin; `may` is prioritised and its non-review disclosed. My recommendation is yes, as a pack setting with `[clear]` the default.
2. **Whether `may` also blocks sign-off.** Recommendation: no, until PR 11 shows the `may` volume on recorded answers.
3. **The two separately measured targets**: marks 1 and 2 under five minutes as the product promise; mark 3 reported with the estimates above until benchmarked. Agreeing this wording closes the five-minute question.
4. **One approved live benchmark** on the synthetic bundle (Sonnet, then Haiku) to measure batch latency, output tokens per entry at N = 1, 3, 5 and 10 confirmed issues, and 429 behaviour; nothing before PR 7 depends on it.
5. **Kit rpm and concurrency in production**, set from the benchmark, not before.

Settled by this round without a decision: the output contract in B, the zero-word invariant in C with its PR 1 tests, worst-case batch sizing as the default until measured. Still **unverified**: every latency and token figure above, whether re-OCR re-extracts entries, whether constrained decoding honours `uniqueItems`, whether limiter state is shared across worker processes, and account quota values.
