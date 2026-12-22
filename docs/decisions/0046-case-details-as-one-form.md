# 0046 Case details are one form

Date: 2026-12-22 · Status: approved, not yet built · Decided by: foundation-owner, approved by the founder · Builds on: architecture rule 11

Supersedes the step-by-step details part of canvas board `S04-NewCase`.

**Context.** Case details are spread over several small saves, and a refused value gives only "something went wrong".

## Options considered

| Option | Why rejected (or chosen) |
|---|---|
| Keep separate parts, each with its own save | The expert cannot tell what is saved |
| One form, one save, messages beside each field (chosen) | One main action; errors are where they are fixed |

## The decision

1. One form with one save button. Labels, choices and order come from the case's packs.
2. A refused save names each field (422 `invalid` with its fields) and shows one line beside the button.
3. Nothing typed is lost when a save is refused.

## Not decided here

Which fields the packs require.

## Residual risks (stated, not solved)

A long form on a small screen needs scrolling.
