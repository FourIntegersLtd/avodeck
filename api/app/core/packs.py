"""The pack loader (architecture 3): jurisdiction, case type, specialty and overlay, merged for a case.

Everything specific to a country, case type or specialty comes from here (rule 11). A pack set is one
folder (`packs/`, or `packs/_fixtures/` in tests) with `jurisdiction/`, `case-type/`, `specialty/` and
`overlay/<jurisdiction>/<specialty>/`. Loading refuses, with the file's path in the message:

- a file with no schema, a file that breaks its schema, a missing required file, a key written twice;
- a jurisdiction or case-type file with a specialty word or code, a specialty file with a country word
  or jurisdiction code (overlays may use any word; lists in `schema/lint_words.yaml`);
- a party role without a label, or a `{placeholder}` that nothing fills, in any combination offered.

Merge rules (3.2): dictionaries merge by key; registries (lists of items with a `key`) are unioned by key,
a later layer may change or disable (`enabled: false`) an entry; other lists and text files are replaced.

`python -m app.core.packs [root ...]` runs the same checks for CI.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import logging
import os
import re
import sys
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from functools import cache
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import jsonschema_rs
import yaml

from app.core import focus_rules, pack_extraction

log = logging.getLogger(__name__)
REPO = Path(__file__).resolve().parents[3]
LAYERS = ("jurisdiction", "case-type", "specialty")

REQUIRED: dict[str, frozenset[str]] = {
    "jurisdiction": frozenset(
        {"pack.yaml", "vocabulary.yaml", "declarations.md", "deadlines.yaml", "holidays.yaml", "report.yaml"}
        | {"identifiers.py"}
    ),
    "case-type": frozenset({"pack.yaml", "workflow.yaml", "questions.yaml", "report_sections.yaml"}),
    "specialty": frozenset({"pack.yaml", "facts.yaml", "sources.yaml", "lanes.yaml"}),
    "overlay": frozenset({"pack.yaml"}),
}
OPTIONAL: dict[str, frozenset[str]] = {
    "jurisdiction": frozenset(
        {"meetings.yaml", "legal_tests.md", "final_checks.yaml", "conflicts.yaml", "invoice.yaml"}
    ),
    "case-type": frozenset({"final_checks.yaml", "declarations.md", "opinion.yaml"}),
    "specialty": frozenset(
        {"checks.yaml", "final_checks.yaml", "vocabulary.yaml"}
        | {"entries.yaml", "specialties.yaml", "result_groups.yaml", "reading_prompts.yaml", "transcript.yaml"}
        | {"focus_topics.yaml", "extraction.yaml"}
    ),
    "overlay": frozenset(
        {"records.yaml", "guidelines.yaml", "vocabulary.yaml", "speech_phrases.yaml", "drug_monitoring.yaml"}
        | {"checks.yaml", "lanes.yaml", "sources.yaml", "final_checks.yaml", "facts.yaml"}
        | {"focus_codes.yaml", "extraction.yaml"}
    ),
}
# Lists whose items carry a `key`: unioned by key across layers (3.2).
REGISTRIES = frozenset(
    {"fact_kinds", "source_types", "lanes", "checks", "sections", "appendices", "question_types", "steps"}
    | {"required_contents", "types", "deadlines", "sources"}
    | {"entry_kinds", "author_roles", "specialties", "result_groups", "term_groups", "topics"}
    | {"raise_reasons", "systems", "guidance"}
)
_SCREEN_ONLY_VOCABULARY = frozenset(
    {
        "period_joining_words",  # read by code in a question's own wording, never sent to a model
        "request_notes",
        "request_extension",
        "lanes",
        "lane_subtitle_one",
        "lane_subtitle_other",
        "visit_modes",
        "finding_titles",
        "seen_title",
        "unseen_title",
        "court_tracks",
        "written_questions_one",
        "as_seen_title",
        "other_side_prompt",
        "other_side_example",
        "other_side_add_another",
        "party_roles_plural",
        "subject_status_hint",
        "party_name_ignore_words",
        "outside_expertise_hint",
        "coverage_question",
        "company_registration_place",
        "company_registered_office",
        "court_number",
        "focus_reasons",
    }
)
CHECK_KIND_LISTS = ("action_kinds", "acknowledged_kinds", "followup_kinds", "or_kinds")
IGNORED = frozenset({"README.md", "__pycache__", ".DS_Store"})
PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")
END_OF_DAY = time(23, 59, 59)


class PackError(Exception):
    """A pack is missing, invalid or breaks a lint rule. The app does not start with one."""


class PackNotApproved(PackError):
    """A production cell (`PACKS_APPROVED_ONLY=1`) found wording a lawyer has not yet checked."""


class DeadlineError(Exception):
    """A deadline cannot be worked out from the pack (unknown kind, set by the court, no holiday data)."""


# --- YAML: no duplicate keys, dates stay strings ------------------------------------------------------------------


class _Loader(yaml.SafeLoader):
    pass


_Loader.yaml_implicit_resolvers = {
    first: [(tag, rx) for tag, rx in resolvers if tag != "tag:yaml.org,2002:timestamp"]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


def _mapping(loader: _Loader, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
    seen: set[Any] = set()
    for key_node, _ in node.value:
        key = loader.construct_object(key_node, deep=True)
        if key in seen:
            raise yaml.constructor.ConstructorError(None, None, f"key '{key}' is written twice", key_node.start_mark)
        seen.add(key)
    return loader.construct_mapping(node, deep=deep)


_Loader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping)


def _yaml(text: str, rel: str) -> Any:
    try:
        return yaml.load(text, Loader=_Loader)  # noqa: S506 - a SafeLoader subclass
    except yaml.YAMLError as exc:
        raise PackError(f"{rel}: {exc}") from exc


def _front_matter(text: str, rel: str) -> dict[str, Any]:
    match = re.match(r"\A---\n(.*?)\n---\n?(.*)\Z", text, re.S)
    if match is None:
        raise PackError(f"{rel}: needs front matter between --- lines")
    front = _yaml(match.group(1), rel)
    if not isinstance(front, dict):
        raise PackError(f"{rel}: front matter must be a mapping")
    return {"front": front, "body": match.group(2).strip()}


# --- word lists ---------------------------------------------------------------------------------------------------


def _schema_dir(root: Path) -> Path:
    for candidate in (root / "schema", root.parent / "schema", REPO / "packs" / "schema"):
        if candidate.is_dir():
            return candidate
    raise PackError(f"no schema folder for {root}")


def lint_words(root: Path) -> dict[str, list[str]]:
    """The lint word lists (`schema/lint_words.yaml`) for a pack set."""
    data = yaml.safe_load((_schema_dir(root) / "lint_words.yaml").read_text())
    return {k: [str(w) for w in v] for k, v in data.items() if isinstance(v, list)}


@cache
def _word_pattern(word: str) -> re.Pattern[str]:
    body = r"\s+".join(re.escape(part) for part in word.split())
    # All-capital words (acronyms) match only in capitals, so `nice_to_have` is not NICE.
    return re.compile(rf"(?<![A-Za-z0-9]){body}(?![A-Za-z0-9])", 0 if word.isupper() else re.IGNORECASE)


def find_words(text: str, words: list[str]) -> list[str]:
    """The words from `words` that appear in `text` as whole words, in list order."""
    return [w for w in dict.fromkeys(words) if _word_pattern(w).search(text)]


# --- merge rules --------------------------------------------------------------------------------------------------


def _normalise(data: Any, rel: str) -> Any:
    """Registry items become `{key: ...}` dicts; a key written twice in one file is refused."""
    if not isinstance(data, dict):
        return data
    out = dict(data)
    for name, items in data.items():
        if name not in REGISTRIES or not isinstance(items, list):
            continue
        seen: set[str] = set()
        normalised = []
        for item in items:
            entry = {"key": item} if isinstance(item, str) else item
            key = entry.get("key") if isinstance(entry, dict) else None
            if isinstance(key, str):
                if key in seen:
                    raise PackError(f"{rel}: '{key}' is listed twice in {name}")
                seen.add(key)
            normalised.append(entry)
        out[name] = normalised
    return out


def _focus_words(text: str) -> str:
    """Lower-case words of `text` joined by one space: spacing, hyphens and punctuation do not matter."""
    return " ".join(re.findall(r"[^\W_]+", text.lower()))


def match_focus_topics(topics: list[dict[str, Any]], text: str) -> list[dict[str, Any]]:
    """The topics (in the order given, each once) with a trigger that appears in `text` as whole words, ignoring
    case, spacing and hyphens, or a trigger group whose words are all in `text`, in any order. A word inside a longer
    word does not match."""
    haystack = f" {_focus_words(text)} "

    def there(phrase: str) -> bool:
        words = _focus_words(phrase)
        return bool(words) and f" {words} " in haystack

    return [
        topic
        for topic in topics
        if any(there(str(t)) for t in topic.get("triggers", []))
        or any(group and all(there(str(w)) for w in group) for group in topic.get("trigger_groups", []))
    ]


def focus_terms_of(topic: dict[str, Any]) -> list[dict[str, Any]]:
    """Every term of a focus topic in the object form, with what a bare string leaves unsaid filled in."""
    found = []
    for term in topic.get("terms", []):
        written = copy.deepcopy(term) if isinstance(term, dict) else {"text": str(term)}
        defaults = {"strength": "moderate", "auto": False, "variants": [], "guards": {}, "strength_conditions": {}}
        found.append(defaults | written | {"text": " ".join(str(written["text"]).split())})
    return found


def _union(earlier: list[Any], later: list[Any]) -> list[Any]:
    by_key: dict[Any, Any] = {}
    loose: list[Any] = []
    for item in [*earlier, *later]:
        if isinstance(item, dict) and "key" in item:
            key = item["key"]
            by_key[key] = {**by_key[key], **item} if key in by_key else dict(item)
        else:
            loose.append(item)
    return [*by_key.values(), *loose]


# Words every jurisdiction vocabulary must give (the setup screens use them instead of fixed words).
JURISDICTION_WORDS = ("other_side_prompt", "other_side_example", "other_side_add_another", "subject_status_hint")
CORE_DOCUMENT_KINDS = ("instructions", "records", "other")


def _merge(earlier: Any, later: Any) -> Any:
    if not (isinstance(earlier, dict) and isinstance(later, dict)) or {"front", "body"} <= set(later):
        return copy.deepcopy(later)  # scalars, plain lists and text files are replaced whole
    out = copy.deepcopy(earlier)
    for key, value in later.items():
        if key in REGISTRIES and isinstance(out.get(key), list) and isinstance(value, list):
            out[key] = _union(out[key], value)
        elif key in out:
            out[key] = _merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _enabled(items: list[Any]) -> list[dict[str, Any]]:
    return [copy.deepcopy(i) for i in items if isinstance(i, dict) and i.get("enabled", True) is not False]


# --- AI screening settings ----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class AiScreening:
    """`requires_read`: the screening grades whose pages must be read before sign-off. `clear_share_warning`: the share
    of entries graded `clear` above which the expert is warned; None means never."""

    requires_read: tuple[str, ...]
    clear_share_warning: float | None


def _ai_screening(case_type: Mapping[str, Any], overlay: Mapping[str, Any]) -> AiScreening:
    """The case type's `ai_screening` block with the overlay's keys over it, and the defaults for any key left out."""
    block = {**case_type.get("ai_screening", {}), **overlay.get("ai_screening", {})}
    share = block.get("clear_share_warning")
    return AiScreening(tuple(block.get("requires_read", ["clear"])), None if share is None else float(share))


# --- one pack -----------------------------------------------------------------------------------------------------


@dataclass
class Pack:
    """One layer's pack after `extends:` is resolved. `files` holds parsed content by file name."""

    layer: str
    code: str
    root: Path
    meta: dict[str, Any]
    files: dict[str, Any]
    sources: dict[str, str]  # file name -> path relative to its pack set, for messages
    raw_text: dict[str, str] = field(default_factory=dict)

    def rel(self, name: str) -> str:
        return self.sources.get(name, f"{self.layer}/{self.code}/{name}")


def _read_pack(root: Path, layer: str, code: str, folder: Path) -> Pack:
    files: dict[str, Any] = {}
    sources: dict[str, str] = {}
    raw: dict[str, str] = {}
    allowed = REQUIRED[layer] | OPTIONAL[layer]
    for path in sorted(folder.iterdir()):
        if path.name in IGNORED or path.name.startswith("."):
            continue
        rel = path.relative_to(root).as_posix()
        if path.name not in allowed:
            raise PackError(f"{rel}: no schema for this file in a {layer} pack")
        text = path.read_text()
        raw[path.name] = text
        sources[path.name] = rel
        if path.suffix == ".yaml":
            files[path.name] = _normalise(_yaml(text, rel), rel)
            if path.name == pack_extraction.FILE and (twice := pack_extraction.listed_twice(files[path.name])):
                raise PackError(f"{rel}: high_stakes: listed twice: {', '.join(twice)}")
        elif path.suffix == ".md":
            files[path.name] = _front_matter(text, rel)
        else:
            files[path.name] = path
    meta = files.pop("pack.yaml", None)
    if not isinstance(meta, dict):
        raise PackError(f"{layer}/{code}: missing required file pack.yaml")
    return Pack(layer, code, root, meta, files, sources, raw)


@cache
def _validator(schema_file: Path) -> Any:
    return jsonschema_rs.validator_for(json.loads(schema_file.read_text()))


def _validate(pack: Pack, schema_dir: Path) -> None:
    missing = sorted(REQUIRED[pack.layer] - {"pack.yaml"} - set(pack.files))
    if missing:
        raise PackError(f"{pack.layer}/{pack.code}: missing required file {', '.join(missing)}")
    documents: list[tuple[str, Any]] = [("pack.yaml", pack.meta)]
    for name, content in pack.files.items():
        if name.endswith(".yaml"):
            documents.append((name, content))
        elif name.endswith(".md"):
            documents.append((name, content["front"]))
    for name, content in documents:
        stem = name.rsplit(".", 1)[0]
        schema = schema_dir / f"{pack.layer}.{stem}.schema.json"
        if not schema.exists():
            schema = schema_dir / f"{stem}.schema.json"
        if not schema.exists():
            raise PackError(f"{pack.rel(name)}: no schema ({schema_dir.name}/{pack.layer}.{stem}.schema.json)")
        for error in _validator(schema).iter_errors(content):
            where = "/".join(str(p) for p in error.instance_path) or "the top level"
            raise PackError(f"{pack.rel(name)}: {error.message} (at {where})")
    if pack.layer == "jurisdiction":
        tz = pack.meta["timezone"]
        try:
            ZoneInfo(tz)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise PackError(f"{pack.rel('pack.yaml')}: timezone '{tz}' is not a known timezone") from exc
        _identifier_finder(pack.files["identifiers.py"], pack.rel("identifiers.py"))
        for body, form in pack.meta.get("registration_number_formats", {}).items():
            try:
                re.compile(form)
            except re.error as exc:
                where = f"{pack.rel('pack.yaml')}: registration_number_formats/{body}"
                raise PackError(f"{where} is not a regular expression") from exc
    if pack.layer == "case-type":
        blind_read_duties = pack.meta.get("blind_read_duties", ["named_expert"])
        if "named_expert" not in blind_read_duties:
            raise PackError(f"{pack.rel('pack.yaml')}: blind_read_duties must include named_expert")
        verification_duties = pack.meta.get("verification_duties", ["named_expert"])
        if "named_expert" not in verification_duties:
            raise PackError(f"{pack.rel('pack.yaml')}: verification_duties must include named_expert")


@cache
def _identifier_module(path: Path, rel: str) -> Any:
    spec = importlib.util.spec_from_file_location(f"_avodeck_pack_identifiers_{abs(hash(path))}", path)
    if spec is None or spec.loader is None:
        raise PackError(f"{rel}: cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@cache
def _identifier_finder(path: Path, rel: str) -> Callable[[str], list[tuple[int, int, str]]]:
    module = _identifier_module(path, rel)
    finder = getattr(module, "find_identifiers", None)
    if not callable(finder):
        raise PackError(f"{rel}: must define find_identifiers(text)")
    return finder  # type: ignore[no-any-return]


# --- deadlines ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Deadline:
    """`due_on` is the court's date; `due_at` is the end of that day in the court's timezone, in UTC."""

    kind: str
    rule_ref: str
    calendar: str
    due_on: date
    due_at: datetime
    timezone: str

    def shown_in(self, timezone: str) -> datetime:
        """The same moment in the expert's timezone."""
        return self.due_at.astimezone(ZoneInfo(timezone))


# --- the merged pack for one combination --------------------------------------------------------------------------


class MergedPack:
    """Jurisdiction + case type + specialty (+ overlay) for one case, with placeholders filled."""

    def __init__(self, layers: list[Pack]) -> None:
        jurisdiction, case_type, specialty, *rest = layers
        self._j, self._ct, self._sp = jurisdiction.meta, case_type.meta, specialty.meta
        self.codes = (jurisdiction.code, case_type.code, specialty.code)
        self._ai_screening = _ai_screening(self._ct, rest[0].meta if rest else {})
        label = "+".join(self.codes)
        self.versions = {
            "jurisdiction": f"{jurisdiction.code}@{self._j['version']}",
            "case_type": f"{case_type.code}@{self._ct['version']}",
            "specialty": f"{specialty.code}@{self._sp['version']}",
        }
        if rest:
            self.versions["overlay"] = f"{jurisdiction.code}/{specialty.code}@{rest[0].meta['version']}"
        files: dict[str, Any] = {}
        for pack in layers:
            for name, content in pack.files.items():
                merge = pack_extraction.merge if name == pack_extraction.FILE else _merge
                files[name] = merge(files[name], content) if name in files else copy.deepcopy(content)
        self.vocabulary: dict[str, Any] = files.pop("vocabulary.yaml", {})
        for kind in ("party_roles", "instructing_party_types"):
            labels = self.vocabulary.get(kind, {})
            for key in self._ct[kind]:
                if not isinstance(labels, dict) or not isinstance(labels.get(key), str):
                    raise PackError(f"{label}: {kind} '{key}' has no label in the {jurisdiction.code} vocabulary")
        statuses = self.vocabulary.get("subject_statuses", {})
        for key in self._ct.get("subject_statuses", []):
            if not isinstance(statuses, dict) or not isinstance(statuses.get(key), str):
                raise PackError(f"{label}: subject_statuses '{key}' has no label in the {jurisdiction.code} vocabulary")
        for key in JURISDICTION_WORDS:
            if not isinstance(self.vocabulary.get(key), str):
                raise PackError(f"{label}: the {jurisdiction.code} vocabulary has no '{key}'")
        ignore = self.vocabulary.get("party_name_ignore_words")
        if not isinstance(ignore, list) or not all(isinstance(w, str) and w for w in ignore):
            raise PackError(f"{label}: the {jurisdiction.code} vocabulary has no 'party_name_ignore_words' list")
        plurals = self.vocabulary.get("party_roles_plural")
        for key in self._ct["party_roles"]:
            if not isinstance(plurals, dict) or not isinstance(plurals.get(key), str):
                raise PackError(
                    f"{label}: party_roles_plural '{key}' has no word in the {jurisdiction.code} vocabulary"
                )
        roles = self.vocabulary.get("coverage_roles", {})
        for key in self._sp.get("coverage_roles", []):
            if not isinstance(roles, dict) or not isinstance(roles.get(key), str):
                raise PackError(f"{label}: coverage_roles '{key}' has no label in the vocabulary")
        values = {k: v for k, v in self.vocabulary.items() if isinstance(v, str)}
        values.setdefault("instructing_party", self.instructing_party_types()[0]["label"])
        for key, word in list(self.vocabulary.items()):  # top-level words and lane labels name other words
            if isinstance(word, str) or key in ("lanes", "finding_titles"):
                self.vocabulary[key] = _fill(word, values, f"{label}: vocabulary {key}")
        self._files = {name: _fill(content, values, f"{label}: {name}") for name, content in files.items()}
        self._check_kinds(label)
        self._extraction = self._build_extraction(label)
        known_parts = {p["key"] for q in self.question_types() for p in q.get("parts", [])}
        for key in self._sp.get("outside_expertise_parts", []):
            if key not in known_parts:
                raise PackError(f"{label}: outside_expertise_parts '{key}' is not a part of any question type")

    def _build_extraction(self, label: str) -> pack_extraction.ExtractionRules | None:
        data = self._files.get(pack_extraction.FILE)
        if data is None:
            return None
        rules, faults = pack_extraction.build(label, data, self.fact_kinds())
        if faults:
            raise PackError("; ".join(faults))
        return rules

    def extraction_rules(self) -> pack_extraction.ExtractionRules:
        """The slots of `extraction.yaml` (decision 0049). `PackError` for a specialty without the file."""
        if self._extraction is None:
            raise PackError(f"specialty '{self.codes[2]}' has no {pack_extraction.FILE}")
        return self._extraction

    # settings
    @property
    def timezone(self) -> str:
        return str(self._j["timezone"])

    @property
    def date_order(self) -> str:
        return str(self._j["date_order"])

    @property
    def locale(self) -> str:
        return str(self._j["locale"])

    @property
    def language(self) -> str:
        return str(self._j["language"])

    @property
    def currency(self) -> str:
        return str(self._j["currency"])

    @property
    def retention_years(self) -> int:
        return int(self._j["default_retention_years"])

    @property
    def quarantine_purge_days(self) -> int:
        """Days a quarantined page is kept before its image and text are deleted (if not told sooner)."""
        return int(self._j["quarantine_purge_days"])

    def record_gap_rules(self) -> dict[str, Any]:
        """Thresholds for where a record source goes quiet (specialty pack `record_gaps`)."""
        return dict(self._sp["record_gaps"])

    @property
    def profession(self) -> str:
        return str(self._sp["profession"])

    @property
    def case_type_name(self) -> str:
        return str(self._ct["name"])

    @property
    def working_week(self) -> list[int]:
        return list(self._j["working_week"])

    def speech(self) -> dict[str, Any]:
        phrases = self._files.get("speech_phrases.yaml", {}).get("phrases", [])
        return {"locale": self._j["speech"]["locale"], "phrases": list(phrases)}

    # words
    def term(self, key: str) -> str:
        value = self.vocabulary.get(key)
        if not isinstance(value, str):
            raise PackError(f"{'+'.join(self.codes)}: no word for '{key}'")
        return value

    def _paragraph(self, key: str, slots: Mapping[str, str]) -> str:
        notes = self.vocabulary.get("request_notes")
        template = notes.get(key) if isinstance(notes, dict) else None
        if not isinstance(template, str):
            raise PackError(f"{'+'.join(self.codes)}: no request_notes.{key} wording")
        values = {k: v for k, v in self.vocabulary.items() if isinstance(v, str)}
        values.setdefault("instructing_party", self.instructing_party_types()[0]["label"])
        values.update(slots)
        return str(_fill(template, values, key))

    def page_reference(self, page: int) -> str:
        """How a page number is written in the draft to the instructing party."""
        return self._paragraph("page_reference", {"page": str(page)})

    def quarantine_note(self, **slots: str) -> str:
        """The paragraph telling the instructing party which pages were set aside (slot: pages)."""
        return self._paragraph("quarantine", slots)

    def translation_request(self, **slots: str) -> str:
        """The paragraph asking for a certified translation of foreign-language pages (slot: pages)."""
        return self._paragraph("translation", slots)

    def _extension(self) -> dict[str, Any] | None:
        data = self.vocabulary.get("request_extension")
        return data if isinstance(data, dict) else None

    def request_extension_days(self) -> int | None:
        """How many more days the draft may ask for when records arrive late; None when the pack sets none."""
        data = self._extension()
        return int(data["days"]) if data and "days" in data else None

    def extension_request(self, **slots: str) -> str:
        """The paragraph asking for more time (slot: days), in the pack's words."""
        data = self._extension()
        if not data or not isinstance(data.get("text"), str):
            raise PackError(f"{'+'.join(self.codes)}: no request_extension wording")
        values = {k: v for k, v in self.vocabulary.items() if isinstance(v, str)}
        values.setdefault("instructing_party", self.instructing_party_types()[0]["label"])
        values.update(slots)
        return str(_fill(data["text"], values, "request_extension"))

    def instructing_party_request(self, **slots: str) -> dict[str, str]:
        """The email draft asking the instructing party for missing records (screen 08b): label, subject, body.

        `slots` fill the caller's placeholders (case_reference, missing_items, clearer_copies, expert_name);
        pack words fill the rest. `greeting` may name who the letter greets; it defaults to the instructing
        party word. A placeholder with no value raises `PackError`.
        """
        template = self.vocabulary.get("instructing_party_request")
        if not isinstance(template, dict):
            raise PackError(f"{'+'.join(self.codes)}: no instructing_party_request wording")
        values = {k: v for k, v in self.vocabulary.items() if isinstance(v, str)}
        values.setdefault("instructing_party", self.instructing_party_types()[0]["label"])
        values.setdefault("greeting", values["instructing_party"])
        values.update(slots)
        filled = _fill({k: template[k] for k in ("label", "subject", "body")}, values, "instructing_party_request")
        return {k: str(v) for k, v in filled.items()}

    def party_roles(self) -> list[dict[str, str]]:
        return [{"key": k, "label": self.vocabulary["party_roles"][k]} for k in self._ct["party_roles"]]

    def instructing_party_types(self) -> list[dict[str, str]]:
        labels = self.vocabulary["instructing_party_types"]
        return [{"key": k, "label": labels[k]} for k in self._ct["instructing_party_types"]]

    def subject_statuses(self) -> list[dict[str, str | None]]:
        """The states the subject can be in (case type), with the jurisdiction's label and, where one
        acts for the subject in that state, the representative's word. Empty when the case type has none."""
        labels = self.vocabulary.get("subject_statuses", {})
        reps = self.vocabulary.get("subject_representatives", {})
        reps = reps if isinstance(reps, dict) else {}
        return [
            {"key": k, "label": labels[k], "representative": reps.get(k)} for k in self._ct.get("subject_statuses", [])
        ]

    def document_kinds(self) -> list[dict[str, str]]:
        """The kinds of document a case holds: the core kinds, then the case type's own."""
        keys = [*CORE_DOCUMENT_KINDS, *self._ct.get("document_kinds", [])]
        return [{"key": k, "label_key": f"document_kind.{k}"} for k in dict.fromkeys(keys)]

    def outside_expertise_parts(self) -> list[str]:
        """Question parts the expert still answers when a question is outside their expertise."""
        return list(self._sp.get("outside_expertise_parts", []))

    def page_limits(self) -> dict[str, int]:
        """Pages allowed in the report per court track (report.yaml); empty when the jurisdiction sets none."""
        return {k: int(v) for k, v in self._files["report.yaml"].get("page_limit", {}).items()}

    def figure_wording(self) -> dict[str, str]:
        """How the jurisdiction names a clip printed in the report (report.yaml `figure_wording`): `figure` (<n>),
        `figure_caption` (<n>, <caption>) and `figure_page` (<label>, <page>), in angle brackets because the loader
        fills {curly} words from the vocabulary. The schema requires all three."""
        return {k: str(v) for k, v in self._files["report.yaml"]["figure_wording"].items()}

    def coverage_roles(self) -> list[dict[str, str]]:
        """Kinds of role in the specialty that count when checking the expert practised during the case period."""
        labels = self.vocabulary.get("coverage_roles", {})
        return [{"key": k, "label": labels[k]} for k in self._sp.get("coverage_roles", [])]

    def outside_expertise_question_types(self) -> list[str]:
        """Question types (of this case type) the specialty marks as usually outside its expertise."""
        known = {q["key"] for q in self.question_types()}
        return [k for k in self._sp.get("outside_expertise_question_types", []) if k in known]

    def conflicts(self) -> dict[str, Any]:
        """The jurisdiction's conflict-of-interest questions and the statement wording their answers produce."""
        data = self._files.get("conflicts.yaml")
        if not data:
            return {"questions": [], "statement": {}}
        return copy.deepcopy({"questions": data["questions"], "statement": data["statement"]})

    def invoice_statements(self) -> list[str]:
        """Lines every invoice under this jurisdiction prints (`invoice.yaml`); none without the file."""
        return [str(line) for line in (self._files.get("invoice.yaml") or {}).get("statements", [])]

    def estimate_overrun_percent(self) -> int | None:
        """How far (percent) time may run over the estimate before the time screen shows its notice."""
        value = (self._files.get("invoice.yaml") or {}).get("estimate_overrun_percent")
        return int(value) if value is not None else None

    def expert_roles(self) -> list[str]:
        return list(self._ct["expert_roles"])

    def blind_read_duties(self) -> list[str]:
        """Case roles who must read a page before seeing its suggestions (rule 3)."""
        return list(self._ct.get("blind_read_duties", ["named_expert"]))

    def verification_duties(self) -> list[str]:
        """Case roles who may verify a fact."""
        return list(self._ct.get("verification_duties", ["named_expert"]))

    def ai_screening(self) -> AiScreening:
        """How the screening's grades bear on sign-off. Nothing reads this yet."""
        return self._ai_screening

    def written_question_classifications(self) -> list[str]:
        """How the jurisdiction sorts written questions from the other side (first: within the rules)."""
        return [str(k) for k in self._j.get("written_question_classifications", [])]

    def registration_number_format(self, body: str) -> str | None:
        """The pattern a registration number of this body matches whole; None takes any number."""
        form: str | None = self._j.get("registration_number_formats", {}).get(body)
        return form

    def registration_bodies(self) -> list[str]:
        return list(self._j["registration_bodies"].get(self.profession, []))

    # registries
    def _registry(self, name: str, field_name: str) -> list[dict[str, Any]]:
        return _enabled(self._files.get(name, {}).get(field_name, []))

    def workflow_steps(self) -> list[dict[str, Any]]:
        return self._registry("workflow.yaml", "steps")

    def question_types(self) -> list[dict[str, Any]]:
        return self._registry("questions.yaml", "question_types")

    def meeting_types(self) -> list[dict[str, Any]]:
        """Expert meeting types (`meetings.yaml`): label, standard declarations, notes, deadline keys."""
        return self._registry("meetings.yaml", "types")

    def report_sections(self) -> list[dict[str, Any]]:
        return self._registry("report_sections.yaml", "sections")

    def report_appendices(self) -> list[dict[str, Any]]:
        return self._registry("report_sections.yaml", "appendices")

    def fact_kinds(self) -> list[dict[str, Any]]:
        return self._registry("facts.yaml", "fact_kinds")

    def source_types(self) -> list[dict[str, Any]]:
        return self._registry("sources.yaml", "source_types")

    def entry_kinds(self) -> list[dict[str, Any]]:
        """What one entry in a record can be (`entries.yaml`), each with `transcript` include|exclude."""
        return self._registry("entries.yaml", "entry_kinds")

    def transcript_entry_kinds(self) -> frozenset[str]:
        """Entry kinds the records transcript lays out; the rest are administrative and fold to a line."""
        return frozenset(k["key"] for k in self.entry_kinds() if k.get("transcript") == "include")

    def letter_entry_kind(self) -> str | None:
        """The entry kind marked `letter: true`, or None."""
        return next((k["key"] for k in self.entry_kinds() if k.get("letter") is True), None)

    def author_roles(self) -> list[dict[str, Any]]:
        return self._registry("entries.yaml", "author_roles")

    def entry_specialties(self) -> list[dict[str, Any]]:
        return self._registry("specialties.yaml", "specialties")

    def result_groups(self) -> list[dict[str, Any]]:
        """Named results with the words a page uses for them (`result_groups.yaml`)."""
        return self._registry("result_groups.yaml", "result_groups")

    def reading_prompt_groups(self) -> list[dict[str, Any]]:
        """Word groups that point the reader at places in the record (`reading_prompts.yaml`): an index only."""
        return self._registry("reading_prompts.yaml", "term_groups")

    def focus_topics(self) -> list[dict[str, Any]]:
        """Topics for focused review (`focus_topics.yaml`, decision 0039): label, triggers, terms, abbreviations,
        fact kinds and trigger groups (the last three empty when the file gives none); [] when the pack has none.
        What the searches need beyond the words is `focus_topic_rules`."""
        optional: dict[str, Any] = {"abbreviations": [], "fact_kinds": [], "trigger_groups": []}
        return [{**copy.deepcopy(optional), **t} for t in self._registry("focus_topics.yaml", "topics")]

    def focus_topic_rules(self, topic_key: str) -> focus_rules.TopicRules:
        """A topic's guarded short forms, questions, rules and cues (its own added to the pack's), decision 0048.
        KeyError for a topic the pack does not have."""
        topic = next((t for t in self.focus_topics() if t["key"] == topic_key), None)
        if topic is None:
            raise KeyError(topic_key)
        return focus_rules.topic_rules(topic, self._files["focus_topics.yaml"].get("mention_cues", {}))

    def focus_mention_cues(self) -> focus_rules.MentionCues:
        """The pack's own cues, without a topic's: for the words the expert typed. Empty when the pack has none."""
        return focus_rules.mention_cues(self._files.get("focus_topics.yaml", {}).get("mention_cues", {}))

    def focus_rule_facts(self) -> focus_rules.RuleFacts:
        """Which fact kinds and fields the rules over results, drugs and appointments read."""
        return focus_rules.rule_facts(self._files.get("focus_topics.yaml", {}).get("rule_facts", {}))

    def focus_raise_reasons(self) -> tuple[focus_rules.RaiseReason, ...]:
        """The closed list of reason keys a rule or the AI read may give."""
        rows = self._registry("focus_topics.yaml", "raise_reasons")
        return tuple(focus_rules.RaiseReason(r["key"], r["label"]) for r in rows)

    def focus_reason_label(self, key: str) -> str | None:
        """The short words a screen shows for a raise reason or a topic question (`focus_reasons` in the vocabulary);
        None when the pack names none, so the screen says it in neutral words and never shows the key."""
        label = self.vocabulary.get("focus_reasons", {}).get(key)
        return None if label is None else str(label)

    def _focus_code_rows(self, name: str) -> list[dict[str, Any]]:
        return list(self._files.get("focus_codes.yaml", {}).get(name, []))

    def focus_code_systems(self) -> tuple[focus_rules.CodeSystem, ...]:
        """The code systems the overlay names, with what their codes look like."""
        return tuple(focus_rules.code_system(r) for r in self._focus_code_rows("systems"))

    def focus_codes(self, on: date | None) -> tuple[focus_rules.FocusCode, ...]:
        """The listed codes in use on an entry's date; every one for an entry with no date."""
        return focus_rules.on_day(map(focus_rules.focus_code, self._focus_code_rows("codes")), on)

    def focus_has_code_list(self) -> bool:
        """False when the pack lists no code: the codes search is then recorded as not run."""
        return bool(self._focus_code_rows("codes"))

    def focus_guidance(self, on: date | None) -> tuple[focus_rules.DatedGuidance, ...]:
        """The words guidance used on an entry's date; every line for an entry with no date."""
        return focus_rules.on_day(map(focus_rules.dated_guidance, self._focus_code_rows("guidance")), on)

    def focus_always_show(self) -> dict[str, Any]:
        """Records the focus never hides: entry kinds, source types and days either side of the index event."""
        data = self._files.get("focus_topics.yaml", {}).get("always_show", {})
        return {
            "entry_kinds": list(data.get("entry_kinds", [])),
            "source_types": list(data.get("source_types", [])),
            "days_around_index": int(data.get("days_around_index", 0)),
        }

    def focus_priority_levels(self) -> tuple[tuple[dict[str, str], ...], ...]:
        """The levels an entry is ordered by before its page is read, the first first (`priority_levels` in
        `focus_topics.yaml`): each lists the evidence (`route`, `strength`, `grade`) that puts an entry on it.
        () when the pack names none."""
        levels = self._files.get("focus_topics.yaml", {}).get("priority_levels", [])
        return tuple(tuple(dict(matcher) for matcher in level) for level in levels)

    def focus_unreadable(self) -> dict[str, Any]:
        """The OCR confidence below which a page is always shown, whatever the focus."""
        data = self._files.get("focus_topics.yaml", {}).get("unreadable", {})
        return {"min_ocr_confidence": float(data.get("min_ocr_confidence", 0.0))}

    def focus_search_words(self) -> dict[str, str]:
        """What the records are and which kinds of word an issue is looked for by, for the related-words prompt
        (T-06c). A pack that says nothing gets a neutral 'the records' and no kinds."""
        data = self._files.get("focus_topics.yaml", {}).get("search_words", {})
        return {"records": str(data.get("records", "the records")), "kinds": str(data.get("kinds", ""))}

    def focus_topics_for(self, issue_text: str) -> list[dict[str, Any]]:
        """The topics an issue's words select, in pack order."""
        return match_focus_topics(self.focus_topics(), issue_text)

    def transcript_sections(self) -> list[dict[str, Any]]:
        """How the transcript file groups entries (`transcript.yaml`), in order; [] when the pack has none."""
        return self._registry("transcript.yaml", "sections")

    def lanes(self) -> list[dict[str, Any]]:
        """Lanes top to bottom, each with its `kinds` (empty if none) and optional `when` (lanes.schema.json)."""
        return [{**lane, "kinds": lane.get("kinds", [])} for lane in self._registry("lanes.yaml", "lanes")]

    def checks(self) -> list[dict[str, Any]]:
        return self._registry("checks.yaml", "checks")

    def reference_table(self, name: str) -> list[dict[str, Any]]:
        """The rows of the reference table a check names (`table`), from `<name>.yaml` after the layer merge.

        Rows are the file's list field, copied so callers cannot change the pack; no file means no rows.
        KeyError for a name no check gives, so slices never read other pack files this way."""
        if name not in {str(c["table"]) for c in self.checks() if c.get("table")}:
            raise KeyError(f"no check names the reference table {name!r}")
        content = self._files.get(f"{name}.yaml") or {}
        rows = next((v for v in content.values() if isinstance(v, list)), [])
        return copy.deepcopy(rows)

    def own_record_sources(self) -> frozenset[str]:
        """Source types marked `own_record`: the clinician's own record."""
        return frozenset(s["key"] for s in self.source_types() if s.get("own_record") is True)

    def statement_sources(self) -> frozenset[str]:
        """Source types marked `statement`: a witness's own account, not a record."""
        return frozenset(s["key"] for s in self.source_types() if s.get("statement") is True)

    def arriving_kinds(self) -> frozenset[str]:
        """Fact kinds marked `arrives`: never available on their own event date."""
        return frozenset(k["key"] for k in self.fact_kinds() if k.get("arrives") is True)

    def guideline_sources(self) -> list[dict[str, Any]]:
        """The overlay's guideline sources (empty without an overlay)."""
        return self._registry("guidelines.yaml", "sources")

    def guidelines(self) -> list[dict[str, Any]]:
        """Guideline versions from the overlay, each with its jurisdiction, specialty and `reviewed_at`.

        Labels, dates (ISO strings; `in_force_to` None = still in force) and links only (decision 0005)."""
        data = self._files.get("guidelines.yaml", {})
        scope = {"jurisdiction": self.codes[0], "specialty": self.codes[2], "reviewed_at": data.get("reviewed_at")}
        return [{**copy.deepcopy(v), **scope} for v in data.get("versions", [])]

    def _check_kinds(self, label: str) -> None:
        """Every fact kind a lane or check names, and every source a guideline version names, exists."""
        kinds = {k["key"] for k in self.fact_kinds()}
        named: list[tuple[str, str, str]] = []
        for lane in self.lanes():
            named += [("lanes.yaml", f"lane '{lane['key']}'", k) for k in lane.get("kinds", [])]
        for check in self.checks():
            applies = check.get("applies_to", [])
            for field_name in ("applies_to", *CHECK_KIND_LISTS):
                value = applies if field_name == "applies_to" else check.get(field_name, [])
                for kind in [value] if isinstance(value, str) else value:
                    named.append(("checks.yaml", f"check '{check['key']}' {field_name}", kind))
        for name, where, kind in named:
            if kind not in kinds:
                raise PackError(f"{label}: {name}: {where} names '{kind}', which is not a fact kind")
        source_keys = {
            s["key"] for s in self._files.get("sources.yaml", {}).get("source_types", [])
        }  # even if switched off
        for section in self.transcript_sections():
            for source in section.get("sources", []):
                if source not in source_keys:
                    raise PackError(
                        f"{label}: transcript.yaml: section '{section['key']}' names source '{source}', "
                        "which is not a source type"
                    )
        entry_keys = {k["key"] for k in self.entry_kinds()}
        for topic in self.focus_topics():
            for kind in topic["fact_kinds"]:
                if kind not in kinds:
                    raise PackError(
                        f"{label}: focus_topics.yaml: topic '{topic['key']}' names fact kind '{kind}', "
                        "which is not a fact kind"
                    )
        always = self.focus_always_show()
        for entry_kind in always["entry_kinds"]:
            if entry_kind not in entry_keys:
                raise PackError(f"{label}: focus_topics.yaml: always_show names '{entry_kind}', not an entry kind")
        for source in always["source_types"]:
            if source not in source_keys:
                raise PackError(f"{label}: focus_topics.yaml: always_show names '{source}', not a source type")
        self._check_focus_rules(label)
        self._check_focus_codes(label)
        sources = {s["key"] for s in self.guideline_sources()}
        for version in self.guidelines():
            if version["source"] not in sources:
                raise PackError(
                    f"{label}: guidelines.yaml: {version['code']} names source '{version['source']}', "
                    "which is not listed"
                )

    def _check_focus_rules(self, label: str) -> None:
        """Every rule's reason is on the closed list, and every fact kind and field the rules read exists."""
        where = f"{label}: focus_topics.yaml"
        fields = {k["key"]: set(k.get("fields", {})) for k in self.fact_kinds()}
        facts = self._files.get("focus_topics.yaml", {}).get("rule_facts", {})
        for source in [facts.get("results"), facts.get("drugs"), *facts.get("appointments", [])]:
            if source is None:
                continue
            kind = source["fact_kind"]
            if kind not in fields:
                raise PackError(f"{where}: rule_facts names '{kind}', which is not a fact kind")
            named = [v for k, v in source.items() if k not in ("fact_kind", "fields")] + source.get("fields", [])
            for name in named:
                if name not in fields[kind]:
                    raise PackError(f"{where}: rule_facts names '{name}', which is not a field of '{kind}'")
        reasons = {r.key for r in self.focus_raise_reasons()}
        read = {a["fact_kind"] for a in facts.get("appointments", [])}
        for topic in self.focus_topics():
            for name, needs in (("result_rules", "results"), ("drug_rules", "drugs"), ("appointment_rules", None)):
                for rule in topic.get(name, []):
                    here = f"{where}: topic '{topic['key']}' {name} '{rule['key']}'"
                    if rule["reason"] not in reasons:
                        raise PackError(f"{here} gives reason '{rule['reason']}', which is not in raise_reasons")
                    if needs and needs not in facts:
                        raise PackError(f"{here} needs rule_facts to say where {needs} are")
                    for kind in rule.get("fact_kinds", []):
                        if kind not in read:
                            raise PackError(f"{here} names '{kind}', which rule_facts does not list for appointments")
            for name in ("sub_queries", "result_rules", "drug_rules", "appointment_rules"):
                keys = [r["key"] for r in topic.get(name, [])]
                if len(keys) != len(set(keys)):
                    raise PackError(f"{where}: topic '{topic['key']}' lists a key twice in {name}")

    def _check_focus_codes(self, label: str) -> None:
        """Codes only from a system whose licence is confirmed and in its form; real topics and real dates."""
        where = f"{label}: focus_codes.yaml"
        systems: dict[str, focus_rules.CodeSystem] = {}
        for row in self._focus_code_rows("systems"):
            try:
                systems[row["key"]] = focus_rules.code_system(row)
            except re.error as exc:
                raise PackError(f"{where}: a pattern of '{row['key']}' is not a regular expression") from exc
        topics = {t["key"] for t in self._files.get("focus_topics.yaml", {}).get("topics", [])}  # even if switched off
        try:
            codes, guidance = self.focus_codes(None), self.focus_guidance(None)
        except ValueError as exc:
            raise PackError(f"{where}: {exc}") from exc
        for line in (*codes, *guidance):
            if line.topic not in topics:
                raise PackError(f"{where}: names topic '{line.topic}', which is not a focus topic")
        for code in codes:
            system = systems.get(code.system)
            if system is None:
                raise PackError(f"{where}: '{code.code}' names system '{code.system}', which is not listed")
            if not system.licence_confirmed:
                raise PackError(f"{where}: '{code.code}' is listed but the licence of '{system.key}' is not confirmed")
            if system.find(code.code) != [code.code]:
                raise PackError(f"{where}: '{code.code}' does not have the form of a '{system.key}' code")

    def final_checks(self) -> list[dict[str, Any]]:
        return self._registry("final_checks.yaml", "checks")

    def deadline_rules(self) -> list[dict[str, Any]]:
        return self._registry("deadlines.yaml", "deadlines")

    def compliance_checklist(self) -> dict[str, Any]:
        report = self._files["report.yaml"]
        return {
            "rule_ref": report["rule_ref"],
            "items": _enabled(report["required_contents"]),
            "page_limit": self.page_limits(),
        }

    def conflicts_wording(self) -> dict[str, str]:
        """The report's conflicts section (report.yaml `conflicts_wording`): `heading`, `none`, `declared`."""
        return {k: str(v) for k, v in self._files["report.yaml"]["conflicts_wording"].items()}

    def age_patterns(self) -> tuple[re.Pattern[str], ...]:
        """How a record states someone's age in years (report.yaml `age_phrases`): the number is group `age`."""
        return tuple(re.compile(p, re.IGNORECASE) for p in self._files["report.yaml"].get("age_phrases", []))

    def declarations(self) -> list[dict[str, str]]:
        return [_declaration(self._files["declarations.md"])]

    def legal_tests(self) -> str:
        """Reference text with placeholders filled; empty when the jurisdiction has none."""
        text = self._files.get("legal_tests.md")
        return str(text["body"]) if text else ""

    def identifier_recognisers(self) -> Callable[[str], list[tuple[int, int, str]]]:
        return _identifier_finder(self._files["identifiers.py"], "identifiers.py")

    def normalise_identifier(self, value: str) -> str | None:
        """The jurisdiction's canonical form of a subject identifier, or None if `value` is not one (or the
        jurisdiction defines no normaliser). Used for the duplicate-case check, never stored in plain text."""
        module = _identifier_module(self._files["identifiers.py"], "identifiers.py")
        normalise = getattr(module, "normalise_identifier", None)
        if not callable(normalise):
            return None
        result = normalise(value)
        return result if isinstance(result, str) and result else None

    def _opinion_words(self) -> dict[str, Any]:
        words: dict[str, Any] = self._files.get("opinion.yaml", {})
        return words

    def point_sides(self) -> list[dict[str, str]]:
        """The three sides a fact can support (core codes) with this case type's labels."""
        return [{"code": s["code"], "label": s["label"]} for s in self._opinion_words().get("point_sides", [])]

    def opinion_views(self) -> list[dict[str, str]]:
        """The views an opinion on a question can take (case type), as {code, label}."""
        return [{"code": v["code"], "label": v["label"]} for v in self._opinion_words().get("opinion_views", [])]

    def loaded_language(self) -> list[str]:
        """Phrases the opinion lint flags as loaded."""
        return list(self._opinion_words().get("loaded_language", []))

    def range_note_prompt(self) -> str:
        """The heading over the note on what other practitioners might reasonably do."""
        return str(self._opinion_words().get("range_note_prompt", ""))

    def _who(self) -> dict[str, Any]:
        return {
            "language": self.language,
            "profession": self.profession,
            "clinician": self.term("clinician"),
            "clinicians": self.term("clinicians"),
        }

    def record_hints(self) -> dict[str, Any]:
        return copy.deepcopy(self._files.get("records.yaml", {}))

    def _prompt_vocabulary(self) -> dict[str, Any]:
        """The vocabulary a prompt may see: `request_notes` are email paragraphs and `lanes` / `as_seen_title`
        are screen labels, not prompt words."""
        return {k: copy.deepcopy(v) for k, v in self.vocabulary.items() if k not in _SCREEN_ONLY_VOCABULARY}

    def prompt_context(self, task: str | None = None) -> dict[str, Any]:
        """Pack data injected into neutral prompt templates (no patient data). T-02, T-04 and T-06 get what
        they choose from; every other task gets the default (fact kinds, source types, record hints)."""
        base = {"language": self.language, "vocabulary": self._prompt_vocabulary()}
        if task == "T-06":
            return {
                **base,
                "question_types": [q["key"] for q in self.question_types()],
                "outside_expertise_question_types": self.outside_expertise_question_types(),
            }
        if task == "T-06b":  # issues in play: the wording only
            return base
        if task == "T-06c":  # related words: the wording, and what the records are and what words they use
            return {**base, "search_words": self.focus_search_words()}
        if task == "T-07d":  # the AI read of entries: the wording, what the records are and the reasons to choose from
            return {
                **base,
                "search_words": self.focus_search_words(),
                "reasons": [reason.key for reason in self.focus_raise_reasons()],
            }
        if task == "T-04":
            return {
                **base,
                "date_order": self.date_order,
                "instructing_party_types": self.instructing_party_types(),
                "party_roles": self.party_roles(),
                "court_tracks": list(self._j.get("court_tracks", [])),
            }
        if task in ("T-14a", "T-14b", "T-14c"):
            sides = {"point_sides": self.point_sides()} if task == "T-14a" else {}
            return {**self._who(), **sides}
        if task == "T-15a":
            return {
                **self._who(),
                "specialty": str(self._sp["name"]),
                "outside_expertise_question_types": self.outside_expertise_question_types(),
                "loaded_language": self.loaded_language(),
            }
        if task == "T-02":
            sections = [s["key"] for s in self.report_sections()]
            return {**base, "report_sections": [*sections, *([] if "other" in sections else ["other"])]}
        default: dict[str, Any] = {
            "date_order": self.date_order,
            "language": self.language,
            "fact_kinds": [{"key": f["key"], "fields": f.get("fields", {})} for f in self.fact_kinds()],
            "source_types": [{"key": s["key"]} for s in self.source_types()],
            "vocabulary": self._prompt_vocabulary(),
            "record_hints": self.record_hints(),
            "entry_kinds": [{"key": k["key"]} for k in self.entry_kinds()],
            "author_roles": [r["key"] for r in self.author_roles()],
            "specialties": [s["key"] for s in self.entry_specialties()],
        }
        return default

    # deadlines
    def deadline(self, kind: str, served: date | datetime) -> Deadline:
        """When `kind` falls due after `served`, by the pack's rule, working week and public holidays."""
        rule = next((r for r in self.deadline_rules() if r["key"] == kind), None)
        if rule is None:
            raise DeadlineError(f"no deadline rule '{kind}' in {self.versions['jurisdiction']}")
        if "set_by" in rule:
            raise DeadlineError(f"'{kind}' is set by {rule['set_by']}: enter the date the court gives")
        tz = ZoneInfo(self.timezone)
        if isinstance(served, datetime):
            if served.utcoffset() is None:
                raise ValueError("a service time needs a timezone")
            start = served.astimezone(tz).date()
        else:
            start = served
        calendar = _Calendar(self._files["holidays.yaml"], self.working_week, self.versions["jurisdiction"])
        if rule["calendar"] == "business_days":
            due, counted = start, 0
            while counted < rule["days"]:
                due += timedelta(days=1)
                counted += calendar.is_open(due)
        else:
            due = start + timedelta(days=rule["days"])
            while rule.get("if_closed") == "next_working_day" and not calendar.is_open(due):
                due += timedelta(days=1)
        due_at = datetime.combine(due, END_OF_DAY, tzinfo=tz).astimezone(UTC)
        return Deadline(kind, str(rule["rule_ref"]), str(rule["calendar"]), due, due_at, self.timezone)


class _Calendar:
    def __init__(self, holidays: Mapping[str, Any], working_week: list[int], pack: str) -> None:
        self.start = date.fromisoformat(holidays["covers_from"])
        self.end = date.fromisoformat(holidays["covers_until"])
        self.closed = {date.fromisoformat(d) for d in holidays["dates"]}
        self.week = set(working_week)
        self.pack = pack

    def is_open(self, day: date) -> bool:
        if not self.start <= day <= self.end:
            raise DeadlineError(
                f"{day.isoformat()} is outside the holiday calendar of {self.pack} "
                f"({self.start.isoformat()} to {self.end.isoformat()}); extend holidays.yaml"
            )
        return day.isoweekday() in self.week and day not in self.closed


def _declaration(text: Mapping[str, Any]) -> dict[str, str]:
    front = text["front"]
    fields = {name: str(front[name]) for name in ("key", "rule_ref", "version")}
    return {**fields, "text": str(text["body"])}


def _fill(content: Any, values: Mapping[str, str], where: str) -> Any:
    if isinstance(content, str):

        def word(match: re.Match[str]) -> str:
            if match.group(1) not in values:
                raise PackError(f"{where}: placeholder {{{match.group(1)}}} has no value in any layer")
            return values[match.group(1)]

        return PLACEHOLDER.sub(word, content)
    if isinstance(content, dict):
        return {k: _fill(v, values, where) for k, v in content.items()}
    if isinstance(content, list):
        return [_fill(v, values, where) for v in content]
    return content


# --- the library: every pack in one or more pack sets -------------------------------------------------------------


class PackLibrary:
    def __init__(self, roots: tuple[Path, ...], approved_only: bool = False) -> None:
        if not roots:
            raise PackError("no pack folder given")
        self.roots = roots
        self.approved_only = approved_only
        self.schema_dir = _schema_dir(roots[0])
        self._words = lint_words(roots[0])
        self._raw: dict[str, dict[str, Pack]] = {layer: {} for layer in (*LAYERS, "overlay")}
        for root in roots:
            self._read(root)
        self._packs = {layer: {c: self._resolve(layer, c, ()) for c in self._raw[layer]} for layer in LAYERS}
        self._packs["overlay"] = self._raw["overlay"]
        for layer_packs in self._packs.values():
            for pack in layer_packs.values():
                _validate(pack, self.schema_dir)
                if approved_only:
                    _check_approved(pack)
                _check_declaration_verified(pack, approved_only)
        self._check_overlays()
        self._lint()
        self._combined: dict[tuple[str, str, str], MergedPack] = {}
        for combo in self._catalogue():
            self.combine(*combo)

    def _read(self, root: Path) -> None:
        if not root.is_dir():
            raise PackError(f"pack folder {root} does not exist")
        for layer in LAYERS:
            for folder in sorted(p for p in (root / layer).glob("*") if p.is_dir()):
                if folder.name in self._raw[layer]:
                    raise PackError(f"{layer}/{folder.name}: defined in more than one pack folder")
                self._raw[layer][folder.name] = _read_pack(root, layer, folder.name, folder)
        for folder in sorted(p for p in (root / "overlay").glob("*/*") if p.is_dir()):
            code = f"{folder.parent.name}/{folder.name}"
            self._raw["overlay"][code] = _read_pack(root, "overlay", code, folder)

    def _resolve(self, layer: str, code: str, chain: tuple[str, ...]) -> Pack:
        pack = self._raw[layer][code]
        parent_code = pack.meta.get("extends")
        if parent_code is None:
            return pack
        if parent_code in (*chain, code):
            raise PackError(f"{pack.rel('pack.yaml')}: extends loops back to '{parent_code}'")
        if parent_code not in self._raw[layer]:
            raise PackError(f"{pack.rel('pack.yaml')}: extends '{parent_code}', which is not a {layer} pack")
        parent = self._resolve(layer, parent_code, (*chain, code))
        files = {name: copy.deepcopy(content) for name, content in parent.files.items()}
        for name, content in pack.files.items():
            files[name] = _merge(files[name], content) if name in files else content
        meta = {**parent.meta, **pack.meta}
        ours, theirs = pack.meta.get("ai_screening"), parent.meta.get("ai_screening")
        if isinstance(ours, dict) and isinstance(theirs, dict):  # key by key; a wrong block is left for the schema
            meta["ai_screening"] = {**theirs, **ours}
        return Pack(layer, code, pack.root, meta, files, {**parent.sources, **pack.sources}, pack.raw_text)

    def _check_overlays(self) -> None:
        for code, pack in self._packs["overlay"].items():
            jurisdiction, specialty = code.split("/")
            if (pack.meta["jurisdiction"], pack.meta["specialty"]) != (jurisdiction, specialty):
                raise PackError(f"{pack.rel('pack.yaml')}: names a different jurisdiction or specialty than its folder")
            for layer, needed in (("jurisdiction", jurisdiction), ("specialty", specialty)):
                if needed not in self._packs[layer]:
                    raise PackError(f"{pack.rel('pack.yaml')}: no {layer} pack '{needed}'")
        for layer in LAYERS:
            for code, pack in self._packs[layer].items():
                if pack.meta["code"] != code:
                    raise PackError(f"{pack.rel('pack.yaml')}: code '{pack.meta['code']}' differs from its folder")

    def _lint(self) -> None:
        """Jurisdiction and case-type files hold no specialty words; specialty files no country words."""
        specialty_words = self._words.get("specialty_words", []) + list(self._packs["specialty"])
        country_words = self._words.get("country_words", []) + list(self._packs["jurisdiction"])
        rules = {"jurisdiction": ("specialty", specialty_words), "case-type": ("specialty", specialty_words)}
        rules["specialty"] = ("country", country_words)
        for layer, (kind, words) in rules.items():
            for pack in self._raw[layer].values():
                for name, text in pack.raw_text.items():
                    found = find_words(text, words)
                    if found:
                        raise PackError(
                            f"{pack.rel(name)}: {', '.join(found)} is a {kind} word; it belongs in a {kind} "
                            "or overlay pack"
                        )

    def _catalogue(self) -> Iterator[tuple[str, str, str]]:
        """Combinations that make sense together: one pack folder, and the specialty's profession registers there."""
        for j in self._packs["jurisdiction"].values():
            for ct in self._packs["case-type"].values():
                for sp in self._packs["specialty"].values():
                    same_set = j.root == ct.root == sp.root
                    if same_set and sp.meta["profession"] in j.meta["registration_bodies"]:
                        yield (j.code, ct.code, sp.code)

    # public
    def codes(self, layer: str) -> list[str]:
        return sorted(self._packs[layer])

    def pack(self, layer: str, code: str) -> Pack:
        try:
            return self._packs[layer][code]
        except KeyError:
            raise PackError(f"no {layer} pack '{code}'") from None

    def combine(self, jurisdiction: str, case_type: str, specialty: str) -> MergedPack:
        key = (jurisdiction, case_type, specialty)
        if key not in self._combined:
            layers = [self.pack(layer, code) for layer, code in zip(LAYERS, key, strict=True)]
            overlay = self._packs["overlay"].get(f"{jurisdiction}/{specialty}")
            self._combined[key] = MergedPack([*layers, overlay] if overlay else layers)
        return self._combined[key]

    def for_case(self, case: Mapping[str, Any]) -> MergedPack:
        """The merged pack for a case row (its `jurisdiction`, `case_type` and `specialty` codes)."""
        return self.combine(str(case["jurisdiction"]), str(case["case_type"]), str(case["specialty"]))

    def identifier_finders(self) -> list[Callable[[str], list[tuple[int, int, str]]]]:
        """Every loaded jurisdiction's identifier recogniser: the log scrubber removes them all."""
        return [
            _identifier_finder(p.files["identifiers.py"], p.rel("identifiers.py"))
            for _, p in sorted(self._packs["jurisdiction"].items())
        ]

    def jurisdictions_in(self, cell: str) -> list[Pack]:
        return [p for c, p in sorted(self._packs["jurisdiction"].items()) if p.meta["cell"] == cell]

    def combinations_in(self, cell: str) -> list[tuple[Pack, Pack, Pack]]:
        codes = {j.code for j in self.jurisdictions_in(cell)}
        return [
            (self.pack("jurisdiction", j), self.pack("case-type", ct), self.pack("specialty", sp))
            for j, ct, sp in sorted(self._catalogue())
            if j in codes
        ]

    def jurisdiction_summary(self, code: str) -> dict[str, Any]:
        """One jurisdiction on its own: placeholders are left for the case's specialty to fill."""
        pack = self.pack("jurisdiction", code)
        meta, files = pack.meta, pack.files
        legal_tests = files.get("legal_tests.md")
        return {
            "code": code,
            "name": meta["name"],
            "version": meta["version"],
            "timezone": meta["timezone"],
            "date_order": meta["date_order"],
            "locale": meta["locale"],
            "language": meta["language"],
            "currency": meta["currency"],
            "working_week": meta["working_week"],
            "vocabulary": copy.deepcopy(files["vocabulary.yaml"]),
            "declarations": [_declaration(files["declarations.md"])],
            "compliance_checklist": {
                "rule_ref": files["report.yaml"]["rule_ref"],
                "items": _enabled(files["report.yaml"]["required_contents"]),
            },
            "deadline_rules": _enabled(files["deadlines.yaml"]["deadlines"]),
            "legal_tests": legal_tests["body"] if legal_tests else None,
            "court_tracks": list(meta.get("court_tracks", [])),
        }


def _check_approved(pack: Pack) -> None:
    """Architecture 10.11: approval names the reviewer and the date in pack.yaml."""
    meta = pack.meta
    if meta.get("status") != "approved" or not meta.get("approved_by") or not meta.get("approved_on"):
        raise PackError(f"{pack.rel('pack.yaml')}: not approved (needs status approved, approved_by and approved_on)")


def _check_declaration_verified(pack: Pack, approved_only: bool) -> None:
    """`verify_before_launch: true` blocks a production cell; elsewhere it is a warning naming the key only."""
    declaration = pack.files.get("declarations.md")
    if declaration is None or declaration["front"].get("verify_before_launch") is not True:
        return
    key = declaration["front"]["key"]
    if approved_only:
        raise PackNotApproved(f"{pack.rel('declarations.md')}: declaration '{key}' is not yet checked by a lawyer")
    log.warning("declaration '%s' in %s/%s is not yet checked by a lawyer", key, pack.layer, pack.code)


@cache
def load_library(*roots: Path, approved_only: bool = False) -> PackLibrary:
    """Load and check every pack under `roots` (each a pack set). Cached per set of roots."""
    return PackLibrary(tuple(Path(r).resolve() for r in roots), approved_only)


def default_library() -> PackLibrary:
    """The cell's packs: `PACKS_DIR` (folders separated by the path separator), else the launch packs only.

    A production cell sets `PACKS_APPROVED_ONLY=1` and then refuses any pack that is not approved.
    """
    configured = os.environ.get("PACKS_DIR", "")
    roots = [Path(p) for p in configured.split(os.pathsep) if p] or [REPO / "packs"]
    return load_library(*roots, approved_only=os.environ.get("PACKS_APPROVED_ONLY") == "1")


# --- rule 11 guard: forbidden words in slice code and prompt templates (architecture 3.5) -------------------------

SCANNED = ("api/app/features", "web/src/capabilities", "api/app/core/ai/prompts", "api/app/core/contracts")
SKIPPED_PARTS = frozenset({"node_modules", "__pycache__", "dist", "build", ".pytest_cache"})
BINARY = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".pdf", ".ico", ".woff", ".woff2", ".pyc", ".zip"})


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    word: str


def slice_code_forbidden_words(packs_root: Path) -> list[str]:
    """`slice_code_forbidden` plus every country and specialty word, without repeats."""
    words = lint_words(packs_root)
    keys = ("slice_code_forbidden", "country_words", "specialty_words")
    return list(dict.fromkeys(w for k in keys for w in words.get(k, [])))


def slice_code_files(repo: Path) -> list[Path]:
    files = []
    for folder in SCANNED:
        for path in sorted((repo / folder).rglob("*")):
            if path.is_file() and path.suffix not in BINARY and not SKIPPED_PARTS & set(path.parts):
                files.append(path)
    return files


def scan_slice_code(repo: Path) -> list[Finding]:
    words = slice_code_forbidden_words(repo / "packs")
    findings: list[Finding] = []
    for path in slice_code_files(repo):
        rel = path.relative_to(repo).as_posix()
        for number, line in enumerate(path.read_text(errors="ignore").splitlines(), start=1):
            findings.extend(Finding(rel, number, w) for w in find_words(line, words))
    return findings


def main(argv: list[str] | None = None) -> int:
    """CI check: load every pack under the given folders (default: the cell's packs)."""
    args = sys.argv[1:] if argv is None else argv
    try:
        library = load_library(*map(Path, args)) if args else default_library()
    except PackError as exc:
        print(f"pack check failed: {exc}", file=sys.stderr)
        return 1
    combos = sum(1 for _ in library._catalogue())
    print(f"packs ok: {', '.join(str(r) for r in library.roots)} ({combos} combinations)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
