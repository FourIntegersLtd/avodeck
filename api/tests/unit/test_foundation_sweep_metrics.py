"""The sweep's measures (decision 0049 rule 3), on hand-made sets."""

from __future__ import annotations

from app.evals import sweep_metrics as m


def measure(**given: object) -> m.SweepReport:
    return m.measure(**{"misses": (), "candidates": (), "regions": (), "pages": 100, **given})  # type: ignore[arg-type]


def test_sweep_recall_is_flagged_misses_over_all_misses() -> None:
    misses = [m.Miss("a", True, False), m.Miss("a", False, False), m.Miss("b", True, False)]
    report = measure(misses=misses)
    assert (report.per_kind["a"].sweep_recall, report.per_kind["b"].sweep_recall) == (0.5, 1.0)


def test_sweep_recovery_is_recovered_misses_over_all_misses() -> None:
    misses = [m.Miss("a", True, True), m.Miss("a", True, False), m.Miss("a", False, False), m.Miss("a", True, False)]
    got = measure(misses=misses).per_kind["a"]
    assert (got.sweep_recall, got.sweep_recovery) == (0.75, 0.25)


def test_detector_precision_counts_only_adjudicated_candidates() -> None:
    candidates = [
        m.Judged("a", real=True, asked=False, confirmed=False),
        m.Judged("a", real=False, asked=True, confirmed=True),
        m.Judged("a", real=None, asked=True, confirmed=True),
    ]
    got = measure(candidates=candidates).per_kind["a"]
    assert (got.detector_precision, got.confirmation_rate) == (0.5, 1.0)


def test_confirmation_rate_is_never_reported_as_precision() -> None:
    got = measure(candidates=[m.Judged("a", real=None, asked=True, confirmed=True)]).per_kind["a"]
    assert got.confirmation_rate == 1.0
    assert got.detector_precision is None


def test_a_measure_with_nothing_to_divide_by_is_none() -> None:
    got = measure(candidates=[m.Judged("a", real=True, asked=False, confirmed=False)]).per_kind["a"]
    assert (got.sweep_recall, got.sweep_recovery, got.confirmation_rate) == (None, None, None)
    assert measure().per_kind == {}


def test_unresolved_regions_per_thousand_pages_by_disposition() -> None:
    regions = [m.Region("a", "no_fact"), m.Region("a", "no_fact"), m.Region("a", "limitation")]
    got = measure(regions=regions, pages=400).per_kind["a"]
    assert got.unresolved_per_1000_pages == {
        "fact_found": 0.0,
        "no_fact": 5.0,
        "illegible": 0.0,
        "duplicate_or_struck": 0.0,
        "limitation": 2.5,
    }
    assert measure(regions=regions, pages=0).per_kind["a"].unresolved_per_1000_pages is None


def test_candidates_of_no_kind_count_in_unassigned_and_in_all_kinds() -> None:
    candidates = [
        m.Judged("a", real=True, asked=False, confirmed=False),
        m.Judged(None, real=False, asked=False, confirmed=False),
    ]
    got = measure(candidates=candidates)
    assert got.per_kind["unassigned"].detector_precision == 0.0
    assert got.all_kinds.detector_precision == 0.5


def test_annotation_errors_are_left_out_and_counted() -> None:
    got = measure(
        candidates=[
            m.Judged("a", real=True, asked=False, confirmed=False),
            m.Judged("a", real=False, asked=False, confirmed=False, annotation_error=True),
        ],
        misses=[m.Miss("a", False, False, annotation_error=True)],
    )
    assert (got.per_kind["a"].detector_precision, got.per_kind["a"].sweep_recall) == (1.0, None)
    assert got.annotation_errors == 2
