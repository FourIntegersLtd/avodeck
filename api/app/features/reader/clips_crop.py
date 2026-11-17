"""Cutting a clip out of a page (decision 0040): server side only, pure CPU, run on a thread.

The region is four fractions of the page as the expert saw it: the stored picture turned by the viewer's turn
(clockwise degrees; the one the box was drawn in, sent with it, not the shared `page_turns` row). It is cut from a
300 dpi render of the page's own PDF when there is one (print sharpness), else from the stored page picture
(150 dpi). Either way the page's stored rotation (`pages.rotation`, what the pipeline straightened) and the viewer's
turn are applied first, so the clip looks like what was on screen.
The long side is held to `MAX_SIDE` pixels; the picture is a q85 JPEG whose hash is kept with the clip.
"""

from __future__ import annotations

import hashlib
import io
import math
import warnings
from dataclasses import dataclass

import pypdfium2 as pdfium
from PIL import Image

from app.core.pdf import PDFIUM_LOCK

PDFIUM = PDFIUM_LOCK  # the one lock for the whole API process
PRINT_DPI = 300
MAX_PICTURE_PIXELS = 25_000_000  # as the pipeline's page pictures: a huge MediaBox or picture cannot take the memory
MAX_SIDE = 3600
JPEG_QUALITY = 85
Region = tuple[float, float, float, float]  # x0, y0, x1, y1: fractions 0..1 of the page as shown


class NothingToCutFrom(Exception):  # noqa: N818 (a plain reason, mapped to a 409 by the route)
    """The page has neither a PDF nor a picture that can be read."""


@dataclass(frozen=True)
class Clipped:
    jpeg: bytes
    width: int
    height: int
    sha256: str


def _scale(width_pt: float, height_pt: float) -> float:
    """The scale to ask pdfium for: 300 dpi, lowered (aspect ratio kept) if the picture would pass the pixel cap."""
    scale = PRINT_DPI / 72
    pixels = width_pt * height_pt * scale * scale
    if pixels <= MAX_PICTURE_PIXELS or pixels <= 0:
        return scale
    return scale * math.sqrt(MAX_PICTURE_PIXELS / pixels) * 0.999


def _render(page_pdf: bytes, rotation: int) -> Image.Image:
    with PDFIUM:  # not thread-safe: one caller at a time in the whole process (app.core.pdf)
        doc = pdfium.PdfDocument(page_pdf)
        try:
            page = doc[0]
            width, height = page.get_size()
            bitmap = page.render(scale=_scale(width, height), rotation=rotation)
            picture: Image.Image = bitmap.to_pil().convert("RGB")
            page.close()
            return picture
        finally:
            doc.close()


def _turned(picture: Image.Image, degrees: int) -> Image.Image:
    """`picture` turned clockwise by a quarter-turn multiple."""
    if degrees % 360 == 0:
        return picture
    method = {
        90: Image.Transpose.ROTATE_270,  # Pillow's ROTATE_n turns counterclockwise
        180: Image.Transpose.ROTATE_180,
        270: Image.Transpose.ROTATE_90,
    }[degrees % 360]
    return picture.transpose(method)


def _area(picture: Image.Image, region: Region) -> Image.Image:
    x0, y0, x1, y1 = region
    left, top = round(x0 * picture.width), round(y0 * picture.height)
    right = max(left + 1, round(x1 * picture.width))
    bottom = max(top + 1, round(y1 * picture.height))
    return picture.crop((left, top, min(right, picture.width), min(bottom, picture.height)))


def _encode(area: Image.Image) -> Clipped:
    longest = max(area.size)
    if longest > MAX_SIDE:
        factor = MAX_SIDE / longest
        area = area.resize(
            (max(1, round(area.width * factor)), max(1, round(area.height * factor))), Image.Resampling.LANCZOS
        )
    out = io.BytesIO()
    area.convert("RGB").save(out, "JPEG", quality=JPEG_QUALITY)
    data = out.getvalue()
    return Clipped(data, area.width, area.height, hashlib.sha256(data).hexdigest())


def make_clip(
    region: Region, *, page_pdf: bytes | None, picture: bytes | None, stored_rotation: int, turn: int
) -> Clipped:
    """The clip's picture. Raises `NothingToCutFrom` when neither source can be read."""
    if page_pdf is not None:
        try:
            shown = _render(page_pdf, (stored_rotation + turn) % 360)
        except Exception:  # noqa: BLE001 (a PDF pdfium cannot open: fall back to the picture, if there is one)
            if picture is None:
                raise NothingToCutFrom from None
        else:
            return _encode(_area(shown, region))
    if picture is None:
        raise NothingToCutFrom
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)  # a warning is as much a no as the error
            with Image.open(io.BytesIO(picture)) as stored:
                if stored.width * stored.height > MAX_PICTURE_PIXELS:  # the pipeline never stores one this big
                    raise NothingToCutFrom
                return _encode(_area(_turned(stored.convert("RGB"), turn), region))
    except (OSError, Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise NothingToCutFrom from None
