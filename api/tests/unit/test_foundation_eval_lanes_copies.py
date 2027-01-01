"""A copy settled before any model call is no failed page, and its expected facts are looked for on its original."""

from __future__ import annotations

from typing import Any

from app.evals import lanes_report


def page(*words: str, **more: Any) -> dict[str, Any]:
    listed = [{"id": f"w{i}", "text": w, "struck": False, "conf": 1.0} for i, w in enumerate(words)]
    return {"words": listed, "source_type": "result", "reason": None, "failed": False, "copy_of": None, **more}


def skipped(of: int, *words: str) -> dict[str, Any]:
    return page(*words, source_type=None, failed=True, copy=True, copy_of=of)


def wanted(number: int, value: str) -> dict[str, Any]:
    return {"page": number, "kind": "result", "value": value, "quote": value, "fields": {}}


def stored(number: int, value: str) -> dict[str, Any]:
    fact = {"page": number, "kind": "result", "value": value, "fields": {}, "word_ids": ["w0"]}
    return {**fact, "lane": "lane1", "answer_ids": []}


def figures(pages: dict[str, Any], found: list[Any], gold: list[Any], **state: Any) -> dict[str, tuple[float, float]]:
    truth = {"facts": gold, "pages": [{"page": int(n), "source_key": "result"} for n in pages]}
    got = lanes_report.figures({"pages": pages, "facts": found, "reports": [], **state}, [], truth)
    return {f["name"]: (f["part"], f["whole"]) for f in got}


def test_a_skipped_copy_is_counted_as_a_copy_not_a_failure() -> None:
    got = figures({"1": page("143"), "2": skipped(1, "143")}, [stored(1, "143")], [wanted(1, "143")])
    assert got["pages_failed"] == (0, 2)
    assert got["pages_copies_not_read"] == (1, 2)
    assert got["source_type"] == (1, 1)


def test_a_fact_expected_on_the_copy_is_found_on_its_original() -> None:
    got = figures({"1": page("143"), "2": skipped(1, "143")}, [stored(1, "143")], [wanted(2, "143")])
    assert got["recall.blended"] == (1, 1)
    assert got["precision.blended"] == (1, 1)


def test_a_fact_expected_on_both_pages_is_expected_once() -> None:
    gold = [wanted(1, "143"), wanted(2, "143")]
    assert figures({"1": page("143"), "2": skipped(1, "143")}, [stored(1, "143")], gold)["recall.blended"] == (1, 1)


def test_a_fact_only_the_wrongly_skipped_page_held_is_a_miss() -> None:
    gold = [wanted(1, "143"), wanted(2, "99")]
    assert figures({"1": page("143"), "2": skipped(1, "99")}, [stored(1, "143")], gold)["recall.blended"] == (1, 2)


def test_a_stopped_run_expects_the_copys_facts_when_it_read_the_original() -> None:
    pages = {"1": page("143"), "2": skipped(1, "143"), "3": page("7")}
    got = figures(pages, [stored(1, "143")], [wanted(2, "143"), wanted(3, "7")], read=[1])
    assert got["recall.blended"] == (1, 1)


def test_a_copy_that_was_read_is_scored_on_its_own_page() -> None:
    pages = {"1": page("143"), "2": page("143", copy=True, copy_of=1)}
    got = figures(pages, [stored(1, "143"), stored(2, "143")], [wanted(1, "143"), wanted(2, "143")])
    assert got["recall.blended"] == (2, 2)
    assert got["pages_copies_not_read"] == (0, 2)


def test_a_page_that_failed_and_is_no_copy_still_fails() -> None:
    got = figures({"1": page("143", failed=True)}, [], [wanted(1, "143")])
    assert got["pages_failed"] == (1, 1)
    assert got["recall.blended"] == (0, 1)


def test_a_page_a_model_was_asked_about_and_failed_on_is_a_failure_though_later_found_to_be_a_copy() -> None:
    asked = {"page": 2, "failed": True, "lanes": []}
    pages = {"1": page("143"), "2": skipped(1, "143")}
    got = figures(pages, [stored(1, "143")], [wanted(1, "143"), wanted(2, "143")], reports=[asked])
    assert got["pages_failed"] == (1, 2)
    assert got["pages_copies_not_read"] == (0, 2)
    assert got["recall.blended"] == (1, 2)


def test_the_same_value_on_another_date_is_another_fact() -> None:
    gold = [{**wanted(1, "143"), "event_date": "2020-01-01"}, {**wanted(2, "143"), "event_date": "2021-01-01"}]
    assert figures({"1": page("143"), "2": skipped(1, "143")}, [stored(1, "143")], gold)["recall.blended"] == (1, 2)


def test_a_skipped_copy_is_not_a_page_read() -> None:
    got = figures({"1": page("143"), "2": skipped(1, "143")}, [stored(1, "143")], [wanted(1, "143")])
    assert got["pages_read"] == (1, 2)
