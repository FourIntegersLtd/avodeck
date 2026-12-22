# 0045 The report is typed into the paper

Date: 2026-12-22 · Status: approved, not yet built · Decided by: foundation-owner, approved by the founder · Builds on: ADR 0040, architecture rules 1, 2 and 8

Supersedes the form layout of canvas board `S16-Report`.

**Context.** The expert fills boxes and cannot see the document they are writing until it is built.

## Options considered

| Option | Why rejected (or chosen) |
|---|---|
| Form with a preview beside it | Two things to keep in step, and no room at large type |
| Type into the page as it will read (chosen) | What is typed is what is served |

## The decision

1. The report is shown as a page; the expert types in place into the parts that are theirs.
2. Parts made from checked facts, pack wording and declarations are shown in place and cannot be typed over.
3. The stored sections and the server-side build do not change; a served version stays locked.

## Not decided here

Exact page breaks on screen: the built file is the authority.

## Residual risks (stated, not solved)

The screen and the built file can differ in layout.
