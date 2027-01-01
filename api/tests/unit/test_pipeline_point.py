"""The answer shape in which the model points at words and the server reads the values (decision 0049 rule 1).

Pure: no database, no model. Words are made up, except the committed synthetic recordings of T-07b."""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from app.core.ai import pii, provenance
from app.core.packs import default_library
from app.features.pipeline import dates, extract, occurrences, point
from app.features.pipeline.lane_types import PageWord, PointedFact
from tests.support.packs import FIXTURE, LAUNCH

PACK = default_library().combine(*LAUNCH.codes)
FIXTURE_PACK = default_library().combine(*FIXTURE.codes)
RECORDINGS = Path(__file__).parents[1] / "fixtures" / "ai" / "pipeline"


@dataclass(frozen=True)
class Rules:
    mandatory_fields: Mapping[str, Sequence[str]] = field(default_factory=lambda: {"prescription": ("drug",)})
    value_is_not_a_span: Sequence[str] = ()
    span_shapes: Mapping[str, str] = field(
        default_factory=lambda: {
            "prescription.dose": "has_number",
            "prescription.date": "date_like",
            "prescription.drug": "words",
        }
    )


def page(*lines: str, struck: Sequence[str] = (), handwritten: bool = False) -> list[PageWord]:
    words: list[PageWord] = []
    for row, text in enumerate(lines):
        x = 1.0
        for word in text.split():
            word_id = f"w{len(words) + 1}"
            right, y = x + 0.08 * len(word), 1.0 + 0.3 * row
            polygon = (x, y, right, y, right, y + 0.12, x, y + 0.12)
            words.append(PageWord(word_id, word, polygon, handwritten=handwritten, struck=word_id in struck))
            x = right + 0.06
    return words


# w1 Amoxicillin, w2 500mg, w3 daily, w4 12/03/2021
WORDS = page("Amoxicillin 500mg daily", "12/03/2021")


def cite(name: str, *ids: str, **rest: Any) -> dict[str, Any]:
    return {"name": name, "word_ids": list(ids), **rest}


def fact(*fields: dict[str, Any], kind: str = "prescription", **rest: Any) -> dict[str, Any]:
    return {
        "kind": kind,
        "clinician_role": None,
        "entry_anchor": "w1",
        "record_anchor": "w1",
        "fields": list(fields),
        **rest,
    }


def read(
    *facts: dict[str, Any],
    words: list[PageWord] = WORDS,
    rules: Rules | None = None,
    pack: Any = PACK,
    **kwargs: Any,
) -> point.PointResult:
    found = occurrences.segment(words, ())
    return point.read_page({"facts": list(facts)}, words, found, pack, rules or Rules(), "answer-1", **kwargs)


def only(result: point.PointResult) -> PointedFact:
    (one,) = result.facts
    return one


def keys(schema: Any) -> set[str]:
    if isinstance(schema, Mapping):
        return set(schema.get("properties", {})).union(*(keys(v) for v in schema.values()), set())
    if isinstance(schema, list):
        return set().union(*(keys(v) for v in schema), set())
    return set()


def test_the_schema_has_no_value_and_no_printed_dates() -> None:
    for pack in (PACK, FIXTURE_PACK):
        for schema in (point.page_schema(pack), point.output_schema(pack), point.task_for(pack, 1000).schema):
            assert not {"value", "printed_dates"} & keys(schema)
            assert {"entry_anchor", "record_anchor", "fields", "word_ids", "entries", "source_type"} <= keys(schema)
    assert "value" in keys(point.page_schema(PACK, handwriting=True))
    assert "value" in keys(point.page_schema(PACK, Rules(value_is_not_a_span=("prescription.dose",))))
    assert point.task_for(PACK, 1000).max_tokens == 1000


def test_an_anchor_that_was_not_offered_is_refused() -> None:
    for bad in ({"record_anchor": "w2"}, {"entry_anchor": "w99"}, {"record_anchor": None}):
        result = read(fact(cite("drug", "w1"), **bad))
        assert result.facts == () and result.refused == 1 and result.codes == ("anchor_not_offered",)


def test_the_page_offers_only_the_occurrence_anchors() -> None:
    words = page("Dr Zed writes", "Take one")
    pairs = [(w.word_id, w.text) for w in words]
    found = occurrences.segment(words, ())
    text = point.page_text(pairs, "[NAME] writes Take one", found)
    assert text.splitlines() == ["> w1 [NAME]", "w3 writes", "> w4 Take", "w5 one"]
    hidden = point.page_text(pairs, "Dr Zed [NAME] one", found)
    assert hidden.splitlines() == ["> w1 Dr", "w2 Zed", "w3 [NAME]", "> w4", "w5 one"]
    assert "Zed" not in text


def test_the_server_builds_the_value_from_the_cited_words() -> None:
    one = only(read(fact(cite("drug", "w1"), cite("dose", "w2", value="900mg"))))
    assert one.fields["drug"].value == "Amoxicillin"
    assert one.fields["dose"].value == "500mg"
    assert one.value == "Amoxicillin 500mg"
    assert one.word_ids == ("w1", "w2")
    assert (one.occurrence_id, one.entry_anchor, one.answer_ids) == ("w1", "w1", ("answer-1",))
    apart = only(read(fact(cite("date", "w4"), cite("drug", "w1"))))
    assert (apart.word_ids, apart.value) == (("w1", "w4"), "Amoxicillin 12/03/2021")


def test_a_span_of_the_wrong_shape_is_refused() -> None:
    result = read(fact(cite("drug", "w1"), cite("dose", "w3"), cite("date", "w2")))
    assert set(only(result).fields) == {"drug"}
    assert result.refused == 2 and result.codes == ("wrong_shape",)
    assert read(fact(cite("drug", "w1", "w4"))).codes == ("not_contiguous",)
    assert read(fact(cite("drug", "w77"))).codes == ("unknown_word",)
    assert read(fact(cite("nonsense", "w1"))).codes == ("unknown_field",)
    assert read(fact(kind="nonsense")).codes == ("unknown_kind",)
    assert read(fact(cite("drug", "w1"), cite("drug", "w2"))).codes == ("repeated_field",)


def test_a_struck_word_drops_its_field_and_marks_a_missing_mandatory_field_incomplete() -> None:
    struck = page("Amoxicillin 500mg daily", "12/03/2021", struck=("w1",))
    result = read(fact(cite("drug", "w1"), cite("dose", "w2")), words=struck)
    one = only(result)
    assert set(one.fields) == {"dose"} and one.incomplete and result.struck == 1
    assert result.codes == ("crossed_out",)
    optional = read(fact(cite("drug", "w1"), cite("dose", "w2")), words=page("Amoxicillin 500mg", struck=("w2",)))
    assert not only(optional).incomplete
    gone = read(fact(), words=page("Amoxicillin", struck=("w1",)))
    assert gone.facts == () and gone.struck == 1


def test_a_value_is_accepted_only_for_handwriting_or_a_declared_field() -> None:
    answer = fact(cite("drug", "w1", value="amoxicillin"))
    assert only(read(answer)).fields["drug"].value == "Amoxicillin"
    assert only(read(answer, handwriting=True)).fields["drug"].value == "amoxicillin"
    declared = Rules(value_is_not_a_span=("prescription.drug",))
    assert only(read(answer, rules=declared)).fields["drug"].value == "amoxicillin"
    invented = read(fact(cite("drug", "w1", value="Penicillin")), handwriting=True)
    assert only(invented).fields == {} and invented.codes == ("not_in_words",)


def test_a_yes_no_field_cites_words() -> None:
    one = only(read(fact(cite("drug", "w1"), cite("repeat", "w3", yes=True))))
    assert one.fields["repeat"].value is True and one.word_ids == ("w1", "w3")
    assert read(fact(cite("repeat", "w3"))).codes == ("wrong_shape",)
    assert read(fact(cite("drug", "w1", yes=True))).codes == ("wrong_shape",)


def test_a_fact_with_no_fields_takes_its_occurrence_words() -> None:
    one = only(read(fact()))
    assert one.word_ids == ("w1", "w2", "w3") and one.value == "Amoxicillin 500mg daily"
    assert one.fields == {} and one.incomplete


def test_a_role_is_kept_only_when_the_page_prints_it() -> None:
    assert only(read(fact(clinician_role="daily"))).clinician_role == "daily"
    assert only(read(fact(clinician_role="surgeon"))).clinician_role is None


def test_every_fact_kept_passes_the_provenance_check() -> None:
    result = read(fact(cite("drug", "w1"), cite("date", "w4")), fact(), fact(cite("dose", "w2")))
    words = {w.word_id: w.text for w in WORDS}
    assert len(result.facts) == 3
    for one in result.facts:
        for value in one.fields.values():
            assert isinstance(value.value, str)
            provenance.check(value.value, value.word_ids, words)
        # words apart on the page are checked run by run
        assert provenance.atoms(one.value) == provenance.atoms(" ".join(words[i] for i in one.word_ids))
    assert read(fact(), words=page("-- ::")).facts == ()


def test_codes_and_errors_hold_no_page_text() -> None:
    words = page("Zzsecret 500mg", struck=("w2",))
    result = read(
        fact(cite("dose", "w1"), cite("drug", "w2"), cite("Zzsecret", "w1")),
        fact(cite("drug", "w1", value="Zzother")),
        fact(kind="Zzsecret"),
        words=words,
        handwriting=True,
    )
    assert set(result.codes) == {"wrong_shape", "crossed_out", "unknown_field", "not_in_words", "unknown_kind"}
    assert all("zz" not in code.casefold() for code in result.codes)


def test_it_works_for_the_fixture_pack() -> None:
    words = page("zzpulse 72 zzunit")
    rules = Rules(mandatory_fields={"measurement": ("name",)}, span_shapes={"measurement.value": "has_number"})
    answer = fact(cite("name", "w1"), cite("value", "w2"), cite("unit", "w3"), kind="measurement")
    one = only(read(answer, words=words, rules=rules, pack=FIXTURE_PACK))
    assert [one.fields[n].value for n in ("name", "value", "unit")] == ["zzpulse", "72", "zzunit"]
    assert not one.incomplete


def recording(kind: str, name: str) -> Any:
    return json.loads((RECORDINGS / kind / name).read_text())["response"]


@pytest.mark.parametrize("number", ["0001", "0034", "0037", "0463"])
def test_recorded_answers_rewritten_to_point_give_the_same_values(number: str) -> None:
    (scan,) = recording("ocr", f"records-p{number}.json")["pages"]
    words = [PageWord(w["id"], w["text"], tuple(w["polygon"]), w["confidence"]) for w in scan["words"]]
    on_page = {w.word_id: w.text for w in words}
    recorded = [
        f
        for f in recording("answer", f"t07b-records-p{number}.json")["responses"][-1]["output"]["facts"]
        if provenance.supported(f["value"], f["word_ids"], on_page)
    ]
    assert recorded
    found = occurrences.segment(words, ())
    where = {i: o.occurrence_id for o in found for i in o.word_ids}
    name = {"letter": "from", "consultation": "reason"}
    pointed = [
        {
            "kind": f["kind"],
            "clinician_role": f["clinician_role"],
            "entry_anchor": where[f["word_ids"][0]],
            "record_anchor": where[f["word_ids"][0]],
            "fields": [{"name": name[f["kind"]], "word_ids": f["word_ids"]}],
        }
        for f in recorded
    ]
    result = point.read_page({"facts": pointed}, words, found, PACK, Rules(), "recorded")
    assert result.refused == 0
    assert [provenance.atoms(f.value) for f in result.facts] == [provenance.atoms(f["value"]) for f in recorded]


def sent_as(words: list[PageWord], stripped: str) -> str:
    return point.page_text([(w.word_id, w.text) for w in words], stripped, occurrences.segment(words, ()))


def test_the_text_without_marks_is_the_text_the_masking_code_reads() -> None:
    words = page("Dr Zed writes", "Take one")
    text = sent_as(words, "[NAME_1] writes Take one")
    assert point.unmarked(text) == extract.page_text([(w.word_id, w.text) for w in words], "[NAME_1] writes Take one")


def test_a_cited_name_placeholder_stands_for_every_word_of_the_name() -> None:
    words = page("From Alice Smith Clinic")
    sent = sent_as(words, "From [NAME_1] Clinic")
    for cited, said in ((("w2",), "Alice Smith"), (("w2", "w4"), "Alice Smith Clinic"), (("w3",), "Alice Smith")):
        answer = fact(cite("from", *cited), kind="letter")
        one = only(read(answer, words=words, sent=sent))
        assert one.fields["from"].value == said
        assert one.value == said


def test_any_other_cited_placeholder_is_refused() -> None:
    words = page("Amoxicillin 14/02/1951")
    sent = sent_as(words, "Amoxicillin [DATE_OF_BIRTH_1]")
    result = read(fact(cite("drug", "w1"), cite("date", "w2")), words=words, sent=sent)
    assert set(only(result).fields) == {"drug"}
    assert result.refused == 1 and result.codes == ("masked_identifier",)
    whole = read(fact(), words=words, sent=sent)
    assert whole.facts == () and whole.codes == ("masked_identifier",)


TWO_ROWS = ("Amoxicillin 500mg", "Ramipril 5mg")


def test_an_anchor_that_disagrees_with_the_cited_words_is_refused() -> None:
    words = page(*TWO_ROWS)
    result = read(fact(cite("drug", "w3"), cite("dose", "w4")), words=words)
    assert result.facts == () and result.refused == 1 and result.codes == ("anchor_mismatch",)


def test_a_field_from_another_record_is_not_taken() -> None:
    words = page(*TWO_ROWS)
    result = read(fact(cite("drug", "w1"), cite("dose", "w4")), words=words)
    assert set(only(result).fields) == {"drug"} and only(result).value == "Amoxicillin"
    assert result.refused == 1 and result.codes == ("other_record",)
    optional = read(fact(cite("drug", "w1"), cite("quantity", "w4")), words=words)
    assert set(only(optional).fields) == {"drug", "quantity"}
    assert optional.refused == 0 and optional.codes == ("field_elsewhere",)


def test_a_field_in_a_heading_is_kept() -> None:
    words = page("Repeats", "Amoxicillin 500mg")
    anchors = {"record_anchor": "w2", "entry_anchor": "w1"}
    result = read(fact(cite("drug", "w1"), cite("dose", "w3"), **anchors), words=words)
    assert set(only(result).fields) == {"drug", "dose"} and result.refused == 0


def test_a_prescription_and_a_result_keep_their_own_fields() -> None:
    words = page("Amoxicillin 500mg 21", "Sodium 139 mmol/L")
    result = read(
        fact(cite("drug", "w1"), cite("dose", "w2"), cite("quantity", "w3")),
        fact(
            cite("test", "w4"),
            cite("value", "w5"),
            cite("unit", "w6"),
            kind="result",
            record_anchor="w4",
            entry_anchor="w4",
        ),
        words=words,
        rules=Rules(mandatory_fields={"prescription": ("drug",), "result": ("test", "value")}),
    )
    assert result.refused == 0 and result.codes == ()
    got = [{name: (f.value, f.word_ids) for name, f in one.fields.items()} for one in result.facts]
    assert got == [
        {"drug": ("Amoxicillin", ("w1",)), "dose": ("500mg", ("w2",)), "quantity": ("21", ("w3",))},
        {"test": ("Sodium", ("w4",)), "value": ("139", ("w5",)), "unit": ("mmol/L", ("w6",))},
    ]
    assert [one.value for one in result.facts] == ["Amoxicillin 500mg 21", "Sodium 139 mmol/L"]


def test_a_role_the_page_does_not_print_is_coded() -> None:
    result = read(fact(clinician_role="surgeon"))
    assert only(result).clinician_role is None
    assert result.codes == ("role_not_printed",) and result.refused == 0


def at(anchor: str) -> dict[str, str]:
    return {"record_anchor": anchor, "entry_anchor": "w1"}


def test_a_date_above_does_not_refuse_the_record_it_dates() -> None:
    words = page("12/03/2020 Surgery", "Did not attend")
    result = read(fact(cite("date", "w1"), kind="consultation", **at("w3")), words=words)
    assert only(result).value == "12/03/2020" and result.refused == 0


def test_a_date_inside_the_record_agrees_with_its_anchor() -> None:
    words = page("12/03/2020 Surgery", "cough noted")
    result = read(fact(cite("date", "w1"), cite("reason", "w3"), kind="consultation", **at("w1")), words=words)
    assert set(only(result).fields) == {"date", "reason"}
    assert result.refused == 0 and result.codes == ("field_elsewhere",)


def test_a_date_below_the_record_is_not_taken() -> None:
    words = page("Ramipril 5mg", "15/06/2021 Atenolol 50mg")
    result = read(fact(cite("drug", "w1"), cite("date", "w3")), words=words)
    assert set(only(result).fields) == {"drug"} and result.codes == ("other_record",)


def test_a_record_with_its_own_date_takes_no_other() -> None:
    for first in ("12/03/2020 Ramipril 5mg", "March 2020 Ramipril"):
        words = page("15/06/2019 Atenolol 50mg", first)
        drug = "w5" if first[0] == "1" else "w6"
        result = read(fact(cite("drug", drug), cite("date", "w1"), **at("w4")), words=words)
        assert set(only(result).fields) == {"drug"} and result.codes == ("other_record",), first


def test_a_field_spanning_two_records_is_judged_by_the_words_outside() -> None:
    words = [
        PageWord(f"w{n}", text, (x, y, x + 0.4, y, x + 0.4, y + 0.12, x, y + 0.12))
        for n, (text, x, y) in enumerate(
            (("Sodium", 1.0, 1.0), ("Urea", 1.0, 1.3), ("139", 4.0, 1.0), ("5.2", 4.0, 1.3)), start=1
        )
    ]
    rules = Rules(mandatory_fields={"result": ("test", "value")})
    answer = fact(cite("test", "w1", "w2"), cite("value", "w3", "w4"), kind="result")
    result = read(answer, words=words, rules=rules)
    assert result.refused == 2 and result.codes == ("other_record",)
    assert all(not one.fields for one in result.facts)


def test_a_field_taken_from_a_line_above_is_kept_and_coded() -> None:
    for lines, dose, anchor in (
        (("Metformin as directed", "Ramipril 5mg"), "w5", "w4"),
        (("HbA1c", "12/03/2021 48 mmol/mol"), "w3", "w2"),
    ):
        result = read(fact(cite("drug", "w1"), cite("dose", dose), **at(anchor)), words=page(*lines))
        assert set(only(result).fields) == {"drug", "dose"}, lines
        assert result.refused == 0 and result.codes == ("field_elsewhere",), lines


def test_a_line_above_that_a_fact_anchors_on_is_no_heading() -> None:
    words = page("Metformin", "Ramipril")
    result = read(fact(cite("drug", "w1")), fact(cite("drug", "w1"), **at("w2")), words=words)
    assert result.codes == ("anchor_mismatch",) and len(result.facts) == 1
    result = read(
        fact(), fact(cite("drug", "w1"), cite("dose", "w3"), **at("w2")), words=page("Metformin", "Ramipril 5")
    )
    assert result.codes == ("other_record",)


def test_a_line_below_is_no_heading() -> None:
    words = page("Ramipril 5mg", "Metformin")
    result = read(fact(cite("dose", "w2"), cite("drug", "w3")), words=words)
    assert set(only(result).fields) == {"dose"} and result.codes == ("other_record",)


def test_a_run_of_punctuation_apart_from_the_value_is_not_checked() -> None:
    words = page("Amoxicillin daily --")
    one = only(read(fact(cite("drug", "w1"), cite("repeat", "w3", yes=True)), words=words))
    assert one.value == "Amoxicillin --"


def test_a_date_with_its_month_in_words_is_date_like() -> None:
    for written in ("March 2019", "12 Mar 19", "12-Mar-19", "Mar-2019"):
        words = page(written)
        result = read(fact(cite("date", *(w.word_id for w in words)), kind="prescription"), words=words)
        assert only(result).fields["date"].value == written, written
    for other in ("Mar 19", "30 min 20", "12 2019"):
        assert dates.month_dates(other.split(), PACK) == [], other
    assert dates.month_dates("on 12 Mar 19".split(), PACK) == [(1, 2, 3)]


def test_no_word_of_another_identifier_comes_back_through_a_name() -> None:
    words = page("Qan Zorb 14 March 1969 March Qan Zorb")
    plain = extract.plain_text([(w.word_id, w.text) for w in words])
    known: dict[str, Any] = {"pack": PACK, "names": ["Qan Zorb"], "dates_of_birth": [dt.date(1969, 3, 14)]}
    sent = sent_as(words, pii.strip(plain, **known).text)
    found = pii.spans(plain, **known)
    for cited in (w.word_id for w in words):
        result = read(fact(cite("from", cited), kind="letter"), words=words, sent=sent, identifiers=found)
        assert all("1969" not in one.value and "14" not in one.value for one in result.facts), cited


def test_an_empty_text_sent_refuses_every_word() -> None:
    result = read(fact(cite("drug", "w1")), fact(), sent="")
    assert result.facts == () and result.codes == ("masked_identifier",)
