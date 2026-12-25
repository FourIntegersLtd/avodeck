"""The query that says which cited words are unsure keeps its regex counts (it sits inside an f-string)."""

from app.features.reader import repo


def test_a_whole_date_in_a_detail_is_still_told_from_a_figure() -> None:
    assert "{1,2}|[[:alpha:]]{3,}" in repo._FACT_COLUMNS
