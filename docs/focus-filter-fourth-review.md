# Focused review: fourth-round response (second reviewer)

Date: 1 January 2027. Basis: `main` at `d1ddfad3`. Investigation only: no code, pack, migration or configuration changed; no model called; no tests run. Every number below comes from the synthetic fixtures (`synthetic-mrs-a`, the planted focus bundles) or from AWS documentation fetched today. None is a claim about real records.

Legend for figures: **measured** (computed from repository files today), **estimated** (arithmetic over measured inputs plus a stated assumption), **unverified** (needs a measurement or an account check we have not made).

---

## A. Corrections to the third-round report

### A.1 Numerical

| # | Third round said | Correct | Evidence |
|---|---|---|---|
| 1 | "The kind rule alone makes 84% of listed pages core" | All core rules together: 540 / 644 = **83.9%**. Kind rule alone (no dates needed): **525 / 644 = 81.5%** of listed pages, 2,008 / 2,975 = 67.5% of live entries. 504 / 644 = 78.3% is the kind figure after reason precedence (undated → period → kind) attributes period pages first; it is not "kind alone". | `expected/entries.json`, `expected/pages.json`, `core_reason` order in `api/app/core/contracts/focus.py` |
| 2 | Period and undated figures presented as if from event dates | `entries.json` has no `event_date`. The period rule was evaluated with the earliest same-kind fact date as a stand-in. Only the kind-rule figures are reliable; period and undated figures (the 15 extra pages, 540 − 525) are illustrative. Marked so wherever they appear below. | `entries.json` fields: `first_n, kind, last_n, page` |
| 3 | 75 batches for 4,510 non-core entries at 60 per call | 4,510 / 60 = 75.2 → **76** calls. And the code today sends **30** per call (`MAX_ENTRIES = 30`), so the as-built figure is **151** calls. | `api/app/features/pipeline/focus_read.py:38` |
| 4 | "Pages with no entries are always must-read" | Wrong. `entries_unread_pages` returns only pages where entry extraction **failed** (`entries_failed_at` set). A page extracted with zero entries is not forced, not counted and not shown in any queue: a silent exemption in the current code. | `api/app/core/contracts/record_entries.py:95-104`; `checks.py:699` |
| 5 | "BM25 adds no recall over the word matcher" | Re-examined with the real pack terms over the 29 planted bundles (section A.4). Any-token retrieval finds planted rows the phrase matcher misses, at a large cost in irrelevant rows. It widens candidates; it does not rank better. | scratch experiment, counts in A.4 |
| 6 | Latency figures given as p50/p95 | They were assumptions. No batch has been timed against Bedrock from this repository. Section F labels them **unverified** and gives the measurement plan. | no timing data in repo |
| 7 | Sonnet 5.5 quota "3M TPM" | The General Reference row whose name we could read says Sonnet **5**: 3,000,000, not adjustable. A second row's description reads "…for Anthropic Claude Sonnet 5.5", 3,000,000, not adjustable, but its name was truncated in the fetch. Treat as description-level evidence. Haiku 5.5: 5,000,000, not adjustable (name read). The account's actual values are **unverified**. | `general/latest/gr/bedrock.html` fetched today |

### A.2 Logical

1. **Screening population contradiction (C.1 vs I.6).** C.1 said the AI reads only entries with no lexical or structural signal; I.6 said all non-core entries not already raised. Both are "leftovers only", stated inconsistently. Resolved in section C: the population is **all readable non-core entries** (option C), and the AI's grade only orders within a priority group.
2. **Ticking a weak term made it broad.** Selection and evidence strength were one attribute. Section B.3 separates them.
3. **`ready_with_gaps` plus acknowledgement.** Acknowledging a gap is not reviewing the source material. Section E removes the state and the button.
4. **Context entry ids without word ids** could let the model cite a neighbour it was never asked to grade. Section D fixes the provenance to the target entry's words only.
5. **Unlinked entries.** I treated pages 901–915 as an exclusion case. In the database an entry without a page cannot exist (`record_entries.page_id … references app.pages(id) on delete cascade`, migration 0121). The fixture's 15 entries on pages 902–915 are a fixture inconsistency: OCR recordings run to page 915, `pages.json` stops at 900, so `pages.json` is the incomplete side. One real gap remains: `_core_read_in_full` keeps a core entry only if `i.states.get(e.page_id)` is not `None` (`checks.py:690-694`). If a page ever fell out of the state map the entry would drop silently. The check should fail with a `fix` when any core entry's page is missing from the map, and pages are never deleted in the product (duplicates are set aside), so the cascade must not be reached; a test should assert both.

### A.3 The 174 pages with no record entry (synthetic-mrs-a, measured)

All 174 are live pages (not duplicates), none flagged `expected_low_confidence`.

| Attribute | Breakdown |
|---|---|
| Text source | OCR 129, embedded (born-digital) 45 |
| Quality | scan 82, born_digital 45, fax 30, poor 17 |
| Source type | result 96, hospital_letter 35, hospital_notes 21, referral 12, gp_record 9, letters 1 |
| Fixture group | p2 101 (lab copies `p2-labcopy-NP*`, night obs chart), fill 44 (filler letters and lab sheets), wv 13, gp 8 (appointment and task lists), ng 6, gpc 2 (insurance report, fit note) |
| Expected facts on page | 0 facts: 135; 1 fact: 35; 56 facts: 2 (appointment and task lists) |
| OCR words (129 pages with recordings) | deciles 74–131 words; none with 0 words; 125 of 129 ≥ 60 words |
| OCR confidence (those 129) | deciles 0.86–0.98; none below 0.80 |

Reading of this: these are content-bearing pages (lab result copies, observation charts, administrative lists, filler correspondence) that the fixture author did not segment into record entries. None is blank, none is low confidence, none is an OCR failure. The 96 unlisted result pages carry 0 expected facts each, while the 205 listed result pages average 3.4: the fixture is internally consistent that these are "results without a clinical entry", but that is a fixture authoring choice, not evidence that real bundles have such pages.

**What existing code can and cannot distinguish.** Columns on `app.page_analysis` and `app.pages` today: `stage`, `word_count`, `phash`, `minhash`, `printed_dates`, `needs_human`, `reason`, `model_id`, `extracted_at`, `entries_extracted_at`, `entries_failed_at`, `references_checked_at`, `retry_job_id`; `pages.split_of_page_id`, `straightened`, `needs_clearer_copy`, duplicate set-aside.

| Class asked for | Distinguishable today | How |
|---|---|---|
| OCR failed | yes | `extracted_at` null, or `needs_human` with `reason` |
| Entry extraction failed | yes | `entries_failed_at` set (forced today) |
| Extracted, zero entries | yes, but nothing consumes it | `entries_extracted_at` set and no rows in `record_entries` for the page |
| Unreadable (below pack `min_ocr_confidence`) | yes | per-word confidence in OCR words |
| Duplicate / superseded | yes | set-aside, `split_of_page_id` |
| Confirmed blank | proxy only | `word_count` near 0; no blank classifier |
| Administrative vs clinical content | no | no classifier; `source_type` is document-level |
| Content present but unsegmented | no | indistinguishable from "administrative" without a new signal |

Position: none of these pages is exempted. Section E gives them `must_read = true` with `processing_state = nothing_listed`, in their own queue, blocking sign-off until read. Building a blank or administrative classifier is not proposed; it would be a new AI task with its own evaluation and the fixtures give no ground truth for it.

### A.4 Phrase matcher versus any-token retrieval (planted bundles, measured, approximate)

Run today over the 29 planted bundles with the real `focus_topics.yaml` terms and abbreviations. Approximation: the phrase side is exact normalised-token-sequence containment (the matcher's `exactly`); it omits `nearly` (one edit per word) and the `not_followed_by` / `not_preceded_by` guards, so both sides overstate abbreviation hits equally. Counts only, per the fixture README.

| | Planted rows hit (of 492) | Irrelevant rows hit (of 1,384) |
|---|---|---|
| Phrase containment (current matcher, approx.) | 178 | 27 |
| Any query token present (BM25 score > 0) | 303 | 268 |
| BM25 top-k at the same budget as phrase (k = phrase hits per bundle) | 143 | 62 |

Extra planted rows any-token finds that phrase misses: 125; their mean BM25 rank within their bundle is about 20 of ~65 rows, i.e. mid-list, not near the top. The shared tokens that produce them are generic (`pain`, `right`, `clinic`, `dose`, `aorta`). So: BM25 as a **ranker** at equal budget is worse than the phrase matcher; BM25 as a **candidate widener** recovers planted rows at roughly two irrelevant rows per planted one. That is acceptable only as input to the AI read (which decides), never as a raise shown to the expert. Position in B: optional, in-process, no external engine, feeding the AI screening order only.

---

## B. Final agreed target architecture

### B.1 One diagram

```
 bundle pages ──► OCR words ──► record entries (page_id, first_n..last_n, kind)
                                        │
                                        ▼
             ┌──────────── 1. deterministic sort (seconds) ────────────┐
             │ core rules (pack always_show, period, undated)          │
             │ word matcher (exactly / nearly / guarded / together)    │
             │ rules routes (result/drug/appointment rules)            │
             │ meaning route (embeddings, whole-entry provenance)      │
             │ unreadable / extraction-failed / nothing-listed flags   │
             └───────────────────────────┬───────────────────────────┘
                                         ▼
                  entry status: must_read · evidence_tier · processing_state · issue_links
                                         │
                ┌────────────────────────┴────────────────────────┐
                ▼                                                 ▼
   2. AI screening, non-core (T-07d, batched)        3. optional AI grading, core
      population: all readable non-core entries         navigation only, never gating,
      output: grade + target word ids + reason key      starts after 2 completes
      never lowers a deterministic raise
                │
                ▼
   page status = aggregate over its entries (+ page flags)
                │
                ▼
   review queues ──► expert reads ──► page_reads (blind read 423) ──► verify at citation
                │
                ▼
   sign-off check: every must_read page read; exceptions listed in the appendix
   run record: resolved model ids, prompt hashes, pack snapshot, entry fingerprints
```

### B.2 Stage descriptions

1. **Deterministic sort.** Unchanged inputs and routes (core rules, word matcher, rules routes, meaning route). Change: the output is the four-property status (section E), not a numeric score. Every raise keeps its route, reason key and word ids. The sort also emits page flags: `unreadable`, `extraction_failed`, `nothing_listed` (extracted, zero entries). Finishes before any model call; the expert can start reading core pages at once.
2. **AI screening of non-core entries.** Contract in section C. Progressive: each completed batch updates entry statuses; the queue re-orders within priority groups as grades arrive.
3. **Optional AI grading of core entries.** Same contract, run after stage 2 completes, flag-gated, never a condition of sign-off. It only orders the core queue.
4. **Review.** Queues in fixed priority: must-read pages (core, unreadable, extraction-failed, nothing-listed), then non-core by evidence tier, then the rest. Nothing is hidden.
5. **Sign-off.** `_core_read_in_full` extended to every `must_read` page (section E.4). The methodology appendix lists every exception with its `processing_state`.
6. **Run record.** Section D.4.

### B.3 Term model (item 6)

A term row per topic, never a union across topics:

| Attribute | Meaning | Who sets it |
|---|---|---|
| `topic_key` | the topic this instance belongs to | pack |
| `text`, `variants` | phrase and OCR variants | pack; expert may add |
| `auto` | searched without the expert ticking it | pack |
| `enabled_by_expert` | the tick | expert |
| `strength` | strong / moderate / weak (pack-defined meaning) | pack |
| `strength_conditions` | e.g. `requires_nearby: [..]`, `requires_kind: [..]` that lift weak to moderate | pack |
| `guards` | `not_followed_by`, `not_preceded_by`, `exact_only` | pack |

Rules: the tick changes `enabled_by_expert` only. A weak term stays weak when ticked unless a `strength_condition` is met on that entry. A term appearing under two topics is two rows; each keeps its own guards; a raise records which row produced it. No "highest strength across topics" is computed. Expert-added terms are `weak` with no guards until a pack release gives them more; the UI says so in plain words.

---

## C. Final screening contract

**C.1 Which entries the AI reads.** Every entry that is (a) not core, (b) not on an unreadable, extraction-failed or set-aside page, and (c) has OCR words. Deterministic raises do **not** exclude an entry (option C). Ordering of batches: entries already raised by a deterministic route first (so the expert's first AI-graded results land on the rows they will read first), then BM25 candidates if enabled, then the rest in page order. Core entries are read only in stage 3 when the flag is on.

**C.2 What the AI receives.** For each target entry: its label, its OCR words with ids (after `pii.strip`), the entry kind, and the previous and next entry on the same page as plain stripped text without ids, marked as context. The issue texts and the pack's reason keys and vocabulary come from `pack.prompt_context()`. No names, identifiers or dates of birth. No question asks for an opinion or prose.

**C.3 What it returns.** Per target entry, exactly: `entry` label, `grade` (clear / may / none), `reason` (one pack reason key or null), `word_ids` (from the target entry only, non-empty for clear and may). Schema-enforced as today (`output_schema`).

**C.4 What it cannot do.** It cannot lower anything: a deterministic raise with grade `none` keeps its tier and only moves to the bottom of that tier's AI-ordered list. It cannot raise to `must_read`. It cannot cite context words (rejected by validation). It cannot produce a reason outside the pack list.

**C.5 Failure handling.**

| Event | Entry `processing_state` | Effect |
|---|---|---|
| Batch answered, entry graded | `completed` | tier ordering updated |
| Batch answered, entry missing from answer | `not_checked` | re-asked once in a later batch; then `cannot_assess` |
| Schema refused twice (`AiKit`) | `cannot_assess` | all entries of the batch |
| Model call fails twice (retry exhausted) | `failed` | entries keep deterministic tier; page gains `must_read` (E.3) |
| Model refuses or returns nothing usable | `cannot_assess` | same as failed for sign-off |
| Entry text too corrupted (below pack confidence) | `n/a` | entry is on an unreadable page: page already `must_read` |
| Page has no entries (extracted) | page `nothing_listed` | page `must_read` |
| OCR failed | page `extraction_failed` or `needs_human` | page `must_read` |
| `ProcessingPaused` (busy, unavailable, key service) | `not_checked` | job resumes; status shows "screening paused", never "complete" |

Terminal states for the screening run: `screened` only when every eligible entry is `completed`; otherwise `screened_with_exceptions`, and every non-completed entry's page is `must_read`. The word "complete" is never shown while any batch is pending.

---

## D. Provenance and blind-read contract

**D.1 Choice: Approach A, strictly.** The model sees neighbouring entries for interpretation only. Provenance is the target entry's `word_ids`, validated against that entry's words as today (`focus_read.py:173`). A raise may never claim a neighbour supports relevance.

**D.2 Limitation and how it is handled.** When relevance depends on a neighbour (an abnormal result whose comment is the next entry), the model may grade the target `may` with a pack reason such as `depends_on_nearby` and cite the target's words; the neighbour is itself a target in the same or a later batch, so it gets its own grade and its own word ids. The expert sees two raises on one page, each with its own highlight. Nothing is lost; nothing is cited that the model was not asked about.

**D.3 Why not Approach B now.** B (context entry ids, page ids and word ids validated against their own sources) is sound, but a context page may be one the named expert has not read. Showing a highlight from an unread page breaches rule 3's intent even if the 423 gate holds for the facts route. B would need a "pending until that page is read" state per context citation. That is extra machinery for a case D.2 already covers. B stays on `deferred.md` with this note.

**D.4 Embedding provenance.** A meaning-route raise cites the whole entry: `first_n..last_n` word ids, the embedder model id and version, the query id. Never a sub-span: the vector was made from the whole entry, so any smaller span would be invented.

**D.5 Blind read.** Unchanged: `GET /pages/{n}/facts` is 423 until that person's read is recorded. Raises and AI grades are never returned by that route before the read. Queue lists show page numbers and tiers, not highlights.

**D.6 Run record and reproduction (item 9).** One `focus_runs` row per sort (immutable) carrying: resolved `model_id` per task (the bare in-region id as `ai_calls` records it, never the role name), `prompt_version` and prompt hash, `pii_strip_version`, `embedder_model_id` and version, `pack_version` with a pack snapshot hash, kit settings (batch size, max tokens, thinking disabled), and an `entry_set_fingerprint` (hash over entry ids and their stripped-word hashes). Entries are versioned, not updated: an OCR word edit or an entry split supersedes the entry row and the next sort gets a new fingerprint; the old run still points at the old rows. What each change means:

| Change | Old run still reproducible? | Because |
|---|---|---|
| OCR words edited | yes | superseded entry rows keep the old words (encrypted, case key) |
| Entry split | yes | same |
| PII stripping changes | yes, with the version pinned in the run | stripping is deterministic per version |
| Prompt changes | yes | prompt text lives in the build artefact referenced by hash |
| Pack updated | yes | `pack_version` + snapshot hash; packs are in git |
| Embedding model changes | vectors recomputed in a new run | old vectors stay with the old run |

Immutable: the run row, `ai_calls`. Encrypted and versioned: entry rows, OCR words, vectors. Build-artefact-referenced: prompts, schemas, pack content. The model's answers are not stored as text (rule 6); the validated raises are.

---

## E. Final page-level and entry-level status model

**E.1 Entry properties.**

| Property | Values | Set by |
|---|---|---|
| `must_read` | true / false | core rules; page flags; screening exceptions |
| `evidence_tier` | strong / moderate / weak / none | deterministic routes (term strength, rule, meaning top-k), then AI grade orders within a tier |
| `processing_state` | completed / not_checked / cannot_assess / failed / n/a | screening |
| `issue_links` | set of issue ids with the route and reason per link | all routes |

No numeric score is stored or shown. A stronger tier never overrides `must_read`; `must_read` never changes tier.

**E.2 Page aggregation.**

| Page situation | `must_read` | `evidence_tier` | Shown as |
|---|---|---|---|
| any entry `must_read` | true | max over entries | core queue |
| one strong + several weak | false | strong | "strong" with the strong entry highlighted first; others listed |
| entries link to several issues | as above | max | all issues listed, each with its entries |
| unreadable (below pack confidence) | true | n/a | "Pages we couldn't read" |
| extraction failed (`entries_failed_at`) | true | n/a | "Pages we couldn't list" |
| extracted, zero entries | true | n/a | "Pages with nothing we could list" |
| any entry `failed` / `cannot_assess` / `not_checked` at run end | true | as deterministic | core queue with the exception label |
| set aside (duplicate) | false | n/a | duplicates list; never hidden |

**E.3 Run states.** `sorted` → `screening` → `screened` or `screened_with_exceptions` → `expert_review_complete`. `sign_off_blocked` is a derived state from the check, not stored. `ready_with_gaps` and the acknowledgement button are removed.

**E.4 Sign-off rule.** `_core_read_in_full` becomes "every `must_read` page is read by the named expert". An unresolved exception is a `must_read` page; it is satisfied only by reading the page. The appendix lists every exception page with its `processing_state` and the run's resolved model ids. There is no acknowledgement substitute.

---

## F. Corrected performance model

Inputs (synthetic-mrs-a, measured unless stated): 3.64 entries per page; non-core share 31% (illustrative: depends on period); words per derived entry mean 29; word-with-id layout 3.5 tokens per word; plain stripped text about 1.3 tokens per word.

Per-entry tokens (estimated): target with ids 29 × 3.5 ≈ 102; two context entries plain 2 × 29 × 1.3 ≈ 75; framing ≈ 15; **≈ 190 input**. Output: label, grade, 2–6 word ids, reason key, JSON ≈ **50**. System prompt and schema ≈ 2,000, cacheable (minimum 512, explicit caching). Quota cost per batch of 60: 60 × 190 + 2,000 = 13,400 input + 60 × 50 × 10 (output burndown) = 30,000 → **≈ 43,000 quota tokens**. Thinking must be disabled (`bedrock_live.py:212` does so for Sonnet 5); whether Sonnet 5.5 accepts `disabled` is **unverified** (AWS says adaptive thinking cannot be turned off on Sonnet 5.5). If thinking runs, output quota cost is unbounded by this model.

| Phase | 1,000 pages | 2,000 pages | 4,000 pages | Status |
|---|---|---|---|---|
| Entries / non-core entries | 3,640 / 1,128 | 7,280 / 2,255 | 14,560 / 4,510 | estimated |
| Deterministic sort | seconds to low tens of seconds | same | same (BM25 build 0.25 s synthetic) | estimated; not timed in production |
| First AI-prioritised results (first batch back) | one batch latency | same | same | **unverified** latency |
| Batches, 60 per call (as-built 30) | 19 (38) | 38 (76) | 76 (151) | measured arithmetic |
| Quota tokens, all non-core | 0.82M | 1.6M | 3.3M | estimated |
| Quota-bound floor at 3M TPM | < 1 min | < 1 min | ≈ 1.1 min | estimated; quota value **unverified** for the account |
| Request-bound at kit defaults (5 rpm, 3 at once) | 3.8 min (7.6) | 7.6 min (15) | 15 min (30) | measured defaults |
| Latency-bound at 3 at once, 20 s per batch | 2.1 min | 4.2 min | 8.4 min | **assumed** 20 s |
| Latency-bound at 8 at once, 20 s per batch | 0.8 min | 1.6 min | 3.2 min | assumed |
| Optional core grading (stage 3) | 84 batches, 3.6M | 168, 7.2M | 335, 14.4M | estimated; non-gating |
| Daily cap use (700M cross-model) | 0.1% | 0.2% | 0.5% | measured cap; account value unverified |

End-to-end p95 is not twice a request p95. Model: makespan = ceil(batches / concurrency) × batch latency, plus a retry tail = P(any batch retried) × (back-off + one more batch latency). With 76 batches and a 5% per-batch retry chance, about 98% of runs see at least one retry, so the tail is essentially always paid once: e2e p95 ≈ makespan at p95 batch latency + one retry. Every latency term is unverified.

**Conclusions.** The kit's request limiter (5 rpm, 3 at once) is the binding constraint today, not the token quota. Raising it to about 16 rpm and 8 at once makes four minutes for 4,000 pages arithmetically possible **if** batch latency is around 20 s, which no one has measured. On-demand gives no guarantee: Standard tier only, no batch inference for these models in eu-west-2, quotas are ceilings not capacity, and 429/503/529 are possible at any time. A genuine five-minute SLA would need Provisioned Throughput (the only capacity reservation) and a measured latency distribution. The defensible commitment is progressive: deterministic sort in seconds, first AI-ordered results within one batch latency, screening completion reported when it happens and never called complete before.

**Measurement plan (PR 1, recorded answers only, no paid calls):** time the pipeline per stage on the synthetic bundle; count tokens per batch with the kit's tokeniser estimate; record the limiter's queueing time. One founder-approved live run later gives the latency distribution.

---

## G. Final PR plan

Each PR independently testable, core unchanged until PR 9.

| # | PR | Tests that must fail first |
|---|---|---|
| 1 | **Measure.** Stage timings, token counts per batch, limiter wait time, into `ai_calls` and job progress; fix `entries_unread_pages` docstring and add the state-map guard in `_core_read_in_full` (A.2.5) | timing fields present; check fails when a core entry's page is missing from the map |
| 2 | **Run identity.** `focus_runs` row with resolved model ids, prompt hash, PII version, embedder version, pack snapshot, entry fingerprint; entry rows superseded not updated | a second sort after an OCR edit gets a new fingerprint; old run rows unchanged |
| 3 | **Term schema.** Attributes in B.3; per-topic rows; schema file and fixture packs updated; no behaviour change yet | pack loader rejects a union; weak stays weak when ticked |
| 4 | **Status model.** `must_read`, `evidence_tier`, `processing_state`, `issue_links` replace the numeric score; page aggregation (E.2); `nothing_listed` pages forced | page with one strong and weak entries shows strong; zero-entry page blocks sign-off |
| 5 | **Auto terms.** `auto` terms searched without a tick; tick only toggles `enabled_by_expert` | ticking a weak term does not widen matching |
| 6 | **AI read population C.** All readable non-core entries, deterministic raises retained, AI orders within tier, exception states, `screened_with_exceptions`, appendix rows, `ready_with_gaps` removed | `none` never lowers a raise; failed batch makes its pages `must_read` |
| 7 | **Limits.** Token-aware limiter (quota tokens with 10× output), thinking-disabled assertion per model, configurable rpm and concurrency | limiter counts output at 10×; request refused if thinking cannot be disabled |
| 8 | **Haiku role, flag off.** Role added to cell config and allow-list; no path uses it until an evaluation with recorded answers exists | allow-list accepts only the in-region id; flag default off |
| 9 | **Core rules ADR (evidence only).** Proposal with the A.1 figures, clearly marked reliable vs illustrative; no code | spec check passes |
| 10 | **Spot check.** Planted-bundle run on recorded answers once `ai_read/<topic>.json` recordings exist; counts and row ids only | baseline file updated with counts, never percentages |

BM25 as candidate widener is not in this plan. It would be an optional PR after 6 and only if PR 1's measurements show the AI read has spare budget for about two irrelevant candidates per extra planted row (A.4).

---

## H. Remaining disagreements

1. **Five minutes as a guarantee.** I do not accept it as a requirement on on-demand Bedrock. The quota rows are ceilings, the tier is Standard only, and the latency is unmeasured. I accept it as a target for the progressive path once PR 1 gives numbers. Evidence: section F; AWS runtime-quota page states RPM applies to some models only and that quotas govern the account's usage, not capacity.
2. **Core grading in the mandatory path.** Stage 3 costs more quota than all of stage 2 (F) and changes nothing about what must be read. It stays optional and non-gating.
3. **Every zero-entry page as must-read.** Agreed, with the cost stated: on synthetic-mrs-a that is 174 more pages (19% of 900), almost all lab copies and charts. If real bundles look like this the expert reads them; the fixture gives no ground to exempt any. Reconsider only with evidence from real bundles, through an ADR.
4. **BM25.** Not "no recall"; also not a ranker. Optional candidate widener for the AI read, in-process, never shown as a raise. If the first reviewer wants it as a visible route, the A.4 counts (268 irrelevant rows against 303 planted) are the argument against.
5. **Sonnet 5.5 thinking.** If `thinking: disabled` is refused on Sonnet 5.5, the token model in F is wrong by an unbounded amount and the role should not move from Sonnet 5 until a recorded-answer test of the request shape exists. This is a verification item, not yet a disagreement.

Not verified in this round and left open: the account's actual quota values and model entitlements; Bedrock prices; any latency figure; whether `AiKit` sends the thinking-disabled field for every role.
