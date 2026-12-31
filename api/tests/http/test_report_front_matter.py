"""Slice F, N-039: the built report says who wrote it and for whom, carries the conflicts statement, the view
taken on each question and the instructions, and takes its headings from the pack. All of it is read from what
the expert already entered; nothing is typed again."""

from __future__ import annotations

import io

import psycopg
import pypdfium2
import pytest

from app.core.contracts.case_names import PARTY_NAME_PURPOSE
from app.core.db import Database
from app.core.packs import default_library
from app.core.storage import CaseFileStorage
from tests.fixtures.report.world import CRYPTO, World, body_paragraphs
from tests.http.test_report_build import (  # noqa: F401 - fixtures
    aconn,
    app,
    build_now,
    combo,
    latest_docx,
    reads,
    services,
    storage,
    worker_db,
    world,
)
from tests.support.db import ClientFor

pytestmark = pytest.mark.anyio

DETAIL = "I trained with a partner at the practice in 1998."


async def _enter_the_case(admin: psycopg.Connection, aconn: psycopg.AsyncConnection, w: World) -> None:  # noqa: F811
    pack = default_library().combine(*w.combo.codes)
    admin.execute("update app.people set full_name = 'Dr Ana Writer' where id = %s", (w.expert,))
    admin.execute(
        "insert into app.experts (person_id, registration_body, registration_number) values (%s, 'ZZB', 'N-7001')"
        " on conflict (person_id) do update set registration_body = 'ZZB', registration_number = 'N-7001'",
        (w.expert,),
    )
    sealed = await CRYPTO.encrypt(aconn, w.case, b"Pat Example", purpose=PARTY_NAME_PURPOSE)
    admin.execute("insert into app.case_parties (case_id, role_key, name) values (%s, 'zz_role', %s)", (w.case, sealed))
    admin.execute(
        "insert into app.case_instructing_parties (case_id, type_key, name, firm, email, reference)"
        " values (%s, 'zz_type', 'R. Tennant', 'Tennant and Co', 'rt@example.test', 'RT/44')",
        (w.case,),
    )
    question = pack.conflicts()["questions"][0]["key"]
    detail = await CRYPTO.encrypt(aconn, w.case, DETAIL.encode(), purpose="conflict_detail")
    admin.execute(
        "insert into app.conflict_answers (case_id, question_key, answer, detail) values (%s, %s, 'yes', %s)",
        (w.case, question, detail),
    )
    admin.execute(  # declared after the answers, as screen 05 does it
        "insert into app.conflict_declarations (case_id, outcome, declared_by) values (%s, 'disclosed', %s)",
        (w.case, w.expert),
    )
    admin.execute(
        "insert into app.instruction_versions (case_id, version_no, kind, document_id, received_on)"
        " values (%s, 1, 'letter', %s, '2026-01-05')",
        (w.case, w.document),
    )
    view = pack.opinion_views()[0]["code"]
    admin.execute("update app.opinions set view = %s where case_id = %s", (view, w.case))


def _pdf_pages(data: bytes) -> list[str]:
    document = pypdfium2.PdfDocument(io.BytesIO(data))
    try:
        return [" ".join(document[n].get_textpage().get_text_range().split()) for n in range(len(document))]
    finally:
        document.close()


@pytest.mark.usefixtures("services")
async def test_the_built_report_has_a_title_page_conflicts_view_instructions_and_pack_headings(
    client_for: ClientFor,
    worker_db: Database,  # noqa: F811
    admin: psycopg.Connection,
    storage: CaseFileStorage,  # noqa: F811
    aconn: psycopg.AsyncConnection,  # noqa: F811
    world: World,  # noqa: F811
) -> None:
    pack = default_library().combine(*world.combo.codes)
    await _enter_the_case(admin, aconn, world)
    await build_now(client_for, worker_db, world)

    row = admin.execute(
        "select pdf_path from app.report_versions where case_id = %s order by version_no desc limit 1", (world.case,)
    ).fetchone()
    assert row is not None
    pages = _pdf_pages(await CRYPTO.decrypt(aconn, world.case, await storage.get(row[0]), purpose=row[0]))
    title = pages[0]
    for line in (
        "Parties: Pat Example",
        "Instructed by: R. Tennant, Tennant and Co",
        "Their reference: RT/44",
        "Prepared by: Dr Ana Writer",
        "Registration: ZZB N-7001",
    ):
        assert line in title, line
    whole = " ".join(pages)
    assert pack.conflicts()["statement"]["disclosed"].split(":")[0][:40] in whole and DETAIL in whole
    assert f"View: {pack.opinion_views()[0]['label']}" in whole
    if any(a["key"] == "documents_list" for a in pack.report_appendices()):  # the pack's list, when it has one
        assert "f.pdf: instructions received" in whole
    assert "Parties:" not in " ".join(pages[1:]), "the title page is its own page"

    paragraphs = body_paragraphs(await latest_docx(admin, storage, aconn, world))
    assert any(t == "Prepared by: Dr Ana Writer" for _, t, _ in paragraphs)
    declared = " ".join(t for _, t, tag in paragraphs if tag == "section:declarations")
    assert DETAIL in declared, "the conflicts statement is inside the locked declarations"
    headings = [t for style, t, tag in paragraphs if style == "Heading 1" and not tag]
    for section in [*pack.report_sections(), *pack.report_appendices()]:
        assert section["label"] in headings, section["key"]
