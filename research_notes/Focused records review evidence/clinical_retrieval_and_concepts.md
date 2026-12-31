# Clinical retrieval and concept-based query expansion for finding every relevant entry in one patient's record

Compiled 2026-12-23. Evidence tags: **[R]** = I read the source text (page, paper text or live API). **[S]** = search-result summary only; check the original before quoting. **[K]** = model background knowledge, not verified in this research. No study found tests this exact task (high-recall issue-based sorting of one patient's mixed UK bundle), so the architecture advice is an inference from adjacent evidence.

## 1. Lexical vs dense vs hybrid retrieval

### Takeaway
On the closest EHR benchmark, fusing lexical and dense rankings beat either alone by a wide margin on recall, and still missed well over a third of relevant chunks at rank 100. One dense embedding with a fixed cosine cutoff is the weakest defensible design.

### Cited Findings
- CliniQ (2025): 1,000 MIMIC-III discharge summaries, 16,550 chunks of 100 words, 1,246 entity queries (disease, procedure, drug; 43% one word), 77,206 relevant pairs labelled by an LLM (human check: kappa about 0.99 on a small sample). Match types: string 29,149; synonym 24,798; implication 15,932; hyponym 4,288; abbreviation 3,039. — [CliniQ](https://arxiv.org/html/2502.06252) [R]
- CliniQ multi-patient Recall@100: BM25 39.01; BM25 + UMLS expansion 40.53; BGE-base 39.50; MedCPT 41.97; BMRetriever-7B 45.08; OpenAI text-embedding-3-large 48.75; NV-Embed-v2 51.54; **RRF(NV-Embed-v2 + text-embedding-3-large + BM25 with expansion) 61.92**. No reranker was tested. — [CliniQ](https://arxiv.org/html/2502.06252) [R]
- CliniQ single-patient (closest to our case), MRR by match type. BM25: string 83.9, synonym 44.8, abbreviation 38.6, hyponym 42.8, implication 36.3. NV-Embed-v2: 87.7, 84.3, 71.5, 74.4, 59.6. RRF: 94.3, 85.0, 69.2, 73.7, 56.9. These are ranking metrics, not recall. Hybrid helped string matches most and did **not** help implication or abbreviation over the best dense model. — [CliniQ](https://arxiv.org/html/2502.06252) [R]
- CliniQ Recall@100 by query type (multi-patient): BM25 disease 20.4 / procedure 33.6 / drug 53.7; NV-Embed-v2 41.0 / 60.9 / 51.7; RRF 45.6 / 61.8 / 71.7. — [CliniQ](https://arxiv.org/html/2502.06252) [R]
- DR.EHR (2025), an EHR-tuned retriever trained with knowledge-graph and synthetic data: multi-patient Recall@100 64.11 (110M) and 67.04 (7B), vs 51.54 for the previous best. Average single-patient score by match type (DR.EHR-small / NV-Embed-v2 / BGE-base): string 97.3/87.3/86.8; synonym 86.0/83.3/71.6; abbreviation 83.4/72.1/57.2; hyponym 76.9/75.1/64.4; implication 67.6/60.0/52.8. — [DR.EHR](https://arxiv.org/pdf/2507.18583) [R]
- Clinical-domain embedders are not automatically better. On ICD-10 rephrasing match (2024), the top three models were general-purpose and beat the best clinical one (ClinicalBERT) by 15–20%. — [Excoffier et al.](https://arxiv.org/abs/2401.01943) [S]
- 2026 clinical benchmark: domain encoders (BioBERT, ClinicalBERT) underperformed general embeddings, with mean pairwise cosine similarity above 0.90 (embeddings crowded in a narrow cone); clinical context variables explained about as much retrieval variance as model choice. — [JMIR Med Inform](https://medinform.jmir.org/2026/1/e94241/XML) [S]
- LIMIT (2025, ICLR 2026): single-vector embedders score under 20 Recall@100 on a deliberately simple test where BM25 scores about 93.6 and a late-interaction model 54.8; the authors point to cross-encoders or multi-vector models. It is a synthetic stress test, not clinical. — [Weller et al.](https://arxiv.org/html/2508.21038v2) [S]
- Single vectors keep common meaning but drop low-frequency items such as identifiers and rare technical terms (2026 preprint claim). — [arXiv 2612.09303](https://arxiv.org/pdf/2612.09303) [S]
- Cosine thresholds: cosine scores "are usually not interpretable" and should not be compared across queries; the fix proposed is a query-dependent mapping before any global cutoff (2024). — [Cosine Adapter](https://arxiv.org/abs/2408.04887) [S]. A fixed-size cut gives poor recall on broad queries and poor precision on narrow ones; per-query cutoffs improved both (2024/2025). — [pEBR](https://arxiv.org/html/2410.19349v2) [S]
- Fusion: a tuned weighted sum of normalised scores (convex combination) beat reciprocal rank fusion in and out of domain, needing only a few labelled examples (SIGIR 2023). — [Bruch et al.](https://arxiv.org/abs/2210.11934) [S]
- Counter-evidence: on BioASQ (2026, 250 questions, LLM-judged context recall) dense 0.887, BM25+dense hybrid 0.874, cross-encoder rerank 0.852, LLM multi-query 0.839. Untuned weights, overlapping confidence intervals; reranking a short list raised precision and lowered recall. — [arXiv 2605.02520](https://arxiv.org/pdf/2605.02520) [R]
- TrialGPT (2023 preprint; Nature Communications 2024): LLM-generated keywords plus hybrid fusion recalled over 90% of relevant trials while examining under 6% of the collection (patient-to-trial matching, not within-record search). — [Jin et al.](https://arxiv.org/abs/2307.15051) [S]
- BEIR: BM25 beat most individual dense models on Recall@100 (2021–2023 baselines). — [BEIR resources](https://arxiv.org/html/2306.07471) [S]

### Inferences
- Use at least two independent lexical/concept and dense signals and take the **union** for the candidate set. Fusion is for ordering, and must never delete a lexical or code hit.
- A cutoff of 0.60 (or 0.45 with a related fact) has no evidential basis unless calibrated on labelled pages per topic for the exact embedding model. It should not be the only route to the "possible" pile.
- One embedding of a topic name is a poor query. Use many short sub-queries per issue (each symptom, sign, test, drug, procedure) and take the maximum score.
- "Implication" matches (test result or drug implying a condition) are the weakest category for every retriever. They need explicit clinical knowledge (rules, codes, LLM judgement), not a better embedder alone.

### Gaps
- No CliniQ-style recall@k for single-patient retrieval. No head-to-head of the London-available embedders (Titan v2, Cohere v3) on clinical text. No verified TREC Clinical Trials or Precision Medicine recall table for hybrid vs single (participant papers mostly report nDCG; see [CSIROmed 2023](https://trec.nist.gov/pubs/trec32/papers/CSIROmed.C.pdf)). No verified clinical results found for SPLADE or ColBERT. MTEB medical subsets not checked.
- Failure of dense retrieval specifically on **numbers and lab values**: no controlled study found.

## 2. Ontology expansion, guideline concepts and code lists

### Takeaway
Concept-level matching with SNOMED CT/UMLS raises recall, especially for synonyms and narrower terms, but modestly on its own and only for what the ontology encodes. Published UK code lists exist for colorectal symptoms and are a better starting point than hand-written words.

### Cited Findings
- CliniQ: UMLS expansion of BM25 lifted synonym MRR 44.8 to 53.1 and hyponym 42.8 to 51.2, but did nothing for abbreviations (38.6 to 38.4) and little for implication (36.3 to 38.1); multi-patient Recall@100 only 39.01 to 40.53, with MRR slightly down (59.18 to 57.81). — [CliniQ](https://arxiv.org/html/2502.06252) [R]
- Matching queries and records as SNOMED CT concepts beat a keyword baseline by 25% in MAP on a real medical-records collection (Koopman et al., about 2011–2012). — [Koopman et al.](https://bevankoopman.github.io/papers/amj2012-towards_semantic.pdf) [S]
- Missing or wrong SNOMED is-a links measurably change recall and precision of cohort queries (2024). — [PMC11648736](https://www.ncbi.nlm.nih.gov/pmc/articles/PMC11648736/) [S]
- England's GP practices moved to SNOMED CT in phases from April 2018; Read codes last released April 2018; final Read v2 to SNOMED mapping tables April 2020, now static. Lab-to-GP messaging used the Pathology Bounded Code List with a SNOMED translation table. — [NHS England clinical coding](https://www.england.nhs.uk/long-read/clinical-coding-snomed-ct/) [S]
- Read-to-SNOMED/ontology mapping is not one-to-one and automatic mapping introduces errors (2022, UK Biobank GP data). — [PMC9757572](https://pmc.ncbi.nlm.nih.gov/articles/PMC9757572) [S]
- OpenCodelists (University of Oxford primary care group) publishes SNOMED CT lists for colorectal symptoms: change in bowel habit, iron-deficiency anaemia, rectal bleeding, weight loss, and a combined list; the pages warn they are not universal definitions. — [OpenCodelists](https://opencodelists.org/codelist/phc), [combined list](https://www.opencodelists.org/codelist/phc/symptoms-colorectal-cancer/) [S]
- HDR UK Phenotype Library mirrors some (e.g. weight loss PH3820, change in bowel habit PH3817) and has iron-deficiency anaemia PH4211. — [PH3820](https://phenotypes.healthdatagateway.org/phenotypes/PH3820/detail), [PH4211](https://phenotypes.healthdatagateway.org/api/v1/phenotypes/PH4211/detail/) [S]
- NG12 (2015, lower GI updated 2023): refer on a suspected cancer pathway if FIT is at least 10 µg Hb/g; consider referral for a rectal mass (rec 1.3.5) without needing FIT first; FIT is not needed first for unexplained anal mass or ulceration; safety-net when FIT is negative or not returned. — [NG12 recommendations](https://www.nice.org.uk/guidance/ng12/chapter/recommendations-organised-by-site-of-cancer) [S; direct fetch was refused, 403]
- DG56 (published 24 August 2023): quantitative FIT (HM-JACKarc or OC-Sensor) to guide referral, threshold 10 µg/g. — [DG56](https://nice.org.uk/guidance/dg56/chapter/recommendations) [S]. A later NICE document, HTG690, appears to succeed it; date not confirmed. — [HTG690](https://www.nice.org.uk/guidance/htg690/chapter/recommendations) [S]
- A 2023 English cancer alliance pathway lists, for FIT: abdominal pain, abdominal lump, change in bowel habit, weight loss, iron-deficiency anaemia, rectal bleeding; GP to arrange FIT, U&E, Hb, ferritin, coeliac serology; anal/rectal lump or ulceration referred regardless of FIT. — [Thames Valley Cancer Alliance](https://thamesvalleycanceralliance.nhs.uk/wp-content/uploads/2023/09/AS-FIT-and-ve-Fit-summary-with-NICE-update-Sept-2023.pdf) [R; local adaptation]
- Predictive value context: new rectal bleeding at 45+ had a 5.7% PPV for colorectal cancer in primary care; its absence had a likelihood ratio of only 0.7. — [PMC27509](https://pmc.ncbi.nlm.nih.gov/articles/PMC27509), [BJGP 2011](https://bjgp.org/content/61/586/e231) [S; attribution between these two not checked]

### Inferences
- The concept set must be **versioned by date of the events**, not by today's guideline. [K, verify against archived NICE text]: the 2015 NG12 lower GI referral criteria were age-banded (40+ weight loss with abdominal pain; 50+ unexplained rectal bleeding; 60+ iron-deficiency anaemia or change in bowel habit; occult blood positive), with a separate 2017 DG30 FIT route for lower-risk symptoms. The 2023 text added FIT for almost all symptom groups, including 60+ with anaemia without iron deficiency, under-50s with rectal bleeding plus pain or weight loss.
- A guideline gives the referral criteria, not the whole relevant set. The expert also needs differential and confounding evidence (haemorrhoids, IBS diagnoses, iron prescriptions, bowel screening results, family history, DNAs, safety-netting advice, referral letters and rejections, colonoscopy and histology).
- Expand along is-a children for findings; add non-hierarchical links by hand or LLM-drafted and clinician-approved lists (drug to indication, test to condition). dm+d/BNF class expansion covers iron, laxatives, loperamide, antispasmodics, haemorrhoid preparations. [K]
- Store expansions as reviewed, versioned data per topic (pack content), not generated live, so the same case sorts the same way and the method can be stated in a report.

### Gaps
- No verified head-to-head of expert word lists vs SNOMED expansion vs published code lists on recall/precision in UK records.
- QCancer colorectal inputs ([K]: rectal bleeding, abdominal pain, appetite loss, weight loss, anaemia, family history, alcohol; sex-specific, includes change in bowel habit for men) and CPRD code lists were not verified.
- LOINC/dm+d licensing and coverage not researched; SNOMED CT UK use under national licence via TRUD is [K].

## 3. Concept extraction and entity linking

### Takeaway
MedCAT is the UK-proven SNOMED linker, but its published figures show it misses a material share of concepts, so it should add recall and never be the only filter.

### Cited Findings
- MedCAT (2021): F1 0.448–0.738 for UMLS extraction on open datasets vs 0.429–0.650 for earlier tools; SNOMED CT models self-supervised on about 8.8B words from three London hospital groups, fine-tuned with about 6,000 clinician annotations; cross-site/dataset/concept transfer F1 above 0.94 on the validated concepts. — [Kraljevic et al.](https://arxiv.org/abs/2010.01165) [S]
- MedCAT at one London trust: 1.07M patients, 212M documents, 157M SNOMED annotations (deployment description, not accuracy). — [PMC10168555](https://pmc.ncbi.nlm.nih.gov/articles/PMC10168555/) [S]
- On ten MIMIC-III summaries, LLaMA3-8B extraction scored F1 0.77, above cTAKES; no full ontology linking. Very small sample. — [Loyola](https://ecommons.luc.edu/cs_facpubs/428) [S]

### Inferences
- With an in-region LLM already reading every page, an LLM extraction pass with verbatim word-ID grounding, then code lookup against SNOMED descriptions, is a practical alternative to self-hosting MedCAT; its recall must be measured, not assumed.
- Entity linkers need domain supervision to perform; hospital-trained models may not transfer to GP shorthand or OCR text.

### Gaps
- No UK primary-care precision/recall for MedCAT, cTAKES, MetaMap, scispaCy or QuickUMLS; no abbreviation- or misspelling-specific figures; no LLM vs MedCAT comparison on UK notes.

## 4. LLM-generated query expansion

### Takeaway
It can help, particularly LLM keyword lists with hybrid search, but effects vary by method and dataset and can lower recall. Use it to draft concept lists offline for clinician approval.

### Cited Findings
- JAMIA 2026 evaluation of eight generative expansion methods, three LLMs, five biomedical datasets: effect varied significantly by method and evidence type, little by model; gains concentrated in article ranking with limited impact at screening; some recall figures flat or lower. — [summary](https://vivo.weill.cornell.edu/display/pubid41921511) [S]
- LLMs can generate plausible but inaccurate or fabricated biomedical terms during expansion (2025). — [arXiv 2508.11784](https://arxiv.org/abs/2508.11784) [S]
- LLM multi-query expansion lowered context recall (0.839 vs 0.887) and precision (0.671 vs 0.809) on BioASQ (2026). — [arXiv 2605.02520](https://arxiv.org/pdf/2605.02520) [R]
- TrialGPT keywords were judged better than those of four clinicians (2024). — [Jin et al.](https://arxiv.org/abs/2307.15051) [S]
- A 2025 paper questions whether HyDE/query2doc gains partly come from model memory of the benchmark (conclusion not read). — [arXiv 2504.14175](https://arxiv.org/pdf/2504.14175) [S]

### Inferences
- Expansions that only **add** candidates to the union cannot lower recall of the other routes; their risk is precision. Do not replace the original terms or fuse them away.

### Gaps
- No HyDE/query2doc recall figure on clinical notes.

## 5. Negation, uncertainty, family history, temporality

### Takeaway
Negated and absent findings are common and are evidence in a negligence review: retrieve them and label them, never drop them.

### Cited Findings
- The ConText paper (2009) cites earlier work that about half of conditions indexed in dictated reports are negated; in SemEval-2015 Task 14 more than a fifth of disorder mentions were negated. — [PMC2757457](https://pmc.ncbi.nlm.nih.gov/articles/PMC2757457) [S]
- A rule classifier built on NegEx/ConText scored negation F1 0.970 and family history 0.900 on only 189 MIMIC-IV mentions (10 family history) (2026 preprint). — [arXiv 2605.11143](https://arxiv.org/pdf/2605.11143) [S]
- Dense retrievers struggle to separate negated from affirmed statements; a strict negation filter on dense candidates hurt support recall, with BM25 the better balance (2026 preprint, biomedical QA). — [arXiv 2603.17580](https://arxiv.org/abs/2603.17580) [S]
- Cohort-retrieval work (2024) argues independent query and passage embeddings can fail for vague terms, negation and multi-part criteria. — [ACR](https://arxiv.org/pdf/2406.14780) [S]

### Inferences
- Tag each hit present / absent / uncertain / historical / family / advice-only ("return if PR bleeding") and show the tag. "No PR bleeding", a normal FBC and "safety-netted" all matter. The current no-negation word match is acceptable for recall; what is missing is the label.
- Relevance of temporality is set by the case dates: older history stays retrievable (baseline Hb, previous investigations).

### Gaps
- No verified transformer assertion F1 by class on UK primary-care text ([John Snow Labs 2025](https://arxiv.org/html/2503.17425v1) not opened).

## 6. Numeric and structured evidence

### Takeaway
No retrieval study showed embeddings reliably finding abnormal results by clinical meaning. Treat results, drugs, referrals and appointments as structured facts selected by rules.

### Cited Findings
- Implication matches were the hardest category for dense models (59.6 MRR for NV-Embed-v2; 36.3 for BM25). — [CliniQ](https://arxiv.org/html/2502.06252) [R]
- A referral pathway built on NG12 has the GP check FIT (threshold 10 µg/g), Hb, ferritin, U&E and coeliac serology. — [Thames Valley pathway](https://thamesvalleycanceralliance.nhs.uk/wp-content/uploads/2023/09/AS-FIT-and-ve-Fit-summary-with-NICE-update-Sept-2023.pdf) [R]

### Inferences
- Per topic, define "analytes of interest" (Hb, MCV, MCH, ferritin, iron studies, platelets, FIT, CRP, weight/BMI, coeliac serology, CEA). Surface **every** value of these, normal or abnormal, flagged using the reference range printed on that report (UK lab ranges and units differ: Hb g/L vs g/dL).
- Compute trends (falling Hb or weight within the normal range) deterministically.
- Route by document type too: all referral, appointment (including DNA/cancelled), endoscopy, histology and safety-netting entries in the date window are candidates regardless of wording.

### Gaps
- No measured recall for rule-based abnormal-result selection from OCR text; unit/range extraction error rates unknown.

## 7. OCR noise, handwriting, page images

### Takeaway
OCR errors degrade both lexical and dense retrieval, and page-image retrieval is not a reliable replacement; run it, if at all, as an extra route, and treat low-confidence handwriting as unsortable rather than irrelevant.

### Cited Findings
- OHRBench (ICCV 2025; 8,561 page images, 8,498 QA pairs): every tested OCR system degraded RAG; BM25 and BGE-M3 both lost performance, especially on tables and formulas. — [OHRBench](https://arxiv.org/html/2412.02592v2) [S]
- TREC-5 Confusion Track (1996): 55,600 documents, 49 known-item queries at about 5% and 20% character error; methods that modelled the original text did better than using corrupted text as is. — [NIST](https://trec.nist.gov/data/t5_confusion.html) [S]
- ColPali (2024) beat text pipelines on ViDoRe, but with a weak (Tesseract) OCR baseline. — [ColPali](https://arxiv.org/html/2407.01449v5) [S]
- A 2025 study found image-based retrieval strong on document types it was tuned on, while OCR-based retrieval generalised better to unseen documents of varying quality. — [Lost in OCR Translation](https://arxiv.org/abs/2505.05666) [S]
- On engineering documents, ColPali got 20.1% page recall@3 vs 30.7% for text embeddings (2026). — [arXiv 2602.14162](https://arxiv.org/pdf/2602.14162) [S]
- Handwriting: a 2026 preprint found a local vision-language model's median character error 4.5% on flatbed scans but 33.0% on camera images in a small real-handwriting pilot (German nursing notes). — [preprint](https://www.preprints.org/manuscript/202611.2756) [S]

### Inferences
- Add trigram/edit-distance matching for drug and symptom terms including short abbreviations via an explicit variant list (the current six-letter fuzzy floor leaves PR, IDA, Hb, FOB, CIBH, TATT, 2WW to exact match only).
- Pages with low OCR confidence or handwriting should go to a visible "could not be checked automatically" pile.
- A vision-capable LLM reading low-confidence page images is a more targeted fix than indexing every page with a visual retriever.

### Gaps
- No peer-reviewed Azure Document Intelligence accuracy on UK clinical handwriting; no measured retrieval recall vs OCR error rate on clinical text.

## 8. Unit of retrieval

### Takeaway
Retrieve small units (a dated record entry), give each its context, and display the whole page.

### Cited Findings
- Contextual retrieval (Anthropic vendor study, 2024, not clinical): top-20 retrieval failure 5.7% baseline, 3.7% with context-prefixed embeddings, 2.9% adding contextual BM25, 1.9% adding reranking. — [Anthropic](https://www.anthropic.com/engineering/contextual-retrieval) [S]
- CliniQ and DR.EHR used 100-word chunks with 10-word overlap. — [CliniQ](https://arxiv.org/html/2502.06252) [R]

### Inferences
- A page of GP computer printout mixes many dates and problems, so a page vector dilutes a single "tenesmus". Split into entries, prefix date, author role, document type and heading; let any hit entry pull in its page and linked episode.

### Gaps
- No clinical study comparing page vs passage vs entry, or parent-document retrieval, for recall.

## 9. Exhaustive scoring of every entry

### Takeaway
For thousands of entries and a handful of issues, classifying every entry with an LLM is computationally feasible and removes the top-k/threshold cut, but it is not proven to have perfect recall; keep code and word routes as a safety net.

### Cited Findings
- Retrieval (targeted chunks) roughly matched full-context input for EHR reasoning tasks with far fewer tokens (2025), which does not show recall of all relevant items. — [Myers et al.](https://arxiv.org/html/2508.14817v1) [S]
- RECTIFIER (NEJM AI 2024), retrieval plus GPT-4 eligibility screening, 1,894 patients averaging 120 notes: sensitivity 92.3%, specificity 93.9% (study staff 90.1/83.6). Patient-level eligibility, not entry recall. — [Mass General Brigham](https://www.massgeneralbrigham.org/en/about/newsroom/articles/ai-screens-heart-failure-patients-for-clinical-trial-eligibility) [S]
- LLM classify-everything screening of literature abstracts reached 91% recall (MedGemma 27B, 5,747 papers, 2025 thesis): high but not complete, and prompt-sensitive. — [thesis](https://www.cs.cit.tum.de/fileadmin/w00cfj/sebis/_my_direct_uploads/260128_Salonico_Thesis.pdf) [S]
- pgvector's default search without an index is exact, "which provides perfect recall"; HNSW/IVFFlat trade recall for speed. — [pgvector README](https://raw.githubusercontent.com/pgvector/pgvector/master/README.md) [R]

### Inferences
- Volume: 1,000–4,000 pages at an assumed 500–1,000 tokens each is about 0.5–4M input tokens for one pass; put all the case's issues in one prompt per page or small batch so cost does not multiply by issue. Price with current Bedrock rates before deciding. [assumption]
- The routes are likely to fail in different ways (not measured): LLM relevance judgement catches implication; codes/words catch what the LLM skips in long batches. Take the union.
- "Exact" vector search only means the nearest vectors are computed exactly; it says nothing about clinical recall.

### Gaps
- No study comparing exhaustive LLM scoring with top-k retrieval for entry-level recall in patient records.

## 10. Platform: Postgres/pgvector and Bedrock London

### Takeaway
Postgres can do the whole hybrid at this scale. In London in-region there is no Bedrock reranker and no Cohere Embed v4; Titan v2, Cohere Embed v3 and several Claude models are available.

### Cited Findings
- pgvector: exact by default; supports `sparsevec` (up to 16,000 non-zero; HNSW index up to 1,000), hybrid with Postgres full-text search combined by RRF or a cross-encoder, filtering and iterative index scans; HNSW limits `vector` 2,000 and `halfvec` 4,000 dimensions. — [README](https://raw.githubusercontent.com/pgvector/pgvector/master/README.md) [R; check which version the hosted database runs]
- Bedrock rerank table: Amazon Rerank 1.0 in ap-northeast-1, ca-central-1, eu-central-1, us-west-2; Cohere Rerank 3.5 in those plus us-east-1. **eu-west-2 is not listed.** — [AWS docs](https://docs.aws.amazon.com/bedrock/latest/userguide/rerank-supported.html) [R]
- Cohere Embed v4 from London: in-region **No**, EU geo profile yes (routes to other EU regions). — [model card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-cohere-embed-v4.html) [R]
- Titan Text Embeddings V2: in-region yes in eu-west-2. — [model card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-titan-text-embeddings-v2.html) [R]
- Live `ListFoundationModels` in eu-west-2 (2026-12-23, this account): on-demand (in-region) `amazon.titan-embed-text-v2:0`, `cohere.embed-english-v3`, `cohere.embed-multilingual-v3`, `amazon.titan-embed-image-v1`, and Claude Sonnet 5, Sonnet 5.5, Opus 5.5, Haiku 5.5, Sonnet 4.6, Opus 4.6. Inference-profile only (so not in-region): Sonnet 5.6, Opus 5.6, Embed v4. No rerank model listed. — AWS Bedrock API [R]

### Inferences
- A cross-encoder in-region would need self-hosting; a Claude relevance pass is the available in-region "reranker". The API host is in Amsterdam under the project's own rules, so self-hosting there would move processing outside London.
- Per-patient, per-case filtered exact scan over a few thousand vectors needs no ANN index.
- SageMaker hosting of a clinical embedder or reranker in London is a possible route; availability and licences not checked. [K]

## 11. Best-evidenced high-recall architecture (synthesis)

### Takeaway
The current design is not the best-supported approach. The evidence favours a union of independent routes over small record entries, clinical knowledge made explicit per issue, labels instead of exclusions, and a measured recall target.

### Cited Findings
- No single route is sufficient: best single retriever 51.54 Recall@100, fusion 61.92, specialised model 67.04 on CliniQ. — [CliniQ](https://arxiv.org/html/2502.06252), [DR.EHR](https://arxiv.org/pdf/2507.18583) [R]

### Inferences
Proposed design, in priority order:
1. **Unit:** dated record entry with context header; page shown whole.
2. **Per-issue concept sheet** (versioned, clinician-approved, date-aware): symptoms including lay and shorthand forms, signs, analytes, drugs, procedures, referral/appointment events, differentials; seeded from guideline text, published SNOMED code lists and LLM drafting.
3. **Candidate = union** of: (a) SNOMED code/concept match with descendants; (b) full-text plus trigram/fuzzy/abbreviation match; (c) dense search, many sub-queries per issue, per-query ranking with a generous calibrated cut; (d) structured-fact rules (every result of listed analytes, listed drugs, referrals, DNAs, endoscopy, histology); (e) **an LLM relevance classification of every remaining entry** against the issue descriptions, returning only issue ID, relevance class and a short reason label (compatible with a no-AI-prose rule).
4. **Label, don't drop:** negated, historical, family, advice-only, low OCR confidence; say which route(s) found each entry.
5. **Never claim completeness:** keep all pages reachable; state what was not reviewed.
6. **Prove it:** clinician-labelled gold bundles (include handwritten/scanned, implication-only, negated cases); report recall per route and of the union, with misses listed; set a release threshold; re-run on any model, prompt or list change. Sample the "not matched" pile and review it to estimate the miss rate on real use.

Worked example against the worry list: "tired all the time" via concept sheet and LLM; "Hb 98", "ferritin 6" via analyte rules; "tenesmus", "altered stools", "PR: mass felt" via concept sheet, codes and LLM; iron prescription via drug rule; normal FBC via "all values of listed analytes"; DNA'd colonoscopy via appointment/procedure rule.

### Gaps
- Nobody has published recall for this combination; the gain from each route must be measured on our own labelled bundles. Recent medico-legal/technology-assisted-review stopping-rule evidence was outside this note's scope.
