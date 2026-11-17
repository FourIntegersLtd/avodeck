"""Turning `[[clip:n]]` lines into figures (decision 0040), for any prose: a section's text or an opinion's.

Slice E saves opinions with their own `clip_refs` next to `citation_refs`; this slice treats an opinion that has none
(today's) as one with an empty list, so opinion figures work the day slice E's field arrives. The numbering is one
run through the whole report and a figure's words come from the pack's language, not from this code.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

from app.core.contracts.clips import ClipRef, ClipRow
from app.features.report.assemble import Para, _Citer, opinion_clip_refs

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


def citer(*rows: ClipRow) -> _Citer:
    return _Citer("page", [], {}, clips={r.id: r for r in rows})


def figures(paragraphs: list[Para]) -> list[Para]:
    return [p for p in paragraphs if p.figure is not None]


def test_a_marker_alone_on_its_line_becomes_a_figure_between_the_text_around_it() -> None:
    a = row(4)
    out = citer(a).render("Before.\n[[clip:1]]\nAfter.", [], clip_refs=[ClipRef(clip_id=a.id, caption="The plan")])
    assert [p.text for p in out if p.figure is None] == ["Before.", "After."]
    [fig] = figures(out)
    assert fig.figure is not None
    assert (fig.figure.number, fig.figure.page_no, fig.figure.clip_id) == (1, 4, a.id)
    assert fig.text == "Figure 1: The plan (p.4)"
    assert [p.figure is not None for p in out] == [False, True, False], "in the order written"


def test_a_figure_without_a_caption_says_only_its_number_and_page() -> None:
    a = row(7)
    [fig] = figures(citer(a).render("[[clip:1]]", [], clip_refs=[ClipRef(clip_id=a.id)]))
    assert fig.text == "Figure 1 (p.7)"


def test_numbers_run_on_through_every_section_and_opinion_in_the_order_they_are_rendered() -> None:
    a, b, c = row(1), row(2), row(3)
    shared = citer(a, b, c)
    first = shared.render("[[clip:1]]\n[[clip:2]]", [], clip_refs=[ClipRef(clip_id=a.id), ClipRef(clip_id=b.id)])
    second = shared.render("Words.\n[[clip:1]]", [], QUESTION, clip_refs=[ClipRef(clip_id=c.id)])
    numbers = [p.figure.number for p in figures(first + second) if p.figure is not None]
    assert numbers == [1, 2, 3]
    assert all(p.question_id == QUESTION for p in second), "an opinion's figure belongs to its question"


def test_an_opinion_that_carries_its_own_clip_refs_is_read_like_a_section() -> None:
    a = row(5)
    opinion = SimpleNamespace(body="Seen.\n[[clip:1]]", citations=[], clip_refs=[ClipRef(clip_id=a.id)])
    out = citer(a).render(opinion.body, opinion.citations, QUESTION, clip_refs=opinion_clip_refs(opinion))
    assert len(figures(out)) == 1


def test_an_opinion_with_no_clip_refs_field_is_one_with_none() -> None:
    today = SimpleNamespace(body="Seen.\n[[clip:1]]", citations=[])
    assert opinion_clip_refs(today) == []
    unit = citer()
    out = unit.render(today.body, [], QUESTION, clip_refs=opinion_clip_refs(today))
    assert [p.text for p in out] == ["Seen.", "[?]"], "a marker that names nothing is shown as unresolved"
    assert unit.unresolved[0].marker == 1 and unit.unresolved[0].question_id == QUESTION


def test_a_clip_that_is_not_known_is_unresolved_and_takes_no_number() -> None:
    a, stranger = row(2), uuid.uuid4()
    unit = citer(a)
    out = unit.render(
        "[[clip:1]]\n[[clip:2]]", [], clip_refs=[ClipRef(clip_id=stranger), ClipRef(clip_id=a.id)], section="history"
    )
    assert [p.text for p in out] == ["[?]", "Figure 1 (p.2)"], "the next figure is still Figure 1"
    assert [(u.section, u.marker) for u in unit.unresolved] == [("history", 1)]


def test_a_figure_marker_inside_a_line_of_text_is_left_alone() -> None:
    a = row()
    out = citer(a).render("See [[clip:1]] here.", [], clip_refs=[ClipRef(clip_id=a.id)])
    assert [p.text for p in out] == ["See [[clip:1]] here."] and figures(out) == []


def test_with_clips_off_a_marker_alone_on_its_line_is_never_printed_as_a_marker() -> None:
    # A signed court report must never carry a raw `[[clip:n]]`: with the flag off the line is unresolved, not text.
    off = _Citer("page", [], {})  # no clip lookup: the flag is off
    out = off.render(
        "Before.\n[[clip:1]]\nAfter.", [], clip_refs=[ClipRef(clip_id=uuid.uuid4())], section="history"
    )
    assert [p.text for p in out] == ["Before.", "[?]", "After."]
    assert [(u.section, u.marker, u.reason) for u in off.unresolved] == [("history", 1, "off")]
    assert figures(out) == []


def test_a_citation_marker_beside_a_figure_still_numbers_as_before() -> None:
    a = row(1)
    out = citer(a).render("A fact [[cite:1]].\n[[clip:1]]\nAnother [[cite:1]].", [], clip_refs=[ClipRef(clip_id=a.id)])
    assert [p.text for p in out if p.figure is None] == ["A fact [?].", "Another [?]."]
