"""Turning `[[clip:n]]` lines into figures (decision 0040), for any prose: a section's text or an opinion's.

Slice E saves opinions with their own `clip_refs` next to `citation_refs`; this slice treats an opinion that has none
(today's) as one with an empty list, so opinion figures work the day slice E's field arrives. The numbering is one
run through the whole report and a figure's words come from the jurisdiction pack (`figure_wording`), not from this
code: every test here reads what it expects from the pack file, under the launch and the fixture pack.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from app.core.contracts.clips import ClipRef, ClipRow
from app.core.packs import default_library
from app.features.report.assemble import Para, _Citer, opinion_clip_refs
from tests.fixtures.report.clips import caption
from tests.support.packs import BOTH, Combo


@pytest.fixture(params=BOTH, ids=["launch", "fixture"])
def combo(request: pytest.FixtureRequest) -> Combo:
    combo: Combo = request.param
    return combo


QUESTION = uuid.uuid4()


def row(page_no: int = 4) -> ClipRow:
    return ClipRow(
        id=uuid.uuid4(),
        page_id=uuid.uuid4(),
        page_no=page_no,
        region=[0.1, 0.1, 0.6, 0.4],
        sha256="a" * 64,
        width_px=300,
        height_px=150,
        removed=False,
    )


def citer(combo: Combo, *rows: ClipRow) -> _Citer:
    wording = default_library().combine(*combo.codes).figure_wording()
    return _Citer("page", [], {}, clips={r.id: r for r in rows}, figure_wording=wording)


def figures(paragraphs: list[Para]) -> list[Para]:
    return [p for p in paragraphs if p.figure is not None]


def test_a_marker_alone_on_its_line_becomes_a_figure_between_the_text_around_it(combo: Combo) -> None:
    a = row(4)
    out = citer(combo, a).render(
        "Before.\n[[clip:1]]\nAfter.", [], clip_refs=[ClipRef(clip_id=a.id, caption="The plan")]
    )
    assert [p.text for p in out if p.figure is None] == ["Before.", "After."]
    [fig] = figures(out)
    assert fig.figure is not None
    assert (fig.figure.number, fig.figure.page_no, fig.figure.clip_id) == (1, 4, a.id)
    assert fig.text == caption(combo, 1, 4, "The plan")
    assert [p.figure is not None for p in out] == [False, True, False], "in the order written"


def test_a_figure_without_a_caption_says_only_its_number_and_page(combo: Combo) -> None:
    a = row(7)
    [fig] = figures(citer(combo, a).render("[[clip:1]]", [], clip_refs=[ClipRef(clip_id=a.id)]))
    assert fig.text == caption(combo, 1, 7)


def test_numbers_run_on_through_every_section_and_opinion_in_the_order_they_are_rendered(combo: Combo) -> None:
    a, b, c = row(1), row(2), row(3)
    shared = citer(combo, a, b, c)
    first = shared.render("[[clip:1]]\n[[clip:2]]", [], clip_refs=[ClipRef(clip_id=a.id), ClipRef(clip_id=b.id)])
    second = shared.render("Words.\n[[clip:1]]", [], QUESTION, clip_refs=[ClipRef(clip_id=c.id)])
    numbers = [p.figure.number for p in figures(first + second) if p.figure is not None]
    assert numbers == [1, 2, 3]
    assert all(p.question_id == QUESTION for p in second), "an opinion's figure belongs to its question"


def test_an_opinion_that_carries_its_own_clip_refs_is_read_like_a_section(combo: Combo) -> None:
    a = row(5)
    opinion = SimpleNamespace(body="Seen.\n[[clip:1]]", citations=[], clip_refs=[ClipRef(clip_id=a.id)])
    out = citer(combo, a).render(opinion.body, opinion.citations, QUESTION, clip_refs=opinion_clip_refs(opinion))
    assert len(figures(out)) == 1


def test_an_opinion_with_no_clip_refs_field_is_one_with_none(combo: Combo) -> None:
    today = SimpleNamespace(body="Seen.\n[[clip:1]]", citations=[])
    assert opinion_clip_refs(today) == []
    unit = citer(combo)
    out = unit.render(today.body, [], QUESTION, clip_refs=opinion_clip_refs(today))
    assert [p.text for p in out] == ["Seen.", "[?]"], "a marker that names nothing is shown as unresolved"
    assert unit.unresolved[0].marker == 1 and unit.unresolved[0].question_id == QUESTION


def test_a_clip_that_is_not_known_is_unresolved_and_takes_no_number(combo: Combo) -> None:
    a, stranger = row(2), uuid.uuid4()
    unit = citer(combo, a)
    out = unit.render(
        "[[clip:1]]\n[[clip:2]]", [], clip_refs=[ClipRef(clip_id=stranger), ClipRef(clip_id=a.id)], section="history"
    )
    assert [p.text for p in out] == ["[?]", caption(combo, 1, 2)], "the next figure is still number 1"
    assert [(u.section, u.marker) for u in unit.unresolved] == [("history", 1)]


def test_a_figure_marker_inside_a_line_of_text_is_left_alone(combo: Combo) -> None:
    a = row()
    out = citer(combo, a).render("See [[clip:1]] here.", [], clip_refs=[ClipRef(clip_id=a.id)])
    assert [p.text for p in out] == ["See [[clip:1]] here."] and figures(out) == []


def test_without_a_clip_lookup_a_marker_alone_on_its_line_is_never_printed_as_a_marker() -> None:
    # A signed court report must never carry a raw `[[clip:n]]`: with nothing to look it up in, the line is unresolved
    # (`missing`, the one reason there is for a marker that cannot be printed), not text.
    bare = _Citer("page", [], {})
    out = bare.render("Before.\n[[clip:1]]\nAfter.", [], clip_refs=[ClipRef(clip_id=uuid.uuid4())], section="history")
    assert [p.text for p in out] == ["Before.", "[?]", "After."]
    assert [(u.section, u.marker, u.reason) for u in bare.unresolved] == [("history", 1, "missing")]
    assert figures(out) == []


def test_a_citation_marker_beside_a_figure_still_numbers_as_before(combo: Combo) -> None:
    a = row(1)
    out = citer(combo, a).render(
        "A fact [[cite:1]].\n[[clip:1]]\nAnother [[cite:1]].", [], clip_refs=[ClipRef(clip_id=a.id)]
    )
    assert [p.text for p in out if p.figure is None] == ["A fact [?].", "Another [?]."]


def test_the_wording_of_a_figure_comes_from_the_pack_and_the_two_packs_word_it_differently() -> None:
    a = row(3)
    printed = {}
    for combo in BOTH:
        [fig] = figures(citer(combo, a).render("[[clip:1]]", [], clip_refs=[ClipRef(clip_id=a.id, caption="X")]))
        printed[combo.jurisdiction] = fig.text
        assert fig.text == caption(combo, 1, 3, "X")
    assert len(set(printed.values())) == 2, "same figure, a different line under each pack"


def test_a_figure_cannot_print_without_the_pack_saying_how() -> None:
    a = row()
    bare = _Citer("page", [], {}, clips={a.id: a})
    with pytest.raises(ValueError):
        bare.render("[[clip:1]]", [], clip_refs=[ClipRef(clip_id=a.id)])
