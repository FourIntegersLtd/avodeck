# Focused review: second reviewer's third-round response

Date: 1 January 2027. Repo: `main` at `d1ddfad3`. Nothing was changed, no model was called, no test was run. Every number below comes from the eval fixtures in `evals/gb-eaw/clin-neg-breach/general-practice/`, from code read in this repo, or from the AWS pages named in section D. Where a figure could not be verified from those sources it is marked **unverified**.

Sections follow the required format A–J.

---

## A. Revised verdict

1. **The challenge is right about the unit.** The sign-off gate is page-based, not entry-based. Measured on the synthetic bundle, the current core rules force the expert to read **714 of 818 live pages (87%)**, not "69% of entries". Of those, **504 pages are core only because of the `always_show.entry_kinds` rule** (result, letter, referral). The review period contributes 25 pages. Section B has the full table.
2. **Five minutes for 4,000 pages is achievable at p50 for the non-core population with Sonnet alone**, but only after two app-side changes (token-budget batching and raising the app's own request limiter) and only if the account's London on-demand quota is what AWS publishes as the default. It is **not** achievable at p95, and it is not achievable at all for "grade every entry". Section H gives the arithmetic. The design must therefore carry a truthful progressive state (section G), whatever model is used.
3. **Haiku 5.5 is now technically usable in-region in London** (verified on the AWS model card: bare ID `anthropic.claude-haiku-5-5`, in-region only in `eu-west-2`). The app needs a three-line config change and a new `AiTask` to use it. Whether the account has access, and whether Haiku's `none` grade is safe, are both **unverified**, and I do not recommend making it load-bearing for recall until a recorded evaluation exists. Section D.
4. **Correlated evidence: I withdraw the "two weak signals promote" rule.** Section E replaces scoring with a typed evidence profile and lexicographic pile rules, with strength declared in pack data.
5. **In-memory BM25 is cheap** (0.25 s to build, 7 ms a query, tens of MB for 17,000 entries) but adds ranking, not recall, over an improved word matcher. Build the matcher first, add BM25 as an ordering signal only if the "possible" pile proves too long to order by hand. Section C.
6. **Reproducibility needs a pack snapshot, not a hash**, and the per-entry-per-route inventory table should go. Section G.
7. **Order of work changes as the founder asked**: run identity first, term strength second, then model scope. Section I.

The one place I push back hardest (section J.1): no retrieval or model redesign changes the expert's reading workload while the `always_show.entry_kinds` rule stands, because it alone makes 84% of listed pages core. The founder said the core must not change in this round. I have not changed it, but the data says the ADR on the core rule is the highest-value decision on the list, and it should be taken on evidence from PR1 rather than deferred to the end.

---

## B. Core workload findings (page level)

### B.1 How `core_read_in_full` counts

`api/app/features/report/checks.py:673–705`. The check collects core entries (`focus.core_entries` ∪ `unsorted_entries`), drops those on set-aside pages, then computes `unread = [e.page_no for e in core if e.page_id not in read]`. It then **adds every page that has no entries at all** (`entries_unread_pages`) unless read. Fixes are emitted **per page** (`fix("S09", no)`). Two facts follow:

- Reading a page satisfies every core entry on it. Multiple core entries on one page cost one visit. The docstring says so: "Two unread entries on one page are one place to go."
- **Pages with no entries are always must-read.** This is not in the pack and not in any ADR. On the synthetic bundle it adds 174 pages. It is the second-largest contributor to the forced reading after the kind rule.

`checked` and `total` in the check's summary count entries, which is why the earlier entry-based 69% figure appears in the product; it is not the number of pages.

### B.2 Data and method

Only `synthetic-mrs-a` has pages. The 29 planted focus bundles (`focus/*.json`) have entries with text but no pages, so page-level figures cannot be produced for them; entry-level counts for them are in the earlier review and are unchanged.

- Pages: `expected/pages.json`, 900 pages. 82 have `duplicate_of_page` set and are treated as set aside (the check excludes set-aside pages). 818 live pages.
- Entries: `expected/entries.json`, 3,105 entries. 15 refer to pages 901–915, which are not in `pages.json`; they were dropped. 2,975 entries on live pages.
- Entry dates: `entries.json` carries no `event_date`. I took the earliest `event_date` among the page's facts of the same kind (`pages.json` `facts[]`). 31 entries had none and were treated as undated, which `core_reason` also treats as core.
- Core rule applied exactly as `core_reason` in `api/app/core/contracts/focus.py:766`: undated → period → kind in `always_show.entry_kinds` → source type in `always_show.source_types` → not core.
- Source-type key mismatch: fixture pages use `result`, `hospital_letter`; the pack uses `results`, `letters`. I ran both readings. **They give identical numbers**, because every page the source rule would catch is already caught by the kind rule. The mismatch is real but has no effect here.
- The case period is `case.json` 2024-02-01 to 2024-09-30. The `days_around_index` variant uses a notional index date of 2024-06-15 ± 14 days (there is no index date in `case.json`, so this variant is illustrative only).

### B.3 Results

Bundle shape:

| Measure | Value |
|---|---|
| Pages | 900 (82 duplicate, 818 live) |
| Live pages with at least one entry ("listed") | 644 |
| Live pages with no entry ("unlisted", forced by `entries_unread_pages`) | 174 |
| Entries on live pages | 2,975 |
| Entries per listed page | mean 4.6, median 1, p90 14, max 31 |

Core under each period setting (kind and source rules on):

| Period setting | Core entries | Core pages | Pages core by kind | by period | undated | Pages with >1 core entry | Mixed pages (core and non-core) | Non-core-only pages | **Forced pages (core + unlisted)** | **of 818 live** |
|---|---|---|---|---|---|---|---|---|---|---|
| None | 2,039 (68.5%) | 537 | 525 | 0 | 12 | 239 | 107 | 107 | 711 | 86.9% |
| Case period Feb–Sep 2024 | 2,055 (69.1%) | 540 | 504 | 25 | 12 | 241 | 104 | 104 | **714** | **87.3%** |
| Index ± 14 days | 2,039 (68.5%) | 537 | 524 | 2 | 12 | 239 | 107 | 107 | 711 | 86.9% |
| Two years to Sep 2024 | 2,129 (71.6%) | 542 | 467 | 64 | 12 | 241 | 90 | 102 | 716 | 87.5% |
| **Period only (kind and source rules off)** | 77 (2.6%) | 37 | 0 | 25 | 12 | 20 | 2 | 607 | 211 | 25.8% |

Reading the table:

- **The kind rule decides the workload.** With it on, the period setting moves the forced page count by at most 5 pages. With it off, the forced reading falls from 714 to 211 pages, and 174 of those 211 are the unlisted pages.
- Reasons overlap little at page level: under the case period, 504 pages are core by kind, 25 by period, 12 undated. The period adds only 25 pages the kind rule did not already catch, because most dated in-period entries on this bundle are results or letters anyway.
- Mixed pages (104) are where the "read the page, satisfy all entries" rule does real work: the expert reads the page for its core entry and the non-core entries come along. Non-core-only pages (104) are the whole population the focus filter can actually save the expert from reading, plus whatever the expert chooses to skip inside the 174 unlisted pages (it cannot: they are forced).
- The fixture is result-heavy (1,870 of 3,090 entries are `result`; 333 of 900 pages are result printouts). A real GP bundle may be less so. The ratio should be measured on every bundle at intake (PR1), and the number reported to the expert in pages.

### B.4 What this means for the design

- Any "must read" figure shown to the expert must be in pages and must include unlisted pages. Today's summary counts entries.
- Until the kind rule is revisited by ADR, the focused review saves reading on roughly 13% of live pages on this bundle. That is the ceiling on what retrieval quality can buy. It is worth stating this plainly in the ADR so the benefit is not oversold.
- The `entries_unread_pages` behaviour deserves its own line in the ADR. It is correct for safety (a page with no entries may be a page extraction failed on), but it should be explained to the expert as "pages we could not index" rather than folded silently into "core".

---

## C. Revised retrieval architecture

### C.1 Shape

Five routes stay, as raise-only producers of **typed evidence items** (section E), running in this order inside one `score_focus` run:

1. **Structure** (no model): unreadable pages (OCR confidence below the pack threshold), core reasons, set-aside pages. Seconds.
2. **Lexical**: improved word matcher over decrypted, PII-stripped entry words, driven by the pack term model in C.3. Seconds.
3. **Codes and rules**: as now (clinical codes, result and drug rules from pack data). Seconds.
4. **Meaning**: embeddings, used for ordering inside piles and for choosing the order in which the AI read visits entries. Not a pile by itself (E.4).
5. **AI read** (T-07d): the only route that reads entries with no lexical or structural signal. Population and batching in section D and H.

Everything deterministic runs before the first model call, and the run publishes a `sorted_lexical` state the expert can start using while the AI read continues (G.3).

### C.2 BM25 in memory: measured, and what it buys

The worker already decrypts page words per case inside `score_focus`, so an in-memory index over the stripped tokens adds no new plaintext exposure: nothing is persisted, nothing logged, the index is discarded with the job.

Benchmark run in this session on synthetic tokens (no fixture text), pure Python, no libraries:

| Measure | Value |
|---|---|
| Documents | 17,200 entries, mean 37 tokens (Zipf vocabulary of 12,000) |
| Build (tokenise, DF, IDF, postings) | 0.25 s |
| Query, 4 terms, top 200 | 6.6 ms each; 120 queries in 0.80 s |
| Postings | 509,000 |
| Memory | about 46 MB by a generous Python object estimate; a packed array form would be under 10 MB |

So cost is not the question. Value is:

- BM25 on the same tokens finds exactly the documents an exact word matcher with the same variants finds. It **adds no recall**. The 135 planted rows raised by no route in the 2026-12-23 baseline were vocabulary gaps (missing terms and variants), which BM25 cannot close.
- It adds a **ranking**: IDF downweights broad terms ("pain", "review") and length normalisation stops long entries winning on repetition. That matters for ordering a long "possible" pile and for deciding which non-core entries the AI read visits first, so the expert sees the strongest candidates first while the run continues.

Recommendation: improve the matcher first (variants, guards, strength from pack data). Add BM25 as an **ordering-only** signal in a later PR, if measurement shows the possible pile is too long to scan. Do not give it a pile of its own. No Elasticsearch or OpenSearch.

### C.3 Pack term model (challenge item 6)

One schema for every topic, extending the existing keys rather than replacing them (today `terms`, `abbreviations`, `exact_abbreviations` with `not_followed_by`/`not_preceded_by`, `sub_queries`, `mention_cues` coexist with different shapes). Proposed shape, data only, in `focus_topics.yaml`:

```yaml
topics:
  colorectal:
    triggers: [...]                 # unchanged: issue text → topic
    terms:
      - text: "faecal immunochemical test"
        strength: specific          # specific | broad | weak
        variants: ["fecal immunochemical test", "faecal immunochem"]   # OCR and spelling
      - text: "FIT"
        strength: specific
        kind: abbreviation
        guard:
          not_followed_by: ["and well", "for", "to"]     # existing guards, kept
          not_preceded_by: ["keep", "physically"]
          requires_nearby: ["stool", "bowel", "test"]   # optional, within the entry
      - text: "rectal bleeding"
        strength: broad
      - text: "tired"
        strength: weak              # never searched automatically; offered to the expert
    exclude_by_default: []          # concepts experts usually turn off for this topic
term_defaults:
  auto_search: [specific, broad]    # weak terms are offered, not searched
  pile: {specific: match, broad: possible, weak: ordering}
```

Rules the loader enforces (tests under the fixture packs):

- Strength is a declared property, never inferred from word count or length. A guarded single-token abbreviation can be `specific`; a three-word phrase can be `broad`.
- Every term has a stable `term_id` = topic key + normalised text, so evidence items can reference it and runs can be compared across pack versions.
- When an issue matches several topics the union is taken; a term appearing under two topics keeps its **higher** strength once, not twice.
- Issues with no topic: the expert's own words are `broad`; T-06c suggestions are `weak` (ordering and AI-read priority only) until the expert ticks them, which makes them `broad`.
- Expert refinement is a `focus_versions` field: `excluded_term_ids` and `added_terms` (each with a strength the expert does not choose: added words are `broad`). The system searches the full auto set; the expert only removes or adds.
- Nothing in code names a specialty or a term. Strength, guards and variants are pack data. The same loader serves `packs/_fixtures/`.

Migrating the existing 29 topics to this shape is data work and is **deferred until the discussion concludes**, as instructed.

---

## D. Revised model architecture

### D.1 What is verified from the repo

- `MODEL_ROLES` (`api/app/core/config.py:501`) maps only `sonnet` and `opus` to env variables. The deployed Sonnet model ID lives in `api/.env`, which I may not read, and appears nowhere else in the repo. **The exact ID the `sonnet` role resolves to in production is not determinable from this codebase.**
- The allow-list regex accepts bare `anthropic.claude-*` IDs and refuses `eu.`, `global.` and ARNs. A bare Haiku 5.5 ID would pass it.
- `CostGuard` is token-based and model-agnostic (allowance 3 × 4,000 × max(pages, 100) tokens per case).
- The kit's limiter (`core/ai/kit.py:830–975`) is **request-count only**: `rpm` and `concurrency` per provider, account-wide, fair across jobs. It has no tokens-per-minute accounting. Bedrock defaults in config are `rpm=5`, `concurrency=3`. These are **app settings**, not AWS quotas.
- T-07d batches `MAX_ENTRIES = 30` entries per request with `MAX_TOKENS = 8192` output, `AT_ONCE = 3`. Truncated answers leave entries `not_read`; they are never read as `none`.

### D.2 What is verified from AWS (fetched 1 January 2027)

| Fact | Source |
|---|---|
| Sonnet 5.5 and Haiku 5.5 in-region inference in London announced 14 Dec 2026 | AWS What's New page |
| Haiku 5.5 bare model ID `anthropic.claude-haiku-5-5`; "In-Region inference on the bedrock-runtime endpoint with the bare model ID is available only in eu-west-2 (London)" | Haiku 5.5 model card |
| Sonnet 5.5 bare model ID `anthropic.claude-sonnet-5-5`; same London-only in-region note | Sonnet 5.5 model card |
| Both: 1M context, 128K max output, explicit prompt caching (min 512 tokens), structured outputs, **no batch inference**, Standard tier only (no Priority or Flex), no Count Tokens on bedrock-runtime | model cards |
| Both: adaptive thinking **on by default**. Haiku can turn it off; Sonnet 5.5 cannot (`disabled` unsupported, use `between_tools` and a low effort) | model cards |
| Output token burndown **10×** against token quotas for both | model cards |
| On-demand tokens per minute, Sonnet 5.5: **3,000,000, not adjustable** | AWS General Reference quotas table |
| On-demand tokens per minute, Haiku 5.5: **5,000,000, not adjustable** | same |
| Cross-region TPM (not usable under rule 5): Sonnet 6M, Haiku 10M, adjustable | same |
| Cross-Model Max Tokens Per Day: 700,000,000, not adjustable | same |
| "On-demand per-model quotas are generally not adjustable"; quota is a permission not a reservation; ramp no more than 50% per 15 minutes; RPM quota exists for some models only, see the console | scaling best-practices page |
| Marketplace product IDs exist for both models (account must have model access enabled) | model cards |
| Per-token prices | **unverified**: the pricing page loads figures dynamically and the fetched text had none |

Two things the challenge asked for that I cannot settle from here: whether **this account** has model access to Haiku 5.5 in eu-west-2, and what **this account's** quotas are (they "might change depending on regional factors, payment history"). Both are read in the Service Quotas console and the Bedrock model access page. Provider availability is verified; account entitlement is not.

### D.3 Adding a Haiku role cleanly

Small and contained, all in foundation-owned files, so it needs foundation approval:

- `core/config.py`: add `"haiku": "BEDROCK_HAIKU_MODEL_ID"` to `MODEL_ROLES`; `.env.example` gains the variable with the same "London in-region ID only" comment. The regex needs no change.
- `AiTask` already takes `model=` by role; a `T-07d-screen` task with `model="haiku"` and its own `prompt_version` is all the prompt config needs. Output validation is the existing `checked()` and schema; no change.
- Cost guard: per-token, so Haiku's lower price does not raise the allowance. If the guard is meant to bound **money** it should take a per-role weight; today it bounds tokens, which is fine as a ceiling.
- New on this model generation: the kit must send a thinking setting. For screening, effort `low` with thinking `between_tools` on Sonnet 5.5 and thinking off on Haiku. Otherwise thinking tokens count as output at 10× burndown and inflate latency. Whether the live Bedrock client passes these parameters today is **unverified** (the request shape is in `bedrock_live.py`, which I did not read this round).
- `ai_calls` already records model ID per call, so a two-model run is auditable without schema change.

### D.4 Sonnet-only versus Haiku/Sonnet

- **Sonnet-only (A)** is the only option that can be evaluated today against the recorded fixtures and the 2026-12-23 baseline.
- **Haiku broad screen, Sonnet for uncertain (C)** re-reads Haiku's `may` and `cannot_assess`, but Haiku's `none` is final. Recall therefore rests on Haiku's false-negative rate, which no recording measures. It cannot be recommended for the mandatory screen until a paid evaluation has been run and approved. It **can** be built behind a flag with the escalation path, so the paid run, when authorised, tests the real code path.
- The honest framing: Haiku buys concurrency headroom (5M versus 3M TPM) and speed (**unverified**: no latency figure was fetched), not a guarantee of five minutes. Section H shows Sonnet alone can reach five minutes at p50 for the non-core population.

---

## E. Revised evidence classification

### E.1 Evidence item

Every route emits zero or more items. Nothing is summed.

```
EvidenceItem
  route:     structure | lexical | codes | rules | meaning | ai_read
  kind:      unreadable | core | term | code | rule | similar | grade
  strength:  strong | moderate | weak | ordering      # from pack data, or fixed per kind (below)
  span:      word_ids on the entry (may be empty for meaning)
  ref:       term_id | code | rule_id | issue_id | model grade
  detail:    short pack-provided reason label (no free prose)
```

Fixed strengths: `unreadable` strong (own pile), `term` by declared strength (`specific` → strong, `broad` → moderate, `weak` → ordering), `code`/`rule` strength declared per rule in pack data (default strong), AI `clear` strong, AI `may` moderate, AI `none` no item, AI `cannot_assess` a **state**, not an item (E.3), `similar` ordering.

### E.2 Pile by lexicographic rule, not by count

```
unreadable        if any structure:unreadable item
always            if core and no stronger item          (unchanged position in the order)
match             if any strong item
possible          if any moderate item
none              otherwise, AND every mandatory route reached a terminal state for the entry
not_checked       otherwise  (a mandatory route did not finish for this entry)
```

- Two moderate items never make a strong one. Two items on the **same span** from different routes are kept (both reasons shown) but counted as one piece of evidence for the pile, which is moot under this rule anyway: the pile depends on the maximum strength present, not on how many items there are.
- Ordering inside a pile: strong count, then moderate count, then BM25 or similarity score, then page number. This is where correlated signals may legitimately reinforce: two routes agreeing moves an entry up a list the expert will read in full anyway; it never moves it across a pile boundary.
- The `1 - 0.5 ** len(raised)` score and the similarity thresholds 0.60/0.45 go. No numeric confidence is shown anywhere.
- Every item is stored with its span and reason and shown in the reader only after the page is read (blind read, unchanged).

### E.3 `cannot_assess` and model failure

`cannot_assess` (the model says the entry cannot be judged: garbled, too short, wrong language) and `not_read` (no answer: truncation, refusal, run failure) are **entry states**, never a `none`. An entry in either state is in `not_checked` and blocks `ready` (G.3). When the run ends with entries still `not_checked` after retries, the bundle reaches `ready_with_gaps` and those entries are shown in a pile the expert must deal with, not hidden in `none`. This keeps "model failure is never irrelevance" as a state machine property rather than a prompt instruction.

### E.4 Similarity

Similarity is **ordering only**. It decides the order inside a pile and the order in which the AI read visits non-core entries, so strongly similar entries get graded first. It does not create a `possible` entry on its own. I considered a weak "review priority" band for high similarity with no other evidence and rejected it: under the rule above it would either be a pile (a numeric threshold in disguise) or an ordering (already covered). The 309 irrelevant meaning raises in the baseline disappear with this change by construction.

---

## F. Contextual provenance

### F.1 Contract (Approach A, plus entry pointers)

Input to T-07d, per entry in the batch: the entry's own words as `<word_id> <word>` lines (unchanged), plus **context** as plain text without word ids: the previous and next entry on the same page, and for results the nearest dated consultation entry before it on the same page, each labelled with its `entry_id` and page number. Context is for interpretation; it carries no ids the model could cite, so it cannot be cited by construction.

Output per entry:

```json
{"entry_id": "...", "grade": "clear|may|none|cannot_assess",
 "word_ids": ["p12w4", "p12w5"],          // target entry only, validated as now
 "context_entry_ids": ["e-…"],             // optional: entries from the supplied context that changed the grade
 "reason": "<label from pack list>"}
```

Server validation (`checked()` extended):

- `word_ids` must belong to the target entry's span; anything else rejects the item, as now.
- `context_entry_ids` must be a subset of the entry ids the server put in that entry's context block; anything else is dropped (not a rejection of the grade, because the grade stands on the target words).
- No contextual word ids, no contextual spans. Approach B (model returns word ids for context entries and the server validates each against its page) is correct but adds a second validation surface, longer outputs at 10× burndown, and a reader problem with no good answer (F.2). It can be added later under the same contract by allowing `context_spans`, if a real need appears.

### F.2 Reader and blind read

In the reader, after the target page is read, the reason shows "graded with entry 3 on page 212 in view". The pointer is a page number and an entry position, never text. Clicking it navigates to page 212; the usual 423 applies until that page's read is recorded; only then do its words appear. Nothing on an unread page is ever shown, so rule 3 is preserved, and nothing on the target page is cited that is not in its own words, so rule 2 is preserved.

---

## G. Versioning and job lifecycle

### G.1 What an exact re-run needs

A hash identifies a pack version; it does not reproduce it. The run record must hold, or point permanently to, each of:

| Input | Where it lives | How the run keeps it |
|---|---|---|
| Merged focus-relevant pack sections (topics, terms, strengths, guards, always_show, unreadable threshold, rule facts, raise reasons) | `packs/` in git | **Snapshot**: one content-addressed row in a `pack_snapshots` table (`sha256`, `jsonb`, `git_commit`, pack ids and versions). Runs reference the sha; identical packs share one row. The whole focus section is tens of KB. |
| Expert's term choices and issues | `focus_versions` | `focus_version_id` (already immutable) |
| Query expansion and term configuration | derived from the two above | nothing extra: reproducible from snapshot + focus version + `scoring_rules_version` |
| Prompts and prompt versions | repo, `prompts/t07d.txt` | `prompt_version` per task, already recorded in `ai_calls`; add to the run row |
| Model IDs per role | env | recorded per call in `ai_calls`; add the resolved set to the run row |
| Embedding model and version, PII-strip version, OCR model and segmentation version | code and config constants | string fields on the run row |
| Scoring rules | code | `scoring_rules_version` constant, bumped by the PR that changes pile rules |
| Source entries | `record_entries` | `entry_set_fingerprint` = sha256 over sorted (`entry_id`, `entry_content_sha256`). Needs a new `record_entries.content_sha256` computed by the pipeline from stripped words at extraction (pipeline-owned column; A's range). |

Immutable data: the snapshot row, the focus version, the run row. Referenced: code by git commit (the deploy SHA should be written into the run row if the environment exposes it; whether it does is **unverified**).

### G.2 Reconciliation without a row per entry per route

Drop `focus_run_inventory`. Replace with:

- On the run row: per mandatory route, counts `{eligible, answered, not_read, cannot_assess, excluded}` and the `entry_set_fingerprint`.
- Per entry per run: one row in the results table (the evidence items as `jsonb`, the pile, and a `states jsonb` with each mandatory route's terminal state). This exists in spirit already as the score table; it gains `run_id`.
- The ready check is one query: every live entry has a terminal state for every mandatory route, and the counts match. Growth is one row per entry per run, which is what the product already stores.

### G.3 Lifecycle and publish pointer

```
queued → sorting_lexical → sorted_lexical (usable) → screening (n of N) → ready
                                                                  ↘ ready_with_gaps
any → failed
```

- `focus_runs.status` carries these; `cases.current_focus_run_id` is the publish pointer, moved only when a run reaches `ready` or `ready_with_gaps`. Readers always read the published run; a running re-sort never disturbs the expert's view.
- `ready` requires every mandatory route terminal for every live entry. `ready_with_gaps` is the truthful end state when retries are exhausted; the gap entries are visible as `not_checked`.
- The sign-off check `_core_read_in_full` keeps its current requirements (period source expert, sort not scoring or failed, route runs exist) and additionally requires the published run's status to be `ready` or `ready_with_gaps` with gap entries acknowledged by the expert.

---

## H. Performance estimates

### H.1 Measured inputs

| Input | Measured | Source |
|---|---|---|
| Words per page | mean 134, median 79, p10 50, p90 341, max 857 | 761 OCR recordings, `bundles/synthetic-mrs-a/recordings/ocr/` |
| Words per entry | planted bundles: mean 9, median 8, p90 14; synthetic page-derived: mean 29, median 10 | `focus/*.json`; pages ÷ entries |
| `page_text` layout cost | plain words 1.8 tokens/word; `p1w1`-style ids **3.5 tokens/word**; 7-digit ids 4.1; UUIDs 12.4 | one recorded page, chars ÷ 3.5 |
| Entries per live page | 3.64 | 2,975 ÷ 818 |
| Non-core share of entries | 31% (case period) | section B |
| Prompt | 405 words ≈ 550 tokens, plus issues ≈ 300 | `prompts/t07d.txt` |

Note the id layout doubles input cost over plain text. Short ids matter; word ids in `app.ocr_words` are `text`, so their length depends on how the pipeline formats them.

### H.2 Workload per bundle size (Sonnet-only, non-core population, no thinking)

Assumptions: 29 words per entry (the conservative synthetic figure) × 3.5 = 100 tokens, plus 15 tokens of framing = 115 input tokens per entry; 35 output tokens per entry (grade, a few word ids, reason label); batches sized to ~60 entries (≈7,800 input including prompt, ≈2,100 output, well under any output cap); per-request latency **p50 30 s, p95 60 s** (**unverified**: assumed from ~2,000 output tokens at a typical Sonnet-class rate; a recorded-latency measurement is part of PR1). Retry overhead 10% of requests.

| Bundle | Entries | Non-core entries | Requests | Input tokens | Output tokens | Quota tokens (10× output) | Quota needed for 5 min | Concurrency for 5 min at p50 | Wall time at current app limits (5 rpm, 3 in flight) |
|---|---|---|---|---|---|---|---|---|---|
| 1,000 pages | 3,640 | 1,130 | 19 (+2 retries) | 0.19M | 0.04M | 0.59M | 0.12M TPM | 3 | 4.2 min (rpm-bound) |
| 2,000 pages | 7,280 | 2,260 | 38 (+4) | 0.33M | 0.08M | 1.12M | 0.22M TPM | 5 | 8.4 min |
| 4,000 pages | 14,560 | 4,510 | 75 (+8) | 0.65M | 0.16M | 2.23M | 0.45M TPM | 9 | 16.6 min |

Reading the table: the London on-demand quota (3M TPM Sonnet, default, **account value unverified**) is not the binding constraint at these sizes; the app's own request limiter is. With `bedrock_rpm_limit` around 30 and `bedrock_concurrency` around 10, the 4,000-page non-core screen takes about 5 minutes at p50 and about 10 minutes at p95. The 1,000-page case fits five minutes even today.

### H.3 Options compared (4,000 pages)

| Option | Population | Requests | Quota tokens | Concurrency for 5 min | Cost | Failure behaviour |
|---|---|---|---|---|---|---|
| **A Sonnet-only, non-core** | 4,510 | 83 | 2.2M | 9 | Sonnet rate × tokens (price **unverified**) | Truncation → `not_read`, retry, then gap. Evaluable today on recordings. |
| **B Haiku-only, non-core** | 4,510 | 83 | 2.2M (of 5M quota) | 9 at Sonnet latency; fewer if Haiku is faster (**unverified**) | lower per token (**unverified**) | Same mechanics. Recall **unmeasured**. |
| **C Haiku screen → Sonnet on `may`/`cannot_assess`** | 4,510 + escalated (say 15%: 680) | 83 + 12 | 2.2M + 0.35M | 9 + a short tail | between A and B | Haiku `none` final: recall risk **unmeasured**. Two model versions in provenance per entry. |
| **D Deterministic first, AI on the rest** | This is the **current** `_ASKED_ABOUT` design: entries raised by another route are not sent | as A minus lexical hits (on this bundle lexical raises few non-core entries, so ≈ A) | ≈ A | ≈ A | ≈ A | Recall on entries with no signal rests entirely on the AI read, as in A. |
| **E Grade every readable entry** | 14,560 | 243 + 24 | 7.2M | 27; exceeds 3M TPM at p50 pace | ≈ 3.2× A | Cannot meet five minutes in-region at any concurrency the quota allows. Core grading must be a non-gating second phase (section I, PR6). |

Latency percentiles assume a single pass; p95 doubles the wall time because the slowest batch bounds the run. A bundle's run time is dominated by its longest request, so smaller batches (40 entries) at higher concurrency reduce p95 at the cost of more prompt tokens; prompt caching (supported, 512-token minimum, system prompt ≈ 850 tokens) makes the repeated prompt almost free.

### H.4 Cost

Per-token prices could not be read from the AWS pricing page (dynamic content), so no sterling figure is given. The token counts above are the cost basis: for option A at 4,000 pages, 0.65M input and 0.16M output tokens per run, plus cached prompt reads. Multiply by the in-region prices read from the console at the time of the decision.

---

## I. Revised PR plan

Order follows the founder's two constraints: run identity before more model work, term strength before switching terms on. Every PR is small and behind the existing flags unless stated.

| # | PR | Changes | Files (indicative) | Schema | Tests | Depends on | Performance | Risk |
|---|---|---|---|---|---|---|---|---|
| 1 | **Measure** | Page-level core and workload report from fixtures; words/tokens per entry; latency harness against recordings | `api/app/evals/focus_workload.py`, `make eval-focus` | none | asserts the figures in section B on `synthetic-mrs-a`; runs under fixture packs | none | none | none |
| 2 | **Run identity and publish pointer** | `focus_runs` with status lifecycle, pack snapshot table, versions fields, per-route counts, fingerprint; `cases.current_focus_run_id`; readers read the published run | `features/pipeline/focus_job.py`, `repo.py`, `core/contracts/focus.py` (read side) | A range: `focus_runs`, `pack_snapshots`, `record_entries.content_sha256`, `focus_scores.run_id` | state-machine tests; snapshot sha equality across identical packs; pointer moves only on ready; data-dictionary and state-machine docs | 1 | one hash per entry at extraction | touching the score table; do it additive |
| 3 | **Pack term schema** | Loader accepts the C.3 shape alongside the old keys; `term_id`; strength, guards, variants; no behaviour change (terms still offered unticked) | `core/packs.py` (foundation approval), `packs/_fixtures/` | none | loader tests under fixture packs; forbidden-word guard unchanged | none | none | foundation-owned file |
| 4 | **Evidence profile** | Replace numeric score with evidence items and lexicographic piles; similarity to ordering; `not_checked`, `cannot_assess` states | `features/pipeline/focus.py` `score_entry`, `focus_read.py`, reader `_reasons` | `focus_scores.evidence jsonb`, `states jsonb` | pile rule table tests; "two moderate never strong"; same-span dedupe; baseline rerun on planted bundles (expect the 309 meaning raises to drop) | 2, 3 | none | behaviour change in piles; flag |
| 5 | **Terms on by strength** | `specific` and `broad` searched automatically; `weak` offered; expert exclusions | `setup/focus.py` `add_pack_terms`, `focus_versions` | `focus_versions.excluded_term_ids` | planted-bundle recall (the 135 no-route rows); exclusions honoured | 3, 4 | seconds | more `possible` entries; measured in 1 |
| 6 | **AI read scope and batching** | Token-budget batching; population = non-core readable not otherwise raised (mandatory); core grading as optional non-gating phase; progressive states; thinking settings; `context_entry_ids` contract (F) | `focus_read.py`, `focus_read_repo.py`, `focus_read_job.py`, `core/ai/kit.py` (foundation) | none beyond 4 | recorded fixtures re-keyed for the new batches; truncation → `not_read`; ready never while gaps | 2, 4 | section H | prompt version bump → `make eval` needed before live use |
| 7 | **Limits** | `bedrock_rpm_limit`/`bedrock_concurrency` raised by config after a ramp; optional token-aware limiter in the kit | `core/config.py`, `kit.py` | none | limiter tests | 6 | enables 5 min p50 at 4,000 pages | throttling if the account quota is lower than default; ramp 50%/15 min |
| 8 | **Haiku role (flag, off)** | `MODEL_ROLES["haiku"]`, screening task, escalation path | `core/config.py`, `.env.example`, `focus_read.py` | none | config tests; code path on recordings | 6 | n/a until authorised | no live claim until a paid evaluation is approved |
| 9 | **Core ADR** | Decision on `always_show.entry_kinds` and on unlisted pages, using PR1 numbers; pages shown to the expert as pages | docs, `checks.py` summary wording | none | check summary tests | 1 | none | product decision; not a code change in this round |
| 10 | **Spot check** | 100 random `none` entries; any find reopens the run | as planned before | none | as before | 4 | none | low |

Ordering rationale: 1 gives the numbers everything else is judged by. 2 makes every later behaviour change attributable to a run. 3 is data-shape only and can proceed in parallel with 2. 4 depends on both because evidence items reference `term_id` and a `run_id`. 5 is the first recall change and is measured against 4's baseline. 6 and 7 are the speed work, deliberately after identity and evidence so the larger model population is reproducible. 8 is optional and gated on founder authorisation. 9 is the decision with the largest effect on expert time and needs only PR1.

---

## J. Remaining disagreements

Where I think the challenge is mistaken, with the evidence.

1. **"Do not change the core" and "no unnecessarily large must-read population" conflict on the data.** Section B: 504 of 540 core pages come from the kind rule; the period adds 25. Forced reading is 87% of live pages on the only bundle with pages. Everything in sections C–H moves the remaining 13%. The ADR on the core belongs early (PR9 needs only PR1), not last. I have not changed the core; I am saying the order of decisions should change.

2. **Five minutes is an app-configuration problem before it is a model problem.** The kit's limiter counts requests (5 rpm, 3 in flight) and is account-wide. At 4,000 pages that alone gives 16.6 minutes for Sonnet on the non-core population, while the published London quota allows the run in under 2 minutes of token budget. Raising the app limits and batching by tokens comes before adding a model. The challenge frames the gap as Sonnet versus Haiku; the code says otherwise.

3. **Haiku as "broad screening" inverts the safety argument.** In option C the cheaper model's `none` is final and the stronger model only re-reads what the cheaper model doubted. The recall risk sits exactly where nothing checks it. If Haiku is ever used for the mandatory screen, the evaluation that matters is its false-negative rate on planted entries, not its agreement on `may`. No such recording exists, and the founder has (rightly) not authorised a paid run, so the recommendation today is A with C built behind a flag.

4. **BM25 is not a retrieval mechanism in the sense the objective list means.** Over the same tokens it finds the same documents as the matcher. It is an ordering. Listing it as a separate mechanism would overstate the diversity of signals.

5. **On-demand quota increases.** The challenge asks whether the account needs quota increases. For in-region London the published on-demand TPM quotas are marked **not adjustable**; only cross-region and global profiles are adjustable, and rule 5 forbids those. The route to more in-region capacity is Provisioned Throughput, which is a commitment, not a quota request.

6. **Batch inference.** Neither Sonnet 5.5 nor Haiku 5.5 supports Bedrock batch inference (model cards). The pipeline rule "use Bedrock batch where available in-region" has no target on this generation; the option should not appear in the plan.

7. **Per-entry-per-route inventory.** I agree it should go, but the ready check still needs a terminal state per mandatory route per entry. That state belongs on the existing per-entry results row, not in a new table. "Smaller reconciliation model" is right; "no per-entry state" would be wrong.

8. **Source-type key mismatch.** Flagged in round 2 as a possible cause of wrong core counts. On this bundle it changes nothing because the kind rule catches every such page first. It is still a defect in the fixture or the pack key naming and should be fixed in data, but it is not a workload driver.

Things the challenge said that I now accept without reservation: the page-level unit; the rejection of promote-on-two-weak; declared rather than inferred term strength; separate `cannot_assess`; no numeric confidence; similarity defined as ordering only; snapshot over hash; run identity before wider model use.
