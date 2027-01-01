"""P2e: with `PIPELINE_PROGRESSIVE_READY` each page is read, compared and extracted as it arrives (ADR 0050)."""

from __future__ import annotations

import asyncio
import io
import time
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import pikepdf
import psycopg
import pytest

from app.core.ai.bedrock import ModelRequest, ModelResponse
from app.core.ai.ocr import OcrFailed, OcrPage, OcrResult, OcrWord
from app.core.contracts import page_states
from app.core.db import Database
from app.core.storage import CaseFileStorage
from app.features import pipeline
from app.features.pipeline import repo, service
from tests.repository import test_pipeline_lane_wiring as lanes_world
from tests.repository import test_pipeline_support as support
from tests.repository.test_pipeline_support import Harness, facts_of, harness, text_pdf
from tests.support.files import local_storage
from tests.support.packs import LAUNCH
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


def long_page(tag: str) -> str:
    """A page's words: one result line and enough other words to be compared for copies."""
    return f"Surgery note 12 Mar 2021 {tag} Potassium 5.9 mmol seen in clinic for review of the usual tablets"


TAGS = ("alpha", "bravo", "charlie", "delta", "echo", "foxtrot")


def scanned_pdf(count: int) -> bytes:
    """Pages with no text layer; page n is 600+n points wide, which tells the stand-in OCR which it was sent."""
    pdf = pikepdf.new()
    for n in range(1, count + 1):
        pdf.add_blank_page(page_size=(600 + n, 842))
    out = io.BytesIO()
    pdf.save(out)
    return out.getvalue()


class PageOcr:
    """Answers each scanned page from `texts`, after `before(n)`; `fail` pages are refused."""

    endpoint = support.cell().ocr_endpoint if hasattr(support.cell(), "ocr_endpoint") else "https://ocr.test"

    def __init__(self, texts: dict[int, str]) -> None:
        self.texts = texts
        self.before: Callable[[int], Any] | None = None
        self.fail: set[int] = set()

    async def analyse(self, document: bytes, model: str = "layout", *, locale: str | None = None) -> OcrResult:
        with pikepdf.open(io.BytesIO(document)) as pdf:
            n = round(float(pdf.pages[0].mediabox[2])) - 600
        if self.before is not None:
            await self.before(n)
        if n in self.fail:
            raise OcrFailed("400")
        words = tuple(
            OcrWord(f"p1w{i}", text, (10 + 40 * (i % 10), 10 + 20 * (i // 10), 45 + 40 * (i % 10),
                                      10 + 20 * (i // 10), 45 + 40 * (i % 10), 24 + 20 * (i // 10),
                                      10 + 40 * (i % 10), 24 + 20 * (i // 10)), 0.99)
            for i, text in enumerate(self.texts[n].split(), start=1)
        )  # fmt: skip
        return OcrResult(model=model, pages=(OcrPage(number=1, width=600.0, height=842.0, words=words),))


class Model(lanes_world.Model):
    """Finds the potassium result on every page it is sent; `before(request)` can hold or break a call."""

    def __init__(self) -> None:
        super().__init__(lambda lane, page: [lanes_world.result_fact(page)], lanes_world.source_of(LAUNCH))
        self.before: Callable[[ModelRequest], Any] | None = None
        self.unreadable: set[str] = set()  # pages whose text holds one of these get no usable answer

    def lane(self, request: ModelRequest) -> int:
        return next((n for n, m in lanes_world.LANE_IDS.items() if m == request.model_id), 1)

    async def invoke(self, request: ModelRequest) -> ModelResponse:
        if self.before is not None:
            await self.before(request)
        if request.task_id == "T-07b" and any(tag in request.text for tag in self.unreadable):
            self.requests.append(request)
            return lanes_world.response({"nonsense": True})
        if request.task_id == "T-07b":
            self.requests.append(request)
            pages = lanes_world.pages_in(request.text)
            legacy = [_legacy(p, self.source) for p in pages]
            if request.model_id in lanes_world.LANE_IDS.values():
                legacy = [lanes_world.answer(p, [lanes_world.result_fact(p)], self.source) for p in pages]
            return lanes_world.response({"pages": legacy})
        return await super().invoke(request)

    def asked(self, page_no: int) -> int:
        """Calls that asked about the page (its words also head the next page's prompt, so words will not do)."""
        return sum(f"=== PAGE {page_no} ===" in r.text for r in self.requests if r.task_id == "T-07b")


def _legacy(page: Any, source: str) -> dict[str, Any]:
    ids = page.find("Potassium 5.9 mmol")
    fact = {"kind": "result", "clinician_role": None, "value": "5.9", "word_ids": ids,
            "fields": {"test": "Potassium", "value": "5.9", "unit": "mmol"}}  # fmt: skip
    return {"page_no": page.no, "source_type": source, "printed_dates": [], "facts": [fact], "references_out": [],
            "availability_evidence": [], "actions_requested_of_clinician": [], "entries": []}  # fmt: skip


@dataclass
class World:
    h: Harness
    model: Model
    ocr: PageOcr
    statuses: dict[uuid.UUID, str] = field(default_factory=dict)

    async def run(self, data: bytes) -> None:
        await self.h.upload(data)
        await self.drain()

    async def drain(self) -> None:
        self.statuses = await self.h.drain(timeout=240)

    def states(self) -> dict[int, tuple[str, str | None]]:
        return {p["bundle_page_no"]: (p["state"], p["state_reason"]) for p in self.h.pages()}

    def state(self, page: int) -> str:
        return self.states().get(page, ("", None))[0]

    def case_state(self) -> str | None:
        row = self.h.admin.execute("select processing_state from app.cases where id = %s", (self.h.case_id,)).fetchone()
        assert row is not None
        return row[0]

    def facts(self) -> list[tuple[int, str, str]]:
        return sorted((f["bundle_page_no"], f["kind"], f["value"]) for f in facts_of(self.h))


Opener = Callable[..., Any]


@pytest.fixture
async def storage(auth_env: dict[str, str]) -> AsyncIterator[CaseFileStorage]:
    store = await local_storage(auth_env)
    try:
        yield store
    finally:
        await store.aclose()


@pytest.fixture
def world(
    monkeypatch: pytest.MonkeyPatch,
    admin: psycopg.Connection,
    api_db: Database,
    worker_dsn: str,
    auth_env: dict[str, str],
    seed: Seed,
    storage: CaseFileStorage,
) -> Opener:
    monkeypatch.setattr(support, "AiKit", lanes_world.LaneKit)

    @asynccontextmanager
    async def opened(
        *, flag: bool = True, lanes: bool = False, texts: dict[int, str] | None = None
    ) -> AsyncIterator[World]:
        if flag:
            monkeypatch.setenv("PIPELINE_PROGRESSIVE_READY", "1")
        else:
            monkeypatch.delenv("PIPELINE_PROGRESSIVE_READY", raising=False)
        expert = seed.person()
        case_id = seed.case(seed.org(members={expert: "owner"}), expert, packs=LAUNCH.case_row())
        model, ocr = Model(), PageOcr(texts or {})
        env = lanes_world.lane_env(AI_EXTRACTION_BATCH_SIZE="1") if lanes else None
        async with harness(
            admin=admin, api_db=api_db, worker_dsn=worker_dsn, auth_env=auth_env, client_for=None, storage=storage,
            expert=expert, case_id=case_id, bedrock=model, settings=env,
        ) as h:  # fmt: skip
            pipeline.wiring.current().ocr = ocr
            yield World(h, model, ocr)

    return opened


def texts(count: int) -> dict[int, str]:
    return {n: long_page(TAGS[n - 1]) for n in range(1, count + 1)}


def born_digital(*tags: str) -> bytes:
    return text_pdf([[long_page(t)] for t in tags])


async def until(check: Callable[[], bool], seconds: float = 30) -> None:
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline, "the condition never held"
        await asyncio.sleep(0.05)


# --- the flag ---------------------------------------------------------------------------------------


async def test_with_the_flag_off_the_steps_and_rows_are_todays(world: Opener) -> None:
    async with world(flag=False) as w:
        await w.run(born_digital("alpha", "bravo"))
        assert set(w.statuses.values()) == {"done"}
        assert w.case_state() is None
        assert {s for s, _ in w.states().values()} == {"cut"}
        assert w.facts() == [(1, "result", "5.9"), (2, "result", "5.9")]


# --- page events ------------------------------------------------------------------------------------


@pytest.mark.parametrize("lanes", [False, True])
async def test_page_1_is_checked_while_the_last_page_is_still_at_ocr(world: Opener, lanes: bool) -> None:
    async with world(texts=texts(3), lanes=lanes) as w:
        seen: list[str] = []

        async def hold(n: int) -> None:
            if n == 3:
                await until(lambda: w.state(1) == "checked")
                seen.append(w.state(3))
                seen.append(str(w.case_state()))

        w.ocr.before = hold
        await w.run(scanned_pdf(3))
        assert set(w.statuses.values()) == {"done"}, w.statuses
        assert seen[0] == "cut" and seen[1] != "ready"
        assert {s for s, _ in w.states().values()} == {"checked"}
        assert w.case_state() == "ready"


async def test_ocr_landing_in_reverse_gives_the_same_facts_copies_and_states(world: Opener) -> None:
    pages = texts(4)
    pages[3] = pages[1]  # a copy
    results = []
    for order in ((1, 2, 3, 4), (4, 3, 2, 1)):
        async with world(texts=pages) as w:
            landed: list[int] = []

            async def hold(n: int, order: tuple[int, ...] = order, landed: list[int] = landed) -> None:
                await until(lambda: len(landed) >= order.index(n))
                landed.append(n)

            w.ocr.before = hold
            await w.run(scanned_pdf(4))
            assert set(w.statuses.values()) == {"done"}, w.statuses
            ids = {p["id"]: p["bundle_page_no"] for p in w.h.pages()}
            copies = {p["bundle_page_no"]: ids[p["duplicate_of_page_id"]] for p in w.h.pages()
                      if p["duplicate_of_page_id"]}  # fmt: skip
            results.append((w.facts(), copies, w.states(), w.case_state()))
    assert results[0] == results[1]
    assert {state for state, _ in results[0][2].values()} == {"checked"} and results[0][3] == "ready"
    assert results[0][1] == {3: 1}


# --- copies -----------------------------------------------------------------------------------------


async def test_a_copy_makes_no_model_call_and_undoing_it_extracts_the_page(world: Opener) -> None:
    async with world() as w:
        await w.run(born_digital("alpha", "bravo", "alpha"))
        assert set(w.statuses.values()) == {"done"}, w.statuses
        assert (w.model.asked(1), w.model.asked(3)) == (1, 0)
        assert w.state(3) == "checked" and w.case_state() == "ready"
        assert [f[0] for f in w.facts()] == [1, 2]
        copy = w.h.pages()[2]
        version = w.h.admin.execute(
            "select duplicate_version from app.page_analysis where page_id = %s", (copy["id"],)
        ).fetchone()
        assert version is not None
        answer = await w.h.client.patch(
            f"/v1/cases/{w.h.case_id}/pages/{copy['id']}/duplicate",
            json={"action": "undo"},
            headers={"if-match": f'"{version[0]}"'},
        )
        assert answer.status_code == 200, answer.text
        await w.drain()
        assert (w.model.asked(1), w.model.asked(3)) == (1, 1)
        assert [f[0] for f in w.facts()] == [1, 2, 3]
        assert w.state(3) == "checked" and w.case_state() == "ready"


# --- claims -----------------------------------------------------------------------------------------


async def test_two_workers_cannot_both_claim_a_page(world: Opener) -> None:
    async with world() as w:
        await w.run(born_digital("alpha", "bravo"))
        ids = [p["id"] for p in w.h.pages()]
        first, second = uuid.uuid4(), uuid.uuid4()
        async with w.h.worker_db.job(w.h.case_id) as conn:
            assert set(await repo.claim_pages(conn, ids, first)) == set(ids)
        async with w.h.worker_db.job(w.h.case_id) as conn:
            assert await repo.claim_pages(conn, ids, second) == []
        async with w.h.worker_db.job(w.h.case_id) as conn:
            assert set(await repo.claim_pages(conn, ids, first)) == set(ids)  # a restart of the same job
        w.h.admin.execute("update app.pages set extract_claimed_at = now() - interval '1 hour' where id = any(%s)",
                          (ids,))  # fmt: skip
        async with w.h.worker_db.job(w.h.case_id) as conn:
            assert set(await repo.claim_pages(conn, ids, second)) == set(ids)  # a dead worker's claim lapses
        async with w.h.worker_db.job(w.h.case_id) as conn:
            await repo.release_pages(conn, ids, second)
        async with w.h.worker_db.job(w.h.case_id) as conn:
            assert set(await repo.claim_pages(conn, ids, first)) == set(ids)


# --- failures ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("lanes", [False, True])
async def test_failed_pages_do_not_hold_the_others_and_the_case_is_ready(world: Opener, lanes: bool) -> None:
    async with world(texts=texts(3), lanes=lanes) as w:
        w.ocr.fail = {2}
        w.model.unreadable = {"charlie"}
        await w.run(scanned_pdf(3))
        assert set(w.statuses.values()) == {"done"}, w.statuses
        assert w.states() == {1: ("checked", None), 2: ("failed", "ocr_failed"), 3: ("failed", "extraction_failed")}
        assert w.case_state() == "ready"


async def test_not_ready_while_the_missing_step_runs_or_after_it_fails(
    world: Opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with world() as w:
        seen: list[str | None] = []

        async def broken(ctx: Any, services: Any) -> None:
            seen.append(w.case_state())
            raise RuntimeError("synthetic")

        monkeypatch.setattr(service, "_missing_step", broken)
        await w.run(born_digital("alpha"))
        assert "failed" in w.statuses.values()
        assert seen and "ready" not in seen
        assert w.case_state() != "ready"
        assert w.state(1) == "checked"


# --- restarts ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("dies_in", ["_extract", "_duplicates"])
async def test_a_job_killed_part_way_is_finished_with_no_fact_twice(
    world: Opener, monkeypatch: pytest.MonkeyPatch, dies_in: str
) -> None:
    """Killed between words and extraction, and between extraction and the tail."""
    real = getattr(service, dies_in)
    died: list[bool] = []

    async def dies(*args: Any, **kwargs: Any) -> Any:
        if not died:
            died.append(True)
            raise RuntimeError("synthetic")
        return await real(*args, **kwargs)

    monkeypatch.setattr(service, dies_in, dies)
    async with world() as w:
        await w.run(born_digital("alpha", "bravo"))
        assert died
        assert w.facts() == [(1, "result", "5.9"), (2, "result", "5.9")]
        assert {s for s, _ in w.states().values()} == {"checked"}
        assert w.case_state() == "ready"


# --- late facts -------------------------------------------------------------------------------------


async def test_a_fact_stored_after_the_read_is_late_and_facts_stay_locked_before_it(world: Opener) -> None:
    async with world() as w:

        async def read_first(request: ModelRequest) -> None:
            if request.task_id != "T-07b" or "alpha" not in request.text:
                return
            page = w.h.pages()[0]
            # off the event loop: the insert may wait for a lock the job holds on this loop
            await asyncio.to_thread(
                w.h.admin.execute,
                "insert into app.page_reads (case_id, page_id, person_id, dwell_seconds) values (%s, %s, %s, 5)",
                (w.h.case_id, page["id"], w.h.expert),
            )

        w.model.before = read_first
        await w.run(born_digital("alpha", "bravo"))
        late = {f["bundle_page_no"]: "late" in f["needs_resolution"] for f in facts_of(w.h)}
        assert late == {1: True, 2: False}
        async with w.h.api_db.request(support_scope(w.h)) as conn:
            revision = await page_states.current_revision(conn, w.h.case_id)
        assert revision.number > 0


def support_scope(h: Harness) -> Any:
    from tests.support.db import scope_for

    return scope_for(h.expert)


# --- retry and reprocess ----------------------------------------------------------------------------


@pytest.mark.parametrize("lanes", [False, True])
async def test_retry_leaves_ready_and_comes_back(world: Opener, lanes: bool) -> None:
    async with world(lanes=lanes) as w:
        w.model.unreadable = {"bravo"}
        await w.run(born_digital("alpha", "bravo"))
        assert w.states()[2] == ("failed", "extraction_failed") and w.case_state() == "ready"
        w.model.unreadable = set()
        seen: list[str | None] = []

        async def note(request: ModelRequest) -> None:
            seen.append(w.case_state())

        w.model.before = note
        await w.h.enqueue(service.RETRY_UNREAD_PAGES)
        await w.drain()
        assert set(w.statuses.values()) == {"done"}, w.statuses
        assert seen and "ready" not in seen
        assert {s for s, _ in w.states().values()} == {"checked"}
        assert w.case_state() == "ready"


async def test_reprocess_leaves_ready_and_comes_back(world: Opener) -> None:
    async with world() as w:
        await w.run(born_digital("alpha"))
        w.h.admin.execute(
            "insert into app.case_processing (case_id, reprocess_opted_at) values (%s, now())"
            " on conflict (case_id) do update set reprocess_opted_at = now()",
            (w.h.case_id,),
        )
        seen: list[str | None] = []

        async def note(request: ModelRequest) -> None:
            seen.append(w.case_state())
            seen.append(w.state(1))

        w.model.before = note
        await w.h.enqueue(service.REPROCESS_CASE)
        await w.drain()
        assert set(w.statuses.values()) == {"done"}, w.statuses
        assert seen[:2] == ["extracting", "words_available"]
        assert w.state(1) == "checked" and w.case_state() == "ready"
