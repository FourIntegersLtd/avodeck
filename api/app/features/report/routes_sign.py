"""Screen 18: sign the report, download a version, and see what a signed version was signed with.

`POST .../report/sign` (named expert, step-up) signs the case's latest draft: its latest final check must
be for that draft and have passed (409 `final_check_needed` / `final_check_failed`), every citation must
still stand (409 `citation_problems`), any corrected declaration must be acknowledged (409
`declaration_not_acknowledged`, F34) and the expert must confirm the declaration (422). Signing adds the
signature, name and date to both files, stores each file's SHA-256 and the frozen snapshots, locks the
version under the pack's document name ("Report 1"), records the acknowledged declaration and writes to
the audit log. Downloads stream with `no-store`, are audited, and a locked version's file must match its
stored hash (409 `hash_mismatch`).

With `PIPELINE_PROGRESSIVE_READY` on, signing also needs the processing revision the final check ran on and a page
manifest with nothing open (409 `processing_changed` / `not_signable`), and stores the manifest with the version.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo

from fastapi import Request, Response
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict

from app.core import audit
from app.core.auth.session import current_session
from app.core.auth.step_up import check_step_up
from app.core.contracts import page_states, profile
from app.core.contracts.citations import citation_problems
from app.core.contracts.clips import ClipUnavailable, clip_image
from app.core.contracts.email_address import is_email
from app.core.contracts.findings import undecided_finding_ids
from app.core.contracts.instructing_parties import instructing_party_contacts
from app.core.contracts.wording_lock import try_hold_for_signing
from app.core.errors import ApiError
from app.core.http import DbConn
from app.features.report import manifest as manifests
from app.features.report.assemble import opened_page_ids, served_screening_appendix
from app.features.report.checks import (
    checks_moved_on,
    declaration_version,
    draft_out_of_date,
    named_expert,
    scope_problems,
    standing_problems,
    statement_moved_on,
    wording_help_unsaid,
)
from app.features.report.common import Crypto, Pack, Reads, Sign, Storage, View, hold_versions, is_served, not_found
from app.features.report.jobs import file_path, latest_draft
from app.features.report.router import router
from app.features.report.signing import (
    canonical,
    frozen,
    open_signature,
    printed_figures,
    sha256,
    snapshot_purpose,
    stamp_docx,
    stamp_pdf,
    version_hash,
)
from app.features.report.words import long_date, word

NO_STORE = {"Cache-Control": "private, no-store"}
MEDIA = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pdf": "application/pdf",
}
FILE_KINDS = ("docx", "pdf")


class SignIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    declaration_confirmed: Literal[True]


class SignedVersion(BaseModel):
    id: uuid.UUID
    version_no: int
    display_name: str
    status: str
    locked_at: datetime
    sha256: str
    docx_sha256: str
    pdf_sha256: str


class SignedOut(BaseModel):
    version: SignedVersion


class SnapshotOut(BaseModel):
    kind: str
    sha256: str
    content: Any = None
    created_at: datetime


class SnapshotsOut(BaseModel):
    snapshots: list[SnapshotOut]


def conflict(code: str, message: str) -> ApiError:
    return ApiError(code, message, 409)


async def require_recipient_address(conn: Any, case_id: uuid.UUID) -> None:
    """Before an email serving: the report goes to the newest current instructing party, so refuse when there is
    none or their email address is not one (N-038). Signing needs no address: the report may not go by email."""
    current = await instructing_party_contacts(conn, case_id)
    if not current or not is_email(current[-1].email):
        raise conflict(
            "recipient_email_invalid",
            "There is no real email address for the person this report goes to. Add or correct it in case details.",
        )


async def _final_check_gate(conn: Any, case_id: uuid.UUID, pack: Any, version_id: uuid.UUID) -> None:
    cur = await conn.execute(
        "select report_version_id, passed, results, rules_sha from app.final_check_runs where case_id = %s"
        " order by at desc, created_at desc limit 1",
        (case_id,),
    )
    run = await cur.fetchone()
    if run is None or run[0] != version_id:
        raise conflict("final_check_needed", "Run the final check on the latest draft first.")
    if not run[1]:
        raise conflict("final_check_failed", "Fix what the final check found first.")
    if checks_moved_on(pack, run[2], run[3]):
        raise conflict("final_check_needed", "The final check has changed since you ran it. Check my report again.")


async def _signed_name(conn: Any, case_id: uuid.UUID, kind: str, language: str) -> str:
    cur = await conn.execute(
        "select count(*) from app.report_versions where case_id = %s and type = %s and locked_at is not null",
        (case_id, kind),
    )
    row = await cur.fetchone()
    n = int(row[0]) + 1 if row else 1
    return word(language, "supplementary" if kind == "supplementary" else "report", n=n)


async def _wording_help_said(conn: Any, case_id: uuid.UUID, pack: Any, crypto: Any, version_id: uuid.UUID) -> None:
    if await wording_help_unsaid(conn, case_id, pack.language, crypto, version_id):
        raise conflict("final_check_needed", "The report does not yet say what help you used. Check my report again.")


async def _scope_unchanged(
    conn: Any, case_id: uuid.UUID, pack: Any, crypto: Any, reads: Any, version_id: uuid.UUID
) -> None:
    """What the "What I reviewed" appendix claims must be true as it is sealed: the reading checks run again."""
    if await scope_problems(conn, case_id, pack, crypto, reads, version_id):
        raise conflict("final_check_needed", "What you reviewed has changed since the final check. Run it again.")


async def _open_nothing(
    conn: Any, case_id: uuid.UUID, pack: Any, crypto: Any, reads: Any, version_id: uuid.UUID
) -> manifests.Manifest:
    """The manifest as it is now, with nothing open (409 `not_signable`)."""
    manifest = await manifests.build_manifest(
        conn,
        case_id,
        version_id=version_id,
        pack=pack,
        reads=reads,
        crypto=crypto,
        opened_pages=opened_page_ids,
    )
    if manifests.signable(manifest):
        raise conflict("not_signable", "There are pages still to finish. Check my report again to see them.")
    return manifest


def _changed() -> ApiError:
    return conflict("processing_changed", "The records changed since the final check. Check my report again.")


async def _manifest_gate(
    conn: Any, case_id: uuid.UUID, pack: Any, crypto: Any, reads: Any, version_id: uuid.UUID
) -> manifests.Manifest:
    """ADR 0050: under the case's revision lock (shared, held to the end of the signature), the revision must be the
    one the final check ran on, nothing may be open, and the pages must be as they were then."""
    revision = await page_states.current_revision(conn, case_id, lock=True)
    cur = await conn.execute(
        "select processing_revision, manifest_hash from app.final_check_runs where case_id = %s"
        " order by at desc, created_at desc limit 1",
        (case_id,),
    )
    run = await cur.fetchone()
    if run is None or run[0] != revision.number:
        raise _changed()
    manifest = await _open_nothing(conn, case_id, pack, crypto, reads, version_id)
    if run[1] != manifest.hash or await statement_moved_on(conn, case_id, pack, crypto, reads, version_id, manifest):
        raise _changed()
    return manifest


# Shown only once the version is served: it names the issue of pages the expert had not read when they signed.
SCREENING_SNAPSHOT = "screening_appendix"


async def _findings_decided(conn: Any, case_id: uuid.UUID) -> None:
    """The extra checks can run again after the final check passed: nothing they found since is sealed over."""
    if await undecided_finding_ids(conn, case_id):
        raise conflict("final_check_needed", "There are new things to look at since the final check. Run it again.")


@router.post("/cases/{case_id}/report/sign", response_model=SignedOut)
async def sign_report(
    case_id: uuid.UUID,
    body: SignIn,
    access: Sign,
    conn: DbConn,
    crypto: Crypto,
    storage: Storage,
    reads: Reads,
    pack: Pack,
) -> SignedOut:
    version_id = await latest_draft(conn, case_id)
    if version_id is None:
        raise conflict("not_built", "Build the report first.")
    # Hold the versions, then read again: a second sign finds this no longer a draft, and a serve that was under way is
    # seen (rule 8: nothing is signed once the report is served). One that starts now waits for this signature.
    await hold_versions(conn, case_id)
    cur = await conn.execute(
        "select version_no, type, docx_path, pdf_path from app.report_versions where id = %s and status = 'draft'",
        (version_id,),
    )
    row = await cur.fetchone()
    if row is None or await is_served(conn, case_id):
        raise conflict("not_built", "Build the report first.")
    await _final_check_gate(conn, case_id, pack, version_id)
    stale = await draft_out_of_date(conn, case_id, pack, crypto, version_id)
    if stale == "writing":
        raise conflict("final_check_needed", "Your writing has changed since the final check. Check my report again.")
    if stale == "details":
        raise conflict("final_check_needed", "Details printed in the report have changed. Check my report again.")
    if stale == "builder":
        raise conflict("final_check_needed", "The report's standard wording has changed. Check my report again.")
    # A check of the words that is with the model has stored no call yet, so the gate below cannot see it. Held to the
    # seal: none can start in between.
    if not await try_hold_for_signing(conn, case_id):
        raise conflict(
            "final_check_needed",
            "A check of your wording is still running. Check my report again when it has finished.",
        )
    await _wording_help_said(conn, case_id, pack, crypto, version_id)
    # Take turns with setup's focus confirm (it holds this lock to the end of its transaction and never touches the
    # draft row, so taking it after the draft lock cannot deadlock): a new focus version cannot commit between the
    # re-check below and the seal. The key must stay identical to the one in setup's `confirm_focus`. Spot-check and
    # page-read writes (reader) do not take it, so the reading checks run once more just before the seal.
    await conn.execute("select pg_advisory_xact_lock(hashtextextended('focus_confirm:' || %s::text, 0))", (case_id,))
    # And with setup's `put_focus_choice`, for the same reason: switching focused review on or off changes which of the
    # reading checks decide. Its key too must stay identical.
    await conn.execute("select pg_advisory_xact_lock(hashtextextended('focus_choice:' || %s::text, 0))", (case_id,))
    await _scope_unchanged(conn, case_id, pack, crypto, reads, version_id)
    await _findings_decided(conn, case_id)
    if await citation_problems(conn, case_id, reads, crypto) or await standing_problems(conn, case_id, crypto, reads):
        raise conflict("citation_problems", "A cited fact has changed since the final check.")
    cur = await conn.execute(
        "select acknowledged_declaration_version from app.report_settings where case_id = %s", (case_id,)
    )
    ack = await cur.fetchone()
    current = declaration_version(pack)
    if ack is not None and ack[0] is not None and ack[0] != current:
        raise conflict("declaration_not_acknowledged", "Read the corrected declaration first.")

    manifest = None
    if await manifests.progressive(conn, case_id):
        manifest = await _manifest_gate(conn, case_id, pack, crypto, reads, version_id)

    # The connection is deliberately kept while the pictures are read and decrypted: signing holds `for update` and
    # `pg_advisory_xact_lock` locks, and releasing the connection COMMITs, which would drop them and let a second
    # sign or a rebuild slip in between the check and the seal. A report has few pictures, so the hold is short.
    figures = await printed_figures(conn, version_id)
    for (
        figure
    ) in figures:  # the pictures the draft printed must still be there, byte for byte, before anything is sealed
        try:
            picture = await clip_image(conn, case_id, uuid.UUID(figure["clip_id"]), storage=storage, crypto=crypto)
        except ClipUnavailable as exc:
            raise conflict(
                "clip_unavailable", "A picture in the report could not be opened. Build the report again."
            ) from exc
        if picture.sha256 != figure["sha256"]:
            raise conflict("clip_unavailable", "A picture in the report could not be opened. Build the report again.")

    signature = await profile.signature(conn, case_id)
    expert = await named_expert(conn, case_id)
    if signature is None or expert is None:
        raise conflict("signature_unavailable", "Add your signature first.")
    try:
        image = open_signature(
            crypto.provider, await storage.get(signature.storage_path), expert["person_id"], signature.id
        )
    except Exception as exc:  # noqa: BLE001 - an unreadable signature cannot be signed with
        raise conflict("signature_unavailable", "Your signature could not be opened.") from exc
    if sha256(image) != signature.sha256:
        raise conflict("signature_unavailable", "Your signature could not be opened.")

    version_no, kind, docx_draft, pdf_draft = row
    today = datetime.now(ZoneInfo(pack.timezone)).date()
    lines = [
        str(expert["full_name"] or ""),
        word(pack.language, "signed_on", date=long_date(pack.language, pack.date_order, today)),
    ]
    files: dict[str, bytes] = {}
    for fmt, draft in (("docx", docx_draft), ("pdf", pdf_draft)):
        data = await crypto.decrypt(conn, case_id, await storage.get(draft), purpose=draft)
        files[fmt] = stamp_docx(data, image, lines) if fmt == "docx" else stamp_pdf(data, image, lines)
    attempt = uuid.uuid4().hex  # each attempt writes its own files; the row records the ones that won
    paths = {fmt: file_path(case_id, version_id, f"signed-{attempt}.{fmt}") for fmt in FILE_KINDS}
    hashes = {fmt: sha256(files[fmt]) for fmt in FILE_KINDS}
    try:
        for fmt in FILE_KINDS:
            await storage.put(paths[fmt], await crypto.encrypt(conn, case_id, files[fmt], purpose=paths[fmt]))
            await conn.execute(
                "insert into app.report_snapshots (case_id, report_version_id, kind, content_ref, sha256)"
                " values (%s, %s, %s, %s, %s)",
                (case_id, version_id, fmt, paths[fmt], hashes[fmt]),
            )
        sealed_with = await frozen(conn, case_id, pack, signature, figures)
        screening = await served_screening_appendix(conn, case_id, reads, pack, opened_page_ids)
        if screening is not None:
            sealed_with[SCREENING_SNAPSHOT] = {"lines": screening}
        for snap_kind, content in sealed_with.items():
            plain = canonical(content)
            sealed = await crypto.encrypt(conn, case_id, plain, purpose=snapshot_purpose(snap_kind))
            await conn.execute(
                "insert into app.report_snapshots (case_id, report_version_id, kind, content, sha256)"
                " values (%s, %s, %s, %s, %s)",
                (case_id, version_id, snap_kind, sealed, sha256(plain)),
            )
        name = await _signed_name(conn, case_id, kind, pack.language)
        # After the slow steps, next to the seal. The revision lock stops neither a change of state, a page read nor
        # another person's own-eyes check.
        if manifest is not None:
            if (await _open_nothing(conn, case_id, pack, crypto, reads, version_id)).hash != manifest.hash:
                raise _changed()
        await _scope_unchanged(conn, case_id, pack, crypto, reads, version_id)
        await _findings_decided(conn, case_id)
        await _wording_help_said(conn, case_id, pack, crypto, version_id)  # the opinion screen takes no lock of ours
        if manifest is not None:  # what was signed over, kept with the version (rule 8)
            await conn.execute(
                "insert into app.report_page_manifests (report_version_id, case_id, revision_number, manifest_hash,"
                " manifest_rows) values (%s, %s, %s, %s, %s)",
                (version_id, case_id, manifest.revision, manifest.hash, Jsonb(manifests.rows_json(manifest.rows))),
            )
        cur = await conn.execute(
            "update app.report_versions set status = 'locked', display_name = %s, docx_path = %s, pdf_path = %s,"
            " sha256 = %s where id = %s returning locked_at, sha256",
            (name, paths["docx"], paths["pdf"], version_hash(hashes["docx"], hashes["pdf"]), version_id),
        )
    except Exception:
        await storage.delete(list(paths.values()))  # the rows roll back with the request; the files do not
        raise
    locked = await cur.fetchone()
    assert locked is not None
    await conn.execute(
        "insert into app.report_settings (case_id, acknowledged_declaration_version, version) values (%s, %s, 2)"
        " on conflict (case_id) do update set"
        " acknowledged_declaration_version = excluded.acknowledged_declaration_version,"
        " version = app.report_settings.version + 1, updated_at = now()",
        (case_id, current),
    )
    await audit.record(conn, action="report.signed", target=f"report_version:{version_id}", case_id=case_id)
    return SignedOut(
        version=SignedVersion(
            id=version_id,
            version_no=version_no,
            display_name=name,
            status="locked",
            locked_at=locked[0],
            sha256=locked[1],
            docx_sha256=hashes["docx"],
            pdf_sha256=hashes["pdf"],
        )
    )


@router.get(
    "/cases/{case_id}/report/versions/{version_id}/download",
    response_class=Response,
    responses={200: {"content": {MEDIA["docx"]: {}, MEDIA["pdf"]: {}}}},
)
async def download_version(
    case_id: uuid.UUID,
    version_id: uuid.UUID,
    format: Literal["docx", "pdf"],
    request: Request,
    access: View,
    conn: DbConn,
    crypto: Crypto,
    storage: Storage,
) -> Response:
    cur = await conn.execute(
        "select docx_path, pdf_path, locked_at from app.report_versions where id = %s and case_id = %s",
        (version_id, case_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise not_found()
    path = row[0] if format == "docx" else row[1]
    if path is None:
        raise not_found()
    if row[2] is not None:
        check_step_up(current_session(request))  # a signed report leaving Avodeck is an export (rule 10)
    data = await crypto.decrypt(conn, case_id, await storage.get(path), purpose=path)
    if row[2] is not None:
        cur = await conn.execute(
            "select sha256 from app.report_snapshots where report_version_id = %s and kind = %s",
            (version_id, format),
        )
        stored = await cur.fetchone()
        if stored is None or stored[0] != sha256(data):
            raise conflict("hash_mismatch", "This file does not match the signed version.")
    await audit.record(conn, action="report.downloaded", target=f"report_version:{version_id}", case_id=case_id)
    return Response(content=data, media_type=MEDIA[format], headers={**NO_STORE, "X-Content-SHA256": sha256(data)})


@router.get("/cases/{case_id}/report/versions/{version_id}/snapshots", response_model=SnapshotsOut)
async def version_snapshots(
    case_id: uuid.UUID, version_id: uuid.UUID, access: View, conn: DbConn, crypto: Crypto
) -> SnapshotsOut:
    cur = await conn.execute("select 1 from app.report_versions where id = %s and case_id = %s", (version_id, case_id))
    if await cur.fetchone() is None:
        raise not_found()
    cur = await conn.execute(
        "select kind, content, sha256, created_at from app.report_snapshots s where report_version_id = %s"
        " and (kind <> %s or exists (select 1 from app.report_servings v where v.report_version_id ="
        " s.report_version_id)) order by kind",
        (version_id, SCREENING_SNAPSHOT),
    )
    out: list[SnapshotOut] = []
    for kind, content, digest, at in await cur.fetchall():
        shown = None
        if content is not None:
            plain = await crypto.decrypt(conn, case_id, bytes(content), purpose=snapshot_purpose(kind))
            shown = json.loads(plain)
        out.append(SnapshotOut(kind=kind, sha256=digest, content=shown, created_at=at))
    return SnapshotsOut(snapshots=out)
