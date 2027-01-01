# The old pipeline and v4 on the same pages, 1 January 2027

**Result: keep v4 switched off.** v4 found slightly more of the expected facts and should cost well under half as much, but it stores far too many wrong, empty or repeated facts. Neither pipeline meets the accuracy gates.

One approved paid run with live models on 150 synthetic pages (the same pages for both), through the direct Anthropic API. No real patient data was used.

## What happened

| | Old | v4 |
|---|---|---|
| Pages finished | 150 of 150 | 107 (34 unfinished; the other 9 are copies it skips by design) |
| Charged to the run's ledger | £5.96 | £5.88, of which £4.04 was 20 calls that never answered |

v4 stopped at its £6 limit. All 20 calls open at the time went silent together and timed out after 300 seconds, which points to a dropped connection, not to a fault in v4. The ledger charges such a call its worst case, so the real bill is probably lower.

## Accuracy on the 107 pages both finished (409 expected facts)

| | Old | v4 | Gate |
|---|---|---|---|
| Expected facts found (recall) | 195, 47.7% | 218, 53.3% | 90% |
| Stored facts that match the key (precision) | 195 of 240, 81.3% | 218 of 523, 41.7% | 95% |
| Fields attached to the right fact | 98.3% | 94.6% | 97% |
| Page type right | 67.3% | 71.0% | 98% |
| Quotes found on the page (provenance) | 100% | 100% | 100% |

Resampling the pages puts v4's recall 0.6 to 9.9 points above the old pipeline's, and its precision 32 to 47 points below.

Recall by kind, old then v4: results 92% and 89%, prescriptions 59% and 65%, consultations 27% and 59%, examinations 8% and 18%, letters 0% and 8%. The letter figures come from few facts.

On all 150 pages the old pipeline found 47.9% with 72.4% precision.

## Cost

The old pipeline cost £39.70 per 1,000 pages. v4's answered calls cost £1.84. Adding the 20 lost calls at the average price of answered ones gives about £2.25, or **about £15 per 1,000 pages. This is an estimate**: the unfinished pages might have needed more calls.

## v4's extra facts

41.7% is harsher than the truth, because the key still lacks some facts. Claude read a random 60 of the unmatched v4 facts. No clinician has checked this reading, and its shares are rough:

- about 40% were noise, mostly a bare date or a heading stored as a fact;
- about a quarter repeated or reworded a fact already counted;
- about a third were real facts that the key does not list, mostly in hospital letters and ward notes.

Even if every one of that third counted as right, v4 would reach roughly 60%, still far below the gate. Dropping facts that are only a date (46 of 523) lifts it only to 45.5% and loses one match.

## Limits of this comparison

- v4's unfinished pages are the ones that needed the stronger model, so the 107 pages are probably easier than average.
- The sample's pages were not consecutive, which may hurt the old pipeline, as it reads three pages at a time.
- A GP has not yet reviewed the answer key.
- One run each. Model answers vary between runs.

## Next, all free on the saved answers

1. Stop v4 storing dates and headings as facts, and merge its repeats.
2. Add the missing hospital-letter and ward-note facts to the key, then have a GP review it.
3. Find why both pipelines miss most examination findings.

Only then is another paid run worth asking for.
