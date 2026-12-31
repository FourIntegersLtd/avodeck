# Replace the focus filter's finding engine

**No, the current focused review is not the best approach, and it should not yet be switched on for real cases.** Its frame is sound: nothing is hidden, unreadable pages are set aside for a person, and the report says what was not read. The part that finds relevant records is too weak. In my own small test on a missed bowel cancer referral, the word list caught **4 of 24** relevant entries; adding the meaning-matching model raised that to **9 of 24** at its normal cut-off, and no other cut-off cleanly separated relevant entries from irrelevant ones. The better design reads a fixed core of the records in full, then finds the rest by several independent routes, including a Claude read of every entry that can only move an entry up the reading order, never down. It must then be tested on complete bundles labelled by clinicians. Even so, neither Avodeck nor the expert can honestly promise that nothing was missed in a particular case. The defensible claim is a measured test result, a stated method, and a large enough random check of what was left unread.

**How to read the evidence markers.** Unmarked linked claims were read at source by the researchers or by me. "[Search summary]" means only a search extract was seen. "[Secondary]" means someone else's account of the source. "[Calculation]" is arithmetic by the researchers or me, not a published figure. "[Vendor claim]" is a company's own statement. "[My test]" is a check I ran on this repository. "[Inference]" is judgement. Statements about Avodeck's behaviour come from the code, with the file named.

## The current filter misses ordinary clinical wording

The filter puts each record entry into a pile. It looks for words from a topic list, always shows letters, referrals and anything within 14 days of one key date, and uses an "embedding" model, which turns text into numbers so that passages with similar meanings score as close (`api/app/features/pipeline/focus.py`, `packs/specialty/general-practice/focus_topics.yaml`). Everything else goes to "not matched". The expert can still open that pile, but the report may say it was not read.

I wrote 24 short entries that would matter to a missed bowel cancer referral and ran them through the real scorer and the real launch word list. **These are my own sentences, so this is an illustration of how it fails and not a measurement of its accuracy.** I then ran the same entries through the exact meaning model that Avodeck pins in `api/models.lock.json`.

| What I tested [my test] | Result |
|---|---|
| Relevant entries matched by words | 4 of 24 |
| Relevant entries matched by words or by meaning at the normal 0.60 cut-off | 9 of 24 |
| Irrelevant entries that share a trigger word, matched by words | 6 of 7, including "Keeps fit, runs weekly" |
| Relevant entries scoring above the looser 0.45 cut-off | 24 of 24 |
| Irrelevant entries scoring above 0.45 | 16 of 17, including a flu vaccine |

Words and meaning together still missed "Tenesmus for six weeks" (a feeling of incomplete emptying), "CIBH 8 weeks" (change in bowel habit), "PR bleeding", "Iron deficient anaemia", "Hb 98 g/L MCV 74 ferritin 6", "Lost 6kg since March", "DNA colonoscopy appointment" (did not attend) and "Bowel screening kit not returned". A verruca entry scored 0.564, higher than tenesmus at 0.545. The date window, the always-shown letters or words added by the expert could rescue some of these in a real case. The 0.45 cut-off applies only where a relevant type of fact was also read on the entry.

The makers of the model warn about this. They say its scores cluster between about 0.6 and 1, that **"a similarity score greater than 0.5 does not indicate that the two sentences are similar"**, and that cut-offs should be set from your own data ([BGE model card](https://huggingface.co/BAAI/bge-small-en-v1.5)). Avodeck's cut-offs have not been set that way.

### Weaknesses ranked by the risk of a missed record

The ranking is my judgement. The evidence for each row is stated.

| Rank | Weakness | Evidence |
|---|---|---|
| 1 | **The word list is thin and phrase-bound.** One topic covers all cancers. It has no anaemia, haemoglobin, ferritin, tenesmus, colonoscopy, PR bleeding, iron tablets, screening or missed appointments. | [My test] above. In a hospital-record benchmark, keyword ranking scored 83.9 where the words matched exactly, but 44.8 for synonyms, 38.6 for abbreviations and 36.3 where relevance had to be inferred ([CliniQ](https://arxiv.org/html/2502.06252)). |
| 2 | **The meaning signal cannot make up for it.** It is a small general model, with uncalibrated cut-offs. All of an issue's words are merged into one query, and it scores a whole page, not an entry. | On a page of unrelated entries, adding tenesmus moved the score only from 0.565 to 0.582 [my test]. Text beyond 512 tokens (roughly 350–400 words) is not seen at all (`api/app/core/ai/embed.py`). |
| 3 | **Some issues trigger no topic.** | "Failure to investigate rectal bleeding and anaemia", "delay in diagnosing colorectal carcinoma" and "whether the GP should have arranged a colonoscopy" each matched **no topic** [my test]. The expert must then supply the words. |
| 4 | **Missing action is not looked for.** One symmetrical 14-day window cannot cover months of repeat visits before a late referral. | Read from the code. A failure to refer is proved by what is absent, which no word search finds [inference]. |
| 5 | **The per-case check is five entries.** | `api/app/core/contracts/focus.py`. If 20 relevant entries sit among 2,000 unread ones, five random picks find at least one only **4.9%** of the time [calculation]. |
| 6 | **The 95% test does not test real records.** | It uses 140 invented one-line entries, 20 relevant per topic, with no cancer topic and no meaning signal (`api/tests/repository/test_pipeline_focus_recall.py`). |
| 7 | **Silent failure.** If the meaning model is unavailable, the filter carries on with words alone and only writes a log line. | `api/app/features/pipeline/focus_job.py`. Neither the expert nor the court would know. |
| 8 | **Noise pushes useful entries down.** "FIT", the bowel test, matches "fit note" because capitals are ignored. Negatives such as "no rectal bleeding" are matched but not labelled. | [My test]. People looking at ranked lists rarely look far down ([Guan and Cutrell](https://dmice.ohsu.edu/bedricks/courses/cs606-ir/papers/guan_2007.pdf)). |

### Where the design's cited basis does not hold up

**The case against using AI to judge relevance rests on a misread source.** Decision record 0039 rejects it because AI finds only "76 to 83 percent" of relevant items. The cited article does not state that range. It reports pooled sensitivity (the share of relevant items found) of **81.2%, with a plausible range of 61.7% to 92.0%** ([JMAI review](https://jmai.amegroups.org/article/view/10102/html)). The figures 76% and 83% appear as single-study rows, and the 83% row is PubMedBERT, an older type of model and not a modern chat-style AI. The same article's own tool reported 100%. The record's second source, an unnamed conference poster, could not be checked.

A later analysis of 18 studies found **92%, with a range of 81% to 96%** ([medRxiv preprint](https://www.medrxiv.org/content/10.64898/2026.03.17.26348656v1.full)). All of these studies concern research abstracts, not medical records. They justify refusing to let AI exclude anything. They do not justify refusing to let it add things.

**The record also understates its own warnings.** It cites CliniQ on missed abbreviations, yet leaves the word list to carry most of the load. It concedes that the spot check "is a sense check, not proof". Its status line still says nothing is built, although `docs/pending/focus-filter-and-verify-at-cite.md` says the code is merged with the switches off.

## Read a core in full, then search five ways

The strongest protection is not a cleverer search. It is **a fixed core that the expert reads whatever the software says**. In Hepworth v Coates the expert had not read the witness statements, other experts' reports or hospital discharge reports, and the judge called not asking for the statements and reports "a serious omission" ([2025 EWHC 1907 (KB), paras 96–100](https://caselaw.nationalarchives.gov.uk/ewhc/kb/2025/1907)). In Arksey the expert missed a lumbar puncture "altogether in both of his reports" ([2019 EWHC 1276 (QB), paras 68–70](https://caselaw.nationalarchives.gov.uk/ewhc/qb/2019/1276)).

For a GP referral case, the core should be the whole GP record from the first possible symptom to diagnosis plus a margin, all letters, referrals and results in that period, the claim documents, witness statements and other experts' reports [inference]. The expert sets the start and end dates. This is also the only reliable way to deal with things that did not happen.

Outside the core, five routes should run on every entry. **An entry found by any one route is raised.** No route can cancel another.

| Route | What it adds | Why it is justified |
|---|---|---|
| 1. Clinical codes and concepts | Finds "anaemia" from a coded diagnosis, whatever words were typed | SNOMED CT is the NHS's standard dictionary of coded clinical terms. Matching on its concepts improved one ranking measure by about 25% ([Koopman](https://bevankoopman.github.io/papers/amj2012-towards_semantic.pdf)) [search summary]. Older GP records need the earlier Read codes, as practices moved from April 2018 ([NHS England](https://www.england.nhs.uk/long-read/clinical-coding-snomed-ct/)) [search summary]. |
| 2. Words, abbreviations and misspellings | Cheap, explainable, exact | Still useful, but adding synonyms alone raised one benchmark only from 39.0 to 40.5 ([CliniQ](https://arxiv.org/html/2502.06252)). "FIT" must be case-sensitive or need a nearby test word. |
| 3. Meaning search by entry | Finds related wording nobody listed | Combining three meaning models reached 61.9 against 51.5 for the best single one ([CliniQ](https://arxiv.org/html/2502.06252)). Use many short queries, one per concept, against each entry. |
| 4. Fixed clinical rules | Every listed test result including normal ones, trends, drugs, referrals, missed appointments, endoscopy, tissue reports and screening | Language models are weak on numbers, time and negatives ([study](https://arxiv.org/pdf/2506.15301)) [search summary], so ordinary code should handle them. |
| 5. Claude reads every entry against the issue | Finds relevance that must be inferred | This is the hardest category for every search method: the best single meaning model scored 59.6 ([CliniQ](https://arxiv.org/html/2502.06252)). |

The evidence for combining routes is good but not unanimous. One biomedical study found that combinations did not always win, and that AI-written extra queries **lowered** the share found from 0.887 to 0.839, though the margins of error overlapped ([BioASQ study](https://arxiv.org/pdf/2605.02520)). That is why each route's contribution must be measured, and why AI-drafted search terms should add to an approved list and never replace it.

### Build an approved concept sheet for each kind of issue

A concept sheet is a clinician-approved list of everything that could bear on an issue. For bowel cancer it would cover symptoms, examination findings, blood and stool tests, drugs that hint at the problem, competing explanations such as piles or irritable bowel, family history, referrals, investigations, missed appointments and safety-net advice. It belongs in the specialty pack, so nothing clinical is hard-coded. Claude can draft additions, but a clinician approves them.

Published material gives a head start. There is an existing [colorectal symptom code list](https://www.opencodelists.org/codelist/phc/symptoms-colorectal-cancer/) [search summary], and a [Thames Valley cancer pathway](https://thamesvalleycanceralliance.nhs.uk/wp-content/uploads/2023/09/AS-FIT-and-ve-Fit-summary-with-NICE-update-Sept-2023.pdf) lists the symptoms and tests. Licence terms for commercial use were not verified.

**Sheets must be date-aware.** National guidance on the FIT stool test before referral dates from August 2023 ([NICE DG56](https://nice.org.uk/guidance/dg56/chapter/recommendations)) [search summary], so a 2019 consultation belongs to a different standard. Dates should decide which guideline is displayed. They should never remove an entry from the search, because an "old" symptom remains a fact. The exact wording of the suspected-cancer guideline NG12 could not be opened and needs checking by a clinician.

### Let Claude raise entries, never lower them

Claude should return a grade from a fixed list, a short reason label, and a word-for-word quotation located on the numbered page. The server checks that the quotation is there. **Any grade above "none" raises the entry.** A "none", a failed call or a failed quotation changes nothing, and a failure is reported as "not checked".

A generous threshold matters. Reworking published results from a general web-search benchmark, a strict cut-off found 60–78% of relevant items. Counting any non-zero grade found **90–98%**, at the price of flagging 41–68% of the material ([UMBRELA](https://arxiv.org/pdf/2406.06519), [TREC 2024](https://arxiv.org/pdf/2411.08275)) [calculation]. The reading pile will therefore grow. The honest benefit is a better reading order and not a tiny pile.

A correct quotation does not prove a correct judgement. In one study 98.0% of quotations were word-for-word, but only 37.1% fully supported the claim ([study](https://arxiv.org/pdf/2609.15964)). The quotation check protects against invention, not misjudgement.

This fits "AI never writes opinion" if labels describe the subject ("bowel symptom", "blood result") and never the care ("missed red flag"). It still needs **a new decision record**, because it relaxes the present rule that AI may only suggest search words. Three other rules carry over. Identifiers must be stripped first. Claude's label and quotation must stay locked until the expert has read the page. Models must run in London. On the live list checked on 23 December 2026, Claude Sonnet 5, Sonnet 5.5, Opus 5.5 and Haiku 5.5 were available there in-region; Sonnet 5.6 and Opus 5.6 were not.

For meaning search, Amazon Titan Text Embeddings V2 and Cohere Embed v3 were also in-region in London, but [Cohere Embed v4](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-cohere-embed-v4.html) was not, and Amazon's managed re-ranking service [does not list London](https://docs.aws.amazon.com/bedrock/latest/userguide/rerank-supported.html). No clinical comparison of the available models was found, so they should be tested against the current one. The current model runs inside the Amsterdam worker. The project's hosting decision (ADR 0021) allows processing there with nothing stored, but the founder should know it is not UK processing.

### Handle negatives, handwriting and the expert's marks

**Negatives stay in.** "No rectal bleeding" can be the most important line in a breach case. Filtering out negatives reduced the share found in one study ([study](https://arxiv.org/abs/2603.17580)) [search summary]. Entries should carry a visible label such as "recorded as absent", "past history" or "family history", with no change in rank.

**Unreadable pages go to a person.** A preprint found that one AI model misread 4.5% of handwritten characters on flatbed scans but 33.0% on camera images ([preprint](https://www.preprints.org/manuscript/202611.2756)) [search summary]. A second AI read of the image may raise a page. It must not clear one.

**The expert's marks should reorder what remains.** This method, continuous active learning, has the best record in legal document review. In a 2015 trial no entrant consistently beat its baseline version ([TREC 2015](https://trec.nist.gov/pubs/trec24/papers/Overview-TR.pdf)). It has not been tested on single medical bundles, and its authors also reported occasional spectacular failures ([Cormack and Grossman](https://arxiv.org/abs/1504.06868)). Use it to promote entries, never to announce that it is safe to stop.

### Present an order, not a verdict

Showing AI judgements changes what experts see. Wrong computer advice raised the risk of a wrong decision by **26%** in a review of clinical studies ([Goddard](https://pmc.ncbi.nlm.nih.gov/articles/PMC3240751)). In a mammography study, overall detection rose from 77% to 85% with AI, but readers found only 46% of the cancers that AI had not marked, against 71% unaided; that second result rests on just seven cancers ([Nishikawa](https://search.bwh.harvard.edu/new/pubs/NishikawaConcRead2025.pdf)).

The screen should therefore show no scores, percentages or "not relevant" label. Before a page is read it can say which of the expert's own words matched. An entry raised only by Claude should say "suggested for reading", with the detail revealed afterwards. The lowest pile should be called "**No link found by the computer**". It should be broken down by type, date and source, and stopping should be a recorded choice made by the expert.

## Prove it on whole bundles, then check each case

Two questions are easily confused. Offline testing asks how well the method works on known bundles. The per-case check asks whether anything has obviously gone wrong here. **Neither proves that this bundle has no missed record.**

### The present 95% result supports a much weaker claim

Finding 19 of 20 planted entries is consistent with a true figure as low as **78.4%**. Across all three topics, 57 of 60 is consistent with **87.6%** [calculation; one-sided 95% confidence, meaning a one-in-twenty chance of being fooled]. Even that assumes the invented entries resemble real ones. They do not, because one entry per topic was deliberately written to be missed.

| To support "at least this share is found" [calculation] | No misses | 1 miss | 3 misses | 5 misses | 10 misses |
|---|---|---|---|---|---|
| 95% found | 59 relevant entries | 93 | 153 | 208 | 336 |
| 90% found | 29 | 46 | 76 | 103 | 167 |

These are counts of **relevant entries for each issue type**, not pages. Entries within one bundle resemble each other, so more are needed. With 10 relevant entries per bundle and moderate similarity, the requirement grows about 2.8 times [calculation, illustrative]. A credible first study is about 200–350 relevant entries per issue type drawn from at least 20–30 bundles [inference].

Two clinicians should label every entry in those bundles independently, without seeing the filter's result, and a third should settle disagreements. Report the share found overall, by route, and in the worst bundle. Report separately on handwriting, negatives, results-only entries and entries where relevance must be inferred. List every miss. Hold back some bundles that developers never see. Repeat the test whenever a model, prompt, word list or cut-off changes. The release rule should be that the **lower limit** of the result, and not the headline figure, clears the target.

I would set that target at 95% for the whole system outside the core, with no missed entry that either clinician calls critical. This is a proposed product standard, not a legal one. Disclosure practice often discusses 75–85% ([EDRM guidelines](https://edrm.net/wp-content/uploads/2019/02/TAR-Guidelines-Final.pdf)), but that concerns proportionate searching between parties and should not be borrowed for an expert's duty to consider material facts [inference].

### Raise the per-case check from 5 entries to at least 100

The table assumes 2,000 entries in the lowest pile, a truly random sample, and no relevant entry found in it.

| Entries checked, all clear [calculation] | Relevant entries that could still remain | Share certainly found, if 150 were already found |
|---|---|---|
| 5 | up to 900 | 14% |
| 20 | up to 276 | 35% |
| 100 | up to 57 | 72.5% |
| 300 | up to 18 | 89.3% |
| 600 | up to 8 | 94.9% |

**Five clear entries tell the expert almost nothing.** One hundred would find at least one miss 64% of the time if 20 were hidden, and 93% if 50 were. That makes it a useful alarm but still not proof. Use 100 as the minimum, 300 for high-stakes cases, and offer a full read where the pile is small. The sample must be random, mixed with already matched entries so the expert is not primed, and drawn separately from any "most likely missed" list.

One relevant find should trigger wider terms, a re-run and a fresh sample. The finding must be reported, not quietly replaced by a cleaner sample. A clean sample can mislead too: in one law-firm study this kind of check implied 100% when a blind sample implied 64% ([Redgrave study](https://www.redgravellp.com/docs/default-source/insights-and-news/redgravellp-2026-genai-review-accuracy-study.pdf)). That study is not peer reviewed and its comparison [is disputed](https://edrm.net/2026/10/waterloo-and-elevate-researchers-say-redgraves-air-study-compared-two-different-tasks/).

**Never tell an expert it is "safe to stop".** Common signals such as a long run of irrelevant entries carry no statistical guarantee ([Lewis and colleagues](https://arxiv.org/abs/2108.12746)) [search summary]. Confidence is a poor guide too: lawyers in a classic study believed they had found 75% of relevant documents and had found 20% ([Blair and Maron, reported here](https://jolt.richmond.edu/jolt-archive/v17i3/article11.pdf)) [secondary].

## Tell the court what was not read

**No rule was found that requires an expert to read every page, and no judgment was found approving or condemning software-assisted selection.** The duty is about substance. Practice Direction 35, the court's rules for expert evidence, requires experts to consider all material facts, including those that might detract from their opinion ([PD35 para 2.3](https://www.justice.gov.uk/courts/procedure-rules/civil/rules/part35/pd_part35)). The Supreme Court has said that an opinion based on insufficient data must be stated to be provisional ([Kennedy v Cordia, para 52](https://caselaw.nationalarchives.gov.uk/uksc/2016/6)). Disclosing the method helps, but it does not excuse missing a material record [inference].

The 2014 Civil Justice Council guidance says experts must not mislead about the material they were sent ([paras 13 and 55](https://www.judiciary.uk/wp-content/uploads/2014/08/experts-guidance-cjc-aug-2014-amended-dec-8.pdf)). The report should therefore list everything received, then separate what was read, partly read and not opened. "I have reviewed all the records" must never appear unless it is true.

AI rules are moving. In October 2026 the Civil Justice Council recommended a specific declaration where AI "generates or influences the substantive content" of an expert's report ([final report](https://www.judiciary.uk/wp-content/uploads/2026/10/Use-of-AI-for-the-Preparation-of-Court-Document.pdf)). It was reported as a recommendation, not a rule in force ([EWI, November 2026](https://www.ewi.org.uk/Membership/Day-in-the-life-of-an-Expert-Witness/civil-justice-councils-use-of-ai-for-preparing-court-documents-final-report)). Choosing which records an expert reads can plausibly influence the content, so Avodeck should disclose by default [inference]. The Academy of Experts treats organising files as low risk and advises keeping a log ([guidance](https://academyofexperts.org/practising-as-expert/expert-witness-guidance/guidance-for-expert-witnesses-on-the-use-of-artificial-intelligence-ai/)) [secondary]. The Expert Witness Institute published [model declarations](https://www.ewi.org.uk/News/interim-advice-on-disclosing-the-use-of-ai-for-preparing-expert-evidence) in December 2026. The researchers could not obtain the text, and it should be read before any wording is fixed.

Avodeck's existing appendix wording (`api/app/features/report/words.py`) is a good start. It omits that the sort can miss relevant entries, that a meaning model was used, which version ran, and what the sample can and cannot show. The following is **draft wording for counsel to review, not an official form**:

> I received [N] pages, listed in Appendix X. I read [n] pages in full, including the whole of [core records and dates]. I did not open [m] pages; Appendix X identifies them by type, source and date. To decide the order and extent of my reading I used [tool and version], which uses word rules and artificial intelligence to link entries to the issues in my instructions. It did not form or draft any opinion. I checked [s] entries chosen at random from those where the computer found no link, and found [result]. That check cannot exclude missed entries, and a search of this kind can miss relevant material, particularly in handwritten or poorly scanned pages. I remain responsible for the decision to limit my review in this way. If other material is drawn to my attention I will consider it and say whether my opinion changes.

The instructing solicitor should agree the method in writing beforehand, with the cost of a full read offered as the alternative [inference]. The sort must be re-run when issues, statements or records change. Medical records are special category data, and a data protection impact assessment is [required where processing is likely to be high risk](https://ico.org.uk/for-organisations/uk-gdpr-guidance-and-resources/accountability-and-governance/data-protection-impact-assessments-dpias/when-do-we-need-to-do-a-dpia), which very likely applies here [inference].

In plain terms, the expert can be told: "**The computer has put the records in a suggested reading order. It can miss things. You decide what to read and when to stop, and your report will say what you did not open.**"

## Competitors publish no missed-record rate

All of the following are vendor claims. The researchers found no independent study of medico-legal relevance filtering, and no vendor publishing a validated share of relevant records found.

| Product | What it claims | What is missing |
|---|---|---|
| [Stewart House AIup](https://www.legalfutures.co.uk/associate-news/mro-launches-ai-case-assessment-service-with-expert-sign-off) (UK) | Source-linked index and chronology, possible breaches flagged, optional expert check | No accuracy figure noted |
| [Ctrl AI](https://ctrl-ai.co.uk/insights/ctrl-ai-launches-clinical-negligence-tools-for-claimant-teams) (UK) | Page-linked chronology including handwriting, flags missing periods of care | No accuracy figure noted |
| [MedCase](https://medcase.ai/resources/ai-buyers-guide-law-firms/) | Reads typed text at 97%+ accuracy and handwriting at 92%+ | Accuracy of reading words, not a rate of relevant records found |
| [DigitalOwl](https://www.digitalowl.com/) | "Precision rates of 97% or higher" and 72% less time | Precision is the share of shown items that are right. It says nothing about omissions. |
| [Wisedocs](https://www.wisedocs.ai/blogs/ai-medical-record-review-defensibility) and [Supio](https://www.supio.com/supio-vs-evenup) | Defensibility and source links | No figure on the pages read |

Omissions are the neglected risk. One evaluation of 147 AI clinical summaries found **46 omissions against 5 inventions** ([study](https://www.nature.com/articles/s44401-025-00064-x)) [search summary]. Buyers are worried too: 32% of 555 experts surveyed feared AI checking large volumes of records incorrectly, and 71% favoured disclosing its use ([Bond Solon 2026](https://iims-media-library.s3.eu-west-2.amazonaws.com/wp-content/uploads/2026/11/27092224/bond-solon-expert-witness-survey-2026.pdf)). A published, independently checked missed-record rate would set Avodeck apart.

## Fix the safety gaps before adding intelligence

| Order | Change | Why at this point |
|---|---|---|
| 1 | Keep the switches off for real cases. Correct decision 0039's evidence and status. | The current basis is wrong and the filter is unproven. |
| 2 | Add the always-read core with expert-set dates. Raise the check to 100. Show when any route failed. Correct the pile name and appendix wording. | The largest safety gain, and it needs no new AI. |
| 3 | Split out a bowel cancer concept sheet, widen the triggers and fix "FIT". | Repairs known failures, though only for one topic. |
| 4 | Build the clinician-labelled bundles and measure today's filter. | Without this, no later change can be shown to help. |
| 5 | Add clinical rules and codes. Score entries, not pages, with short queries. Compare meaning models. | Improves the routes that are cheap to run and easy to explain. |
| 6 | Take the decision on Claude's raise-only read, price it, then test it. | Probably the largest gain for inferred relevance, but it changes a rule. |
| 7 | Add reordering from the expert's marks. | Useful once the starting order is sound. |

Step 6 is less of a leap than it sounds, because the pipeline already sends pages to Claude to extract facts. A full relevance pass was estimated at **0.5–4 million input tokens** per bundle, a researcher's assumption that has not been priced. No paid AI run was made for this report.

Several risks stay open. No published study tests this exact task. Clinicians will disagree about relevance, which limits any score. Errors in splitting pages into entries would affect every route at once. A generous filter may save less reading time than customers expect. How courts will treat the method is untested, so counsel and an experts' indemnity insurer should both be asked before launch.

## Conclusion

The founder's doubt is justified, but the lesson is not simply "use smarter AI". The routes fail in different ways, so safety comes from their overlap and from a core that no route is allowed to shrink. That also changes what is being sold: a well-ordered, fully accounted-for review, with time saved only where the evidence allows it.

The labelled bundles are the most valuable thing to build. Models and prompts will be replaced within months, while a trusted set of clinician-judged records will show whether each replacement is safer. It would also give an expert something no competitor was found to offer: a straight answer when counsel asks, "How often does it miss something?"
