"""A handwritten page with many doubtful words goes to the expert, even when its average looks fine (U-067)."""

from __future__ import annotations

from app.core.ai.ocr import OcrPage, OcrWord
from app.features.pipeline.words import assess


def _page(confidences: list[float], *, handwritten: bool) -> OcrPage:
    words = tuple(
        OcrWord(f"p1w{n}", "word", (0.0,) * 8, confidence, handwritten) for n, confidence in enumerate(confidences, 1)
    )
    return OcrPage(number=1, width=100.0, height=100.0, words=words)


MIXED = [0.95] * 7 + [0.4] * 3  # mean 0.785, above the floor, but three words in ten are doubtful


def test_a_handwritten_page_with_mixed_confidence_is_one_we_could_not_read() -> None:
    reading = assess(_page(MIXED, handwritten=True), "ocr")
    assert reading.handwriting is True
    assert reading.unreadable is True


def test_a_printed_page_with_the_same_figures_is_read() -> None:
    assert assess(_page(MIXED, handwritten=False), "ocr").unreadable is False


def test_clear_handwriting_is_read() -> None:
    assert assess(_page([0.95] * 9 + [0.4], handwritten=True), "ocr").unreadable is False
