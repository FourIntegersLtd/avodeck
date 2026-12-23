"""Slice F, N-039: a report built in the expert's own Word template says who and what it is about too."""

from __future__ import annotations

import io
import uuid
from types import SimpleNamespace
from typing import Any

import docx

from app.features.report.assemble import Assembly, Block, Para
from app.features.report.docx_out import render_docx
from tests.fixtures.report.world import TEMPLATE

TITLE = ["Zz report: case one", "Parties: A and B", "Expert: Dr Ana Writer", "Registration: ZZB N-7001"]


def test_a_template_report_has_the_title_lines_after_the_experts_own_front_and_before_the_first_section() -> None:
    raw = TEMPLATE.read_bytes()
    theirs: list[Any] = docx.Document(io.BytesIO(raw)).paragraphs
    headings = [n for n, p in enumerate(theirs) if "heading" in p.style.name.lower()]
    template = SimpleNamespace(
        id=uuid.uuid4(),
        heading_map=[{"index": n, "text": theirs[n].text} for n in headings],
        mapping=[{"index": headings[0], "section": "zz_first"}],
    )
    assembly = Assembly(
        style="page",
        language="en",
        blocks=[Block("zz_first", [Para("Body of the first section.")])],
        title=TITLE,
    )

    data, fallback = render_docx(assembly, raw, template)  # type: ignore[arg-type]

    assert fallback is False
    texts = [p.text for p in docx.Document(io.BytesIO(data)).paragraphs]
    start = texts.index(TITLE[0])
    assert texts[start : start + len(TITLE)] == TITLE
    assert texts[:start] == [p.text for p in theirs[: headings[0]]], "the expert's letterhead stays first"
    assert start < texts.index(theirs[headings[0]].text)
