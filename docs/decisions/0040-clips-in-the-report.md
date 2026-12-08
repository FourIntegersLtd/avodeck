# 0040 Clips in the report

Date: 2026-11-17 · Status: built; the flag `clips` was removed on 2026-11-17 by the founder's decision and clips are always on · Decided by: foundation-owner, approved by the founder · Builds on: ADR 0003 (server side only), architecture rules 1, 2, 3, 4, 6 and 8

**Context.** An expert asked to crop part of a page while reading (the presenting complaint, the drug list), keep it, and later place it in the report. He prefers a picture of the note to a transcript of it. Nothing in the product does this today: report prose is plain text with `[[cite:n]]` markers, and the report build is text only (apart from the signature).

A clip is not a fact, so rule 2 ("every extracted value cites OCR words, only verified facts are cited in a report") does not cover it. This record says what a clip is, what stands in for provenance, and which rules still apply.

## Options considered

| Option | Why rejected (or chosen) |
|---|---|
| **A. The browser crops and uploads the image.** | Breaks rule 4 (no product logic in the browser) and lets a client send any image as "from page 12". Rejected. |
| **B. Swap the report textarea for a rich-text editor with figure nodes.** | It would rewrite dictation, citation markers, lint and opinion versions across slices E and F. Rejected. |
| **C. A clip is a marker on its own line, `[[clip:n]]`, in the existing text; the server makes the crop (chosen).** | The body stays one string. The screen shows text box, figure, text box. Sections with no clips look exactly as today. |
| **D. A masking tool for patient details.** | The source page is never altered (architecture section 10, "No redaction of source records"). "Without patient details" is achieved by where the expert draws the rectangle. Rejected. |

## The decision

1. **What a clip is.** An image of part of one page, chosen by the expert. Its provenance is the page id, the region (four fractions 0 to 1 of the page, as the reader's overlays already use) and the sha256 of the stored crop. Region, image and hash never change after saving; only the label and `removed_at` may.
2. **The server makes the crop** from the stored page and seals it once. The browser sends only the page number, the rectangle and an optional name (rule 4).
3. **The AI never sees or selects clips** (rules 1 and 7). No prompt, task or schema takes a clip, its label or its bytes. Clips are never sent to a model, with or without identifiers removed.
4. **No masking of the source page.** The stored page image is never altered.
5. **Clips belong to the case**, with `created_by` recorded, so an assistant can prepare them. **Only the named expert places them** in the report, because only the named expert writes it (rule 9). Access to a clip's image uses the case's access check like the page image does.
6. **Clipping neither needs nor records a page read.** The page picture is already viewable before it is read and no suggestion is shown (rule 3 is about suggested facts, which a clip is not). Clipping does not mark the page read. The final check warns when a placed clip comes from a page the named expert has not read.
7. **Removing a clip** sets `removed_at`, which hides it from the Clips list. Figures already placed stay until the expert takes them out of the text.
8. **Placing.** A clip is placed with a marker `[[clip:n]]` alone on its own line. `n` maps one to one onto `clip_refs[n-1]`, numbered 1 to k in the order the markers first appear, as `[[cite:n]]` does for citations. The shared contract `core/contracts/clips.py` checks this (`not_alone`, `unknown_marker`, `unused_ref`, `numbering`).
9. **Served reports (rule 8).** The ids and sha256 of every placed clip are added to the signing snapshot, so a served report's figures are locked with the rest. Changing a clip's label or removing it afterwards changes nothing in a served report.
10. **No flag.** Clips were first built behind a flag `clips`, seeded off by migration 0085. The flag was removed on 2026-11-17 by the founder's decision (migration 0086 deletes every row of it): clips are always on for everyone.
11. **Logs (rule 6).** Nothing about a clip's label or bytes is logged.

## Not decided here

The `app.clips` table, its routes and the crop (slice B), the screens and the figure in the built files (slices B, E and F) and the drag library arrive in later pull requests, each with its own tests. This pull request adds only the record, the flag and the pure marker functions.

## Residual risks (stated, not solved)

- **A clip can show patient details.** The expert chooses the rectangle; the report is theirs. The report's own check on identifiers in the text does not read pictures.
- **A clip is a picture the expert chose, not a verified fact.** It does not carry the fact checks; the "page N" reference printed under it and the unread-page warning are the protections.
