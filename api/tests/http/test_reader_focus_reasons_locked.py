"""Slice B, focused review (decision 0048, rule 3): why an entry was raised stays locked until its page is read.

`GET /v1/cases/{id}/entries` says of every entry whether it is in the must-read core and why, which searches raised it
and whether its reasons are `locked`. Until `POST .../read` is recorded by the person asking, that is all, with the
expert's own confirmed words (term ids): the labels on a mention (absent, past, family), the reason keys and every word
id are not in the response at all. The server leaves them out; the screen is never relied on (rule 3). One person's
read opens nothing for another. Outsiders get 404.
"""

from __future__ import annotations

from typing import Any

import psycopg
import pytest

from tests.http.test_reader_focus_piles_routes import aconn, app, base, serve, storage, world  # noqa: F401
from tests.support.page_versions import read_body

pytestmark = pytest.mark.anyio

SECRETS = ("negated", "family", "zz_reason_ai", "zz_reason_code", "w1", "w2", "w7", "w8", "w9", "zz-model", "zz-prompt")


@pytest.fixture
def raised(admin: psycopg.Connection, world: dict[str, Any]) -> dict[str, Any]:  # noqa: F811
    """Entry 1 is in the core and raised by words (twice), codes and the AI read; entry 2 by the AI read alone."""
    admin.execute(
        "update app.entry_focus_scores set core = true, core_reason = 'period' where entry_id = %s",
        (world["entries"][1],),
    )
    for n, route, reason, mention, term, words, model, prompt in (
        (1, "ai_read", "zz_reason_ai", None, None, ["w9"], "zz-model", "zz-prompt"),
        (1, "words", None, "negated", world["term"], ["w1", "w2"], None, None),
        (1, "words", None, None, world["term"], ["w7"], None, None),
        (1, "codes", "zz_reason_code", None, None, ["w8"], None, None),
        (2, "ai_read", "zz_reason_ai", "family", None, ["w9"], "zz-model", "zz-prompt"),
    ):
        admin.execute(
            "insert into app.entry_focus_raises (entry_id, case_id, focus_version_id, route, reason_key, mention,"
            " term_id, word_ids, model_id, prompt_version) values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (world["entries"][n], world["case"], world["version"], route, reason, mention, term, words, model, prompt),
        )
    return world


async def listed(client: Any, w: dict[str, Any]) -> dict[int, dict[str, Any]]:
    got = await client.get(f"{base(w)}/entries")
    assert got.status_code == 200
    return {e["first_page"]: e for e in got.json()["entries"]}


async def test_before_the_read_only_route_names_and_the_experts_own_words_are_sent(
    client_for: Any, raised: dict[str, Any]
) -> None:
    client = await client_for(raised["expert"])
    got = await client.get(f"{base(raised)}/entries")
    for secret in SECRETS:
        assert f'"{secret}"' not in got.text, secret
    entries = {e["first_page"]: e for e in got.json()["entries"]}
    assert all(e["locked"] is True and e["raises"] == [] for e in entries.values())
    first, second, third = entries[1], entries[2], entries[3]
    assert (first["core"], first["core_reason"]) == (True, "period")
    assert first["routes"] == ["words", "codes", "ai_read"]  # each once, in the order the searches are named
    assert first["matched"] == [{"term_id": str(raised["term"]), "page_no": 1, "word_ids": []}]
    assert (second["core"], second["core_reason"], second["routes"]) == (False, None, ["ai_read"])
    assert (third["core"], third["routes"]) == (False, [])


async def test_the_reasons_open_for_that_page_and_person_once_the_read_is_recorded(
    client_for: Any, raised: dict[str, Any]
) -> None:
    client = await client_for(raised["expert"])
    assert (await client.post(f"{base(raised)}/pages/1/read", json=read_body(raised["case"], 1, 9))).status_code == 200
    entries = await listed(client, raised)
    first = entries[1]
    term = str(raised["term"])
    assert first["locked"] is False
    assert first["matched"] == [{"term_id": term, "page_no": 1, "word_ids": ["w1", "w2"]}]
    assert sorted(first["raises"], key=lambda r: r["word_ids"]) == [
        {
            "route": "words",
            "reason_key": None,
            "label": None,
            "mention": "negated",
            "term_id": term,
            "word_ids": ["w1", "w2"],
        },
        {"route": "words", "reason_key": None, "label": None, "mention": None, "term_id": term, "word_ids": ["w7"]},
        {
            "route": "codes",
            "reason_key": "zz_reason_code",
            "label": None,
            "mention": None,
            "term_id": None,
            "word_ids": ["w8"],
        },
        {
            "route": "ai_read",
            "reason_key": "zz_reason_ai",
            "label": None,
            "mention": None,
            "term_id": None,
            "word_ids": ["w9"],
        },
    ]
    assert entries[2]["locked"] is True and entries[2]["raises"] == []  # another page is still locked


async def test_reading_through_the_entry_opens_them_too(
    client_for: Any,
    serve: Any,  # noqa: F811
    raised: dict[str, Any],
) -> None:
    client = await client_for(raised["expert"])
    await serve(raised, raised["expert"], 1)
    assert (await listed(client, raised))[1]["locked"] is True  # seeing the picture is not a read
    entry = raised["entries"][1]
    done = await client.post(f"{base(raised)}/entries/{entry}/read", json={"dwell_seconds": 9})
    assert done.status_code == 200
    assert len((await listed(client, raised))[1]["raises"]) == 4


async def test_one_persons_read_opens_nothing_for_another(client_for: Any, raised: dict[str, Any]) -> None:
    expert = await client_for(raised["expert"])
    assert (await expert.post(f"{base(raised)}/pages/1/read", json=read_body(raised["case"], 1, 9))).status_code == 200
    for who in ("assistant", "viewer"):
        got = await (await client_for(raised[who])).get(f"{base(raised)}/entries")
        assert got.status_code == 200, who
        for secret in SECRETS:
            assert f'"{secret}"' not in got.text, (who, secret)


async def test_an_outsider_gets_404(client_for: Any, raised: dict[str, Any]) -> None:
    got = await (await client_for(raised["stranger"])).get(f"{base(raised)}/entries")
    assert got.status_code == 404 and "zz_reason" not in got.text
