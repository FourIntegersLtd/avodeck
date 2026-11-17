"""Clips placed in an opinion (decision 0040, flag `clips`, migration 0512).

The text keeps a marker `[[clip:n]]` alone on its line; `clip_refs` (saved with the text, kept with every version)
says which clip is the n-th. A save is refused with 409 when the markers and refs disagree (`clip_markers`, with the
fixed `reason` and the `marker`, as a citation problem names its marker) or names a clip that is not one of this
case's (`clip_unknown`, with the `clip` position). Removed clips are still the case's. Only the named expert saves.
With the flag off the opinion is as it was: `clip_refs` sent are ignored and the ones kept stay as saved; the
markers are plain text. Citing is unchanged by clip markers in the text.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from fastapi import FastAPI

from app.core.db import Database
from tests.fixtures.write.world import PLAN, Reads, World, app_for, build
from tests.support.db import ClientFor
from tests.support.packs import BOTH, Combo
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

BODY = "First paragraph.\n[[clip:1]]\nSecond paragraph.\n[[clip:2]]\nThird."
ADD = (
    "insert into app.clips (id, case_id, page_id, region, image_path, sha256, width_px, height_px, created_by)"
    " values (%s, %s, %s, '{0.1,0.1,0.6,0.5}', %s, %s, 100, 200, %s)"
)


@pytest.fixture(params=BOTH, ids=["launch", "fixture"])
def combo(request: pytest.FixtureRequest) -> Combo:
    combo: Combo = request.param
    return combo


@pytest.fixture
def reads() -> Reads:
    return Reads()


@pytest.fixture
def app(api_db: Database, auth_env: dict[str, str], combo: Combo, reads: Reads) -> FastAPI:
    return app_for(api_db, auth_env, combo, reads)


@pytest.fixture
def world(seed: Seed, admin: psycopg.Connection, combo: Combo, reads: Reads) -> World:
    return build(seed, admin, combo, reads)


@pytest.fixture
def flag(seed: Seed, world: World, admin: psycopg.Connection) -> Iterator[uuid.UUID]:
    """The flag on for the named expert (a person flag, so no test leaves it on for the next)."""
    flag_id = seed.flag("clips", "person", world.expert)
    yield flag_id


def add_clip(admin: psycopg.Connection, case: uuid.UUID, page: uuid.UUID, person: uuid.UUID) -> uuid.UUID:
    clip_id = uuid.uuid4()
    admin.execute(ADD, (clip_id, case, page, f"cases/{case}/clips/{clip_id}.jpg", "a" * 64, person))
    return clip_id


@pytest.fixture
def clips(world: World, admin: psycopg.Connection) -> list[uuid.UUID]:
    return [add_clip(admin, world.case, world.read_page, world.expert) for _ in range(2)]


def refs(*ids: uuid.UUID, caption: str | None = None) -> list[dict[str, str]]:
    return [{"clip_id": str(i), **({"caption": caption} if caption else {})} for i in ids]


def payload(body: str = BODY, clip_refs: list[dict[str, str]] | None = None, **more: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"body": body, "citation_refs": [], "view": None, "provisional": False, **more}
    if clip_refs is not None:
        out["clip_refs"] = clip_refs
    return out


async def save(client: Any, w: World, etag: str, sending: dict[str, Any]) -> Any:
    return await client.put(w.url(f"questions/{w.question}/opinion"), json=sending, headers={"If-Match": etag})


async def test_clips_are_saved_with_the_text_and_read_back_everywhere_it_is_read(
    client_for: ClientFor, world: World, flag: uuid.UUID, clips: list[uuid.UUID]
) -> None:
    client = await client_for(world.expert)
    saved = await save(
        client, world, '"0"', payload(clip_refs=refs(*clips, caption="The drug list")[:1] + refs(clips[1]))
    )
    assert saved.status_code == 200, saved.text
    want = [{"clip_id": str(clips[0]), "caption": "The drug list"}, {"clip_id": str(clips[1])}]
    assert saved.json()["body"] == BODY and saved.json()["clip_refs"] == want
    space = await client.get(world.url(f"questions/{world.question}/workspace"))
    assert space.json()["opinion"]["clip_refs"] == want
    versions = await client.get(world.url(f"opinions/{saved.json()['id']}/versions"))
    assert [v["clip_refs"] for v in versions.json()["versions"]] == [want]


async def test_an_opinion_with_no_clips_returns_an_empty_list(
    client_for: ClientFor, world: World, flag: uuid.UUID
) -> None:
    client = await client_for(world.expert)
    saved = await save(client, world, '"0"', payload("Just words."))
    assert saved.status_code == 200 and saved.json()["clip_refs"] == []


async def test_a_clip_placed_twice_is_allowed(
    client_for: ClientFor, world: World, flag: uuid.UUID, clips: list[uuid.UUID]
) -> None:
    client = await client_for(world.expert)
    saved = await save(client, world, '"0"', payload("A.\n[[clip:1]]\nB.\n[[clip:2]]", refs(clips[0], clips[0])))
    assert saved.status_code == 200, saved.text


async def test_a_clip_of_another_case_or_no_clip_at_all_is_refused_409_clip_unknown(
    client_for: ClientFor, world: World, flag: uuid.UUID, clips: list[uuid.UUID], seed: Seed, admin: psycopg.Connection
) -> None:
    stranger = seed.person()
    elsewhere = seed.case(seed.org(kind="personal", members={stranger: "owner"}), stranger, status="active")
    theirs = add_clip(admin, elsewhere, seed.page(elsewhere, seed.document(elsewhere), 1), stranger)
    client = await client_for(world.expert)
    for bad in (theirs, uuid.uuid4()):
        refused = await save(client, world, '"0"', payload(clip_refs=refs(clips[0], bad)))
        assert refused.status_code == 409, refused.text
        error = refused.json()["error"]
        assert error["code"] == "clip_unknown" and error["clip"] == 2
        assert str(bad) not in refused.text
    assert (await client.get(world.url(f"questions/{world.question}/workspace"))).json()["opinion"] is None


async def test_a_removed_clip_can_still_be_placed(
    client_for: ClientFor, world: World, flag: uuid.UUID, clips: list[uuid.UUID], admin: psycopg.Connection
) -> None:
    admin.execute("update app.clips set removed_at = now() where id = %s", (clips[0],))
    client = await client_for(world.expert)
    saved = await save(client, world, '"0"', payload(clip_refs=refs(*clips)))
    assert saved.status_code == 200, saved.text


@pytest.mark.parametrize(
    ("body", "count", "reason", "marker"),
    [
        (BODY, 1, "unknown_marker", 2),
        ("A.\n[[clip:1]]\nB.", 2, "unused_ref", 2),
        ("A. [[clip:1]] B.", 1, "not_alone", 1),
        ("A.\n[[clip:2]]\nB.\n[[clip:1]]", 2, "numbering", 1),
        ("A.\n[[clip:1]]\nB.\n[[clip:1]]", 1, "numbering", 1),
    ],
)
async def test_markers_and_refs_that_disagree_are_refused_409_clip_markers(
    client_for: ClientFor,
    world: World,
    flag: uuid.UUID,
    clips: list[uuid.UUID],
    body: str,
    count: int,
    reason: str,
    marker: int,
) -> None:
    client = await client_for(world.expert)
    refused = await save(client, world, '"0"', payload(body, refs(*clips[:count])))
    assert refused.status_code == 409, refused.text
    error = refused.json()["error"]
    assert (error["code"], error["reason"], error["marker"]) == ("clip_markers", reason, marker)
    assert "paragraph" not in refused.text and "A." not in refused.text.replace('"A."', "")
    assert error["problems"][0] == {"code": reason, "marker": marker}


async def test_the_409_clip_markers_lists_every_problem_as_the_report_does_and_keeps_the_first_as_reason_and_marker(
    client_for: ClientFor, world: World, flag: uuid.UUID, clips: list[uuid.UUID]
) -> None:
    client = await client_for(world.expert)
    refused = await save(client, world, '"0"', payload("A. [[clip:1]] B.\n[[clip:3]]\nC.", refs(*clips)))
    assert refused.status_code == 409, refused.text
    error = refused.json()["error"]
    assert error["problems"] == [
        {"code": "not_alone", "marker": 1},
        {"code": "unknown_marker", "marker": 3},
        {"code": "unused_ref", "marker": 2},
    ]
    assert (error["reason"], error["marker"]) == ("not_alone", 1)
    assert "B." not in refused.text and "C." not in refused.text


async def test_a_version_keeps_the_clips_it_was_saved_with_and_restoring_brings_them_back(
    client_for: ClientFor, world: World, flag: uuid.UUID, clips: list[uuid.UUID]
) -> None:
    client = await client_for(world.expert)
    first = await save(client, world, '"0"', payload(clip_refs=refs(*clips)))
    second = await save(client, world, first.headers["ETag"], payload("Only words now."))
    assert second.status_code == 200 and second.json()["clip_refs"] == []
    opinion = first.json()["id"]
    listed = (await client.get(world.url(f"opinions/{opinion}/versions"))).json()["versions"]
    assert [(v["version_no"], [r["clip_id"] for r in v["clip_refs"]]) for v in listed] == [
        (2, []),
        (1, [str(c) for c in clips]),
    ]
    restored = await client.post(
        world.url(f"opinions/{opinion}/versions/1/restore"), headers={"If-Match": second.headers["ETag"]}
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["body"] == BODY and [r["clip_id"] for r in restored.json()["clip_refs"]] == [
        str(c) for c in clips
    ]
    listed = (await client.get(world.url(f"opinions/{opinion}/versions"))).json()["versions"]
    assert [(v["version_no"], v["clip_refs"]) for v in listed] == [(3, refs(*clips)), (2, []), (1, refs(*clips))]


async def test_only_the_named_expert_places_clips(
    client_for: ClientFor, world: World, flag: uuid.UUID, clips: list[uuid.UUID], seed: Seed
) -> None:
    for person in (world.co_expert, world.supervisor, world.assistant, world.viewer):
        seed.flag("clips", "person", person)
        refused = await save(await client_for(person), world, '"0"', payload(clip_refs=refs(*clips)))
        assert refused.status_code == 403, refused.text
    outsider = await save(await client_for(world.outsider), world, '"0"', payload(clip_refs=refs(*clips)))
    assert outsider.status_code == 404


async def test_with_the_flag_off_clips_sent_are_ignored_and_markers_are_plain_text(
    client_for: ClientFor, world: World, clips: list[uuid.UUID]
) -> None:
    client = await client_for(world.expert)
    saved = await save(client, world, '"0"', payload(clip_refs=refs(*clips)))
    assert saved.status_code == 200, saved.text
    assert saved.json()["body"] == BODY and saved.json()["clip_refs"] == []
    # no clip is checked either: an unknown id does not matter while the flag is off
    again = await save(client, world, saved.headers["ETag"], payload(clip_refs=refs(uuid.uuid4())))
    assert again.status_code == 200 and again.json()["clip_refs"] == []


async def test_turning_the_flag_off_keeps_the_clips_already_saved(
    client_for: ClientFor, world: World, flag: uuid.UUID, clips: list[uuid.UUID], admin: psycopg.Connection
) -> None:
    client = await client_for(world.expert)
    first = await save(client, world, '"0"', payload(clip_refs=refs(*clips)))
    assert first.status_code == 200
    admin.execute("delete from app.feature_flags where id = %s", (flag,))
    second = await save(client, world, first.headers["ETag"], payload(BODY + " More."))
    assert second.status_code == 200, second.text
    assert [r["clip_id"] for r in second.json()["clip_refs"]] == [str(c) for c in clips]


async def test_citing_is_unchanged_by_clip_markers_in_the_text(
    client_for: ClientFor, world: World, flag: uuid.UUID, clips: list[uuid.UUID]
) -> None:
    client = await client_for(world.expert)
    cite = {"fact_id": str(world.verified), "page_id": str(world.read_page), "quote_verbatim": PLAN}
    body = "My view [[cite:1]].\n[[clip:1]]\nAnd after.\n[[clip:2]]\nEnd."
    saved = await save(client, world, '"0"', payload(body, refs(*clips), citation_refs=[cite]))
    assert saved.status_code == 200, saved.text
    assert [c["fact_id"] for c in saved.json()["citation_refs"]] == [str(world.verified)]
    etag = saved.headers["ETag"]
    unknown = await save(
        client, world, etag, payload(body.replace("[[cite:1]]", "[[cite:2]]"), refs(*clips), citation_refs=[cite])
    )
    assert unknown.status_code == 422 and unknown.json()["error"]["reason"] == "unknown_marker"
    unused = await save(
        client, world, etag, payload(body.replace("[[cite:1]]", ""), refs(*clips), citation_refs=[cite])
    )
    assert unused.status_code == 422 and unused.json()["error"]["reason"] == "unused_citation"
    bad_quote = {**cite, "quote_verbatim": "words that are not in the fact"}
    wrong = await save(client, world, etag, payload(body, refs(*clips), citation_refs=[bad_quote]))
    assert wrong.status_code == 422 and wrong.json()["error"]["reason"] == "quote_not_in_fact"


async def test_the_pattern_check_does_not_read_a_clip_marker_as_a_fact(
    client_for: ClientFor, world: World, flag: uuid.UUID, clips: list[uuid.UUID]
) -> None:
    client = await client_for(world.expert)
    saved = await save(
        client, world, '"0"', payload("Plain words.\n[[clip:1]]\nSeen on 3 June.\n[[clip:2]]\nEnd.", refs(*clips))
    )
    assert saved.status_code == 200, saved.text
    assert [(i["sentence_index"], i["type"], i["words"]) for i in saved.json()["lint"]] == [
        (1, "uncited_fact", "3 June")
    ]
