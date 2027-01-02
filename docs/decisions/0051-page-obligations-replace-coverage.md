# 0051 The list of pages owed replaces the old coverage check

Date: 2027-01-01 · Status: accepted · Decided by: the founder · Builds on: ADR 0034 (blind read), ADR 0039 (reading the records that matter), ADR 0048 (focused review), rules 2, 3 and 8 · Plan: `docs/plans/focus-obligations-build.md` · Runbook: `docs/runbooks/focus-obligations-go-live.md`

## Problem

With focused review on, the final check worked out from the piles, each time it ran, whether the expert had read enough. A later change to a pile, a copy or a page's text could quietly change the answer, and nothing recorded which reading a page was owed.

## Decision

- The pages the named expert must read are stored as obligations. They are added when a page is owed and settled by a read of that version of the page. They are never deleted.
- The final check `obligations_read` decides for every case. The old check `core_read_in_full` and the `FOCUS_OBLIGATIONS` setting are removed.
- With focused review off, `all_pages_read` still asks for every page. That has not changed.
- With focused review on, a case whose list is not finished cannot be signed. The expert is told to wait, or where to put it right.

## Merged before a live sign-off

The runbook asked for one report to be checked and signed on the live site before the old check was removed. The founder chose to merge without it on 2027-01-01. What we had instead:

- CI on the merged commit, and two reviews.
- A rehearsal on a scratch database, under both packs: an unread page blocked the check and signing, reading it let the check pass, and signing locked the report. It called the routes, not the screens.

Not tested: the screens, and signing with the live settings and data. That check is still owed.

The runbook also asked for no case to be waiting. Two live cases were, each on a `process_bundle` job paused before this release. They were left alone, because going on with them costs money. If either has focused review on, it cannot be signed until it is finished.

## Consequences

- The way back is to revert the merge of PR #526 (`9131d1e6c`). There is no setting to turn off.
- Two low risks are left: staff can switch a case's focused review without the lock signing takes; and a copy that was undone, had its picture replaced, and was confirmed again as a copy of the same page is settled by the earlier read.
