"""Slice B routes: clips (decision 0040), behind the flag `clips` (404 while it is off).

A clip is a picture of part of a page, cut on the server from the stored page and kept sealed for the report. The
browser sends only where (four fractions of the page as shown), the turn the page was shown in, and an optional
name. Clipping is not reading: it records no read and shows no suggestion. The name and the picture are never logged
(rule 6). Added to the reader router.

Order of writing, so a row never lacks its picture: the picture is stored first, then the row is added, and the
picture is removed again if the row cannot be added.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import uuid
from typing import Annotated

from fastapi import Depends, Request, Response

from app.core.auth.access import CaseAccess, require_case_access
from app.core.contracts.document_words import page_pdf_path
from app.core.crypto import CaseCrypto, CaseKeyDestroyed, CaseKeyMissing, CiphertextInvalid
from app.core.errors import ApiError
from app.core.flags import require_flag
from app.core.http import CurrentScope, DbConn, release_connection
from app.core.storage import CaseFileStorage, StorageError
from app.features.reader import clips_repo
from app.features.reader.clips_crop import NothingToCutFrom, make_clip
from app.features.reader.clips_schemas import ClipIn, ClipList, ClipOut, ClipRename
from app.features.reader.router import router

log = logging.getLogger(__name__)

FLAG = "clips"
View = Annotated[CaseAccess, Depends(require_case_access("case.view_content"))]
Read = Annotated[CaseAccess, Depends(require_case_access("page.read"))]
Flagged = [Depends(require_flag(FLAG))]
NO_STORE = {"cache-control": "private, no-store"}


def _not_found() -> ApiError:
    return ApiError("not_found", "We couldn't find that clip.", 404)


def _stores(request: Request) -> tuple[CaseFileStorage, CaseCrypto]:
    storage: CaseFileStorage | None = getattr(request.app.state, "storage", None)
    crypto: CaseCrypto | None = getattr(request.app.state, "crypto", None)
    if storage is None or crypto is None:
        raise ApiError("unavailable", "File storage is not ready.", 503)
    return storage, crypto


async def _open_if_there(
    storage: CaseFileStorage, crypto: CaseCrypto, key: bytes, case_id: uuid.UUID, path: str | None
) -> bytes | None:
    if path is None:
        return None
    try:
        sealed = await storage.get(path)
    except StorageError:  # not there (or not readable): the clip is cut from the other source, if there is one
        return None
    return await crypto.open_with(key, case_id, sealed, purpose=path)


@router.post("/pages/{page_no}/clips", response_model=ClipOut, status_code=201, dependencies=Flagged)
async def add_clip(
    case_id: uuid.UUID,
    page_no: int,
    body: ClipIn,
    access: Read,
    request: Request,
    response: Response,
    conn: DbConn,
    scope: CurrentScope,
) -> ClipOut:
    storage, crypto = _stores(request)
    page = await clips_repo.source(conn, case_id, page_no)
    if page is None:
        raise ApiError("not_found", "We couldn't find that page.", 404)
    try:
        key = await crypto.key(conn, case_id)
    except CaseKeyMissing:  # nothing was ever stored for this case, so there is nothing to cut from
        raise ApiError("conflict", "This page has no picture to clip from yet.", 409) from None
    await release_connection(request)  # reading, cutting and storing take a while: no connection meanwhile

    pdf = await _open_if_there(storage, crypto, key, case_id, page_pdf_path(case_id, page["id"]))
    picture = await _open_if_there(storage, crypto, key, case_id, page["image_path"])
    region = body.region
    turn = body.turn if body.turn is not None else page["turn"]  # the box was drawn in this turn, whatever is saved
    try:
        clipped = await asyncio.to_thread(
            make_clip,
            (region.x0, region.y0, region.x1, region.y1),
            page_pdf=pdf,
            picture=picture,
            stored_rotation=page["rotation"],
            turn=turn,
        )
    except NothingToCutFrom:
        raise ApiError("conflict", "This page has no picture to clip from yet.", 409) from None

    clip_id = uuid.uuid4()
    path = clips_repo.clips_path(case_id, clip_id)
    try:
        await storage.put(path, await crypto.seal_with(key, case_id, clipped.jpeg, purpose=path))
    except StorageError:
        raise ApiError("unavailable", "The clip could not be saved. Please try again.", 503) from None
    try:
        async with request.app.state.database.request(scope) as fresh:
            made = await clips_repo.add(
                fresh,
                crypto,
                clip_id=clip_id,
                case_id=case_id,
                page_id=page["id"],
                region=region,
                rotation=turn,
                label=(body.label or "").strip(),
                sha256=clipped.sha256,
                width_px=clipped.width,
                height_px=clipped.height,
                person_id=scope.person_id,
            )
    except BaseException:
        try:  # no row, so no picture either
            await storage.delete([path])
        except StorageError as error:
            log.warning("a clip picture was left behind (%s)", type(error).__name__)
        raise
    response.headers.update(NO_STORE)
    return made


@router.get("/clips", response_model=ClipList, dependencies=Flagged)
async def list_clips(
    case_id: uuid.UUID,
    access: View,
    request: Request,
    response: Response,
    conn: DbConn,
    include_removed: bool = False,
) -> ClipList:
    _, crypto = _stores(request)
    response.headers.update(NO_STORE)
    return ClipList(clips=await clips_repo.listing(conn, crypto, case_id, include_removed=include_removed))


@router.get("/clips/{clip_id}/image", response_class=Response, dependencies=Flagged)
async def clip_image(case_id: uuid.UUID, clip_id: uuid.UUID, access: View, request: Request, conn: DbConn) -> Response:
    storage, crypto = _stores(request)
    found = await clips_repo.picture_of(conn, case_id, clip_id)  # also for a removed clip
    if found is None:
        raise _not_found()
    path, sha256 = found
    try:
        key = await crypto.key(conn, case_id)
    except (CaseKeyMissing, CaseKeyDestroyed):  # no key, so no picture that can be opened: the same as a missing one
        raise _not_found() from None
    await release_connection(request)
    try:
        sealed = await storage.get(path)
        picture = await crypto.open_with(key, case_id, sealed, purpose=path)
    except (StorageError, CiphertextInvalid):  # not there, or not what was sealed
        raise _not_found() from None
    if hashlib.sha256(picture).hexdigest() != sha256:  # a changed picture is never shown (the report refuses it too)
        log.warning("a clip picture does not match its hash")
        raise _not_found()
    return Response(picture, media_type="image/jpeg", headers=NO_STORE)


@router.patch("/clips/{clip_id}", response_model=ClipOut, dependencies=Flagged)
async def rename_clip(
    case_id: uuid.UUID,
    clip_id: uuid.UUID,
    body: ClipRename,
    access: Read,
    request: Request,
    response: Response,
    conn: DbConn,
) -> ClipOut:
    _, crypto = _stores(request)
    if not await clips_repo.rename(conn, crypto, case_id, clip_id, body.label.strip()):
        raise _not_found()
    found = await clips_repo.one(conn, crypto, case_id, clip_id)
    if found is None:
        raise _not_found()
    response.headers.update(NO_STORE)
    return found


@router.delete("/clips/{clip_id}", status_code=204, response_class=Response, dependencies=Flagged)
async def remove_clip(case_id: uuid.UUID, clip_id: uuid.UUID, access: Read, conn: DbConn) -> Response:
    """Hides the clip from lists; the picture stays, so a figure already placed from it still shows."""
    if await clips_repo.remove(conn, case_id, clip_id) == "missing":
        raise _not_found()
    return Response(status_code=204)
