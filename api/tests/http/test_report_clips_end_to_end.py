"""Clips from the reader to a signed, served report, through the real routes (decision 0040; scenario S18).

As the named expert, with the flag `clips` on: two clips are cut from two pages (one turned on the screen), one is
placed in an opinion and one in a report section through the save routes, the report is built, checked, signed and
served. Nothing is put into the database by hand except the page pictures and the read log, which stand in for
slices A and B's pipeline. All pictures are plain colour blocks; no record text appears anywhere.
"""

from __future__ import annotations

import hashlib
import io
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from datetime import date, timedelta
from typing import Any

import docx
import pikepdf
import psycopg
import pytest
from fastapi import FastAPI
from PIL import Image

from app.core.ai.bedrock import ModelRequest, ModelResponse
from app.core.ai.kit import AiKit
from app.core.contracts.document_words import page_pdf_path
from app.core.db import Database
from app.core.jobs import JobContext
from app.core.packs import default_library
from app.core.storage import CaseFileStorage
from app.features.pipeline.paths import page_image_path
from app.features.report.assemble import writable_keys
from app.features.report.jobs import build_report, final_check
from app.features.report.services import ReportServices, configure
from tests.fixtures.report.clips import add_clip, figure_line, ref
from tests.fixtures.report.world import (
    CLEAN,
    CRYPTO,
    Reads,
    World,
    app_for,
    build,
    make_ready,
    ready_refs,
    store_signature,
)
from tests.support.ai import CELL_ENV, cell
from tests.support.db import ClientFor
from tests.support.files import local_storage
from tests.support.packs import BOTH, Combo
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
SIGN = {"declaration_confirmed": True}
SERVED = {"served_on": (date.today() - timedelta(days=1)).isoformat(), "sent_via": "email"}
OPINION_CAPTION = "Plan in the first note"
SECTION_CAPTION = "Result in the second note"
WHOLE_LEFT = {"x0": 0.0, "y0": 0.0, "x1": 0.5, "y1": 0.5}
WHOLE_RIGHT = {"x0": 0.5, "y0": 0.5, "x1": 1.0, "y1": 1.0}


class Answering:
    def __init__(self) -> None:
        self.endpoint = CELL_ENV["BEDROCK_ENDPOINT"]

    async def invoke(self, request: ModelRequest) -> ModelResponse:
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
    for person in (w.expert, w.assistant, w.viewer):
        seed.flag("clips", "person", person)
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


def quarters(width: int = 400, height: int = 600) -> Image.Image:
    """A page picture of four plain colour quarters."""
    page = Image.new("RGB", (width, height))
    for box, colour in (
        ((0, 0, width // 2, height // 2), (220, 20, 20)),
        ((width // 2, 0, width, height // 2), (20, 200, 20)),
        ((0, height // 2, width // 2, height), (20, 20, 220)),
        ((width // 2, height // 2, width, height), (230, 230, 20)),
    ):
        page.paste(colour, box)
    return page


async def give_pages(
    admin: psycopg.Connection, aconn: psycopg.AsyncConnection, storage: CaseFileStorage, w: World, turned: int
) -> None:
    """What the pipeline leaves for each page: its picture and its one-page PDF, sealed under the case key. The page
    at index `turned` is turned a quarter by the expert, as the viewer's Turn button records."""
    for n, page in enumerate(w.pages):
        picture = io.BytesIO()
        quarters().save(picture, "JPEG", quality=95)
        pdf = io.BytesIO()
        quarters().save(pdf, "PDF", resolution=72.0)
        path, pdf_path = page_image_path(w.case, page), page_pdf_path(w.case, page)
        admin.execute("update app.pages set image_path = %s where id = %s", (path, page))
        await storage.put(path, await CRYPTO.encrypt(aconn, w.case, picture.getvalue(), purpose=path))
        await storage.put(pdf_path, await CRYPTO.encrypt(aconn, w.case, pdf.getvalue(), purpose=pdf_path))
        if n == turned:
            admin.execute(
                "insert into app.page_turns (page_id, degrees, person_id) values (%s, 90, %s)", (page, w.expert)
            )


def code(resp: Any) -> str:
    return str(resp.json()["error"]["code"])


def by_key(run: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {r["key"]: r for r in run["results"]}


def reading_order(data: bytes) -> list[str]:
    """Every body paragraph in order: its text, or `<picture>` for one that holds a drawing."""
    document = docx.Document(io.BytesIO(data))
    return [
        "<picture>" if any(True for _ in p.iter(W + "drawing")) else "".join(t.text or "" for t in p.iter(W + "t"))
        for p in document.element.body.iter(W + "p")
    ]


def pictures_in(data: bytes) -> list[str]:
    """The sha256 of every picture in the Word file, in document order (the signature, once signed, comes last)."""
    document = docx.Document(io.BytesIO(data))
    out = []
    for shape in document.inline_shapes:
        rid = shape._inline.graphic.graphicData.pic.blipFill.blip.embed  # noqa: SLF001
        out.append(hashlib.sha256(document.part.related_parts[rid].blob).hexdigest())
    return out


def pdf_pictures(data: bytes) -> int:
    with pikepdf.Pdf.open(io.BytesIO(data)) as pdf:
        return sum(len(page.images) for page in pdf.pages)


async def stored_file(
    admin: psycopg.Connection, storage: CaseFileStorage, aconn: psycopg.AsyncConnection, w: World, kind: str
) -> bytes:
    row = admin.execute(
        f"select {kind}_path from app.report_versions where case_id = %s order by version_no desc limit 1",  # noqa: S608
        (w.case,),
    ).fetchone()
    assert row is not None
    return await CRYPTO.decrypt(aconn, w.case, await storage.get(row[0]), purpose=row[0])


async def cut(client: Any, w: World, page_no: int, region: dict[str, float], label: str | None = None) -> Any:
    return await client.post(w.url(f"pages/{page_no}/clips"), json={"region": region, "label": label})


async def put_section(client: Any, w: World, key: str, body: str, refs: list[dict[str, Any]]) -> Any:
    """Save a section the way the screen does: read it (for its ETag), then send it back with If-Match."""
    current = await client.get(w.url(f"report/sections/{key}"))
    assert current.status_code == 200, current.text
    return await client.put(
        w.url(f"report/sections/{key}"),
        json={"body": body, "citations": [], "clip_refs": refs},
        headers={"If-Match": current.headers["etag"]},
    )


async def place_in_opinion(client: Any, admin: psycopg.Connection, w: World, clip: str, caption: str) -> Any:
    version = admin.execute("select version from app.opinions where case_id = %s", (w.case,)).fetchone()
    assert version is not None
    return await client.put(
        w.url(f"questions/{w.question}/opinion"),
        json={
            "body": f"{CLEAN}\n{figure_line(1)}",
            "citation_refs": ready_refs(w),
            "view": None,
            "provisional": False,
            "clip_refs": [ref(uuid.UUID(clip), caption)],
        },
        headers={"If-Match": f'"{version[0]}"'},
    )


async def test_two_clips_from_the_reader_to_a_signed_and_served_report(
    seed: Seed,
    client_for: ClientFor,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    world: World,
    reads: Reads,
    steps: dict[str, Callable[[], Any]],
) -> None:
    w = world
    pack = default_library().combine(*w.combo.codes)
    # Page 3 has not been read; the report's other checks are ready.
    await make_ready(seed, admin, aconn, w, reads, read_all=False)
    await store_signature(storage, admin, w)
    await give_pages(admin, aconn, storage, w, turned=0)
    expert = await client_for(w.expert)

    # 1. Two clips through the reader's route: one on the turned page 1, one on the unread page 3.
    first = await cut(expert, w, 1, WHOLE_LEFT, "Plan")
    second = await cut(expert, w, 3, WHOLE_RIGHT)
    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text
    one, two = first.json(), second.json()
    assert one["rotation"] == 90 and one["width_px"] > one["height_px"], "the turned page is cut as it was shown"
    assert two["rotation"] == 0 and two["height_px"] > two["width_px"]
    listed = {c["id"]: c["sha256"] for c in (await expert.get(w.url("clips"))).json()["clips"]}
    assert listed == {one["id"]: one["sha256"], two["id"]: two["sha256"]}
    assert (w.case, w.pages[2], 3, w.expert) not in reads.rows, "cutting a clip is not reading the page"

    # 2. One placed in the opinion (with a caption), one in the first written section, by the real save routes.
    in_opinion = await place_in_opinion(expert, admin, w, one["id"], OPINION_CAPTION)
    assert in_opinion.status_code == 200, in_opinion.text
    key = writable_keys(pack)[0]
    in_section = await put_section(
        expert,
        w,
        key,
        f"Noted as set out.\n{figure_line(1)}\nThat is all.",
        [ref(uuid.UUID(two["id"]), SECTION_CAPTION)],
    )
    assert in_section.status_code == 200, in_section.text

    # 3. Build: two inline pictures in Word and two in the PDF, numbered in the order they are printed.
    await steps["build"]()
    docx_bytes = await stored_file(admin, storage, aconn, w, "docx")
    order = reading_order(docx_bytes)
    # The wording of a figure line comes from the case's packs (rule 11), so the expected line is built from them.
    wording = pack.figure_wording()
    pages = {OPINION_CAPTION: "1", SECTION_CAPTION: "3"}
    figures = [(i, line) for i, line in enumerate(order) if any(c in line for c in pages)]
    assert order.count("<picture>") == 2 and len(figures) == 2
    for n, (_, line) in enumerate(figures, start=1):
        caption = next(c for c in pages if c in line)
        label = wording["figure_caption"].replace("<n>", str(n)).replace("<caption>", caption)
        assert line == wording["figure_page"].replace("<label>", label).replace("<page>", pages[caption]), line
    for i, _ in figures:
        assert order[i - 1] == "<picture>", "each caption sits under its picture"
    assert len(docx.Document(io.BytesIO(docx_bytes)).inline_shapes) == 2
    shas = pictures_in(docx_bytes)
    first_printed = one["sha256"] if OPINION_CAPTION in figures[0][1] else two["sha256"]
    assert shas[0] == first_printed and set(shas) == {one["sha256"], two["sha256"]}
    assert pdf_pictures(await stored_file(admin, storage, aconn, w, "pdf")) == 2

    # 4. The final check: the unread page's clip is a warning; once the page is read the warning goes.
    unread = await steps["check"]()
    rows = by_key(unread)
    assert rows["clips_resolve"]["outcome"] == "passed"
    assert rows["clips_read"]["outcome"] == "warning" and rows["clips_read"]["count"] == 1
    assert [r["key"] for r in unread["failed"]] == ["all_pages_read"], "the only blocker is the unread page itself"
    reads.rows.add((w.case, w.pages[2], 3, w.expert))
    clear = await steps["check"]()
    assert by_key(clear)["clips_read"]["outcome"] == "passed" and clear["warned"] == []
    assert clear["passed"] is True and clear["failed"] == []

    # 5. Signing needs recent MFA; then it freezes both clips.
    late = await client_for(w.expert, mfa_age=timedelta(minutes=15))
    assert code(await late.post(w.url("report/sign"), json=SIGN)) == "step_up_required"
    signed = await expert.post(w.url("report/sign"), json=SIGN)
    assert signed.status_code == 200, signed.text
    version = signed.json()["version"]["id"]
    snapshots = (await expert.get(w.url(f"report/versions/{version}/snapshots"))).json()["snapshots"]
    frozen = {s["kind"]: s for s in snapshots}["clips"]["content"]["figures"]
    assert [f["n"] for f in frozen] == [1, 2]
    assert {f["clip_id"]: f["sha256"] for f in frozen} == listed

    # 6. Served: the version cannot be changed, and removing a clip afterwards leaves the download as it was.
    assert code(await late.post(w.url(f"report/versions/{version}/serve"), json=SERVED)) == "step_up_required"
    assert (await expert.post(w.url(f"report/versions/{version}/serve"), json=SERVED)).status_code == 200
    with pytest.raises(psycopg.errors.Error) as refused:
        admin.execute("update app.report_versions set display_name = 'Changed' where id = %s", (version,))
    assert refused.value.sqlstate == "AVLCK"
    download = w.url(f"report/versions/{version}/download?format=docx")
    before = await expert.get(download)
    assert before.status_code == 200
    assert len(docx.Document(io.BytesIO(before.content)).inline_shapes) == 3, "two figures and the signature"
    gone = await expert.delete(w.url(f"clips/{one['id']}"))
    assert gone.status_code in (200, 204), gone.text
    assert one["id"] not in {c["id"] for c in (await expert.get(w.url("clips"))).json()["clips"]}
    after = await expert.get(download)
    assert after.status_code == 200 and after.content == before.content
    assert (await expert.get(w.url(f"report/versions/{version}/download?format=pdf"))).status_code == 200


async def test_another_cases_clip_is_refused_in_a_section_and_in_an_opinion(
    seed: Seed,
    client_for: ClientFor,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    world: World,
    reads: Reads,
) -> None:
    w = world
    await make_ready(seed, admin, aconn, w, reads)
    other = seed.person()
    elsewhere = seed.case(seed.org(kind="personal", members={other: "owner"}), other, status="active")
    theirs = await add_clip(
        admin, aconn, storage, w, case=elsewhere, page_id=seed.page(elsewhere, seed.document(elsewhere), 1)
    )
    expert = await client_for(w.expert)
    key = writable_keys(default_library().combine(*w.combo.codes))[0]
    section = await put_section(expert, w, key, figure_line(1), [ref(theirs)])
    assert section.status_code == 409 and code(section) == "clip_unknown"
    opinion = await place_in_opinion(expert, admin, w, str(theirs), "Not ours")
    assert opinion.status_code == 409 and code(opinion) == "clip_unknown"
    assert str(theirs) not in section.text + opinion.text


async def test_a_case_member_who_may_only_look_cannot_make_a_clip(
    client_for: ClientFor,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    world: World,
) -> None:
    w = world
    await give_pages(admin, aconn, storage, w, turned=-1)
    refused = await cut(await client_for(w.viewer), w, 1, WHOLE_LEFT)
    assert refused.status_code == 403
    assert admin.execute("select count(*) from app.clips where case_id = %s", (w.case,)).fetchone() == (0,)
    assert (await cut(await client_for(w.outsider), w, 1, WHOLE_LEFT)).status_code == 404
    assert (await cut(await client_for(w.assistant), w, 1, WHOLE_LEFT)).status_code == 201
