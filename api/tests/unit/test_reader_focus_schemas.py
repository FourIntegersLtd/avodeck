"""Slice B, focused review: what the spot check's description promises is what is sent."""

from __future__ import annotations

from app.features.reader.focus_schemas import FocusSpotCheckOut


def test_the_waiting_words_may_be_absent_before_a_draw_and_the_description_says_so() -> None:
    """Before a draw the answer has no list of waiting words at all (its route test pins the fields sent)."""
    field = FocusSpotCheckOut.model_json_schema(mode="serialization")["properties"]["waiting_words"]
    assert {"type": "null"} in field.get("anyOf", [])
    before = FocusSpotCheckOut(drawn=False, answered=False, focus_version=1, entries=[], sample_size=5)
    assert before.waiting_words is None and "waiting_words" not in before.model_dump(exclude_unset=True)
