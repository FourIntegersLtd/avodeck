# LLMs as relevance judges, and automation bias when AI triage precedes human review

Notes compiled 23 December 2026. "PR" = peer reviewed; "preprint"; "vendor" = vendor claim. "[calc]" = my arithmetic on a source's published counts. "[snippet]" = seen in a search result, full text not opened.

**Bottom line:** A blanket ban on an LLM relevance judge is not well supported; a ban on an LLM judge that can *demote or exclude* pages still is. Recall depends mostly on threshold, prompt and topic. No study found measures recall on one patient's 1,000–4,000 page bundle against legal issues.

## A1. Agreement between LLM and human relevance labels

### Takeaway
Exact-label agreement is only fair to moderate (κ about 0.3–0.5), and system-ranking correlation (τ about 0.9) says nothing about misses. At a strict "highly relevant" cut, recall of human-relevant passages is about 60–78% (42% for GPT-3.5); at a lenient "anything but irrelevant" cut, the same labels give 90–98%.

### Cited Findings
- UMBRELA (2024, preprint; GPT-4o, temperature 0, zero-shot, passages, TREC Deep Learning 2019–2023): Cohen's κ 0.31–0.37 on four grades, 0.42–0.50 binary; Kendall τ 0.87–0.94 on system ranking — [Upadhyay et al.](https://arxiv.org/pdf/2406.06519)
- [calc] from the confusion matrices in Figure 2 of the same paper. "Relevant" = human grade 2 or 3 — [source matrices](https://arxiv.org/pdf/2406.06519); TREC 2024 row from Figure 5 of [TREC 2024 RAG study](https://arxiv.org/pdf/2411.08275):

| Collection | Recall, LLM grade ≥2 | Precision | Share of pool flagged | Recall, LLM grade ≥1 | Precision | Share flagged | Grade-3 recall at ≥1 |
|---|---|---|---|---|---|---|---|
| DL19 | 65.5% | 89.8% | 19.7% | 91.6% | 49.0% | 50.5% | 78.2% |
| DL20 | 67.6% | 66.1% | 15.0% | 91.5% | 33.0% | 40.6% | 82.4% |
| DL21 | 68.6% | 68.3% | 31.8% | 97.6% | 46.4% | 66.6% | 99.4% |
| DL22 | 60.4% | 82.4% | 13.8% | 89.9% | 39.0% | 43.5% | 85.8% |
| DL23 | 65.1% | 79.9% | 15.0% | 90.1% | 37.9% | 43.9% | 91.1% |
| RAG24 (manual) | 78.4% | 61.2% | 33.1% | 98.4% | 37.6% | 67.6% | 99.7% |

- Faggioli et al. (ICTIR 2023, PR; GPT-3.5, TREC DL 2021): binary κ = 0.26; matrix TP 1,433, FP 1,262, FN 1,994, TN 6,139, which gives recall 41.8% and precision 53% [calc]. The paper cites a human-vs-human κ of 0.52 from an earlier, different experiment — [paper](https://arxiv.org/pdf/2304.09161)
- Thomas, Spielman, Craswell, Mitra (SIGIR 2024, PR; Microsoft authors): mean κ ranged 0.50–0.72 across prompt paraphrases. One prompt's matrix on 3,000 TREC Robust pairs: 1,585 of 1,990 human-relevant caught (recall 79.6% [calc]), precision 94.3% [calc]; LLM "relevant" agreed with TREC 94% of the time, LLM "not relevant" only 68% — [paper](https://arxiv.org/pdf/2309.10621)
- TREC 2024 RAG track (2024 preprint; 77 runs, 19 teams): UMBRELA-only labels ranked systems much as manual labels did (nDCG@20, nDCG@100, Recall@100); LLM-assisted human judging did not improve the correlation; authors conclude humans were stricter than UMBRELA — [Upadhyay et al.](https://arxiv.org/pdf/2411.08275)
- Clarke & Dietz (2024–25): on top systems the agreement collapses (τ 0.84 for top 60 of 75, 0.51 for top 20); using the same LLM to re-rank and to judge gives invalid circular results; automatic labels can be gamed; evidence "insufficient to justify the replacement of human judgments" — [paper](https://arxiv.org/html/2412.17156v2)
- Soboroff (Information Retrieval Research, March 2025, PR): "don't use LLMs to make relevance judgments" for TREC-style evaluation, because the model's ability becomes the ceiling of what can be measured; other assisting uses are allowed — [paper](https://arxiv.org/html/2409.15133v2)
- LLMJudge challenge (2024; 39 submitted labellers, 7 groups): system rankings were consistent (τ) while κ varied widely between labellers — [overview](https://arxiv.org/pdf/2408.08896)
- A 2025 study of 72 prompts, three models, DL 2020/2021, examined prompt sensitivity of LLM labels (binary, graded, pairwise) [snippet/abstract] — [Arabzadeh & Clarke](https://arxiv.org/pdf/2504.12408)

### Inferences
- For triage, the relevant quantity is recall at the lowest threshold that still shrinks the pile. A graded scale with "any non-zero goes up" is strongly preferable to yes/no. The price is that 40–68% of an (already pooled, hard) candidate set gets flagged.
- TREC passages are web text with topical queries. These numbers do not transfer directly to scanned GP records and legal issues.
- The critiques target LLMs as *ground truth for evaluating systems*. They do not address an LLM as one ranking signal whose output a human then reads. They do imply: do not use the judging model to grade its own ranking.

### Gaps
- MacAvaney & Soldaini 2023 was not opened.
- No 2025–2026 study found reporting per-class recall for current (Claude 5 / GPT-5 class) models on TREC-style judging.

## A2. LLM first-pass review: e-discovery and systematic-review screening

### Takeaway
High sensitivity (about 0.9+) is achievable and reported, but it varies widely by topic and prompt, and pooled estimates have wide intervals. Ensembles and recall-oriented rules raise sensitivity at a large cost in precision.

### Cited Findings
- Meta-analysis, 18 studies 2023–2025 (2026 medRxiv; a PubMed record also exists, not opened): title/abstract pooled sensitivity 0.92 (95% CI 0.81–0.96), specificity 0.94 (0.90–0.97); full-text about 0.99 both; examples or chain-of-thought improved sensitivity; high heterogeneity — [preprint](https://www.medrxiv.org/content/10.64898/2026.03.17.26348656v1.full)
- JAMIA 2025 (PR; GPT-3.5, GPT-4, Claude-era models; 119,695 records): best LLM-prompt combinations had sensitivity 0.756–1.000 but precision 0.004–0.096; 66 LLM-human and LLM-LLM ensembles had perfect sensitivity on an 800-record development set, with workload reductions of 37.55%–99.11% — [paper](https://www.ncbi.nlm.nih.gov/pmc/articles/PMC12012331/)
- Cao et al. (Annals of Internal Medicine 2025): optimised GPT-4 prompts, 48,425 citations from 10 reviews, mean abstract sensitivity 97.7%, specificity 85.2%; zero-shot abstract sensitivity 49.0%. **Secondary only** (search summary; journal text not opened) — [preprint](https://medrxiv.org/content/10.1101/2024.06.01.24308323v1.full.pdf)
- Two-model ensemble (GPT-5 Thinking + Gemini 2.5 Pro, inclusive union rule, 16 Cochrane reviews): reported near-perfect sensitivity (preprint, Nov 2025) [snippet] — [medRxiv](https://www.medrxiv.org/content/10.1101/2025.11.03.25339455.full.pdf)
- GPT-4o mini, structured prompt, five reviews: sensitivity 83.2%, specificity 85.2% (preprint, May 2026) [snippet] — [medRxiv](https://www.medrxiv.org/content/10.64898/2026.05.15.26353334v1.full)
- Legal: a 1,600-document real-matter sample reported recall 83.9%, precision 84.7%, varying by document type [snippet] — [UF law journal](https://scholarship.law.ufl.edu/jtlp/vol30/iss2/6)
- **Vendor claims** [snippets]: 88% recall for an LLM review product vs 64% for an active-learning workflow — [Relativity](https://relativity.com/blog/results-are-in-5-lessons-from-an-independent-study-of-air-for-review/); recall 0.89, precision 0.67 over four datasets — [Everlaw](https://www.everlaw.com/blog/ai-and-automation/genai-document-review-surpasses-human-performance-on-real-world-litigation); 85–95% recall (secondary summary) — [HaystackID](https://haystackid.com/wp-content/uploads/2026/01/LTN0123202670120Haystackid.pdf)

### Inferences
- A prudent planning statement is "a well-prompted current LLM can reach about 90%+ recall on many topics, and materially less on some; it must be measured on our own material".

### Gaps
- No controlled 2025–2026 comparison found of binary vs graded labels, or of self-consistency (repeat passes), for screening recall.
- TREC Legal/Total Recall comparisons with current LLMs were not searched.

## A3. Finding relevant evidence in long patient records

### Takeaway
There is no good direct sensitivity figure for whole longitudinal records. Evidence points to passage/chunk-level judging beating whole-record prompting, and to omission as the main failure.

### Cited Findings
- Trial-eligibility RAG pipeline (ML4H 2025; n2c2 data): relevant chunks per criterion F1 0.76; full record, one criterion 0.63; full record, all criteria 0.67. Implicit entities (e.g. dietary supplements) were a source of errors [snippet] — [PMLR paper](https://health-nlp.com/files/pubs/ml4h25.pdf)
- TrialGPT (2023 preprint, later PR): 87.3% criterion-level accuracy on 1,015 patient-criterion pairs, on **synthetic** patients; 30.7% of errors were incorrect reasoning. This is accuracy, not sensitivity on long real records — [paper](https://arxiv.org/pdf/2307.15051)
- Zero-shot LLM evidence retrieval from EHR notes (2023): recall of 58.2, 70.0 and 80.4 for three model configurations in its recall analysis; hallucinated evidence occurred, and model likelihood scores separated it from real evidence with AUC above 0.9. Old models — [Ahsan et al.](https://arxiv.org/pdf/2309.04550)
- RAG vs long context on real inpatient notes (2025 preprint, current version tests GPT-5.4-mini, Mistral, DeepSeek): retrieval using under 8K tokens matched or beat long recent-note context for extraction tasks — [paper](https://arxiv.org/pdf/2508.14817)
- LLM-generated record summaries for chart review (2025 preprint): missing information was the most common error [snippet] — [medRxiv](https://www.medrxiv.org/content/medrxiv/early/2025/06/03/2025.06.02.25328807.full.pdf)
- "Lost in the middle" (Liu et al., TACL; 2023 arXiv): accuracy is highest when the relevant item is at the start or end of a long input and degrades significantly in the middle, including in long-context models (2023 models) — [paper](https://arxiv.org/pdf/2307.03172)
- Medical long-context benchmarks (2024–2025) report degradation with length, mixed by model and task [snippets] — [MedOdyssey](https://arxiv.org/pdf/2406.15019), [medical QA](https://arxiv.org/html/2510.18691v1), [smaller needles harder](https://www.ncbi.nlm.nih.gov/pmc/articles/PMC12478432/)
- Survey of LLM trial recruitment (2025) lists failure types: missed entities, numbers/units, temporal scope, negation, lack of implicit reasoning [snippet] — [survey](https://arxiv.org/pdf/2506.15301)

### Inferences
- Judge one page (or passage) at a time against one issue, with short neighbouring context for continuations; never ask "which of these 2,000 pages matter".
- Lab values, abbreviations, handwriting/OCR noise and "absence of action" (e.g. a referral that should appear and does not) are unlikely to be handled reliably by any page-level relevance judge; this is inference, not measured.

### Gaps
- MedAlign, EHRNoteQA and chart-abstraction accuracy studies were not opened. No measured sensitivity split by implicit evidence, lab values, negation or temporal reasoning was found.

## A4. Unit of judgement and ranking method

### Takeaway
Pointwise page/passage judging is the easiest to audit and parallelise; listwise LLM re-ranking is mainly evidenced on short candidate lists.

### Cited Findings
- Listwise LLM re-ranking (RankGPT, EMNLP 2023) works through a sliding window because of token limits, and re-ranked only the top 30 with GPT-4 to cut cost — [paper](https://arxiv.org/pdf/2304.09542)
- Position/length effects on long inputs: see A3 — [Liu et al.](https://arxiv.org/pdf/2307.03172)
- Thomas et al. found no practically significant effect of prompt length on LLM grading error in their data — [paper](https://arxiv.org/pdf/2309.10621)

### Inferences
- For 1,000–4,000 pages × several issues, pointwise grading costs pages × issues calls (batchable, cacheable); pairwise/listwise over the whole bundle is unnecessary for pile assignment.

### Gaps
- Comparative pointwise vs listwise vs pairwise cost/quality numbers (including post-2023 work) were not extracted.

## A5. Auditability: verbatim spans and rationales

### Takeaway
Checking that a quote exists on the page stops invented text but does not show the quote supports the judgement. No study found shows the effect of a required quote on recall.

### Cited Findings
- ML4H 2026 (preprint v3; 14 LLMs, 222 synthetic questions on guidelines): most models attach verbatim quotes to over 90% of claims by prompting alone, but quotes often fail to substantiate the claim; claude-opus-5: verbatim quotes on 98.0% of claims, fully substantiated 37.1% — [Zhang et al.](https://arxiv.org/pdf/2609.15964)
- Biomedical classification with mechanically validated exact quotes (2026): quote validity about 83–91% across models; extractive evidence aids audit but does not guarantee correctness [snippet] — [PMC](https://pmc.ncbi.nlm.nih.gov/articles/PMC13252682/)
- Discharge-summary judgments (2026): quotes found verbatim for 85–95% of positive judgments; changing commas to semicolons changed judgments in all three models despite the same evidence [snippet] — [MDPI](https://www.mdpi.com/2039-4403/16/11/424)

### Inferences
- The "a yes/no cannot be explained" objection is only partly answered: a server-verified quote lets the expert check the page in seconds (useful), but it is not an explanation of the model's reasoning.
- Safe asymmetry: a verified quote may **raise** a page; a missing or failed quote must never lower it.

### Gaps
- Rationale-first vs label-first prompting: no source retrieved.

## A6. Calibration and recall guarantees

### Takeaway
Statistical recall guarantees need labelled calibration data exchangeable with the case in hand, and usually hold on average, not for each case. None found for LLM screening of this kind.

### Cited Findings
- A conformal recall shortlist sets a threshold from scores of known relevant items and guarantees inclusion with probability ≥1−α only if calibration and test data are exchangeable [snippet; informal site] — [recipe](https://conformalprediction.net/recipes.html)
- 2026 preprint: marginal and average-recall guarantees do not protect individual queries; proposes per-query guarantees [snippet] — [arXiv](https://arxiv.org/html/2611.07579v2)
- 2025 preprint: conformal filtering in retrieval gave target coverage while shrinking context up to threefold; LLM confidence scores were coarse/quantised [snippet] — [arXiv](https://arxiv.org/html/2511.17908v1)
- Statistical stopping rules (Callaghan & Müller-Hansen, Systematic Reviews 2020, PR): test from a random sample whether a recall target is met at a set confidence; about 17% average work saved; true recall is unknown in a live review — [paper](https://pmc.ncbi.nlm.nih.gov/articles/PMC7700715/)
- Most TAR stopping rules lack valid statistical guarantees; quantile-based rules give a recall confidence interval (Lewis, Yang, Frieder, CIKM 2021) [snippet] — [arXiv](https://arxiv.org/pdf/2108.12746)

### Inferences
- Do not claim "95% of relevant pages are in pile 1". With few relevant pages per case, per-case recall cannot be certified without the expert labelling a random sample of the low pile.
- Standard statistics (rule of three): 0 relevant in n randomly sampled low-pile pages gives a 95% upper bound of about 3/n on the share relevant there (n=100 → ≤3%, which in 2,000 pages could still be 60 pages).

### Gaps
- Conformal risk control (Angelopoulos et al.) and prediction-powered inference primary papers were not fetched. No LLM-screening study with a conformal recall guarantee found in one search.

## A7. Combining signals; LLM as a second pass over the discard pile

### Takeaway
Adding an inclusive LLM signal by union cannot lower inclusion recall, and ensemble evidence shows it raises it; direct evidence for "LLM + lexical + dense on records" was not found.

### Cited Findings
- LLM-LLM and LLM-human union-style ensembles reached perfect sensitivity on a development set, at lower precision (JAMIA 2025) — [paper](https://www.ncbi.nlm.nih.gov/pmc/articles/PMC12012331/)
- An LLM judge marked many more pooled documents relevant than the original human labels did (2026 preprint) — some real finds, some leniency [snippet] — [arXiv](https://arxiv.org/html/2609.02745v1)
- LLMs can fill unjudged "holes" in pooled collections (2024) [snippet] — [Upadhyay, Kamalloo, Lin](https://www.semanticscholar.org/paper/LLMs-Can-Patch-Up-Missing-Relevance-Judgments-in-Upadhyay-Kamalloo/a43de6cf6060a0711790a13a2d7682aec0b3580a)

### Inferences
- Recommended design: pile = max(lexical, dense, structured-rule, LLM grade). The LLM can promote, never demote. A second pass over the lowest pile is the same thing run where it is cheapest to adopt.
- Cost of promotion-only: a larger top pile, so more reading and more risk the expert stops early within it.

### Gaps
- No study found measuring union recall of LLM + BM25 + dense for long clinical records; no measured yield of an LLM discard-pile audit in records review.

## A8. Reproducibility and version drift

### Takeaway
LLM outputs are not guaranteed repeatable even at temperature 0, and models retire. A court-facing method must rely on stored outputs with model ID and prompt version, not on re-running.

### Cited Findings
- Vendor documentation: even at temperature 0 results are not fully deterministic, on first-party and third-party cloud inference — [Anthropic glossary](https://platform.claude.com/docs/en/about-claude/glossary.md)
- Anthropic gives at least 60 days' notice before retiring public models; Amazon Bedrock sets its own retirement schedules — [model deprecations](https://platform.claude.com/docs/en/about-claude/model-deprecations)
- Five models "configured to be deterministic", eight tasks, 10 runs: accuracy varied up to 15% across runs; no model was consistently repeatable (Atil et al., v5 April 2025) — [paper](https://arxiv.org/pdf/2408.04667)
- Third-party/search-summary claim, **unverified**: `temperature` is deprecated on Claude 4.7+ models — [primer](https://platform.claude.com/docs/en/claude_api_primer.md) (my text search of that page did not confirm it)

### Inferences
- Persist grade, quote, model ID, prompt hash and date per page; the report can then say what was done. A deterministic floor (lexical/rules) keeps a reproducible minimum.

### Gaps
- No study found measuring run-to-run flip rates for relevance screening with current models. Re-check the temperature point against the Bedrock documentation for the model actually used.

## B1. Automation bias in clinical decision support and image reading

### Takeaway
Wrong AI advice measurably degrades expert decisions, and concurrent AI marks cause more misses on items the AI did not mark. This second effect is the closest analogue to a low-ranked relevant page.

### Cited Findings
- Goddard, Roudsari, Wyatt (JAMIA 2012, systematic review): incorrect decision support raised the risk of a wrong decision, risk ratio 1.26 (95% CI 1.11–1.44; four studies); correct answers switched to wrong in 6–11% of consultations. Mitigators: accountability, less prominent advice, confidence information, information rather than recommendation; training evidence mixed — [paper](https://pmc.ncbi.nlm.nih.gov/articles/PMC3240751)
- Dratsch et al. (Radiology 2023; 27 radiologists, 50 mammograms): inexperienced readers about 80% correct with correct AI suggestions, under 20% with wrong ones; very experienced fell from 82% to 45.5% — [RSNA summary](https://www.rsna.org/news/2023/may/ai-bias-may-impair-accuracy) (secondary)
- Gaube et al. (npj Digital Medicine 2021; 138 radiologists, 127 IM/EM physicians): accuracy significantly worse with inaccurate advice whether labelled AI or human; 41.73% of IM/EM physicians and 27.54% of radiologists **always** gave the wrong diagnosis when advice was inaccurate — [paper](https://pmc.ncbi.nlm.nih.gov/articles/PMC7896064)
- Nishikawa et al. (SPIE 2025; 24 radiologists, 260 tomosynthesis exams, concurrent reading): for cancers the reader had found unaided, detection with AI was 46% when AI had not marked them vs 93% when it had; unaided the figures were 71% and 86%. Overall sensitivity still rose 77%→85%. Note only 7 unmarked cancers; retrospective — [paper](https://search.bwh.harvard.edu/new/pubs/NishikawaConcRead2025.pdf)
- Other CAD work: concurrent and second-reader modes both raised sensitivity; second-reading may protect vigilance [snippets] — [search result: controlled mammography study](https://pubmed.ncbi.nlm.nih.gov/40262459/)
- Randomised oncology prescreening with AI-assisted record review (Nature Communications 2026): automation bias seen in one criterion (performance status) where the AI was substantially wrong [snippet] — [paper](https://www.nature.com/articles/s41467-026-68873-8)

### Inferences
- Over-reliance on "no flag" is the specific risk for a ranked bundle: an expert may treat the low pile as "checked and irrelevant" even though nothing is hidden.
- Overall performance can improve while performance on AI-missed items gets worse; both must be measured.

### Gaps
- No controlled human-first-then-AI vs AI-first comparison for document review. Pathology automation-bias work was not opened.

## B2. Document review: pre-coding and ranking

### Takeaway
Direct evidence is thin. The best found: assessors shown an LLM's grade agreed with it far more than assessors who were not, though the comparison is confounded.

### Cited Findings
- TREC 2024 RAG track: assessors either saw the LLM grade (post-editing) or did not (filtering only) — [paper](https://arxiv.org/pdf/2411.08275)
- [calc] from its Figure 5 (passages LLM graded ≥1): exact agreement with the LLM was 56.4% with the grade shown (3,303/5,854) vs 36.6% without (1,996/5,460); fully manual, same LLM grades, 32.5% (1,972/6,064). Conditions covered different topics, so this is suggestive of anchoring, not proof — [matrices](https://arxiv.org/pdf/2411.08275)
- Risk-of-bias semi-automation RCT: reviewers accepted 91% of machine judgments and 62% of highlighted text unchanged [snippet] — [paper](https://www.ncbi.nlm.nih.gov/pmc/articles/PMC6505190/)

### Inferences
- Show an order/pile and the matched words or quote; do not show "relevant/not relevant" verdicts or percentage scores on the page.

### Gaps
- No study found testing label/score display vs order-only on reviewer accuracy, or "satisfaction of search" in ranked document review.

## B3. Does "ranked, nothing hidden" protect against misses?

### Takeaway
Only if the expert actually reads far enough. Users favour top-ranked results, so the low pile is protective in principle and much less so in practice.

### Cited Findings
- Eye-tracking (Guan & Cutrell, CHI 2007): users rarely looked at lower-ranked results and tried top results even when they appeared less relevant. Web search, not professional review — [paper](https://dmice.ohsu.edu/bedricks/courses/cs606-ir/papers/guan_2007.pdf)
- Screening stopping guidance: early stopping should openly state the risk of missed studies (2024 commentary) [snippet] — [PMC](https://www.ncbi.nlm.nih.gov/pmc/articles/PMC11583672/)

### Inferences
- "Nothing is hidden" is not a sufficient safeguard on its own. Show pages read per pile, require an explicit recorded choice to stop, and state unread pages in the report.

### Gaps
- No evidence found on how far professional reviewers read down ranked lists, or on the measured effect of stopping guidance or match highlighting on misses.

## B4. Mitigations and their measured effects

### Takeaway
Explanations tend to increase acceptance rather than discrimination, unless they let the person verify the answer cheaply. Forcing engagement helps but users dislike it.

### Cited Findings
- Bansal et al. (CHI 2021): explanations did not add to team performance; they increased the chance people accepted the AI's recommendation — [paper](https://arxiv.org/pdf/2006.14779)
- Buçinca et al. (CSCW 2021): cognitive forcing functions significantly reduced over-reliance vs simple explanations, but the most effective designs got the worst user ratings; benefit concentrated in people high in need for cognition — [paper](https://arxiv.org/pdf/2102.09692)
- Vasconcelos et al. (CSCW 2023): explanations reduce over-reliance when they make checking the AI cheaper than ignoring it (maze tasks with highlighted routes) — [paper](https://arxiv.org/pdf/2212.06823)
- Fok & Weld (2023): explanations help only insofar as they let the person verify the prediction, which most do not — [paper](https://arxiv.org/pdf/2305.07722)

### Inferences
- A highlighted verbatim span on the page is a verification aid for "why raised", but offers nothing for pages not raised. The defence there is a forced random sample of low-pile pages, read without labels, which also gives the recall bound in A6.

### Gaps
- No measured effect found for forced random audits, blinded verification or uncertainty display in document review.

## C. The claim "screening studies put AI recall of relevant items at roughly 76 to 83 percent"

### Takeaway
**Not supported as stated and not representative of 2025–2026 models.** 76% and 83% are two individual rows of one table; the 83% row is not an LLM.

### Cited Findings
- Source article: Kim et al., "Evaluating large language models for title/abstract screening: a systematic review and meta-analysis & development of new tool", J Med Artif Intell, vol 8 (published online April 2025; search in mid-2024) — [article](https://jmai.amegroups.org/article/view/10102/html)
- Its pooled sensitivity is **0.812 (95% CI 0.617–0.920)**, false-positive rate 0.110 — [article](https://jmai.amegroups.org/article/view/10102/html)
- Its Table 1 has Guo 2024 (GPT-3.5-Turbo/GPT-4, 24,000 records) sensitivity 0.76, and Lin 2023 (**PubMedBERT**, 89,940 records) 0.83. No sentence in the article states a 76–83% range. Other rows go much lower (GPT-4 0.42 in Khraisha 2024) — [article](https://jmai.amegroups.org/article/view/10102/html)
- The same article's own GPT-4o-mini tool reported **100% sensitivity**, 81% specificity, 14% precision — [article](https://jmai.amegroups.org/article/view/10102/html)
- Newer pooled estimate (2023–2025 studies): 0.92 (0.81–0.96) — [2026 preprint](https://www.medrxiv.org/content/10.64898/2026.03.17.26348656v1.full)
- ISPOR Europe 2025: no poster found stating 76–83%. A prompt-engineering poster (534 abstracts, one review) reports inclusion recall 71% GPT-4o zero-shot, 76% with chain-of-thought, 79% Claude 3.5 Sonnet, 85% with automated prompt optimisation — [poster](https://www.ispor.org/heor-resources/presentations-database/presentation-cti/ispor-europe-2025/poster-session-5-2/testing-automated-prompt-engineering-strategies-for-systematic-literature-review-screening). Conference poster, not peer-reviewed article.

### Inferences
- The number should be removed from the design rationale. It mixes a non-LLM model, 2023-era GPT versions and abstract screening, none of which is page triage in a medical record.
- The same source would not justify "LLMs are safe" either: the interval (0.62–0.92) shows large between-study variation.

### Gaps
- The specific ISPOR poster the claim refers to is unidentified; other ISPOR 2025 posters may contain the figures.

## Overall recommendation for the report writer (inference)
1. Replace "LLM must never judge relevance" with "LLM may only raise a page's priority; it never lowers, hides or excludes one, and the expert never sees a verdict".
2. Grade per page per issue on a graded scale, any non-zero promotes; require a server-verified quote for display, but do not demote when the quote fails.
3. Before switching on, measure recall on expert-labelled synthetic or consented bundles, per issue type, with and without the LLM signal. No published number substitutes for this.
4. Guard against automation bias: random unlabelled low-pile audit, visible pages-read counts, explicit stop action, report states what was not read.
