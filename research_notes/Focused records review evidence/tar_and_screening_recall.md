# TAR and screening automation: evidence for building and validating a high-recall relevance filter (position as of December 2026)

## TAR 1.0 vs TAR 2.0/CAL: recall and effort against keyword and manual review

### Takeaway
Continuous active learning (CAL: rank everything, a person judges, the model keeps re-ranking) is the best-evidenced high-recall method in this literature, better than one-off training (TAR 1.0) and at least as good as manual review. The evidence comes from large email/document and abstract collections, not clinical record bundles.

### Cited Findings
- 2011, law journal: on five TREC 2009 topics, technology-assisted teams averaged 76.7% recall, 84.7% precision; TREC manual reviewers 59.3% recall, 31.7% precision, after human review of 1.9% of documents. The F1/precision difference was significant (P<0.001); the recall difference was not (P>0.1). Of documents the human reviewers missed, 65% were relevant on their face and 31% clearly relevant under the guidelines. [Grossman & Cormack, Richmond JOLT](https://jolt.richmond.edu/jolt-archive/v17i3/article11.pdf)
- 1985 study, as reported in 2011: searchers told to reach at least 75% recall with keyword queries believed they had; average recall was 20.0% (precision 79.0%). [Blair & Maron, cited in Grossman & Cormack](https://jolt.richmond.edu/jolt-archive/v17i3/article11.pdf)
- Same 2011 article: agreement between human assessors is low (secondary/tertiary assessor recall 52.8%/61.8% against the primary assessor, citing Voorhees), so "manual review finds 60-80%" depends heavily on who is the gold standard. [Grossman & Cormack](https://jolt.richmond.edu/jolt-archive/v17i3/article11.pdf)
- 2014, SIGIR (abstract only, seen through search; full text not read): CAL needed significantly less review effort than passive learning (P<0.01) at any recall level; simple active learning beat passive but was generally worse than CAL. [Cormack & Grossman 2014](https://dl.acm.org/doi/10.1145/2600428.2609601)
- 2015, preprint: the autonomous CAL variant was consistently better than the TAR 1.0 styles, but when it failed it failed "spectacularly, retrieving a near-vacuous number" of relevant documents, and a reliable quantitative recall estimate remained "elusive". [Cormack & Grossman, arXiv 1504.06868](https://arxiv.org/abs/1504.06868)
- 2015, TREC Total Recall: no submitted run, including manual ones, consistently achieved higher recall at lower effort than the baseline CAL implementation (BMI); the organisers also note that an arbitrary 0.8 target is hard to justify without knowing what the missed 20% are. [TREC 2015 overview](https://trec.nist.gov/pubs/trec24/papers/Overview-TR.pdf)
- 2016, TREC: still no run consistently beat BMI. On 34 topics BMI recall was .68 at R, .93 at R+1000, .96 at 2R+1000 (R = number of relevant documents). When scored against a single independent assessor, measured recall was much lower: an assessor with 70% precision caps a perfect system at 70% measured recall. [TREC 2016 overview](https://trec.nist.gov/pubs/trec25/papers/Overview-TR.pdf)

### Inferences
- A static keyword list plus a fixed embedding-similarity cut-off is neither CAL nor TAR 1.0; no validation study of that design was found. Using the expert's own marks to re-rank the remaining pages (CAL) is the closest evidence-backed upgrade.
- With 1,000-4,000 pages the effort savings are much smaller than in the published collections, and scoring every page with a stronger model is affordable.

### Gaps
- No CAL evaluation on collections of 1,000-4,000 medical-record pages was found.
- A 2015 simulation on reaching high recall for each facet of relevance was seen only as a search summary ([Waterloo page](https://cormack.uwaterloo.ca/facet)); not read.

## Stopping rules: which give a real statistical guarantee

### Takeaway
Most popular stopping rules (knee, budget, "N irrelevant in a row", SAFE) are heuristics with no guarantee. Valid guarantees come from random sampling designed for it (target rule, QBCB/QPET), and for small, low-prevalence collections they are expensive.

### Cited Findings
- 2021, CIKM (peer-reviewed): most one-phase stopping rules lack valid statistical guarantees because of sequential bias (testing repeatedly as review proceeds). QPET and QBCB are presented as the first broadly applicable valid sample-based rules; QBCB gives a confidence interval. The target rule (draw random positives until 10 are found, stop once the ranking has found them all) is valid at 95% confidence for roughly 0.74 recall; 9 positives suffice for 0.70. Smaller positive samples usually raise total cost, and a rule that requires all sampled positives is sensitive to one coding error. [Lewis, Yang & Frieder, "Certifying one-phase TAR"](https://arxiv.org/abs/2108.12746)
- 2021, DocEng (peer-reviewed): knee was designed for 0.7 recall; knee and budget ignore the user's target; budget was most stable at high recall but cost more (4.02x optimal vs 2.42x for knee at 0.7). Stopping when a random-sample point estimate reaches the target misses it about half the time; use a lower confidence bound. [Heuristic stopping rules for TAR](https://arxiv.org/abs/2106.09871)
- 2016, SIGIR (read only as a search summary): the target method is provably 95% reliable for 70% recall; knee and budget showed similar or better reliability empirically. [Cormack & Grossman, Engineering quality and reliability](https://doi.org/10.1145/2911451.2911510)
- 2024, Systematic Reviews: a rule should target a user-chosen recall, state confidence, not depend on parameters that need knowledge of the outcome (consecutive-irrelevant counts cannot say how much is missed), and be tested across datasets; many tools use unvalidated rules or none. Cochrane Handbook 6.4 did not recommend stopping early. [Callaghan et al. 2024](https://link.springer.com/article/10.1186/s13643-024-02699-7)
- 2024, ACM TOIS and a 2024 preprint propose point-process and reinforcement-learning stopping methods. [Stevenson & Bin-Hezam](https://eprints.whiterose.ac.uk/id/eprint/205161/), [RLStop](https://arxiv.org/pdf/2405.02525)

### Inferences
- The point-process and RL methods are empirical estimators rather than finite-sample guarantees (read from titles and abstracts only).
- If the tool hides nothing and never tells the expert to stop, it does not need a stopping rule; it needs an honest statement of what the unread pile may contain.

### Gaps
- Callaghan & Müller-Hansen 2020 ([Systematic Reviews 9:273](https://link.springer.com/article/10.1186/s13643-020-01521-4)), a hypergeometric stopping criterion, was not read. A software page says only QBCB and target/recapture rules guarantee recall given an independent random sample ([pyterrier-tar](https://pypi.org/project/pyterrier-tar/), secondary).

## Recall validation, sample sizes and small low-prevalence collections

### Takeaway
An elusion spot check of the "not matched" pile alone cannot certify high recall. With only 50-300 relevant pages, claiming 95% recall at 95% confidence needs either at least 59 randomly sampled relevant pages with none missed, or checking most of the discard pile.

### Cited Findings
- 2014, law review: post hoc recall estimation methods in common use are "either mathematically unsound or could require the manual review of unreasonably large samples". The "direct method" (random sample until 385 relevant are found) is sound, gives ±5% at 95%, but needs about 385/prevalence reviews. Ratio methods (including elusion-plus-sample "eRecall") give biased estimates with far wider error than claimed. Recall should be measured against the original collection, not a culled one. Evidence that the method works and was applied properly matters at least as much as post hoc validation. [Grossman & Cormack, Comments on Rule 26(g), 7 Fed. Cts. L. Rev. 285](https://www.fclr.org/fclr/articles/pdf/comments-implications-rule26g-tar-62314.pdf)
- Same article: unit matters (the same efforts scored 76.8% recall by message and 84.1% by document); TREC 2009 95% margins ranged from ±5.7% to ±25.9%. [Grossman & Cormack 2014](https://www.fclr.org/fclr/articles/pdf/comments-implications-rule26g-tar-62314.pdf)
- 2019, practitioner guidelines: control sets of 400-2,000 documents are typical, larger at very low richness; "a recall rate of 75% to 85% has been a good balance in many cases" and no rigid standard is appropriate. [EDRM TAR Guidelines](https://edrm.net/wp-content/uploads/2019/02/TAR-Guidelines-Final.pdf)
- 2024, conference paper (seen as a search snippet): elusion-based recall estimates were found highly unreliable and overstated. [CEUR-WS Vol-3832](https://ceur-ws.org/Vol-3832/paper1.pdf)
- 2026, law-firm working paper, not peer-reviewed: a review tool's own elusion-based figure said 100% recall where a blind random sample of the whole population measured 64%. [Redgrave working paper 2026-01](https://www.redgravellp.com/docs/default-source/insights-and-news/redgravellp-2026-genai-review-accuracy-study.pdf)
- Secondary (practitioner article, year not captured): a 1,078-document elusion sample with 3 relevant hits implied recall anywhere from 83% to 99%. [JD Supra](https://www.jdsupra.com/legalnews/there-is-no-one-size-fits-all-sample-42659/)

### Inferences
These are my own exact binomial/hypergeometric calculations (December 2026), not published figures. One-sided 95% confidence; assumes simple random sampling and perfect judgements.
- Direct sample of relevant items with zero misses: minimum number needed to certify recall of at least 70% = 9; 75% = 11; 80% = 14; 90% = 29; 95% = 59.
- With misses allowed: 30 sampled relevant items cannot certify 95% even with none missed (bound 90.5%), and certify 75% with up to 3 misses; 59 certify 95% only with 0 misses; 100 with up to 1; 150 with up to 2; 300 with up to 8.
- Elusion only, discard pile of 2,000 pages, ZERO relevant found in n sampled; guaranteed recall:

| Relevant found (F) | n=100 | n=300 | n=600 | n=1,000 |
|---|---|---|---|---|
| 50 | 46.7% | 73.5% | 86.2% | 92.6% |
| 150 | 72.5% | 89.3% | 94.9% | 97.4% |
| 300 | 84.0% | 94.3% | 97.4% | 98.7% |

- So with 50 matched relevant pages, a clean 300-page spot check supports only "at least about 74%". Pages from one consultation or letter are clustered, so true uncertainty is wider.
- A single bundle can rarely certify 95% on its own. More defensible: report the spot check with its stated lower bound; validate the method offline on many expert-labelled bundles, reporting the confidence bound and the worst bundle and issue, not just the mean; and do not present "≥95% on our test set" as a per-case guarantee.
- A test suite that passes at 95% with few labelled relevant items (fewer than 59) has not demonstrated 95%.

### Gaps
- Primary texts by Webber and Roitblat and any Sedona statement on validation sampling were not read.
- No method was found for guarantees on clustered, page-level data.

## Court acceptance: England and Wales, Ireland, United States

### Takeaway
Courts in all three accept TAR in civil disclosure and ask for a reasonable, proportionate, transparent process; none found sets a required recall figure. None of these authorities concerns an expert witness choosing which medical records to read.

### Cited Findings
- England, 2016: Pyrrho approved predictive coding (17.6m documents cut to 3.1m before it; training sample 1,600-1,800; iterative rounds until overturns fell within an agreed tolerance). Reasons included no evidence it was less accurate than manual or keyword review, consistency, cost, and agreement of the parties; the approval is case-specific and sets no recall level. [Pyrrho v MWB [2016] EWHC 256 (Ch)](https://caselaw.nationalarchives.gov.uk/ewhc/ch/2016/256)
- England, 2016: Brown v BCA Trading was the first contested approval, ordering predictive coding over keywords on cost (£132,000 v £250,000-338,000). Secondary sources. [HSF Kramer](https://www.hsfkramer.com/en_US/notes/litigation/2016-07/predictive-coding-ordered-despite-partys-objections), [summary](https://en.wikipedia.org/wiki/Brown_v_BCA_Trading_Ltd_(2016))
- Ireland, 2015: IBRC v Quinn [2015] IEHC 175 approved TAR (cited in Pyrrho). [summary](https://en.wikipedia.org/wiki/Quinn_v_Irish_Bank_Resolution_Corporation_Ltd_(In_Special_Liquidation)_%26_ors.)
- England, 2018: Triumph Controls v Primus [2018] EWHC 176 (TCC) is cited for early engagement on TAR (secondary). [Clifford Chance](https://www.cliffordchance.com/content/dam/cliffordchance/briefings/2018/03/disclosure-technology-assisted-review-and-the-courts-where-are-we-now.pdf)
- PD 57AD (current text) defines TAR widely (App. 1 para 1.15), lists analytical tools including TAR (para 9.6(3)(a)) and lets the court require software or data sampling (para 9.7). The text read sets no recall threshold or validation standard. [PD 57AD](https://www.justice.gov.uk/courts/procedure-rules/civil/rules/part-57a-business-and-property-courts/practice-direction-57ad-disclosure-in-the-business-and-property-courts)
- July 2026, judiciary working party: 215 survey responses; only 33% backed a mandatory document-volume threshold for TAR/AI; respondents want guidance on acceptable AI uses and validation; consultation expected late 2026 or early 2027. [Working Party summary](https://www.judiciary.uk/wp-content/uploads/2026/07/PD57AD-Working-Party-Summary-July-2026.pdf)
- The Law Society says PD 57AD predates generative AI and does not address it (year of guide not captured). [Law Society](https://www.lawsociety.org.uk/topics/civil-litigation/generative-ai-in-legal-disclosure-guide)
- US, 2012 and 2015: Da Silva Moore approved the first negotiated TAR protocol; Rio Tinto called it "black letter law" that courts will permit TAR when the producing party wants it, and said TAR should not be held to a higher standard than keywords or manual review. Hyles (2016) refused to force TAR: the standard is not perfection or the "best" tool but reasonableness and proportionality. Livingston (2020) accepted TAR after keyword culling. [Sedona TAR Case Law Primer, 2nd ed. 2023](https://thesedonaconference.org/sites/default/files/publications/Tar-Case-Law-Primer-2nd-Edition-2023.pdf)
- US, 2018: the Broiler Chicken order (3 January 2018) set a sampling-based validation protocol with disclosed recall figures; read only through a secondary case study. [eDiscovery Today](https://ediscoverytoday.com/wp-content/uploads/2025/06/Validation-Protocol-in-In-re-Broiler-Chicken-Antitrust-Litigation.pdf)
- US, mid-2026: Schulte v LinkedIn, No. 22-cv-00237 (N.D. Cal.) treated a generative-AI review tool as a form of TAR (after search-term culling) and refused to compel elusion estimates or error rates without a specific deficiency; no recall level set. Order not read; sources give 30 June or 1 July. [DLA Piper](https://www.dlapiper.com/en-us/insights/publications/2026/07/court-greenlights-generative-ai-for-document-review), [Arnold & Porter](https://www.arnoldporter.com/en/perspectives/blogs/edata-edge/2026/07/court-declines-to-give-generative-ai-review-special-scrutiny)
- 2026, law review: the author found no sworn US declarations yet attesting to validation of generative-AI discovery outputs; a protocol discussed uses recall, precision and elusion at 95% confidence ±2%, with elusion not above 3%. [Cameron, FCLR](https://www.fclr.org/content/uploads/2026/10/Cameron.10.9.2026.pdf)

### Inferences
- 75-85% is the practitioner range for acceptable recall in disclosure. It should not be carried over to a medico-legal expert, where one missed page can change an opinion.

### Gaps
- No England and Wales judgment from 2020-2026 on TAR or generative-AI review was found; this is not proof there is none.
- The reported requirement to explain not using TAR above 50,000 documents was seen only in a [2026 roundtable note](https://www.fticonsulting.com/japan/-/media/files/insights/articles/2026/mar/using-ai-disclosure-roundtable-discussion.pdf); the Disclosure Review Document text was not verified.
- The Broiler Chicken protocol's sample sizes were not verified.
- No authority or professional guidance was found on machine filtering of records by expert witnesses (not specifically researched).

## Screening automation in systematic reviews

### Takeaway
Active-learning screening typically reaches 95% recall after a fraction of records in retrospective simulations, but results vary widely by dataset and the common stopping habits are not statistically guaranteed.

### Cited Findings
- 2021, Nature Machine Intelligence (numbers from the 2020 preprint): ASReview simulations averaged work saved over sampling at 95% recall (WSS@95) of 83% (range 67-92%); 70-100% of relevant records appeared in the first 10% screened. [van de Schoot et al.](https://doi.org/10.1038/s42256-020-00287-7), [preprint](https://arxiv.org/abs/2006.12166)
- 2023: WSS@95 ranged 63.9%-91.7% across six datasets; naive Bayes with TF-IDF did best. [Ferdinands et al.](https://link.springer.com/content/pdf/10.1186/s13643-023-02257-7.pdf)
- About 2022 (search snippet): in guideline screening WSS@95 ran from 50.15% to 75.76% depending on who labelled. [Harmsen et al.](https://zenodo.org/records/5031907/files/Artificial%20intelligence%20supports%20literature%20screening%20in%20medical%20guideline%20development.pdf)
- SAFE stopping procedure (preprint 2023; publication cited as Boetje & van de Schoot 2024): random training set, active learning, a second search with a different model, quality check. It is a heuristic with no statistical guarantee. [preprint](https://www.researchsquare.com/article/rs-2856011/v1)
- 2026 (search snippet): a replication found SAFE more consistent than a consecutive-irrelevant rule alone, but with a newer model none reached 100% inclusion of full-text includes. [Systematic Reviews 2026](https://link.springer.com/article/10.1186/s13643-026-03185-y)
- 2024: the SWIFT-Active Screener stopping estimate depends on a lookback parameter, and most of 46 catalogued tools lack validated stopping. [Callaghan et al.](https://link.springer.com/article/10.1186/s13643-024-02699-7)

### Inferences
- "95% recall" in this field is a convention measured retrospectively against human labels, not a guarantee for a new review.
- Embedding models and active learning are complementary: seed the ranking with keywords and embeddings, then update it from the expert's marks.

### Gaps
- No performance figures were collected for Abstrackr, Rayyan or RobotAnalyst.
- A secondary claim that no stopping criterion was consistently reliable in simulation was not verified, so it is left out of the findings.

## LLM and generative-AI screening and first-pass review (2023-2026)

### Takeaway
LLM classification can reach high sensitivity and often beats keyword-like precision trade-offs in published screening studies, but performance swings with topic, prompt and model version, so it must be validated on the actual task and supervised. No study of it on medical-record bundles for legal relevance was found.

### Cited Findings
- 2024, Annals of Internal Medicine: GPT-3.5 Turbo on five reviews (22,665 citations): a balanced rule gave sensitivity 81.1-96.5% (specificity 25.8-80.4%); a sensitive rule 94.6-99.8% (specificity 2.2-46.6%); results depended on prompt and time. [Tran et al.](https://doi.org/10.7326/m23-3389)
- 2024, JMIR: sensitivity/specificity in one study 90.0/70.9% (GPT-3.5) and 80.6/99.6% (GPT-4); in another 95.8/11.6% and 87.5/85.5%; human reviewers' sensitivity was 86.7-100%. [Guo et al.](https://www.jmir.org/2024/1/e52758)
- 2024, Research Synthesis Methods: GPT-4 title/abstract performance, after correcting for chance and imbalance, ranged from none to moderate; full-text screening with highly reliable prompts was human-like; substantial caution advised. [Khraisha et al.](https://doi.org/10.1002/jrsm.1715)
- 2025, JAMIA: best configurations had sensitivity 1.000 on a development set, but 0.756-1.000 on a wider set, with precision 0.004-0.096; 66 ensembles kept perfect sensitivity with 37.6-99.1% workload reduction; domain-specific validation needed. [Sanghera et al.](https://www.ncbi.nlm.nih.gov/pmc/articles/PMC12012331/)
- 2026 meta-analysis, 18 studies: pooled title/abstract sensitivity 0.92 (95% CI 0.81-0.96), specificity 0.94, very heterogeneous. An earlier meta-analysis found sensitivity 0.81 (0.62-0.92). [J Evidence-Based Medicine](https://pubmed.ncbi.nlm.nih.gov/42499245/), [J Med AI](https://jmai.amegroups.org/article/view/10102/html)
- 2025 joint position statement (Cochrane, Campbell, JBI, Collaboration for Environmental Evidence): authors stay responsible; AI only where rigour is demonstrably not compromised, with human oversight and reporting, possibly piloted in the user's own context; supports RAISE. It also cites an estimated 13% risk that a single human screener wrongly excludes a relevant study. [Position statement](https://www.ncbi.nlm.nih.gov/pmc/articles/PMC12594113/)
- 2026, law-firm working paper, NOT peer-reviewed, one expert's labels, 73 relevant in a 1,000-document sample: a generative-AI tool had recall 88% (95% CI 78.2-93.4), precision 29%; managed human review recall 64% (52.9-74.4), precision 39%. [Redgrave](https://www.redgravellp.com/docs/default-source/insights-and-news/redgravellp-2026-genai-review-accuracy-study.pdf)
- October 2026 critique (preprint by university researchers and a vendor, via EDRM): the study compared different tasks; on the same gate humans scored 64% and the AI 59.5%; an open-source CAL system substantially matched it; differences within sampling error. Expert and first-level reviewers disagreed heavily. [EDRM report](https://edrm.net/2026/10/waterloo-and-elevate-researchers-say-redgraves-air-study-compared-two-different-tasks/)
- VENDOR CLAIMS, not independently verified (years: current pages): one product is said to exceed 90% precision and recall "in many cases" (DISCO); one provider reports validated recall above 90%, often above 95%, average precision 84%. [Purpose Legal](https://www.purposelegal.io/generative-ai-in-ediscovery-review-do-the-right-thing-and-prove-it/)

### Inferences
- For a 1,000-4,000 page bundle, an LLM relevance read of every page against the instructed issues is feasible and is the most direct way to capture meaning a keyword list misses. Treat it as one signal in a union with keywords and embeddings, then re-rank with expert feedback, and validate it offline per issue type and after every model or prompt change. This combination has not itself been tested in any study found.

### Gaps
- No NICE position on AI screening was checked.
- No study comparing LLM, keyword and embedding-threshold filtering on clinical records was found; none validating an embedding-similarity threshold was found.

## Hybrid protocols and keyword culling

### Takeaway
Filtering by keywords before ranking multiplies losses and cannot be recovered later. Combine signals to order pages, and validate against the whole bundle.

### Cited Findings
- Book chapter by Grossman & Cormack (year not captured): if search terms reach 70% recall and the following review 70%, end-to-end recall is about 49%. [Beware of keyword culling](https://www.iadclaw.org/assets/1/7/10.2-_Grossman_and_Cormack_-_TAR_in_Electronic_Discovery.pdf)
- 2014: recall should be estimated over the original collection, not the keyword-culled one. [Grossman & Cormack](https://www.fclr.org/fclr/articles/pdf/comments-implications-rule26g-tar-62314.pdf)
- Courts have nonetheless accepted culling before TAR or AI review as reasonable (Livingston 2020; Schulte 2026). [Sedona Primer](https://thesedonaconference.org/sites/default/files/publications/Tar-Case-Law-Primer-2nd-Edition-2023.pdf), [DLA Piper](https://www.dlapiper.com/en-us/insights/publications/2026/07/court-greenlights-generative-ai-for-document-review)
- Counter-view, law firm: the test is proportionality, not perfection. [Winston & Strawn](https://www.winston.com/print/v2/content/440342/proportionality-not-perfection-is-what-matters.pdf)

### Inferences
- Verdict on the current design (keyword list + embedding threshold, nothing hidden, elusion spot check, offline ≥95% recall test): not the best-evidenced approach. Hiding nothing and testing recall offline are sound. Weak points: hand-written keywords; a fixed threshold; no learning from the expert's marks; a spot check that cannot bound recall tightly; an offline target that means little without a confidence bound and per-bundle variation.
- Better supported: union of keywords, embeddings and per-page LLM judgement to rank (not exclude); expert feedback re-ranks (CAL); a random sample from the unmatched pile reported with its sample size and lower bound; wording to experts that never implies completeness.
- Expert judgements are themselves noisy, so measured recall has a ceiling; offline labels should be adjudicated by more than one expert.

### Gaps
- No controlled study was found isolating the recall lost to keyword culling before CAL, or testing hybrid keyword+embedding+LLM ranking with a statistical validation sample.
