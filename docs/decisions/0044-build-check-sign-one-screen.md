# 0044 Build, check and sign on one screen

Date: 2026-12-22 · Status: approved, not yet built · Decided by: foundation-owner, approved by the founder · Builds on: state-machines "Report version", architecture rules 8 and 10

Supersedes the separate canvas boards `S17-FinalCheck` and `S18-SignSend`.

**Context.** Finishing a report takes three screens and the expert loses their place between them.

## Options considered

| Option | Why rejected (or chosen) |
|---|---|
| Keep three screens, add links | Still three places to look |
| One screen: build, what still needs doing, sign (chosen) | One main action at each moment |

## The decision

1. One screen shows the draft, the final check results and signing, in that order, with one main button.
2. No server rule changes: signing still needs a passing check of the current draft and step-up.
3. The old addresses still work and open this screen.

## Not decided here

Time and invoice (`S18b`) stays separate.

## Residual risks (stated, not solved)

A long check list pushes signing off screen; failures link to where they are fixed.
