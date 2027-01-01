"""What slice G checks and freezes before it locks a supplementary report or a set of answers (PV-19a).

The main report's signing (slice F) refuses a cited fact that no longer stands, locks the draft the expert read, and
freezes what it was signed with. Slice G cannot import slice F, so the same protections are built here from core
contracts: `citable_facts` and `differs` (rule 2), `profile` (the named expert and the added declarations) and the
case's packs.

- `citations_stand`: every saved citation is still to a citable fact whose words and page match, on a page that is
  not set aside (a confirmed copy, quarantined or replaced) and is readable or typed. Ids only, never words.
  On a case processed progressively (ADR 0050), every cited page's checks have also finished, no part of it is
  left undecided and nothing on it is still open (a conflict, a possible duplicate, an incomplete fact, late facts
  not acknowledged); otherwise it raises 409 `not_signable`, naming the pages as slice F's `signable` does.
- `draft_matches`: the stored draft's paragraphs are exactly the ones the sign would lock.
- `freeze`: the pack declarations and the expert's added wording, the expert, and the pack and guideline versions,
  sealed under the same purpose slice F uses, so `GET .../report/versions/{id}/snapshots` shows them.
"""

from __future__ import annotations

import io
import json
import uuid
from collections import Counter
from collections.abc import Iterable, Sequence
from typing import Any

import docx

from app.core.contracts import page_reviews, page_states, profile
from app.core.contracts.citations import Citation, differs
from app.core.contracts.facts import citable_facts
from app.core.contracts.reading import PageReadLog
from app.core.crypto import CaseCrypto
from app.core.errors import ApiError
from app.core.hashing import sha256_hex
from app.core.packs import MergedPack
from app.features.after_serving.common import fetch_all

# The pages a report may not stand on: one set aside (a copy the expert confirmed, quarantined or replaced), or one
# the computer cannot read with nothing typed in its place (as slice F's `provenance.py`).
_SET_ASIDE = (
    "p.quarantined or p.superseded_by_page_id is not null"
    " or (p.duplicate_of_page_id is not null and coalesce(a.duplicate_status, '') = 'confirmed')"
)
_UNTYPED = "(p.unreadable or a.read_failure is not null) and coalesce(length(p.transcribed_by_expert_text), 0) = 0"


def _pages_where(condition: str) -> str:
    return (
        "select p.id from app.pages p left join app.page_analysis a on a.page_id = p.id"  # noqa: S608 (fixed)
        " where p.id = any(%s) and p.bundle_id = (select bundle_id from app.cases where id = %s)"
        f" and ({condition})"
    )


_UNUSABLE = _pages_where(f"{_SET_ASIDE} or ({_UNTYPED})")


def snapshot_purpose(kind: str) -> str:
    """The purpose slice F seals and opens its snapshots under (so its snapshots route reads ours)."""
    return f"report_snapshot:{kind}"


async def _pages_not_signable(
    conn: Any, case_id: uuid.UUID, page_ids: set[uuid.UUID], reads: PageReadLog | None
) -> list[dict[str, Any]]:
    """What stops a signature on these cited pages, in the shape and with the counting of slice F's `signable`. A
    page must be `checked` (a failed one never is, however it was looked at by eye) with nothing on it still open
    and every part of it decided. Pages set aside are left to the citation check."""
    rows = await fetch_all(conn, _pages_where(_SET_ASIDE), (sorted(page_ids), case_id))
    page_ids = page_ids - {r["id"] for r in rows}
    cited = [p for p in await page_states.page_states(conn, case_id) if p.page_id in page_ids]
    reviews = {r.page_id: r for r in await page_reviews.page_reviews(conn, case_id)}
    decided = {d.region_id for r in reviews.values() for d in r.region_dispositions}
    expert = await profile.named_expert(conn, case_id)
    read = await reads.read_page_ids(conn, case_id, expert.person_id) if reads and expert else set()
    open_on = [(p.page_no, reviews[p.page_id]) for p in cited if p.page_id in reviews]
    late = [
        (no, max(len(r.late_facts), 1))
        for no, r in open_on
        if r.page_id in read and (r.late_facts or r.acknowledgement_current is False)
    ]
    undecided = Counter(
        r.page_id for r in await page_states.page_regions_for(conn, list(page_ids)) if r.id not in decided
    )
    found = {
        "processing_incomplete": [(p.page_no, 1) for p in cited if p.state not in ("checked", "failed")],
        "failed_page_cited": [(p.page_no, 1) for p in cited if p.state == "failed"],
        "open_conflict": [(no, len(r.conflicts)) for no, r in open_on if r.conflicts],
        "open_duplicate": [(no, len(r.possible_duplicates)) for no, r in open_on if r.possible_duplicates],
        "open_incomplete": [(no, len(r.incomplete)) for no, r in open_on if r.incomplete],
        "late_facts_unacknowledged": late,
        "region_undecided": [(p.page_no, undecided[p.page_id]) for p in cited if undecided[p.page_id]],
    }
    return [
        {"code": code, "count": sum(n for _, n in pages), "pages": [p for p, _ in pages]}
        for code, pages in found.items()
        if pages
    ]


async def citations_stand(
    conn: Any, case_id: uuid.UUID, reads: PageReadLog | None, saved: Iterable[Sequence[Any]], crypto: CaseCrypto
) -> bool:
    """Whether every citation in `saved` (lists of citation JSON) still stands. Call it in the transaction that
    signs: on a progressive case no page can move from here until that transaction ends."""
    refs = [Citation.model_validate(c) for group in saved for c in group]
    if not refs:
        return True
    if await page_states.is_progressive(conn, case_id):
        # The case's revision lock, shared, before any page or fact is read (page_states' lock order).
        await page_states.current_revision(conn, case_id, lock=True)
        items = await _pages_not_signable(conn, case_id, {c.page_id for c in refs}, reads)
        if items:
            raise ApiError("not_signable", "Pages you cite are not ready to sign on.", 409, open=items)
    citable = {f.id: f for f in await citable_facts(conn, case_id, reads, crypto)}
    if any(differs(c, citable.get(c.fact_id)) for c in refs):
        return False
    unusable = await fetch_all(conn, _UNUSABLE, (sorted({c.page_id for c in refs}), case_id))
    return not unusable


async def draft_matches(
    conn: Any, storage: Any, crypto: CaseCrypto, case_id: uuid.UUID, path: str | None, blocks: Sequence[tuple[str, str]]
) -> bool:
    """Whether the stored draft says what `blocks` say: what the expert read is what is locked."""
    if path is None:
        return False
    data = await crypto.decrypt(conn, case_id, await storage.get(path), purpose=path)
    seen = [p.text for p in docx.Document(io.BytesIO(data)).paragraphs]
    return seen == [text for _, text in blocks]


def canonical(content: Any) -> bytes:
    return json.dumps(content, sort_keys=True, separators=(",", ":"), default=str).encode()


async def frozen(conn: Any, case_id: uuid.UUID, pack: MergedPack) -> dict[str, Any]:
    """What the version is signed with, by snapshot kind."""
    expert = await profile.named_expert(conn, case_id)
    return {
        "declarations": {
            "pack": [
                {"key": d["key"], "rule_ref": d.get("rule_ref"), "version": d.get("version"), "text": d["text"]}
                for d in pack.declarations()
            ],
            "added": [
                {"kind": d.kind, "text": d.text, "locked_at": d.locked_at}
                for d in await profile.declarations(conn, case_id)
            ],
        },
        "expert": {
            "person_id": expert.person_id if expert else None,
            "full_name": expert.full_name if expert else None,
            "registration_body": expert.registration_body if expert else None,
            "registration_number": expert.registration_number if expert else None,
        },
        "packs": pack.versions,
        "guidelines": pack.guidelines(),
    }


async def freeze(conn: Any, crypto: CaseCrypto, case_id: uuid.UUID, version_id: uuid.UUID, pack: MergedPack) -> None:
    """One sealed snapshot row per kind, while the version is still a draft (the database refuses it after)."""
    for kind, content in (await frozen(conn, case_id, pack)).items():
        plain = canonical(content)
        sealed = await crypto.encrypt(conn, case_id, plain, purpose=snapshot_purpose(kind))
        await conn.execute(
            "insert into app.report_snapshots (case_id, report_version_id, kind, content, sha256)"
            " values (%s, %s, %s, %s, %s)",
            (case_id, version_id, kind, sealed, sha256_hex(plain)),
        )
