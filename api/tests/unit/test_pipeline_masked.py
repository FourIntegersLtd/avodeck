"""WRONG-007: a fact whose words hold a masked name is read back, not refused (rules 2 and 7). Made-up names."""

from __future__ import annotations

import datetime as dt
from typing import Any

from app.core.ai import pii
from app.core.packs import default_library
from app.features.pipeline import extract
from app.features.pipeline.masked import Masked
from tests.support.packs import LAUNCH

NAME = "Anna Maria Testcase"
LETTER = (
    "Dear Doctor Re: Mrs Anna Maria Testcase DOB 05/03/1960 I reviewed Anna Maria Testcase, in clinic today. "
    "Mrs Testcase reports fatigue for six weeks."
)
WORDS = [(f"p1w{n}", text) for n, text in enumerate(LETTER.split(), start=1)]
TEXTS = dict(WORDS)


def sent() -> str:
    stripped = pii.strip(
        extract.plain_text(WORDS),
        pack=default_library().combine(*LAUNCH.codes),
        names=[NAME],
        dates_of_birth=[dt.date(1960, 3, 5)],
    )
    return extract.page_text(WORDS, stripped.text)


def as_the_model_saw(start: str, end: str) -> tuple[str, list[str]]:
    """The run from the line holding `start` to the one holding `end`, as shown: its text and its ids."""
    lines = [line.partition(" ") for line in sent().split("\n")]
    a = next(i for i, (_, _, text) in enumerate(lines) if text == start)
    b = next(i for i, (_, _, text) in enumerate(lines) if i > a and text == end)
    return " ".join(t for _, _, t in lines[a : b + 1]), [w for w, _, _ in lines[a : b + 1]]


def restored(value: str, ids: list[str], **fields: Any) -> dict[str, Any]:
    fact = {"kind": "k", "value": value, "word_ids": ids, "fields": fields}
    answer = {"facts": [fact], "entries": []}
    assert extract.sort_facts(answer, TEXTS, set()).refused == 1, "control: refused as the model gave it"
    back = Masked(WORDS, sent()).restore(answer)
    got = extract.sort_facts(back, TEXTS, set())
    assert (len(got.kept), got.refused, got.codes) == (1, 0, [])
    return dict(got.kept[0])


def test_a_sentence_with_a_masked_name_is_kept_with_the_words_on_the_page() -> None:
    value, ids = as_the_model_saw("reviewed", "today.")
    assert "[NAME_1]" in value and NAME not in value, "the model never saw the name"
    fact = restored(value, ids, plan=value, clinician=None, seen=True)
    assert fact["value"] == "reviewed Anna Maria Testcase, in clinic today."
    assert fact["word_ids"] == [w for w, _ in WORDS[10:17]]
    assert fact["fields"] == {"plan": fact["value"], "clinician": None, "seen": True}


def test_the_name_is_the_one_printed_at_the_cited_place() -> None:
    value, ids = as_the_model_saw("[NAME_1]", "weeks.")
    lines = [line.partition(" ") for line in sent().split("\n")]
    third = [w for w, _, t in lines if t.startswith("[NAME_1]")][2]
    ids = ids[ids.index(third) :]
    fact = restored("[NAME_1] reports fatigue for six weeks.", ids)
    assert fact["value"] == "Testcase reports fatigue for six weeks."


def test_a_value_that_leaves_the_name_out_but_cites_past_it_is_kept() -> None:
    _, ids = as_the_model_saw("reviewed", "clinic")
    assert restored("in clinic", ids)["value"] == "in clinic"


def test_nothing_the_page_does_not_print_is_accepted() -> None:
    _, ids = as_the_model_saw("reviewed", "today.")
    invented = {"kind": "k", "value": "reviewed [NAME_1] in hospital", "word_ids": ids, "fields": {}}
    unknown = {"kind": "k", "value": "reviewed [NAME_9]", "word_ids": ids, "fields": {}}
    back = Masked(WORDS, sent()).restore({"facts": [invented, unknown], "entries": []})
    assert extract.sort_facts(back, TEXTS, set()).refused == 2


def test_any_other_identifier_stays_out() -> None:
    mark = next(t for _, _, t in (line.partition(" ") for line in sent().split("\n")) if t.startswith("[DATE_OF_BIRTH"))
    value, ids = as_the_model_saw("DOB", mark)
    back = Masked(WORDS, sent()).restore(
        {"facts": [{"kind": "k", "value": value, "word_ids": ids, "fields": {}}], "entries": []}
    )
    assert extract.sort_facts(back, TEXTS, set()).refused == 1


def test_an_entry_that_ends_at_a_masked_name_covers_all_of_it() -> None:
    first = next(line.partition(" ")[0] for line in sent().split("\n") if "[NAME_1]" in line)
    entry = {"kind": "k", "first_word_id": "p1w1", "last_word_id": first}
    back = Masked(WORDS, sent()).restore({"facts": [], "entries": [entry]})
    assert TEXTS[back["entries"][0]["last_word_id"]] == "Testcase"


def test_a_fact_dropped_for_a_crossed_out_word_leaves_a_code() -> None:
    fact = {"kind": "k", "value": "clinic", "word_ids": ["p1w17"], "fields": {}}
    got = extract.sort_facts({"facts": [fact]}, TEXTS, {"p1w17"})
    assert (got.kept, got.refused, got.codes) == ([], 0, [extract.CROSSED_OUT])
