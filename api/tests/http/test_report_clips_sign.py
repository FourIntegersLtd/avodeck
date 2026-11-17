"""Slice F, clips at the final check and at signing (decision 0040, screens 17 and 18).

Final check: a placed clip that does not resolve (marker without a usable clip, picture missing or changed) is a
blocking row `clips_resolve`; a placed clip from a page the named expert has not read is a warning row `clips_read`
(outcome `warning`, listed in `warned`, never blocks). The rows appear only for a report that has placed clips.

Signing: the figures the report was signed with are frozen (clip id, picture hash, page, region; never a caption),
the picture bytes are checked once more just before the seal (409 `clip_unavailable`, nothing written), and a signed
report keeps its figures whatever happens to the clips afterwards (rule 8).
"""

from __future__ import annotations

import io
import json
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from typing import Any

import docx
import psycopg
import pytest
from fastapi import FastAPI

from app.core.ai.bedrock import ModelRequest, ModelResponse
from app.core.ai.kit import AiKit
from app.core.db import Database
from app.core.jobs import JobContext
from app.core.packs import default_library
from app.core.storage import CaseFileStorage
from app.features.report.assemble import SECTION_PURPOSE, writable_keys
from app.features.report.jobs import build_report, final_check
from app.features.report.services import ReportServices, configure
from tests.fixtures.report.clips import BLUE, add_clip, figure_line, jpeg, ref, spoil
from tests.fixtures.report.world import CRYPTO, Reads, World, app_for, build, make_ready, store_signature
from tests.support.ai import CELL_ENV, cell
from tests.support.db import ClientFor
from tests.support.files import local_storage
from tests.support.packs import BOTH, Combo
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

SIGN = {"declaration_confirmed": True}


class Answering:
    def __init__(self) -> None:
        self.endpoint = CELL_ENV["BEDROCK_ENDPOINT"]

    async def invoke(self, request: ModelRequest) -> ModelResponse:
        return ModelResponse(output={"issues": []}, input_tokens=100, output_tokens=10)


class Recording:
    """An answering model that keeps what it was sent."""

    def __init__(self) -> None:
        self.endpoint = CELL_ENV["BEDROCK_ENDPOINT"]
        self.texts: list[str] = []

    async def invoke(self, request: ModelRequest) -> ModelResponse:
        self.texts.append(request.text)
        return ModelResponse(output={"issues": []}, input_tokens=100, output_tokens=10)


@pytest.fixture(params=BOTH, ids=["launch", "fixture"])
def combo(request: pytest.FixtureRequest) -> Combo:
    combo: Combo = request.param
    return combo


@pytest.fixture
def reads() -> Reads:
    return Reads()


@pytest.fixture
async def storage(auth_env: dict[str, str]) -> AsyncIterator[CaseFileStorage]:
    store = await local_storage(auth_env)
    yield store
    await store.aclose()


@pytest.fixture
def app(api_db: Database, auth_env: dict[str, str], combo: Combo, reads: Reads, storage: CaseFileStorage) -> FastAPI:
    return app_for(api_db, auth_env, combo, reads, storage)


@pytest.fixture(autouse=True)
def services(reads: Reads, storage: CaseFileStorage) -> Iterator[None]:
    configure(ReportServices(crypto=CRYPTO, storage=storage, reads=reads, kit=AiKit(cell(), Answering())))
    yield
    configure(None)


@pytest.fixture
async def aconn(admin_dsn: str) -> AsyncIterator[psycopg.AsyncConnection]:
    async with await psycopg.AsyncConnection.connect(admin_dsn, autocommit=True) as c:
        yield c


@pytest.fixture
async def worker_db(worker_dsn: str) -> AsyncIterator[Database]:
    database = Database(worker_dsn, max_size=2)
    await database.open()
    yield database
    await database.close()


@pytest.fixture
def world(seed: Seed, admin: psycopg.Connection, combo: Combo, reads: Reads) -> World:
    w = build(seed, admin, combo, reads)
    seed.flag("clips", "person", w.expert)
    return w


@pytest.fixture
def steps(
    client_for: ClientFor, worker_db: Database, admin: psycopg.Connection, world: World
) -> dict[str, Callable[[], Any]]:
    def finished(job_id: str) -> None:
        admin.execute("update app.jobs set status = 'running' where id = %s", (job_id,))
        admin.execute("update app.jobs set status = 'done', finished_at = now() where id = %s", (job_id,))

    async def build_now() -> None:
        queued = await (await client_for(world.expert)).post(world.url("report/build"))
        assert queued.status_code == 202, queued.text
        await build_report(JobContext(worker_db, uuid.UUID(queued.json()["job_id"]), world.case, "build_report", 1))
        finished(queued.json()["job_id"])

    async def check_now() -> dict[str, Any]:
        client = await client_for(world.expert)
        queued = await client.post(world.url("report/final-check"))
        assert queued.status_code == 202, queued.text
        await final_check(JobContext(worker_db, uuid.UUID(queued.json()["job_id"]), world.case, "final_check", 1))
        finished(queued.json()["job_id"])
        latest = await client.get(world.url("report/final-check/latest"))
        assert latest.status_code == 200, latest.text
        run: dict[str, Any] = latest.json()
        return run

    return {"build": build_now, "check": check_now}


async def place(aconn: psycopg.AsyncConnection, w: World, refs: list[dict[str, Any]], *, key: str | None = None) -> str:
    """Put the clips in the first written section as the save route leaves them (one figure per ref)."""
    section = key or writable_keys(default_library().combine(*w.combo.codes))[0]
    body = "Noted as set out.\n" + "\n".join(figure_line(n) for n in range(1, len(refs) + 1))
    sealed = await CRYPTO.encrypt(aconn, w.case, body.encode(), purpose=SECTION_PURPOSE)
    await aconn.execute(
        "update app.report_section_texts set body = %s, clip_refs = %s::jsonb where case_id = %s and section = %s",
        (sealed, json.dumps(refs), w.case, section),
    )
    return section


async def prepare(
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    w: World,
    reads: Reads,
    *,
    read_all: bool = True,
) -> None:
    await make_ready(seed, admin, aconn, w, reads, read_all=read_all)
    await store_signature(storage, admin, w)


def code(resp: Any) -> str:
    return str(resp.json()["error"]["code"])


def by_key(run: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {r["key"]: r for r in run["results"]}


def newest(admin: psycopg.Connection, case: uuid.UUID) -> dict[str, Any]:
    row = admin.execute(
        "select id, status, docx_path from app.report_versions where case_id = %s order by version_no desc limit 1",
        (case,),
    ).fetchone()
    assert row is not None
    return dict(zip(("id", "status", "docx_path"), row, strict=True))


# Final check


async def test_a_report_without_clips_has_no_clip_rows(
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    world: World,
    reads: Reads,
    steps: dict[str, Callable[[], Any]],
) -> None:
    await prepare(seed, admin, aconn, storage, world, reads)
    await steps["build"]()
    run = await steps["check"]()
    assert not {"clips_resolve", "clips_read"} & set(by_key(run))
    assert run["passed"] is True and run["warned"] == [] and run["warned_count"] == 0


async def test_placed_clips_that_resolve_and_were_read_pass_both_rows(
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    world: World,
    reads: Reads,
    steps: dict[str, Callable[[], Any]],
) -> None:
    await prepare(seed, admin, aconn, storage, world, reads)
    clip = await add_clip(admin, aconn, storage, world, page=2)
    await place(aconn, world, [ref(clip, "The plan")])
    await steps["build"]()
    run = await steps["check"]()
    rows = by_key(run)
    assert rows["clips_resolve"]["outcome"] == "passed" and rows["clips_read"]["outcome"] == "passed"
    assert run["passed"] is True and run["ready"] is True and run["warned"] == []


async def test_a_clip_that_cannot_be_opened_blocks_the_report_and_says_where_to_fix_it(
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    world: World,
    reads: Reads,
    steps: dict[str, Callable[[], Any]],
) -> None:
    await prepare(seed, admin, aconn, storage, world, reads)
    good = await add_clip(admin, aconn, storage, world, page=2)
    lost = await add_clip(admin, aconn, storage, world, page=2)
    await spoil(storage, aconn, world, lost, None)
    key = await place(aconn, world, [ref(good), ref(lost)])
    await steps["build"]()
    run = await steps["check"]()
    row = by_key(run)["clips_resolve"]
    assert row["outcome"] == "failed" and row["count"] == 1
    assert row["fix"]["screen"] == "S16" and row["fix"]["item"] == key
    assert run["passed"] is False and run["ready"] is False
    stored = admin.execute(
        "select results::text from app.final_check_runs where case_id = %s", (world.case,)
    ).fetchone()
    assert stored is not None and str(lost) not in stored[0], "the run holds keys and positions, never clip ids"


async def test_a_clip_from_a_page_not_yet_read_is_a_warning_that_does_not_block(
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    world: World,
    reads: Reads,
    steps: dict[str, Callable[[], Any]],
) -> None:
    await prepare(seed, admin, aconn, storage, world, reads, read_all=False)
    clip = await add_clip(admin, aconn, storage, world, page=2)  # the page nobody has read yet
    await place(aconn, world, [ref(clip)])
    await steps["build"]()
    run = await steps["check"]()
    row = by_key(run)["clips_read"]
    assert row["outcome"] == "warning" and row["count"] == 1
    assert row["fix"] == {"screen": "S09", "item": "3"}
    assert [r["key"] for r in run["warned"]] == ["clips_read"] and run["warned_count"] == 1
    assert [r["key"] for r in run["failed"]] == ["all_pages_read"], "the warning adds no failure of its own"
    assert "clips_read" not in [r["key"] for r in run["passed_checks"]]

    reads.rows.add((world.case, world.pages[2], 3, world.expert))
    again = await steps["check"]()
    assert by_key(again)["clips_read"]["outcome"] == "passed" and again["warned"] == []
    assert again["passed"] is True


async def test_with_the_flag_off_a_marker_left_in_the_text_blocks_the_report_and_signing(
    client_for: ClientFor,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    world: World,
    reads: Reads,
    steps: dict[str, Callable[[], Any]],
) -> None:
    # Clips were placed, then the flag went off: the text keeps its marker line. A signed court report must never
    # carry it, so the final check fails and tells the expert what to do; nothing is counted as a picture that opened.
    await prepare(seed, admin, aconn, storage, world, reads)
    clip = await add_clip(admin, aconn, storage, world, page=2)
    key = await place(aconn, world, [ref(clip, "The plan")])
    admin.execute("update app.feature_flags set enabled = false where key = 'clips' and scope = 'person'")
    await steps["build"]()
    run = await steps["check"]()
    row = by_key(run)["clips_resolve"]
    assert row["outcome"] == "failed" and row["code"] == "clips_off"
    assert row["fix"] == {"screen": "S16", "item": key}
    assert (row["checked"], row["total"]) == (0, 1), "a marker that printed nothing is not a picture that opened"
    assert run["passed"] is False and run["ready"] is False
    signed = await (await client_for(world.expert)).post(world.url("report/sign"), json=SIGN)
    assert signed.status_code == 409 and code(signed) == "final_check_failed"


async def test_pictures_that_opened_are_counted_without_the_markers_that_did_not(
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    world: World,
    reads: Reads,
    steps: dict[str, Callable[[], Any]],
) -> None:
    await prepare(seed, admin, aconn, storage, world, reads)
    good = await add_clip(admin, aconn, storage, world, page=2)
    lost = await add_clip(admin, aconn, storage, world, page=2)
    await spoil(storage, aconn, world, lost, None)
    await place(aconn, world, [ref(good), ref(lost)])
    await steps["build"]()
    row = by_key(await steps["check"]())["clips_resolve"]
    assert (row["checked"], row["total"]) == (1, 2)


async def test_an_expert_figure_caption_never_reaches_a_model(
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    world: World,
    reads: Reads,
    steps: dict[str, Callable[[], Any]],
) -> None:
    # Decision 0040 section 3 (rule 1): no clip, label or caption goes to any AI task. The figure's caption is built
    # into the report as an ordinary paragraph, so the tone check must leave it out.
    spy = Recording()
    configure(ReportServices(crypto=CRYPTO, storage=storage, reads=reads, kit=AiKit(cell(), spy)))
    await prepare(seed, admin, aconn, storage, world, reads)
    clip = await add_clip(admin, aconn, storage, world, page=2)
    await place(aconn, world, [ref(clip, "Zebra caption words")])
    await steps["build"]()
    await steps["check"]()
    assert spy.texts, "the tone check ran over the expert's own text"
    sent = "\n".join(spy.texts)
    assert "Noted as set out." in sent, "the expert's own words around the figure still go"
    assert "Zebra" not in sent and "Figure" not in sent and "Exhibit" not in sent


# Signing


@pytest.fixture
async def clipped(
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    world: World,
    reads: Reads,
    steps: dict[str, Callable[[], Any]],
) -> tuple[World, list[uuid.UUID]]:
    """A case ready to sign whose first section holds two figures."""
    await prepare(seed, admin, aconn, storage, world, reads)
    one = await add_clip(admin, aconn, storage, world, page=0)
    two = await add_clip(admin, aconn, storage, world, page=1, picture=jpeg(200, 400, BLUE))
    await place(aconn, world, [ref(one, "The plan"), ref(two)])
    await steps["build"]()
    run = await steps["check"]()
    assert run["passed"] is True, [r for r in run["results"] if r["outcome"] == "failed"]
    return world, [one, two]


async def test_signing_freezes_the_figures_the_report_was_signed_with(
    client_for: ClientFor, admin: psycopg.Connection, clipped: tuple[World, list[uuid.UUID]]
) -> None:
    w, (one, two) = clipped
    client = await client_for(w.expert)
    signed = await client.post(w.url("report/sign"), json=SIGN)
    assert signed.status_code == 200, signed.text
    version = signed.json()["version"]["id"]
    resp = await client.get(w.url(f"report/versions/{version}/snapshots"))
    snapshots = {s["kind"]: s for s in resp.json()["snapshots"]}
    figures = snapshots["clips"]["content"]["figures"]
    assert [f["n"] for f in figures] == [1, 2]
    assert [f["clip_id"] for f in figures] == [str(one), str(two)]
    stored = {
        r[0]: (r[1], r[2])
        for r in admin.execute("select id, sha256, page_id from app.clips where case_id = %s", (w.case,)).fetchall()
    }
    for figure in figures:
        assert {"sha256", "page_id", "region"} <= set(figure)
        assert (figure["sha256"], uuid.UUID(figure["page_id"])) == stored[uuid.UUID(figure["clip_id"])]
        assert "caption" not in figure, "the picture is frozen, not the expert's words"
    raw = admin.execute(
        "select string_agg(encode(content, 'escape'), '') from app.report_snapshots where report_version_id = %s",
        (version,),
    ).fetchone()
    assert raw is not None and str(one) not in (raw[0] or ""), "sealed under the case key"


async def test_a_report_without_clips_freezes_no_clips_snapshot(
    client_for: ClientFor,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    world: World,
    reads: Reads,
    steps: dict[str, Callable[[], Any]],
) -> None:
    await prepare(seed, admin, aconn, storage, world, reads)
    await steps["build"]()
    assert (await steps["check"]())["passed"] is True
    client = await client_for(world.expert)
    signed = await client.post(world.url("report/sign"), json=SIGN)
    assert signed.status_code == 200, signed.text
    shown = await client.get(world.url(f"report/versions/{signed.json()['version']['id']}/snapshots"))
    assert "clips" not in {s["kind"] for s in shown.json()["snapshots"]}


@pytest.mark.parametrize("how", ["missing", "changed"])
async def test_a_picture_that_went_missing_or_changed_after_the_check_stops_the_signing(
    how: str,
    client_for: ClientFor,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    clipped: tuple[World, list[uuid.UUID]],
) -> None:
    w, (one, _) = clipped
    await spoil(storage, aconn, w, one, None if how == "missing" else jpeg(300, 150, BLUE))
    resp = await (await client_for(w.expert)).post(w.url("report/sign"), json=SIGN)
    assert resp.status_code == 409 and code(resp) == "clip_unavailable"
    assert newest(admin, w.case)["status"] == "draft"
    count = admin.execute("select count(*) from app.report_snapshots where case_id = %s", (w.case,)).fetchone()
    assert count == (0,), "nothing was written before the refusal"
    assert "clip" not in resp.text.lower().replace("clip_unavailable", ""), "the refusal names no clip"


async def test_a_clip_removed_after_the_check_still_signs_with_its_picture(
    client_for: ClientFor, admin: psycopg.Connection, clipped: tuple[World, list[uuid.UUID]]
) -> None:
    w, (one, _) = clipped
    admin.execute("update app.clips set removed_at = now() where id = %s", (one,))
    resp = await (await client_for(w.expert)).post(w.url("report/sign"), json=SIGN)
    assert resp.status_code == 200, resp.text


async def test_the_signed_files_keep_their_figures_whatever_happens_to_the_clips_after(
    client_for: ClientFor,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    clipped: tuple[World, list[uuid.UUID]],
) -> None:
    w, (one, two) = clipped
    client = await client_for(w.expert)
    signed = await client.post(w.url("report/sign"), json=SIGN)
    assert signed.status_code == 200, signed.text
    version = signed.json()["version"]["id"]
    before = (await client.get(w.url(f"report/versions/{version}/download?format=docx"))).content
    assert len(docx.Document(io.BytesIO(before)).inline_shapes) == 3, "two figures and the signature"
    await spoil(storage, aconn, w, one, None)
    admin.execute("update app.clips set removed_at = now() where id = %s", (two,))
    after = await client.get(w.url(f"report/versions/{version}/download?format=docx"))
    assert after.status_code == 200 and after.content == before


async def test_a_locked_versions_recorded_figures_cannot_be_changed(
    admin: psycopg.Connection,
    api_dsn: str,
    worker_dsn: str,
    client_for: ClientFor,
    clipped: tuple[World, list[uuid.UUID]],
) -> None:
    w, _ = clipped
    assert (await (await client_for(w.expert)).post(w.url("report/sign"), json=SIGN)).status_code == 200
    statement = "update app.report_builds set clips = '{}'::jsonb where case_id = %s"
    with admin.transaction(force_rollback=True):
        assert admin.execute(statement, (w.case,)).rowcount >= 1  # the owner login is not refused

    def through_a_definer_function(dsn: str) -> None:
        admin.execute(
            "create function app.zz_probe() returns bigint language plpgsql security definer"
            f" set search_path = '' as $$ begin {statement % repr(str(w.case))}; return 1; end $$"
        )
        try:
            with psycopg.connect(dsn, autocommit=False) as conn:
                conn.execute("select app.zz_probe()")
        finally:
            admin.execute("drop function app.zz_probe()")

    for dsn in (api_dsn, worker_dsn):
        with pytest.raises(psycopg.errors.Error) as refused:
            through_a_definer_function(dsn)
        assert refused.value.sqlstate == "AVLCK"
