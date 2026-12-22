# 0042 Undoing a check

Date: 2026-12-22 · Status: approved, not yet built · Decided by: foundation-owner, approved by the founder · Builds on: ADR 0013, state-machines "Fact", architecture rules 2, 8 and 9

Changes canvas board `S09-Reader`, which has no undo.

**Context.** A wrong press on "Correct" can only be turned into "Not right" or an edit (U-068). Neither says "I have not checked this yet".

## Options considered

| Option | Why rejected (or chosen) |
|---|---|
| Keep only "Not right" and edit | Records a judgement the expert did not make |
| Allow undo at any time | A cited fact would silently stop being checked |
| Allow undo until the fact is relied on (chosen) | Nothing written can come to rest on an unchecked fact |

## The decision

1. `verified` can go back to `suggested`. An `edited` or `rejected` fact is changed with the existing actions.
2. Named expert only (action `fact.verify`; still named expert only if a pack widens checking duties).
3. Refused once the fact is cited in an opinion or report, or is a point.
4. The history is kept: a `fact_verifications` row and an audit row record the undo.
5. The database guard on facts must allow this move, and repeat the refusal.

## Not decided here

Undoing an edit.

## Residual risks (stated, not solved)

Undo removes the check, not the fact that the value was seen as checked in between.
