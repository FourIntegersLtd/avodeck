"""Slice C's worker jobs: `extract_questions` (T-06) and `prefill_case` (T-04).

`extract_questions` reads every letter of the case not yet read, oldest first (a second letter queued before
the first was read is not skipped): OCR, identifiers out (`pii.strip`, rule 7), T-06 through the AI kit,
then the word check (rule 2). Each kept question or assumption stores the original words of the run it
cites, so the stored wording is always an exact piece of the letter; anything the model rewrote is refused
and counted. The paragraph reference is read from the letter's layout and the "usually outside the
expertise" flag from the pack, both in code. Rows start `suggested`, tied to the instruction version. A
newer letter on a case never served moves the earlier questions to the new version: if it adds a question,
a set confirmed on the previous letter reopens (they return to suggested, with a warning on screen 06); if
it adds none, the confirmed set stays confirmed. Oral instructions carry no questions and are skipped when
finding the previous letter, so they never hide its lock.

`prefill_case` reads the latest letter and asks T-04 for case details. A name is stored as the cited words
of the letter, never the model's value, and a run hidden by the identifier strip is refused; a key must be
one of the pack's and the cited words must carry the pack's word for it; a due date must be written out in
the cited words (read with the pack's date order and language). Kept suggestions are stored encrypted,
waiting for the expert; nothing is applied to the case.

No text reaches a log or a job row (rule 6).
"""

from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Mapping
from datetime import date
from typing import Any

from psycopg import AsyncConnection

from app.core.ai import pii, provenance
from app.core.ai.bedrock import ModelRequestRefused
from app.core.ai.kit import InvalidOutput
from app.core.contracts.case_identity import Identity, identity_for
from app.core.contracts.focus import on_for_case
from app.core.crypto import CaseCrypto
from app.core.errors import ProcessingPaused
from app.core.jobs import JobContext, registry
from app.core.packs import MergedPack
from app.core.storage import CaseFileStorage
from app.features.setup import ai_tasks, focus
from app.features.setup.identity import read_date_of_birth
from app.features.setup.letter import Found, Letter, checked_items, own_label, short_title
from app.features.setup.services import current

logger = logging.getLogger("app.setup")

PARTY_NAME = "party_name"
PREFILL_VALUE = "prefill_value"
_ISO = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")


async def read_document(
    conn: AsyncConnection, storage: CaseFileStorage, crypto: CaseCrypto, case_id: uuid.UUID, prefix: str
) -> bytes:
    parts = []
    for path in sorted(await storage.list(prefix)):
        parts.append(await crypto.decrypt(conn, case_id, await storage.get(path), purpose=path))
    return b"".join(parts)


async def scan_verdict(conn: AsyncConnection, document_prefix: str) -> bool | None:
    """Whether the document stored under this path was scanned clean; None while it has no verdict (audit 12, V2e)."""
    cur = await conn.execute(
        "select s.clean from app.documents d join app.document_scans s on s.document_id = d.id"
        " where d.storage_path = %s",
        (document_prefix,),
    )
    row = await cur.fetchone()
    return None if row is None else bool(row[0])


async def read_letter(ctx: JobContext, pack: MergedPack, document_prefix: str, who: Identity) -> Letter:
    services = current()
    _, ocr = services.ai()
    storage, crypto = services.files()
    async with ctx.transaction() as conn:
        if await scan_verdict(conn, document_prefix) is not True:
            # Nothing reaches OCR or the AI unless the scan recorded the file clean. The callers choose the letters
            # first, so this is the last stop: wait for the verdict like any busy service.
            raise ProcessingPaused("service_busy")
        document = await read_document(conn, storage, crypto, ctx.case_id, document_prefix)
    letter = Letter.from_ocr(await ocr.analyse(document, "layout"))
    letter.mask(pack=pack, names=who.names, dates_of_birth=who.dates_of_birth)
    return letter


# A version that can carry questions: a letter (any kind but oral) with its file.
_LETTERS = "app.instruction_versions v join app.documents d on d.id = v.document_id where v.kind <> 'oral'"


async def _latest_letter(conn: AsyncConnection, case_id: uuid.UUID) -> tuple[uuid.UUID, int, str] | None:
    cur = await conn.execute(
        f"select v.id, v.version_no, d.storage_path from {_LETTERS} and v.case_id = %s"  # noqa: S608
        " order by v.version_no desc limit 1",
        (case_id,),
    )
    row = await cur.fetchone()
    if row is None or row[2] is None:
        return None
    return row[0], int(row[1]), str(row[2])


_NOT_READ = (
    " and d.storage_path is not null and not exists (select 1 from app.instruction_extractions e"
    " where e.instruction_version_id = v.id)"
)


async def unread_letters(conn: AsyncConnection, case_id: uuid.UUID) -> list[tuple[uuid.UUID, int, str]]:
    """The case's letters not read yet, oldest first. Only a letter whose scan is recorded clean (audit 12, V2e):
    one that is flagged is never read, and one not scanned yet waits (`waiting_for_scan`)."""
    cur = await conn.execute(
        f"select v.id, v.version_no, d.storage_path from {_LETTERS} and v.case_id = %s"  # noqa: S608
        f"{_NOT_READ} and exists (select 1 from app.document_scans s where s.document_id = d.id and s.clean)"
        " order by v.version_no",
        (case_id,),
    )
    return [(r[0], int(r[1]), str(r[2])) for r in await cur.fetchall()]


async def waiting_for_scan(conn: AsyncConnection, case_id: uuid.UUID) -> bool:
    """Some unread letter has no scan verdict yet."""
    cur = await conn.execute(
        f"select exists (select 1 from {_LETTERS} and v.case_id = %s"  # noqa: S608
        f"{_NOT_READ} and not exists (select 1 from app.document_scans s where s.document_id = d.id))",
        (case_id,),
    )
    row = await cur.fetchone()
    return bool(row and row[0])


async def _case_pack(conn: AsyncConnection, case_id: uuid.UUID) -> MergedPack:
    cur = await conn.execute("select jurisdiction, case_type, specialty from app.cases where id = %s", (case_id,))
    row = await cur.fetchone()
    assert row is not None
    return current().packs.combine(str(row[0]), str(row[1]), str(row[2]))


# --- extract_questions ----------------------------------------------------------------------------------

# The step that records a letter's issues pass as finished, followed by the letter's version number. The pass used to
# be recorded as `save_issues_<n>` even when it did not run (focused review off), so those records say nothing; the
# new name means only a pass that ran counts. Migration 0394 reads the same name (`app.setup_issues_awaited`).
ISSUES_STEP = "save_focus_issues_"


@registry.kind("extract_questions", interactive=True, changes_case=True)
async def extract_questions(ctx: JobContext) -> None:
    async with ctx.transaction() as conn:
        letters = await unread_letters(conn, ctx.case_id)
        # a letter read for questions whose issues were never asked (a job paused or failed on them, or the letter was
        # read while focused review was off for the case and it has been switched on since)
        if await on_for_case(conn, ctx.case_id):
            letters += await letters_awaiting_issues(conn, ctx.case_id)
    for version_id, version_no, prefix in letters:
        await _extract_one(ctx, version_id, version_no, prefix)
    async with ctx.transaction() as conn:
        waiting = await waiting_for_scan(conn, ctx.case_id)
    if waiting:
        # The scan has not answered for a letter: it is not read until it is clean. The queue puts this job back
        # after a back-off (F5), so it carries on once the scan has recorded its verdict; nothing loops here.
        raise ProcessingPaused("service_busy")


async def _extract_one(ctx: JobContext, version_id: uuid.UUID, version_no: int, prefix: str) -> None:
    services = current()
    kit, _ = services.ai()
    _, crypto = services.files()
    async with ctx.transaction() as conn:
        pack = await _case_pack(conn, ctx.case_id)
        who = await identity_for(conn, crypto, ctx.case_id)
    await ctx.progress(10, step="ocr")
    letter = await read_letter(ctx, pack, prefix, who)
    await ctx.progress(40, step="questions")
    task = ai_tasks.t06(pack)
    refused = {"questions": 0, "issues": 0}  # how many suggestions the checks refused, when the step ran

    async def save(conn: AsyncConnection) -> None:
        cur = await conn.execute(
            "select 1 from app.instruction_extractions where instruction_version_id = %s", (version_id,)
        )
        if await cur.fetchone() is not None:
            return
        # asked inside the step, so a job that resumes after a pause on the issues never asks (or pays) again
        out = await kit.run(
            conn,
            task,
            pack=pack,
            text=letter.prompt_text(),
            case_id=ctx.case_id,
            names=who.names,
            dates_of_birth=who.dates_of_birth,
        )
        questions, rejected_q = checked_items(letter, out["questions"])
        assumptions, rejected_a = checked_items(letter, out["assumptions"])
        refused["questions"] = len(rejected_q) + len(rejected_a)
        outside = set(pack.outside_expertise_question_types())
        outside_parts = pack.outside_expertise_parts() or None
        served = await _ever_served(conn, ctx.case_id)
        known_q = await _known(conn, "questions", ctx.case_id)
        known_a = await _known(conn, "assumptions", ctx.case_id)
        new_q = [(i, f) for i, f in questions if f.text not in known_q]
        new_a = [(i, f) for i, f in assumptions if f.text not in known_a]
        # the previous version that can carry questions (oral instructions are skipped)
        cur = await conn.execute(
            "select locked_at is not null from app.instruction_versions where case_id = %s and version_no < %s"
            " and kind <> 'oral' order by version_no desc limit 1",
            (ctx.case_id, version_no),
        )
        prev = await cur.fetchone()
        was_locked = bool(prev and prev[0])
        reopened = was_locked and bool(new_q or new_a) and not served
        if not served:
            for table in ("questions", "assumptions"):
                status = "'suggested'" if reopened else "status"
                await conn.execute(
                    f"update app.{table} set instruction_version_id = %s, status = {status}"  # noqa: S608
                    " where case_id = %s and instruction_version_id is distinct from %s",
                    (version_id, ctx.case_id, version_id),
                )
        number = await _next_number(conn, "questions", ctx.case_id)
        for item, found in sorted(new_q, key=lambda q: q[1].start):
            kind = str(item["kind"])
            await conn.execute(
                "insert into app.questions (case_id, instruction_version_id, source_instruction_version_id,"
                " number, text_verbatim, source_word_ids,"
                " para_ref, kind, outside_expertise, answer_parts, outside_expertise_source, short_title)"
                " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    ctx.case_id,
                    version_id,
                    version_id,
                    number,
                    found.text,
                    found.word_ids,
                    letter.para_ref(found.start),
                    kind,
                    kind in outside,
                    outside_parts if kind in outside else None,
                    "pack" if kind in outside else None,
                    short_title(found.text, own_label(found.text, item.get("short_title"))),
                ),
            )
            number += 1
        number = await _next_number(conn, "assumptions", ctx.case_id)
        for _, found in sorted(new_a, key=lambda a: a[1].start):
            await conn.execute(
                "insert into app.assumptions (case_id, instruction_version_id, source_instruction_version_id,"
                " number, text_verbatim, source_word_ids,"
                " para_ref) values (%s, %s, %s, %s, %s, %s, %s)",
                (ctx.case_id, version_id, version_id, number, found.text, found.word_ids, letter.para_ref(found.start)),
            )
            number += 1
        if was_locked and not new_q and not new_a and not served:
            await conn.execute("update app.instruction_versions set locked_at = now() where id = %s", (version_id,))
        await conn.execute(
            "insert into app.instruction_extractions (instruction_version_id, case_id, job_id, questions, assumptions,"
            " rejected, reopened, model_task, prompt_version) values (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                version_id,
                ctx.case_id,
                ctx.job_id,
                len(new_q),
                len(new_a),
                refused["questions"],
                reopened,
                task.task_id,
                task.prompt_version,
            ),
        )

    await ctx.step(f"save_questions_{version_no}", save)
    if refused["questions"]:
        logger.info("T-06 refused %d suggestions on case %s", refused["questions"], ctx.case_id)

    async def save_issues(conn: AsyncConnection) -> None:
        # the issues (T-06b, while focused review is on for the case) come after the questions are saved and in a step
        # of their own: a refusal means no issues, and a pause stops the job with the questions already kept
        try:
            answer = await kit.run(
                conn,
                ai_tasks.t06b(pack),
                pack=pack,
                text=letter.prompt_text(),
                case_id=ctx.case_id,
                names=who.names,
                dates_of_birth=who.dates_of_birth,
            )
        except (InvalidOutput, ModelRequestRefused):
            logger.info("T-06b gave no issues on case %s", ctx.case_id)  # the answer or its reason is never printed
        else:
            accepted, rejected = checked_items(letter, answer["issues"])
            refused["issues"] = len(rejected)
            await _save_issues(conn, ctx.case_id, [found for _, found in sorted(accepted, key=lambda a: a[1].start)])
        # questions the expert confirmed while it was off, or before the flag came on, give their issues now (after
        # the letter pass, so a question the letter pass found already is tied to that issue, not made twice)
        await focus.seed_issues_from_questions(conn, ctx.case_id, pack)

    # With focused review off the step is not run, so it is not recorded as finished: the letter stays among those
    # `letters_awaiting_issues` returns, and switching the case on later leads to its issues (decision 0039).
    async with ctx.transaction() as conn:
        focused = await on_for_case(conn, ctx.case_id)
    if focused:
        await ctx.step(f"{ISSUES_STEP}{version_no}", save_issues)
    if refused["issues"]:
        logger.info("T-06b refused %d suggestions on case %s", refused["issues"], ctx.case_id)


async def letters_awaiting_issues(conn: AsyncConnection, case_id: uuid.UUID) -> list[tuple[uuid.UUID, int, str]]:
    """Letters read for questions that no job has finished the issues step for: they are no longer unread, yet a
    job (this one after a pause, or a new one after a failure) must come back to them. A refused or invalid answer
    still finishes the step (no issues), so that letter is never asked again."""
    cur = await conn.execute(
        f"select v.id, v.version_no, d.storage_path from {_LETTERS} and v.case_id = %s"  # noqa: S608
        " and d.storage_path is not null and exists (select 1 from app.instruction_extractions e"
        " where e.instruction_version_id = v.id)"
        " and not exists (select 1 from app.job_steps s"
        " where s.case_id = v.case_id and s.step = %s || v.version_no)"
        " order by v.version_no",
        (case_id, ISSUES_STEP),
    )
    return [(r[0], int(r[1]), str(r[2])) for r in await cur.fetchall()]


async def _save_issues(conn: AsyncConnection, case_id: uuid.UUID, issues: list[Found]) -> None:
    """Insert the issues not on the case yet as suggested. Their pack words are added when the expert confirms
    the issue or its wording (routes_focus), not here."""
    await focus.lock_numbering(conn, case_id)
    number = await _next_number(conn, "focus_issues", case_id)
    # a question the expert already confirmed has given its issue (or one that stands for it): the same words from
    # the letter pass are not a second issue, whichever came first
    cur = await conn.execute(
        "select text_verbatim, confirmed_text, source_word_ids from app.questions"
        " where case_id = %s and seeded_issue_id is not null",
        (case_id,),
    )
    asked = await cur.fetchall()
    for found in issues:
        if await focus.issue_standing_for(conn, case_id, (found.text,), found.word_ids):
            continue
        if any(
            focus.stands_for((found.text,), found.word_ids, (text, confirmed), ids or [])
            for text, confirmed, ids in asked
        ):
            continue
        await conn.execute(
            "insert into app.focus_issues (case_id, number, text_verbatim, source_word_ids, origin, status)"
            " values (%s, %s, %s, %s, 'letter', 'suggested')",
            (case_id, number, found.text, found.word_ids),
        )
        number += 1


async def _ever_served(conn: AsyncConnection, case_id: uuid.UUID) -> bool:
    cur = await conn.execute("select app.case_ever_served(%s)", (case_id,))
    row = await cur.fetchone()
    return bool(row and row[0])


async def _known(conn: AsyncConnection, table: str, case_id: uuid.UUID) -> set[str]:
    cur = await conn.execute(f"select text_verbatim from app.{table} where case_id = %s", (case_id,))  # noqa: S608
    return {str(r[0]) for r in await cur.fetchall()}


async def _next_number(conn: AsyncConnection, table: str, case_id: uuid.UUID) -> int:
    cur = await conn.execute(f"select coalesce(max(number), 0) + 1 from app.{table} where case_id = %s", (case_id,))  # noqa: S608
    row = await cur.fetchone()
    return int(row[0]) if row else 1


# --- prefill_case (T-04) -------------------------------------------------------------------------------


_PLACEHOLDER = re.compile(r"\[[A-Z][A-Z0-9_]*_\d+\]")
_NAME_FIELDS = ("instructing_party_name", "instructing_party_firm", "other_side_name", "subject_name")


def _labels(pack: MergedPack, field: str) -> dict[str, list[str]]:
    """Each key the pack offers for `field`, with the pack's words for it (rule 11)."""
    if field == "instructing_party_type":
        return {p["key"]: [p["label"]] for p in pack.instructing_party_types()}
    if field == "party_role":
        return {p["key"]: [p["label"]] for p in pack.party_roles()}
    if field == "court_track":
        words = pack.vocabulary.get("court_tracks")
        words = words if isinstance(words, dict) else {}
        return {
            str(k): [str(words.get(k) or str(k).replace("_", " "))]
            for k in pack.prompt_context("T-04").get("court_tracks", [])
        }
    return {}


def _same_word(cited: str, label: str) -> bool:
    """The pack's word, or that word with a short ending (a plural on a letterhead)."""
    return cited == label or (cited.startswith(label) and len(cited) - len(label) <= 2)


def _names_key(cited: list[str], label: list[str]) -> bool:
    size = len(label)
    return bool(label) and any(
        all(_same_word(c, w) for c, w in zip(cited[i : i + size], label, strict=True))
        for i in range(len(cited) - size + 1)
    )


def check_suggestion(letter: Letter, pack: MergedPack, item: Mapping[str, Any]) -> tuple[list[str], str] | None:
    """The cited word ids and the value to store when a suggestion passes, else None.

    Rule 2: a name is stored as the letter's own words (the cited run), never the model's value, and a
    run the identifier strip replaced (a placeholder) is refused. A key must be one of the pack's keys and
    the cited words must carry the pack's word for that key (rule 11). A due date must be written out.
    """
    field, value, word_ids = str(item["field"]), str(item["value"]), [str(w) for w in item["word_ids"]]
    if field in _NAME_FIELDS:
        if _PLACEHOLDER.search(value):
            return None
        found = letter.verify(value, word_ids)
        if not isinstance(found, Found):
            return None
        if any(letter.masked[w] != letter.words[letter.index[w]].text for w in found.word_ids):
            return None
        return found.word_ids, found.text
    if any(w not in letter.index for w in word_ids):
        return None
    positions = sorted({letter.index[w] for w in word_ids})
    if positions[-1] - positions[0] != len(positions) - 1:
        return None
    cited = " ".join(letter.words[i].text for i in range(positions[0], positions[-1] + 1))
    if field == "due_date":
        m = _ISO.match(value)
        if m is None:
            return None
        try:
            day = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
        written = list(pii.known_dates(cited, [day], pack.date_order, pack.language))
        return (word_ids, value) if written else None
    labels = _labels(pack, field).get(value)
    if labels is None:
        return None
    cited_atoms = provenance.atoms(cited)
    if not any(_names_key(cited_atoms, provenance.atoms(label)) for label in labels):
        return None
    return word_ids, value


def date_of_birth_suggestion(letter: Letter, pack: MergedPack) -> tuple[list[str], str] | None:
    """The one date of birth the identifier strip finds in the letter, with the words it is written in.

    The model never sees it (rule 7). Two different dates give nothing: the letter may name other people.
    """
    plain = " ".join(w.text for w in letter.words)
    found: dict[date, list[str]] = {}
    for span in pii.spans(plain, pack=pack):
        if span.kind != "DATE_OF_BIRTH":
            continue
        born = read_date_of_birth(plain[span.start : span.end], pack)
        if born is None:
            continue
        cited, start = [], 0
        for word in letter.words:
            end = start + len(word.text)
            if start < span.end and end > span.start:
                cited.append(word.id)
            start = end + 1
        found.setdefault(born, cited)
    if len(found) != 1:
        return None
    [(born, cited)] = found.items()
    return cited, born.isoformat()


@registry.kind("prefill_case", interactive=True, changes_case=False)
async def prefill_case(ctx: JobContext) -> None:
    services = current()
    kit, _ = services.ai()
    _, crypto = services.files()
    async with ctx.transaction() as conn:
        latest = await _latest_letter(conn, ctx.case_id)
        if latest is None:
            return
        version_id, _, prefix = latest
        verdict = await scan_verdict(conn, prefix)
        pack = await _case_pack(conn, ctx.case_id)
        who = await identity_for(conn, crypto, ctx.case_id)
    if verdict is False:
        return  # flagged by the scan: never read; the questions screen tells the expert it was blocked
    await ctx.progress(10, step="ocr")
    letter = await read_letter(ctx, pack, prefix, who)
    await ctx.progress(50, step="prefill")
    task = ai_tasks.t04(pack)
    async with ctx.transaction() as conn:
        out = await kit.run(
            conn,
            task,
            pack=pack,
            text=letter.prompt_text(),
            case_id=ctx.case_id,
            names=who.names,
            dates_of_birth=who.dates_of_birth,
        )
    kept: list[tuple[Mapping[str, Any], list[str], str]] = []
    for item in out["suggestions"]:
        checked = check_suggestion(letter, pack, item)
        if checked is not None:
            kept.append((item, *checked))
    rejected = len(out["suggestions"]) - len(kept)
    born = None if who.dates_of_birth else date_of_birth_suggestion(letter, pack)
    if born is not None:
        kept.append(({"field": "subject_date_of_birth"}, *born))

    async def save(conn: AsyncConnection) -> None:
        for item, cited, value in kept:
            sealed = await crypto.encrypt(conn, ctx.case_id, value.encode(), purpose=PREFILL_VALUE)
            await conn.execute(
                "insert into app.prefill_suggestions (case_id, instruction_version_id, field, value, word_ids,"
                " model_task, prompt_version) values (%s, %s, %s, %s, %s, %s, %s) on conflict do nothing",
                (ctx.case_id, version_id, item["field"], sealed, cited, task.task_id, task.prompt_version),
            )
        await conn.execute(
            "insert into app.prefill_runs (case_id, job_id, kept, rejected) values (%s, %s, %s, %s)",
            (ctx.case_id, ctx.job_id, len(kept), rejected),
        )

    await ctx.step("save_prefill", save)
    if rejected:
        logger.info("T-04 refused %d suggestions on case %s", rejected, ctx.case_id)
