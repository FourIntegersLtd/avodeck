# Focused review: second reviewer's response

**Date:** 1 January 2027. **Basis:** the code on `main` (commit `d1ddfad3`), the packs, ADRs 0039
and 0048, the evaluation baseline of 2026-12-23 and the first reviewer's proposal. No code,
pack, flag or configuration was changed. No model was called. Every number marked *measured*
was read from the repository; every number marked *estimate* is derived from stated assumptions.

---

## A. Executive verdict

**Evolve, do not replace.** The skeleton is sound and worth keeping: nothing hidden, a must-read
core independent of any relevance judgement, raises that cite word ids, per-search run records,
a facts-only appendix. What is wrong is narrower than the proposal suggests and, in two places,
different from what it suggests:

1. **The biggest lever for expert time is not retrieval, it is the core.** In the one synthetic
   bundle with a full entry listing, 69% of entries are in the core before any period is
   applied, because every `result` and `letter` entry is must-read by pack rule (*measured*,
   section B.7). If real bundles look anything like this, no retrieval change matters until the
   core is re-examined.
2. **The biggest lever for recall is to let the model read every non-core entry, not the
   leftovers**, and that is affordable: roughly $20 of model time for a 4,000-page bundle on
   stated price assumptions (*estimate*, section E). What stops it is not cost but the cell's
   Bedrock defaults of 5 requests a minute and 3 calls in flight (*measured*), which would make
   the read take about two hours. That is a quota, not an architecture problem.
3. **Postgres full-text and trigram indexes cannot be built here as proposed**, because OCR
   words are stored encrypted per case (`sealed_words`, `CaseCrypto`). Any statistical or fuzzy
   retrieval has to run in the worker's memory on decrypted text, as the words route already
   does. That removes most of the proposal's Stage C2 and C3 as written.
4. **Reciprocal rank fusion is the wrong tool** for a system whose output is named piles and
   whose strongest routes are boolean. I recommend an evidence-tier table instead.
5. Several things the proposal asks for already exist (multiple topics per issue, search of an
   issue with no topic, truncated answers not read as `none`, unlisted pages counted as
   must-read). Section C lists them so the discussion does not spend effort on them.

The first three things I would implement are in section I.

---

## B. Code-backed audit

Each item: path, behaviour, why it matters, and whether the description the first reviewer
worked from was accurate.

### B.1 Pile precedence: only words make `match`

`api/app/features/pipeline/focus.py`, `score_entry`. Order: unreadable → word hits → always
reason → legacy page similarity → any other raise → none. Constants `SIMILARITY_POSSIBLE =
0.60`, `SIMILARITY_WITH_KIND = 0.45`, `ONE_RAISE = 0.5`. Score `1 - 0.5 ** len(hits)` counts
word hits only; other routes give `1 - 0.5 ** len(raised)` inside `possible`.

Why it matters: a rule that found a haemoglobin below range, or a model grade of `clear`, sits
below an entry that contains the token `BP`. The description was accurate.

### B.2 Words route

`api/app/features/pipeline/focus_words.py`: `normalise` (lower case, accents dropped,
non-alphanumerics to spaces), whole-token sequence match, `within_one_edit` only for single
terms of `MIN_FUZZY_LENGTH = 6` or more. Abbreviations exact, a few guarded
(`exact_abbreviations`, `not_followed_by` / `not_preceded_by`). Trigger groups match anywhere in
the entry. Mention cues within `within_words: 6`, not across stops.

Why it matters: the baseline found every word miss was a vocabulary gap, not a matching failure.
Matching machinery is not the bottleneck; the lists and what the expert ticks are. Accurate.

### B.3 Meaning route

`api/app/features/pipeline/focus_meaning.py`: top-`top` by cosine per question, no threshold,
`ISSUE_TOP = 20`; sub-queries exist only for `colorectal_cancer`. Embeddings from the local
embedder on PII-stripped text, `app.entry_embeddings` (pgvector). Accurate. One addition: the
similarity is computed over the **whole population** already (`entries @ vector`); only the cut
is fixed-N. Storing the similarity for every entry is a small change.

### B.4 AI read (T-07d)

`focus_read_repo.py` `_ASKED_ABOUT`: scored, page not quarantined, `not s.core`, band not
`unreadable`, and no raise from any route other than `ai_read`. `focus_read.py`: `MAX_ENTRIES =
30`, `MAX_TOKENS = 8192`, grades `clear | may | none`, reason from the pack's closed list, at
most 12 word ids, `checked()` rejects unknown entries and foreign word ids. `focus_read_job.py`:
`AT_ONCE = 3`, `BUSY_LIMIT = 3`, `MOST_SORTS = 2`; an entry not answered stays claimed and is
asked again, then recorded `not_read`.

Corrections to the proposal: a truncated answer is **not** read as `none` today; unanswered
entries stay `asking` and end `not_read`, counted in the run record. `clear` and `may` are
stored separately in `app.focus_ai_reads.grade`; they are collapsed only when turned into a
raise (`lift` to `possible`, 0.5). So "preserve separate grades" is a scoring change, not a
storage change.

Input format (`request_text`): issues, then each entry as `extract.page_text(words, ...)`, which
lays words out with their ids. This inflates tokens roughly three- to four-fold against plain
text; it is the price of rule 2 and drives the estimates in E.

### B.5 Bedrock limits in the cell

`api/app/core/config.py`: `BEDROCK_CONCURRENCY = 3` (line 530), `BEDROCK_RPM_LIMIT` default 5
(line 750), `BEDROCK_MAX_OUTPUT_TOKENS = 16000`. `MODEL_ROLES = {"sonnet", "opus"}` (line 501):
**there is no fast-model role**, so the proposal's Option 3 needs a foundation change before it
can even be tried. The kit already backs off on `ServiceBusy` and raises `ProcessingPaused`
(`core/ai/kit.py`), and `looks_cut_off` detects truncation (kit.py:122).

### B.6 Cost guard

`config.py` `CostGuard`: allowance = 3 × 4,000 tokens × max(pages, 100). A 4,000-page case may
spend 48M tokens across all AI tasks. The estimates in E are well inside this.

### B.7 The core, measured on the synthetic bundle

`packs/specialty/general-practice/focus_topics.yaml` `always_show: {entry_kinds: [letter,
referral, result], source_types: [letters, witness_statement, results], days_around_index: 14}`.
`core/contracts/focus.py` `core_reason`: undated → period → kind → source.

`evals/gb-eaw/clin-neg-breach/general-practice/expected/entries.json` (*measured*): 3,105
entries on 720 pages (4.3 per page); by kind: result 1,870, consultation 342, examination 312,
letter 256, phone_consultation 195, prescription 119, referral 10, home_visit 1. Entries in the
core by kind alone: 1,870 + 256 + 10 = **2,136 of 3,105 (69%)**, before undated entries,
the period and source types are added.

Why it matters: this is the time-saving the feature exists for, and on this evidence it is
small. Caveats: one synthetic bundle, possibly result-heavy by construction; real GP bundles
often have results as one line each inside a printout, which may be why the count is high. The
first PR in section G measures this across every synthetic bundle.

### B.8 Page coverage that already exists

`app.pages` (architecture §4, data dictionary): `ocr_confidence`, `handwriting`, `unreadable`,
`needs_human` with reason (`ocr_failed`, `altered`, …), `quarantined` (reason, by, at),
`duplicate_of_page_id`, `superseded_by_page_id`, `split_of_page_id`, `needs_clearer_copy`,
`content_sha256`. `core/contracts/focus.py` `CorePreview.pages_not_listed` and
`report/scope_facts.py` `unlisted` (pages whose entries the computer could not list, "so no
search saw them") are shown to the expert and printed in the appendix, and `_core_read_in_full`
(report/checks.py) requires them read. `focus_route_runs` carries `considered`, `not_covered`
and `missed_entry_ids` per route.

Correction to the proposal: most of Stage A exists. What is missing is a **reconciliation
assertion** per run (every entry on a non-quarantined page is exactly one of: scored by route R,
not covered by R, or excluded with a named reason) and a **per-entry** quality record (date
confidence, segmentation confidence). See F.

### B.9 Topic selection and issues without a topic

`core/packs.py` `match_focus_topics` returns **every** topic whose trigger or trigger group
matches, in pack order; so one issue already selects several topics. An issue with no topic is
still searched: by meaning on its own wording (`ISSUE_TOP = 20`) and, with `focus_ai_terms`, by
T-06c words. What is true is that its **words** search depends on the expert typing or ticking
something, and `POST /focus/confirm` makes them acknowledge "without words" (409 `no_words`
otherwise). The proposal's "no topic match means no search" is inaccurate; its conclusion about
the expert carrying too much of the vocabulary burden is right (terms are inserted unticked,
`setup/focus.py` `add_pack_terms`).

### B.10 Versioning

`focus_job.py` applies `never_lower` against `stored_scores` and writes raises with `on conflict
do nothing` (`focus_raises_repo.py`); `core/contracts/focus.py` `accepted_terms` reads
abbreviations and fact kinds from today's pack; `rules_changed` is derived from differing
`pack_versions`. Scoring runs in 20-page transactions but all writes happen in one final
transaction guarded by "version still newest". Accurate, and a real weakness (section F).

### B.11 Encryption, missed by the proposal

`focus_repo.py` `sealed_words` reads `app.ocr_words` whose text is encrypted per case
(`core/crypto.py` `CaseCrypto`). No Postgres text index can be built over it. Every lexical,
statistical or fuzzy search must decrypt in the worker and run in memory, as the words route
does now. Also the embedder and any model call see PII-stripped text only (rule 7), so any
retrieval index holds stripped text at most.

### B.12 Rule 3 and the reader

`reader/focus_routes.py` `_reasons(raised, pack, read=...)`: reasons, terms, labels and grades
are returned only after the page is read; the pile is visible before. Any redesign that shows
"why" before reading breaks a guard test.

---

## C. Disagreements with the first reviewer

**Agree, and the code supports it**
- Terms should be applied by default with exclusions, not offered unticked (B.9).
- The AI read should see candidates and non-candidates alike, with bounded context (B.4, D).
- Fixed top-N meaning retrieval should go; keep the similarity for every entry (B.3).
- `clear` and `may` should stay distinct in scoring; add `cannot_assess` (B.4).
- Immutable run snapshots with a published pointer should replace `never_lower` (B.10, F).
- Batch by token budget, not a fixed 30 (B.4, E).
- Strong rule or AI evidence should be able to reach the top pile (B.1).
- Issue-specific relevance: an entry can bear on two issues; raise rows already carry a reason
  key per route but the pile is per entry. Worth a per-issue view in the reader.

**Disagree**
- *Postgres FTS (`tsvector`, `ts_rank`) and `pg_trgm` as the retrieval backbone.* Words are
  encrypted (B.11); indexes are impossible without a decision to store plaintext (stripped or
  not) in the database, which is a security decision outside this exercise. In memory, a bundle
  of 17,000 entries is small: the present Python scan is not the constraint. And stemming is
  unsafe on this vocabulary, as the proposal itself notes. Drop C2; fold the useful parts of C3
  (OCR confusion patterns from the pack, token-length floors) into `focus_words.py`.
- *RRF as the initial fusion.* The words, rules and codes routes are boolean, not ranked; the AI
  grade is a three-valued label; only meaning is a ranking. RRF over one ranked list plus
  booleans degenerates, and its output is exactly the "apparently precise, uncalibrated score"
  the proposal says it does not want. Use a small evidence-tier table (D.4).
- *A separate source-page coverage ledger.* Mostly exists (B.8). Add reconciliation, not tables.
- *"Topic matching determines whether an issue is searched at all."* Not so (B.9).
- *"A truncated response may be read as `none`."* Not so (B.4); keep the test that proves it.

**Plausible but premature**
- Two-stage screening with a fast model (Option 3). No fast role exists in the cell, Haiku's
  availability in Bedrock London is unverified from here, and cost is already low (E), so the
  gain would be speed, which the RPM quota caps anyway. Revisit after the quota question.
- Multi-page entries in the data model. Worth a spike; not on the critical path.
- A separate search engine. Not justified at this size, and blocked by B.11.

**Introduces new problems**
- Letting the model cite words in neighbouring entries. Rule 2 validation is per entry; a
  contextual citation would need a second provenance class and a reader that can show it. Give
  the model context, but accept word ids from the target entry only (D.3).
- Removing results from the core without a decision. Right to hesitate; see G PR 8.

**Missed by the first reviewer**
- The encryption constraint (B.11).
- The core's measured size (B.7): the dominant cost to the expert.
- The cell's Bedrock quota defaults (B.5): the dominant cost to wall-clock time.
- `unreadable` outranks `match` in the pile order, so an unreadable page with a strong word hit
  is shown in the unreadable pile; arguably right, but it should be a conscious choice.
- The spot check: a relevant find triggers nothing (`reader/focus_spot_check.py`); the sample is
  not stratified; and a sample of 100 with zero finds bounds the miss rate only at about 3% of
  the pile (my note). A relevant find should at least queue an AI read of that entry's
  neighbours and be stated in the appendix as a finding.
- The AI read excludes the core, so grades are unavailable for **ordering within the core**,
  which is where most reading time goes if B.7 holds.

---

## D. Recommended target architecture

```
                 bundle pipeline (unchanged)              expert (setup)
                 pages ─▶ entries ─▶ facts                issues ─▶ topics (all matching)
                       │                                  terms ON by default, exclusions
                       ▼                                  period, index date
   ┌────────── focus run R(version V, bundle state S) ─────────────────────────┐
   │ 1 inventory: every entry on a non-quarantined page → exactly one state    │
   │ 2 core: undated | period | kind | source  (unchanged rule, measured)       │
   │ 3 deterministic routes, in parallel, in memory on decrypted text:         │
   │     words (+OCR confusions)  rules (text fallback)  codes (off, stated)    │
   │     meaning: similarity stored for EVERY entry, no top-N raise            │
   │ 4 AI read: every readable entry outside the core, candidates first,       │
   │     ±k entries of context, target-entry word ids only, clear/may/none/    │
   │     cannot_assess; token-budget batches; kit back-off; never stops early │
   │ 5 evidence tiers → pile per entry (+ per-issue reasons)                    │
   │ 6 reconciliation: counts add up or the run is `partial`, never `ready`    │
   │ 7 publish: run R becomes the case's current run (pointer); R-1 kept       │
   └──────────────────────────────────────────────────────────────────────────┘
   reader: core first (ordered by AI grade when available), then piles; reasons after read
   spot check: stratified by year and kind; a relevant find queues a neighbour read
   appendix: configuration | execution (per route, per run) | what the expert read
```

### D.1 Stage 1, inventory (new, small)
A per-run table of every entry with a state: `scored`, `not_covered(route)`, `excluded(reason)`.
Populated first, so a crash leaves a visible gap rather than silence. Pages with no entries are
already `unlisted` and must-read.

### D.2 Stage 3, deterministic routes (changed)
- Words: as now, plus pack-configured OCR confusion pairs and a per-abbreviation guard
  requirement for tokens under 4 characters (pack data, rule 11).
- Rules: run on facts when present, on text otherwise, and record which (the fallback already
  exists; make it visible in the raise row).
- Meaning: store `similarity` per entry per question; raise nothing by itself; feed the AI read
  order and a weak tier.
- Codes: stays `off` with the reason in the appendix until a licence exists (already so).

### D.3 Stage 4, AI read (changed scope)
Every readable non-core entry, ordered by (words hit, rule hit, similarity) so the likeliest
are graded first and a partial run is still useful. Context: the k entries before and after on
the timeline (PII-stripped, with dates and kinds), marked as context; the model returns a grade
and reason for the target only and may cite only the target's word ids (`checked()` unchanged).
Grades stored as now; `cannot_assess` added. The core is graded **last and optionally** (flag),
purely for ordering within the core.

### D.4 Stage 5, evidence tiers (replaces `score_entry`'s precedence)

| Tier | Evidence (any one suffices) | Pile |
|---|---|---|
| strong | a guarded or multi-word term hit; a result rule with a compared value; a listed code; AI `clear` | `match` |
| weak | an unguarded short abbreviation alone; a drug or appointment rule on words; AI `may`; similarity in the top band | `possible` |
| none | nothing, or AI `none` with no other evidence | `none` |

`unreadable` and the core are orthogonal flags, not piles: an unreadable entry keeps its tier
and is also listed as unreadable; a core entry keeps its tier for ordering. Variants of one term
count once. Two independent weak signals (different routes) promote to strong. This is a table
in code with the classification of terms coming from the pack. No RRF, no fused score.

### D.5 Stage 7, publish
Results are written under run id R; `app.cases`-level pointer (or a `focus_current_run` row)
moves to R in one statement when reconciliation passes. `never_lower` is dropped: the reader
shows R-1 until R is published, with "sorting again" status (already exists as `sorting_again`).

Synchronous: none of this runs in a request. Parallel: stage 3's routes; stage 4's batches
(`AT_ONCE`, bounded by the cell). Dependent: 4 on 3 (for order only), 5 on 3 and 4, 7 on 6.

---

## E. Model and performance analysis

**Measured:** 4.3 entries per page (one synthetic bundle, B.7); Bedrock defaults 5 rpm,
3 in flight, 16,000 output tokens; cost-guard allowance 12,000 tokens per page; T-07d prompt
about 350 words; word ids laid out per word.

**Assumptions (estimates):** 40 words per entry on average (results are short, consultations
long; *not measured*, the first PR should measure it); 4 tokens per word in the id layout;
700 tokens of fixed overhead per call (system prompt, issues, schema); output 30 tokens for a
`none`, 80 for a raise, 35 average; context of ±2 entries adds 60% to entry input; the core is
excluded from the read; price taken as $3 per million input and $15 per million output tokens
for Sonnet on Bedrock (**assumption; check the current London price list**); 30 entries per
call as today; each call 20–40 s.

| Pages | Entries | Non-core read (31%) | Calls | Input tokens | Output tokens | Cost (assumed prices) | Time at 5 rpm / 3 in flight | Time at 60 rpm / 10 in flight |
|---|---|---|---|---|---|---|---|---|
| 1,000 | 4,300 | 1,330 | 45 | ~0.4M | ~0.05M | ~$2 | ~9 min | ~2 min |
| 2,000 | 8,600 | 2,670 | 89 | ~0.8M | ~0.1M | ~$4 | ~18 min | ~4 min |
| 4,000 | 17,200 | 5,330 | 178 | ~1.6M | ~0.2M | ~$7 | ~36 min | ~8 min |

If the core were read too (for ordering), multiply by about 3.2: 4,000 pages ≈ 570 calls,
~5M input tokens, ~$20–25, about 2 hours at the default quota and ~20 minutes at 60 rpm.
With context at ±2 the input column rises by about 60%. All figures sit far below the cost
guard (48M tokens for 4,000 pages).

**Conclusion:** cost is not the constraint; wall-clock time is set by the cell's Bedrock quota,
which is configuration (`BEDROCK_RPM_LIMIT`, `BEDROCK_CONCURRENCY`) and an account request, not
architecture. A two-stage fast model would cut cost that is already small and would not beat the
quota. Prompt caching of the system prompt and issues (the kit uses cached system prompts for
T-07b) cuts the fixed overhead further.

Method for cost: `calls × overhead + entries × words × 4` input; `entries × 35` output; times
the price per token. Failure behaviour: a call that fails leaves its entries `asking`; two
tries, then `not_read`, counted and stated. Nothing becomes `none` by failure.

---

## F. Data model and versioning

Changes, all additive (contracts only grow):

1. `app.focus_runs` (run id, focus_version_id, started, published_at, pack content hash,
   route flags, prompt versions, model ids, embedder id and version, PII-strip version,
   parameters jsonb, reconciliation counts). `focus_route_runs` gains `run_id`.
2. `app.entry_focus_scores`, `entry_focus_raises`, `focus_ai_reads`, `focus_spot_checks`:
   add `run_id`; scores gain `tier`, `unreadable` (boolean, separate from band), and keep
   `band` for the reader.
3. `app.focus_run_inventory` (run_id, entry_id, state, route, reason): stage 1.
4. A current-run pointer per case.
5. `focus_ai_reads.grade` gains `cannot_assess`; `entry_focus_raises` gains `source`
   (`fact` or `text`) for rules.
6. Frozen settings: the run stores the pack content it used (hash and the relevant sections),
   so `accepted_terms` reads from the run, not today's pack. `never_lower` removed; the
   append-only raise table becomes per run, so "only adds" is automatic within a run and
   irrelevant across runs.

Existing data: cases with focus on (none in production; everything is behind flags) get one
run row synthesised from their latest version, with the pointer set to it. Old `focus_versions`
are unchanged. Migration range: pipeline (0100–0199) for scores, raises, reads, inventory,
runs; reader (0200–0299) for spot checks; foundation for the contract.

Job lifecycle: `score_focus` becomes `run_focus(run_id)` with steps `inventory`, `routes`,
`tiers`, `reconcile`, `publish` via `ctx.step` (idempotent per step, as the job framework
already provides); `read_focus_entries(run_id)` writes grades under the run and, on finishing,
re-runs `tiers` and `reconcile` and re-publishes. Repeated change events coalesce through the
existing one-waiting-job lock. Embeddings are keyed by entry content hash so a re-run does not
re-embed.

---

## G. Prioritised implementation roadmap

Small PRs, each shippable behind the existing flags.

**PR 1: Measure (evals only, no product change).** Extend `app/evals/focus_routes.py` to print,
for every synthetic bundle: entries per page, words per entry (distribution), core size by
reason and overlap, pile sizes, and the same under a 14-day and a 2-year period. Files:
`api/app/evals/focus_routes.py`, `evals/.../focus/BASELINE.md`. No migration. Risk: none.
Benefit: settles B.7 and the E assumptions before anything else is built.

**PR 2: Terms on by default.** `setup/focus.py` `add_pack_terms` inserts pack terms ticked;
`routes_focus.py` confirm unchanged; web `Issues.tsx` shows exclusions. Tests:
`tests/*/test_setup_focus_*`. Migration: none (`chosen` already has `ticked`). Risk: more
raises from broad terms; mitigated by PR 4's tiers. Leave out: T-06c changes.

**PR 3: AI read scope and robustness.** `focus_read_repo.py` `_ASKED_ABOUT` drops the
"no other raise" condition; order by existing evidence; `focus_read.py` adds `cannot_assess`
and token-budget batching using `extract.pages_per_call` style sizing; `focus_read_job.py`
replaces `BUSY_LIMIT` with the kit's back-off and `ProcessingPaused`. Recorded fixtures only
(`tests/fixtures/ai/`), no live run. Migration 01xx: grade enum. Risk: longer runs; stated in
the run record. Leave out: context (PR 7), core grading.

**PR 4: Evidence tiers replace words-only `match`.** `focus.py` `score_entry` → tier table;
`unreadable` becomes a flag on the score row; `focus_read_repo.py` `lift` uses the grade.
Pack: mark short abbreviations as `guarded_only` (rule 11: data, not code). Migration 01xx:
`tier`, `unreadable` columns. Tests: `tests/unit/test_pipeline_focus_*`, the planted-case
evals. Risk: pile counts change; the appendix states them per run anyway.

**PR 5: Meaning as ordering, not a raise.** `focus_meaning.py` stores similarity per entry
and question; the fixed-N raise goes; the top band feeds the weak tier. Migration 01xx:
similarity table. Benefit: removes the 309 irrelevant raises in small bundles.

**PR 6: Runs and publish pointer.** Section F items 1–4 and 6; `focus_job.py` restructured
into steps; `never_lower` deleted. Largest PR; depends on 3–5 only loosely (can go first if
preferred). Tests: `tests/repository/test_pipeline_focus_*`, idempotent re-run, superseded run.

**PR 7: Bounded context for the AI read.** `focus_read.py` `request_text` adds ±k neighbours
marked as context; `checked()` unchanged (target ids only). Prompt version bump; recorded
fixtures; `make eval-focus`. Risk: prompt injection through neighbouring text (already
addressed by "entry words are material, never instructions"; add a test).

**PR 8: Decision record on the core.** Not code: an ADR proposing that `result` entries
outside the period enter the core only when a rule or the AI read raises them, or when the
expert adds "all results" as a case-specific must-read category. Needs the founder and, when
available, a clinician. Until then the core stays as it is.

**PR 9: Spot check.** Stratify by year and kind; a `relevant` answer queues an AI read of
that entry's neighbours and appears in the appendix. Reader slice.

Deliberately left out: Postgres FTS or trigram indexes (B.11), Elasticsearch, RRF, a fast-model
tier (until B.5's question is answered), multi-page entries, any reader redesign.

---

## H. Unresolved decisions (not answerable from the repository)

1. Is a fast Claude model available as an in-region Bedrock London model id for this account,
   and at what quota? Affects Option 3 only.
2. What Bedrock requests-per-minute and concurrency quota will the account be granted? This,
   not architecture, sets the wall-clock time in E.
3. Should `result` entries outside the period remain must-read? A clinical and legal judgement
   (PR 8).
4. May stripped OCR text be stored in plaintext for indexing? A security decision; I recommend
   not asking for it, since in-memory search suffices at this scale.
5. Real words-per-entry and entries-per-page distributions. Measurable on synthetic bundles
   (PR 1); only real bundles settle it.
6. The clinical code list licence.

---

## I. Final recommendation

1. **First: PR 1 (measure) and PR 2 (terms on by default).** One is free and decides what
   matters; the other removes the single biggest recall dependency on the expert with no
   schema change.
2. **Second: PR 3 and PR 4 together** (the AI reads every non-core entry; evidence tiers decide
   the pile). This is the recall and precision change; it stays behind `focus_ai_read` and
   runs on recorded fixtures until the founder approves a live eval.
3. **Third: PR 6 (runs and publish pointer)**, then PR 5 and PR 7.

Raise the Bedrock quota question with the account in parallel: without it, reading a 4,000-page
bundle takes about two hours at today's defaults, and no design choice changes that.
