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

import hashlib
import json
import re
import uuid
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Any

from psycopg import AsyncConnection

from app.core.config import focus_obligations_on
from app.core.contracts import ai_calls, focus, opinions, profile, questions
from app.core.contracts.case_identity import court_number
from app.core.contracts.case_names import party_names
from app.core.contracts.citations import Citation, differs
from app.core.contracts.clips import ClipImage, ClipRef, ClipRow, ClipUnavailable, clip_image, clip_rows
from app.core.contracts.conflict_detail import CONFLICT_DETAIL_PURPOSE
from app.core.contracts.fact_dates import DATE_BASIS_PRINTED
from app.core.contracts.facts import Fact, citable_facts
from app.core.contracts.instructing_parties import instructing_party_contacts, instructing_party_requests
from app.core.contracts.reading import PageReadLog, entry_read_page_ids, page_read_log, served_page_ids
from app.core.crypto import CaseCrypto
from app.core.dates import read_whole_date
from app.core.packs import MergedPack
from app.core.storage import CaseFileStorage
from app.features.report import method_help
from app.features.report.provenance import Completeness, completeness, page_states, usable_pages
from app.features.report.scope_facts import current_spot_check, fact_lines, gone_words, pile_in_sight, scope_facts
from app.features.report.scope_unread import software_unread, unread_lines
from app.features.report.screening_appendix import SignOff, appendix_lines, sign_off
from app.features.report.words import by_number, counted, page_ranges, section_label, word, wording

OPINION = "opinion"
DECLARATIONS = "declarations"
METHODOLOGY = "methodology"
CHRONOLOGY = "chronology"
LEADING_DATE = re.compile(
    r"^(\d{1,4}[./-]\d{1,2}[./-]\d{1,4}|\d{1,2}(?:st|nd|rd|th)?\s+[^\W\d]{3,9}\s+\d{2,4})(?![\w/.-])"
)
_AFTER_DATE = " \t\r\n:,;"  # what may stand between an entry's date and its words
_DASH = re.compile(r"[-–—](\s*)")
DOCUMENTS_LIST = "documents_list"
REFERENCES = "references"
REVIEW_SCOPE = "review_scope"
GENERATED = frozenset({OPINION, DECLARATIONS, METHODOLOGY, CHRONOLOGY, DOCUMENTS_LIST, REVIEW_SCOPE})
SECTION_PURPOSE = "report_section_text"
# A change of layout in `docx_out.py` or `pdf_out.py` counts too: without it here an older draft can still be signed.
BUILD_FORMAT = 1  # raise it when what is printed changes in code and no wording does: older drafts are then built again
PARAGRAPH_PURPOSE = "report_paragraph"
VALUE_PURPOSE = "report_citation_value"
QUOTE_PURPOSE = "report_citation_quote"

_MARKER = re.compile(r"\[\[cite:(\d+)\]\]")
_CLIP_LINE = re.compile(r"\[\[clip:(\d+)\]\]")


@dataclass
class Cited:
    cite_no: int
    fact: Fact
    quote: str
    page_no: int


@dataclass
class Figure:
    """A clip printed as a figure (decision 0040): numbered through the whole report, with the page it came from and
    the expert's own caption. The picture's bytes are in `Assembly.pictures` under `clip_id`."""

    number: int
    clip_id: uuid.UUID
    page_no: int
    sha256: str
    page_id: uuid.UUID
    region: list[float]
    caption: str | None = None


@dataclass
class Unresolved:
    """A clip marker that printed `[?]`: where it is and its number, never the text. `reason` is `missing`."""

    section: str
    marker: int
    question_id: uuid.UUID | None = None
    reason: str = "missing"


@dataclass
class Para:
    text: str
    question_id: uuid.UUID | None = None
    cites: list[Cited] = field(default_factory=list)
    figure: Figure | None = None
    section: str = ""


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
    pictures: dict[uuid.UUID, ClipImage] = field(default_factory=dict)
    unresolved: list[Unresolved] = field(default_factory=list)
    title: list[str] = field(default_factory=list)  # the title page: not a section, so no check reads it
    labels: dict[str, str] = field(default_factory=dict)  # the pack's heading for each section key
    front_matter_sha: str = ""  # of what was printed from case and profile details (`_Front.sha`)
    writing_sha: str = ""  # of the opinions and sections it was built from (`_Writing.sha`)

    def heading(self, key: str) -> str:
        return self.labels.get(key) or section_label(key, self.language)

    def figures(self) -> list[Para]:
        return [p for b in self.blocks for p in b.paragraphs if p.figure is not None]

    def citations(self) -> list[Cited]:
        return [c for b in self.blocks for p in b.paragraphs for c in p.cites]


@dataclass(frozen=True)
class Methodology:
    pages_read: int
    pages_total: int
    tasks: list[ai_calls.AiCallSummary]
    pages_set_aside: int = 0
    pages_suggested_copies: int = 0  # not set aside until confirmed: they are in `pages_total`
    pages_scanned: int = 0  # pages whose words came from reading an image, not from the file's text
    incomplete: Completeness = field(default_factory=Completeness)
    # For a draft: whether its final check is to have the software read the expert's words. None for the panel, which
    # says what has been used on the case.
    wording_check_due: bool | None = None


def pack_file(pack: MergedPack, name: str) -> dict[str, Any]:
    # Foundation request (slice F brief): accessors for report.yaml page_limit and report_sections.yaml
    # uses_points_against; until then read the merged file.
    files: dict[str, Any] = getattr(pack, "_files", {})
    content = files.get(name, {})
    return content if isinstance(content, dict) else {}


def appendices(pack: MergedPack) -> list[str]:
    """The case type's appendices. Packs have no public accessor yet (foundation request in the brief)."""
    return [str(a["key"]) for a in pack.report_appendices()]


def section_keys(pack: MergedPack) -> list[str]:
    return [str(s["key"]) for s in pack.report_sections()] + appendices(pack)


def writable_keys(pack: MergedPack) -> list[str]:
    """The sections the expert writes in their own words on screen 16."""
    return [k for k in section_keys(pack) if k not in GENERATED]


def own_words(pack: MergedPack, rows: Sequence[tuple[str, str, uuid.UUID | None, bool]]) -> list[int]:
    """Which of a report's paragraphs, as (section, text, question, is a figure), hold the expert's own words: the
    opinions and written sections, without each question's heading line, the line naming the view, a picture's
    caption, or a line with no word in it (a picture that could not be opened prints `[?]`). One rule for the build,
    which says the words will be read, and for the check that reads them."""
    own = set(writable_keys(pack))
    views = {word(pack.language, "opinion_view", view=str(v["label"])) for v in pack.opinion_views()}
    headed: set[uuid.UUID] = set()
    found = []
    for n, (section, text, question, figure) in enumerate(rows):
        if figure or (section == OPINION and text in views):
            continue
        if section == OPINION and question is not None and question not in headed:
            headed.add(question)  # "Question n: ..." is the instructing party's wording
            continue
        if (section == OPINION or section in own) and any(c.isalnum() for c in text):
            found.append(n)
    return found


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


async def ai_tasks_used(conn: AsyncConnection, case_id: uuid.UUID) -> list[ai_calls.AiCallSummary]:
    """`ai_calls.ai_call_summary` for a request, access checked once (`app.report_ai_call_summary`, 0620). The API's
    row-level security on `ai_calls` checks it for every row, which on a long case takes longer than a request may."""
    cur = await conn.execute(
        "select task_id, model_id, region, prompt_version, calls, first_at, last_at"
        " from app.report_ai_call_summary(%s) with ordinality order by ordinality",
        (case_id,),
    )
    return [ai_calls.AiCallSummary(*row) for row in await cur.fetchall()]


async def methodology(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    reads: PageReadLog | None,
    tasks: Callable[[AsyncConnection, uuid.UUID], Awaitable[list[ai_calls.AiCallSummary]]] = ai_calls.ai_call_summary,
) -> Methodology:
    """Pages the named expert has read out of the case's pages (those set aside are counted apart, PV-15), what
    was incomplete about the records, and each AI task's metadata (no content). A request passes `ai_tasks_used`; the
    build's own job reads the table."""
    states = await page_states(conn, case_id)
    pages = {pid for pid, s in states.items() if not s.set_aside}
    read: set[uuid.UUID] = set()
    if reads is not None:
        cur = await conn.execute("select named_expert_id from app.cases where id = %s", (case_id,))
        row = await cur.fetchone()
        if row is not None:
            read = await reads.read_page_ids(conn, case_id, row[0]) & pages
    cur = await conn.execute("select id from app.pages where id = any(%s) and text_source = 'ocr'", (list(pages),))
    scanned = {row[0] for row in await cur.fetchall()}
    return Methodology(
        len(read),
        len(pages),
        await tasks(conn, case_id),
        pages_set_aside=len(states) - len(pages),
        pages_suggested_copies=sum(1 for s in states.values() if s.suggested_copy),
        pages_scanned=len(scanned),
        incomplete=await completeness(conn, case_id, states),
    )


def _day(value: date | datetime, pack: MergedPack) -> str:
    d = value.date() if isinstance(value, datetime) else value
    parts = {"D": f"{d.day:02d}", "M": f"{d.month:02d}", "Y": f"{d.year:04d}"}
    order = pack.date_order.upper()
    return "/".join(parts[c] for c in order if c in parts) if set(order) >= {"D", "M", "Y"} else d.isoformat()


def opinion_clip_refs(opinion: object) -> list[ClipRef]:
    """The clips placed in an opinion's text. Slice E saves them as `clip_refs` next to `citations`; an opinion that
    has no such field (today's) has none."""
    found = getattr(opinion, "clip_refs", None) or []
    return [r if isinstance(r, ClipRef) else ClipRef.model_validate(r) for r in found]


_FIGURE_WORD = re.compile(r"<([a-z]+)>")


def _fill_figure(template: str, **values: object) -> str:
    """The pack's figure wording with its <n>, <caption>, <label> and <page> words filled (in one pass, so the
    expert's own caption is never read as another word)."""
    return _FIGURE_WORD.sub(lambda m: str(values.get(m.group(1), m.group(0))), template)


class _Citer:
    """Turns a saved text into paragraphs: citation markers become page references, and (with `clips`, the usable
    clips of the case by id) a `[[clip:n]]` alone on its line becomes a figure. Figure numbers run on through every
    text rendered by one citer, so through the whole report. A marker that cannot be resolved (or with no `clips` to
    look it up in) is never printed as a marker: it prints `[?]` and is recorded as unresolved, so a signed report
    cannot hold a raw marker."""

    def __init__(
        self,
        style: str,
        citable: Sequence[Fact],
        page_nos: dict[uuid.UUID, int],
        clips: dict[uuid.UUID, ClipRow] | None = None,
        figure_wording: Mapping[str, str] | None = None,
    ) -> None:
        self.style = style
        self.citable = {f.id: f for f in citable}
        self.page_nos = page_nos
        self.clips = clips
        self.figure_wording = figure_wording
        self.next_no = 1
        self.next_figure = 1
        self.unresolved: list[Unresolved] = []

    def render(
        self,
        body: str,
        refs: Sequence[Citation],
        question_id: uuid.UUID | None = None,
        clip_refs: Sequence[ClipRef] = (),
        section: str = "",
    ) -> list[Para]:
        out: list[Para] = []
        for chunk in [c.strip() for c in re.split(r"\n\s*\n", body) if c.strip()]:
            if _CLIP_LINE.search(chunk):
                out.extend(self._with_figures(chunk, refs, question_id, clip_refs, section))
            else:
                out.append(self._para(chunk, refs, question_id))
        return out

    def _with_figures(
        self,
        chunk: str,
        refs: Sequence[Citation],
        question_id: uuid.UUID | None,
        clip_refs: Sequence[ClipRef],
        section: str,
    ) -> list[Para]:
        out: list[Para] = []
        text: list[str] = []

        def flush() -> None:
            if text:
                out.append(self._para("\n".join(text), refs, question_id))
                text.clear()

        for line in chunk.splitlines():
            alone = _CLIP_LINE.fullmatch(line.strip())
            if alone is None:
                if line.strip():
                    text.append(line)
                continue
            flush()
            n = int(alone.group(1))
            ref = clip_refs[n - 1] if 0 < n <= len(clip_refs) else None
            row = self.clips.get(ref.clip_id) if ref is not None and self.clips is not None else None
            if ref is None or row is None:
                self.unresolved.append(Unresolved(section, n, question_id))
                out.append(Para("[?]", question_id, section=section))
                continue
            wording = self.figure_wording
            if wording is None:  # the pack says how a figure is named (rule 11); there is no default in code
                raise ValueError("a figure cannot be printed without the pack's figure wording")
            label = _fill_figure(
                wording["figure_caption"] if ref.caption else wording["figure"],
                n=self.next_figure,
                caption=ref.caption,
            )
            figure = Figure(self.next_figure, row.id, row.page_no, row.sha256, row.page_id, row.region, ref.caption)
            self.next_figure += 1
            out.append(
                Para(
                    _fill_figure(wording["figure_page"], label=label, page=row.page_no),
                    question_id,
                    figure=figure,
                    section=section,
                )
            )
        flush()
        return out

    def _para(self, chunk: str, refs: Sequence[Citation], question_id: uuid.UUID | None) -> Para:
        para = Para(text="", question_id=question_id)

        def replace(match: re.Match[str]) -> str:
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
        return para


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


async def section_clips(conn: AsyncConnection, case_id: uuid.UUID) -> dict[str, list[ClipRef]]:
    """The clips the expert placed in each of their own sections (decision 0040)."""
    cur = await conn.execute("select section, clip_refs from app.report_section_texts where case_id = %s", (case_id,))
    return {str(key): [ClipRef.model_validate(r) for r in refs] for key, refs in await cur.fetchall()}


@dataclass(frozen=True)
class _Writing:
    """The expert's own words as the build reads them, once, so that what is printed and the stored hash of it
    cannot differ."""

    texts: dict[str, tuple[str, list[Citation]]]
    clips: dict[str, list[ClipRef]]
    opinions: list[opinions.OpinionText]

    def sha(self) -> str:
        sections = [
            (key, text, [c.model_dump(mode="json") for c in cites]) for key, (text, cites) in sorted(self.texts.items())
        ]
        clips = [(key, [c.model_dump(mode="json") for c in refs]) for key, refs in sorted(self.clips.items()) if refs]
        said = [
            o.model_dump(mode="json", exclude={"opinion_id", "version"})
            for o in sorted(self.opinions, key=lambda o: str(o.question_id))
        ]
        return hashlib.sha256(json.dumps([sections, clips, said], sort_keys=True).encode()).hexdigest()


async def _writing(conn: AsyncConnection, case_id: uuid.UUID, crypto: CaseCrypto) -> _Writing:
    return _Writing(
        texts=await section_texts(conn, case_id, crypto),
        clips=await section_clips(conn, case_id),
        opinions=await opinions.latest_opinions(conn, case_id, crypto),
    )


async def writing_sha(conn: AsyncConnection, case_id: uuid.UUID, crypto: CaseCrypto) -> str:
    """The hash `assemble` would store now, to compare with the one a draft was built with."""
    return (await _writing(conn, case_id, crypto)).sha()


async def _usable_clips(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    ids: Iterable[uuid.UUID],
    storage: CaseFileStorage,
    crypto: CaseCrypto,
) -> tuple[dict[uuid.UUID, ClipRow], dict[uuid.UUID, ClipImage]]:
    """The clips whose pictures can be opened and still match their hash. Any other prints `[?]`: never a wrong
    picture (decision 0040)."""
    rows = await clip_rows(conn, case_id, ids)
    usable: dict[uuid.UUID, ClipRow] = {}
    pictures: dict[uuid.UUID, ClipImage] = {}
    for clip_id, row in rows.items():
        try:
            pictures[clip_id] = await clip_image(conn, case_id, clip_id, storage=storage, crypto=crypto, row=row)
        except ClipUnavailable:
            continue
        usable[clip_id] = row
    return usable, pictures


async def assemble(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    pack: MergedPack,
    reads: PageReadLog | None,
    crypto: CaseCrypto,
    template: profile.ReportTemplate | None,
    style: str,
    storage: CaseFileStorage | None = None,
    *,
    checks_wording: Callable[[Sequence[str]], Awaitable[bool]] | None = None,
) -> Assembly:
    """`checks_wording`: asked, with the expert's own paragraphs as this draft prints them, whether the software's
    wording check has read them or is to, so the methodology says so from the start and the check itself changes
    nothing that is printed."""
    language = pack.language
    page_nos = usable_pages(await page_states(conn, case_id))  # a citation to any other page is `[?]` (PV-14)
    citable = await citable_facts(conn, case_id, reads, crypto)
    writing = await _writing(conn, case_id, crypto)
    texts = writing.texts
    found = writing.opinions if OPINION in section_keys(pack) else []
    pictures: dict[uuid.UUID, ClipImage] = {}
    usable: dict[uuid.UUID, ClipRow] | None = None
    placed: dict[str, list[ClipRef]] = {}
    if storage is not None:
        placed = writing.clips
        every = [r.clip_id for refs in placed.values() for r in refs]
        every += [r.clip_id for o in found for r in opinion_clip_refs(o)]
        usable, pictures = await _usable_clips(conn, case_id, every, storage, crypto)
    citer = _Citer(style, citable, page_nos, usable, pack.figure_wording())
    front = await _front(conn, case_id, pack, crypto)
    blocks: list[Block] = []
    for key in template_order(section_keys(pack), template):
        if key == OPINION:
            views = {v["code"]: v["label"] for v in pack.opinion_views()}
            paragraphs = _opinions(front.asked, found, citer, language, views)
        elif key == DECLARATIONS:
            blocks.append(Block(key, _declarations(pack, front), locked=True))
            continue
        elif key == METHODOLOGY:
            paragraphs = []  # written once every other block is: it speaks of the words they print
        elif key == CHRONOLOGY:
            paragraphs = _chronology(citable, page_nos, pack, language, style)
        elif key == DOCUMENTS_LIST:
            paragraphs = await _documents(conn, case_id, pack, crypto)
        elif key in texts:
            paragraphs = citer.render(*texts[key], clip_refs=placed.get(key, ()), section=key)
        else:
            paragraphs = []
        blocks.append(Block(key, paragraphs))
    printed = [(b.key, p.text, p.question_id, p.figure is not None) for b in blocks for p in b.paragraphs]
    own = [printed[n][1] for n in own_words(pack, printed)]
    due = bool(own) and checks_wording is not None and await checks_wording(own)
    for block in blocks:
        if block.key == METHODOLOGY:
            found_help = replace(await methodology(conn, case_id, reads), wording_check_due=due)
            block.paragraphs = _methodology(found_help, language)
    scope = await review_scope(conn, case_id, reads, pack)
    if scope is not None:
        blocks.append(Block(REVIEW_SCOPE, scope))
    if style == "paragraph":
        listed = [c for b in blocks for p in b.paragraphs for c in p.cites]
        if listed:
            refs = [Para(word(language, "reference", n=c.cite_no, page=c.page_no)) for c in listed]
            blocks.append(Block(REFERENCES, refs))
    return Assembly(
        style=style,
        language=language,
        blocks=blocks,
        pictures=pictures,
        unresolved=citer.unresolved,
        title=front.title,
        front_matter_sha=front.sha(),
        writing_sha=writing.sha(),
        labels={str(s["key"]): str(s["label"]) for s in [*pack.report_sections(), *pack.report_appendices()]},
    )


async def _title(conn: AsyncConnection, case_id: uuid.UUID, pack: MergedPack, crypto: CaseCrypto) -> list[str]:
    """The title page, from the case and the expert's profile: what is not recorded is left out."""
    language = pack.language
    out: list[str] = []
    cur = await conn.execute("select label from app.cases where id = %s", (case_id,))
    row = await cur.fetchone()
    name = pack_file(pack, "report_sections.yaml").get("report_name")
    if name:
        out.append(f"{name}: {row[0]}" if row and row[0] else str(name))
    number = await court_number(conn, case_id)
    if number:
        out.append(f"{pack.term('court_number')}: {number}")
    parties = await party_names(conn, crypto, case_id)
    if parties:
        out.append(word(language, "title_parties", names="; ".join(parties)))
    current = await instructing_party_contacts(conn, case_id)
    if current:
        to = current[-1]  # the one added last is who instructs now
        out.append(word(language, "title_instructed_by", name=to.name, firm=to.firm))
        if to.reference:
            out.append(word(language, "title_reference", reference=to.reference))
    expert = await profile.named_expert(conn, case_id)
    if expert is not None:
        out.append(word(language, "title_expert", name=expert.full_name))
        if expert.registration_body and expert.registration_number:
            out.append(
                word(language, "title_registration", body=expert.registration_body, number=expert.registration_number)
            )
    return out


async def review_scope_active(conn: AsyncConnection, case_id: uuid.UUID) -> focus.FocusVersion | None:
    """The confirmed focus version the "What I reviewed" appendix is about: only while focused review is on for the
    CASE (`focus.on_for_case`: the `focus_filter` flag for the case's NAMED EXPERT and the choice saved on the case,
    never their account default, whoever asks and in the worker alike) and a confirmed version exists
    (decision 0039); otherwise None and the report is as it always was, whatever an earlier build stored."""
    if not await focus.on_for_case(conn, case_id):
        return None
    return await focus.current_focus_version(conn, case_id)


OpenedPages = Callable[[AsyncConnection, uuid.UUID, uuid.UUID], Awaitable[set[uuid.UUID]]]


async def opened_page_ids(conn: AsyncConnection, case_id: uuid.UUID, person_id: uuid.UUID) -> set[uuid.UUID]:
    """`served_page_ids` for a request, access checked once (`app.report_opened_page_ids`, 0621): the API's row-level
    security on the table checks it again for every page the person opened."""
    cur = await conn.execute("select app.report_opened_page_ids(%s, %s)", (case_id, person_id))
    return {row[0] for row in await cur.fetchall()}


async def review_scope(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    reads: PageReadLog | None,
    pack: MergedPack,
    opened_pages: OpenedPages = served_page_ids,
) -> list[Para] | None:
    """What the expert reviewed, in words: the records read in full, those read through an entry, those opened and
    not read and those not opened (page numbers only), the issues and words used, the spot check, the facts of the
    sort (`scope_facts`: entries to read in full, entries opened, searches, earlier checks) and what the AI did.
    None when the appendix does not apply. It holds the expert's own issue words, which they confirmed, and no record
    text. A request passes `opened_page_ids`; the build's own job reads the table."""
    version = await review_scope_active(conn, case_id)
    if version is None:
        return None
    language = pack.language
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
        served = await opened_pages(conn, case_id, expert)
    full = read - via_entry
    # A page that cannot be read and has no typing is its own kind of page, said as it is: the
    # computer could not read it, nobody typed it in and the expert has not marked it as read (opened or not).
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
    copies = {pid for pid, s in pages.items() if s.suggested_copy}
    if copies:  # the screens list them with the copies, so the report says they are counted here
        out[0] = Para(out[0].text + word(language, "scope_suggested_copies", n=len(copies)))
    terms = await focus.accepted_terms(conn, case_id, version.version)
    for issue in await focus.focus_issues(conn, case_id, version.version):
        used = list(dict.fromkeys(t.term for t in terms if t.issue_id == issue.id))
        if used:
            out.append(Para(word(language, "scope_issue", number=issue.number, text=issue.text, words=", ".join(used))))
        else:
            out.append(Para(word(language, "scope_issue_no_words", number=issue.number, text=issue.text)))
    facts = await scope_facts(
        conn, case_id, version, read=read, opened=read | (served & set(pages)), pages=set(pages), copies=copies
    )
    gone = gone_words(facts, version.version, language)
    software = unread_lines(await software_unread(conn, case_id, version), language)
    out.append(Para(await _spot_check_line(conn, case_id, language, gone)))
    out += [Para(line) for line in fact_lines(facts, pack, software)]
    out.append(Para(word(language, "scope_ai")))
    # `focus_terms.origin` is `pack`, `ai` or `expert`; None for a version confirmed before it was kept. It says where
    # a word came from, not that the expert was shown it or ticked it, so neither does the report (FR-03).
    origins = {t.origin for t in terms}
    out += [
        Para(word(language, key))
        for origin, key in (("pack", "scope_pack_terms"), ("ai", "scope_ai_terms"))
        if origin in origins
    ]
    if opened_unread:
        out.append(Para(word(language, "scope_opened_not_read", pages=page_ranges(opened_unread))))
    if unopened:
        out.append(Para(word(language, "scope_unopened", pages=page_ranges(unopened))))
    if unreadable:
        out.append(Para(word(language, "scope_unreadable", pages=page_ranges(unreadable))))
    if focus_obligations_on():
        page_nos = {pid: s.no for pid, s in states.items()}
        if reads is not None and row is not None:  # those set aside too: a page read stays read
            read = await reads.read_page_ids(conn, case_id, row[0])
        found = await appendix_lines(
            conn,
            case_id,
            pack,
            page_nos=page_nos,
            seen=read | served,
            read=read,
            aside=set(states) - set(pages),
        )
        out += [Para(line) for line in found]
    return out


async def served_screening_appendix(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    reads: PageReadLog | None,
    pack: MergedPack,
    opened_pages: OpenedPages = served_page_ids,
) -> list[str] | None:
    """The screening appendix as it is kept with a version and shown once that version is served
    (`screening_appendix`). Signing stores it, the last moment a version takes new rows, so it says what the sealed
    files say and nothing later changes it. None when there is no such appendix."""
    if not focus_obligations_on() or await review_scope_active(conn, case_id) is None:
        return None
    look = await _pages_and_reads(conn, case_id, reads, opened_pages)
    return await appendix_lines(
        conn, case_id, pack, page_nos=look.numbers, seen=look.seen, read=look.read, aside=look.aside, by_issue=True
    )


async def sign_off_screening(
    conn: AsyncConnection,
    case_id: uuid.UUID,
    reads: PageReadLog | None,
    pack: MergedPack,
    opened_pages: OpenedPages = served_page_ids,
) -> SignOff | None:
    """What the sign-off screen says about the screening; None while there is no screening appendix."""
    if not focus_obligations_on() or await review_scope_active(conn, case_id) is None:
        return None
    look = await _pages_and_reads(conn, case_id, reads, opened_pages)
    return await sign_off(conn, case_id, pack, page_nos=look.numbers, seen=look.seen, aside=look.aside)


@dataclass(frozen=True)
class _Look:
    """Every page's number, the pages set aside, and those the named expert read, and read or opened (`seen`)."""

    numbers: dict[uuid.UUID, int]
    aside: set[uuid.UUID]
    read: set[uuid.UUID]
    seen: set[uuid.UUID]


async def _pages_and_reads(
    conn: AsyncConnection, case_id: uuid.UUID, reads: PageReadLog | None, opened_pages: OpenedPages
) -> _Look:
    states = await page_states(conn, case_id)
    cur = await conn.execute("select named_expert_id from app.cases where id = %s", (case_id,))
    row = await cur.fetchone()
    read: set[uuid.UUID] = set()
    opened: set[uuid.UUID] = set()
    if reads is not None and row is not None:
        read = await reads.read_page_ids(conn, case_id, row[0])
        opened = await opened_pages(conn, case_id, row[0])
    numbers = {pid: s.no for pid, s in states.items()}
    return _Look(numbers, {pid for pid, s in states.items() if s.set_aside}, read, read | opened)


async def _spot_check_line(conn: AsyncConnection, case_id: uuid.UUID, language: str, gone: str) -> str:
    """What the spot check of the not-matched pile says: not yet done, nothing to sample, the whole pile (it was no
    bigger than the sample) or a sample chosen at random. A check smaller than intended says so: the intended
    size counts entries on pages set aside, the pile read here does not. `gone` is the sentence for entries looked at
    that are no longer in the records, empty when there are none."""
    spot = await current_spot_check(conn, case_id)
    if spot is None or not spot.done:
        return word(language, "scope_spot_none")
    in_sight = await pile_in_sight(conn, case_id)
    pile = len(in_sight)
    meant = min(spot.sample_size, await focus.spot_check_intended(conn, case_id))
    smaller = spot.drawn < meant
    aside = smaller and pile < meant  # fewer can be seen than the check was meant to cover: pages were set aside
    intended = counted(language, "entry", meant)
    if spot.drawn == 0:
        if smaller and pile == 0:
            return word(language, "scope_spot_all_aside", intended=intended)
        return word(language, "scope_spot_none" if smaller else "scope_spot_nothing")
    # the whole pile: all that can be seen now, or all there was when a page was set aside after it was looked at
    # (compared by entry: pages read again make new entries, and a pile of the same size may be none of those drawn)
    seen_all = in_sight <= set(spot.entry_ids)
    whole = seen_all and (spot.drawn == pile or (spot.drawn == meant and meant < spot.sample_size))
    # every entry left was looked at, with others now gone: nothing says whether that was once the whole pile
    unsure = bool(gone and in_sight) and seen_all
    key = "scope_spot_short" if aside or (unsure and not whole) else "scope_spot_whole" if whole else "scope_spot"
    line = word(
        language,
        key,
        drawn=counted(language, "entry", spot.drawn),
        relevant=spot.relevant,
        not_relevant=spot.not_relevant,
    )
    if not smaller:
        return line + gone
    return (
        line + gone + word(language, "scope_spot_smaller_aside" if aside else "scope_spot_smaller", intended=intended)
    )


def _opinions(
    questions_asked: Sequence[questions.Question],
    found: Sequence[opinions.OpinionText],
    citer: _Citer,
    language: str,
    views: Mapping[str, str],
) -> list[Para]:
    asked = {q.id: q for q in questions_asked}
    out: list[Para] = []
    for opinion in found:
        question = asked.get(opinion.question_id)
        if question is None:
            continue
        out.append(Para(f"{word(language, 'question', n=question.number)}: {question.wording}", question.id))
        if opinion.view and opinion.view in views:  # the view the expert chose, in the pack's words
            out.append(Para(word(language, "opinion_view", view=views[opinion.view]), question.id))
        out.extend(
            citer.render(
                opinion.body, opinion.citations, question.id, clip_refs=opinion_clip_refs(opinion), section=OPINION
            )
        )
    return out


async def _conflicts(conn: AsyncConnection, case_id: uuid.UUID, pack: MergedPack, crypto: CaseCrypto) -> list[Para]:
    """The report's conflicts section under the pack's heading: the statement the expert was shown and declared
    (screen 05; R6-02), with what they disclosed. Nothing until it is declared,
    or once an answer has changed since: the final check then asks for it again."""
    declared = await profile.conflict_declaration(conn, case_id)
    if declared is None or declared.out_of_date:
        return []
    conflicts, wording = pack.conflicts(), pack.conflicts_wording()
    opening = conflicts["statement"][declared.outcome]
    out = [Para(wording["heading"]), Para(" ".join(str(opening).split()))]
    if declared.outcome == "disclosed":
        asked = {str(q["key"]): str(q["text"]) for q in conflicts["questions"]}
        for answer in declared.answers:
            if answer.answer != "yes":
                continue
            if answer.detail is None:
                said = asked.get(answer.question_key, "")
            else:
                raw = await crypto.decrypt(conn, case_id, answer.detail, purpose=CONFLICT_DETAIL_PURPOSE)
                said = raw.decode()
            if said.strip():
                out.append(Para(" ".join(said.split())))
    return out


@dataclass(frozen=True)
class _Front:
    """What the build prints from outside the report's own text, read once so that what is printed and the stored
    hash of it cannot differ."""

    title: list[str]
    conflicts: list[Para]
    added: list[Para]  # what the expert added to the declaration
    asked: list[questions.Question]

    def sha(self) -> str:
        """The court's wording is not in it (a corrected declaration has its own acknowledgement, F34). The
        expert's printed name is: signing stamps the name as it is then, so a change asks for the check again. So
        are the questions: a removed or renumbered one makes the draft out of date."""
        lines = [
            self.title,
            [p.text for p in self.conflicts],
            [p.text for p in self.added],
            [(str(q.id), q.number, q.wording) for q in self.asked],
        ]
        return hashlib.sha256(json.dumps(lines).encode()).hexdigest()


async def _front(conn: AsyncConnection, case_id: uuid.UUID, pack: MergedPack, crypto: CaseCrypto) -> _Front:
    return _Front(
        title=await _title(conn, case_id, pack, crypto),
        conflicts=await _conflicts(conn, case_id, pack, crypto),
        added=[Para(" ".join(a.text.split())) for a in await profile.declarations(conn, case_id) if a.text],
        asked=await questions.confirmed_questions(conn, case_id),
    )


async def front_matter_sha(conn: AsyncConnection, case_id: uuid.UUID, pack: MergedPack, crypto: CaseCrypto) -> str:
    """The hash `assemble` would store now, to compare with the one a draft was built with."""
    return (await _front(conn, case_id, pack, crypto)).sha()


def builder_version(pack: MergedPack) -> str:
    """A marker of the wording and layout a draft is built with, to tell an older draft from today's (FR-08)."""
    parts = [
        BUILD_FORMAT,
        wording(pack.language),
        [[str(s["key"]), str(s["label"])] for s in [*pack.report_sections(), *pack.report_appendices()]],
        [str(d["text"]) for d in pack.declarations()],
        pack.figure_wording(),
        pack.opinion_views(),
        pack.date_order,  # how the chronology and the documents list print a date
    ]
    return hashlib.sha256(json.dumps(parts, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:32]


def _declarations(pack: MergedPack, front: _Front) -> list[Para]:
    """The court's wording first, then the conflicts statement, then what the expert added."""
    out: list[Para] = []
    for declaration in pack.declarations():
        out.extend(Para(" ".join(c.split())) for c in re.split(r"\n\s*\n", declaration["text"]) if c.strip())
    return [*out, *front.conflicts, *front.added]


def _methodology(found: Methodology, language: str) -> list[Para]:
    out = [Para(word(language, "pages_read", read=found.pages_read, total=found.pages_total))]
    if found.pages_set_aside:
        out.append(Para(word(language, "pages_set_aside", n=found.pages_set_aside)))
    if found.pages_suggested_copies:
        out.append(Para(word(language, "pages_suggested_copies", n=found.pages_suggested_copies)))
    gaps = found.incomplete
    if gaps.untyped:
        out.append(Para(word(language, "incomplete_unreadable", n=len(gaps.untyped))))
    if gaps.processing_open:
        out.append(Para(word(language, "incomplete_processing")))
    if gaps.shortfall:
        out.append(Para(word(language, "incomplete_shortfall", n=gaps.shortfall)))
    out += [Para(text) for text in method_help.sentences(found, language)]
    if not found.tasks and not found.wording_check_due:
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
        value = " ".join((f.value or "").split())
        value = _without_leading_date(value, f.event_date, pack) if f.event_date is not None else value
        page = f"[p.{page_nos[f.page_id]}]" if style == "page" else f"(p.{page_nos[f.page_id]})"
        text = f"{lead}{value} {page}"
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


def _without_leading_date(value: str, on: date, pack: MergedPack) -> str:
    """The words without the entry's own date at their start: the line already begins with it (A-13). A minus sign
    stays with its number, and a date that opens a range stays with the range (R4-03)."""
    found = LEADING_DATE.match(value)
    if found is None:
        return value
    # A two-figure year counts as this entry's own year; the core reader takes four figures only.
    written = re.sub(rf"(?<=[./\s-]){on.year % 100:02d}$", str(on.year), found[1])
    if read_whole_date(written, pack) != on:
        return value
    rest = value[found.end() :].lstrip(_AFTER_DATE)
    dash = _DASH.match(rest)
    if dash is None:
        return rest
    after = rest[dash.end() :]
    if LEADING_DATE.match(after) or (dash[1] and after[:1].isdigit()):
        return value  # a range, or a number standing apart from its sign: nothing is taken off
    return after if dash[1] else rest  # a dash with no space after it is a minus sign, and is kept


async def _documents(conn: AsyncConnection, case_id: uuid.UUID, pack: MergedPack, crypto: CaseCrypto) -> list[Para]:
    """The records files with their page numbers, then each instruction (the letter by its file name)."""
    language = pack.language
    cur = await conn.execute(
        "select d.filename, min(p.bundle_page_no), max(p.bundle_page_no) from app.documents d"
        " join app.pages p on p.document_id = d.id"
        " where d.bundle_id = (select bundle_id from app.cases where id = %s) and p.duplicate_of_page_id is null"
        " group by d.id, d.filename order by min(p.bundle_page_no)",
        (case_id,),
    )
    rows: list[Any] = await cur.fetchall()
    out = [Para(word(language, "document", name=name, first=first, last=last)) for name, first, last in rows]
    for request in await instructing_party_requests(conn, case_id, crypto):
        received = _day(request.received_on, pack) if request.received_on else None
        name = None
        if request.document_id is not None:
            cur = await conn.execute("select filename from app.documents where id = %s", (request.document_id,))
            found = await cur.fetchone()
            name = str(found[0]) if found else None
        kind = "instruction_other" if name is None else "instruction_document"
        if received is None:
            kind += "_undated"
        out.append(Para(word(language, kind, name=name or "", date=received or "")))
    return out
