"""The acceptance check of work package P1f (audit B9) on the recorded 18-page subset.

The recordings are read with the flag off. Its facts are then pointed at by a scripted lane 1 (the same answers, as
word IDs) and read with the flag on: every fact passes provenance, precision and recall against the expected files
are not lower, and no identifier reaches the model. Router recall, sweep recall and the escalation rates measured by
a paid run are not claimed here. Messages name pages only (rule 6).
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import psycopg
import pytest

from app.core.ai import provenance
from app.core.ai.bedrock import ModelRequest, ModelResponse
from app.core.ai.recordings import FixtureStore
from app.core.db import Database
from app.core.packs import default_library
from app.core.storage import CaseFileStorage
from app.features.pipeline import lane_report, lanes
from tests.repository import test_pipeline_lane_wiring as wiring
from tests.repository.test_pipeline_support import (
    Harness,
    expected,
    facts_of,
    harness,
    identifier_leaked,
    page_words,
    precision,
    recorded_book,
    rekeyed_store,
    subset_document,
    subset_entries,
    subset_page_bytes,
)
from tests.support.ai import response
from tests.support.packs import LAUNCH
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio
storage = wiring.storage


def _text_field(kind: str, used: set[str]) -> str | None:
    pack = default_library().combine(*LAUNCH.codes)
    shaped = {k.split(".")[1] for k in pack.extraction_rules().span_shapes if k.startswith(kind + ".")}
    fields = next(k["fields"] for k in pack.fact_kinds() if k["key"] == kind)
    return next((n for n, t in fields.items() if t == "string" and n not in used | shaped), None)


def _runs(page: wiring.Page, among: list[str], value: str) -> list[list[str]]:
    """The unbroken runs of `among` that print `value`."""
    shown, said = dict(page.words), provenance.atoms(value)
    return [
        among[i:j]
        for i in range(len(among))
        for j in range(i + 1, len(among) + 1)
        if said and provenance.atoms(" ".join(shown[w] for w in among[i:j])) == said
    ]


def _pointed(page: wiring.Page, fact: dict[str, Any], taken: set[str]) -> dict[str, Any] | None:
    """A stored fact of the one-call reading as a lane would point at it: each field at the words that print it."""
    shown = dict(page.words)
    added = set(fact["date_word_ids"] or [])  # the one-call path adds the words of the date it read to the citation
    cited = [w for w in fact["word_ids"] if w in shown and w not in added]
    fields = []
    for name, value in (fact["fields"] or {}).items():
        if isinstance(value, bool):
            said = [w for w in cited if shown[w].casefold() == name]
            if said:
                fields.append({"name": name, "word_ids": said, "yes": value})
            continue
        wanted = provenance.atoms(str(value or ""))
        ids = next(
            (
                cited[i:j]
                for i in range(len(cited))
                for j in range(i + 1, len(cited) + 1)
                if wanted and provenance.atoms(" ".join(shown[w] for w in cited[i:j])) == wanted
            ),
            None,
        )
        if ids:
            fields.append({"name": name, "word_ids": ids})
    # The words the recorded value is made of, as a text field would cite them. Two recorded facts citing the same
    # words for two rows that print the same value are pointed at a row each, as a lane would.
    made_of = next(iter(_runs(page, cited, fact["value"])), cited)
    if taken.intersection(made_of):
        elsewhere = _runs(page, [w for w, _ in page.words], fact["value"])
        made_of = next((run for run in elsewhere if not taken.intersection(run)), made_of)
        fields = [f for f in fields if not taken.intersection(f["word_ids"])]
    taken.update(made_of)
    rest = _text_field(fact["kind"], {f["name"] for f in fields})
    if rest and set(made_of) - {w for f in fields for w in f["word_ids"]}:
        fields.append({"name": rest, "word_ids": made_of})
    anchored = next((w for f in fields for w in f["word_ids"]), cited[0] if cited else None)
    if anchored is None:
        return None
    return {"kind": fact["kind"], "clinician_role": None, "entry_anchor": page.first,
            "record_anchor": page.anchor_of[anchored], "fields": fields}  # fmt: skip


class Replayed:
    endpoint = wiring.CELL_ENV["BEDROCK_ENDPOINT"]

    def __init__(self, facts: dict[int, list[dict[str, Any]]], source: str) -> None:
        self.facts, self.source = facts, source
        self.requests: list[ModelRequest] = []

    async def invoke(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        if request.task_id == "T-07s":
            return response(wiring.no_fact(request.text))
        if request.task_id != "T-07b":
            return response({})
        pages = []
        for page in wiring.pages_in(request.text):
            taken: set[str] = set()
            pointed = [p for f in self.facts.get(page.no, []) if (p := _pointed(page, f, taken))]
            pages.append(wiring.answer(page, pointed, self.source))
        return response({"pages": pages})


def _row(fact: dict[str, Any]) -> tuple[int, str, str]:
    return fact["bundle_page_no"], fact["kind"], " ".join(provenance.atoms(fact["value"]))


def _scores(found: list[dict[str, Any]], numbers: dict[int, int]) -> tuple[float, float]:
    rows = [(numbers[f["bundle_page_no"]], f["kind"], f["value"]) for f in found if f["bundle_page_no"] in numbers]
    copies = {int(d["page"]) for d in expected("duplicates.json")}
    rows = [r for r in rows if r[0] not in copies]
    wanted = [f for f in expected("facts.json") if int(f["page"]) in set(numbers.values()) - copies]
    score, count = precision(rows, wanted)
    return score, score * count / len(wanted)


async def test_the_lanes_lose_nothing_the_one_call_reading_had(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> None:
    store: FixtureStore = rekeyed_store(tmp_path / "recordings", subset_document(), subset_page_bytes())
    case = expected("case.json")

    async def read(bedrock: Any, settings: dict[str, str] | None) -> Harness:
        expert = seed.person()
        case_id = seed.case(seed.org(members={expert: "owner"}), expert, packs=LAUNCH.case_row())
        async with harness(
            admin=admin, api_db=api_db, worker_dsn=worker_dsn, auth_env=auth_env, client_for=None, storage=storage,
            expert=expert, case_id=case_id, ocr_store=store, bedrock=bedrock, names=list(case["case_names"]),
            dates_of_birth=[dt.date.fromisoformat(case["dob"])], settings=settings,
        ) as h:  # fmt: skip
            await h.upload(subset_document())
            finished = await h.drain(timeout=300)
            assert set(finished.values()) == {"done"}, finished
            return h

    before = await read(recorded_book(store), None)
    old = facts_of(before)
    by_page: dict[int, list[dict[str, Any]]] = {}
    for fact in old:
        by_page.setdefault(fact["bundle_page_no"], []).append(fact)
    numbers = {p["bundle_page_no"]: int(e["page"]) for p, e in zip(before.pages(), subset_entries(), strict=True)}

    monkeypatch.setattr("tests.repository.test_pipeline_support.AiKit", wiring.LaneKit)
    monkeypatch.setattr(lanes.HashSampler, "__call__", lambda self, purpose, rate: False)
    source = wiring.source_of(LAUNCH)
    model = Replayed(by_page, source)
    after = await read(model, wiring.lane_env(AI_EXTRACTION_BATCH_SIZE="1"))
    new = facts_of(after)

    old_precision, old_recall = _scores(old, numbers)
    new_precision, new_recall = _scores(new, numbers)
    print(f"flag off precision={old_precision:.3f} recall={old_recall:.3f} facts={len(old)}")
    print(f"flag on  precision={new_precision:.3f} recall={new_recall:.3f} facts={len(new)}")
    assert new_precision >= old_precision and new_recall >= old_recall

    words = {p["id"]: await page_words(after, p["id"]) for p in after.pages()}
    for fact in new:
        texts = {w: t for w, (t, _) in words[fact["page_id"]].items()}
        for value in (v for v in fact["fields"].values() if isinstance(v, str)):
            wanted = provenance.atoms(value)
            assert not wanted or provenance.contains_whole(provenance.atoms(" ".join(texts.values())), wanted)
        assert set(fact["word_ids"]) <= set(texts)
    recognise = default_library().combine(*LAUNCH.codes).identifier_recognisers()
    sent = [r.text for r in model.requests]
    assert sent and not identifier_leaked(sent, case, recognise), "an identifier reached the model"

    rows = admin.execute(
        "select r.report from app.page_stage_results r join app.pages p on p.id = r.page_id"
        " where p.bundle_id = (select bundle_id from app.cases where id = %s)",
        (after.case_id,),
    ).fetchall()
    figures = lane_report.summarise([r[0] for r in rows])
    assert figures["pages"] and set(figures["rates"]) == {"first_pass", "check_failure", "qa_risk", "sweep"}
