"""Which cited words are unsure: a whole date in a detail is still told from a figure.

This read the regex out of the SQL while SQL decided it. The value is now sealed and SQL cannot look at it, so the
decision is the reader's code (`_figures`) and the same guarantee is checked on what it answers."""

from app.features.reader import repo


def test_a_whole_date_in_a_detail_is_still_told_from_a_figure() -> None:
    def marked(detail: object) -> set[str]:
        return repo._figures(["w1", "w2"], [], "zz seen", {"zz": detail})

    for whole in ("3/4/2024", "03.04.24", "3 January 2024", "(3-Jan-2024)"):
        assert marked(whole) == set(), whole
    for figure in ("5 mg", "120/80", "3/4", "3 J 2024"):
        assert marked(figure) == {"w1", "w2"}, figure
    assert repo._figures(["w1", "w2"], [], "zz 5", {"zz": "5"}) == {"w2"}  # a figure the value prints
    assert "f.value" not in repo._FACT_COLUMNS
