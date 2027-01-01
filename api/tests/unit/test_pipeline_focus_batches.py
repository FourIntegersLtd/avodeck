"""The screening batch sizer (ninth review 6.1 to 6.5, seventh review D.2 to D.4): which entries and which issues
go in each call, sized by counted tokens. The counts here are made-up numbers handed to the planner."""

from __future__ import annotations

import random
from collections.abc import Sequence

import pytest

from app.core.config import ConfigError, FocusBatchSettings, focus_batch_settings
from app.features.pipeline import focus_batches
from app.features.pipeline.focus_batches import Batch, Plan

ISSUES = tuple(f"i{n}" for n in range(1, 22))


def _settings(**changes: int) -> FocusBatchSettings:
    return FocusBatchSettings(**changes)


def _plan(sizes: Sequence[int], issues: int = 1, settings: FocusBatchSettings | None = None) -> Plan[int, str]:
    """Entries are their positions; `sizes[position]` is what the counting function says of each."""
    return focus_batches.plan(range(len(sizes)), ISSUES[:issues], sizes.__getitem__, settings or _settings(), key=int)


def _entries(plan: Plan[int, str]) -> list[tuple[int, ...]]:
    return [batch.entries for batch in plan.batches]


def test_the_defaults_are_the_as_built_values() -> None:
    assert focus_batch_settings({}) == FocusBatchSettings(
        output_base_tokens=14,
        output_tokens_per_issue=80,
        output_margin_percent=15,
        max_entries=60,
        input_limit=12_000,
        entry_ceiling=40_000,
        group_size=10,
        output_cap=8192,
    )


@pytest.mark.parametrize(
    ("name", "field"),
    [
        ("FOCUS_BATCH_OUTPUT_BASE_TOKENS", "output_base_tokens"),
        ("FOCUS_BATCH_OUTPUT_TOKENS_PER_ISSUE", "output_tokens_per_issue"),
        ("FOCUS_BATCH_OUTPUT_MARGIN_PERCENT", "output_margin_percent"),
        ("FOCUS_BATCH_MAX_ENTRIES", "max_entries"),
        ("FOCUS_BATCH_INPUT_TOKENS", "input_limit"),
        ("FOCUS_BATCH_ENTRY_CEILING_TOKENS", "entry_ceiling"),
        ("FOCUS_BATCH_ISSUE_GROUP_SIZE", "group_size"),
        ("FOCUS_BATCH_OUTPUT_CAP_TOKENS", "output_cap"),
    ],
)
def test_each_setting_is_read_from_the_environment(name: str, field: str) -> None:
    assert getattr(focus_batch_settings({name: "50000"} if field == "entry_ceiling" else {name: "20"}), field) == (
        50_000 if field == "entry_ceiling" else 20
    )


@pytest.mark.parametrize(
    "env",
    [
        {"FOCUS_BATCH_OUTPUT_BASE_TOKENS": "-1"},
        {"FOCUS_BATCH_OUTPUT_TOKENS_PER_ISSUE": "0"},
        {"FOCUS_BATCH_OUTPUT_MARGIN_PERCENT": "-1"},
        {"FOCUS_BATCH_OUTPUT_MARGIN_PERCENT": "100"},
        {"FOCUS_BATCH_MAX_ENTRIES": "0"},
        {"FOCUS_BATCH_INPUT_TOKENS": "0"},
        {"FOCUS_BATCH_ENTRY_CEILING_TOKENS": "11999"},
        {"FOCUS_BATCH_ENTRY_CEILING_TOKENS": "", "FOCUS_BATCH_INPUT_TOKENS": "40001"},
        {"FOCUS_BATCH_ISSUE_GROUP_SIZE": "0"},
        {"FOCUS_BATCH_OUTPUT_CAP_TOKENS": "many"},
    ],
)
def test_a_wrong_setting_is_refused_by_name(env: dict[str, str]) -> None:
    with pytest.raises(ConfigError, match=next(iter(env))):
        focus_batch_settings(env)


@pytest.mark.parametrize(
    ("cap", "expected"),
    [(8192, {1: 60, 3: 27, 5: 16, 10: 8}), (16_384, {1: 60, 3: 54, 5: 33, 10: 17})],
)
def test_entries_per_call_match_the_ninth_review(cap: int, expected: dict[int, int]) -> None:
    settings = _settings(output_cap=cap)
    assert {n: focus_batches.entries_per_call(n, settings) for n in expected} == expected


def test_the_output_bound_is_the_wrapper_and_one_row_for_each_issue() -> None:
    assert [focus_batches.output_bound(n, _settings()) for n in (1, 3, 5, 10)] == [94, 254, 414, 814]


@pytest.mark.parametrize("issues", [1, 3, 5, 10])
def test_a_call_closes_at_k_entries(issues: int) -> None:
    k = focus_batches.entries_per_call(issues, _settings())
    for count, sizes in ((k - 1, [k - 1]), (k, [k]), (k + 1, [k, 1])):
        assert [len(b) for b in _entries(_plan([1] * count, issues))] == sizes


@pytest.mark.parametrize(("last", "batches"), [(5999, [(0, 1)]), (6000, [(0, 1)]), (6001, [(0,), (1,)])])
def test_a_call_closes_at_the_input_limit(last: int, batches: list[tuple[int, ...]]) -> None:
    assert _entries(_plan([6000, last])) == batches


@pytest.mark.parametrize("size", [11_999, 12_000])
def test_an_entry_within_the_input_limit_shares_a_call(size: int) -> None:
    assert _entries(_plan([size, 12_000 - size])) == [(0, 1)]


@pytest.mark.parametrize("size", [12_001, 39_999, 40_000])
def test_an_entry_over_the_input_limit_goes_alone(size: int) -> None:
    plan = _plan([1, size, 1])
    assert (_entries(plan), plan.too_long) == ([(0,), (1,), (2,)], ())


def test_an_entry_over_the_ceiling_is_too_long_and_in_no_call() -> None:
    plan = _plan([1, 40_001, 1], issues=11)
    assert plan.too_long == (1,)
    assert _entries(plan) == [(0, 2), (0, 2)]


@pytest.mark.parametrize(
    ("issues", "sizes"), [(0, []), (1, [1]), (10, [10]), (11, [10, 1]), (21, [10, 10, 1])]
)
def test_issues_are_screened_in_groups_in_the_order_given(issues: int, sizes: list[int]) -> None:
    plan = _plan([1, 1], issues)
    assert [len(batch.issues) for batch in plan.batches] == sizes
    assert tuple(i for batch in plan.batches for i in batch.issues) == ISSUES[:issues]


def test_each_group_is_sized_by_its_own_number_of_issues() -> None:
    plan = _plan([1] * 20, issues=11)
    assert [(len(b.issues), len(b.entries)) for b in plan.batches] == [(10, 8), (10, 8), (10, 4), (1, 20)]


@pytest.mark.parametrize("issues", [0, 1, 11])
def test_no_entries_make_no_calls(issues: int) -> None:
    assert _plan([], issues) == Plan((), ())


def test_no_issues_make_no_calls_and_no_exceptions() -> None:
    assert _plan([1, 50_000], issues=0) == Plan((), ())


@pytest.mark.parametrize("seed", range(200))
def test_every_entry_is_asked_once_for_each_group_or_is_too_long(seed: int) -> None:
    rng = random.Random(seed)
    settings = _settings(
        max_entries=rng.randint(1, 60),
        input_limit=rng.randint(100, 2000),
        entry_ceiling=rng.randint(2000, 4000),
        group_size=rng.randint(1, 10),
    )
    sizes = [rng.choice((rng.randint(1, 200), rng.randint(1, 5000))) for _ in range(rng.randint(0, 150))]
    issues = rng.randint(1, 21)
    plan = _plan(sizes, issues, settings)

    assert plan.too_long == tuple(n for n, size in enumerate(sizes) if size > settings.entry_ceiling)
    wanted = [n for n in range(len(sizes)) if n not in plan.too_long]
    groups = focus_batches.issue_groups(ISSUES[:issues], settings.group_size)
    for group in groups:
        assert [n for b in plan.batches if b.issues == group for n in b.entries] == wanted
    assert all(b.issues in groups and b.entries for b in plan.batches)
    for batch in plan.batches:
        if len(batch.entries) > 1:
            assert len(batch.entries) <= focus_batches.entries_per_call(len(batch.issues), settings)
            assert sum(sizes[n] for n in batch.entries) <= settings.input_limit
    assert _plan(sizes, issues, settings) == plan


@pytest.mark.parametrize("seed", range(20))
def test_the_plan_is_the_same_whatever_order_the_entries_arrive_in(seed: int) -> None:
    rng = random.Random(seed)
    sizes = [rng.choice((rng.randint(1, 3000), rng.randint(1, 50_000))) for _ in range(80)]
    arrived = list(range(80))
    rng.shuffle(arrived)
    plan = focus_batches.plan(arrived, ISSUES[:11], sizes.__getitem__, _settings(), key=int)
    assert plan == _plan(sizes, 11)


def test_two_entries_with_the_same_key_are_refused_without_naming_them() -> None:
    # Their order would be the order they arrived in, and one entry given twice would be paid for twice.
    with pytest.raises(ValueError, match="same key") as caught:
        focus_batches.plan(["p7w1", "p7w1"], ISSUES[:1], len, _settings(), key=str)
    assert "p7w1" not in str(caught.value)


def test_a_negative_count_is_refused_because_it_would_make_room_in_a_call() -> None:
    with pytest.raises(ValueError, match="negative"):
        _plan([12_000, -5000, 5000])


def test_a_cut_off_answer_halves_the_call() -> None:
    result = focus_batches.split(Batch(("i1", "i2"), (0, 1, 2, 3, 4)))
    assert result.retry == (Batch(("i1", "i2"), (0, 1, 2)), Batch(("i1", "i2"), (3, 4)))
    assert result.failed == ()


def test_a_cut_off_call_of_one_is_failed() -> None:
    result = focus_batches.split(Batch(("i1",), (7,)))
    assert (result.retry, result.failed) == ((), (7,))


@pytest.mark.parametrize("size", range(1, 61))
def test_splitting_again_and_again_ends_with_every_entry_failed_once(size: int) -> None:
    waiting = [Batch(("i1",), tuple(range(size)))]
    failed: list[int] = []
    asked = 0
    while waiting:
        asked += 1
        assert asked < 2 * size
        result = focus_batches.split(waiting.pop(0))
        waiting += result.retry
        failed += result.failed
    assert sorted(failed) == list(range(size))


def test_a_configuration_with_room_for_no_entry_is_refused() -> None:
    # A group of ten needs 814 tokens; 958 leaves a budget of 814 and 957 leaves 813.
    assert focus_batches.entries_per_call(10, _settings(output_cap=958)) == 1
    for issues in (1, 10):
        with pytest.raises(ConfigError, match="FOCUS_BATCH_OUTPUT_CAP_TOKENS"):
            _plan([1], issues, _settings(output_cap=957))
