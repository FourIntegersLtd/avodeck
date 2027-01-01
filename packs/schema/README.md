# Pack schemas

JSON Schema for every pack file: `<layer>.<file>.schema.json` (e.g. `jurisdiction.pack.schema.json`), or `<file>.schema.json`
when several layers share the file (`vocabulary`, `final_checks`, `declarations`, `facts`, `sources`, `lanes`, `checks`). For a
`.md` file the schema covers its front matter. Which files each layer may hold is listed in `api/app/core/packs.py`.
Check them with `make -C api packs`. CI validates every pack (including `_fixtures/`) against them, and the loader refuses to start with an invalid pack.

Required keys per layer are listed in `docs/architecture.md` 3.7. Pack lint rules (also CI):
- jurisdiction files contain no specialty words; specialty files contain no country words (word lists in `lint_words.yaml`);
- every `{placeholder}` resolves after merging;
- every registry key has an i18n label in `web/src/foundation/i18n/`;
- `version` is bumped when any file in the pack changes.

## `ai_screening` (optional)

In a case-type `pack.yaml`; an overlay `pack.yaml` may carry it too, and each key it states replaces the case type's.
A case type that `extends:` another keeps the other's keys in the same way.

- `requires_read`: the screening grades whose pages must be read before sign-off, a non-empty list of unique values from
  `none`, `may`, `clear`, `cannot_assess`. Default `[clear]`.
- `clear_share_warning`: a number from 0 to 1. The share of entries graded `clear` above which the expert is warned. Left
  out means no warning. The launch packs do not set it.

A pack without the block gets the defaults. A block that is wrong stops the load with the file and key.
