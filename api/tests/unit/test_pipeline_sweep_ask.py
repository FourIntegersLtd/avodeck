"""The sweep's one short question and the reading of its answer (decision 0049 rules 1 and 3)."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any

from app.core.packs import default_library
from app.features.pipeline import sweep, sweep_ask
from app.features.pipeline.lane_types import (
    Candidate,
    FieldValue,
    Occurrence,
    PageWord,
    PointedFact,
    UnresolvedRegion,
)
from tests.unit.test_pipeline_sweep import Rules

PACK = default_library().combine("zz-test", "zz-case", "zz-specialty")
WORDS = [PageWord(f"w{n}", text) for n, text in enumerate("Zzname 12 zzu zzache more words".split(), 1)]
PAGE_TEXT = "w1 [NAME]\nw2 12\nw3 zzu\nw4 zzache\nw5 more\nw6 words"
FIRST = Candidate("w2:region", ("number_unit",), ("measurement",), ("w2", "w3"), "w2", {"polarity": "stated"})
SECOND = Candidate("w4:region", ("diagnosis",), ("measurement",), ("w4",), "w4", {"polarity": "negated"})


def region(candidate_id: str, has_fact: bool = False, **more: Any) -> dict[str, Any]:
    empty: dict[str, Any] = {"kind": None, "entry_anchor": None, "record_anchor": None, "fields": []}
    return {"candidate_id": candidate_id, "has_fact": has_fact, **empty, **more}


def pointed(candidate_id: str = "w2:region", **more: Any) -> dict[str, Any]:
    answer = {
        "kind": "measurement",
        "entry_anchor": "w1",
        "record_anchor": "w2",
        "fields": [{"name": "value", "word_ids": ["w2"]}, {"name": "unit", "word_ids": ["w3"]}],
    }
    return region(candidate_id, True, **{**answer, **more})


def read(*regions: Mapping[str, Any], batch: tuple[Candidate, ...] = (FIRST, SECOND)) -> sweep_ask.SweepAnswer:
    return sweep_ask.read_answer({"regions": list(regions)}, batch, WORDS, PACK)


def test_a_pointed_answer_is_read() -> None:
    got = read(pointed(), region("w4:region"))
    assert got.pointed == (
        sweep_ask.PointedAnswer("w2:region", "measurement", "w1", "w2", (("value", ("w2",)), ("unit", ("w3",)))),
    )
    assert got.refused == 0


def test_the_question_holds_only_stripped_text() -> None:
    asked = sweep_ask.question((FIRST, SECOND), PAGE_TEXT)
    assert PAGE_TEXT in asked
    assert "Zzname" not in asked
    rest = asked.replace(PAGE_TEXT, "")
    assert "zzache" not in rest and "zzu" not in rest
    assert "w2:region" in rest and "w4:region" in rest and "polarity=negated" in rest


def test_an_answer_about_a_region_not_asked_is_refused() -> None:
    got = read(pointed("w9:region"), region("w4:region"), batch=(SECOND,))
    assert (got.pointed, got.refused) == ((), 1)


def test_a_region_with_no_fact_gets_its_label() -> None:
    got = read(region("w2:region"), region("w4:region"))
    assert got.unresolved == (UnresolvedRegion(("w2", "w3"), "no_fact"), UnresolvedRegion(("w4",), "no_fact"))


def test_a_low_confidence_region_with_no_fact_is_unreadable() -> None:
    smudge = Candidate("w5:region", ("low_confidence",), (), ("w5",))
    assert read(region("w5:region"), batch=(smudge,)).unresolved == (UnresolvedRegion(("w5",), "unreadable"),)


def test_a_region_left_out_of_the_answer_is_not_asked_not_no_fact() -> None:
    got = read(region("w2:region"))
    assert got.unresolved[1] == UnresolvedRegion(("w4",), "not_asked")
    assert sweep_ask.read_answer(None, (SECOND,), WORDS, PACK).unresolved == (UnresolvedRegion(("w4",), "not_asked"),)


def test_an_answer_that_cannot_be_used_leaves_the_region_not_asked() -> None:
    for bad in (
        pointed(kind="nonsense"),
        pointed(record_anchor="w99"),
        pointed(fields=[{"name": "value", "word_ids": ["w99"]}]),
        pointed(fields=[{"name": "duration_minutes", "word_ids": ["w2"]}]),  # another kind's field
        pointed(fields=[]),
    ):
        got = read(bad, batch=(FIRST,))
        assert (got.pointed, got.unresolved) == ((), (UnresolvedRegion(("w2", "w3"), "not_asked"),)), bad


def test_an_answer_citing_a_struck_word_is_struck() -> None:
    words = [PageWord("w1", "a"), PageWord("w2", "12", struck=True), PageWord("w3", "zzu")]
    got = sweep_ask.read_answer({"regions": [pointed()]}, (FIRST,), words, PACK)
    assert (got.pointed, got.unresolved) == ((), (UnresolvedRegion(("w2", "w3"), "struck"),))


def test_two_answers_that_disagree_about_a_region_are_a_conflict() -> None:
    got = read(pointed(), region("w2:region"), batch=(FIRST,))
    assert (got.pointed, got.unresolved) == ((), (UnresolvedRegion(("w2", "w3"), "conflict"),))


def _strings(schema: Any) -> Iterator[Mapping[str, Any]]:
    if isinstance(schema, Mapping):
        kind = schema.get("type")
        if kind == "string" or (isinstance(kind, list) and "string" in kind):
            yield schema
        for value in schema.values():
            yield from _strings(value)
    elif isinstance(schema, list):
        for value in schema:
            yield from _strings(value)


def test_the_answer_shape_has_no_free_text() -> None:
    task = sweep_ask.task_for(PACK, 2000)
    assert (task.task_id, task.max_tokens) == ("T-07s", 2000)
    for string in _strings(task.schema):
        assert "enum" in string or string["maxLength"] <= 40, string
    properties = task.schema["properties"]["regions"]["items"]["properties"]
    assert set(properties) == {"candidate_id", "has_fact", "kind", "entry_anchor", "record_anchor", "fields"}
    assert "value" not in properties


def test_an_answer_citing_only_words_outside_its_region_does_not_close_it() -> None:
    got = read(pointed("w4:region", fields=[{"name": "value", "word_ids": ["w2"]}]), batch=(SECOND,))
    assert (got.pointed, got.unresolved) == ((), (UnresolvedRegion(("w4",), "not_asked"),))


def test_a_bad_second_answer_leaves_the_region_unresolved() -> None:
    got = read(pointed(), pointed(fields=[{"name": "value", "word_ids": ["w99"]}]), batch=(FIRST,))
    assert len(got.pointed) == 1
    assert (got.unresolved, got.refused) == ((UnresolvedRegion(("w2", "w3"), "not_asked"),), 0)


def _after(line: str, cited: str, *answered: UnresolvedRegion) -> tuple[tuple[UnresolvedRegion, ...], list[Candidate]]:
    """Ask about a line's candidates, answer with one fact citing one word, and see what stays open."""
    words = [PageWord(f"w{n}", text) for n, text in enumerate(line.split(), 1)]
    row = [Occurrence("w1", "row", tuple(w.word_id for w in words))]
    asked = sweep.candidates(words, row, (), PACK, Rules())
    word_id = next(w.word_id for w in words if w.text == cited)
    held = PointedFact("measurement", "w1", "w1", {"value": FieldValue(cited, (word_id,))}, cited, (word_id,))
    answer = sweep_ask.SweepAnswer((), answered, 0)
    return sweep_ask.still_open(asked, answer, words, row, [held], PACK, Rules()), list(asked)


def test_a_region_closed_by_one_of_its_words_stays_open_while_it_is_still_raised() -> None:
    for line, cited in (("zzalpha 12 zzu", "zzu"), ("zzdrug 5 mg zzdaily zzache", "mg")):
        left, asked = _after(line, cited)
        assert left == (UnresolvedRegion(asked[0].word_ids, "unresolved_after_escalation"),), line


def test_a_region_the_answer_gave_a_reason_keeps_it() -> None:
    said = UnresolvedRegion(("w1", "w2", "w3"), "no_fact")
    assert _after("zzalpha 12 zzu", "zzu", said)[0] == (said,)


def test_a_region_that_is_no_longer_raised_is_closed() -> None:
    assert _after("took zzache", "zzache")[0] == ()


def test_a_field_of_another_kind_makes_the_answer_unusable() -> None:
    fields = [{"name": "value", "word_ids": ["w2"]}, {"name": "duration_minutes", "word_ids": ["w3"]}]
    got = read(pointed(fields=fields), batch=(FIRST,))
    assert (got.pointed, got.unresolved) == ((), (UnresolvedRegion(("w2", "w3"), "not_asked"),))
