"""The PDF of a built report (reportlab) and its page images for the preview (pypdfium2).

The PDF follows the assembled sections in the same order as the Word file. It is a reading copy for the
screen 16 preview and for serving; a LibreOffice rendering of the Word file itself is a later step (brief).
"""

from __future__ import annotations

import io
from xml.sax.saxutils import escape

import pypdfium2
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Image, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer

from app.core.pdf import PDFIUM_LOCK
from app.features.report.assemble import Assembly, Para

DPI = 300  # natural size of a picture; never printed larger, never wider than the text or over 60% of the page body
MAX_HEIGHT_SHARE = 0.6
MARGIN = 72.0  # SimpleDocTemplate's default, in points


def _figure(assembly: Assembly, para: Para, styles: object) -> list[object]:
    """The picture with its caption, kept together on one page."""
    figure = para.figure
    assert figure is not None
    image = assembly.pictures.get(figure.clip_id)
    caption = Paragraph(escape(para.text), styles["BodyText"])  # type: ignore[index]
    if image is None:
        return [caption]
    width, height = image.width_px * 72.0 / DPI, image.height_px * 72.0 / DPI
    room_w, room_h = A4[0] - 2 * MARGIN, A4[1] - 2 * MARGIN
    scale = min(1.0, room_w / width, MAX_HEIGHT_SHARE * room_h / height)
    return [KeepTogether([Image(io.BytesIO(image.jpeg), width=width * scale, height=height * scale), caption])]


def render_pdf(assembly: Assembly, headings: dict[str, str]) -> tuple[bytes, int]:
    """The PDF and its page count. `headings` gives the template's heading words for mapped sections."""
    styles = getSampleStyleSheet()
    story: list[object] = []
    if assembly.title:
        first, *rest = assembly.title
        story.append(Paragraph(escape(first), styles["Title"]))
        story.extend(Paragraph(escape(line), styles["BodyText"]) for line in rest)
        story.append(PageBreak())
    for block in assembly.blocks:
        story.append(Paragraph(escape(headings.get(block.key) or assembly.heading(block.key)), styles["Heading2"]))
        for para in block.paragraphs:
            if para.figure is not None:
                story.extend(_figure(assembly, para, styles))
            else:
                story.append(Paragraph(escape(para.text), styles["BodyText"]))
        story.append(Spacer(1, 8))
    out = io.BytesIO()
    SimpleDocTemplate(out, pagesize=A4, title=assembly.title[0] if assembly.title else "Report").build(story)
    data = out.getvalue()
    return data, page_count(data)


def page_count(pdf: bytes) -> int:
    document = pypdfium2.PdfDocument(pdf)
    try:
        return len(document)
    finally:
        document.close()


def page_png(pdf: bytes, page_no: int, *, scale: float = 1.5) -> bytes | None:
    """One page as a PNG, numbered from 1; None if there is no such page. The API runs this on a worker thread,
    so it takes the lock every use of PDFium there takes."""
    with PDFIUM_LOCK:
        document = pypdfium2.PdfDocument(pdf)
        try:
            if page_no < 1 or page_no > len(document):
                return None
            image = document[page_no - 1].render(scale=scale).to_pil()
            out = io.BytesIO()
            image.save(out, format="PNG")
            return out.getvalue()
        finally:
            document.close()
