# Focused review: closure response (second reviewer, fifth round)

Date: 1 January 2027. Basis: `main` at `d1ddfad3`. Design clarification only: no code, pack, migration or configuration changed; no model called; no tests run. Numbers are from the synthetic fixtures or AWS documentation and are labelled **measured**, **estimated** or **unverified** as before.

Accepted from the closure review without further argument: AI positive grades add evidence and raise priority and never lower deterministic evidence; per-issue output; `assessed_word_ids` separate from `supporting_word_ids`; target-entry-only input in the first implementation; classification states separate from processing states; the five-minute arithmetic was wrong (76 requests at 16 rpm is 4 min 45 s of dispatch before the last answer); BM25 deferred; Sonnet 5.5 does not accept `thinking: disabled`.

Two corrections to my fourth round first. The request shape in `bedrock_live.py:212` sends `thinking: disabled` for every model, not per model, so a role moved to Sonnet 5.5 would be refused or ignored until that line is per-model. And the current meaning route does create a pile (`possible`, `score_entry`), which section A changes to ordering only.

---

## A. Final agreed architecture

```
 pages ─► OCR words ─► record entries (page_id, first_n..last_n, kind, event_date, date_basis)
                                │
                                ▼
   1. deterministic sort (no model)
      core rules (pack always_show, period, undated) ─────────────► must_read
      word routes (per-issue terms, strength, guards) ───────────► typed evidence
      structured rules (result / drug / appointment) ───────────► typed evidence
      meaning similarity (whole-entry provenance) ──────────────► ordering only
      page flags: unreadable, ocr_failed, extraction_failed, nothing_listed ► must_read
                                │
                                ▼
   2. AI screening, every readable non-core entry, per issue (T-07d)
      adds ai_positive / ai_possible evidence; never removes evidence
      processing state per entry per run
                                │
                                ▼
   entry status ─► page status (aggregate) ─► queues ─► blind read (423) ─► verify at citation
                                │
                                ▼
   sign-off: every must_read page read; AI-flagged pages not read are listed, not blocking (F.1)
   run record: immutable config · append-only events · rebuilt status · immutable final result
   3. optional AI grading of core entries: ordering only, after 2, flag off
```

Stages in one line each. Deterministic sort runs first and alone decides `must_read`. The AI reads every readable non-core entry against every confirmed issue and can only add. Meaning similarity no longer makes a pile; it orders entries that have no typed or AI evidence yet, and orders `ai_possible` entries among themselves. BM25 is deferred. Codes stay off until licensed. Core AI grading is optional, ordering only, never a sign-off condition.

---

## B. Final AI contract

**B.1 Population.** Every entry that is not core, whose page is not set aside, unreadable, OCR-failed or extraction-failed, and that has at least one OCR word. Deterministic raises do not exclude an entry. Order of dispatch: pages in bundle order, entries already raised by a deterministic route first within the run so the first answers land on rows the expert reads first.

**B.2 Input per entry.** The target entry's stripped OCR words with ids, its kind, its event date if any. No neighbouring entry. The confirmed issues (ids and the expert's issue text, stripped) and the pack's reason keys sit in the cached system prompt. The server records `assessed_word_ids` for the entry from what it sent; the model does not echo them.

**B.3 Output per entry.** Sparse: only issues with a positive grade appear.

```json
{"entry": "e07",
 "issues": [{"issue": "i1", "grade": "clear", "reason": "symptom", "word_ids": ["p12w40", "p12w41"]},
            {"issue": "i3", "grade": "may",   "reason": "follow_up", "word_ids": ["p12w52"]}]}
```

- `grade` is `clear` or `may`. An issue absent from the list is `none` for that issue. An entry the model could not assess returns `{"entry": "e07", "cannot_assess": true}` and nothing else.
- `word_ids` are validated against the entry's own words; any id outside is a schema failure for that entry (not for the batch). `reason` must be a pack reason key.
- `assessed_word_ids` (server-side) is stored with every result including `none` and `cannot_assess`, so every AI-derived value, negative ones included, points at the words assessed. `supporting_word_ids` is the model's `word_ids` per issue.
- Entry labels are positional as today; the schema enumerates `i1…iN` from the case's confirmed issues and `e1…e60` from the batch.

**B.4 Evidence after the AI.** Each issue link on an entry carries its own evidence items, each with `source` (word, rule, ai) and `strength`. The entry's priority for an issue is the maximum over items, and the UI shows the source of the top item.

| Deterministic evidence (issue) | AI grade (issue) | Priority for the issue | Source shown |
|---|---|---|---|
| none | clear | `ai_positive` (between moderate and strong) | AI |
| none | may | `ai_possible` (between weak and moderate) | AI |
| none | none | none; ordered by meaning similarity | — |
| weak | clear | `ai_positive` | AI; the weak word item is kept |
| weak | may | `ai_possible` | AI |
| moderate | clear | `ai_positive` or moderate, whichever the pack ranks higher; default `ai_positive` | AI |
| strong | any | strong | word or rule |
| any | cannot_assess / failed / not_returned | unchanged | deterministic; page gains a processing exception |

`ai_positive` sits below `strong` by default so a specific term or an abnormal-result rule still outranks a model grade; the order of the five levels is a pack setting, not code. Before the blind read the queue shows page, issue and source kind only, never the reason or words.

**B.5 Processing and classification states per entry per run.**

Classification (what the model said): `clear`, `may`, `none`, `cannot_assess`. Processing (what happened to the request):

| Processing state | Meaning | Next |
|---|---|---|
| `pending` | not dispatched, or dispatched and no answer yet | → any below; `ProcessingPaused` leaves it `pending` and the run shows "paused" |
| `completed` | a valid answer for this entry (any classification, including `none` and `cannot_assess`) | terminal for the run |
| `not_returned` | batch answered, entry missing | re-dispatched once in a later batch → `pending`; second miss → `failed(missing)` |
| `failed(schema)` | the entry's row failed validation (bad word id, unknown reason) | retried once in a later batch; then terminal |
| `failed(batch)` | the whole batch failed after `AiKit`'s two attempts (schema refused, timeout, transport, refusal) | terminal for the run |

Every `failed*` and every `not_returned` at run end makes the page `must_read` with the exception label. `cannot_assess` is a classification, not a failure: it also makes the page `must_read`, labelled "the screening could not assess this entry", and is counted separately in the appendix. A rerun is a new run: no state in an earlier run ever changes; the status projection reads the latest run. A new run after source edits gets a new fingerprint (D of the fourth round, tightened in C.4 below).

**B.6 Failure handling at run level.** Run state is `screening` until every eligible entry is `completed`, `failed*` or `not_returned`-final. Then `screened` (all `completed`) or `screened_with_exceptions`. "Complete" is never shown while any entry is `pending`. The appendix lists each exception page with its states and the run's resolved model ids.

---

## C. Final status model

**C.1 Entry.** `must_read` (core rule or page flag or processing exception), `issue_links[]` each with evidence items (`source`, `strength`, `route`, `reason`, `word_ids`) and a priority, `processing_state` per run, `classification` per issue per run. No numeric score stored or shown; meaning similarity is kept as an ordering key only.

**C.2 Page.**

| Situation | `must_read` | Queue | Sign-off |
|---|---|---|---|
| any entry core | yes | core | read required |
| unreadable (pack `min_ocr_confidence`) | yes | pages we couldn't read | read required |
| OCR failed (`extracted_at` null or `needs_human`) | yes | pages we couldn't read | read required |
| extraction failed (`entries_failed_at`) | yes | pages we couldn't list | read required |
| extracted, zero entries (`nothing_listed`) | yes | pages with nothing we could list | read required |
| entry page missing from the state map | check fails with a fix; never silently dropped | — | blocked until resolved |
| any entry `failed*`, `not_returned`, `cannot_assess` at run end | yes | core, with exception label | read required |
| non-core with `ai_positive` | no | by issue, AI-flagged | not required; unread ones listed on the sign-off screen and in the appendix (F.1) |
| non-core with typed or AI evidence | no | by issue and priority | not required; counts reported |
| none of the above | no | everything else | not required; counts reported |
| set aside (duplicate) | no | duplicates | not required |

`nothing_listed` pages enter the mandatory queue at sort time. Opening the page records the read (`POST /pages/{n}/read`) exactly as for any page; that satisfies sign-off for it. There is no other way to clear it.

**C.3 Screening run states.** `sorted` → `screening` → `screened` | `screened_with_exceptions` → (expert) `expert_review_complete`. `sign_off_blocked` is computed by the check, not stored. `ready_with_gaps` and acknowledgement are gone.

**C.4 Run record.** Four parts: `focus_runs` immutable configuration; `focus_run_events` append-only (batch dispatched, batch answered, entry state, with no content); run status a projection rebuilt from events; `focus_run_results` immutable once the run ends (raises, evidence items, per-entry states). The run fingerprint covers, per entry: id, kind, `first_n`, `last_n`, `event_date`, `date_basis`, stripped-word hash, `extraction_version`; per page: source type, unreadable flag, `needs_clearer_copy`, handwriting share, `split_of_page_id`, set-aside; per case: confirmed issues and term configuration hash, pack snapshot hash, resolved model ids, prompt versions, PII-strip version, embedder version, rule-set version. Entry rows are superseded, not updated, so an old run's fingerprint still resolves to the rows it read. Date changes change the fingerprint even when words do not.

---

## D. Performance position

**Inputs (estimated from synthetic-mrs-a).** 4,000 pages ≈ 14,560 entries, ≈ 4,510 non-core. Target-only input ≈ 120 tokens per entry (102 with ids + framing). Output, sparse per-issue: ≈ 40 tokens per entry mean (12 for an all-`none` entry, ≈ 35 per positive issue, assuming a quarter of entries positive on one or two issues); dense (every issue listed, 3 issues) ≈ 100. Output counts 10× against quota.

| Per batch of 60 | Sparse | Dense |
|---|---|---|
| input tokens (with 2,000 cached system) | 9,200 | 9,200 |
| output tokens | 2,400 | 6,000 |
| quota tokens | ≈ 33,000 | ≈ 69,000 |
| 76 batches, total quota | ≈ 2.5M | ≈ 5.3M |
| floor at 3M TPM (quota value unverified) | 0.8 min | 1.8 min |

**Time model.** T ≈ max(76 / R, 76 × L / (60 × C)) minutes + L + retry tail, with R the rpm the kit allows, C concurrency, L batch latency (**unverified**). At R = 16, C = 8, L = 20 s: dispatch 4.75 min, last answer at ≈ 5.1 min, one retry tail (≈ 40 s) ≈ 5.8 min. So 16 rpm is not a five-minute solution. For the whole non-core screen to finish at five minutes with those assumptions and one retry, R must be about 19 and C at least 7; with the as-built 30 per call (151 requests) R must be about 38. The General Reference shows no RPM row for these models in eu-west-2; the rpm is the kit's own setting (`bedrock_rpm_limit`), to be raised only on measured 429 behaviour.

**Shared capacity.** The limiter is one per worker process and covers every Bedrock task in it: screening, entry extraction (T-07b: a 4,000-page ingest is ≈ 400 calls), point sorting and the rest. Whether two worker processes coordinate is **unverified** (the limiter state is in-process as read). With a shared R of 19 and one other 4,000-page case screening at the same time, each case's screen takes about twice as long; while a bundle is being extracted, screening shares the lane with those 400 calls. Account quota is shared across all cases too. Thinking: Sonnet 5.5 needs `between_tools` (and a supported effort level) instead of `disabled`; until the request shape is per-model and measured, output quota is not bounded by this model.

**Position.**

| Phase | 4,000 pages | Label |
|---|---|---|
| deterministic sort usable | seconds to low tens of seconds | estimated, untimed |
| first AI-prioritised answers | one batch latency after dispatch starts | unverified latency |
| whole non-core screen | ≈ 5–6 min alone at R = 16–19, C ≥ 7, L = 20 s; ≈ 15 min at kit defaults; doubles per concurrent case | estimated on unverified inputs |
| optional core grading | ≈ 168 further batches, ≥ 2× the above | estimated; non-gating |

The five-minute target covers the deterministic sort and the first AI-prioritised answers. Completion of the whole screen is reported when it happens. A guarantee would need Provisioned Throughput and an approved live benchmark; on-demand quotas are permitted usage, not reserved capacity.

---

## E. Final PR sequence

| # | PR | Depends on | Regression tests that must fail first |
|---|---|---|---|
| 1 | Page accounting: `nothing_listed` flag and queue, OCR-failed and extraction-failed in one mandatory queue, state-map guard in `_core_read_in_full`, docstring fix | — | zero-entry page blocks sign-off; missing page in map fails the check; 174 fixture pages appear in the queue |
| 2 | Measurement: stage timings, tokens per batch (input, output, thinking), limiter wait, 429 counts, into `ai_calls` and job progress | — | fields present on a recorded run; no content logged |
| 3 | Run identity: `focus_runs`, `focus_run_events`, results table, fingerprint per C.4, superseded entry rows | 1 | date change alone changes the fingerprint; old run resolves after an OCR edit |
| 4 | Term model: per-issue per-topic term rows with `auto`, `enabled_by_expert`, `strength`, `strength_conditions`, `guards`; schema and fixture packs; no matching change | — | ticking a weak term leaves it weak; union across topics rejected |
| 5 | Status model: `must_read`, issue links with typed evidence items, priority levels from the pack, meaning as ordering only; numeric score removed from API and UI | 1, 4 | one strong plus weak shows strong with the source; meaning alone creates no pile |
| 6 | Auto terms on | 4, 5 | `auto` terms searched without a tick |
| 7 | Per-model request shape and limiter: `between_tools` for Sonnet 5.5, `disabled` for Haiku 5.5, refusal when thinking cannot be bounded; token-aware limiter with 10× output; rpm and concurrency configurable; lane weights per task kind | 2 | request for an unknown model refused; limiter counts output at 10× |
| 8 | AI screening contract B: population, per-issue sparse output, `assessed_word_ids`, processing states, run states, appendix rows, `ready_with_gaps` removed | 3, 5, 7 | `none` never lowers; `clear` on an unraised entry becomes `ai_positive`; schema failure is `failed(schema)` not `cannot_assess`; failed batch makes pages `must_read` |
| 9 | Haiku role, flag off, unapproved | 7 | allow-list accepts only the in-region id; default role unchanged |
| 10 | Core rules ADR, evidence only | 1–8 | spec check |
| 11 | Spot check on recorded answers once `ai_read/<topic>.json` exist | 8 | baseline counts and row ids, no percentages |

1, 2 and 4 are independent and can run in parallel. Core rules unchanged through 9.

---

## F. Remaining decisions for the founder

1. **Do AI-flagged non-core pages have to be read before sign-off?** Recommendation: no. The AI never decides what must be read (rule 1's spirit), and making it so would let a model failure change the expert's duty. Instead the sign-off screen and the appendix state, in plain words, how many pages the screening flagged as likely relevant that the expert did not open, by issue. Changing this later is a pack setting plus one check.
2. **Priority order of the five levels** (strong, ai_positive, moderate, ai_possible, weak) is a pack setting. Default as listed; clinical sign-off of the pack should confirm it.
3. **Five-minute wording.** Agree that the product promise is "your first sorted pages within five minutes", not "screening complete in five minutes", until an approved live benchmark exists.
4. **Live benchmark.** One paid run on the synthetic bundle (Sonnet, then Haiku) to measure latency, output tokens with thinking configured, and 429 behaviour. Needs the founder's approval; nothing else in the plan depends on it until PR 7.
5. **Raising the kit's rpm and concurrency** above the defaults in production, once 4 gives numbers.

Not verified and left open: account quota values and entitlements; whether limiter state is shared across worker processes; any latency; the exact per-issue token cost, which PR 2 measures on recorded answers.
