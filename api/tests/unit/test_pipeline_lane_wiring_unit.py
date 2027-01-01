"""Wiring the lanes (decision 0049, work package P1f): the pure pieces. The rules adapter, the look at a page's
picture, the masked picture for lane 3 and the figures read from the stored lane reports."""

from __future__ import annotations

import io

import pytest
from PIL import Image, ImageDraw

from app.core.ai.ocr import OcrWord
from app.features.pipeline import lane_extract, lane_report, lane_rules, lanes
from app.core.packs import default_library
from tests.support.packs import BOTH, Combo

BOX = (0.5, 0.5, 1.5, 0.5, 1.5, 0.75, 0.5, 0.75)  # inches
SIZE = (4.0, 2.0)


def picture(*marks: tuple[int, int, int, int]) -> bytes:
    image = Image.new("RGB", (600, 300), "white")
    draw = ImageDraw.Draw(image)
    for mark in marks:
        draw.rectangle(mark, fill="black")
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
def test_the_adapter_gives_each_module_the_shape_it_reads(combo: Combo) -> None:
    source = default_library().combine(*combo.codes).extraction_rules()
    rules = lane_rules.adapt(source)
    assert rules.sweep_terms == source.sweep["terms"]
    assert rules.sweep_not_a_fact == source.sweep["not_a_fact"]
    assert {r["kind"]: r["sample_rate"] for r in rules.high_stakes} == dict(source.high_stakes)
    assert rules.mandatory_fields == source.mandatory_fields
    assert rules.identity_fields == source.identity_fields
    assert rules.clause_splitters == source.clause_splitters
    assert rules.sweep == source.sweep and rules.context == source.context
    assert isinstance(rules, object) and lanes.RouterRules  # the router's slot is the list above


def test_a_white_picture_with_no_words_is_blank() -> None:
    assert lane_extract.look_at(picture(), [], SIZE) == (True, False)


def test_ink_outside_the_word_boxes_is_seen_and_ink_inside_them_is_not() -> None:
    assert lane_extract.look_at(picture((80, 80, 220, 105)), [BOX], SIZE) == (False, False)
    assert lane_extract.look_at(picture((300, 200, 400, 240)), [BOX], SIZE) == (False, True)


@pytest.mark.parametrize("data,size", [(None, SIZE), (b"not a picture", SIZE), (picture(), None)])
def test_when_the_picture_cannot_be_judged_the_page_stays_out_of_lane_0(
    data: bytes | None, size: tuple[float, float] | None
) -> None:
    assert lane_extract.look_at(data, [BOX], size) == (None, True)


def test_lane_3_gets_a_picture_only_when_the_mask_is_sure() -> None:
    sure = [OcrWord("p1w1", "clear", BOX, 0.99)]
    unsure = [OcrWord("p1w1", "clear", BOX, 0.1)]
    assert lane_extract.masked_picture(picture(), sure, SIZE, [], [], None) is not None
    assert lane_extract.masked_picture(picture(), unsure, SIZE, [], [], None) is None
    assert lane_extract.masked_picture(None, sure, SIZE, [], [], None) is None


def _lane(n: int, groups: list[str], added: int, **more: object) -> dict[str, object]:
    return {"lane": n, "groups": groups, "added": added, "regions_raised": 0, "regions_open": 0,
            "sweep_recovered": 0, **more}  # fmt: skip


def test_the_rates_are_read_from_stored_rows_and_leave_failed_pages_out() -> None:
    reports = [
        {"failed": False, "lanes": [_lane(1, [], 3)]},
        {"failed": False, "lanes": [_lane(1, ["check_failure"], 1), _lane(2, [], 2)]},
        {"failed": False, "lanes": [_lane(1, ["qa"], 1), _lane(2, [], 1)]},
        {"failed": False, "lanes": [_lane(1, ["qa"], 2), _lane(2, [], 0)]},
        {"failed": False, "lanes": [_lane(1, ["sweep"], 0, regions_raised=5, sweep_recovered=1, regions_open=4),
                                    _lane(2, [], 0)]},  # fmt: skip
        {"failed": True, "lanes": [_lane(1, ["check_failure"], 0)]},
    ]
    found = lane_report.summarise(reports)
    assert (found["pages"], found["failed_pages"]) == (5, 1)
    assert found["rates"] == {"first_pass": 0.2, "check_failure": 0.2, "qa_risk": 0.4, "sweep": 0.2}
    assert found["facts_per_lane"] == {1: 7, 2: 3}
    assert found["router"] == {"sampled": 2, "sampled_with_more": 1}
    assert found["sweep"] == {"raised": 5, "recovered": 1, "open": 4}


def test_no_pages_give_no_rates() -> None:
    assert lane_report.summarise([])["rates"] == {}
