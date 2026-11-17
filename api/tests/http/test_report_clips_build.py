"""Slice F, clips as figures in the built report (decision 0040, screens 16 and 17).

A clip placed in a report section prints as a numbered figure at its marker: the picture, then a caption "Figure n"
with the expert's own words and the page it came from. Figures are numbered 1..k in document order across the whole
report; reports without clips are built exactly as before. The picture is no wider than the text and no taller than
60% of the page body, and at most its natural size (300 dpi). A marker that does not resolve, or a picture that cannot
be opened or no longer matches its hash, prints `[?]` and is recorded as unresolved for the final check; it never
prints a wrong picture. With the flag `clips` off the text is left as it is and nothing is looked up.
"""

from __future__ import annotations

import io
import uuid
from collections.abc import AsyncIterator, Iterator
from typing import Any

import docx
import pikepdf
import psycopg
import pypdfium2
import pytest
from fastapi import FastAPI

from app.core.db import Database
from app.core.jobs import JobContext
from app.core.packs import default_library
from app.core.storage import CaseFileStorage
from app.features.report.assemble import SECTION_PURPOSE
from app.features.report.jobs import build_report
from app.features.report.services import ReportServices, configure
from tests.fixtures.report.clips import (
    BLUE,
    add_clip,
    caption,
    figure_line,
    figure_words,
    fill,
    is_caption,
    jpeg,
    ref,
    spoil,
)
from tests.fixtures.report.world import (
    CRYPTO,
    Reads,
    World,
    app_for,
    body_paragraphs,
    build,
    cite,
    save_template,
    template_mapping,
)
from tests.support.db import ClientFor
from tests.support.files import local_storage
from tests.support.packs import BOTH, Combo
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
EMU_PER_INCH = 914400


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
    configure(ReportServices(crypto=CRYPTO, storage=storage, reads=reads))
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


def two_sections(combo: Combo) -> tuple[str, str]:
    from app.features.report.assemble import writable_keys

    keys = writable_keys(default_library().combine(*combo.codes))
    return keys[0], keys[1]


async def put_section(
    client_for: ClientFor, w: World, key: str, body: str, refs: list[dict[str, Any]], citations: list[Any] | None = None
) -> None:
    saved = await (await client_for(w.expert)).put(
        w.url(f"report/sections/{key}"), json={"body": body, "citations": citations or [], "clip_refs": refs}
    )
    assert saved.status_code == 200, saved.text


async def build_now(client_for: ClientFor, worker_db: Database, admin: psycopg.Connection, w: World) -> None:
    queued = await (await client_for(w.expert)).post(w.url("report/build"))
    assert queued.status_code == 202, queued.text
    job = queued.json()["job_id"]
    await build_report(JobContext(worker_db, uuid.UUID(job), w.case, "build_report", 1))
    admin.execute("update app.jobs set status = 'running' where id = %s", (job,))
    admin.execute("update app.jobs set status = 'done', finished_at = now() where id = %s", (job,))


async def latest(
    admin: psycopg.Connection, storage: CaseFileStorage, aconn: psycopg.AsyncConnection, w: World, kind: str
) -> bytes:
    row = admin.execute(
        f"select {kind}_path from app.report_versions where case_id = %s order by version_no desc limit 1",  # noqa: S608
        (w.case,),
    ).fetchone()
    assert row is not None
    return await CRYPTO.decrypt(aconn, w.case, await storage.get(row[0]), purpose=row[0])


def reading_order(data: bytes) -> list[str]:
    """Every body paragraph in order: its text, or `<picture>` for one that holds a drawing."""
    document = docx.Document(io.BytesIO(data))
    out = []
    for p in document.element.body.iter(W + "p"):
        if any(True for _ in p.iter(W + "drawing")):
            out.append("<picture>")
        else:
            out.append("".join(t.text or "" for t in p.iter(W + "t")))
    return out


def pdf_pictures(data: bytes) -> int:
    with pikepdf.Pdf.open(io.BytesIO(data)) as pdf:
        return sum(len(page.images) for page in pdf.pages)


def pdf_text(data: bytes) -> str:
    pdf = pypdfium2.PdfDocument(data)
    try:
        return "\n".join(page.get_textpage().get_text_range() for page in pdf)
    finally:
        pdf.close()


async def test_a_placed_clip_prints_as_a_numbered_figure_with_its_caption_in_word_and_pdf(
    client_for: ClientFor,
    worker_db: Database,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    world: World,
) -> None:
    key, _ = two_sections(world.combo)
    one = await add_clip(admin, aconn, storage, world)
    two = await add_clip(
        admin, aconn, storage, world, page=1, picture=jpeg(colour=BLUE)
    )  # PDF keeps one copy of equal pictures
    body = f"Before the picture.\n{figure_line(1)}\nBetween.\n\n{figure_line(2)}\nAfter."
    await put_section(client_for, world, key, body, [ref(one, "The plan"), ref(two)])
    await build_now(client_for, worker_db, admin, world)

    docx_bytes = await latest(admin, storage, aconn, world, "docx")
    order = reading_order(docx_bytes)
    start = order.index("Before the picture.")
    assert order[start : start + 6] == [
        "Before the picture.",
        "<picture>",
        caption(world.combo, 1, 1, "The plan"),
        "Between.",
        "<picture>",
        caption(world.combo, 2, 2),
    ]
    assert order[start + 6] == "After."
    assert len(docx.Document(io.BytesIO(docx_bytes)).inline_shapes) == 2

    pdf_bytes = await latest(admin, storage, aconn, world, "pdf")
    assert pdf_pictures(pdf_bytes) == 2
    text = pdf_text(pdf_bytes)
    assert caption(world.combo, 1, 1, "The plan") in text and caption(world.combo, 2, 2) in text


async def test_the_picture_stays_with_its_caption_in_word_and_pdf(
    client_for: ClientFor,
    worker_db: Database,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    world: World,
) -> None:
    key, _ = two_sections(world.combo)
    one = await add_clip(admin, aconn, storage, world)
    await put_section(client_for, world, key, figure_line(1), [ref(one, "The plan")])
    await build_now(client_for, worker_db, admin, world)
    document = docx.Document(io.BytesIO(await latest(admin, storage, aconn, world, "docx")))
    holders = [p for p in document.element.body.iter(W + "p") if any(True for _ in p.iter(W + "drawing"))]
    assert len(holders) == 1
    assert holders[0].find(f"{W}pPr/{W}keepNext") is not None, "the picture's paragraph is kept with the caption"
    # In the PDF the picture and its caption share a page: the caption's text is on the page that holds the picture.
    with pikepdf.Pdf.open(io.BytesIO(await latest(admin, storage, aconn, world, "pdf"))) as pdf:
        with_picture = [n for n, page in enumerate(pdf.pages) if len(page.images)]
    reader = pypdfium2.PdfDocument(await latest(admin, storage, aconn, world, "pdf"))
    try:
        assert (
            fill(figure_words(world.combo)["figure_caption"], n=1, caption="The plan")
            in reader[with_picture[0]].get_textpage().get_text_range()
        )
    finally:
        reader.close()


async def test_figures_are_numbered_in_document_order_across_sections_and_citations_keep_their_numbers(
    client_for: ClientFor,
    worker_db: Database,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    world: World,
) -> None:
    first, second = two_sections(world.combo)
    a = await add_clip(admin, aconn, storage, world)
    b = await add_clip(admin, aconn, storage, world, page=1)
    await put_section(
        client_for,
        world,
        first,
        f"Seen [[cite:1]].\n{figure_line(1)}",
        [ref(a)],
        [cite(world.plan, world.pages[0], "review 3/52")],
    )
    await put_section(
        client_for,
        world,
        second,
        f"Result [[cite:1]].\n{figure_line(1)}",
        [ref(b)],
        [cite(world.result, world.pages[1], "Ferritin 9")],
    )
    await build_now(client_for, worker_db, admin, world)
    text = reading_order(await latest(admin, storage, aconn, world, "docx"))
    captions = [t for t in text if is_caption(world.combo, t)]
    assert captions == [caption(world.combo, 1, 1), caption(world.combo, 2, 2)], (
        "one run of numbers, not one per section"
    )
    assert any("[p.1]" in t for t in text) and any("[p.2]" in t for t in text)
    cites = admin.execute(
        "select c.cite_no from app.citations c join app.report_versions v on v.id = c.report_version_id"
        " where v.case_id = %s order by c.cite_no",
        (world.case,),
    ).fetchall()
    assert [c[0] for c in cites] == list(range(1, len(cites) + 1)) and len(cites) >= 2


async def test_a_report_without_clips_is_built_as_before(
    client_for: ClientFor,
    worker_db: Database,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    world: World,
) -> None:
    key, _ = two_sections(world.combo)
    await put_section(client_for, world, key, "Plain words about the plan.", [])
    await build_now(client_for, worker_db, admin, world)
    with_flag = reading_order(await latest(admin, storage, aconn, world, "docx"))
    admin.execute("update app.feature_flags set enabled = false where key = 'clips' and scope = 'person'")
    await build_now(client_for, worker_db, admin, world)
    without_flag = reading_order(await latest(admin, storage, aconn, world, "docx"))
    assert with_flag == without_flag
    assert not any(is_caption(world.combo, t) or t == "<picture>" for t in with_flag)
    assert len(docx.Document(io.BytesIO(await latest(admin, storage, aconn, world, "docx"))).inline_shapes) == 0
    built = admin.execute(
        "select clips from app.report_builds b join app.report_versions v on v.id = b.report_version_id"
        " where v.case_id = %s order by v.version_no",
        (world.case,),
    ).fetchall()
    assert [b[0] for b in built] == [{"figures": [], "unresolved": []}] * 2


async def test_with_the_flag_off_no_picture_is_looked_up_and_no_marker_is_printed(
    client_for: ClientFor,
    worker_db: Database,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    world: World,
) -> None:
    # The first version of this test expected the marker to stay in the text "as it always did". That is wrong: a
    # signed court report must never contain a raw `[[clip:n]]`, so the line is recorded as unresolved (which blocks
    # signing at the final check) and prints `[?]`, with no picture looked up.
    key, _ = two_sections(world.combo)
    one = await add_clip(admin, aconn, storage, world)
    await put_section(client_for, world, key, f"Words.\n{figure_line(1)}", [ref(one)])
    admin.execute("update app.feature_flags set enabled = false where key = 'clips' and scope = 'person'")
    await build_now(client_for, worker_db, admin, world)
    data = await latest(admin, storage, aconn, world, "docx")
    assert len(docx.Document(io.BytesIO(data)).inline_shapes) == 0
    text = reading_order(data)
    assert not any("[[clip:" in t for t in text), "no raw marker in the Word file"
    assert "[?]" in text
    pdf = await latest(admin, storage, aconn, world, "pdf")
    assert pdf_pictures(pdf) == 0 and "[[clip:" not in pdf_text(pdf), "no raw marker in the PDF"
    built = admin.execute(
        "select clips from app.report_builds b join app.report_versions v on v.id = b.report_version_id"
        " where v.case_id = %s",
        (world.case,),
    ).fetchone()
    assert built is not None
    assert built[0]["figures"] == []
    assert [(u["section"], u["marker"], u["reason"]) for u in built[0]["unresolved"]] == [(key, 1, "off")]


async def test_a_marker_with_no_clip_and_a_picture_that_cannot_be_used_print_a_question_mark_and_are_recorded(
    client_for: ClientFor,
    worker_db: Database,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    world: World,
) -> None:
    first, second = two_sections(world.combo)
    lost = await add_clip(admin, aconn, storage, world, store=False)
    changed = await add_clip(admin, aconn, storage, world, page=1)
    await spoil(storage, aconn, world, changed, jpeg(300, 150, BLUE))
    fine = await add_clip(admin, aconn, storage, world, page=1)
    body = f"{figure_line(1)}\n{figure_line(2)}\n{figure_line(3)}"
    await put_section(client_for, world, first, body, [ref(lost), ref(changed), ref(fine)])
    # A marker with no ref cannot be saved through the API; as if saved some other way (an older save), it is a row.
    sealed = await CRYPTO.encrypt(aconn, world.case, b"Words.\n[[clip:1]]", purpose=SECTION_PURPOSE)
    await aconn.execute(
        "insert into app.report_section_texts (case_id, section, body, clip_refs) values (%s, %s, %s, '[]')",
        (world.case, second, sealed),
    )
    await build_now(client_for, worker_db, admin, world)

    data = await latest(admin, storage, aconn, world, "docx")
    order = reading_order(data)
    assert order.count("[?]") == 3, "each marker that cannot be used prints a question mark, not a picture"
    assert len(docx.Document(io.BytesIO(data)).inline_shapes) == 1, "only the picture that is what was saved"
    assert caption(world.combo, 1, 2) in order, "the one figure that printed is Figure 1: numbers count printed figures"
    built = admin.execute(
        "select clips from app.report_builds b join app.report_versions v on v.id = b.report_version_id"
        " where v.case_id = %s",
        (world.case,),
    ).fetchone()
    assert built is not None
    assert [f["clip_id"] for f in built[0]["figures"]] == [str(fine)]
    assert sorted((u["section"], u["marker"]) for u in built[0]["unresolved"]) == sorted(
        [(first, 1), (first, 2), (second, 1)]
    )
    assert all(
        set(u) == {"section", "question_id", "marker", "reason"} and u["reason"] == "missing"
        for u in built[0]["unresolved"]
    ), "places and a reason code, never words"


async def test_the_build_records_each_figure_with_what_signing_will_check(
    client_for: ClientFor,
    worker_db: Database,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    world: World,
) -> None:
    key, _ = two_sections(world.combo)
    picture = jpeg(300, 150)
    one = await add_clip(admin, aconn, storage, world, picture=picture, page=1)
    await put_section(client_for, world, key, figure_line(1), [ref(one, "A caption of the expert's own")])
    await build_now(client_for, worker_db, admin, world)
    built = admin.execute(
        "select clips::text, clips from app.report_builds b join app.report_versions v on v.id = b.report_version_id"
        " where v.case_id = %s",
        (world.case,),
    ).fetchone()
    assert built is not None
    [figure] = built[1]["figures"]
    import hashlib

    assert figure == {
        "n": 1,
        "para_no": 1,  # the paragraph the figure's line is stored as, so no caption reaches an AI task (0040)
        "clip_id": str(one),
        "sha256": hashlib.sha256(picture).hexdigest(),
        "page_id": str(world.pages[1]),
        "region": pytest.approx([0.1, 0.1, 0.6, 0.4]),
        "section": key,
        "question_id": None,
    }
    assert "caption" not in built[0], "the expert's words about a record are not kept in the open"


async def test_pictures_are_no_wider_than_the_text_no_taller_than_the_page_and_never_blown_up(
    client_for: ClientFor,
    worker_db: Database,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    world: World,
) -> None:
    key, _ = two_sections(world.combo)
    small = await add_clip(admin, aconn, storage, world, picture=jpeg(300, 150))  # 1 inch by half an inch at 300 dpi
    wide = await add_clip(admin, aconn, storage, world, picture=jpeg(4000, 2000), page=1)
    tall = await add_clip(admin, aconn, storage, world, picture=jpeg(600, 6000), page=1)
    body = f"{figure_line(1)}\n{figure_line(2)}\n{figure_line(3)}"
    await put_section(client_for, world, key, body, [ref(small), ref(wide), ref(tall)])
    await build_now(client_for, worker_db, admin, world)
    document = docx.Document(io.BytesIO(await latest(admin, storage, aconn, world, "docx")))
    section = document.sections[0]
    margins = (
        section.page_width,
        section.left_margin,
        section.right_margin,
        section.page_height,
        section.top_margin,
        section.bottom_margin,
    )
    assert all(m is not None for m in margins)
    page_w, left, right, page_h, top, bottom = (int(m) for m in margins if m is not None)
    text_width = page_w - left - right
    body_height = page_h - top - bottom
    s, w, t = list(document.inline_shapes)
    assert abs(s.width - EMU_PER_INCH) < 0.02 * EMU_PER_INCH, "a small picture is printed at its natural size"
    assert w.width <= text_width + 1 and abs(w.width / w.height - 2) < 0.02, "a wide one fits the text, not squashed"
    assert t.height <= 0.6 * body_height + 1 and abs(t.width / t.height - 0.1) < 0.005, "a tall one is capped"


async def test_a_figure_prints_in_the_expert_s_own_template_too(
    client_for: ClientFor,
    worker_db: Database,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    world: World,
) -> None:
    mapping, order = template_mapping(world.combo)
    await save_template(storage, admin, world.expert, mapping)
    key = next(k for k in order if k in two_sections(world.combo))
    one = await add_clip(admin, aconn, storage, world)
    await put_section(client_for, world, key, f"Words.\n{figure_line(1)}", [ref(one, "The plan")])
    await build_now(client_for, worker_db, admin, world)
    data = await latest(admin, storage, aconn, world, "docx")
    assert len(docx.Document(io.BytesIO(data)).inline_shapes) == 1
    assert caption(world.combo, 1, 1, "The plan") in reading_order(data)
    assert any(tag == f"section:{key}" for _, _, tag in body_paragraphs(data)), "inside the section's own control"
