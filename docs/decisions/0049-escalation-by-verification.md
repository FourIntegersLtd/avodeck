# 0049 Extraction model policy: point, don't write; cheap first, escalate on verification; sweep for misses

Date: 2026-12-31 · Status: proposed · Decided by: the founder · Builds on: ADR 0036 (direct provider, temporary), ADR 0037 (capacity plan), ADR 0047 (pipeline speed), rules 1, 2, 5, 6, 7 and 11 · Plan: `docs/chatgpt-audit-review.md` Part B

## Problem

Extraction (T-07b) sends every page to the largest available model, asks it to write each
fact's value out in words and to cite the word IDs for it, and replaces an answer with a
later one on re-ask. Three costs follow:

1. **Quota and time.** About 2,300 output tokens a page, measured (ADR 0047). On Bedrock
   each output token counts 5x against the tokens-per-minute quota, so a 4,000-page bundle
   needs about 46M weighted tokens in three minutes against an agreed 20M a minute. About
   half of those tokens are the written value, which the server re-derives from the words
   anyway to check it (rule 2).
2. **Cost.** Every page, including blank, cover and administrative pages, costs the same as
   a consultation page on the most expensive model.
3. **Recall.** 81.9% on the 900-page eval corpus against a 90% target. Misses are silent
   unless a whole page is thin; a re-ask discards facts the first answer had.

The audit reviewed in `docs/chatgpt-audit-review.md` proposed smaller fixes within the
same policy. Authored layout templates per practice system or hospital were considered
and rejected: no finite set of templates covers every hospital letter in England and
Wales, so a template lane would fail on the pages that matter most.

## Decision

Four rules, each independent of document layout, practice system or specialty.

### 1. The model points, the server reads

The extraction schema asks for a fact as `kind`, an `entry_anchor` (the first word ID of
the consultation or document entry the fact belongs to), a `record_anchor` (the first
word ID of the row, line or sentence this particular occurrence sits in) and a list of
`fields`, each `field` with its own `word_ids` (and the short `reason` labels rule 1
already allows). It does not ask for `value`. Before any lane is called, the server
segments the page deterministically into **occurrences**: a table row, a line, or a
clause of a sentence split at the pack's conjunction and punctuation patterns, each with
an `occurrence_id` and its first word ID as its anchor. The model picks `record_anchor`
from that list and cannot invent one, so the same occurrence gets the same anchor from
any lane, and a sentence that holds two instructions is two occurrences. The hierarchy is
case, page, entry, occurrence, fact, field, word IDs. Grouping stays: a prescription is
one fact whose drug, dose, frequency and date are fields on it. The server builds each field's value from the cited words with the
normalisation it already uses to verify provenance (case, spacing, number format), and
applies the pack's field type to judge whether the span is plausible for the field (a date
field cites date-like words; a dose cites a number). That check proves the span is well
formed, not that it is the right span; correctness is measured by the eval and by the
expert's verification.

Exceptions, where `value` is still requested: handwriting pages, where the prompt already
allows copying word for word; and any field whose pack definition declares
`value_is_not_a_span` (none today). The exception list lives in the pack (rule 11).

`printed_dates` is removed from the schema: the model's answer is never read
(`extract.py:159`; the stored column comes from `dates.py`).

### 2. Cheap first, escalate on verification

Every page is first sent to the cheapest in-region model lane. The server checks the
answer. A page escalates to the next lane only when a check fails. No check reads layout,
document type or practice system.

| Lane | Model | Entry |
|---|---|---|
| 0 | none: deterministic blank, cover and separator-sheet detector | every page; a page it marks empty goes to no model and is shown as empty |
| 1 | Haiku 5.5, London in-region bare ID (`anthropic.claude-haiku-5-5`, 10x burndown) | every other page |
| 2 | Sonnet 4.6, London in-region bare ID (`anthropic.claude-sonnet-4-6`, 5x) | a lane-1 answer failed a check; the blind sample; the risk list |
| 3 | Opus 4.6, London in-region bare ID (`anthropic.claude-opus-4-6-v1`), **page picture** | a lane-2 answer on a handwriting page failed a check, and only as a `MaskedImage` (rule 7); absent until visual redaction is proven on handwriting |

Lane 3 is conditional because the same OCR text sent to a larger model cannot recover
handwriting the OCR lost; only a picture can, and a picture leaves the server only through
`mask.py`. Haiku 4.5 is not an option: it has no London in-region ID on either Bedrock
endpoint (plan A4).

Checks (each is a configurable threshold with a code default):

- provenance rejections on the page above `LANE_MAX_REJECTED_SHARE` (default 0.2). The share counts each
  fact the lane offered once if it was refused, lost a field to a refusal or is incomplete,
  over the facts it offered from words that are not crossed out (a fact of crossed-out words only is left
  out); no single refusal escalates. A fact given by both the page answer and the sweep counts once:
  they are one fact when they cite the same words, or when they share the words of a field that names the
  fact (a mandatory one; its date only when it has no other) that was refused in neither. They are two when
  any field that tells facts apart (the naming ones and the pack's `identity_fields`, never another date)
  cites different words in each, unless the first was refused there and the second is not. Where either is
  faulted, a shared word such as a unit does not make two values one: one citation must hold the other. So a
  second value is a second fact, whatever the kind. The sweep's sound facts are counted before its faulted
  ones, so a faulted reading never replaces a sound one, whatever order the sweep gave them in. A sweep answer with a
  field that cites a word the page does not have is offered and faulted, and counts beside a fact the page
  answer already had right. Known limits: a fact named only by its date, told twice with two printings of that
  date, counts twice; a faulted fact that differs from a sound one only by its date is not counted;
  where the page answer gave only a name and the sweep gave two values that are both faulted, one of them
  may go uncounted; a sound second reading that lacks the value, or gives another value where the first was
  refused, replaces a faulted first reading, which is then not counted; and two overlapping citations that
  each run past the other count as two facts where either is faulted, which can only send more pages up;
- coverage below the floor in `coverage.py` (unchanged). For the router, `no_facts` fails
  only when entries cover less than half the countable words or a sweep region is open. A region the
  sweep answered "no fact" counts as closed. So a page with no fact from the main call and every region
  answered "no fact" passes on the lane's own word: the evaluation must count such pages separately, so
  that the paid run can show whether that is safe;
- the sweep (rule 3) left candidates the lane's targeted question could not resolve, more
  than `LANE_MAX_UNRESOLVED_REGIONS` (default 3);
- refusal of a page on which the sweep found candidate regions;
- truncated output; schema violation; a provider error after retries;
- the pack's risk list: a page whose facts, **or whose sweep candidates from the page's
  own words** (rule 3: prescription-like, result-like and action-like runs), include
  kinds the pack marks high-stakes (prescriptions, abnormal results, referrals, clinical
  actions) escalates at a sampled rate even when every check passes. The signal reads
  the page, not only the lane's answer, so a high-stakes fact the lane missed entirely
  can still trip it.

A miss that fires none of these is **silent**, and no later lane sees the page. Before
any paid run (plan step 0.1) the 773 recorded misses are scored against every signal
above; **router observability** (adjudicated misses that fire at least one signal, over
all adjudicated misses, per fact kind) is reported, and the signals change before run 3
if the share is low.

Quality assurance: an independent stratified random sample of lane-1 pages that passed
every check (by fact kind and sweep page type, rare high-stakes kinds over-sampled) is
re-run blind on lane 2. A disagreement is **not** a verdict, since lane 2 is not ground
truth and both lanes can share a mistake: it marks the page for adjudication, and lane
1's silent error rate per kind is estimated from an expert-labelled sample of the
disagreements and of a slice of the agreements. The sample rate is configurable
(`LANE_QA_SAMPLE_RATE`), with a minimum sample size per kind and a stated confidence
interval in the eval report. A kind whose adjudicated error is above the per-lane
precision gate joins the risk list. The eval reports four escalation rates separately
(first-pass success, check failure, QA and risk list, sweep) and the total lane-2 load,
because the cost and the quota both depend on their sum.

Model IDs come from the cell config, one per lane (`BEDROCK_LANE1_MODEL_ID`,
`BEDROCK_LANE2_MODEL_ID`, `BEDROCK_LANE3_MODEL_ID`), validated by the existing regex that
refuses `eu.`, `global.` and ARNs (rule 5). A lane with no ID is absent and the router
skips it. The existing `BEDROCK_OVERFLOW_MODEL_IDS` is retired in favour of lanes.

Each lane has its own quota policy and its own cost-guard expectation, because Bedrock
reserves `input tokens + max_tokens` against the quota when a request starts, unweighted,
and settles at the end to input plus cache writes plus output times the burndown weight.
Per lane the config fixes: input and output TPM, tokens per day where the model card
lists one, the output burndown weight, RPM, concurrency, the maximum burst of admissions,
`max_tokens` per call type (full page batch, sweep question, retry of a truncated page),
the maximum initial reservation, the maximum aggregate in-flight reservation, how a
reservation is released on success, timeout and retry, the cache-write and cache-read
treatment, and the thinking setting (Haiku 5.5 has adaptive thinking on by default; a
lane either turns it off or pins its effort, and the setting is versioned with the
lane's prompt and schema). Retries reserve again, so the retry budget is part of the
reservation. These values are inputs to the capacity simulation (plan B7), which is
validated against timed runs before any of them is relied on. Precision and recall are measured and gated
**per lane** as well as blended (`evals/run.py`). Because Sonnet 4.6's earliest end of
life (Feb 2027) is close to this plan's last step, Sonnet 5.5 (London in-region, 10x) is
evaluated as the lane-2 replacement in parallel, through the same eval and capacity
tests.

### 3. The recall sweep

After any lane answers a page, a deterministic pass lists regions of the page that look
like facts and are cited by no fact:

- tokens matching any date format in the pack's calendar;
- numbers followed by a unit, a reference range or a high/low flag;
- runs matching the pack's drug, investigation and procedure vocabularies, and
  prescription-like runs (a drug match near a dose number and a frequency token);
- clinical action phrases and referral markers from the pack's verb and specialty lists;
- measurements, allergy and alert markers from the pack vocabulary;
- lines of low OCR confidence or flagged as handwriting;
- table rows whose sibling rows were cited and this one was not;
- capitalised heading runs followed by a colon or a line break and a value;
- narrative classes, matched by pack vocabulary and sentence patterns, because many facts
  that matter to the case carry no number or drug name: symptoms and presenting
  complaints; diagnoses and problems; examination findings including negatives; history;
  treatment decisions (started, stopped, declined, changed); safety-netting and return
  advice; consent, preference and capacity statements; hospital events; pathology,
  microbiology, radiology and ECG conclusions; follow-up and outstanding items.

Every candidate carries **context features**, computed from the pack's patterns, that the
lane's question passes on rather than suppresses: polarity (stated, negated), temporality
(current, historical, planned), attribution (the patient, a relative or family history, a
quoted third party), and for actions the status (requested, done, declined, considered,
not indicated). A negated or historical diagnosis is still a fact for the case; the
features let the lane classify it instead of guessing, and let the eval slice false
candidates by feature. Narrative vocabulary is expected to be the largest false-candidate
source, ahead of low-confidence OCR, medication vocabulary in history lists, action
phrases in plans, administrative dates and numbers, and table furniture; the miss profile
(plan step 0) ranks them for real.

The sweep also runs **structural completeness checks**, since a missed fact can leave no
uncited words (a value attached to the wrong test, one action extracted out of three in a
cited paragraph): every populated result row has a result fact tied to its test; every
prescription-like row has its mandatory fields; a medication list has no populated
prescription row without a fact (allergy and past-medication rows are excluded by the
pack's list patterns); an entry with several distinct **action-target pairs** has an
action fact for each (pairs, not verbs: the pack's action vocabulary decides whether
"arrange bloods, review and contact" is one plan or three actions). A failed check is a
candidate region. Candidates are ranked by field-type
confidence and by the pack's false-positive list (administrative numbers and dates,
drugs in allergy or history lists, low-confidence words far from clinical vocabulary,
headings and table furniture), and asked in batches of
`SWEEP_BATCH_REGIONS` (default 8) as one short question for the page: for each region, is
there a fact; if so, its kind, fields and word IDs. The answer merges under rule 4. The
batch is a threshold, not a cap: candidates left after a batch on a page whose
disagreement rate is high escalate the page (rule 2), and the next lane is asked about
them. Candidates no lane resolved are stored as the page's `unresolved_regions`: word IDs
and a reason label from a fixed list (`no_fact`, `unreadable`, `struck`, `not_asked`,
`conflict`, `unresolved_after_escalation`). The reader shows them under wording fixed in
ADR 0050 with an expert (working phrase: "parts of this page to check yourself"). This
holds no opinion (rule 1).

Measured on a **frozen, adjudicated miss set**: the 773 recorded misses, re-checked
against the gold fixtures, with annotation errors removed before counting. Reported per
fact kind in `evals/run.py`: sweep recall (misses flagged as candidates over all misses);
**detector precision** (candidates an adjudicator confirms as real facts over candidates
evaluated) and, separately, the **lane confirmation rate** (candidates the lane confirmed
over candidates asked), because a model confirming its own candidate is not evidence that
it was real; **sweep recovery** (misses that ended as correct, provenance-passing facts,
matched on gold identity and field association rather than word overlap, and attributed
to the sweep call that produced them, over all misses); and unresolved regions per 1,000
pages split by disposition (fact found, no fact, illegible, duplicate or struck, left as
a disclosed limitation). No recall claim rests on sweep recall alone: flagging a miss is
not recovering it, and a gain that hands the expert 150 extra regions a bundle to inspect
is not a gain.

The patterns are generic classes; the vocabularies and calendars come from the pack
(rule 11). Nothing in the sweep knows a layout.

### 4. Merge, never replace

Answers for the same page from any lane, re-ask or sweep merge under these rules, tested
on recorded answers before any live run:

1. Two facts are the same record when their kinds match, their `occurrence_id` is the
   same (rule 1: a row, a line or a clause, never a whole sentence holding two
   instructions) and their **identity-defining fields** have equal server-built
   normalised values. The `entry_anchor` alone is not enough: one consultation can hold
   "restart apixaban" and "hold apixaban", or two HbA1c results. The pack names the
   identity-defining fields per kind, apart from the fields a fact needs to be complete.
   Starting lists (open question 7): prescription: drug, strength, route, dose,
   frequency, date or status, indication where stated, and new, repeat or restarted;
   result: investigation, value, unit, specimen date, and specimen or site and sequence
   number where the report gives them; action: action, target, occurrence, due or
   timing, and new or continuing; diagnosis: diagnosis, entry, date, and status (current
   or historical, confirmed or suspected); examination finding: system, finding,
   occurrence; hospital event: event type, date, sequence. A field absent on both sides
   is not compared; one present on both must be equal. If an identity field is present
   on one side only, the two are **not** merged; they are kept as a `possible_duplicate`
   pair for the expert. OCR differences are never corrected to
   force a match. A record that continues across a page break is linked by a
   continuation rule (same entry anchor on the previous page, no new entry heading
   between). Word-ID overlap only nominates pairs to compare; it never decides identity.
   (An overlap rule fails on two prescriptions in one row that differ only in dose, on a
   wide and a narrow citation of one fact, and on one span covering two facts; an
   entry-level rule fails on two medication events in one entry, two results of one
   test, the same drug by a different route, and a diagnosis recorded as history and as
   assessment. The recorded-answer tests also cover: two identical regimens with
   different indications in one sentence; two specimens of one investigation with equal
   values; "repeat U&E today and in one week"; a condition recorded as history and as
   current assessment on one line; a prescription split over two OCR rows; an
   abbreviation against the full test name; a specimen date found by only one answer.)
2. For the same record: keep each field that passes provenance; if both pass with equal
   values, keep the earlier answer's word IDs and retain the other span as alternate
   evidence on the field (two readings of a date field are equal when each holds one full,
   unambiguous date in the pack's order, the dates match and the other words are the same on both
   sides: "am" and "pm" are two readings, and so, until a pack lists date labels, is a label on one
   side only; anything else is compared as text); if both pass with different values, keep both as a `conflict`
   on the record. A conflict is shown to the expert with both provenances, is not citable
   until the expert resolves it, and the resolution is recorded as an event (ADR 0050).
   It is never silently resolved.
3. A field that passed provenance is never dropped because a later answer lacked it.
4. Records with different identity are both kept, even where their words overlap. The one exception
   is a faulted reading (incomplete, or with a field refused) that gives way to a sound record, in
   either order, when all of these hold; otherwise both are kept, because a visible extra costs less
   than a lost fact:
   - same kind and same occurrence (the row, line or clause), and every word it cites is cited by the
     sound record;
   - not every one of its words is also cited by two or more other records of its kind (a heading);
   - no field both give differs: two dates, two yes-or-no answers, words of which neither set holds
     the other, or the same words read two ways; and the two do not give two clinician roles;
   - no identity field has another value in only some of the words the sound record cites for it, as
     one of two values run together would. This holds whichever answer arrived first. Nor, when the
     faulted reading has every mandatory field, another value in more words than the sound record's;
   - it carries no conflict, and only one sound record would take it;
   - the faulted readings that sound record would take give no field two ways and no two roles.
     Otherwise all of them are kept.
   The sound record keeps all source answer IDs and any proven field it lacks, unless the field's
   words overlap words it already shows (leaving that field out is an exception to rule 3); each
   faulted reading is compared with the record as joined so far. Two sound records are never merged
   by shared words, and a fact the expert has verified, edited or rejected is never changed. A reading
   that gave way does not come back if a second sound record citing its words arrives later.
5. Entry coverage never stands in for fact coverage. The current exception in the replace
   rule (`service.py` om:1429-1434) is removed.
6. A refusal stands only if every answer refused the region.
7. A struck-through word drops the field that cites it, not the whole fact. If that field
   is mandatory for the kind, the fact is flagged `incomplete` and cannot be cited until
   the expert resolves it. (Today the whole fact goes, `extract.py:sort_facts`.)
8. Every merge records its source answer IDs so the eval can replay it.

Results persist per page, in one transaction per OCR chunk, keyed
`(page_id, stage, stage_version)`; the per-job write lock goes.

## Consequences

**Quota.** Output tokens per page about halve (modelled: 2,300 to 1,100). Three model
quotas instead of one. A 4,000-page bundle moves from about 46M weighted tokens to about
22M, of which Sonnet carries only the escalated share.

**Cost.** Modelled per 1,000 pages at London list prices (Haiku 5.5 $0.11 / $0.55,
Sonnet 4.6 regional $3.30 / $16.50 per million; AWS price list, 31 Dec 2026): model
spend from about £36 to about £6 at 30% escalation, £10 at 50%, £13 at 70%. Lane 1 is
under £1 of that; the Sonnet escalation workload is the main variable driver of model
spend, but not of the bill: at 30% the Azure Layout estimate (£7.60) exceeds Sonnet
(£5.45), and output tokens per escalated page, sweep and retry traffic and the cache-read
share all move the number. Run 3 therefore reports **Sonnet billed cost per 1,000 source
pages**, every lane-2 call and retry included, with input, output, cache-write and
cache-read tokens by lane, and the scenarios are re-based on it. The price our account
pays is confirmed from Cost Explorer after the first billed run, since Haiku 5.5 is
billed through AWS Marketplace.

**Accuracy.** Recall rises only if the sweep catches real misses; step 0 of the plan
measures, on the recorded 773 misses, how many had a fact-like token on the page. The
merge rules remove a known source of loss. Precision is gated per lane so a cheap lane
cannot hide behind the blended figure.

**Rule 2 is tightened.** There is no written value that could disagree with the cited
words. The span-plausibility check on `word_ids` by field type is new and must be tested
against the recorded values before it rejects anything.

**Rule 5.** Every lane ID is a London in-region bare ID. The Mantle endpoint, Ireland and
`eu.` profiles are not fallbacks. If Haiku 5.5 fails its run, lane 1 becomes Sonnet 4.6
and lane 2 Opus 4.6 (text); with one lane the design reduces to rule 1 plus the sweep,
which still halves quota.

**Quota.** Haiku 5.5's 10x burndown means lane 1 buys money and Sonnet's quota, not total
weighted quota (plan B7). Lane 1 carries every non-empty page, about 17M weighted tokens
a minute at 4,000 pages in three minutes (20M with headroom), so even the supported
bundle size depends on Haiku 5.5's London quota. Its TPM and RPM are read from Service
Quotas and asked of AWS with Sonnet's. Capacity is approved from a discrete-event
simulation specified in plan B7 (service-time samples, batching and repackaging rules,
recorded Azure arrivals, correlated routing, admission with reservations) and validated
against timed runs, never from Little's-law averages: the average in-flight figure is not
a deadline-safe peak. Provisioned Throughput (model units) is not offered for either
model; the Reserved service tier is listed on the Sonnet 4.6 card but not Haiku 5.5's
and is a question for AWS (plan A4, C1), not an assumption here.

**Model lifecycle.** Earliest EOL: Sonnet 4.6 and Opus 4.6 Feb 2027, Haiku 5.5 Oct 2027.
A replacement is a config change plus a re-run of the lane's eval row; a 5.x model in a
4.x lane doubles that lane's weighted quota.

**Rule 6.** The sweep and the router log counts and reasons only, never words.

**Rule 7.** The sweep's question is a text call through `pii.py` like any other; no page
picture.

**Evals.** `evals/run.py` gains per-lane precision and recall, the recall gate at 0.90
(founder decision C4), and a replay of merges from recorded answers. Four paid runs are
proposed (plan step 5), each approved first.

## What was considered and rejected

- **Authored layout templates per practice system or hospital.** Rejected: cannot cover
  every hospital letter; a page the template misreads is a page the expert trusts
  wrongly. Within-bundle layout learning (plan Part 6) is allowed because it learns from
  the bundle's own pages, keeps only what passes provenance, and depends on nothing.
- **A layout-blind classifier before lane 1** to skip blank and cover pages entirely.
  Deferred, not rejected: lane 1 on a blank page is cheap, and a skipped page must still
  be shown as read-by-nobody. Revisit after run 3.
- **A second model voting on every page.** Doubles cost; the sweep is the targeted form.
- **Bedrock structured outputs** to remove schema retries. Deferred: supported on Sonnet
  4.6, Opus 4.6 and Haiku 4.5, but a schema may hold at most 12 optional and 16
  union-typed properties, which the 72-nullable-field strict schema exceeds, and
  truncation at `max_tokens` still yields incomplete JSON. Revisit once rule 1 has shrunk
  the schema.
- **Fine-tuning a Claude model.** Not available in London for current models.
- **Haiku 4.5 through the `bedrock-mantle` endpoint or through Ireland.** Rejected: the
  Mantle endpoint is not offered in eu-west-2, and Ireland is another cell (rule 5).

## Open questions

1. Does writing the value help the model choose word IDs? Run 2 answers it; the fallback
   keeps `value` for affected kinds.
2. The thresholds above are starting points; run 4 tunes them.
3. Whether the sweep's targeted question should go to the same lane or always to lane 2.
   Start with the same lane; measure disagreement in run 4.
4. Haiku 5.5's London TPM and RPM quota (its list price is confirmed); whether its 10x
   burndown leaves lane 1 the bottleneck at 4,000 pages (plan B7).
5. Whether `mask.py` can be shown safe on handwritten pages, which decides whether lane 3
   ever exists.
6. The sample rate for the blind lane-2 check, the minimum sample per kind, who labels
   the adjudication sample, and the risk list's starting kinds (the pack owns the list,
   rule 11).
7. The exact identity-defining fields per kind (the pack owns them; rule 4 gives the
   starting lists); which pairs become `possible_duplicate` most often on the recorded
   answers.
8. The occurrence segmentation rules (rule 1): which conjunction and punctuation patterns
   split a clause in this pack's records, tested on the recorded OCR before the model
   ever picks from the list.
9. Haiku 5.5's tokens-per-day quota and burst behaviour in London, and whether the
   Reserved tier can floor lane 2 for our account.
