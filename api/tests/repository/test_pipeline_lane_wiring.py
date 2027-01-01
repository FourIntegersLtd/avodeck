"""Wiring the lanes (decision 0049, work package P1f): extraction with `PIPELINE_LANES=1`, on a scripted model.

The kit is a stand-in that resolves `lane1`/`lane2` to the lane's model (work package P1g, built beside this one).
Pages are born-digital, every identifier and name is made up, and messages name pages only (rule 6).
"""

from __future__ import annotations

import datetime as dt
import logging
import re
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import psycopg
import pytest

from app.core.ai.bedrock import ModelRequest, ModelResponse
from app.core.ai.kit import AiKit, AiTask
from app.core.db import Database
from app.core.storage import CaseFileStorage
from app.features.pipeline import lane_extract, lane_report, lanes
from tests.repository import test_pipeline_support as support
from tests.repository.test_pipeline_support import Harness, facts_of, harness, text_pdf
from tests.support.ai import CELL_ENV, NAME, mod11_number, response, spaced
from tests.support.files import local_storage
from tests.support.packs import FIXTURE, LAUNCH, Combo
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

LANE_IDS = {1: "anthropic.claude-haiku-test-v1:0", 2: "anthropic.claude-sonnet-test-v1:0"}
NUMBER = spaced(mod11_number("943476591"))


def lane_env(**more: str) -> dict[str, str]:
    env = {"PIPELINE_LANES": "1", "LANE_QA_SAMPLE_RATE": "0", "AI_EXTRACTION_BATCH_SIZE": "2"}
    for n, model in LANE_IDS.items():
        prefix = f"BEDROCK_LANE{n}_"
        env[prefix + "MODEL_ID"] = model
        numbers = {"INPUT_TPM": 10_000_000, "RPM": 1000, "CONCURRENCY": 10, "BURST": 10, "MAX_TOKENS_BATCH": 16000,
                   "MAX_TOKENS_SWEEP": 4000, "MAX_TOKENS_RETRY": 24000, "MAX_RESERVATION": 1_000_000,
                   "MAX_IN_FLIGHT": 5_000_000}  # fmt: skip
        env.update({prefix + k: str(v) for k, v in numbers.items()})
    return {**env, **more}


class LaneKit(AiKit):
    """Stands in for P1g: a lane task goes to its lane's model ID."""

    def _prepare(self, provider: str | None, task: AiTask) -> str:
        if task.model.startswith("lane"):
            return self.settings.lanes.lanes[int(task.model.removeprefix("lane"))].model_id
        return super()._prepare(provider, task)


# --- the scripted model ----------------------------------------------------------------------------

_PAGE = re.compile(r"^=== PAGE (\d+) ===$", re.MULTILINE)


@dataclass
class Page:
    """One page as it was sent: its words by ID and the anchor each one belongs to."""

    no: int
    words: list[tuple[str, str]] = field(default_factory=list)
    anchor_of: dict[str, str] = field(default_factory=dict)
    first: str = ""

    @property
    def text(self) -> str:
        return " ".join(t for _, t in self.words)

    def find(self, phrase: str, nth: int = 0) -> list[str]:
        wanted = phrase.split()
        found = [
            [w for w, _ in self.words[i : i + len(wanted)]]
            for i in range(len(self.words) - len(wanted) + 1)
            if [t for _, t in self.words[i : i + len(wanted)]] == wanted
        ]
        return found[nth]

    def fact(self, kind: str, nth: int = 0, **fields: str) -> dict[str, Any]:
        """A pointed fact whose record is the line of its first field's words."""
        cited = {name: self.find(phrase, nth) for name, phrase in fields.items()}
        anchored = next(iter(cited.values()))[-1]
        return {
            "kind": kind,
            "clinician_role": None,
            "entry_anchor": self.first,
            "record_anchor": self.anchor_of[anchored],
            "fields": [{"name": n, "word_ids": ids} for n, ids in cited.items()],
        }


def pages_in(text: str) -> list[Page]:
    parts = _PAGE.split(text.split("\n=== REGIONS ===")[0])
    blocks = [(int(parts[i]), parts[i + 1]) for i in range(1, len(parts), 2)] or [(1, text)]
    out = []
    for no, block in blocks:
        page, anchor = Page(no), ""
        for line in block.split("\n=== REGIONS ===")[0].splitlines():
            marked = line.startswith("> ")
            word_id, _, shown = line.removeprefix("> ").partition(" ")
            if not re.fullmatch(r"p\d+w\d+", word_id):
                continue
            if marked:
                anchor = word_id
                page.first = page.first or word_id
            page.anchor_of[word_id] = anchor
            if shown:
                page.words.append((word_id, shown))
        out.append(page)
    return out


def answer(page: Page, facts: list[dict[str, Any]], source: str) -> dict[str, Any]:
    return {"page_no": page.no, "source_type": source, "facts": facts, "references_out": [],
            "availability_evidence": [], "actions_requested_of_clinician": [], "entries": []}  # fmt: skip


def no_fact(text: str) -> dict[str, Any]:
    ids = [line.split(" | ")[0] for line in text.split("\n=== REGIONS ===\n")[1].splitlines()]
    return {"regions": [{"candidate_id": i, "has_fact": False, "kind": None, "entry_anchor": None,
                         "record_anchor": None, "fields": []} for i in ids]}  # fmt: skip


Script = Callable[[int, Page], list[dict[str, Any]]]
Sweep = Callable[[int, str], dict[str, Any]]


class Model:
    """Answers a lane's page call from `script(lane, page)` and its region question from `sweep(lane, text)`."""

    endpoint = CELL_ENV["BEDROCK_ENDPOINT"]

    def __init__(self, script: Script, source: str, sweep: Sweep | None = None) -> None:
        self.script, self.source = script, source
        self.sweep = sweep or (lambda lane, text: no_fact(text))
        self.requests: list[ModelRequest] = []

    def lane(self, request: ModelRequest) -> int:
        return next(n for n, model in LANE_IDS.items() if model == request.model_id)

    def calls(self, lane: int, task: str = "T-07b") -> list[ModelRequest]:
        return [r for r in self.requests if r.task_id == task and r.model_id == LANE_IDS[lane]]

    async def invoke(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        if request.task_id == "T-07s":
            return response(self.sweep(self.lane(request), request.text))
        if request.task_id != "T-07b":
            return response({})
        pages = pages_in(request.text)
        return response({"pages": [answer(p, self.script(self.lane(request), p), self.source) for p in pages]})


# --- the world -------------------------------------------------------------------------------------


@pytest.fixture
async def storage(auth_env: dict[str, str]) -> AsyncIterator[CaseFileStorage]:
    store = await local_storage(auth_env)
    try:
        yield store
    finally:
        await store.aclose()


@pytest.fixture(autouse=True)
def lane_kit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(support, "AiKit", LaneKit)
    monkeypatch.setattr(lanes.HashSampler, "__call__", lambda self, purpose, rate: False)  # no random second looks


Opener = Callable[..., Any]


@pytest.fixture
def world(
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> Opener:
    @asynccontextmanager
    async def opened(
        model: Any,
        lines: list[list[str]],
        combo: Combo = LAUNCH,
        settings: Mapping[str, str] | None = None,
        names: list[str] | None = None,
    ) -> AsyncIterator[Harness]:
        expert = seed.person()
        case_id = seed.case(seed.org(members={expert: "owner"}), expert, packs=combo.case_row())
        env = lane_env() if settings is None else dict(settings)
        async with harness(
            admin=admin, api_db=api_db, worker_dsn=worker_dsn, auth_env=auth_env, client_for=None, storage=storage,
            expert=expert, case_id=case_id, bedrock=model, names=names or [], dates_of_birth=[dt.date(1961, 2, 3)],
            batch_size=env.get("AI_EXTRACTION_BATCH_SIZE", "1"), settings=env,
        ) as h:  # fmt: skip
            await h.upload(text_pdf(lines))
            finished = await h.drain(timeout=300)
            assert set(finished.values()) == {"done"}, finished
            yield h

    return opened


def rows(h: Harness, sql: str, *params: Any) -> list[dict[str, Any]]:
    return h.admin.cursor(row_factory=psycopg.rows.dict_row).execute(sql, params).fetchall()


def reports(h: Harness, page: int | None = None) -> list[dict[str, Any]]:
    found = rows(
        h,
        "select p.bundle_page_no, r.*, r.reasons::text[] as reasons, r.reason_groups::text[] as reason_groups,"
        " r.action::text as action from app.page_stage_results r join app.pages p on p.id = r.page_id"
        " where p.bundle_id = (select bundle_id from app.cases where id = %s)"
        " order by p.bundle_page_no, r.stage_version",
        h.case_id,
    )
    return lane_report.from_rows([r for r in found if page is None or r["bundle_page_no"] == page])


def reasons(report: Mapping[str, Any]) -> set[str]:
    return {code for lane in report["lanes"] for code in lane["reasons"]}


async def again(h: Harness) -> None:
    """The case's pages are read again."""
    h.admin.execute(
        "update app.page_analysis set extracted_at = null where bundle_id ="
        " (select bundle_id from app.cases where id = %s)",
        (h.case_id,),
    )
    async with h.worker_db.job(h.case_id) as conn:
        await h.registry.enqueue(conn, h.case_id, "process_bundle")
    finished = await h.drain(timeout=300)
    assert set(finished.values()) == {"done"}, finished


RESULT = ["Surgery note 12 Mar 2021", "Potassium 5.9 mmol"]
RX = ["Surgery note 12 Mar 2021", "Amlodipine 5 mg daily", "Amlodipine 5 mg daily"]


def result_fact(page: Page) -> dict[str, Any]:
    return page.fact("result", test="Potassium", value="5.9", unit="mmol")


def source_of(combo: Combo) -> str:
    from app.core.packs import default_library

    return str(default_library().combine(*combo.codes).source_types()[0]["key"])


def model_of(script: Script, combo: Combo = LAUNCH, sweep: Sweep | None = None) -> Model:
    return Model(script, source_of(combo), sweep)


# --- the tests -------------------------------------------------------------------------------------


async def test_with_the_flag_off_nothing_goes_to_a_lane(world: Opener) -> None:
    model = model_of(lambda lane, page: [])
    asked: list[str] = []

    async def invoke(request: ModelRequest) -> ModelResponse:
        asked.append(str(request.task_id))
        assert request.model_id not in LANE_IDS.values()
        return response({"pages": [answer(p, [], model.source) for p in pages_in(request.text)]})

    model.invoke = invoke  # type: ignore[method-assign]
    async with world(model, [RESULT], settings={"AI_EXTRACTION_BATCH_SIZE": "1"}) as h:
        assert "T-07s" not in asked and "T-07b" in asked
        assert reports(h) == []
        assert rows(h, "select 1 from app.stage_timings where case_id = %s and stage like 'lane%%'", h.case_id) == []


async def test_a_page_that_passes_lane_1_makes_no_lane_2_call(world: Opener) -> None:
    model = model_of(lambda lane, page: [result_fact(page)])
    async with world(model, [RESULT]) as h:
        assert model.calls(1) and not model.calls(2)
        (fact,) = facts_of(h)
        assert fact["model_id"] == LANE_IDS[1]
        assert fact["occurrence_id"] and fact["entry_anchor"]
        assert set(fact["field_word_ids"]) == {"test", "value", "unit"}
        assert fact["answer_ids"] and fact["status"] == "suggested" and fact["needs_resolution"] == []
        assert fact["fields"]["value"] == "5.9"
        (report,) = reports(h)
        assert (report["lane_reached"], reasons(report)) == (1, set())
        stages = {r["stage"] for r in rows(h, "select stage from app.stage_timings where case_id = %s", h.case_id)}
        assert "lane1" in stages
        assert rows(h, "select 1 from app.processing_revisions where case_id = %s", h.case_id)
        assert (
            rows(
                h,
                "select state from app.pages where bundle_id = (select bundle_id from app.cases where id = %s)",
                h.case_id,
            )[0]["state"]
            == "extracted"
        )


def _bad_words(page: Page) -> list[dict[str, Any]]:
    fact = result_fact(page)
    fact["fields"][1]["word_ids"] = ["p9w999"]
    return [fact]


def _incomplete(page: Page) -> list[dict[str, Any]]:
    return [page.fact("result", test="Potassium")]


@pytest.mark.parametrize("bad,code", [(_bad_words, "rejected_share"), (_incomplete, "rejected_share")])
async def test_a_failed_check_sends_the_page_to_lane_2(
    world: Opener, bad: Callable[[Page], list[dict[str, Any]]], code: str
) -> None:
    model = model_of(lambda lane, page: bad(page) if lane == 1 else [result_fact(page)])
    async with world(model, [RESULT]) as h:
        assert model.calls(2)
        (report,) = reports(h)
        assert code in reasons(report) and report["lane_reached"] == 2
        assert any(f["fields"].get("value") == "5.9" for f in facts_of(h))


class Broken(Model):
    """Lane 1 fails in one way for pages holding `only`; other calls answer from the script."""

    def __init__(self, how: str, only: str, script: Script, source: str, lanes_: tuple[int, ...] = (1,)) -> None:
        super().__init__(script, source)
        self.how, self.only, self.broken = how, only, lanes_

    async def invoke(self, request: ModelRequest) -> ModelResponse:
        if request.task_id == "T-07b" and self.lane(request) in self.broken and self.only in request.text:
            self.requests.append(request)
            if self.how == "error":
                raise RuntimeError("made-up failure")
            tokens = request.max_tokens if self.how == "truncated" else 10
            return response({"pages": "no"}, output_tokens=tokens)
        return await super().invoke(request)


@pytest.mark.parametrize("how,code", [("schema", "schema"), ("truncated", "truncated"), ("error", "provider_error")])
async def test_a_lane_1_call_that_fails_sends_the_page_to_lane_2(world: Opener, how: str, code: str) -> None:
    model = Broken(how, "Potassium", lambda lane, page: [result_fact(page)], source_of(LAUNCH))
    async with world(model, [RESULT]) as h:
        (report,) = reports(h)
        assert code in reasons(report)
        assert [f["model_id"] for f in facts_of(h)] == [LANE_IDS[2]]


TESTS = ("Sodium", "Chloride", "Calcium", "Glucose", "Albumin", "Ferritin", "Folate", "Lithium", "Magnesium")


async def test_one_refusal_in_ten_is_accepted_recorded_and_left_to_the_sweep(world: Opener) -> None:
    lines = [["Surgery note 12 Mar 2021", *(f"{name} 5.9 mmol" for name in TESTS), "Urea 7.1 mmol"]]

    def script(lane: int, page: Page) -> list[dict[str, Any]]:
        kept = []
        for n, name in enumerate(TESTS):  # every line prints the same value, so each is found by its place
            fact = page.fact("result", test=name)
            fact["fields"] += [
                {"name": f, "word_ids": page.find(t, n)} for f, t in (("value", "5.9"), ("unit", "mmol"))
            ]
            kept.append(fact)
        refused = page.fact("result", test="Urea", value="7.1", unit="mmol")
        return [*kept, {**refused, "record_anchor": "p9w999"}]

    model = model_of(script)
    async with world(model, lines) as h:
        (report,) = reports(h)
        assert set(report["lanes"][0]["reasons"]) <= {"risk"}  # the pack samples results at random
        assert len(facts_of(h)) >= len(TESTS)
        assert any("Urea" in r.text for r in model.calls(1, "T-07s"))
        (row,) = rows(
            h,
            "select a.refusal_codes from app.page_analysis a where a.bundle_id ="
            " (select bundle_id from app.cases where id = %s)",
            h.case_id,
        )
        if report["lane_reached"] == 1:
            assert row["refusal_codes"] == ["anchor_not_offered"]


async def test_lane_2_finding_fewer_facts_loses_nothing(world: Opener) -> None:
    def script(lane: int, page: Page) -> list[dict[str, Any]]:
        return [result_fact(page), _bad_words(page)[0]] if lane == 1 else []

    model = model_of(script)
    async with world(model, [RESULT]) as h:
        assert model.calls(2)
        assert [f["fields"].get("value") for f in facts_of(h) if f["fields"].get("value")] == ["5.9"]


async def test_lanes_that_disagree_keep_both_values_as_a_conflict(world: Opener) -> None:
    # A quantity is not one of a prescription's identity fields (the pack's), so two readings of it are one record.
    def script(lane: int, page: Page) -> list[dict[str, Any]]:
        fact = page.fact("prescription", drug="Amlodipine", dose="5 mg", quantity="28" if lane == 1 else "56")
        unknown = {**fact, "fields": [{"name": "drug", "word_ids": ["p9w999"]}]}
        return [fact, unknown] if lane == 1 else [fact]

    async with world(model_of(script), [["Surgery note 12 Mar 2021", "Amlodipine 5 mg 28 or 56"]]) as h:
        (fact,) = [f for f in facts_of(h) if f["fields"]]  # the refused reading keeps its line, as `point` does
        assert "conflict" in fact["needs_resolution"]
        assert len(fact["conflict_word_ids"]["quantity"]) == 2 and fact["fields"]["quantity"] == "28"


def _pointing(lane: int, text: str) -> dict[str, Any]:
    """Lane 1 points at a region with words the server refuses; lane 2 says the same."""
    page = pages_in(text)[0]
    found = no_fact(text)
    region = found["regions"][0]
    first = page.words[0][0]  # the region question shows no anchor marks
    region.update(  # the words are said to be written in the date line: the server refuses the anchor
        has_fact=True, kind="result", entry_anchor=first, record_anchor=first,
        fields=[{"name": "test", "word_ids": page.find("Sodium")}],
    )  # fmt: skip
    return found


async def test_a_region_the_server_refuses_stays_open_reaches_lane_2_and_is_stored(world: Opener) -> None:
    lines = [["Surgery note 12 Mar 2021", "Sodium 141 mmol"]]
    model = model_of(lambda lane, page: [], sweep=_pointing)
    async with world(model, lines) as h:
        assert model.calls(1, "T-07s") and model.calls(2, "T-07s")
        regions = rows(
            h,
            "select r.reason, r.word_ids from app.page_regions r join app.pages p on p.id = r.page_id"
            " where p.bundle_id = (select bundle_id from app.cases where id = %s) and r.superseded_at is null",
            h.case_id,
        )
        assert regions and {r["reason"] for r in regions} & {"unresolved_after_escalation", "not_asked"}
        logged = rows(h, "select model_id from app.ai_calls where case_id = %s and task_id = 'T-07s'", h.case_id)
        assert {r["model_id"] for r in logged} == set(LANE_IDS.values())


async def test_no_identifier_reaches_a_prompt_a_log_or_a_stored_value(
    world: Opener, caplog: pytest.LogCaptureFixture
) -> None:
    surname = NAME.split()[-1]
    lines = [[f"Patient {NAME} NHS {NUMBER}", "Mrs Pemberton-Vale potassium 5.9 mmol", "Potassium 5.9 mmol"]]
    model = model_of(lambda lane, page: [result_fact(page)])
    caplog.set_level(logging.DEBUG)
    async with world(model, lines, names=[NAME]) as h:
        sent = " ".join(r.text for r in model.requests)
        digits = NUMBER.replace(" ", "")
        assert model.requests and surname not in sent and NUMBER not in sent and digits not in sent
        assert surname not in caplog.text and NUMBER not in caplog.text
        stored = " ".join(f"{f['fields']}" for f in facts_of(h))
        assert NUMBER.split()[1] not in stored and digits not in stored


async def test_reading_a_page_twice_gives_the_same_rows_and_an_edit_survives(
    world: Opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = model_of(lambda lane, page: [result_fact(page)])

    def stored(h: Harness) -> list[tuple[Any, ...]]:
        return sorted((f["id"], f["kind"], str(f["fields"]), tuple(f["word_ids"]), f["status"]) for f in facts_of(h))

    async with world(model, [RESULT]) as h:
        first = stored(h)
        await again(h)
        assert stored(h) == first and len(reports(h)) == 1
        h.admin.execute("update app.facts set status = 'edited' where case_id = %s", (h.case_id,))
        edited = stored(h)
        monkeypatch.setattr(lane_extract, "STAGE_VERSION", lane_extract.STAGE_VERSION + 1)
        await again(h)
        assert stored(h) == edited and len(reports(h)) == 2


async def test_two_identical_prescriptions_on_two_rows_are_two_facts(world: Opener) -> None:
    def script(lane: int, page: Page) -> list[dict[str, Any]]:
        return [page.fact("prescription", nth=n, drug="Amlodipine", dose="5 mg") for n in (0, 1)]

    async with world(model_of(script), [RX]) as h:
        found = facts_of(h)
        assert len(found) == 2 and len({f["occurrence_id"] for f in found}) == 2


async def test_a_page_both_lanes_fail_on_leaves_the_others_finished(world: Opener) -> None:
    bad = ["Surgery note 12 Mar 2021", "Chloride 101 mmol"]
    model = Broken("error", "Chloride", lambda lane, page: [result_fact(page)], source_of(LAUNCH), lanes_=(1, 2))
    async with world(model, [RESULT, bad]) as h:
        found = rows(
            h,
            "select p.bundle_page_no, p.state, a.needs_human, a.reason from app.pages p"
            " join app.page_analysis a on a.page_id = p.id"
            " where p.bundle_id = (select bundle_id from app.cases where id = %s)"
            " order by 1",
            h.case_id,
        )
        assert [(r["state"], r["needs_human"]) for r in found] == [("extracted", False), ("failed", True)]
        assert found[1]["reason"] == "invalid_output"
        assert [f["bundle_page_no"] for f in facts_of(h)] == [found[0]["bundle_page_no"]]
        assert any(r["failed"] for r in reports(h))


async def test_the_flow_runs_under_the_fixture_packs(world: Opener) -> None:
    def script(lane: int, page: Page) -> list[dict[str, Any]]:
        return [page.fact("measurement", name="zzname", value="12", unit="zzresultunit")]

    model = model_of(script, FIXTURE)
    async with world(model, [["zz note", "zzname 12 zzresultunit"]], combo=FIXTURE) as h:
        (fact,) = facts_of(h)
        assert fact["kind"] == "measurement" and fact["model_id"] == LANE_IDS[1]
        assert lane_report.summarise(reports(h))["pages"] == 1


async def test_a_cover_sheet_goes_to_no_model(world: Opener) -> None:
    model = model_of(lambda lane, page: [])
    async with world(model, [["Confidential", "Printed by"]]) as h:
        assert all(r.task_id != "T-07b" for r in model.requests)
        (report,) = reports(h)
        assert report["lane_reached"] == 0
