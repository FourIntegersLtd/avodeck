# Miss profile

**Read this first.** The recorded answers are written by `evals/generator/recordings.py` from the expected facts; no model wrote them. This set measures losses in our own pipeline and in how the score matches facts. It cannot show what a live model misses, and any cause the recordings cannot show is marked *not measurable on recordings*, and are not entered as zero. Run 1's misses must be profiled again before run 3.

## Total

- Pages processed: 900
- Expected facts: 4272; found by the score: 3499; missed: 773 (18.1%). The earlier figure was 3,499 found and 773 missed; this is measured again, not tuned to it.

## Causes

| Cause | Misses | Share | Fact-like token on page | Cluster-sibling page |
|---|---:|---:|---:|---:|
| absent from the recording | 64 | 8.3% | 8 | 34 |
| rejected by provenance | 2 | 0.3% | 2 | 2 |
| dropped as struck | 14 | 1.8% | 6 | 2 |
| replaced by a later answer | 0 | 0.0% | 0 | 0 |
| lost in the coverage retry | 0 | 0.0% | 0 | 0 |
| page skipped as a copy | 1 | 0.1% | 0 | 1 |
| merged with another fact as a duplicate | 692 | 89.5% | 551 | 660 |
| found but not matched by the score | 0 | 0.0% | 0 | 0 |
| other | 0 | 0.0% | 0 | 0 |
| **All** | **773** | | 567 | 699 |

Not measurable on recordings (not zero):

- the model never named the fact (live): *not measurable on recordings* (the recordings are written from the expected facts)
- truncated output: *not measurable on recordings* (a recording is never cut off)
- schema violation and provider error: *not measurable on recordings* (a recording always answers)

A fact-like token is a figure, or a pack vocabulary word, in the words that hold the expected fact. A cluster sibling is a page whose words (leaving out figures) overlap 80% or more with another page of a similar length; 676 pages are in such a cluster.

## Causes by fact kind

| Cause | consultation | examination | home_visit | letter | missed_appointment | phone_consultation | prescription | referral | result | safety_netting | task |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| absent from the recording | 33 | 16 | 0 | 3 | 0 | 0 | 0 | 11 | 1 | 0 | 0 |
| rejected by provenance | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 2 | 0 | 0 |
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
| provenance rejection above the share limit | 1 / 63 / 0 | 0 / 2 / 0 | 0 / 14 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 1 / 0 | 0 / 692 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| coverage below the floor (no facts or low coverage stored) | 60 / 4 / 0 | 0 / 2 / 0 | 14 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 1 / 0 / 0 | 692 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| a refusal on a region that holds the fact | 1 / 63 / 0 | 2 / 0 / 0 | 0 / 14 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 1 / 0 | 0 / 692 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| the expected words cited by nothing | 9 / 55 / 0 | 2 / 0 / 0 | 9 / 5 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 1 / 0 | 0 / 692 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| the words cited by the wrong fact or field | 0 / 64 / 0 | 0 / 2 / 0 | 0 / 14 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 1 / 0 | 2 / 690 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| a filled result or medication row with no fact | 1 / 63 / 0 | 2 / 0 / 0 | 0 / 14 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 1 / 0 | 0 / 692 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| a narrative-class candidate | 0 / 0 / 64 | 0 / 0 / 2 | 0 / 0 / 14 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 1 | 0 / 0 / 692 | 0 / 0 / 0 | 0 / 0 / 0 |
| a high-stakes kind visible in the page words | 0 / 0 / 64 | 0 / 0 / 2 | 0 / 0 / 14 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 1 | 0 / 0 / 692 | 0 / 0 / 0 | 0 / 0 / 0 |
| handwriting or low OCR confidence | 46 / 18 / 0 | 0 / 2 / 0 | 14 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 1 / 0 | 5 / 687 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |

### By fact kind

| Signal | consultation | examination | home_visit | letter | missed_appointment | phone_consultation | prescription | referral | result | safety_netting | task |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| provenance rejection above the share limit | 0 / 53 / 0 | 0 / 20 / 0 | 0 / 0 / 0 | 0 / 3 / 0 | 0 / 0 / 0 | 0 / 1 / 0 | 0 / 546 / 0 | 0 / 12 / 0 | 1 / 2 / 0 | 0 / 0 / 0 | 0 / 135 / 0 |
| coverage below the floor (no facts or low coverage stored) | 53 / 0 / 0 | 17 / 3 / 0 | 0 / 0 / 0 | 3 / 0 / 0 | 0 / 0 / 0 | 1 / 0 / 0 | 546 / 0 / 0 | 12 / 0 / 0 | 0 / 3 / 0 | 0 / 0 / 0 | 135 / 0 / 0 |
| a refusal on a region that holds the fact | 0 / 53 / 0 | 0 / 20 / 0 | 0 / 0 / 0 | 0 / 3 / 0 | 0 / 0 / 0 | 0 / 1 / 0 | 0 / 546 / 0 | 0 / 12 / 0 | 3 / 0 / 0 | 0 / 0 / 0 | 0 / 135 / 0 |
| the expected words cited by nothing | 17 / 36 / 0 | 0 / 20 / 0 | 0 / 0 / 0 | 0 / 3 / 0 | 0 / 0 / 0 | 0 / 1 / 0 | 0 / 546 / 0 | 0 / 12 / 0 | 3 / 0 / 0 | 0 / 0 / 0 | 0 / 135 / 0 |
| the words cited by the wrong fact or field | 0 / 53 / 0 | 0 / 20 / 0 | 0 / 0 / 0 | 0 / 3 / 0 | 0 / 0 / 0 | 0 / 1 / 0 | 0 / 546 / 0 | 0 / 12 / 0 | 0 / 3 / 0 | 0 / 0 / 0 | 2 / 133 / 0 |
| a filled result or medication row with no fact | 0 / 53 / 0 | 0 / 20 / 0 | 0 / 0 / 0 | 0 / 3 / 0 | 0 / 0 / 0 | 0 / 1 / 0 | 0 / 546 / 0 | 0 / 12 / 0 | 3 / 0 / 0 | 0 / 0 / 0 | 0 / 135 / 0 |
| a narrative-class candidate | 0 / 0 / 53 | 0 / 0 / 20 | 0 / 0 / 0 | 0 / 0 / 3 | 0 / 0 / 0 | 0 / 0 / 1 | 0 / 0 / 546 | 0 / 0 / 12 | 0 / 0 / 3 | 0 / 0 / 0 | 0 / 0 / 135 |
| a high-stakes kind visible in the page words | 0 / 0 / 53 | 0 / 0 / 20 | 0 / 0 / 0 | 0 / 0 / 3 | 0 / 0 / 0 | 0 / 0 / 1 | 0 / 0 / 546 | 0 / 0 / 12 | 0 / 0 / 3 | 0 / 0 / 0 | 0 / 0 / 135 |
| handwriting or low OCR confidence | 52 / 1 / 0 | 13 / 7 / 0 | 0 / 0 / 0 | 0 / 3 / 0 | 0 / 0 / 0 | 0 / 1 / 0 | 0 / 546 / 0 | 0 / 12 / 0 | 0 / 3 / 0 | 0 / 0 / 0 | 0 / 135 / 0 |

Not computable, because the packs hold no data for them yet (package P1e adds it): a narrative-class candidate, a high-stakes kind visible in the page words. They count as not firing in the figure below, so it is a lower bound.

## Router observability

Router observability: 712 of 712 misses fire at least one signal (100.0%). All misses 773, less 61 annotation errors.

How much weight that carries depends on how often each signal fires on any page. The coverage reason is stored on 847 of 900 pages, (why it is so common was not investigated here), so that signal is near-universal and proves little. Without it: 27 of 712 (3.8%). Pages marked handwriting or unreadable by the run: 81.

| Fact kind | Counted | Fired | Share | Fired without the coverage signal |
|---|---:|---:|---:|---:|
| consultation | 23 | 23 | 100.0% | 22 |
| examination | 4 | 4 | 100.0% | 0 |
| phone_consultation | 1 | 1 | 100.0% | 0 |
| prescription | 546 | 546 | 100.0% | 0 |
| result | 3 | 3 | 100.0% | 3 |
| task | 135 | 135 | 100.0% | 2 |

Counted as an annotation error (expected facts that nothing could find):
- `not_on_page`: neither the value nor the quote is in the page's words, so no lane could cite it: 56 expected facts.
- `only_struck_words`: the only words holding it are crossed out on the page, and crossed-out text must never become a fact: 5 expected facts.
- Pages: 37, 40, 44, 107, 407, 409, 420, 422, 430, 437, 441, 448, 463, 464, 489, 490, 492, 494, 495, 510, 511, 515, 532, 536, 540, 541, 542, 547, 548, 593, 594, 595, 596, 598, 600, 602, 603, 607, 608, 610, 611, 612, 614, 615, 619, 623, 626, 645, 646, 647

## Lane 0 share

Rule: a page is lane 0 when it has no word with a letter or figure (blank), or fewer than 40 such words once crossed-out words are left out (short: cover, separator and stamp pages), the line under which `coverage.reason_for` never speaks. Word counts are the recorded OCR's.

- Blank: 0; short: 50; lane 0: 50 of 900 pages (5.6%).
- Of those, 47 pages hold expected facts, which lane 0 must not drop.

## The five largest causes and where they arise

- merged with another fact as a duplicate: 692 misses; `api/app/features/pipeline/repo.py:814`
- absent from the recording: 64 misses; `evals/generator/recordings.py:141`
- dropped as struck: 14 misses; `api/app/features/pipeline/extract.py:276`
- rejected by provenance: 2 misses; `api/app/features/pipeline/extract.py:277`
- page skipped as a copy: 1 misses; `api/app/features/pipeline/service.py:1670`

## Notes

- 850 of 900 pages were asked twice (the coverage retry); on 849 of them the second answer was the same as the first, so the retry changed nothing on the recordings.
- 200 groups of facts that the answer that stood lists more than once cite exactly the same words. Storing keeps one of each (`repo.fact_key`, `repo._each_once`). The recordings cite the first run of words holding a value for every repeat of it, so a live model that cites each occurrence's own words would not lose them this way: the merged-as-duplicate count is an effect of how the recordings are written.

## Reproduce

```
make eval-data
git status --short    # must show nothing
cd api
poetry run python -m app.evals.recorded_run --out <a path outside the repo>/run.json   # needs the three TEST_DATABASE_* scratch database URLs, see scripts/local_api_env.sh
poetry run python -m app.evals.miss_profile --run <a path outside the repo>/run.json
```
