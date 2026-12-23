"""N-045: the downloaded PDF names itself; a browser tab never says "(anonymous)"."""

import io

import pikepdf

from app.features.report.assemble import Assembly
from app.features.report.pdf_out import render_pdf


def test_the_pdf_has_a_title() -> None:
    assembly = Assembly.__new__(Assembly)
    assembly.title, assembly.blocks = ["Expert report"], []
    data, _ = render_pdf(assembly, {})
    with pikepdf.open(io.BytesIO(data)) as pdf:
        assert str(pdf.docinfo["/Title"]) == "Expert report"
