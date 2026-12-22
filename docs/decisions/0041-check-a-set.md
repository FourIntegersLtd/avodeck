# 0041 Checking a set of results at once

Date: 2026-12-22 · Status: approved, not yet built · Decided by: foundation-owner, approved by the founder · Builds on: ADR 0034, 0039, architecture rules 2, 3 and 9

Changes canvas board `S09-Reader`, which offers only one check at a time.

**Context.** A page of blood results can carry twenty values. Checking them one by one is slow, and the audit (U-068) found no way to check a set.

## Options considered

| Option | Why rejected (or chosen) |
|---|---|
| Keep one at a time | Twenty presses for one page of results |
| Check everything on the page, or across pages | The expert cannot be said to have looked at each value |
| One press for one set of results on one page, naming each fact (chosen) | The expert sees every value in the set beside the page |

## The decision

1. The button reads "These are all right" and covers one set of results on one page.
2. It works only after the page is marked as read (rule 3: 423 `blind_read` otherwise).
3. The browser sends explicit fact ids. The server refuses the whole request if any id is not a suggested fact of that page; it never expands a set itself.
4. Each fact gets its own `fact_verifications` row and audit row, as if checked one by one (rule 2 still runs on each).
5. Action `fact.verify`, named expert.

## Not decided here

Checking a set of anything other than results.

## Residual risks (stated, not solved)

An expert may press it without comparing every value with the page.
