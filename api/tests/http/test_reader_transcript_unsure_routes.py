"""Slice B, reading by transcript (S09b; browser QA of 25 December 2026, BLOCKS-004): the words the computer was
not sure of are marked where they stand in the printed lines, at the same threshold as the facts panel (U-067):
read with confidence below `UNSURE_BELOW`, and not since typed by the expert.

A mark is a place only (`part`, `line`, `start`, `end`), never a word, a fact or a suggestion (rule 3): every
uncertain word on the page is marked, whether or not a suggestion cites it.
"""

# ruff: noqa: F811 (the fixtures of the transcript route tests are imported and then named as arguments)

from __future__ import annotations

import uuid
from typing import Any

import psycopg
import pytest

from app.features.reader.repo import UNSURE_BELOW
from tests.http.test_reader_transcript_routes import CRYPTO, aconn, app, base, world  # noqa: F401
from tests.support.transcript_world import Built, Spec, add_document, add_page

pytestmark = pytest.mark.anyio


def doubt(admin: psycopg.Connection, page: Built, *numbers: int, confidence: float = 0.3) -> None:
    changed = admin.execute(
        "update app.ocr_words set confidence = %s where page_id = %s and n = any (%s)",
        (confidence, page.page_id, list(numbers)),
    )
    assert changed.rowcount == len(numbers)


async def type_over(
    admin: psycopg.Connection, aconn: psycopg.AsyncConnection, w: dict[str, Any], page: Built, ids: list[str], text: str
) -> None:
    """The expert's own reading of these words, as `word_corrections` keeps it."""
    correction = uuid.uuid4()
    sealed = await CRYPTO.encrypt(
        aconn, w["case"], text.encode(), purpose=f"word_corrections/{page.page_id}/{correction}"
    )
    admin.execute(
        "insert into app.word_corrections (id, page_id, person_id, word_ids, text) values (%s, %s, %s, %s, %s)",
        (correction, page.page_id, w["expert"], ids, sealed),
    )


async def entries(client_for: Any, w: dict[str, Any]) -> list[dict[str, Any]]:
    client = await client_for(w["expert"])
    resp = await client.get(f"{base(w)}/transcript/entries")
    assert resp.status_code == 200, resp.text
    return list(resp.json()["entries"])


def marked(entry: dict[str, Any]) -> list[tuple[str, int, str]]:
    """What each mark covers, read from the lines themselves."""
    return [(m["part"], m["line"], entry[m["part"]][m["line"]][m["start"] : m["end"]]) for m in entry["unsure"]]


async def test_an_uncertain_word_is_marked_where_it_stands_and_the_same_word_read_surely_is_not(
    client_for: Any, admin: psycopg.Connection, aconn: psycopg.AsyncConnection, world: dict[str, Any]
) -> None:
    doc = await add_document(aconn, world["case"])
    page = await add_page(
        aconn, CRYPTO, world["case"], doc, 1, [Spec("zz_session", ("take 50 daily", "not 50 weekly"))]
    )
    doubt(admin, page, 5)  # the second "50"
    (entry,) = await entries(client_for, world)
    assert entry["lines"] == ["take 50 daily", "not 50 weekly"]
    assert entry["unsure"] == [{"part": "lines", "line": 1, "start": 4, "end": 6}]
    assert marked(entry) == [("lines", 1, "50")]


async def test_the_threshold_is_the_facts_panels(
    client_for: Any, admin: psycopg.Connection, aconn: psycopg.AsyncConnection, world: dict[str, Any]
) -> None:
    doc = await add_document(aconn, world["case"])
    page = await add_page(aconn, CRYPTO, world["case"], doc, 1, [Spec("zz_session", ("below at above",))])
    doubt(admin, page, 1, confidence=UNSURE_BELOW - 0.01)
    # the column is a 4-byte float, so the threshold itself is stored a hair off: a clear step above it
    doubt(admin, page, 2, 3, confidence=UNSURE_BELOW + 0.01)
    (entry,) = await entries(client_for, world)
    assert marked(entry) == [("lines", 0, "below")]


async def test_uncertain_words_side_by_side_are_one_mark(
    client_for: Any, admin: psycopg.Connection, aconn: psycopg.AsyncConnection, world: dict[str, Any]
) -> None:
    doc = await add_document(aconn, world["case"])
    page = await add_page(
        aconn, CRYPTO, world["case"], doc, 1, [Spec("zz_session", ("one two three four", "five six"))]
    )
    doubt(admin, page, 2, 3, 4, 5)
    (entry,) = await entries(client_for, world)
    assert marked(entry) == [("lines", 0, "two three four"), ("lines", 1, "five")]


async def test_words_the_expert_has_typed_are_no_longer_uncertain(
    client_for: Any, admin: psycopg.Connection, aconn: psycopg.AsyncConnection, world: dict[str, Any]
) -> None:
    doc = await add_document(aconn, world["case"])
    page = await add_page(aconn, CRYPTO, world["case"], doc, 1, [Spec("zz_session", ("bl00d te5t due",))])
    doubt(admin, page, 1, 2, 3)
    await type_over(admin, aconn, world, page, page.word_ids[:2], "blood test")
    (entry,) = await entries(client_for, world)
    assert entry["lines"] == ["blood test due"]
    assert marked(entry) == [("lines", 0, "due")]


async def test_words_around_an_entry_are_marked_too(
    client_for: Any, admin: psycopg.Connection, aconn: psycopg.AsyncConnection, world: dict[str, Any]
) -> None:
    doc = await add_document(aconn, world["case"])
    page = await add_page(
        aconn, CRYPTO, world["case"], doc, 1, [Spec("zz_session", ("top line", "the entry", "foot line"))]
    )
    admin.execute("update app.record_entries set first_n = 3, last_n = 4 where id = %s", (page.entry_ids[0],))
    doubt(admin, page, 1, 4, 6)
    (entry,) = await entries(client_for, world)
    assert (entry["before"], entry["lines"], entry["after"]) == (["top line"], ["the entry"], ["foot line"])
    assert marked(entry) == [("before", 0, "top"), ("lines", 0, "entry"), ("after", 0, "line")]


async def test_a_folded_entry_marks_only_the_words_it_shows(
    client_for: Any, admin: psycopg.Connection, aconn: psycopg.AsyncConnection, world: dict[str, Any]
) -> None:
    from app.core.packs import MergedPack
    from app.features.reader.transcript import FOLD_WORDS

    doc = await add_document(aconn, world["case"])
    words = [f"w{i}" for i in range(1, FOLD_WORDS + 4)]
    page = await add_page(
        aconn, CRYPTO, world["case"], doc, 1, [Spec("zz_session", (" ".join(words[:3]), " ".join(words[3:])))]
    )
    doubt(admin, page, 4, FOLD_WORDS + 2)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(MergedPack, "transcript_entry_kinds", lambda self: [])  # every kind folds
        patch.setattr(MergedPack, "entry_kinds", lambda self: [{"key": "zz_session", "label": "zz.entry.session"}])
        (entry,) = await entries(client_for, world)
    assert entry["folded"] and entry["lines"] == [" ".join(words[:FOLD_WORDS])]
    assert marked(entry) == [("lines", 0, "w4")]


async def test_a_page_read_surely_has_no_marks(
    client_for: Any, aconn: psycopg.AsyncConnection, world: dict[str, Any]
) -> None:
    doc = await add_document(aconn, world["case"])
    await add_page(aconn, CRYPTO, world["case"], doc, 1, [Spec("zz_session", ("all clear",))])
    (entry,) = await entries(client_for, world)
    assert entry["unsure"] == []


async def test_a_longer_reading_typed_before_a_mark_moves_it_along(
    client_for: Any, admin: psycopg.Connection, aconn: psycopg.AsyncConnection, world: dict[str, Any]
) -> None:
    doc = await add_document(aconn, world["case"])
    page = await add_page(aconn, CRYPTO, world["case"], doc, 1, [Spec("zz_session", ("on b1 t2 due soon",))])
    doubt(admin, page, 2, 3, 4)
    await type_over(admin, aconn, world, page, page.word_ids[1:3], "full blood count test")
    (entry,) = await entries(client_for, world)
    assert entry["lines"] == ["on full blood count test due soon"]
    assert entry["unsure"] == [{"part": "lines", "line": 0, "start": 25, "end": 28}]
    assert marked(entry) == [("lines", 0, "due")]


async def test_a_character_outside_the_basic_plane_before_a_mark_counts_as_one(
    client_for: Any, admin: psycopg.Connection, aconn: psycopg.AsyncConnection, world: dict[str, Any]
) -> None:
    doc = await add_document(aconn, world["case"])
    page = await add_page(aconn, CRYPTO, world["case"], doc, 1, [Spec("zz_session", ("\U0001f600 50 daily",))])
    doubt(admin, page, 2)
    (entry,) = await entries(client_for, world)
    assert entry["unsure"] == [{"part": "lines", "line": 0, "start": 2, "end": 4}]
    assert marked(entry) == [("lines", 0, "50")]


async def test_a_mark_follows_its_word_when_the_boxes_put_the_words_in_another_order(
    client_for: Any, admin: psycopg.Connection, aconn: psycopg.AsyncConnection, world: dict[str, Any]
) -> None:
    doc = await add_document(aconn, world["case"])
    page = await add_page(aconn, CRYPTO, world["case"], doc, 1, [Spec("zz_session", ("daily fifty take",))])
    doubt(admin, page, 1)  # read first, printed last
    admin.execute(
        "update app.ocr_words a set polygon = b.polygon from app.ocr_words b"
        " where a.page_id = %(p)s and b.page_id = %(p)s and a.n in (1, 3) and b.n = 4 - a.n",
        {"p": page.page_id},
    )
    (entry,) = await entries(client_for, world)
    assert entry["lines"] == ["take fifty daily"]
    assert entry["unsure"] == [{"part": "lines", "line": 0, "start": 11, "end": 16}]
    assert marked(entry) == [("lines", 0, "daily")]
