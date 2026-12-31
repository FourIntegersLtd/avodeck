"""Lay the assembled report out in the expert's own Word template (python-docx).

Paragraphs before the first mapped heading (letterhead, title) are kept, and the case's title lines follow
them on their own page. Each section follows in the
order `assemble` decided: a mapped section keeps the template's own heading paragraph (its words and
style, unchanged); any other section gets a copy of a template heading with the section's words. The
section's paragraphs sit in one block-level content control tagged `section:<key>`, in the template's
body style (the style of the paragraph after that heading). The declarations control is locked.

F16: if the template cannot be opened or its mapping does not fit it, the report is laid out in the
standard layout instead and `fallback` says so.
"""

from __future__ import annotations

import copy
import io
from collections.abc import Callable
from typing import Any

import docx
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from app.core.contracts.profile import ReportTemplate
from app.features.report.assemble import Assembly, Block, Para, template_mapping

Element = Any

DPI = 300  # a picture is printed at its natural size at this resolution, no wider than the text, no taller than 60%
MAX_HEIGHT_SHARE = 0.6  # of the page body
EMU_PER_INCH = 914400


def _paragraph(text: str, style_id: str | None) -> Element:
    p = OxmlElement("w:p")
    if style_id:
        ppr = OxmlElement("w:pPr")
        ps = OxmlElement("w:pStyle")
        ps.set(qn("w:val"), style_id)
        ppr.append(ps)
        p.append(ppr)
    if text:
        r = OxmlElement("w:r")
        t = OxmlElement("w:t")
        t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        t.text = text
        r.append(t)
        p.append(r)
    return p


def _page_break(style_id: str | None = None) -> Element:
    p = OxmlElement("w:p") if style_id is None else _paragraph("", style_id)
    r = OxmlElement("w:r")
    br = OxmlElement("w:br")
    br.set(qn("w:type"), "page")
    r.append(br)
    p.append(r)
    return p


def _style_id(p: Element) -> str | None:
    ps = p.find(qn("w:pPr") + "/" + qn("w:pStyle"))
    return None if ps is None else str(ps.get(qn("w:val")))


def _relabel(heading: Element, text: str) -> Element:
    out = copy.deepcopy(heading)
    runs = out.findall(qn("w:r"))
    rpr = runs[0].find(qn("w:rPr")) if runs else None
    for child in list(out):
        if child.tag != qn("w:pPr"):
            out.remove(child)
    r = OxmlElement("w:r")
    if rpr is not None:
        r.append(copy.deepcopy(rpr))
    t = OxmlElement("w:t")
    t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    t.text = text
    r.append(t)
    out.append(r)
    return out


def _picture_size(width_px: int, height_px: int, text_width: int, body_height: int) -> tuple[int, int]:
    """EMU: the picture's natural size at 300 dpi, scaled down (never up) to fit the text width and 60% of the page
    body's height, keeping its shape."""
    width = width_px * EMU_PER_INCH // DPI
    height = height_px * EMU_PER_INCH // DPI
    scale = min(1.0, text_width / width, MAX_HEIGHT_SHARE * body_height / height)
    return max(1, int(width * scale)), max(1, int(height * scale))


def _page_room(document: Any) -> tuple[int, int]:
    """The text width and page body height of the document's first section, in EMU (A4 with 1 inch margins if the
    template does not say)."""
    section = document.sections[0]
    page_w, page_h = section.page_width or 7560310, section.page_height or 10692130
    left, right = section.left_margin or 914400, section.right_margin or 914400
    top, bottom = section.top_margin or 914400, section.bottom_margin or 914400
    return int(page_w - left - right), int(page_h - top - bottom)


def _picture(document: Any, assembly: Assembly, para: Para, style_id: str | None) -> Element:
    """The paragraph holding the figure's picture, kept with the caption that follows it."""
    figure = para.figure
    assert figure is not None
    image = assembly.pictures[figure.clip_id]
    width, height = _picture_size(image.width_px, image.height_px, *_page_room(document))
    holder = document.add_paragraph()
    holder.add_run().add_picture(io.BytesIO(image.jpeg), width=width, height=height)
    holder.paragraph_format.keep_with_next = True
    element = holder._p
    element.getparent().remove(element)  # add_paragraph appended it to the body; the caller places it
    if style_id:
        ppr = element.get_or_add_pPr()
        ppr.insert(0, _style_element(style_id))
    return element


def _style_element(style_id: str) -> Element:
    ps = OxmlElement("w:pStyle")
    ps.set(qn("w:val"), style_id)
    return ps


def _control(document: Any, assembly: Assembly, block: Block, style_id: str | None, control_id: int) -> Element:
    sdt = OxmlElement("w:sdt")
    pr = OxmlElement("w:sdtPr")
    for name, value in (("w:alias", block.key), ("w:tag", f"section:{block.key}"), ("w:id", str(control_id))):
        el = OxmlElement(name)
        el.set(qn("w:val"), value)
        pr.append(el)
    if block.locked:
        lock = OxmlElement("w:lock")
        lock.set(qn("w:val"), "sdtContentLocked")
        pr.append(lock)
    sdt.append(pr)
    content = OxmlElement("w:sdtContent")
    for para in block.paragraphs or []:
        if para.figure is not None and para.figure.clip_id in assembly.pictures:
            content.append(_picture(document, assembly, para, style_id))
        content.append(_paragraph(para.text, style_id))
    if not block.paragraphs:
        content.append(_paragraph("", style_id))
    sdt.append(content)
    return sdt


def _append(body: Element, elements: list[Element]) -> None:
    """Add at the end of the document's body, before its section properties."""
    sect = body.find(qn("w:sectPr"))
    for el in elements:
        if sect is not None:
            sect.addprevious(el)
        else:
            body.append(el)


def _write(
    document: Any,
    assembly: Assembly,
    heading_for: Callable[[str], Element],
    body_style_for: Callable[[str], str | None],
) -> bytes:
    body = document.element.body
    for n, block in enumerate(assembly.blocks, start=1):
        control = _control(document, assembly, block, body_style_for(block.key), 1000 + n)
        _append(body, [heading_for(block.key), control])
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def _in_template(assembly: Assembly, data: bytes, template: ReportTemplate) -> bytes:
    document = docx.Document(io.BytesIO(data))
    paragraphs = document.paragraphs
    keys = [b.key for b in assembly.blocks]
    mapping = template_mapping(keys, template)
    if not mapping or any(i < 0 or i >= len(paragraphs) for i in mapping.values()):
        raise ValueError("mapping does not fit the template")
    headings = {int(h["index"]) for h in template.heading_map if isinstance(h, dict) and "index" in h}
    headings |= set(mapping.values())
    elements = [p._p for p in paragraphs]
    plain = [_style_id(el) for i, el in enumerate(elements) if i not in headings and _style_id(el)]
    default_body = plain[0] if plain else None

    def body_after(index: int) -> str | None:
        for j in range(index + 1, len(elements)):
            if j in headings:
                break
            if _style_id(elements[j]):
                return _style_id(elements[j])
        return default_body

    kept = {k: copy.deepcopy(elements[i]) for k, i in mapping.items()}
    styles = {k: body_after(i) for k, i in mapping.items()}
    sample = kept[min(mapping, key=lambda k: mapping[k])]
    body = document.element.body
    first = elements[min(mapping.values())]
    children = list(body)
    for child in children[children.index(first) :]:
        if child.tag != qn("w:sectPr"):
            body.remove(child)
    if assembly.title:  # their own front pages stay first; then who and what this report is about
        _append(body, [*(_paragraph(t, default_body) for t in assembly.title), _page_break(default_body)])
    return _write(
        document,
        assembly,
        lambda key: kept[key] if key in kept else _relabel(sample, assembly.heading(key)),
        lambda key: styles.get(key, default_body),
    )


def _standard(assembly: Assembly) -> bytes:
    document = docx.Document()
    body = document.element.body
    for child in list(body):
        if child.tag != qn("w:sectPr"):
            body.remove(child)
    heading = document.styles["Heading 1"].style_id
    normal = document.styles["Normal"].style_id
    if assembly.title:
        first, *rest = assembly.title
        lines = [_paragraph(first, document.styles["Title"].style_id), *(_paragraph(t, normal) for t in rest)]
        lines.append(_page_break())
        _append(body, lines)
    return _write(document, assembly, lambda key: _paragraph(assembly.heading(key), heading), lambda key: normal)


def render_docx(assembly: Assembly, data: bytes | None, template: ReportTemplate | None) -> tuple[bytes, bool]:
    """The Word file, and whether it fell back to the standard layout (F16)."""
    if data is not None and template is not None:
        try:
            return _in_template(assembly, data, template), False
        except Exception:  # noqa: BLE001 - any template problem falls back (F16); no content is logged
            pass
    return _standard(assembly), template is not None
