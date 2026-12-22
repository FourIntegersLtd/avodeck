# 0043 A new case asks only for files and a short name

Date: 2026-12-22 · Status: approved, not yet built · Decided by: foundation-owner, approved by the founder · Builds on: architecture rules 2 and 11

Supersedes the first screen of canvas board `S04-NewCase`.

**Context.** The new-case form asks for details that are in the letter of instruction, before the expert has read it.

## Options considered

| Option | Why rejected (or chosen) |
|---|---|
| Keep the full form | The expert types what the papers already say |
| Ask only for the files and a short name (chosen) | The rest is suggested from the papers and confirmed later |

## The decision

1. The screen asks for the files and a short name.
2. Everything else is filled in on the case details screen (0046), from suggestions the expert accepts or types.
3. The short name is private: it is never sent to anyone and never shown as the patient's name.
4. Whatever a later step needs (packs, conflicts) is asked for, or defaulted and shown, before that step.

## Not decided here

The order of the case details sections.

## Residual risks (stated, not solved)

A conflict is found after the files are uploaded, not before.
