"""Slice C's AI tasks (architecture 6.3): T-06 questions and assumptions, T-04 prefill suggestions, T-02
template heading sections.

Prompts are neutral templates in `prompts/*.md` (first line `version: ...`); the pack's prompt context
and the output schemas (built from the pack's registries) carry everything country- or specialty-
specific (rule 11). The schemas hold copied words, word ids, pack keys and a short `reason` label
only (rule 1).
"""

from __future__ import annotations

from functools import cache
from pathlib import Path
from typing import Any

from app.core.ai.kit import AiTask
from app.core.packs import MergedPack

PROMPTS = Path(__file__).resolve().parent / "prompts"
REASON = {"type": "string", "maxLength": 80}
WORD_IDS = {"type": "array", "minItems": 1, "maxItems": 400, "items": {"type": "string", "maxLength": 40}}
# Labels the server replaces (title over 40 characters: the question's first clause; paragraph reference: read
# from the letter's layout), so a little too long must not make the whole output invalid.
T02_MAX_HEADINGS = 200  # the most headings sent to T-02 (and suggestions taken back)
T02_MAX_INDEX = 200_000  # the highest paragraph index sent: a template has fewer paragraphs than this
T06B_MAX_ISSUES = 20  # the most issues taken from one letter
T06C_MAX_TERMS = 12  # the most words taken for one issue
PARA_REF = {"type": ["string", "null"], "maxLength": 80}
OTHER_SECTION = "other"
# What the model may suggest (T-04), then what code adds: the date of birth is stripped before the call (rule 7).
MODEL_PREFILL_FIELDS = (
    "instructing_party_name",
    "instructing_party_type",
    "party_role",
    "due_date",
    "court_track",
    "instructing_party_firm",
    "other_side_name",
    "subject_name",
)
PREFILL_FIELDS = (*MODEL_PREFILL_FIELDS, "subject_date_of_birth")


@cache
def prompt(name: str) -> tuple[str, str]:
    """(version, body) of a prompt template."""
    first, _, body = (PROMPTS / f"{name}.md").read_text().partition("\n")
    key, _, version = first.partition(":")
    if key.strip() != "version" or not version.strip():
        raise ValueError(f"prompt {name} has no version line")
    return version.strip(), body.strip()


def t06(pack: MergedPack) -> AiTask:
    version, system = prompt("t06")
    kinds = [q["key"] for q in pack.question_types()]
    copied = {
        "text_verbatim": {"type": "string", "minLength": 1, "maxLength": 3000},
        "word_ids": WORD_IDS,
        "para_ref": PARA_REF,
        "reason": REASON,
    }
    question = {
        "type": "object",
        "additionalProperties": False,
        "required": ["text_verbatim", "word_ids", "para_ref", "kind", "reason"],
        "properties": {
            **copied,
            "kind": {"type": "string", "enum": kinds},
            # nullable: strict tool use makes an optional property required and nullable (core/ai/strict.py)
            "short_title": {"type": ["string", "null"], "minLength": 1, "maxLength": 80},
        },
    }
    assumption = {
        "type": "object",
        "additionalProperties": False,
        "required": ["text_verbatim", "word_ids", "para_ref", "reason"],
        "properties": copied,
    }
    schema: dict[str, Any] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["questions", "assumptions"],
        "properties": {
            "questions": {"type": "array", "maxItems": 60, "items": question},
            "assumptions": {"type": "array", "maxItems": 60, "items": assumption},
        },
    }
    # every copied word is cited by id, so a long letter needs far more than the default output
    return AiTask(
        task_id="T-06", prompt_version=version, model="sonnet", system=system, schema=schema, max_tokens=16_000
    )


def t06b(pack: MergedPack) -> AiTask:
    """The issues in play: sentences of the letter, copied, with their word ids and a short label (rule 1)."""
    version, system = prompt("t06b")
    issue = {
        "type": "object",
        "additionalProperties": False,
        "required": ["text_verbatim", "word_ids", "reason"],
        "properties": {
            "text_verbatim": {"type": "string", "minLength": 1, "maxLength": 3000},
            "word_ids": WORD_IDS,
            "reason": REASON,
        },
    }
    schema: dict[str, Any] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["issues"],
        "properties": {"issues": {"type": "array", "maxItems": T06B_MAX_ISSUES, "items": issue}},
    }
    return AiTask(task_id="T-06b", prompt_version=version, model="sonnet", system=system, schema=schema)


def t06c(pack: MergedPack) -> AiTask:
    """Search words for one issue the pack does not cover: a short list of short words and nothing else."""
    version, system = prompt("t06c")
    word = {"type": "string", "minLength": 1, "maxLength": 60}
    schema: dict[str, Any] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["terms"],
        "properties": {"terms": {"type": "array", "maxItems": T06C_MAX_TERMS, "items": word}},
    }
    return AiTask(task_id="T-06c", prompt_version=version, model="sonnet", system=system, schema=schema)


def t04(pack: MergedPack) -> AiTask:
    version, system = prompt("t04")
    suggestion = {
        "type": "object",
        "additionalProperties": False,
        "required": ["field", "value", "word_ids", "reason"],
        "properties": {
            "field": {"type": "string", "enum": list(MODEL_PREFILL_FIELDS)},
            "value": {"type": "string", "minLength": 1, "maxLength": 300},
            "word_ids": WORD_IDS,
            "reason": REASON,
        },
    }
    schema: dict[str, Any] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["suggestions"],
        "properties": {"suggestions": {"type": "array", "maxItems": 20, "items": suggestion}},
    }
    return AiTask(task_id="T-04", prompt_version=version, model="sonnet", system=system, schema=schema)


def t02(pack: MergedPack) -> AiTask:
    """Suggest a report section (the pack's keys plus `other`) for each template heading."""
    version, system = prompt("t02")
    sections = [*(s["key"] for s in pack.report_sections()), OTHER_SECTION]
    suggestion = {
        "type": "object",
        "additionalProperties": False,
        "required": ["index", "section", "reason"],
        "properties": {
            "index": {"type": "integer", "minimum": 0, "maximum": T02_MAX_INDEX},
            "section": {"type": "string", "enum": sections},
            "reason": REASON,
        },
    }
    schema: dict[str, Any] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["suggestions"],
        "properties": {"suggestions": {"type": "array", "maxItems": T02_MAX_HEADINGS, "items": suggestion}},
    }
    return AiTask(task_id="T-02", prompt_version=version, model="sonnet", system=system, schema=schema)


def t02_headings(headings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The headings T-02 reads: the first `T02_MAX_HEADINGS` whose index is within the schema's bound."""
    return [h for h in headings if 0 <= h["index"] <= T02_MAX_INDEX][:T02_MAX_HEADINGS]


def t02_text(headings: list[dict[str, Any]]) -> str:
    """What T-02 reads: one heading per line, its paragraph index, a tab, then its words."""
    return "\n".join(f"{h['index']}\t{' '.join(str(h['text']).split())}" for h in headings)
