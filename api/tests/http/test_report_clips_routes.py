"""Slice F, clips in the expert's own report sections (decision 0040, screen 16): a section is saved with `clip_refs`
beside `citations`; every `[[clip:n]]` is alone on its line and names the n-th ref, and every ref names a clip of
this case (409 `clip_markers` with the problems, 409 `clip_unknown` with the position of the ref). A removed clip
still counts: the figure keeps its picture. Behind the flag `clips`: with it off, the refs sent are ignored and the
ones stored stay, as slice E does for an opinion.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import psycopg
import pytest
from fastapi import FastAPI

from app.core.db import Database
from app.core.packs import default_library
from app.core.storage import CaseFileStorage
from tests.fixtures.report.clips import add_clip, figure_line, ref
from tests.fixtures.report.world import Reads, World, app_for, build, cite
from tests.support.db import ClientFor
from tests.support.files import local_storage
from tests.support.packs import BOTH, Combo
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio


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


@pytest.fixture
async def aconn(admin_dsn: str) -> AsyncIterator[psycopg.AsyncConnection]:
    async with await psycopg.AsyncConnection.connect(admin_dsn, autocommit=True) as c:
        yield c


@pytest.fixture
def world(seed: Seed, admin: psycopg.Connection, combo: Combo, reads: Reads) -> World:
    w = build(seed, admin, combo, reads)
    seed.flag("clips", "person", w.expert)
    return w


def writable(combo: Combo) -> str:
    keys = [s["key"] for s in default_library().combine(*combo.codes).report_sections()]
    return str(next(k for k in keys if k not in ("opinion", "declarations")))


def body_with(*numbers: int) -> str:
    return "\n".join(["Before the picture.", *(f"{figure_line(n)}\nBetween." for n in numbers)])


async def test_a_section_keeps_its_clip_refs_and_gives_them_back(
    client_for: ClientFor,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    world: World,
) -> None:
    key = writable(world.combo)
    first = await add_clip(admin, aconn, storage, world)
    second = await add_clip(admin, aconn, storage, world, page=1)
    client = await client_for(world.expert)
    saved = await client.put(
        world.url(f"report/sections/{key}"),
        json={
            "body": body_with(1, 2) + "\nThe plan was written down [[cite:1]].",
            "citations": [cite(world.plan, world.pages[0], "review 3/52")],
            "clip_refs": [ref(first, "The plan"), ref(second)],
        },
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["clip_refs"] == [ref(first, "The plan"), ref(second)]
    shown = await client.get(world.url(f"report/sections/{key}"))
    assert shown.json()["clip_refs"] == [ref(first, "The plan"), ref(second)]
    stored = admin.execute(
        "select clip_refs from app.report_section_texts where case_id = %s and section = %s", (world.case, key)
    ).fetchone()
    assert stored is not None and [r["clip_id"] for r in stored[0]] == [str(first), str(second)]
    kept = admin.execute(
        "select v.clip_refs from app.report_section_versions v join app.report_section_texts t"
        " on t.id = v.section_text_id where t.case_id = %s and t.section = %s order by v.version_no",
        (world.case, key),
    ).fetchall()
    assert [len(r[0]) for r in kept] == [2], "the history keeps what was placed"


async def test_a_section_saved_without_clip_refs_has_none(client_for: ClientFor, world: World) -> None:
    key = writable(world.combo)
    client = await client_for(world.expert)
    saved = await client.put(world.url(f"report/sections/{key}"), json={"body": "Plain words.", "citations": []})
    assert saved.status_code == 200, saved.text
    assert saved.json()["clip_refs"] == []
    assert (await client.get(world.url(f"report/sections/{key}"))).json()["clip_refs"] == []


async def test_a_clip_that_is_not_of_this_case_is_refused_with_its_position(
    client_for: ClientFor,
    seed: Seed,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    world: World,
) -> None:
    key = writable(world.combo)
    mine = await add_clip(admin, aconn, storage, world)
    elsewhere = seed.case(world.org, world.expert, status="active", packs=world.combo.case_row())
    page = seed.page(elsewhere, seed.document(elsewhere), 1)
    theirs = await add_clip(admin, aconn, storage, world, case=elsewhere, page_id=page, store=False)
    client = await client_for(world.expert)
    for stranger in (theirs, uuid.uuid4()):
        refused = await client.put(
            world.url(f"report/sections/{key}"),
            json={"body": body_with(1, 2), "citations": [], "clip_refs": [ref(mine), ref(stranger)]},
        )
        assert refused.status_code == 409, refused.text
        assert refused.json()["error"]["code"] == "clip_unknown"
        assert refused.json()["error"]["clip"] == 2
    count = admin.execute("select count(*) from app.report_section_texts where case_id = %s", (world.case,)).fetchone()
    assert count == (0,), "nothing was saved"


async def test_markers_and_refs_must_agree(
    client_for: ClientFor,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    world: World,
) -> None:
    key = writable(world.combo)
    one = await add_clip(admin, aconn, storage, world)
    two = await add_clip(admin, aconn, storage, world, page=1)
    client = await client_for(world.expert)
    cases = {
        "not_alone": ("Words [[clip:1]] on the same line.", [ref(one)]),
        "unknown_marker": (body_with(1, 2), [ref(one)]),
        "unused_ref": ("Words only.", [ref(one)]),
        "numbering": (body_with(2, 1), [ref(one), ref(two)]),
    }
    for expected, (body, refs) in cases.items():
        refused = await client.put(
            world.url(f"report/sections/{key}"), json={"body": body, "citations": [], "clip_refs": refs}
        )
        assert refused.status_code == 409, (expected, refused.text)
        error = refused.json()["error"]
        assert error["code"] == "clip_markers"
        assert expected in {p["code"] for p in error["problems"]}, expected
        assert all(set(p) == {"code", "marker"} for p in error["problems"]), "codes and numbers only, never words"


async def test_a_removed_clip_can_still_be_placed_and_kept(
    client_for: ClientFor,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    world: World,
) -> None:
    key = writable(world.combo)
    gone = await add_clip(admin, aconn, storage, world, removed=True)
    client = await client_for(world.expert)
    saved = await client.put(
        world.url(f"report/sections/{key}"),
        json={"body": body_with(1), "citations": [], "clip_refs": [ref(gone)]},
    )
    assert saved.status_code == 200, saved.text


async def test_the_second_save_still_needs_if_match_with_clips(
    client_for: ClientFor,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    world: World,
) -> None:
    key = writable(world.combo)
    one = await add_clip(admin, aconn, storage, world)
    client = await client_for(world.expert)
    payload = {"body": body_with(1), "citations": [], "clip_refs": [ref(one)]}
    first = await client.put(world.url(f"report/sections/{key}"), json=payload)
    assert first.status_code == 200
    assert (await client.put(world.url(f"report/sections/{key}"), json=payload)).status_code == 428
    stale = await client.put(world.url(f"report/sections/{key}"), json=payload, headers={"If-Match": '"9"'})
    assert stale.status_code == 412
    again = await client.put(
        world.url(f"report/sections/{key}"), json=payload, headers={"If-Match": first.headers["etag"]}
    )
    assert again.status_code == 200 and again.json()["version"] == 2


async def test_with_the_flag_off_a_save_keeps_the_stored_refs_and_ignores_the_ones_sent(
    client_for: ClientFor,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    world: World,
) -> None:
    """Slice E does the same for an opinion: with the flag off the pictures placed earlier are not lost by a save
    (the screen sends none, or whatever it last read), and sending refs is not an error."""
    key = writable(world.combo)
    one = await add_clip(admin, aconn, storage, world)
    other = await add_clip(admin, aconn, storage, world, page=1)
    client = await client_for(world.expert)
    first = await client.put(
        world.url(f"report/sections/{key}"), json={"body": body_with(1), "citations": [], "clip_refs": [ref(one)]}
    )
    assert first.status_code == 200, first.text
    admin.execute("update app.feature_flags set enabled = false where key = 'clips' and scope = 'person'")
    for sent in ([], [ref(other)]):
        etag = (await client.get(world.url(f"report/sections/{key}"))).headers["etag"]
        saved = await client.put(
            world.url(f"report/sections/{key}"),
            json={"body": body_with(1) + "\nMore words.", "citations": [], "clip_refs": sent},
            headers={"If-Match": etag},
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["clip_refs"] == [ref(one)], "the stored refs stay, what was sent is ignored"
        stored = admin.execute(
            "select clip_refs from app.report_section_texts where case_id = %s and section = %s", (world.case, key)
        ).fetchone()
        assert stored is not None and [r["clip_id"] for r in stored[0]] == [str(one)]


async def test_with_the_flag_off_a_new_section_has_no_refs_and_marker_words_are_saved_as_typed(
    client_for: ClientFor, admin: psycopg.Connection, world: World
) -> None:
    key = writable(world.combo)
    admin.execute("update app.feature_flags set enabled = false where key = 'clips' and scope = 'person'")
    client = await client_for(world.expert)
    plain = await client.put(
        world.url(f"report/sections/{key}"), json={"body": "Words with [[clip:1]] typed in.", "citations": []}
    )
    assert plain.status_code == 200
    assert plain.json()["clip_refs"] == []


async def test_only_the_named_expert_places_clips(
    client_for: ClientFor,
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    storage: CaseFileStorage,
    world: World,
) -> None:
    key = writable(world.combo)
    one = await add_clip(admin, aconn, storage, world)
    payload = {"body": body_with(1), "citations": [], "clip_refs": [ref(one)]}
    assert (
        await (await client_for(world.assistant)).put(world.url(f"report/sections/{key}"), json=payload)
    ).status_code == 403
    assert (
        await (await client_for(world.outsider)).put(world.url(f"report/sections/{key}"), json=payload)
    ).status_code == 404
