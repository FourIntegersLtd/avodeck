"""What goes into a report, section by section, before it is laid out in Word and PDF.

Section order: the sections the expert mapped to headings in their own template, in the template's
order, then every other pack section and appendix in pack order. Each section's words come from one
provider: opinions (slice E's latest opinions, by question), declarations (the jurisdiction pack's
wording plus the expert's additions, locked), the generated appendices (methodology, chronology, list of
documents) or the expert's own section words (`report_section_texts`).

Citations (rule 2): each `[[cite:n]]` marker names the n-th saved citation. It renders as a page
reference (`[p.N]`, the bundle page number) or a numbered reference (`[k]`, with a references list) only
when its fact is citable now and still holds the words quoted; otherwise it renders as `[?]` and no
citation is recorded, and the final check fails on it.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from psycopg import AsyncConnection

from app.core.contracts import ai_calls, focus, opinions, profile, questions
from app.core.contracts.citations import Citation, differs
from app.core.contracts.fact_dates import DATE_BASIS_PRINTED
from app.core.contracts.facts import Fact, citable_facts
from app.core.contracts.reading import PageReadLog, entry_read_page_ids, page_read_log, served_page_ids
from app.core.crypto import CaseCrypto
from app.core.packs import MergedPack
from app.features.report.provenance import Completeness, completeness, page_states, usable_pages
from app.features.report.words import by_number, counted, page_ranges, word

OPINION = "opinion"
DECLARATIONS = "declarations"
METHODOLOGY = "methodology"
CHRONOLOGY = "chronology"
DOCUMENTS_LIST = "documents_list"
REFERENCES = "references"
REVIEW_SCOPE = "review_scope"
FOCUS_FLAG = "focus_filter"
GENERATED = frozenset({OPINION, DECLARATIONS, METHODOLOGY, CHRONOLOGY, DOCUMENTS_LIST, REVIEW_SCOPE})
SECTION_PURPOSE = "report_section_text"
PARAGRAPH_PURPOSE = "report_paragraph"
VALUE_PURPOSE = "report_citation_value"
QUOTE_PURPOSE = "report_citation_quote"

_MARKER = re.compile(r"\[\[cite:(\d+)\]\]")


@dataclass
class Cited:
    cite_no: int
    fact: Fact
    quote: str
    page_no: int


@dataclass
class Para:
    text: str
    question_id: uuid.UUID | None = None
    cites: list[Cited] = field(default_factory=list)


@dataclass
class Block:
    key: str
    paragraphs: list[Para]
    locked: bool = False


@dataclass
class Assembly:
    style: str
    language: str
    blocks: list[Block]

    def citations(self) -> list[Cited]:
        return [c for b in self.blocks for p in b.paragraphs for c in p.cites]


@dataclass(frozen=True)
class Methodology:
    pages_read: int
    pages_total: int
    tasks: list[ai_calls.AiCallSummary]
    pages_set_aside: int = 0
    incomplete: Completeness = field(default_factory=Completeness)


def appendices(pack: MergedPack) -> list[str]:
    """The case type's appendices. Packs have no public accessor yet (foundation request in the brief)."""
    return [str(a["key"]) for a in pack.report_appendices()]


def section_keys(pack: MergedPack) -> list[str]:
    return [str(s["key"]) for s in pack.report_sections()] + appendices(pack)


def writable_keys(pack: MergedPack) -> list[str]:
    """The sections the expert writes in their own words on screen 16."""
    return [k for k in section_keys(pack) if k not in GENERATED]


def template_order(keys: Sequence[str], template: profile.ReportTemplate | None) -> list[str]:
    """Mapped sections in the template's heading order, then the rest in pack order."""
    mapped = template_mapping(keys, template)
    first = sorted(mapped, key=lambda k: mapped[k])
    return first + [k for k in keys if k not in mapped]


def template_mapping(keys: Sequence[str], template: profile.ReportTemplate | None) -> dict[str, int]:
    if template is None:
        return {}
    out: dict[str, int] = {}
    for item in template.mapping:
        if isinstance(item, dict) and item.get("section") in keys and isinstance(item.get("index"), int):
            out.setdefault(str(item["section"]), int(item["index"]))
    return out


async def methodology(conn: AsyncConnection, case_id: uuid.UUID, reads: PageReadLog | None) -> Methodology:
    """Pages the named expert has read out of the case's pages (those set aside are counted apart, PV-15), what
    was incomplete about the records, and each AI task's metadata (no content)."""
    states = await page_states(conn, case_id)
    pages = {pid for pid, s in states.items() if not s.set_aside}
    read: set[uuid.UUID] = set()
    if reads is not None:
        cur = await conn.execute("select named_expert_id from app.cases where id = %s", (case_id,))
        row = await cur.fetchone()
        if row is not None:
            read = await reads.read_page_ids(conn, case_id, row[0]) & pages
    return Methodology(
        len(read),
        len(pages),
        await ai_calls.ai_call_summary(conn, case_id),
        pages_set_aside=len(states) - len(pages),
        incomplete=await completeness(conn, case_id, states),
    )


def _day(value: date | datetime, pack: MergedPack) -> str:
    d = value.date() if isinstance(value, datetime) else value
    parts = {"D": f"{d.day:02d}", "M": f"{d.month:02d}", "Y": f"{d.year:04d}"}
    order = pack.date_order.upper()
    return "/".join(parts[c] for c in order if c in parts) if set(order) >= {"D", "M", "Y"} else d.isoformat()


class _Citer:
    def __init__(self, style: str, citable: Sequence[Fact], page_nos: dict[uuid.UUID, int]) -> None:
        self.style = style
        self.citable = {f.id: f for f in citable}
        self.page_nos = page_nos
        self.next_no = 1

    def render(self, body: str, refs: Sequence[Citation], question_id: uuid.UUID | None = None) -> list[Para]:
        out: list[Para] = []
        for chunk in [c.strip() for c in re.split(r"\n\s*\n", body) if c.strip()]:
            para = Para(text="", question_id=question_id)

            def replace(match: re.Match[str], para: Para = para) -> str:
                n = int(match.group(1))
                citation = refs[n - 1] if 0 < n <= len(refs) else None
                fact = self.citable.get(citation.fact_id) if citation is not None else None
                if citation is None or fact is None or differs(citation, fact) or fact.page_id not in self.page_nos:
                    return "[?]"
                cited = Cited(self.next_no, fact, citation.quote_verbatim, self.page_nos[fact.page_id])
                self.next_no += 1
                para.cites.append(cited)
                return f"[p.{cited.page_no}]" if self.style == "page" else f"[{cited.cite_no}]"

            para.text = _MARKER.sub(replace, " ".join(chunk.split()))
            out.append(para)
        return out


async def section_texts(
    conn: AsyncConnection, case_id: uuid.UUID, crypto: CaseCrypto
) -> dict[str, tuple[str, list[Citation]]]:
    cur = await conn.execute(
        "select section, body, citation_refs from app.report_section_texts where case_id = %s", (case_id,)
    )
    out: dict[str, tuple[str, list[Citation]]] = {}
    for key, body, refs in await cur.fetchall():
        text = (await crypto.decrypt(conn, case_id, bytes(body), purpose=SECTION_PURPOSE)).decode()
        out[str(key)] = (text, [Citation.model_validate(r) for r in refs])
    return out


async def assemble(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    pack: MergedPack,
    reads: PageReadLog | None,
    crypto: CaseCrypto,
    template: profile.ReportTemplate | None,
    style: str,
) -> Assembly:
    language = pack.language
    page_nos = usable_pages(await page_states(conn, case_id))  # a citation to any other page is `[?]` (PV-14)
    citable = await citable_facts(conn, case_id, reads)
    citer = _Citer(style, citable, page_nos)
    texts = await section_texts(conn, case_id, crypto)
    blocks: list[Block] = []
    for key in template_order(section_keys(pack), template):
        if key == OPINION:
            paragraphs = await _opinions(conn, case_id, crypto, citer, language)
        elif key == DECLARATIONS:
            blocks.append(Block(key, await _declarations(conn, case_id, pack), locked=True))
            continue
        elif key == METHODOLOGY:
            paragraphs = _methodology(await methodology(conn, case_id, reads), language)
        elif key == CHRONOLOGY:
            paragraphs = _chronology(citable, page_nos, pack, language, style)
        elif key == DOCUMENTS_LIST:
            paragraphs = await _documents(conn, case_id, language)
        elif key in texts:
            paragraphs = citer.render(*texts[key])
        else:
            paragraphs = []
        blocks.append(Block(key, paragraphs))
    scope = await review_scope(conn, case_id, reads, language)
    if scope is not None:
        blocks.append(Block(REVIEW_SCOPE, scope))
    if style == "paragraph":
        listed = [c for b in blocks for p in b.paragraphs for c in p.cites]
        if listed:
            refs = [Para(word(language, "reference", n=c.cite_no, page=c.page_no)) for c in listed]
            blocks.append(Block(REFERENCES, refs))
    return Assembly(style=style, language=language, blocks=blocks)


async def review_scope_active(conn: AsyncConnection, case_id: uuid.UUID) -> focus.FocusVersion | None:
    """The confirmed focus version the "What I reviewed" appendix is about: only with the `focus_filter` flag on for
    the case's NAMED EXPERT (their own flag, their organisations', the cell's or global, whoever asks and in the
    worker alike, migration 0612) and a confirmed version (decision 0039); otherwise None and the report is as it
    always was, whatever an earlier build stored."""
    cur = await conn.execute("select app.case_expert_flag(%s, %s)", (case_id, FOCUS_FLAG))
    row = await cur.fetchone()
    if not (row and row[0]):
        return None
    return await focus.current_focus_version(conn, case_id)


async def review_scope(
    conn: AsyncConnection, case_id: uuid.UUID, reads: PageReadLog | None, language: str
) -> list[Para] | None:
    """What the expert reviewed, in words: the records read in full, those read through an entry, those opened and
    not read and those not opened (page numbers only), the issues and words used, the spot check, and what the AI
    did. None when the appendix does not apply. It holds the expert's own issue words, which they confirmed, and no
    record text."""
    version = await review_scope_active(conn, case_id)
    if version is None:
        return None
    states = await page_states(conn, case_id)
    pages = {pid: s for pid, s in states.items() if not s.set_aside}
    cur = await conn.execute("select named_expert_id from app.cases where id = %s", (case_id,))
    row = await cur.fetchone()
    read: set[uuid.UUID] = set()
    via_entry: set[uuid.UUID] = set()
    served: set[uuid.UUID] = set()
    if reads is not None and row is not None:
        expert = row[0]
        read = await reads.read_page_ids(conn, case_id, expert) & set(pages)
        via_entry = await entry_read_page_ids(conn, case_id, expert) & read
        # a page read through an entry and later read page by page (or in the transcript) was read in full
        number = {s.no: pid for pid, s in pages.items()}
        whole = {
            number[r.page_no]
            for r in await page_read_log(conn, case_id)
            if r.person_id == expert and r.counts_for_citing and r.via != "entry" and r.page_no in number
        }
        via_entry -= whole
        served = await served_page_ids(conn, case_id, expert)
    full = read - via_entry
    # A page that cannot be read and has no typing is its own kind of page: "could not read", not "did not open".
    unreadable = sorted(s.no for pid, s in pages.items() if pid not in read and s.untyped)
    unread = {pid: s for pid, s in pages.items() if pid not in read and not s.untyped}
    opened_unread = sorted(s.no for pid, s in unread.items() if pid in served)
    unopened = sorted(s.no for pid, s in unread.items() if pid not in served)
    # The pages received are every page of the bundle: those set aside (copies, removed or replaced) are stated, not
    # left out, so the count matches the bundle the expert was sent.
    aside = len(states) - len(pages)
    total = counted(language, "page", len(states))
    set_aside = word(language, "scope_set_aside", n=counted(language, "page", aside)) if aside else ""
    if via_entry or opened_unread or unopened or unreadable:
        head = word(language, "scope_records", total=total, aside=set_aside, read=counted(language, "page", len(full)))
        if via_entry:
            head += word(language, "scope_via_entry", via=counted(language, "page", len(via_entry)))
        if opened_unread:
            head += word(
                language,
                "scope_opened_unread",
                opened=counted(language, "page", len(opened_unread)),
                them=by_number(language, "them", len(opened_unread)),
                listed=by_number(language, "listed", len(opened_unread)),
            )
        if unopened:
            head += word(
                language,
                "scope_not_opened",
                unopened=counted(language, "page", len(unopened)),
                listed=by_number(language, "listed", len(unopened)),
            )
        if unreadable:
            head += word(
                language,
                "scope_not_readable",
                unreadable=counted(language, "page", len(unreadable)),
                listed=by_number(language, "listed", len(unreadable)),
            )
        out = [Para(head)]
    else:
        out = (
            [Para(word(language, "scope_all_read_aside", total=total, aside=set_aside))]
            if aside
            else [Para(word(language, "scope_all_read", total=total))]
        )
    terms = await focus.accepted_terms(conn, case_id, version.version)
    for issue in await focus.focus_issues(conn, case_id, version.version):
        used = list(dict.fromkeys(t.term for t in terms if t.issue_id == issue.id))
        if used:
            out.append(Para(word(language, "scope_issue", number=issue.number, text=issue.text, words=", ".join(used))))
        else:
            out.append(Para(word(language, "scope_issue_no_words", number=issue.number, text=issue.text)))
    out.append(Para(await _spot_check_line(conn, case_id, version, language)))
    out.append(Para(word(language, "scope_ai")))
    # `focus_terms.origin` is `pack`, `ai` or `expert`; None for a version confirmed before it was kept
    if any(t.origin == "ai" for t in terms):
        out.append(Para(word(language, "scope_ai_terms")))
    if opened_unread:
        out.append(Para(word(language, "scope_opened_not_read", pages=page_ranges(opened_unread))))
    if unopened:
        out.append(Para(word(language, "scope_unopened", pages=page_ranges(unopened))))
    if unreadable:
        out.append(Para(word(language, "scope_unreadable", pages=page_ranges(unreadable))))
    return out


async def _spot_check_line(
    conn: AsyncConnection, case_id: uuid.UUID, version: focus.FocusVersion, language: str
) -> str:
    """What the spot check of the not-matched pile says: not yet done, nothing to sample, the whole pile (it was no
    bigger than the sample) or a sample chosen at random. A check smaller than intended says so: the intended
    size counts entries on pages set aside, the pile read here does not."""
    spot = await focus.spot_check_outcome(conn, case_id)
    if not spot.done:
        return word(language, "scope_spot_none")
    pile = (await focus.entry_bands(conn, case_id, version.version)).counts["none"]
    meant = await focus.spot_check_intended(conn, case_id)
    smaller = spot.drawn < meant
    aside = smaller and pile < meant  # fewer can be seen than the check was meant to cover: pages were set aside
    intended = counted(language, "entry", meant)
    if spot.drawn == 0:
        if smaller and pile == 0:
            return word(language, "scope_spot_all_aside", intended=intended)
        return word(language, "scope_spot_none" if smaller else "scope_spot_nothing")
    # the whole pile: all that can be seen now, or all there was when a page was set aside after it was looked at
    whole = spot.drawn == pile or (spot.drawn == meant and meant < focus.SPOT_CHECK_SAMPLE_SIZE)
    key = "scope_spot_short" if aside else "scope_spot_whole" if whole else "scope_spot"
    line = word(
        language,
        key,
        drawn=counted(language, "entry", spot.drawn),
        relevant=spot.relevant,
        not_relevant=spot.not_relevant,
    )
    if not smaller:
        return line
    return line + word(language, "scope_spot_smaller_aside" if aside else "scope_spot_smaller", intended=intended)


async def _opinions(
    conn: AsyncConnection, case_id: uuid.UUID, crypto: CaseCrypto, citer: _Citer, language: str
) -> list[Para]:
    asked = {q.id: q for q in await questions.confirmed_questions(conn, case_id)}
    out: list[Para] = []
    for opinion in await opinions.latest_opinions(conn, case_id, crypto):
        question = asked.get(opinion.question_id)
        if question is None:
            continue
        out.append(Para(f"{word(language, 'question', n=question.number)}: {question.wording}", question.id))
        out.extend(citer.render(opinion.body, opinion.citations, question.id))
    return out


async def _declarations(conn: AsyncConnection, case_id: uuid.UUID, pack: MergedPack) -> list[Para]:
    out: list[Para] = []
    for declaration in pack.declarations():
        out.extend(Para(" ".join(c.split())) for c in re.split(r"\n\s*\n", declaration["text"]) if c.strip())
    for added in await profile.declarations(conn, case_id):
        if added.text:
            out.append(Para(" ".join(added.text.split())))
    return out


def _methodology(found: Methodology, language: str) -> list[Para]:
    out = [Para(word(language, "pages_read", read=found.pages_read, total=found.pages_total))]
    if found.pages_set_aside:
        out.append(Para(word(language, "pages_set_aside", n=found.pages_set_aside)))
    gaps = found.incomplete
    if gaps.untyped:
        out.append(Para(word(language, "incomplete_unreadable", n=len(gaps.untyped))))
    if gaps.processing_open:
        out.append(Para(word(language, "incomplete_processing")))
    if gaps.shortfall:
        out.append(Para(word(language, "incomplete_shortfall", n=gaps.shortfall)))
    for t in found.tasks:
        out.append(
            Para(
                word(
                    language,
                    "task",
                    task=t.task_id,
                    model=t.model_id,
                    region=t.region,
                    prompt=t.prompt_version,
                    calls=t.calls,
                    first=t.first_at.date().isoformat(),
                    last=t.last_at.date().isoformat(),
                )
            )
        )
    if not found.tasks:
        out.append(Para(word(language, "no_tasks")))
    return out


def _chronology(
    citable: Sequence[Fact], page_nos: dict[uuid.UUID, int], pack: MergedPack, language: str, style: str
) -> list[Para]:
    """Dated entries in date order, each with how its date was known unless it is the printed one, then the entries
    that have no date, counted and listed (PV-15): an entry never drops out of the chronology for lacking a date.
    The page is shown as `[p.N]` in the page style and as a plain `(p.N)` in the numbered style, whose bracketed
    numbers are reserved for the references list."""
    usable = [f for f in citable if f.page_id in page_nos]
    dated = sorted((f for f in usable if f.event_date is not None), key=lambda f: (f.event_date, f.created_at))
    undated = sorted((f for f in usable if f.event_date is None), key=lambda f: (page_nos[f.page_id], f.created_at))

    def line(f: Fact, lead: str) -> Para:
        page = f"[p.{page_nos[f.page_id]}]" if style == "page" else f"(p.{page_nos[f.page_id]})"
        text = f"{lead}{' '.join((f.value or '').split())} {page}"
        if f.event_date is not None and f.date_basis not in (None, DATE_BASIS_PRINTED):
            known = word(
                language, "date_basis_expert_entered" if f.date_basis == "expert_entered" else "date_basis_other"
            )
            text = f"{text} ({known})"
        return Para(text)

    out = [line(f, f"{_day(f.event_date, pack)} ") for f in dated if f.event_date is not None]
    if undated:
        out.append(Para(word(language, "undated_entries", n=len(undated))))
        out.extend(line(f, "") for f in undated)
    return out


async def _documents(conn: AsyncConnection, case_id: uuid.UUID, language: str) -> list[Para]:
    cur = await conn.execute(
        "select d.filename, min(p.bundle_page_no), max(p.bundle_page_no) from app.documents d"
        " join app.pages p on p.document_id = d.id"
        " where d.bundle_id = (select bundle_id from app.cases where id = %s) and p.duplicate_of_page_id is null"
        " group by d.id, d.filename order by min(p.bundle_page_no)",
        (case_id,),
    )
    rows: list[Any] = await cur.fetchall()
    return [Para(word(language, "document", name=name, first=first, last=last)) for name, first, last in rows]
