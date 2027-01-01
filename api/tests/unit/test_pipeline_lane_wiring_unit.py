"""Wiring the lanes (decision 0049, work package P1f): the pure pieces. The rules adapter, the look at a page's
picture, the masked picture for lane 3 and the figures read from the stored lane reports."""

from __future__ import annotations

import io
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image, ImageDraw

from app.core.ai.ocr import OcrWord
from app.core.config import LaneConfig, LaneSettings
from app.core.packs import default_library
from app.features.pipeline import lane_extract, lane_report, lane_rules, lanes, merge
from app.features.pipeline.lane_types import Occurrence, PageWord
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
        {
            "failed": False,
            "lanes": [_lane(1, ["sweep"], 0, regions_raised=5, sweep_recovered=1, regions_open=4), _lane(2, [], 0)],
        },  # fmt: skip
        {"failed": True, "lanes": [_lane(1, ["check_failure"], 0)]},
    ]
    found = lane_report.summarise(reports)
    assert (found["pages"], found["failed_pages"]) == (5, 1)
    assert found["rates"] == {"first_pass": 0.2, "check_failure": 0.2, "qa_risk": 0.4, "sweep": 0.2}
    assert found["facts_per_lane"] == {1: 7, 2: 3}
    assert found["router"] == {"sampled": 2, "sampled_with_more": 1}
    assert found["sweep"] == {"raised": 5, "recovered": 1, "open": 0}  # what the last lane left


def test_no_pages_give_no_rates() -> None:
    assert lane_report.summarise([])["rates"] == {}


@pytest.mark.anyio
async def test_the_picture_lane_is_never_asked_a_text_question(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real kit refuses a lane 3 call without a picture, so the sweep after its answer asks nothing and what it
    raises stays not asked."""
    combo = BOTH[0]
    pack = default_library().combine(*combo.codes)
    run = object.__new__(lane_extract._Run)
    run.pack, run.rules = pack, lane_rules.adapt(pack.extraction_rules())
    run.date_of = merge.date_reader(pack)
    run.config = LaneSettings(enabled=True, lanes={3: LaneConfig(3, "anthropic.claude-test-v1:0", 5)})
    for name, value in (("ctx", SimpleNamespace(case_id=uuid.uuid4())), ("received", None),
                        ("who", SimpleNamespace(dates_of_birth=()))):  # fmt: skip
        monkeypatch.setattr(run, name, value, raising=False)
    monkeypatch.setattr(lanes.HashSampler, "__call__", lambda self, purpose, rate: False)

    async def asked(*args: object) -> Any:
        raise AssertionError("the picture lane was sent a text question")

    monkeypatch.setattr(run, "ask_regions", asked)
    words = [PageWord("p1w1", "12/03/2021", (0.1, 0.1, 0.9, 0.1, 0.9, 0.3, 0.1, 0.3), 0.99)]
    loaded = SimpleNamespace(
        ordered=[("p1w1", "12/03/2021")], struck=set(), masked=SimpleNamespace(restore=lambda a: a)
    )
    page = lane_extract._Page(
        uuid.uuid4(), 1, loaded, words, (Occurrence("p1w1", "line", ("p1w1",)),), "> p1w1 12/03/2021",
        "p1w1 12/03/2021", "", [], True,
    )  # fmt: skip
    answer: dict[str, Any] = {"page_no": 1, "source_type": None, "facts": [], "entries": []}
    await run.lane_on(3, page, answer)
    (line,) = page.report
    assert line["regions_raised"] == line["regions_open"] == 1
    assert [r.reason for r in page.asked[0][1]] == ["not_asked"]
