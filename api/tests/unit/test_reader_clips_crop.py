"""Cutting a clip (decision 0040): a picture too big to be one of ours is "nothing to cut from" (a 409 at the route),
never a 500; and PDFium, which is not thread-safe, is used one caller at a time across the whole API process."""

from __future__ import annotations

import io
import threading

import pytest
from PIL import Image

from app.core import pdf
from app.features.reader import clips_crop
from app.features.reader.clips_crop import NothingToCutFrom, make_clip

WHOLE = (0.0, 0.0, 1.0, 1.0)


def png(width: int, height: int) -> bytes:
    out = io.BytesIO()
    Image.new("1", (width, height)).save(out, "PNG")  # one bit a pixel: a huge picture that is small in memory
    return out.getvalue()


def one_page_pdf() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (200, 300), (220, 20, 20)).save(out, "PDF", resolution=72.0)
    return out.getvalue()


@pytest.mark.parametrize(
    "sides",
    [(6000, 5000), (10_000, 10_000), (15_000, 15_000)],  # over the 25 million cap; over Pillow's warning; its error
)
def test_a_picture_over_the_pixel_cap_is_nothing_to_cut_from(sides: tuple[int, int]) -> None:
    with pytest.raises(NothingToCutFrom):
        make_clip(WHOLE, page_pdf=None, picture=png(*sides), stored_rotation=0, turn=0)


def test_a_picture_within_the_cap_is_cut() -> None:
    got = make_clip(WHOLE, page_pdf=None, picture=png(5000, 4000), stored_rotation=0, turn=0)  # 20 million
    assert got.width == 3600 and got.height == 2880


def test_one_lock_covers_every_use_of_pdfium_in_the_api_process() -> None:
    assert clips_crop.PDFIUM is pdf.PDFIUM_LOCK


def _blocked_while_held(call, *args) -> bool:  # type: ignore[no-untyped-def]
    done = threading.Event()

    def run() -> None:
        call(*args)
        done.set()

    threading.Thread(target=run, daemon=True).start()
    waited = done.wait(0.4)
    return not waited


@pytest.mark.parametrize(
    "use",
    [
        pdf.render_page,
        pdf.embedded_words,
        lambda page: make_clip(WHOLE, page_pdf=page, picture=None, stored_rotation=0, turn=0),
    ],
)
def test_pdfium_is_used_by_one_caller_at_a_time(use) -> None:  # type: ignore[no-untyped-def]
    page = one_page_pdf()
    with pdf.PDFIUM_LOCK:
        assert _blocked_while_held(use, page)
    # and once the lock is free the same call finishes
    done = threading.Event()

    def run() -> None:
        use(page)
        done.set()

    threading.Thread(target=run, daemon=True).start()
    assert done.wait(10)
