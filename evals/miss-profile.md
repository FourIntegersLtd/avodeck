# Miss profile

**Read this first.** The recorded answers are written by `evals/generator/recordings.py` from the expected facts; no model wrote them. Causes and signals here show how those recordings meet our pipeline and the score, not what a live model misses: what the recordings cannot show is marked *not measurable on recordings*, not entered as zero. Run 1's misses must be profiled again before run 3.

**Measured against the earlier answer key** (4,272 facts). The key now holds 5,893, and recorded recall on all 900 pages is 94%. The figures below have not been measured again.

## Total

- Pages processed: 900
- Expected facts: 4272; found by the score: 3499; missed: 773 (18.1%).

## Causes

| Cause | Misses | Share | Fact-like token on page | Cluster-sibling page |
|---|---:|---:|---:|---:|
| absent from the recording | 63 | 8.2% | 7 | 33 |
| rejected by provenance | 3 | 0.4% | 3 | 3 |
| dropped as struck | 14 | 1.8% | 6 | 2 |
| replaced by a later answer | 0 | 0.0% | 0 | 0 |
| lost in the coverage retry | 0 | 0.0% | 0 | 0 |
| page skipped as a copy | 1 | 0.1% | 0 | 1 |
| merged with another fact as a duplicate | 692 | 89.5% | 571 | 660 |
| found but not matched by the score | 0 | 0.0% | 0 | 0 |
| other | 0 | 0.0% | 0 | 0 |
| **All** | **773** | | 587 | 699 |

764 of the 773 misses come from how the recordings are written, not from a measured loss: 692 merged as duplicate (the recording cites the wrong printing for a repeat), 63 absent from the recording, and 9 of 14 dropped as struck where a printing that is not crossed out exists.

Not measurable on recordings (not zero):

- the model never named the fact (live): *not measurable on recordings* (the recordings are written from the expected facts)
- truncated output: *not measurable on recordings* (a recording is never cut off)
- schema violation and provider error: *not measurable on recordings* (a recording always answers)

A fact-like token is a figure, or a pack vocabulary word, in the words that hold the expected fact. A cluster sibling is a page whose words (leaving out figures) overlap 80% or more with another page of a similar length; 676 pages are in such a cluster.

## Causes by fact kind

| Cause | consultation | examination | home_visit | letter | missed_appointment | phone_consultation | prescription | referral | result | safety_netting | task |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| absent from the recording | 33 | 16 | 0 | 3 | 0 | 0 | 0 | 11 | 0 | 0 | 0 |
| rejected by provenance | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 3 | 0 | 0 |
| dropped as struck | 14 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| replaced by a later answer | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| lost in the coverage retry | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| page skipped as a copy | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 |
| merged with another fact as a duplicate | 6 | 4 | 0 | 0 | 0 | 1 | 546 | 0 | 0 | 0 | 135 |
| found but not matched by the score | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| other | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

## Signals

Each cell: misses where the signal fires / quiet / not computable.

### By cause

| Signal | absent from the recording | rejected by provenance | dropped as struck | replaced by a later answer | lost in the coverage retry | page skipped as a copy | merged with another fact as a duplicate | found but not matched by the score | other |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| provenance rejection above the share limit | 0 / 63 / 0 | 1 / 2 / 0 | 0 / 14 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 1 / 0 | 0 / 692 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| coverage below the floor (no facts or low coverage stored) | not measurable | not measurable | not measurable | not measurable | not measurable | not measurable | not measurable | not measurable | not measurable |
| a refusal on a region that holds the fact | 0 / 63 / 0 | 3 / 0 / 0 | 0 / 14 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 1 / 0 | 0 / 692 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| the expected words cited by nothing | 8 / 55 / 0 | 3 / 0 / 0 | 9 / 5 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 1 / 0 | 690 / 2 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| the words cited by the wrong fact or field | 0 / 63 / 0 | 0 / 3 / 0 | 0 / 14 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 1 / 0 | 0 / 692 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| a filled result or medication row with no fact | 0 / 63 / 0 | 3 / 0 / 0 | 0 / 14 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 1 / 0 | 546 / 146 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| a narrative-class candidate | 0 / 0 / 63 | 0 / 0 / 3 | 0 / 0 / 14 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 1 | 0 / 0 / 692 | 0 / 0 / 0 | 0 / 0 / 0 |
| a high-stakes kind visible in the page words | 0 / 0 / 63 | 0 / 0 / 3 | 0 / 0 / 14 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 1 | 0 / 0 / 692 | 0 / 0 / 0 | 0 / 0 / 0 |
| handwriting or low OCR confidence | 46 / 17 / 0 | 0 / 3 / 0 | 14 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 1 / 0 | 5 / 687 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |

### By fact kind

| Signal | consultation | examination | home_visit | letter | missed_appointment | phone_consultation | prescription | referral | result | safety_netting | task |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| provenance rejection above the share limit | 0 / 53 / 0 | 0 / 20 / 0 | 0 / 0 / 0 | 0 / 3 / 0 | 0 / 0 / 0 | 0 / 1 / 0 | 0 / 546 / 0 | 0 / 12 / 0 | 1 / 2 / 0 | 0 / 0 / 0 | 0 / 135 / 0 |
| coverage below the floor (no facts or low coverage stored) | not measurable | not measurable | not measurable | not measurable | not measurable | not measurable | not measurable | not measurable | not measurable | not measurable | not measurable |
| a refusal on a region that holds the fact | 0 / 53 / 0 | 0 / 20 / 0 | 0 / 0 / 0 | 0 / 3 / 0 | 0 / 0 / 0 | 0 / 1 / 0 | 0 / 546 / 0 | 0 / 12 / 0 | 3 / 0 / 0 | 0 / 0 / 0 | 0 / 135 / 0 |
| the expected words cited by nothing | 21 / 32 / 0 | 4 / 16 / 0 | 0 / 0 / 0 | 0 / 3 / 0 | 0 / 0 / 0 | 1 / 0 / 0 | 546 / 0 / 0 | 0 / 12 / 0 | 3 / 0 / 0 | 0 / 0 / 0 | 135 / 0 / 0 |
| the words cited by the wrong fact or field | 0 / 53 / 0 | 0 / 20 / 0 | 0 / 0 / 0 | 0 / 3 / 0 | 0 / 0 / 0 | 0 / 1 / 0 | 0 / 546 / 0 | 0 / 12 / 0 | 0 / 3 / 0 | 0 / 0 / 0 | 0 / 135 / 0 |
| a filled result or medication row with no fact | 0 / 53 / 0 | 0 / 20 / 0 | 0 / 0 / 0 | 0 / 3 / 0 | 0 / 0 / 0 | 0 / 1 / 0 | 546 / 0 / 0 | 0 / 12 / 0 | 3 / 0 / 0 | 0 / 0 / 0 | 0 / 135 / 0 |
| a narrative-class candidate | 0 / 0 / 53 | 0 / 0 / 20 | 0 / 0 / 0 | 0 / 0 / 3 | 0 / 0 / 0 | 0 / 0 / 1 | 0 / 0 / 546 | 0 / 0 / 12 | 0 / 0 / 3 | 0 / 0 / 0 | 0 / 0 / 135 |
| a high-stakes kind visible in the page words | 0 / 0 / 53 | 0 / 0 / 20 | 0 / 0 / 0 | 0 / 0 / 3 | 0 / 0 / 0 | 0 / 0 / 1 | 0 / 0 / 546 | 0 / 0 / 12 | 0 / 0 / 3 | 0 / 0 / 0 | 0 / 0 / 135 |
| handwriting or low OCR confidence | 52 / 1 / 0 | 13 / 7 / 0 | 0 / 0 / 0 | 0 / 3 / 0 | 0 / 0 / 0 | 0 / 1 / 0 | 0 / 546 / 0 | 0 / 12 / 0 | 0 / 3 / 0 | 0 / 0 / 0 | 0 / 135 / 0 |

Not computable, because the packs hold no data for them yet (package P1e adds it): a narrative-class candidate, a high-stakes kind visible in the page words. They count as not firing in the figure below, so it is a lower bound.

*Not measurable on recordings*: coverage below the floor (no facts or low coverage stored) (the recorded entries span only each fact's own words, so coverage is low by construction; it is stored on 847 of 900 pages). It is left out of the figures below.

## Router observability

**This is not a pass of the gate.** Several signals ask about the words that hold the expected fact, and only the evaluator knows which words those are: a router sees a whole page. Read each count beside the share of pages the signal would send up (the table after this). A signal about uncited words fires on a merged miss only because the recording cites one printing for every repeat.

Router observability: 712 of 712 misses fire at least one signal (100.0%), and without the merged misses 20 of 20 (100.0%). Both leave out the misses whose words were not found on the page (61). With those: 755 of 773 (97.7%). Without the merged misses and with those not found: 63 of 81 (77.8%). The figure without the merged misses rests on 20 of those 81.

| Signal | Pages it would send up | Share of pages |
|---|---:|---:|
| provenance rejection above the share limit | 2 | 0.2% |
| a refusal on a region that holds the fact | 4 | 0.4% |
| the expected words cited by nothing | 900 | 100.0% |
| the words cited by the wrong fact or field | not visible to a router | n/a |
| a filled result or medication row with no fact | not measured: the run file holds no row layout | n/a |
| a narrative-class candidate | not computable (no pack data) | n/a |
| a high-stakes kind visible in the page words | not computable (no pack data) | n/a |
| handwriting or low OCR confidence | 81 | 9.0% |

Pages marked handwriting or unreadable by the run: 81 of 900.

| Fact kind | Counted | Fired | Share | Without merged | Fired | Share | With not found | Fired | Share |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| consultation | 23 | 23 | 100.0% | 17 | 17 | 100.0% | 53 | 53 | 100.0% |
| examination | 4 | 4 | 100.0% | 0 | 0 | n/a | 20 | 17 | 85.0% |
| home_visit | 0 | 0 | n/a | 0 | 0 | n/a | 0 | 0 | n/a |
| letter | 0 | 0 | n/a | 0 | 0 | n/a | 3 | 0 | 0.0% |
| missed_appointment | 0 | 0 | n/a | 0 | 0 | n/a | 0 | 0 | n/a |
| phone_consultation | 1 | 1 | 100.0% | 0 | 0 | n/a | 1 | 1 | 100.0% |
| prescription | 546 | 546 | 100.0% | 0 | 0 | n/a | 546 | 546 | 100.0% |
| referral | 0 | 0 | n/a | 0 | 0 | n/a | 12 | 0 | 0.0% |
| result | 3 | 3 | 100.0% | 3 | 3 | 100.0% | 3 | 3 | 100.0% |
| safety_netting | 0 | 0 | n/a | 0 | 0 | n/a | 0 | 0 | n/a |
| task | 135 | 135 | 100.0% | 0 | 0 | n/a | 135 | 135 | 100.0% |

## Expected facts not found as one run of words

61 expected facts, 43 of them on pages with handwriting or that could not be read. This does not show the expected file is wrong.

- Every word of the value or quote is on the page, but not as one unbroken run: 28.
- Not all the words are on the page: 28.
- The only words holding it are crossed out, and crossed-out text must never become a fact: 5.
- Pages: 37, 40, 44, 107, 407, 409, 420, 422, 430, 437, 441, 448, 463, 464, 489, 490, 492, 494, 495, 510, 511, 515, 532, 536, 540, 541, 542, 547, 548, 593, 594, 595, 596, 598, 600, 602, 603, 607, 608, 610, 611, 612, 614, 615, 619, 623, 626, 645, 646, 647

## Lane 0 share

Pages safe to skip: at most 3 of 900 (0.3%): lane 0 pages with no expected fact.

Rule: a page is lane 0 when it has no word with a letter or figure (blank), or fewer than 40 such words once crossed-out words are left out (short: cover, separator and stamp pages), the line under which `coverage.reason_for` never speaks. Word counts are the recorded OCR's.

- Blank: 0; short: 50; lane 0: 50 of 900 pages (5.6%).
- Of those, 47 pages hold expected facts, which lane 0 must not drop.

## The five largest causes and where they arise

- merged with another fact as a duplicate: 692 misses; `api/app/features/pipeline/repo.py:814`
- absent from the recording: 63 misses; `evals/generator/recordings.py:141`
- dropped as struck: 14 misses; `api/app/features/pipeline/extract.py:276`
- rejected by provenance: 3 misses; `api/app/features/pipeline/extract.py:277`
- page skipped as a copy: 1 misses; `api/app/features/pipeline/service.py:1670`

## Notes

- 850 of 900 pages were asked twice; on 849 of them the second answer listed the same facts as the first.
- 857 facts in the standing answers repeat another's kind, value and cited words; storing keeps one of each (`repo.fact_key`, `repo._each_once`). The recordings cite the first run of words holding a value for every repeat of it, so these come from how they are written; what a live model cites for each repeat is not measured here.

## Reproduce

```
make eval-data
git status --short    # must show nothing
cd api
poetry run python -m app.evals.recorded_run --out <a path outside the repo>/run.json   # needs the three TEST_DATABASE_* scratch database URLs, see scripts/local_api_env.sh
poetry run python -m app.evals.miss_profile --run <a path outside the repo>/run.json
```
