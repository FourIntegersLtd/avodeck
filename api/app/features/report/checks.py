"""Slice F's final check (screen 17): the core checks plus the case's pack checks, run on the latest draft.

Each check gives an outcome (`passed`, `failed`, or `not_run` when Avodeck cannot check it yet) and, when it
fails, "Fix it" targets: the screen (its board key) and the item to open there (a question, page number,
finding, section or setting). Results carry check keys, codes and ids only, never report or record words
(rule 6). Pack checks come from `final_checks.yaml` in the case's packs (rule 11); a pack check this code
does not know fails as `unknown_check` so a new pack rule never passes silently.
"""

from __future__ import annotations

import collections
import dataclasses
import hashlib
import json
import re
import uuid
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Literal

from psycopg import AsyncConnection

from app.core.ai.kit import AiKit, InvalidOutput
from app.core.contracts import ai_calls, focus, opinions, profile, questions
from app.core.contracts.case_identity import identity_for
from app.core.contracts.citations import Citation, CitationProblem, citation_problems, differs, markers, quote_within
from app.core.contracts.clips import ClipUnavailable, clip_image
from app.core.contracts.facts import Fact, citable_facts
from app.core.contracts.findings import undecided_finding_ids
from app.core.contracts.reading import PageReadLog, served_page_ids
from app.core.contracts.record_entries import entries_for_case
from app.core.contracts.review_obligations import PIPELINE_RUN_KINDS, ledger_state, open_obligations
from app.core.contracts.step_meters import answered_count
from app.core.contracts.wording_lock import hold_for_a_check
from app.core.crypto import CaseCrypto
from app.core.errors import ProcessingPaused
from app.core.packs import MergedPack
from app.core.storage import CaseFileStorage
from app.features.report import ai_tasks, docx_out, method_help, pdf_out
from app.features.report import manifest as manifests
from app.features.report.assemble import (
    DECLARATIONS,
    METHODOLOGY,
    OPINION,
    PARAGRAPH_PURPOSE,
    QUOTE_PURPOSE,
    REVIEW_SCOPE,
    VALUE_PURPOSE,
    OpenedPages,
    ai_tasks_used,
    builder_version,
    front_matter_sha,
    opened_page_ids,
    own_words,
    pack_file,
    review_scope,
    review_scope_active,
    section_keys,
    section_texts,
    writable_keys,
    writing_sha,
)
from app.features.report.provenance import Completeness, PageState, completeness, page_states
from app.features.report.scope_facts import current_spot_check, pile_in_sight, unsorted_entries
from app.features.report.words import months, word

# The code that lays the files out, so that after a release that changes it a draft is out of date: "Check my report"
# builds it again, and it cannot be signed before that.
LAYOUT = hashlib.sha256(b"".join(Path(str(m.__file__)).read_bytes() for m in (docx_out, pdf_out))).hexdigest()

CORE = (
    "report_built",
    "draft_current",
    "questions_locked",
    "citations_resolve",
    "facts_unchanged_since_cited",
    "quotes_verbatim",
    "all_pages_read",
    "findings_decided",
    "dates_cited",
    "no_provisional_opinions",
    "sections_written",
    "lint_dismissals_explained",
    "conflicts_declared",
    "expert_details_complete",
    "signature_ready",
    "declaration_acknowledged",
    "age_consistent",
)
FOCUSED = ("review_scope_stated", "spot_check_done")  # in `all_pages_read`'s place
WORDS = "words_confirmed"  # before them, only while words we unticked wait for the expert to confirm again
OBLIGATIONS = "obligations_read"  # after them, for every case: what the named expert still has to read
CLIPS = ("clips_resolve", "clips_read")  # only for a report that placed clips
MAX_FIXES = 50

_NUMERIC = re.compile(r"\b(\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[/.-]\d{1,2}[/.-](\d{4}|\d{2}))\b")


def mentions_date(text: str, language: str) -> bool:
    """Whether the words contain a written date (numbers with a year, or a month name with a day or year)."""
    plain = re.sub(r"\[\[cite:\d+\]\]", " ", text)
    if _NUMERIC.search(plain):
        return True
    names = "|".join(sorted(map(re.escape, months(language)), key=len, reverse=True))
    day = r"\d{1,2}(?:st|nd|rd|th)?"
    patterns = (
        rf"\b{day}\s+(?:{names})\.?(?:\s+\d{{2,4}})?\b",
        rf"\b(?:{names})\.?\s+{day},?\s+\d{{4}}\b",
        rf"\b(?:{names})\.?\s+\d{{4}}\b",
    )
    return any(re.search(p, plain, re.IGNORECASE) for p in patterns)


def declaration_version(pack: MergedPack) -> str:
    """A fingerprint of the pack's declaration wording; a correction changes it (F34)."""
    joined = "\n".join(f"{d['key']}@{d.get('version', '')}\n{d['text']}" for d in pack.declarations())
    return hashlib.sha256(joined.encode()).hexdigest()[:32]


def declaration_paragraphs(pack: MergedPack) -> list[str]:
    """The pack's declarations split into paragraphs as the report lays them out."""
    return [" ".join(c.split()) for d in pack.declarations() for c in re.split(r"\n\s*\n", d["text"]) if c.strip()]


def fix(screen: str, item: object, sentence: int | None = None) -> dict[str, Any]:
    return {"screen": screen, "item": str(item)} | ({} if sentence is None else {"sentence": sentence})


_CLIP_LINE = re.compile(r"^[ \t]*\[\[clip:\d+\]\][ \t]*$", re.M)


@dataclass
class Result:
    key: str
    source: str
    outcome: str = "passed"
    fixes: list[dict[str, str]] = field(default_factory=list)
    text: str | None = None
    code: str | None = None
    explain: str | None = None
    checked: int | None = None
    total: int | None = None
    unit: str | None = None

    def counted(self, checked: int, unit: str, total: int | None = None) -> Result:
        self.checked, self.unit, self.total = checked, unit, total
        return self

    def failing(self, fixes: Sequence[dict[str, str]]) -> Result:
        unique = list({(f["screen"], f["item"]): f for f in fixes}.values())
        if unique:
            self.outcome, self.fixes = "failed", unique
        return self

    def warning(self, fixes: Sequence[dict[str, str]]) -> Result:
        """Something to look at that never blocks signing: outcome `warning`, with the places to look."""
        unique = list({(f["screen"], f["item"]): f for f in fixes}.values())
        if unique:
            self.outcome, self.fixes = "warning", unique
        return self

    def out(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "key": self.key,
            "source": self.source,
            "outcome": self.outcome,
            "count": len(self.fixes),
            "fix": self.fixes[0] if self.fixes else None,
            "fixes": self.fixes[:MAX_FIXES],
        }
        if self.text is not None:
            data["text"] = self.text
        if self.code is not None:
            data["code"] = self.code
        if self.explain is not None:
            data["explain"] = self.explain
        if self.unit is not None:
            data.update(checked=self.checked, total=self.total, unit=self.unit)
        return data


@dataclass
class Paragraph:
    id: uuid.UUID
    para_no: int
    section: str
    question_id: uuid.UUID | None
    text: str


@dataclass
class DraftCitation:
    paragraph: Paragraph
    fact_id: uuid.UUID
    fact_version: int
    page_id: uuid.UUID
    value: str
    quote: str


@dataclass(kw_only=True)
class Reading:
    """What the checks of what the expert has read need, and all they may use: nothing here opens the report's words
    or the facts it may cite, so whether an old answer still stands can be asked without them."""

    conn: AsyncConnection
    case_id: uuid.UUID
    pack: MergedPack
    reads: PageReadLog | None
    named_expert: uuid.UUID
    scope_text: list[str]  # the built "What I reviewed" appendix, paragraph by paragraph; empty when it has none
    states: dict[uuid.UUID, PageState]
    completeness: Completeness
    focused: bool = (
        False  # the review-scope checks replace `all_pages_read` (focused review on for the case, confirmed focus)
    )
    unticked: int = 0  # words we unticked for the expert, waiting for them to confirm the issues again
    opened_pages: OpenedPages = served_page_ids
    eyed: set[uuid.UUID] = field(default_factory=set)  # failed pages the named expert checked by eye (ADR 0050)


@dataclass(kw_only=True)
class Inputs(Reading):
    crypto: CaseCrypto
    version_id: uuid.UUID
    page_count: int | None
    paragraphs: list[Paragraph]
    citations: list[DraftCitation]
    citable: dict[uuid.UUID, Fact]
    problems: list[CitationProblem]
    opinions: list[opinions.OpinionText]
    questions: list[questions.Question]
    sections: dict[str, str]
    section_refs: dict[str, list[Citation]]
    addressed: list[str]
    acknowledged: str | None
    court_track: str | None
    clips: dict[str, Any] = field(default_factory=dict)  # what the draft printed of clips (`report_builds.clips`)
    storage: CaseFileStorage | None = None  # to open the pictures again (`clips_resolve`)

    def has_clips(self) -> bool:
        return bool(self.clips.get("figures") or self.clips.get("unresolved"))

    def where(self, paragraph: Paragraph) -> dict[str, str]:
        if paragraph.question_id is not None:
            return fix("S15", paragraph.question_id)
        return fix("S16", paragraph.section)

    def page_fix(self, page_id: uuid.UUID) -> list[dict[str, str]]:
        """Names a cited page the report may not stand on (set aside, or unreadable with no typing): PV-14."""
        state = self.states.get(page_id)
        return [fix(*state.fix())] if state is not None and not state.usable else []

    def section_problems(self) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
        """The expert's own sections' citations that do not stand now: (cannot be cited, no longer the words
        cited), each as a place to fix (S16, the section) and the page when it is one the report may not use."""
        cannot: list[dict[str, str]] = []
        changed: list[dict[str, str]] = []
        for key, refs in self.section_refs.items():
            if key not in self.sections:
                continue
            for c in refs:
                fact = self.citable.get(c.fact_id)
                if fact is None or c.page_id in self.states and not self.states[c.page_id].usable:
                    cannot += [fix("S16", key), *self.page_fix(c.page_id)]
                elif differs(c, fact):
                    changed.append(fix("S16", key))
        return cannot, changed


async def gather(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    pack: MergedPack,
    crypto: CaseCrypto,
    reads: PageReadLog | None,
    version_id: uuid.UUID,
    storage: CaseFileStorage | None = None,
) -> Inputs:
    cur = await conn.execute(
        "select b.page_count, b.clips from app.report_versions v"
        " left join app.report_builds b on b.report_version_id = v.id where v.id = %s",
        (version_id,),
    )
    row = await cur.fetchone()
    assert row is not None
    page_count, built_clips = row
    cur = await conn.execute(
        "select id, para_no, section, question_id, text from app.report_paragraphs"
        " where report_version_id = %s order by para_no",
        (version_id,),
    )
    paragraphs = [
        Paragraph(
            pid, no, section, qid, (await crypto.decrypt(conn, case_id, bytes(t), purpose=PARAGRAPH_PURPOSE)).decode()
        )
        for pid, no, section, qid, t in await cur.fetchall()
    ]
    by_id = {p.id: p for p in paragraphs}
    cur = await conn.execute(
        "select paragraph_id, fact_id, fact_version, page_id, value_snapshot, quote_verbatim from app.citations"
        " where report_version_id = %s order by cite_no",
        (version_id,),
    )
    citations = [
        DraftCitation(
            by_id[pid],
            fid,
            version,
            page,
            (await crypto.decrypt(conn, case_id, bytes(value), purpose=VALUE_PURPOSE)).decode(),
            (await crypto.decrypt(conn, case_id, bytes(quote), purpose=QUOTE_PURPOSE)).decode(),
        )
        for pid, fid, version, page, value, quote in await cur.fetchall()
    ]
    cur = await conn.execute(
        "select c.court_track, c.named_expert_id, s.addressed_contents, s.acknowledged_declaration_version"
        " from app.cases c left join app.report_settings s on s.case_id = c.id where c.id = %s",
        (case_id,),
    )
    case_row = await cur.fetchone()
    assert case_row is not None
    track, expert, addressed, acknowledged = case_row
    texts = await section_texts(conn, case_id, crypto)
    states = await page_states(conn, case_id)
    focused = await review_scope_active(conn, case_id) is not None
    return Inputs(
        conn=conn,
        case_id=case_id,
        pack=pack,
        crypto=crypto,
        reads=reads,
        version_id=version_id,
        page_count=page_count,
        paragraphs=paragraphs,
        scope_text=[p.text for p in paragraphs if p.section == REVIEW_SCOPE],
        citations=citations,
        citable={f.id: f for f in await citable_facts(conn, case_id, reads, crypto)},
        problems=await citation_problems(conn, case_id, reads, crypto),
        opinions=await opinions.latest_opinions(conn, case_id, crypto),
        questions=await questions.confirmed_questions(conn, case_id),
        sections={k: body for k, (body, _) in texts.items()},
        section_refs={k: refs for k, (_, refs) in texts.items()},
        states=states,
        completeness=await completeness(conn, case_id, states),
        eyed=await manifests.checked_by_eye(conn, case_id),
        addressed=list(addressed or []),
        acknowledged=acknowledged,
        court_track=track,
        named_expert=expert,
        focused=focused,
        unticked=await words_waiting(conn, case_id) if focused else 0,
        clips=dict(built_clips or {}),
        storage=storage,
    )


async def words_waiting(conn: AsyncConnection, case_id: uuid.UUID) -> int:
    """The words we unticked for the expert, those of an issue they have taken out since included: until they confirm
    again, the version in force still names that issue and its words, and so does the report."""
    return await focus.unticked_for_you_count(conn, case_id, include_removed_issues=True)


async def gather_reading(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    pack: MergedPack,
    crypto: CaseCrypto,
    reads: PageReadLog | None,
    version_id: uuid.UUID,
) -> Reading:
    """The part of `gather` the reading checks use, for a request of the named expert's."""
    cur = await conn.execute(
        "select text from app.report_paragraphs where report_version_id = %s and section = %s order by para_no",
        (version_id, REVIEW_SCOPE),
    )
    scope_text = [
        (await crypto.decrypt(conn, case_id, bytes(text), purpose=PARAGRAPH_PURPOSE)).decode()
        for (text,) in await cur.fetchall()
    ]
    cur = await conn.execute("select named_expert_id from app.cases where id = %s", (case_id,))
    case_row = await cur.fetchone()
    assert case_row is not None
    states = await page_states(conn, case_id)
    focused = await review_scope_active(conn, case_id) is not None
    return Reading(
        conn=conn,
        case_id=case_id,
        pack=pack,
        reads=reads,
        named_expert=case_row[0],
        scope_text=scope_text,
        states=states,
        completeness=await completeness(conn, case_id, states),
        focused=focused,
        unticked=await words_waiting(conn, case_id) if focused else 0,
        opened_pages=opened_page_ids,
        eyed=await manifests.checked_by_eye(conn, case_id),
    )


async def scope_problems(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    pack: MergedPack,
    crypto: CaseCrypto,
    reads: PageReadLog | None,
    version_id: uuid.UUID,
) -> bool:
    """Whether the reading checks of the final check would fail now: for a focused review `words_confirmed` (while
    words we unticked wait to be confirmed), `review_scope_stated` (the built appendix still says what the read log
    and the confirmed focus say) and `spot_check_done`, otherwise `all_pages_read`; then `obligations_read`. Signing
    re-runs them so an appendix is never sealed that is no longer true."""
    i = await gather_reading(conn, case_id, pack, crypto, reads, version_id)
    keys = reading_keys(i.focused, i.unticked)
    return any([(await READING_CHECKS[key](i, Result(key, "core"))).outcome == "failed" for key in keys])


def _said(result: Mapping[str, Any]) -> tuple[Any, ...]:
    """What a check tells the expert, where its "Fix it" goes included, as a stored run and a fresh result both hold
    it."""
    places = tuple((f["screen"], f["item"]) for f in result.get("fixes") or ())
    return (*(result.get(k) for k in ("key", "outcome", "count", "code", "checked", "total")), places)


async def _scope_differs(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    pack: MergedPack,
    reads: PageReadLog | None,
    opened_pages: OpenedPages,
    built: list[str],
    manifest: manifests.Manifest | None = None,
) -> bool:
    """Whether the built "What I reviewed" appendix says something other than it would say now."""
    now = await review_scope(conn, case_id, reads, pack, opened_pages, manifest)
    return built != [p.text for p in now or []]


async def statement_moved_on(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    pack: MergedPack,
    crypto: CaseCrypto,
    reads: PageReadLog | None,
    version_id: uuid.UUID,
    manifest: manifests.Manifest,
) -> bool:
    """Whether the draft's "What I reviewed" appendix says something other than the page manifest says now. Asked
    only of a progressive case, every one of them: `review_scope_stated` is for focused review only."""
    cur = await conn.execute(
        "select text from app.report_paragraphs where report_version_id = %s and section = %s order by para_no",
        (version_id, REVIEW_SCOPE),
    )
    built = [
        (await crypto.decrypt(conn, case_id, bytes(text), purpose=PARAGRAPH_PURPOSE)).decode()
        for (text,) in await cur.fetchall()
    ]
    return await _scope_differs(conn, case_id, pack, reads, opened_page_ids, built, manifest)


async def reading_moved_on(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    pack: MergedPack,
    crypto: CaseCrypto,
    reads: PageReadLog | None,
    version_id: uuid.UUID,
    results: Sequence[Mapping[str, Any]],
    *,
    own_reads: bool,
) -> bool:
    """Whether a stored run's reading checks are no longer the answer: it asked for every page and the case is now a
    focused review with confirmed issues (or the other way round), or a page was read, a word added or a spot check
    marked since. The gate itself does not change here (decision 0048); an old answer is only not shown as today's.
    `own_reads=False` compares which checks apply and nothing else, for someone who is not the named expert: the read
    log is the expert's."""
    focused = await review_scope_active(conn, case_id) is not None
    keys = reading_keys(focused, await words_waiting(conn, case_id) if focused else 0)
    # every other core row is the same for every case, so what is left is the reading checks, retired ones included
    others = {*CORE, *CLIPS} - {"all_pages_read"}
    stored = [r for r in results if r["source"] == "core" and r["key"] not in others]
    if {r["key"] for r in stored} != set(keys):
        return True
    if not own_reads:
        return False
    i = await gather_reading(conn, case_id, pack, crypto, reads, version_id)
    now = [(await READING_CHECKS[key](i, Result(key, "core"))).out() for key in keys]
    return {_said(r) for r in now} != {_said(r) for r in stored}


async def standing_problems(
    conn: AsyncConnection, case_id: uuid.UUID, crypto: CaseCrypto, reads: PageReadLog | None
) -> bool:
    """Whether any citation, in an opinion or in the expert's own sections, is to a page the report may not stand on
    or (in a section) no longer matches its fact: what signing re-checks, as the final check does (PV-14)."""
    states = await page_states(conn, case_id)

    def unusable(page_id: uuid.UUID) -> bool:
        return page_id in states and not states[page_id].usable

    for o in await opinions.latest_opinions(conn, case_id, crypto):
        if any(unusable(c.page_id) for c in o.citations):
            return True
    citable = {f.id: f for f in await citable_facts(conn, case_id, reads, crypto)}
    for _, refs in (await section_texts(conn, case_id, crypto)).values():
        for c in refs:
            fact = citable.get(c.fact_id)
            if fact is None or unusable(c.page_id) or differs(c, fact):
                return True
    return False


# core checks -------------------------------------------------------------------------------------------------


async def _report_built(i: Inputs, r: Result) -> Result:
    return r.failing([] if i.paragraphs and i.page_count is not None else [fix("S16", "build")])


async def _to_decide(conn: AsyncConnection, case_id: uuid.UUID) -> list[dict[str, Any]]:
    return [fix("S13", finding_id) for finding_id in await undecided_finding_ids(conn, case_id)]


async def findings_moved_on(conn: AsyncConnection, case_id: uuid.UUID, results: Sequence[Mapping[str, Any]]) -> bool:
    """Whether a stored run's `findings_decided` is no longer the answer: one was made, decided or closed since."""
    now = Result("findings_decided", "core").failing(await _to_decide(conn, case_id)).out()
    stored = [r for r in results if r["source"] == "core" and r["key"] == "findings_decided"]
    return [_said(r) for r in stored] != [_said(now)]


async def wording_help_unsaid(
    conn: AsyncConnection, case_id: uuid.UUID, language: str, crypto: CaseCrypto, version_id: uuid.UUID
) -> bool:
    """Whether the draft says less of the help with its wording than the panel lists (`method_help.says_less`). The
    help can be used after the draft was built, with no word changed."""
    listed = {t.task_id for t in await ai_tasks_used(conn, case_id)}
    if not listed & method_help.WORDING_TASKS:  # nothing to open for
        return False
    cur = await conn.execute(
        "select text from app.report_paragraphs where report_version_id = %s and section = %s",
        (version_id, METHODOLOGY),
    )
    rows = await cur.fetchall()
    if not rows:  # a pack with no such section says nothing either way
        return False
    printed = [(await crypto.decrypt(conn, case_id, bytes(r[0]), purpose=PARAGRAPH_PURPOSE)).decode() for r in rows]
    return method_help.says_less(printed, listed, language)


def draft_marker(pack: MergedPack) -> str:
    """The whole marker a draft is stored with and signing compares: the builder's (wording, pack, `BUILD_FORMAT`)
    and the code that lays the files out."""
    return f"{builder_version(pack)}-{LAYOUT}"


async def draft_out_of_date(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    pack: MergedPack,
    crypto: CaseCrypto,
    version_id: uuid.UUID,
    *,
    details: bool = True,
) -> Literal["writing", "details", "builder"] | None:
    """What has moved on since this draft was built.

    `writing`: the opinions or report sections are not the ones it was built from (R4-02; R6-04: both times are
    transaction starts, so a save in flight as the build starts is only seen by its words), or were saved after it.
    `details`: the case or profile details printed in it (the expert's name among them) have changed.
    `builder`: the wording or layout Avodeck builds with has changed (FR-08); a draft with no marker is older.
    `details=False` leaves the second out, for a reader who cannot read the added declaration wording."""
    cur = await conn.execute(
        "select v.created_at, b.front_matter_sha, b.writing_sha, b.builder_version, greatest("
        " (select max(updated_at) from app.opinions where case_id = v.case_id),"
        " (select max(updated_at) from app.report_section_texts where case_id = v.case_id))"
        " from app.report_versions v left join app.report_builds b on b.report_version_id = v.id where v.id = %s",
        (version_id,),
    )
    row = await cur.fetchone()
    assert row is not None
    built_at, printed_sha, written_sha, built_with, written_at = row
    if written_at is not None and written_at > built_at:
        return "writing"
    if written_sha is not None and written_sha != await writing_sha(conn, case_id, crypto):
        return "writing"
    if details and printed_sha is not None and printed_sha != await front_matter_sha(conn, case_id, pack, crypto):
        return "details"
    if built_with != draft_marker(pack):
        return "builder"
    return None


async def _draft_current(i: Inputs, r: Result) -> Result:
    stale = await draft_out_of_date(i.conn, i.case_id, i.pack, i.crypto, i.version_id)
    if stale == "builder":
        r.code = "older_wording"
    return r.failing([fix("S16", "build")] if stale else [])


async def _questions_locked(i: Inputs, r: Result) -> Result:
    return r.failing([] if await questions.questions_locked(i.conn, i.case_id) else [fix("S06", "questions")])


async def _citations_resolve(i: Inputs, r: Result) -> Result:
    fixes = [fix("S15", p.question_id) for p in i.problems if p.kind in ("not_citable", "missing")]
    fixes += [i.where(c.paragraph) for c in i.citations if c.fact_id not in i.citable]
    for c in i.citations:  # a page set aside since the build (PV-14)
        if i.page_fix(c.page_id):
            fixes += [i.where(c.paragraph), *i.page_fix(c.page_id)]
    for o in i.opinions:
        for cited in o.citations:
            if i.page_fix(cited.page_id):
                fixes += [fix("S15", o.question_id), *i.page_fix(cited.page_id)]
    fixes += i.section_problems()[0]
    return r.counted(len({c.fact_id for c in i.citations}), "fact").failing(fixes)


async def _facts_unchanged(i: Inputs, r: Result) -> Result:
    fixes = [fix("S15", p.question_id) for p in i.problems if p.kind == "changed_since_cited"]
    for c in i.citations:
        fact = i.citable.get(c.fact_id)
        if fact is not None and (
            fact.version != c.fact_version or fact.page_id != c.page_id or not quote_within(c.quote, fact.value)
        ):
            fixes.append(i.where(c.paragraph))
    fixes += i.section_problems()[1]
    return r.counted(max(0, len(i.citations) - len(fixes)), "fact", len(i.citations)).failing(fixes)


async def _quotes_verbatim(i: Inputs, r: Result) -> Result:
    return r.counted(len(i.citations), "quote").failing(
        [i.where(c.paragraph) for c in i.citations if not quote_within(c.quote, c.value)]
    )


def _untyped(i: Reading) -> list[int]:
    """The pages still to type in: a failed page the named expert checked by eye is not one (ADR 0050)."""
    stood_in = {i.states[pid].no for pid in i.eyed if pid in i.states}
    return [no for no in i.completeness.untyped if no not in stood_in]


async def _all_pages_read(i: Reading, r: Result) -> Result:
    """Every page still in the records is read by the named expert, can be read (or the expert typed it in) and the
    records are fully processed (PV-15). A page set aside as a copy, quarantined or replaced is not one to read."""
    pages = {pid: s for pid, s in i.states.items() if not s.set_aside}
    read = await i.reads.read_page_ids(i.conn, i.case_id, i.named_expert) if i.reads is not None else set()
    unread = [fix("S09", s.no) for pid, s in pages.items() if pid not in read | i.eyed]
    fixes = unread + [fix("S10", no) for no in _untyped(i)]
    if i.completeness.processing_open:
        fixes.append(fix("S07", "processing"))
    stale = bool(i.scope_text)
    if stale and await manifests.progressive(i.conn, i.case_id):  # every report has one then: is it still so?
        stale = await _scope_differs(i.conn, i.case_id, i.pack, i.reads, i.opened_pages, i.scope_text)
    if stale:
        # Focused review (or the confirmed focus) went away after this build: its "What I reviewed" appendix is stale
        # and is sealed in the files, so the report is built again without it.
        fixes.append(fix("S16", "build"))
    return r.counted(len(pages) - len(unread), "page", len(pages)).failing(fixes)


async def _obligations_read(i: Reading, r: Result) -> Result:
    """No page is still to be read by the named expert (ninth review 4.3): one place for each page with an open
    obligation, by number only (seventh review C.3). With focused review on, until the case is reconciled the list may
    not be complete, an empty one included, so it fails: `still_checking` while a job that will finish it is queued or
    running, otherwise `checking_stopped`, with the place to put it right.

    A focused review never passes on a sort that has not finished: with no must-read period set by the expert, or
    no search on record (decision 0048), the core is not known; while a sort runs or after it failed, neither is
    what it may add. An entry the sort never reached (made after it) has been looked at by nothing, so its page is
    to be read too."""
    unsorted_pages: list[int] = []
    if i.focused:
        settings = await focus.version_settings(i.conn, i.case_id)
        if settings is None or settings.period is None or settings.period.source != "expert":
            return _sort_again(r)
        sort = await focus.scoring_status(i.conn, i.case_id)
        if sort == "scoring":
            r.code = "sorting"
            return r.failing([fix("S07", "processing")])
        if sort == "failed" or not await focus.route_runs(i.conn, i.case_id):
            return _sort_again(r)
    # With focused review off `all_pages_read` decides, so no reconciled ledger is asked for: a case read before
    # entries existed is never reconciled. What is recorded as owed still counts. A check that began as a focused one
    # never asks for every page, so it needs the ledger even if focused review went off since.
    basis = await focus.core_basis(i.conn, i.case_id)
    if (i.focused or basis != "off") and not await ledger_state(i.conn, i.case_id):
        return await _not_reconciled(i, r, basis)
    if i.focused:
        unsorted = await unsorted_entries(i.conn, i.case_id)
        read = await i.reads.read_page_ids(i.conn, i.case_id, i.named_expert) if i.reads is not None else set()
        unsorted_pages = [
            e.page_no
            for e in await entries_for_case(i.conn, i.case_id)
            if e.id in unsorted and e.page_id not in read | i.eyed
            if (page := i.states.get(e.page_id)) is not None and not page.set_aside
        ]
    owed = [o.page_no for o in await open_obligations(i.conn, i.case_id)]
    return r.failing([fix("S09", no) for no in sorted({*owed, *unsorted_pages})])


def _clip_place(item: dict[str, Any]) -> dict[str, str]:
    """Where a clip's figure sits: the question's workspace for an opinion, otherwise the section on screen 16."""
    return fix("S15", item["question_id"]) if item.get("question_id") else fix("S16", item["section"])


async def _clips_resolve(i: Inputs, r: Result) -> Result:
    """Every clip marker the draft printed names a clip whose picture can still be opened and is the one printed
    (decision 0040). A marker that printed `[?]`, or a picture that is gone or changed, blocks signing; the result
    holds the place to fix, never a clip id."""
    unresolved = i.clips.get("unresolved", [])
    fixes = [_clip_place(u) for u in unresolved]
    figures = i.clips.get("figures", [])
    opened = 0
    for f in figures:
        try:
            if i.storage is None:
                raise ClipUnavailable
            picture = await clip_image(i.conn, i.case_id, uuid.UUID(f["clip_id"]), storage=i.storage, crypto=i.crypto)
            if picture.sha256 != f["sha256"]:
                raise ClipUnavailable
            opened += 1
        except ClipUnavailable:
            fixes.append(_clip_place(f))
    result = r.counted(opened, "figure", len(figures) + len(unresolved)).failing(fixes)
    return result


async def _clips_read(i: Inputs, r: Result) -> Result:
    """A warning, never a block: a clip placed from a page the named expert has not read (it is the page they have
    not read, not the picture, that matters)."""
    read = await i.reads.read_page_ids(i.conn, i.case_id, i.named_expert) if i.reads is not None else set()
    figures = i.clips.get("figures", [])
    unread = [
        fix("S09", i.states[pid].no)
        for f in figures
        if (pid := uuid.UUID(f["page_id"])) not in read and pid in i.states
    ]
    return r.warning(unread)


async def _words_confirmed(i: Reading, r: Result) -> Result:
    """Suggested words that nobody ticked were unticked for the expert (migration 0384), but the version they confirmed
    still holds them: the records stay sorted by those words, and the report names them, until the expert confirms the
    issues again. That confirm clears the marks, and this row goes."""
    return r.failing([fix("issues", "confirm")] if i.unticked else [])


async def _review_scope_stated(i: Reading, r: Result) -> Result:
    """The built report's "What I reviewed" appendix says what the read log and the focus say now, word for word:
    a page read, a spot-check mark or a new focus version since the build means the report must be built again.
    It also keeps the unreadable-page and records-still-processing guards of `all_pages_read`."""
    stale = await _scope_differs(i.conn, i.case_id, i.pack, i.reads, i.opened_pages, i.scope_text)
    fixes = [fix("S16", "build")] if stale else []
    # The page gate's other two guards stay (PV-15): a page that cannot be read and has no typing, and records that
    # are still being processed, block signing here as they do in `all_pages_read`.
    fixes += [fix("S10", no) for no in _untyped(i)]
    if i.completeness.processing_open:
        fixes.append(fix("S07", "processing"))
    return r.failing(fixes)


async def _not_reconciled(i: Reading, r: Result, basis: str) -> Result:
    """`still_checking` only when waiting will do it. With no period set no job can finish the list, so the expert is
    sent to the issues; with nothing queued or running that reconciles, to the processing screen. Both still block."""
    if basis.startswith("unset:"):
        r.code = "checking_stopped"
        return r.failing([fix("issues", "confirm")])
    cur = await i.conn.execute(  # a job parked for a hold waits for the hold to end, not for us
        "select 1 from app.jobs where case_id = %s and kind = any(%s) and status in ('queued', 'running')"
        " and error_code is distinct from 'case_on_hold' limit 1",
        (i.case_id, [*PIPELINE_RUN_KINDS, "compare_copies", "reconcile_review"]),
    )
    r.code = "still_checking" if await cur.fetchone() else "checking_stopped"
    return r.failing([fix("S07", "processing")])


def _sort_again(r: Result) -> Result:
    """The version follows the old rules: the expert sets the period and confirms the issues again (decision 0048)."""
    r.code = "sort_again_needed"
    return r.failing([fix("issues", "confirm")])


async def _spot_check_done(i: Reading, r: Result) -> Result:
    """A sample of the records that did not match the issues was drawn for the current focus and the expert marked
    every item in it. It covers `SPOT_CHECK_SAMPLE_SIZE` entries or all that can be seen (a draw short only because
    pages are set aside is finished, and the appendix says so). A shorter one is not finished: opening the spot check
    draws the rest, unless it was made under the old, smaller size, which is never topped up. Words found during the
    check must be applied first: they make a new version, with a draw of its own (decision 0048)."""
    spot = await current_spot_check(i.conn, i.case_id)
    if spot is None:
        return r.counted(0, "entry", 0).failing([fix("S09", "spot_check")])
    r.counted(spot.relevant + spot.not_relevant, "entry", spot.drawn)
    if spot.words_waiting:
        r.code = "words_waiting"
        return r.failing([fix("S09", "spot_check")])
    left = await pile_in_sight(i.conn, i.case_id) - set(spot.entry_ids)
    if spot.done and (spot.drawn >= focus.SPOT_CHECK_SAMPLE_SIZE or not left):
        return r
    if spot.sample_size < focus.SPOT_CHECK_SAMPLE_SIZE and spot.drawn >= spot.sample_size:
        return _sort_again(r)
    return r.failing([fix("S09", "spot_check")])


async def _findings_decided(i: Inputs, r: Result) -> Result:
    return r.failing(await _to_decide(i.conn, i.case_id))


def _paragraphs(text: str) -> list[str]:
    return [p for p in re.split(r"\n\s*\n", text) if p.strip()]


async def _dates_cited(i: Inputs, r: Result) -> Result:
    language = i.pack.language
    # the sentence screen 15 has already marked, so "Fix it" can land on it
    cur = await i.conn.execute(
        "select o.question_id, min(l.sentence_index) from app.lint_issues l"
        " join app.opinions o on o.id = l.opinion_id"
        " where l.case_id = %s and l.status = 'open' and l.type = 'uncited_fact' group by o.question_id",
        (i.case_id,),
    )
    marked: dict[uuid.UUID, int] = dict(await cur.fetchall())
    fixes = [
        fix("S15", o.question_id, marked.get(o.question_id))
        for o in i.opinions
        for p in _paragraphs(o.body)
        if mentions_date(p, language) and not markers(p)
    ]
    fixes += [
        fix("S16", key)
        for key, body in i.sections.items()
        for p in _paragraphs(body)
        if mentions_date(p, language) and not markers(p)
    ]
    return r.failing(fixes)


async def _no_provisional(i: Inputs, r: Result) -> Result:
    return r.failing([fix("S15", o.question_id) for o in i.opinions if o.provisional])


async def _sections_written(i: Inputs, r: Result) -> Result:
    return r.failing([fix("S16", k) for k in writable_keys(i.pack) if not i.sections.get(k, "").strip()])


async def _lint_dismissals(i: Inputs, r: Result) -> Result:
    cur = await i.conn.execute(
        "select o.question_id from app.lint_issues l left join app.opinions o on o.id = l.opinion_id"
        " where l.case_id = %s and l.status = 'dismissed' and l.dismissed_reason is null",
        (i.case_id,),
    )
    return r.failing([fix("S15", q) if q else fix("S16", "lint") for (q,) in await cur.fetchall()])


async def _conflicts_declared(i: Inputs, r: Result) -> Result:
    declared = await profile.conflict_declaration(i.conn, i.case_id)
    return r.failing([fix("S05", "conflicts")] if declared is None or declared.out_of_date else [])


async def named_expert(conn: AsyncConnection, case_id: uuid.UUID) -> dict[str, Any] | None:
    expert = await profile.named_expert(conn, case_id)
    return dataclasses.asdict(expert) if expert is not None else None


async def _expert_details(i: Inputs, r: Result) -> Result:
    details = await named_expert(i.conn, i.case_id)
    complete = details is not None and all(
        str(details[k] or "").strip() for k in ("full_name", "registration_body", "registration_number")
    )
    return r.failing([] if complete else [fix("S02", "profile")])


async def _signature_ready(i: Inputs, r: Result) -> Result:
    return r.failing([] if await profile.signature(i.conn, i.case_id) is not None else [fix("S02", "signature")])


async def _declaration_acknowledged(i: Inputs, r: Result) -> Result:
    changed = i.acknowledged is not None and i.acknowledged != declaration_version(i.pack)
    return r.failing([fix("S18", "declaration")] if changed else [])


def _stated_ages(fact: Fact, pack: MergedPack) -> set[int]:
    words = [fact.value, *(v for v in fact.fields.values() if isinstance(v, str))]
    return {int(m.group("age")) for text in words if text for p in pack.age_patterns() for m in p.finditer(text)}


def _years_old(born: date, on: date) -> int:
    return on.year - born.year - ((on.month, on.day) < (born.month, born.day))


async def _age_consistent(i: Inputs, r: Result) -> Result:
    """An age a verified fact states agrees with the date of birth on the day of that entry, one year either way
    (A-14). A warning, not a block: the words may give someone else's age, such as a relative's."""
    born = (await identity_for(i.conn, i.crypto, i.case_id)).dates_of_birth
    if not born:
        r.outcome, r.code = "not_run", "no_date_of_birth"
        return r
    wrong: list[dict[str, str]] = []
    undated = False
    for fact in i.citable.values():
        for age in _stated_ages(fact, i.pack):
            if fact.event_date is None:
                undated = True
            elif all(abs(age - _years_old(day, fact.event_date)) > 1 for day in born):
                state = i.states.get(fact.page_id)
                wrong.append(fix("S09", state.no) if state is not None else fix("S16", "build"))
    if undated and not wrong:
        r.outcome, r.code = "not_run", "fact_undated"
    return r.warning(wrong)


# pack checks -------------------------------------------------------------------------------------------------


async def _statement_exact(i: Inputs, r: Result) -> Result:
    drafted = [" ".join(p.text.split()) for p in i.paragraphs if p.section == DECLARATIONS]
    missing = [p for p in declaration_paragraphs(i.pack) if p not in drafted]
    return r.failing([fix("S16", DECLARATIONS)] if missing else [])


# The required parts a build can find: each is looked for in the report section the pack names for it
# (`section` on the required-content item). A part the pack names no section for, or names one the case's packs do not
# have, cannot be detected, so it stays a tick the expert makes.
def found_in(pack: MergedPack) -> dict[str, str]:
    keys = set(section_keys(pack))
    named = {str(item["key"]): item.get("section") for item in pack.compliance_checklist()["items"]}
    return {part: str(section) for part, section in named.items() if section in keys}


def built_sections(paragraphs: Iterable[tuple[str, str]]) -> set[str]:
    """The sections of a built report (`section`, `text`) that say something: a single word is not content."""
    words: collections.Counter[str] = collections.Counter()
    for section, text in paragraphs:
        words[section] += len(text.split())
    return {section for section, n in words.items() if n > 1}


async def _required_contents(i: Inputs, r: Result) -> Result:
    items = [str(item["key"]) for item in i.pack.compliance_checklist()["items"]]
    found = found_in(i.pack)
    built = built_sections((p.section, p.text) for p in i.paragraphs)
    met = [found[k] in built if k in found else k in i.addressed for k in items]
    return r.failing([fix("S16", found.get(key, key)) for key, done in zip(items, met, strict=True) if not done])


async def _page_limit(i: Inputs, r: Result) -> Result:
    limits = pack_file(i.pack, "report.yaml").get("page_limit") or {}
    limit = limits.get(i.court_track) if i.court_track and isinstance(limits, dict) else None
    over = limit is not None and i.page_count is not None and i.page_count > int(limit)
    return r.failing([fix("S16", "page_limit")] if over else [])


def _views_offered(pack: MergedPack, kind: str, *, outside: bool) -> set[str]:
    """The view codes a question is asked for, by the writing screens' rule (slice E's `views_for`): none outside
    the expert's expertise; once any question type names views, a type that names none is offered none."""
    if outside:
        return set()
    every = {v["code"] for v in pack.opinion_views()}
    types = pack.question_types()
    if not any("opinion_views" in t for t in types):
        return every
    return every & set(next((t.get("opinion_views", []) for t in types if t["key"] == kind), []))


async def _questions_answered(i: Inputs, r: Result) -> Result:
    """Counted by the writing screens' rule (`answered_count`); the places to fix are worked out from the text."""
    answered, total = await answered_count.get()(i.conn, i.crypto, i.case_id, i.pack)
    r.counted(len(i.questions), "question")
    if answered >= total:
        return r
    opinion = {o.question_id: o for o in i.opinions}
    # a clip marker alone is not words
    wordless = [q for q in i.questions if q.id not in opinion or not _CLIP_LINE.sub("", opinion[q.id].body).strip()]
    no_view = [
        q
        for q in i.questions
        if q.id in opinion
        and (offered := _views_offered(i.pack, q.kind, outside=q.outside_expertise))
        and opinion[q.id].view not in offered
    ]
    return r.failing([fix("S15", q.id) for q in wordless or no_view or i.questions])


async def _points_considered(i: Inputs, r: Result) -> Result:
    if not pack_file(i.pack, "report_sections.yaml").get("uses_points_against"):
        return r
    cur = await i.conn.execute(
        "select distinct p.question_id, q.number from app.points p join app.questions q on q.id = p.question_id"
        " where p.case_id = %s and p.status = 'suggested' and q.status = 'confirmed' order by q.number",
        (i.case_id,),
    )
    return r.counted(len(i.questions), "question").failing([fix("S14", row[0]) for row in await cur.fetchall()])


def _day(value: object) -> date | None:
    return None if value in (None, "") else date.fromisoformat(str(value))


def _in_force(rows: Sequence[dict[str, Any]], on: date) -> bool:
    for row in rows:
        start, end = _day(row.get("in_force_from")), _day(row.get("in_force_to"))
        if start is not None and start <= on and (end is None or on < end):
            return True
    return False


async def _guidance_in_force(i: Inputs, r: Result) -> Result:
    by_code: dict[str, list[dict[str, Any]]] = {}
    for row in i.pack.guidelines():
        by_code.setdefault(str(row["code"]), []).append(row)
    fixes = []
    applied: set[str] = set()
    for o in i.opinions:
        named = [c for c in by_code if re.search(rf"(?<![\w]){re.escape(c)}(?![\w])", o.body)]
        applied.update(named)
        dates = [f.event_date for c in o.citations if (f := i.citable.get(c.fact_id)) and f.event_date]
        if any(not _in_force(by_code[c], d) for c in named for d in dates):
            fixes.append(fix("S15", o.question_id))
    return r.counted(len(applied), "guideline").failing(fixes)


Check = Callable[[Inputs, Result], Awaitable[Result]]
READING_CHECKS: dict[str, Callable[[Reading, Result], Awaitable[Result]]] = {
    "all_pages_read": _all_pages_read,
    "words_confirmed": _words_confirmed,
    "review_scope_stated": _review_scope_stated,
    "spot_check_done": _spot_check_done,
    OBLIGATIONS: _obligations_read,
}
CORE_CHECKS: dict[str, Check] = {
    "report_built": _report_built,
    "draft_current": _draft_current,
    "questions_locked": _questions_locked,
    "citations_resolve": _citations_resolve,
    "facts_unchanged_since_cited": _facts_unchanged,
    "quotes_verbatim": _quotes_verbatim,
    **READING_CHECKS,
    "findings_decided": _findings_decided,
    "dates_cited": _dates_cited,
    "no_provisional_opinions": _no_provisional,
    "sections_written": _sections_written,
    "lint_dismissals_explained": _lint_dismissals,
    "conflicts_declared": _conflicts_declared,
    "expert_details_complete": _expert_details,
    "signature_ready": _signature_ready,
    "declaration_acknowledged": _declaration_acknowledged,
    "age_consistent": _age_consistent,
}
PACK_CHECKS: dict[str, Check] = {
    "statement_of_truth_exact": _statement_exact,
    "required_contents_present": _required_contents,
    "page_limit": _page_limit,
    "questions_answered": _questions_answered,
    "points_against_considered": _points_considered,
    "guidance_in_force": _guidance_in_force,
}


def reading_keys(focused: bool, unticked: int) -> tuple[str, ...]:
    """The checks of what the expert reviewed: every page, or with a confirmed focus the focused-review checks (the
    expert reviews the records the issues point to, not every page), `words_confirmed` first while it applies.
    `obligations_read` follows either."""
    keys: tuple[str, ...] = ((WORDS, *FOCUSED) if unticked else FOCUSED) if focused else ("all_pages_read",)
    return (*keys, OBLIGATIONS)


def core_keys(focused: bool, unticked: int = 0) -> list[str]:
    """The core checks in order, the reading checks in `all_pages_read`'s place."""
    return [k for key in CORE for k in (reading_keys(focused, unticked) if key == "all_pages_read" else (key,))]


def pack_words(entry: dict[str, Any]) -> tuple[str | None, str | None]:
    """A pack check's own name and explanation, as a run stores them."""
    return str(entry.get("text") or "") or None, str(entry.get("explain") or "") or None


def rules_sha(pack: MergedPack) -> str:
    """A fingerprint of what the pack requires of a report (its contents and page limits), stored with each run."""
    return hashlib.sha256(json.dumps(pack.compliance_checklist(), sort_keys=True).encode()).hexdigest()[:32]


def checks_moved_on(pack: MergedPack, results: Sequence[dict[str, Any]], rules: str | None) -> bool:
    """Whether a stored run was made with other checks, words for them or pack rules than today's (FR-09)."""
    if rules != rules_sha(pack):  # none stored: made before there was one
        return True
    ran = {str(r["key"]) for r in results if r["source"] == "core"}
    if set(CORE) - {"all_pages_read"} - ran:  # the reading checks depend on the case: `reading_moved_on`
        return True
    stored = [(r["key"], r.get("text"), r.get("explain")) for r in results if r["source"] == "pack"]
    return stored != [(str(e["key"]), *pack_words(e)) for e in pack.final_checks()]


async def run_checks(i: Inputs) -> list[Result]:
    results = [await CORE_CHECKS[key](i, Result(key, "core")) for key in core_keys(i.focused, i.unticked)]
    if i.has_clips():  # only a report that placed clips has these rows (decision 0040)
        results += [
            await _clips_resolve(i, Result("clips_resolve", "core")),
            await _clips_read(i, Result("clips_read", "core")),
        ]
    for entry in i.pack.final_checks():
        key = str(entry["key"])
        text, explain = pack_words(entry)
        result = Result(key, "pack", text=text, explain=explain)
        check = PACK_CHECKS.get(key)
        if check is None:
            result.outcome, result.code = "failed", "unknown_check"
            results.append(result)
            continue
        results.append(await check(i, result))
    return results


# T-17 --------------------------------------------------------------------------------------------------------


def _expert_paragraphs(i: Inputs) -> list[Paragraph]:
    """The expert's own paragraphs, as `assemble.own_words` has them."""
    figures = {int(f["para_no"]) for f in i.clips.get("figures", []) if f.get("para_no") is not None}
    rows = [(p.section, p.text, p.question_id, p.para_no in figures) for p in i.paragraphs]
    return [i.paragraphs[n] for n in own_words(i.pack, rows)]


def _span(words: str, text: str) -> tuple[int, int] | None:
    parts = words.split()
    if not parts:
        return None
    found = re.search(r"\s+".join(map(re.escape, parts)), text, re.IGNORECASE)
    return (found.start(), found.end()) if found else None


async def still_a_draft(conn: AsyncConnection, version_id: uuid.UUID) -> bool:
    """Read afresh: signing may have sealed the version since this check set off."""
    cur = await conn.execute("select status from app.report_versions where id = %s", (version_id,))
    row = await cur.fetchone()
    return row is not None and row[0] == "draft"


async def tone_warnings(i: Inputs, kit: AiKit | None) -> tuple[list[dict[str, Any]], str]:
    """T-17 over the expert's own paragraphs: warnings as places (paragraph, offsets, kind), never words."""
    paragraphs = _expert_paragraphs(i)
    if not paragraphs:
        return [], "done"
    if kit is None:
        return [], "not_run"
    # Foundation request: give T-17 the T-15a prompt context; until then it rides at the head of the text.
    context = json.dumps(i.pack.prompt_context("T-15a"), ensure_ascii=False, sort_keys=True)
    lines = [f"context\t{context}", *(f"sentence\t{n}\t{' '.join(p.text.split())}" for n, p in enumerate(paragraphs))]
    task = ai_tasks.t17(i.pack, len(paragraphs))
    who = await identity_for(i.conn, i.crypto, i.case_id)
    try:
        await hold_for_a_check(i.conn, i.case_id)  # signing waits for this answer (core/contracts/wording_lock)
        if not await still_a_draft(i.conn, i.version_id):  # sealed while we gathered: nothing more is sent
            return [], "not_run"
        answer = await kit.run(
            i.conn,
            task,
            pack=i.pack,
            text="\n".join(lines),
            case_id=i.case_id,
            names=who.names,
            dates_of_birth=who.dates_of_birth,
            subject=f"report:{i.version_id}",
        )
    except (InvalidOutput, ProcessingPaused):
        return [], "not_run"
    out: list[dict[str, Any]] = []
    seen: set[tuple[int, str, int]] = set()
    for issue in answer.get("issues", []):
        index = int(issue["sentence_index"])
        if not 0 <= index < len(paragraphs):
            continue
        p = paragraphs[index]
        span = _span(str(issue["words"]), p.text)
        if span is None or (p.para_no, str(issue["type"]), span[0]) in seen:
            continue
        seen.add((p.para_no, str(issue["type"]), span[0]))
        out.append(
            {
                "paragraph_id": str(p.id),
                "para_no": p.para_no,
                "section": p.section,
                "question_id": str(p.question_id) if p.question_id else None,
                "type": str(issue["type"]),
                "start": span[0],
                "end": span[1],
            }
        )
    return out, "done"


async def read_by_a_check(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    pack: MergedPack,
    crypto: CaseCrypto,
    texts: Sequence[str],
) -> bool:
    """Whether one final check's wording check read every one of these paragraphs: its run was `done` and the
    paragraphs were the expert's own on the draft it ran on. A run of a draft with none read nothing."""
    if not texts:
        return False
    cur = await conn.execute(
        "select b.report_version_id, b.clips from app.report_builds b"
        " join app.report_versions v on v.id = b.report_version_id where b.case_id = %s and exists (select 1"
        " from app.final_check_runs r where r.report_version_id = b.report_version_id and r.warnings_status = 'done')"
        " order by v.version_no desc",
        (case_id,),
    )
    own_sections = [OPINION, *writable_keys(pack)]  # nothing else holds the expert's words, so nothing else is opened
    for version_id, clips in await cur.fetchall():
        figures = {int(f["para_no"]) for f in (clips or {}).get("figures", []) if f.get("para_no") is not None}
        cur = await conn.execute(
            "select para_no, section, question_id, text from app.report_paragraphs where report_version_id = %s"
            " and section = any(%s) order by para_no",
            (version_id, own_sections),
        )
        rows = [
            (str(section), (await crypto.decrypt(conn, case_id, bytes(sealed), purpose=PARAGRAPH_PURPOSE)).decode(),
             question, int(para_no) in figures)
            for para_no, section, question, sealed in await cur.fetchall()
        ]  # fmt: skip
        if set(texts) <= {rows[n][1] for n in own_words(pack, rows)}:
            return True
    return False


async def wording_misstated(i: Inputs, status: str) -> bool | None:
    """A draft says what the software did with its wording before the check has run. When the check of `status`, or
    one before it, left that untrue or saying less than the panel, what the draft should be built with: whether the
    software read the expert's words. None when the draft is right."""
    printed = [p.text for p in i.paragraphs if p.section == METHODOLOGY]
    if not printed:  # a pack with no such section says nothing either way
        return None
    texts = [p.text for p in _expert_paragraphs(i)]
    ran = bool(texts) and (status == "done" or await read_by_a_check(i.conn, i.case_id, i.pack, i.crypto, texts))
    if (word(i.pack.language, method_help.CHECKED) in printed) is not ran:
        return ran
    listed = {t.task_id for t in await ai_calls.ai_call_summary(i.conn, i.case_id)}
    return ran if method_help.says_less(printed, listed, i.pack.language) else None


def moved_warnings(warnings: Sequence[dict[str, Any]], read: Inputs, rebuilt: Inputs) -> list[dict[str, Any]]:
    """The wording warnings on the draft that was `read`, at their places on the draft `rebuilt` from the same words."""
    was, now = _expert_paragraphs(read), _expert_paragraphs(rebuilt)
    at = {str(p.id): n for n, p in enumerate(was)}
    out = []
    for warning in warnings:
        n = at[warning["paragraph_id"]]
        if n < len(now) and now[n].text == was[n].text:
            p = now[n]
            question = str(p.question_id) if p.question_id else None
            place = {"paragraph_id": str(p.id), "para_no": p.para_no, "section": p.section, "question_id": question}
            out.append({**warning, **place})
    return out
