"""The parser calls the pipeline runs in killable child processes (audit 13, DP-09; `app.core.sandbox`).

Every function here is importable at the top level, takes only picklable arguments (paths, bytes, numbers,
dataclasses) and returns only picklable results, because it runs in a child of the sandbox pool that shares nothing
with the worker. They are the only places the pipeline hands a stranger's bytes to pikepdf, PDFium or Pillow.
The service looks them up on this module at call time (`sandbox.run(parsing.cut_pages, ...)`), so a test can swap
one for a stand-in that hangs or exits. Nothing here logs; an error carries a class and no text (rule 6).
"""

from __future__ import annotations

import hashlib
import io
import os
import shutil
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import pikepdf

from app.core.ai.ocr import OcrPage
from app.core.config import document_limits
from app.core.pdf import cut_page
from app.features.pipeline import convert, render, split
from app.features.pipeline.render import Pictures
from app.features.pipeline.words import usable_text_layer


class TooManyPages(Exception):
    """A document has more pages than `MAX_DOCUMENT_PAGES` (or would take the bundle past `MAX_BUNDLE_PAGES`)."""


def checked_pages(source: Path | str | bytes, max_pages: int | None = None) -> int:
    """The page count of a PDF, after cutting every page once and dropping it, so a damaged page stops the
    document here (F2), as it always did, not part-way through the pictures.

    The reader is told not to repair (`attempt_recovery=False`): a cut-off file, or one whose cross-reference
    table is wrong, raises `PdfError` instead of being silently rebuilt with pages lost (V4d). A PDF with no
    pages raises too (V4e), so either way the file is listed as damaged and the expert is told. A PDF over
    `max_pages` (default `MAX_DOCUMENT_PAGES`) raises `TooManyPages` on the count alone, before any page is cut."""
    cap = document_limits().max_document_pages if max_pages is None else max_pages
    with pikepdf.open(io.BytesIO(source) if isinstance(source, bytes) else source, attempt_recovery=False) as pdf:
        count = len(pdf.pages)
        if count == 0:
            raise pikepdf.PdfError("no pages")
        if count > cap:
            raise TooManyPages
        for index in range(count):
            cut_page(pdf, index)
        return count


def count_pages(source: str | bytes, max_pages: int) -> int:
    return checked_pages(source, max_pages)


def declared_pages(path: str) -> int | None:
    """The page count the PDF itself states in its page tree (PV-11), or None when it states none. A file cut off
    after a page was lost still says how many pages it started with; `count_pages` counts the ones that are there."""
    with pikepdf.open(path, attempt_recovery=False) as pdf:
        stated = pdf.Root.Pages.get("/Count")
        return int(stated) if stated is not None else None


def cut_pages(path: str, indexes: list[int]) -> list[bytes]:
    """Pages `indexes` (0-based) of the PDF at `path`, each as its own PDF, with the reader that counted them."""
    with pikepdf.open(path, attempt_recovery=False) as pdf:
        return [cut_page(pdf, index) for index in indexes]


def halves(page_pdf: bytes, axis: str, at: float, first: str) -> bytes:
    """The two-page cut of one stored page (the expert's split request), made in a sandbox child."""
    return split.halves(page_pdf, axis, at, first)


def picture_hash(thumbnail: bytes) -> int:
    """The duplicate check's perceptual hash of a stored thumbnail (a decode of bytes drawn from the document)."""
    # Imported here, not at the top: duplicates pulls in the identifier stripper and spaCy (~0.9 s) that a parser child
    # does not otherwise need.
    from app.features.pipeline import duplicates

    return duplicates.picture_hash(thumbnail)


def unpack(data: bytes, filename: str, limits: convert.Limits) -> convert.Unpacked:
    return convert.unpack(data, filename, limits)


@dataclass(frozen=True)
class FileMember:
    """A file found inside an email or a zip, left as a file in the caller's scratch directory."""

    filename: str
    path: str
    size: int
    sha256: str
    media_type: str


@dataclass(frozen=True)
class UnpackedFiles:
    """`convert.Unpacked` with the bytes left on disk: only paths, sizes and hashes cross the pipe."""

    media_type: str
    pdf_path: str | None = None
    members: list[FileMember] = field(default_factory=list)
    exhibit: bool = False


def _write(directory: str, name: str, data: bytes) -> str:
    path = os.path.join(directory, name)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    return path


def unpack_file(path: str, filename: str, limits: convert.Limits, out_dir: str) -> UnpackedFiles:
    """`unpack` of the file at `path`, read here and not sent through the pipe; the converted PDF and each member
    are written to `out_dir` (the caller's private scratch directory) and come back as paths."""
    found = convert.unpack(Path(path).read_bytes(), filename, limits)
    pdf_path = _write(out_dir, "pdf", found.pdf) if found.pdf is not None else None
    members = []
    for n, member in enumerate(found.members, start=1):
        members.append(
            FileMember(
                filename=member.filename,
                path=_write(out_dir, f"member-{n}", member.data),
                size=len(member.data),
                sha256=hashlib.sha256(member.data).hexdigest(),
                media_type=convert.sniff(member.data, member.filename),
            )
        )
    return UnpackedFiles(found.media_type, pdf_path, members, found.exhibit)


UNREADABLE_ARCHIVE = "Unreadable-Archive"


def archive_refusal(source: bytes | str, limits: convert.Limits) -> str | None:
    """Why a zip (its bytes, or a path) must not be opened, as a code: it has a locked entry, it unpacks past the
    limits the scanner and the pipeline hold to, or it breaks the reader. Read from its directory only. None when it
    may be opened (or is not a zip at all, which is kept as an exhibit)."""
    try:
        with zipfile.ZipFile(io.BytesIO(source) if isinstance(source, bytes) else source) as z:
            infos = [i for i in z.infolist() if not i.is_dir()]
    except zipfile.BadZipFile:
        return None
    except MemoryError:
        raise
    except Exception:  # noqa: BLE001 - an archive we cannot read is not opened, and the job goes on
        return UNREADABLE_ARCHIVE
    if any(i.flag_bits & 0x1 for i in infos):
        return "Encrypted-Archive"
    if len(infos) > limits.max_members or sum(i.file_size for i in infos) > limits.max_bytes:
        return "Archive-Over-Limits"
    return None


def zip_listing(path: str, limits: convert.Limits) -> tuple[str | None, list[tuple[int, str, int]]]:
    """(why not to open it, its files as (directory index, name, size) in archive order) of the zip at `path`. Every
    file is read through once, a block at a time, so none fails after some are stored. A damaged zip gives
    ("damaged", []) and is kept whole; any other failure refuses it."""
    refusal = archive_refusal(path, limits)
    if refusal:
        return refusal, []
    try:
        with zipfile.ZipFile(path) as z:
            found = []
            for index, info in enumerate(z.infolist()):
                if info.is_dir() or info.filename.startswith("__MACOSX/"):
                    continue
                with z.open(info) as member:
                    while member.read(1024 * 1024):
                        pass
                found.append((index, info.filename, info.file_size))
            return None, found
    except zipfile.BadZipFile:
        return "damaged", []
    except MemoryError:
        raise
    except Exception:  # noqa: BLE001 - as in `archive_refusal`
        return UNREADABLE_ARCHIVE, []


def zip_member(path: str, index: int) -> bytes:
    """One file of a zip `zip_listing` has read through."""
    with zipfile.ZipFile(path) as z:
        return z.read(z.infolist()[index])


def zip_member_to(path: str, index: int, out: str) -> None:
    """`zip_member` written to the file at `out` a block at a time: for one too big to hold."""
    with zipfile.ZipFile(path) as z, z.open(z.infolist()[index]) as member, open(out, "wb") as target:
        shutil.copyfileobj(member, target, 1024 * 1024)


def unpack_at(path: str, filename: str, limits: convert.Limits) -> convert.Unpacked:
    """`unpack` of the file at `path`, read in the child so the caller never holds a second copy of it."""
    return convert.unpack(Path(path).read_bytes(), filename, limits)


def text_layer(page_pdf: bytes) -> OcrPage | None:
    return usable_text_layer(page_pdf)


def pictures(page_pdf: bytes, rotation: int) -> Pictures:
    return render.render(page_pdf, rotation)
