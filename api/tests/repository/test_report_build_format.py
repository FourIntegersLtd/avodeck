"""FR-08: what a draft prints is compared with what it printed when `BUILD_FORMAT` was last set, so a change in code
cannot leave older drafts current and signable. The picture layout and the "What I reviewed" appendix, which this case
does not have, are not covered here."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from collections.abc import AsyncIterator

import psycopg
import pytest

import app.main  # noqa: F401 - every slice registers its entry points
from app.core.packs import default_library
from app.features.report.assemble import assemble, builder_version
from app.features.report.docx_out import render_docx
from tests.fixtures.report.world import CRYPTO, Reads, body_paragraphs, build, make_ready
from tests.support.packs import BOTH, Combo
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

UUID = re.compile(r"[0-9a-f]{8}(?:-?[0-9a-f]{4}){3}-?[0-9a-f]{12}")
# (the builder's marker, what it prints) for each pack set
GOLDEN = {
    "launch": ("afd70b5ce7da5560128bcf86f7c35f38", "bcf964d312b4aa2f2c79bc5c8d7470aa"),
    "fixture": ("1f6217c44365145e8f3aa4ef752a8d80", "5677673950266914c5007b8d5ffcf379"),
}


@pytest.fixture
async def aconn(admin_dsn: str) -> AsyncIterator[psycopg.AsyncConnection]:
    async with await psycopg.AsyncConnection.connect(admin_dsn, autocommit=True) as c:
        yield c


@pytest.mark.parametrize(("name", "combo"), list(zip(GOLDEN, BOTH, strict=True)), ids=list(GOLDEN))
async def test_what_a_draft_prints_changes_only_with_the_builders_marker(
    seed: Seed, admin: psycopg.Connection, aconn: psycopg.AsyncConnection, name: str, combo: Combo
) -> None:
    reads = Reads()
    world = build(seed, admin, combo, reads)
    await make_ready(seed, admin, aconn, world, reads)
    with admin.transaction():  # one entry with a date, known in a way the chronology names
        admin.execute("set local session_replication_role = replica")
        admin.execute(
            "update app.facts set event_date = %s, date_basis = 'expert_entered' where id = %s",
            (dt.date(2024, 3, 12), world.plan),
        )
    pack = default_library().combine(*combo.codes)
    printed = []
    for style in ("page", "paragraph"):
        assembly = await assemble(aconn, world.case, pack, reads, CRYPTO, None, style)
        printed.append(body_paragraphs(render_docx(assembly, None, None)[0]))
    text = UUID.sub("<id>", json.dumps(printed, ensure_ascii=False))
    now = (builder_version(pack), hashlib.sha256(text.encode()).hexdigest()[:32])
    if now == GOLDEN[name]:
        return
    if now[0] == GOLDEN[name][0]:
        pytest.fail(
            "A draft now prints something else, but older drafts would still count as up to date. Raise BUILD_FORMAT in"
            " app/features/report/assemble.py, run this test again and copy the new pair it gives into GOLDEN."
        )
    pytest.fail(
        "The builder's marker changed (wording, pack or BUILD_FORMAT), so older drafts will be built again. If you"
        f' meant that, set GOLDEN["{name}"] = {now} in this test.'
    )
