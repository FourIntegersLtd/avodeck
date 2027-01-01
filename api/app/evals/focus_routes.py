"""`make eval-focus`: which planted rows each search of the focused review raises and misses (decision 0048, point 10).

Offline: no network, no paid model and no database. Each bundle (`evals/<jurisdiction>/<case type>/<specialty>/focus/`)
holds invented entries for one issue; its README gives the format. A bundle's issue wording picks the pack's topics
exactly as setup does, every word they offer counts as accepted, and each entry goes through the pipeline's own
`focus.score_entry` with the bundle's period.

It lists counts and row ids only, by search and by kind of hard case. It says how planted cases were handled and
nothing about real records, so it never prints a share of any kind, and no product code may import it
(`tests/guards/test_foundation_evals_boundary.py`).

Adding a search: register one function under its route key.

    @route("codes")
    def _codes(bundle: Bundle) -> Inputs:
        return {row["id"]: {"<score_entry argument>": ...} for row in bundle.rows}

It gives, for each row id, the keyword arguments that search adds to `score_entry` (what several give as `raised` is
joined), so the harness sorts with the product's scoring and with all searches together. Raise `NotRun` with a reason
when it cannot run (no stored vectors, no code list, no recorded answers). A row it leaves out is listed as not covered.
A search that needs a paid model reads recorded answers from a fixture; nothing here may call one. `gate(bundle, key)`
is what a test asserts to be empty before the search merges.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from functools import cache
from pathlib import Path
from typing import Any

from app.core.ai import pii
from app.core.contracts.focus import ROUTES, AcceptedTerm, FocusPeriod, RouteKey
from app.core.packs import REPO, MergedPack, PackLibrary, default_library
from app.evals import focus_vectors
from app.features.pipeline import focus, focus_codes, focus_meaning, focus_read, focus_rule_route
from app.features.setup.focus import pack_terms

Row = dict[str, Any]
Inputs = Mapping[str, Mapping[str, Any]]  # row id to the keyword arguments a search gives `score_entry`

RAN, NOT_RUN, FAILED = "ran", "not run", "failed"
NO_TOPIC = "the issue's wording picks no topic of the pack"


class NotRun(Exception):
    """A search that cannot run over this bundle, and why. Never put a row's text in the reason."""


# Bundles -------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Bundle:
    topic: str
    folder: Path
    pack: MergedPack
    terms: tuple[AcceptedTerm, ...]  # empty when the issue's wording picks no topic of the pack
    period: FocusPeriod
    rows: tuple[Row, ...]
    issue_text: str = ""

    @property
    def topic_offered(self) -> bool:
        """Whether the issue's wording picked the topic the bundle was written for."""
        return any(term.topic_key == self.topic for term in self.terms)

    def assigned(self, key: RouteKey) -> set[str]:
        return {row["id"] for row in self.rows if row["planted"] and key in row["must_raise"]}


def bundle_files() -> list[Path]:
    return sorted((REPO / "evals").glob("*/*/*/focus/*.json"))


def load(path: Path, library: PackLibrary | None = None) -> Bundle:
    data = json.loads(path.read_text())
    codes = data["pack"]
    pack = (library or default_library()).combine(codes["jurisdiction"], codes["case_type"], codes["specialty"])
    return Bundle(
        topic=data["topic"],
        folder=path.parent,
        pack=pack,
        terms=_accepted(pack, data["issue_text"], uuid.uuid5(uuid.NAMESPACE_URL, f"focus/{data['topic']}")),
        period=FocusPeriod(
            start=date.fromisoformat(data["period"]["start"]),
            end=date.fromisoformat(data["period"]["end"]),
            source="expert",
        ),
        rows=tuple(data["entries"]),
        issue_text=data["issue_text"],
    )


def _accepted(pack: MergedPack, issue_text: str, issue_id: uuid.UUID) -> tuple[AcceptedTerm, ...]:
    """What the expert would have confirmed by accepting every word setup offers for the issue."""
    topics = {topic["key"]: topic for topic in pack.focus_topics()}
    return tuple(
        AcceptedTerm(
            id=uuid.uuid5(issue_id, word),
            issue_id=issue_id,
            term=word,
            topic_key=key,
            abbreviations=tuple(topics[key]["abbreviations"]),
            fact_kinds=tuple(topics[key]["fact_kinds"]),
        )
        for key, word in pack_terms(pack, issue_text)
    )


def _entry(row: Row) -> focus.Entry:
    """A row as an entry on a page of its own. It has no extracted facts: the bundles hold none."""
    return focus.Entry(
        entry_id=row["id"],
        page_id=row["id"],
        kind=row["kind"],
        source_type=row["source_type"],
        ocr_confidence=row.get("ocr_confidence"),
        handwriting=row.get("handwriting", False),
        unreadable=False,
        words=tuple(focus.Word(f"w{n}", word) for n, word in enumerate(row["text"].split(), start=1)),
        event_date=date.fromisoformat(row["event_date"]) if row["event_date"] else None,
    )


# Searches ------------------------------------------------------------------------------------------------

Route = Callable[[Bundle], Inputs]
REGISTRY: dict[RouteKey, Route] = {}


def route(key: RouteKey) -> Callable[[Route], Route]:
    """Registers a search. A key with no function is reported as not run."""
    if key not in ROUTES:
        raise ValueError(f"unknown route {key}")
    if key in REGISTRY:
        raise ValueError(f"route {key} is already registered")

    def register(search: Route) -> Route:
        REGISTRY[key] = search
        return search

    return register


@route("words")
def _words(bundle: Bundle) -> Inputs:
    if not bundle.terms:
        raise NotRun(NO_TOPIC)
    return {row["id"]: {"by_words": True} for row in bundle.rows}


@route("codes")
def _codes(bundle: Bundle) -> Inputs:
    if not bundle.terms:
        raise NotRun(NO_TOPIC)
    search = focus_codes.CodeSearch.from_pack(bundle.pack, _topics(bundle))
    if search is None:
        raise NotRun(focus_codes.NO_LIST)
    return {row["id"]: {"raised": search.raises(_entry(row))} for row in bundle.rows}


@route("rules")
def _rules(bundle: Bundle) -> Inputs:
    """The bundles hold no extracted facts, so this shows what the rules find in the words alone."""
    if not bundle.terms:
        raise NotRun(NO_TOPIC)
    search = focus_rule_route.RuleSearch.from_pack(bundle.pack, _topics(bundle))
    if search is None:
        raise NotRun(focus_rule_route.NO_RULES)
    return {row["id"]: {"raised": search.raises(_entry(row))} for row in bundle.rows}


def _topics(bundle: Bundle) -> set[str]:
    return {term.topic_key for term in bundle.terms if term.topic_key is not None}


def questions(bundle: Bundle) -> list[focus_meaning.Question]:
    """What the meaning search asks. The issue's own words are asked even when they pick no topic of the pack."""
    return focus_meaning.questions(bundle.pack, sorted(_topics(bundle)), [bundle.issue_text])


@route("meaning")
def _meaning(bundle: Bundle) -> Inputs:
    """The search per entry, from vectors stored beside the bundles. The entries of one bundle are its case."""
    stored = _stored(bundle.folder)
    if stored is None:
        raise NotRun("no stored vectors")
    asked = [(q, stored.question(q.text)) for q in questions(bundle)]
    ready = [(q, vector) for q, vector in asked if vector is not None]
    if not ready or len(ready) < len(asked):
        raise NotRun("no stored vector for a question as the pack has it now")
    vectors = {row["id"]: v for row in bundle.rows if (v := stored.passage(row["text"])) is not None}
    found = focus_meaning.raises(ready, vectors)
    return {i: {"raised": found.get(i, ())} for i in vectors}


@route("ai_read")
def _ai_read(bundle: Bundle) -> Inputs:
    """The AI read, from answers recorded beside the bundles; no model is called. A recorded answer goes through the
    product's own checks, and a row without one that passes is not covered."""
    path = bundle.folder / "ai_read" / f"{bundle.topic}.json"
    if not path.exists():
        raise NotRun("no recorded answers")
    recorded = json.loads(path.read_text())
    if recorded["prompt_version"] != focus_read.PROMPT_VERSION:
        raise NotRun("the recorded answers are for another prompt")
    rows = {row["id"]: row for row in bundle.rows}
    reasons = [reason.key for reason in bundle.pack.focus_raise_reasons()]
    found: dict[str, Mapping[str, Any]] = {}
    for batch in recorded["batches"]:
        ids = {uuid.uuid5(uuid.NAMESPACE_URL, i): i for i in batch["rows"]}
        items = [focus_read.Item(key, key, _entry(rows[i]).words) for key, i in ids.items()]
        asked = int(batch.get("issues", 1))
        for key, read in focus_read.checked(items, batch["answer"], reasons, asked).items():
            link = focus_read.raised(read)
            found[ids[key]] = {"raised": (link,) if link is not None else ()}
    return found


@cache
def _stored(folder: Path) -> focus_vectors.Stored | None:
    return focus_vectors.read(folder)


# One sort ------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Outcome:
    state: str
    reason: str = ""
    inputs: Inputs | None = None  # None: it added nothing to the sort

    def __str__(self) -> str:
        return f"{self.state} ({self.reason})" if self.reason else self.state


@dataclass(frozen=True)
class Sort:
    """Every row scored with the searches that ran, all together."""

    outcomes: Mapping[RouteKey, Outcome]
    scored: Mapping[str, focus.Scored]

    def raised(self, key: RouteKey) -> set[str]:
        return {i for i, each in self.scored.items() if any(found.route == key for found in each.raises)}


def _attempt(search: Route | None, bundle: Bundle) -> Outcome:
    if search is None:
        return Outcome(NOT_RUN, "not built yet")
    try:
        return Outcome(RAN, inputs=search(bundle))
    except NotRun as why:
        return Outcome(NOT_RUN, str(why))
    except Exception as problem:  # as in the product, one search that fails must not stop the others
        return Outcome(FAILED, type(problem).__name__)  # never its message: it may quote a row


def _sort(bundle: Bundle, outcomes: Mapping[RouteKey, Outcome]) -> Sort:
    rules, search = focus.Rules.from_pack(bundle.pack), focus.Search.from_pack(bundle.pack)
    scored = {}
    for row in bundle.rows:
        given: dict[str, Any] = {"by_words": False}
        for outcome in outcomes.values():
            added = dict((outcome.inputs or {}).get(row["id"], {}))
            given |= added | {"raised": (*given.get("raised", ()), *added.get("raised", ()))}
        scored[row["id"]] = focus.score_entry(
            _entry(row), bundle.terms, rules, period=bundle.period, search=search, **given
        )
    return Sort(outcomes, scored)


def sort(bundle: Bundle) -> Sort:
    return _sort(bundle, {key: _attempt(REGISTRY.get(key), bundle) for key in ROUTES})


# The gate ------------------------------------------------------------------------------------------------


def gate(bundle: Bundle, key: RouteKey) -> list[str]:
    """What stops the search `key` from merging, as row ids; empty when it passes.

    It must run, raise every planted row assigned to it, and leave every other search's raises as they are when it is
    switched off or fails. Its irrelevant raises are for a person to look at: `report` lists them."""
    whole = sort(bundle)
    if whole.outcomes[key].state != RAN:
        return [f"{key}: {whole.outcomes[key]}"]
    problems = [f"{key} did not raise {i}" for i in sorted(bundle.assigned(key) - whole.raised(key))]

    def breaks(_: Bundle) -> Inputs:
        raise RuntimeError

    for how, instead in (("off", Outcome(NOT_RUN, "off")), ("failing", _attempt(breaks, bundle))):
        without = _sort(bundle, {**whole.outcomes, key: instead})
        for other in (k for k in ROUTES if k != key):
            lost = sorted(whole.raised(other) - without.raised(other))
            problems += [f"with {key} {how}, {other} no longer raises {i}" for i in lost]
    return problems


# The report ----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Found:
    """The planted rows of one hard case that are assigned to a search, as ids."""

    raised: tuple[str, ...]
    missed: tuple[str, ...]


@dataclass(frozen=True)
class RouteReport:
    state: str
    reason: str
    by_case: Mapping[str, Found]
    irrelevant: tuple[str, ...]  # rows that do not bear on the issue and were raised all the same
    not_covered: tuple[str, ...]  # rows the search gave no answer for

    @property
    def assigned(self) -> int:
        return sum(len(found.raised) + len(found.missed) for found in self.by_case.values())


@dataclass(frozen=True)
class Report:
    topic: str
    topic_offered: bool
    planted: int
    irrelevant: int
    routes: Mapping[RouteKey, RouteReport]
    missed_by_all: tuple[str, ...]  # planted, readable, outside the core, and raised by no search that ran


def report(bundle: Bundle) -> Report:
    done = sort(bundle)
    planted = [row for row in bundle.rows if row["planted"]]
    return Report(
        topic=bundle.topic,
        topic_offered=bundle.topic_offered,
        planted=len(planted),
        irrelevant=len(bundle.rows) - len(planted),
        routes={key: _route_report(bundle, done, key) for key in ROUTES},
        missed_by_all=tuple(
            row["id"]
            for row in planted
            if not (each := done.scored[row["id"]]).raises and not each.core and each.band != focus.UNREADABLE
        ),
    )


def _route_report(bundle: Bundle, done: Sort, key: RouteKey) -> RouteReport:
    outcome, raised, assigned = done.outcomes[key], done.raised(key), bundle.assigned(key)
    cases: dict[str, list[str]] = {}
    for row in bundle.rows:
        if row["id"] in assigned:
            cases.setdefault(row["hard_case"], []).append(row["id"])
    return RouteReport(
        state=outcome.state,
        reason=outcome.reason,
        by_case={
            case: Found(tuple(i for i in ids if i in raised), tuple(i for i in ids if i not in raised))
            for case, ids in cases.items()
        },
        irrelevant=tuple(row["id"] for row in bundle.rows if not row["planted"] and row["id"] in raised),
        not_covered=tuple(row["id"] for row in bundle.rows if row["id"] not in outcome.inputs)
        if outcome.inputs is not None
        else (),
    )


def _ids(ids: Sequence[str]) -> str:
    return f"{len(ids)}" + (f": {' '.join(ids)}" if ids else "")


def as_text(reports: Sequence[Report]) -> str:
    """Counts and row ids. A search that did not run has no misses: its rows are waiting for it."""
    lines = []
    for each in reports:
        lines.append(f"{each.topic}: {each.planted} planted rows, {each.irrelevant} irrelevant rows")
        if not each.topic_offered:
            lines.append("  the issue's wording does not pick this topic, so its words were not searched for")
        for key, found in each.routes.items():
            if found.state != RAN:
                reason = f" ({found.reason})" if found.reason else ""
                lines.append(f"  {key}: {found.state}{reason}; {found.assigned} planted rows are assigned to it")
                continue
            missed = sum(len(f.missed) for f in found.by_case.values())
            lines.append(f"  {key}: ran; planted rows assigned {found.assigned}, missed {missed}")
            for case, rows in found.by_case.items():
                lines.append(f"    {case}: raised {_ids(rows.raised)}; missed {_ids(rows.missed)}")
            lines.append(f"    irrelevant rows raised {_ids(found.irrelevant)}")
            if found.not_covered:
                lines.append(f"    not covered {_ids(found.not_covered)}")
        lines.append(f"  planted rows no search raised (core and unreadable left out) {_ids(each.missed_by_all)}")
    return "\n".join(lines)


def totals(reports: Sequence[Report]) -> str:
    """The same counts over every bundle, by search and hard case."""
    lines = [f"all {len(reports)} bundles"]
    for key in ROUTES:
        ran = [r.routes[key] for r in reports if r.routes[key].state == RAN]
        idle = [r.routes[key] for r in reports if r.routes[key].state != RAN]
        if idle:
            waiting = sum(r.assigned for r in idle)
            states = ", ".join(sorted({f"{r.state}: {r.reason}" for r in idle}))
            lines.append(f"  {key}: {states} in {len(idle)} bundles; {waiting} planted rows are assigned to it there")
        if not ran:
            continue
        cases = list(dict.fromkeys(case for r in ran for case in r.by_case))
        for case in cases:
            rows = [r.by_case[case] for r in ran if case in r.by_case]
            raised, missed = sum(len(f.raised) for f in rows), sum(len(f.missed) for f in rows)
            lines.append(f"  {key}, {case}: raised {raised}, missed {missed}")
        lines.append(f"  {key}, irrelevant rows raised: {sum(len(r.irrelevant) for r in ran)}")
    lines.append(f"  planted rows no search raised: {sum(len(r.missed_by_all) for r in reports)}")
    return "\n".join(lines)


# The command ---------------------------------------------------------------------------------------------


def store_vectors(models_dir: Path) -> list[Path]:
    """Embeds every bundle's rows and question with the pinned local model and stores them beside the bundles."""
    from app.core.ai.embed import OnnxEmbedder, embed_queries

    embedder = OnnxEmbedder(models_dir)
    folders: dict[Path, list[Bundle]] = {}
    for path in bundle_files():
        folders.setdefault(path.parent, []).append(load(path))
    written = []
    for folder, bundles in folders.items():
        packs = {row["text"]: b.pack for b in bundles for row in b.rows}
        asked = {q.text: b.pack for b in bundles for q in questions(b)}
        passages = embedder.embed([pii.strip(text, pack=pack) for text, pack in packs.items()])
        answers = embed_queries(embedder, [pii.strip(text, pack=pack) for text, pack in asked.items()])
        written.append(
            focus_vectors.write(
                folder,
                embedder.model,
                {row["id"]: row["text"] for b in bundles for row in b.rows},
                dict(zip(packs, passages, strict=True)),
                dict(zip(asked, answers, strict=True)),
            )
        )
    return written


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.evals.focus_routes", description=__doc__)
    parser.add_argument("--store-vectors", action="store_true", help="embed the bundles with the model in MODELS_DIR")
    if parser.parse_args(argv).store_vectors:
        models_dir = Path(os.environ.get("MODELS_DIR", "/opt/models"))
        if not (models_dir / "bge-small-en-v1.5-int8" / "model_quantized.onnx").is_file():
            print("the model files are not in MODELS_DIR (scripts/fetch_models.py)", file=sys.stderr)
            return 2
        for path in store_vectors(models_dir):
            print(f"wrote {path.relative_to(REPO)}")
        return 0
    reports = [report(load(path)) for path in bundle_files()]
    print(as_text(reports))
    print(totals(reports))
    return 1 if any(found.state == FAILED for r in reports for found in r.routes.values()) else 0


if __name__ == "__main__":
    raise SystemExit(main())
