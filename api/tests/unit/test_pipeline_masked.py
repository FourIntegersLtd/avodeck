"""WRONG-007: a fact whose words hold a masked name is read back, not refused (rules 2 and 7). Made-up names."""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest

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


def page(text: str) -> tuple[list[tuple[str, str]], str]:
    words = [(f"p1w{n}", t) for n, t in enumerate(text.split(), start=1)]
    stripped = pii.strip(
        extract.plain_text(words), pack=default_library().combine(*LAUNCH.codes), names=[NAME], dates_of_birth=[]
    )
    return words, extract.page_text(words, stripped.text)


@pytest.mark.parametrize(
    "sentence",
    [
        "I reviewed Mrs Anna Testcase in clinic",
        "I reviewed TESTCASE Anna in clinic",
        "I reviewed Testcase, Anna in clinic",
        "I reviewed Anna/Maria in clinic",
        "I reviewed (Anna Maria Testcase) in clinic",
        "I reviewed Anna Testcase's notes in clinic",
    ],
)
def test_a_name_in_any_written_form_is_read_back(sentence: str) -> None:
    words, shown = page(sentence)
    lines = [line.partition(" ") for line in shown.split("\n")]
    copied = {"kind": "k", "value": " ".join(t for _, _, t in lines), "word_ids": [w for w, _, _ in lines]}
    assert "[NAME_" in copied["value"]
    back = Masked(words, shown).restore({"facts": [copied], "entries": []})
    (fact,) = extract.sort_facts(back, dict(words), set()).kept
    assert fact["value"] == sentence


def test_a_later_way_of_writing_the_name_is_read_where_the_words_say_it() -> None:
    words, shown = page("Anna Maria Testcase attended. Mrs Testcase reports fatigue")
    lines = [line.partition(" ") for line in shown.split("\n")]
    fact = {"kind": "k", "value": "Mrs [NAME_1] reports fatigue", "word_ids": [w for w, _, _ in lines], "fields": {}}
    back = Masked(words, shown).restore({"facts": [fact], "entries": []})
    assert back["facts"][0]["value"] == "Mrs Testcase reports fatigue"


def test_a_field_that_is_only_a_name_is_filled_in_when_the_page_prints_it_one_way() -> None:
    def clinician(text: str) -> str:
        words, shown = page(text)
        fact = {"kind": "k", "value": "attended", "word_ids": ["p1w4"], "fields": {"clinician": "[NAME_1]"}}
        return str(Masked(words, shown).restore({"facts": [fact], "entries": []})["facts"][0]["fields"]["clinician"])

    assert clinician("Anna Maria Testcase attended today") == NAME
    two = clinician("Anna Maria Testcase attended today. Seen by Dr Paul Testcase who agrees")
    assert two == "[NAME_1]", "which of the two is meant cannot be told, so the field is dropped"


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


def test_a_page_with_no_words_has_nothing_to_read_back() -> None:
    answer: dict[str, Any] = {"facts": [], "entries": []}
    assert Masked([], "").restore(answer) == answer


@pytest.mark.parametrize("on_case", ["ANNA MARIA TESTCASE", "Anna Maria Testcase", "Anna Testcase"])
def test_the_value_is_spelled_as_the_page_prints_it_however_the_case_spells_the_name(on_case: str) -> None:
    """Rule 2: a stored value is the words on the page. So a name corrected on the case later does not rewrite a
    fact already stored: reading it back takes the page's words, never the case's spelling."""
    words = [(f"p1w{n}", t) for n, t in enumerate("I saw anna Testcase in clinic".split(), start=1)]
    stripped = pii.strip(
        extract.plain_text(words), pack=default_library().combine(*LAUNCH.codes), names=[on_case], dates_of_birth=[]
    )
    lines = [line.partition(" ") for line in extract.page_text(words, stripped.text).split("\n")]
    fact = {"kind": "k", "value": " ".join(t for _, _, t in lines), "word_ids": [w for w, _, _ in lines]}
    back = Masked(words, extract.page_text(words, stripped.text)).restore({"facts": [fact], "entries": []})
    assert back["facts"][0]["value"] == "I saw anna Testcase in clinic"


TWO = ["Anna Testcase", "Paul Sample"]


def two_people(text: str) -> tuple[list[tuple[str, str]], str, Masked]:
    """A page naming two people, stripped and read back the way the pipeline does it."""
    words = [(f"p1w{n}", t) for n, t in enumerate(text.split(), start=1)]
    pack = default_library().combine(*LAUNCH.codes)
    plain = extract.plain_text(words)
    shown = extract.page_text(words, pii.strip(plain, pack=pack, names=TWO).text)
    return words, shown, Masked(words, shown, pii.spans(plain, pack=pack, names=TWO))


@pytest.mark.parametrize(
    ("page_says", "copied", "printed"),
    [
        ("Seen with Anna Testcase Paul Sample today", "[NAME_2] today", "Paul Sample today"),
        ("Seen with Anna Testcase Paul Sample today", "Seen with [NAME_1]", "Seen with Anna Testcase"),
        ("Seen with Anna Testcase Paul Sample today", "with [NAME_1] [NAME_2]", "with Anna Testcase Paul Sample"),
        ("Paul Sample, Anna Testcase attended", "[NAME_2] attended", "Anna Testcase attended"),
        ("Re Anna Testcase Anna attended", "[NAME_1] attended", "Anna attended"),
    ],
)
def test_one_of_two_names_printed_side_by_side_is_read_back(page_says: str, copied: str, printed: str) -> None:
    """Two masked names with nothing but space or a comma between them are one line under one id; a sentence that
    quotes only one of them is still the page's words."""
    words, shown, hidden = two_people(page_says)
    ids = [line.partition(" ")[0] for line in shown.split("\n")]
    texts = [line.partition(" ")[2] for line in shown.split("\n")]
    shared = next(i for i, t in enumerate(texts) if t.count("[NAME_") == 2)
    cited = ids[: shared + 1] if copied.startswith(("Seen", "with")) else ids[shared:]
    fact = {"kind": "k", "value": copied, "word_ids": cited, "fields": {}}
    back = hidden.restore({"facts": [fact], "entries": []})
    assert back["facts"][0]["value"] == printed
    assert extract.sort_facts(back, dict(words), set()).refused == 0


def test_a_field_naming_one_of_two_adjacent_people_is_filled_in() -> None:
    _, shown, hidden = two_people("Seen with Anna Testcase Paul Sample today")
    fact = {"kind": "k", "value": "today", "word_ids": ["p1w7"], "fields": {"clinician": "[NAME_2]"}}
    assert hidden.restore({"facts": [fact], "entries": []})["facts"][0]["fields"]["clinician"] == "Paul Sample"


@pytest.mark.parametrize(
    ("page_says", "field", "filled"),
    [
        ("Seen by Sample Paul today", "[NAME_1] [NAME_1]", "Sample Paul"),
        ("Seen by Paul Sample, Anna Testcase today", "[NAME_1], [NAME_2]", "Paul Sample, Anna Testcase"),
        ("Sample Paul record. Later Paul Sample attended", "[NAME_1]", "Paul Sample"),
    ],
    ids=["one person, surname first", "two people together", "a surname-first heading"],
)
def test_a_name_only_field_still_takes_the_whole_of_what_one_line_printed(
    page_says: str, field: str, filled: str
) -> None:
    """A field naming a whole line, or a name one line printed alone, is filled in as before the line was split."""
    words, shown, hidden = two_people(page_says)
    fact = {"kind": "k", "value": words[-1][1], "word_ids": [words[-1][0]], "fields": {"clinician": field}}
    assert hidden.restore({"facts": [fact], "entries": []})["facts"][0]["fields"]["clinician"] == filled, shown
