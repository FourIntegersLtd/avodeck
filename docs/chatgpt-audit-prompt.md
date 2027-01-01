# Audit request: make our document pipeline finish in 5 minutes at any size, and make it more accurate

You are a principal engineer reviewing a production document-processing pipeline. You know Python async, FastAPI, Postgres job queues, S3, Azure Document Intelligence, Claude (direct API and AWS Bedrock), PDF processing, and how to evaluate extraction quality. Audit the system below and give us a design and an ordered plan.

You do not have our code. Everything you need is in this message.

Evidence labels used throughout:

- **[code]** read from the code now running in production
- **[live]** read from the production settings
- **[measured]** timed or counted in a real run
- **[modelled]** our arithmetic, never timed
- **[unknown]** we do not know

## 1. What the product does

An expert witness uploads an unsorted bundle of medical records as PDFs, images, zips or emails. We number every page, read it, and extract facts (results, prescriptions, consultations, letters, examinations, tasks and so on). Each fact links to the exact words on the page. The expert uses these facts in a court report, so a missed or wrong fact is serious.

## 2. The requirement

**A bundle must be fully processed in under 5 minutes, whatever its size: 1,000, 4,000 or 10,000 pages.** This is a hard requirement, not an aspiration.

- **Processing clock:** starts when the last byte of the upload reaches our server. Stops when every page is numbered, read and extracted, with copies, gaps and missing documents identified. It must be under 5 minutes at the 95th percentile.
- **User clock:** starts when the user presses upload. Report this too. The user's internet speed sets a floor we cannot remove, so state that floor and show how much work can be done while the file is still arriving.
- **Time to first use:** opening the case early, once pages can be read, is welcome as an extra. It does not count as meeting the requirement.
- **Several bundles:** show what is needed for 1, 5 and 50 bundles at once.
- Our current limit is 4,000 pages per bundle, so 10,000 pages also needs that limit raised. Say what else breaks at that size.

**Accuracy must not fall, and we want it to rise.** A change that saves time but finds fewer facts is rejected.

If something outside our code prevents 5 minutes (a vendor quota, for example), do not relax the target. Give the exact quota, capacity and cost needed to reach it, and say whether the vendor is likely to grant it.

## 3. Rules you cannot break

1. The browser talks only to our API. No direct or presigned S3 uploads.
2. Real patient data is stored and processed by AI in the UK only. On Bedrock that means London in-region model IDs, never `global.*` or `eu.*` profiles. Compute runs in Amsterdam and holds no data at rest.
3. Names, dates of birth and health numbers are removed before any AI call.
4. Every fact cites word IDs on a numbered page. The server rejects a value that is not in those words.
5. The AI never writes opinion, summary or conclusions.
6. Files are virus scanned before anything opens them.
7. Page numbers are fixed once assigned. Copies are set aside, never deleted. Handwriting is never auto-corrected.
8. Case data is encrypted in our application with a key per case.
9. No patient text in logs.
10. Every job is safe to retry, per step and per page.
11. Nothing specific to a country or specialty is hard-coded. It comes from configuration packs.

If a rule has a large time cost, tell us the cost as a separate note. Do not build the plan on breaking it.

## 4. The stack

- **Browser:** React and TypeScript on Vercel.
- **API and workers:** Python 3.12 and FastAPI on Railway, Amsterdam. Workers take jobs from a Postgres queue (Procrastinate).
- **Database:** Supabase Postgres, London. **Files:** AWS S3, London.
- **Reading pages (OCR):** Azure Document Intelligence, Layout model, UK South.
- **Extraction:** Claude Sonnet 4.6. Production uses the direct Anthropic API today, for synthetic data only. **Real cases must run on Bedrock London, so the requirement has to be met there.**
- **Virus scan:** ClamAV as a private service that sleeps when idle.

Every database query and file request from the workers crosses from Amsterdam to London. The round-trip time is [unknown].

## 5. The pathway today, step by step [code]

### A. Upload

1. Several files upload one after another, never together.
2. A web worker reads the whole file to compute its SHA-256. Nothing is sent until that finishes.
3. The file goes up in 8 MiB parts, 3 at a time, each with its own hash. Interrupted uploads can resume.
4. For each part, the API holds the whole part in memory, checks the hash, encrypts it and writes it to S3 before replying. It then updates a growing database row under a lock.
5. On completion, a job downloads every part again, one at a time, decrypts it and re-checks all the hashes.

### B. Virus scan

6. Another job downloads and decrypts the whole file again and streams it to ClamAV. If ClamAV is asleep, it waits up to 120 s.

### C. Split into pages

7. One split runs at a time per worker process. The whole file is downloaded again.
8. A sandboxed parser counts pages, converts other formats, and unpacks zips and emails.
9. The file is downloaded once more to cut the pages, 16 per window, one window after another. Pages are cut twice: once as a damage check, then again for real.
10. Each page is drawn as a 150 dpi JPEG and a thumbnail. Page PDF, image and thumbnail are encrypted and written to S3 one after another.

### D. Read the words

11. If the page has a usable embedded text layer, we use it and skip OCR.
12. Otherwise one page goes to Azure per request. Each request opens a new connection, submits, then polls for the result.
13. Every word is encrypted on its own and stored as its own row, with position, confidence, and handwritten and crossed-out marks.

### E. Extract facts

14. **Extraction starts only when every page has been read.**
15. Each page is loaded by decrypting every word singly. Identifiers are removed. The first 15 words of the previous page are added as context without IDs.
16. The AI sees one word per line: the word's ID, then the word. 3 pages go in each call on the direct API with a 32,000-token answer limit, and up to 10 pages on Bedrock with a 16,000-token limit.
17. The AI returns JSON for each page (section 6).
18. Code checks the answer, may ask again (section 7), then stores it. **Writes go through one lock per job.**

### F. After extraction, one stage after another

19. Sorting and quarantine suggestions: decrypts every word again.
20. Copies: hashes each thumbnail, compares likely pairs, loads words again. **Copies are found only after the AI has already been paid to read them.**
21. Gaps in the record: code only.
22. Missing documents: **one AI call for each reference** to another document, in turn within a page, 3 pages at a time.
23. Search embeddings: decrypts every word again, then runs a local model in batches of 32.
24. The case opens and the expert is told. **Nothing can be used before this point.**

After the upload, the file is downloaded and decrypted in full 4 times. After that, each page's words are decrypted about 4 or 5 times.

There is also an optional batch mode (off) that splits a bundle into child jobs. It keeps the barrier between reading and extraction, and as built it makes a single bundle slower.

## 6. What the AI is asked for [code]

For each page the prompt asks for:

- `source_type`: what kind of record the page is.
- `printed_dates`: every date on the page. **Our code appears not to use this.**
- `facts`: kind, fields, clinician role, the shortest run of the page's own words that states the fact, and **the ID of every one of those words**.
- `references_out`: other documents mentioned, with word IDs.
- `availability_evidence`: marks showing when something was received, filed or seen.
- `actions_requested_of_clinician`: with word IDs.
- `entries`: each consultation, result or letter on the page, given as a first and last word ID. Entries should together cover every word on the page.

The prompt also says: "If something is unclear, leave it out."

The direct API refuses our strict JSON schema, because it has 72 nullable fields and the limit is 16. Some answers therefore come back outside the allowed lists and have to be asked again. A fix is built but switched off.

## 7. How answers are checked and asked again [code]

**Whole call**

- If any page in a call is missing or fails the word check, the whole call is asked once more. **The second answer replaces the first for every page in the group, including pages that were fine.** The first is kept only if the second is empty.
- An empty or cut-off answer is split in half, down to single pages. Pages left out are asked again alone.
- One page cut off on its own is asked once more with a 64,000-token limit.
- If the direct API fails, the call moves to Bedrock in smaller groups.

**Each page**

- A fact is dropped if its value is not in the words it cites, or if any cited word is crossed out.
- A page is asked again on its own, once, if:
  - any fact was refused by the word check;
  - it has at least 40 words and no facts;
  - less than 50% of its words are covered by **facts and entries together**;
  - entries cover less than 80% of its words.
- The single-page answer **replaces** the first; they are never merged. It is used only if it has no refusals and strictly more facts. When the trigger was thin entries, it needs at least as many facts and wider coverage.
- Pages that still fail are marked for a person to look at.

**Dates and results**

- Dates are set by code from the printed words, never by the AI. Ambiguous dates are marked "please check".
- For test results, code checks that name, figure, unit, range and flag belong to the same row, and marks doubtful ones.

## 8. What we have just changed (live since 31 December 2026)

1. **AI calls at once now follow the provider's limit: 50.** Before, they were tied to the database pool, which gave only 4 on production.
2. AI calls hold no database connection. Database work has its own separate limit (4 on production).
3. All jobs in one worker process share the 50 calls. The gate in front is first come, first served, so a small bundle can wait behind a large one. A fairer per-job scheduler sits behind that gate.
4. The cost guard is checked again just before each call is sent. About 52 calls may already be past it when it trips.
5. A pause, or an error on one page, no longer throws away paid calls in progress. Their answers are stored.
6. Two-digit years no longer depend on which page finishes first.

An earlier fix, live since 25 December, stopped a crash in the picture comparison used to find copies.

**Not changed:** extraction still waits for all reading to finish, writes still go through one lock, and every other stage is as described above.

## 9. Live settings and limits

| Setting | Value | Source |
|---|---|---|
| Main worker | 1 replica, 4 jobs at once | [live] |
| Main worker database pool | 6, plus 2 for the queue | [live] |
| Interactive worker | 1 replica, 2 jobs, database pool 2 | [live] |
| Parser processes on the main worker | **1**, started on demand, up to 3 GiB each | [live] |
| Splits at once | 1 per worker process | [code] |
| Direct Anthropic API | 1,000 calls a minute, 50 at once, 3 pages a call | [code] |
| Bedrock, our own cap | 200 calls a minute, 50 at once, up to 10 pages a call | [live], [code] |
| Bedrock London, Sonnet 4.6 quota | AWS agreed 20 million tokens and 40,000 requests a minute. Not confirmed as active. Daily limit not raised. | support reply |
| Azure | Our limiter: 12 pages a second, 30 at once. Quota taken as 15 a second. | [code] |
| S3 | 16 threads, but a connection pool of 10 | [code] |
| Page files in progress | 20 | [code] |
| Database work in the pipeline | 6 wide, held to 4 by the pool | [code], [live] |
| Queue pickup | polls every 1 s | [code] |
| Cost guard | stops at 6 times the expected tokens | [live] |
| Maximum file size, pages | 500 MB, 4,000 pages | [code] |
| Worker CPU and memory; Supabase pool size | [unknown] | |

**The rate limiter.** Every Azure page and every AI call must first get a slot from a Postgres table, under one global lock per provider. A grant takes about 7 database round trips while the lock is held [code]. A caller that must wait polls again every 0.5 s. At 10 ms a round trip, that alone would allow only about 14 grants a second [modelled]. Please check whether this becomes the bottleneck at the concurrency you propose.

## 10. What we know about speed

**The only production timing [measured]:** 39 pages took **14 min 47 s** on 22 December, before the crash fix and before the change to 50 calls.

| Part | Time |
|---|---|
| Scan, split and read | up to 161 s |
| Extraction | about 298 s |
| Unexplained gap | 80 s |
| Finding copies (crashed) | 136 s |
| Unexplained gap | 80 s |
| The same crash again | 132 s |

One 3-page AI call took about 80 s and wrote about 7,000 tokens: roughly 2,300 a page, at 87 tokens a second. A code comment records about 1,000 tokens a page on an earlier 900-page case. We have not explained the difference.

**No run has been timed since the fixes.**

**Where we think we are now [modelled], excluding splitting, copies, saving, re-asks and missing documents:**

| Pages | Reading at 12 a second | Extraction at 50 calls | Extraction before, at 4 calls |
|---|---|---|---|
| 1,000 | 1.5 min | 9 min | 1 h 50 min |
| 4,000 | 5.5 min | 36 min | 7 h 25 min |
| 10,000 | 14 min | 1 h 30 min | 18 h 30 min |

**What 5 minutes seems to need [modelled],** allowing 2 minutes for reading and 3 for extraction, one after the other, one bundle, no re-asks:

| Pages | Azure pages a second | AI calls at once | Tokens written a minute | Bedrock quota tokens a minute |
|---|---|---|---|---|
| 1,000 | 8 | 150 | 0.8 million | 5 million |
| 4,000 | 33 | 600 | 3 million | 20 million |
| 10,000 | 83 | 1,500 | 7.7 million | 50 million |

The quota column assumes about 15,000 quota tokens a page, with written tokens counting 5 times. Please check that rule for this model.

Note the floor: one AI call takes about 80 s, and one re-ask adds another call on top. More concurrency cannot reduce that. Shorter answers can.

## 11. What we know about accuracy

**Test:** one synthetic 900-page general-practice bundle, using recorded OCR and AI answers.

| Measure | Result | Gate |
|---|---|---|
| Expected facts found | **3,499 of 4,272 (81.9%)** | 90%, **failing** |
| Precision | not reached, because the test stops at the failure above | 95% |
| Source type of page | passes | 98% |
| Unreadable pages | exact match | exact |
| Crossed-out words used in facts | none | none |
| Identifiers sent to the AI | none | none |
| Dates | one known mismatch, on page 57 | |

Expected facts by kind: results 1,848; prescriptions 669; tasks 567; consultations 398; examinations 342; letters 214; phone consultations 209; referrals 20; others 5.

**Be careful with the 81.9%:**

- The AI answers are recordings. For some pages they contain only facts planted for the test. Some of the 773 missing facts may be a fault in the test data, not in the live AI.
- Our notes record this suite passing on 23 December. Many changes to date and result-row checking followed on 25 and 26 December. The timing fits, but we have not investigated and this is not proof of cause.
- The speed change in section 8 did not alter the figure: it is the same with and without it.

**Gaps in how we measure:**

- The live accuracy test, using real AI calls, is only a placeholder.
- There is one test bundle, and it is synthetic.
- Handwriting, faxes and poor scans are not reported separately.
- Recorded answers cannot show the effect of changing a prompt, model, batch size or OCR model.

**Known fault:** a page whose picture hash arrives late is never compared as a copy.

**Weaknesses we suspect. Please confirm, reject or add to these:**

1. **Missed facts can go unnoticed.** Entries count towards coverage. A page with one fact out of ten, but entries covering the whole page, triggers no re-ask.
2. **Replacing instead of merging** can lose correct facts that only the first answer had.
3. **One bad page puts good pages at risk,** because the whole group's answer is replaced.
4. **"If something is unclear, leave it out"** favours silence, with nothing recorded about what was left out.
5. **Facts that run across two pages** get only 15 words of context.
6. **The word check proves the words exist, not the meaning.** A real value under the wrong kind or test name can pass.
7. **One crossed-out word drops the whole fact.**
8. **Pages under 40 words** with nothing extracted are listed but not flagged for a person.
9. **OCR errors pass straight through.** We store word confidence, but we do not know whether extraction makes good use of it.

## 12. Ideas we have already rejected

Do not propose these unless you have strong new evidence:

- a smaller or weaker model, lower OCR quality, or skipping pages
- removing the re-ask of thin pages without something better in its place
- vendor batch services with turnaround of up to 24 hours
- global or EU inference profiles, or direct browser uploads to S3
- trusting a scan's embedded text without checking it
- reusing facts because two pages merely look alike

Ideas we are open to, but consider risky:

- word ranges in place of full word lists: a slightly wrong range could still contain the right value and pass our check
- Azure Read in place of Layout: we use only words, positions, angle and handwriting, but have not compared quality
- finding copies after reading and before the AI

## 13. What to deliver, in this order

1. **Verdict,** in under 200 words. Is 5 minutes at 1,000, 4,000 and 10,000 pages achievable on Bedrock London under our rules? What is the main obstacle at each size?
2. **Time budget.** For each size, a table of every stage: time now, what limits it, time after your changes, and the arithmetic. Show the critical path. Include re-asks, missing-document calls, the slowest calls, saving, and cold starts.
3. **Target design.** Show how pages flow with stages overlapping, as a diagram and short text. Cover:
   - work that can start while the file is still arriving, without opening it before the virus scan passes
   - reading the file as few times as possible
   - splitting one large PDF in parallel
   - extracting each page as soon as it is read, including the need for the previous page's header
   - finding copies before paying for AI
   - workers, processes, memory and database connections
   - replacing or keeping the Postgres rate limiter
   - fairness between bundles, back-pressure and retries
4. **The AI stage.** Pages per call, tokens per page, calls at once, prompt caching, and splitting the task into parallel calls. Show how to cut the tokens written without losing provenance. Give the exact answer format you propose and how the server would verify it.
5. **Accuracy audit.** Go through sections 6, 7 and 11. For each weakness: how it loses or corrupts facts, how to detect it, the fix, its time cost, and the expected effect. Include:
   - replace against merge, with exact merge rules
   - a better signal than coverage for missed facts
   - whether cheap code checks (dates, units, drug names, table rows) can find pages worth a second look
   - how to diagnose the 773 missing facts, step by step, starting with free checks on recorded data
6. **Evaluation design.** What bundles to build, how many pages and facts are needed to detect a 1-point drop, how to handle variation between AI runs, what to report by fact kind and page quality, and the pass or fail rule for release.
7. **Settings audit.** For each setting in section 9: keep or change, new value, reason, and what it might break.
8. **Ranked recommendations.** One table: change, minutes saved at each size, effect on accuracy, effort in days, risk, test, and how to undo it. Group as settings only, small code changes, and larger redesign.
9. **Vendor requests.** Exact Azure, AWS, Supabase and Railway capacity to ask for, for 1, 5 and 50 bundles at once, and a fallback if refused.
10. **Cost** per 1,000 pages, now and after, with sources.
11. **First week.** The first measurements to take, then the order of work. Every step needs a number that tells us whether it worked.
12. **Questions for us.** Only those whose answer would change your advice.

## 14. How to work

- Check current vendor limits, prices and API behaviour, and link your sources. Mark anything you could not confirm.
- Check our arithmetic and correct it where it is wrong.
- Separate what you know from what you assume. Never present a modelled time as a measured one.
- Do not invent file names, functions or behaviour. If something is missing here, state an assumption or ask.
- Label each recommendation as applying to the direct API, to Bedrock, or to both.
- For every speed change, state its accuracy risk and how to test it. For every accuracy change, state its time cost.
- Avoid general advice. "Add parallelism" is only useful with where, how much, what it saves and what breaks next.
- Tell us plainly where you disagree with us.
