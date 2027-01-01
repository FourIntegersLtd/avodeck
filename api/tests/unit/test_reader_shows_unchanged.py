"""`repo.shows_unchanged` (ADR 0050, rule 2): a value nobody is changing may have its words apart on the page, only
while the v4 pipeline is switched on, and each unbroken run of its words is read on its own."""

from __future__ import annotations

import pytest

from app.features.reader import repo

FLAGS = ("PIPELINE_LANES", "PIPELINE_PROGRESSIVE_READY")
WORDS = {"w1": "9", "w2": "7", "w3": "ug/L", "w4": "<", "w5": "7", "w6": "60", "w7": "+", "w8": "%"}


@pytest.fixture(autouse=True)
def flags_off(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in FLAGS:
        monkeypatch.delenv(name, raising=False)


def test_with_the_flags_off_the_words_must_be_one_run() -> None:
    assert repo.shows_unchanged("9 7", ["w1", "w2"], WORDS)
    assert not repo.shows_unchanged("9 ug/L", ["w1", "w3"], WORDS)


@pytest.mark.parametrize("flag", FLAGS)
def test_with_either_flag_on_the_words_may_be_apart(monkeypatch: pytest.MonkeyPatch, flag: str) -> None:
    monkeypatch.setenv(flag, "true")
    assert repo.shows_unchanged("9 ug/L", ["w1", "w3"], WORDS)


@pytest.mark.parametrize(
    ("value", "cited"),
    [("<60", ["w4", "w6"]), ("9%", ["w1", "w8"]), ("9", ["w1", "w7"])],
    ids=["a_sign_far_from_its_number", "a_percent_far_from_its_number", "a_cited_sign_left_over"],
)
def test_words_apart_are_never_read_as_one(monkeypatch: pytest.MonkeyPatch, value: str, cited: list[str]) -> None:
    monkeypatch.setenv("PIPELINE_PROGRESSIVE_READY", "true")
    assert not repo.shows_unchanged(value, cited, WORDS)
