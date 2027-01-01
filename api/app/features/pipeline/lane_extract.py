"""Extraction through the model lanes (decision 0049): what `_extract` does with `PIPELINE_LANES=1`.

For each page: lane 0 (is it empty?), then the first lane pointing at words, the recall sweep, the checks, the router,
the next lane where a check or a second look asks for it, and a merge that never loses a fact. A page is stored once
its last lane has answered, in its group's one transaction, keyed (page, stage, stage version): reading it again at the
same version changes nothing, and a fact already held is never written over. Logs and reports hold counts, codes, ids
and word ids only (rule 6)."""

from __future__ import annotations

import io
import json
import logging
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any

from PIL import Image, ImageDraw

from app.core.ai import mask, pii, provenance
from app.core.ai.answers import page_subject
from app.core.ai.bedrock import ModelRequestRefused
from app.core.ai.kit import InvalidOutput, OutputTruncated
from app.core.ai.ocr import OcrWord
from app.core.config import pipeline_progressive_ready
from app.core.contracts import page_states
from app.core.errors import ProcessingPaused
from app.core.jobs import JobContext
from app.core.packs import MergedPack
from app.features.pipeline import (
    asking,
    coverage,
    dates,
    extract,
    lane_rules,
    lane_zero,
    lanes,
    merge,
    occurrences,
    paths,
    point,
    repo,
    service,
    steplog,
    sweep,
    sweep_ask,
    words,
)
from app.features.pipeline.batches import BatchRunClosed
from app.features.pipeline.lane_types import (
    Candidate,
    FieldValue,
    Occurrence,
    PageWord,
    PointedFact,
    UnresolvedRegion,
)

logger = logging.getLogger(__name__)

STAGE = "extract"
FAILED_STAGE = "extract_failed"
STAGE_VERSION = 1  # a new one reads the page again beside what is held
NO_MODEL = "none"  # lane 0
_INK = 160  # a grey level below this is a mark
_MAX_STRAY_PIXELS = 20  # more marks than this outside the words and the page is not empty
_BOX_PAD = 6


def look_at(
    picture: bytes | None, polygons: Sequence[Sequence[float]], size: tuple[float, float] | None
) -> tuple[bool | None, bool]:
    """(`image_blank`, `ink_outside_words`) from the page's picture. When it cannot be told: (None, True), which
    keeps the page out of lane 0."""
    if picture is None or size is None or size[0] <= 0:
        return None, True
    try:
        grey = Image.open(io.BytesIO(picture)).convert("L")
    except Exception:  # noqa: BLE001 - any picture we cannot open is one we cannot judge
        return None, True
    marked = sum(grey.histogram()[:_INK])
    scale = grey.width / size[0]
    draw = ImageDraw.Draw(grey)
    for polygon in polygons:
        xs, ys = [x * scale for x in polygon[0::2]], [y * scale for y in polygon[1::2]]
        draw.rectangle((min(xs) - _BOX_PAD, min(ys) - _BOX_PAD, max(xs) + _BOX_PAD, max(ys) + _BOX_PAD), fill=255)
    return marked == 0, sum(grey.histogram()[:_INK]) > _MAX_STRAY_PIXELS


def masked_picture(
    picture: bytes | None,
    page_words: Sequence[OcrWord],
    size: tuple[float, float] | None,
    spans: Sequence[pii.Span],
    names: Sequence[str],
    pack: MergedPack | None,
) -> mask.MaskedImage | None:
    """The page's picture for lane 3, or None when the masking is not sure: then it is not sent (rule 7)."""
    if picture is None or size is None:
        return None
    try:
        return mask.mask_page(picture, page_words, size, spans, names=names, pack=pack)
    except mask.MaskUnsafe:
        return None


# --- one page's work ---------------------------------------------------------------------------------


@dataclass
class _Flags:
    refused: bool = False
    truncated: bool = False
    schema_invalid: bool = False
    provider_failed: bool = False


@dataclass
class _Page:
    page_id: uuid.UUID
    page_no: int
    loaded: Any  # service._LoadedPage
    words: list[PageWord]
    found: tuple[Occurrence, ...]
    sent: str  # the marked page text, as shown, without the previous page's header
    plain: str  # the same without marks
    header: str
    identifiers: list[pii.Span]
    handwriting: bool
    named: frozenset[str] = frozenset()  # the words that print a name of the case
    facts: tuple[PointedFact, ...] = ()
    duplicates: tuple[tuple[int, int], ...] = ()
    answers: list[dict[str, Any]] = field(default_factory=list)  # each lane's answer, names put back, facts left out
    entries: list[tuple[list[Any], int]] = field(
        default_factory=list
    )  # beside `answers`: its entries, and how many refused
    asked: list[tuple[tuple[Candidate, ...], tuple[UnresolvedRegion, ...]]] = field(default_factory=list)
    models: dict[str, str] = field(default_factory=dict)  # answer id -> model id
    report: list[dict[str, Any]] = field(default_factory=list)
    flags: dict[int, _Flags] = field(default_factory=dict)
    last_refused: int = 0
    last_codes: tuple[str, ...] = ()  # why, beside `last_refused`
    stop: bool = False
    empty: bool = False  # lane 0
    held: bool = False  # already stored at this stage version: no model is asked

    @property
    def unread(self) -> bool:
        """Its words were never read: nothing is stored that would stand in the way of a later reading."""
        return bool(self.loaded.read_failure) or not (self.loaded.stored or self.empty)

    @property
    def unanswered(self) -> bool:
        """It has words, and neither a model's answer nor an earlier stored result accounts for them."""
        return bool(self.loaded.stored) and not (self.answers or self.empty or self.held)

    @property
    def failed(self) -> bool:
        """No reader could account for its words."""
        return (bool(self.report) or self.unanswered) and not self.answers

    @property
    def order(self) -> dict[str, int]:
        return {w.word_id: n for n, w in enumerate(self.words)}

    @property
    def lane_reached(self) -> int:
        return int(self.report[-1]["lane"]) if self.report else 0

    def flag(self, lane: int) -> _Flags:
        return self.flags.setdefault(lane, _Flags())


# --- the run ------------------------------------------------------------------------------------------


class _Run:
    def __init__(self, ctx: JobContext, services: Any, pack: MergedPack, who: Any, received: date, scope: Any) -> None:
        self.ctx, self.services, self.pack, self.who, self.received, self.scope = (
            ctx,
            services,
            pack,
            who,
            received,
            scope,
        )
        self.kit = services.kit
        self.config = self.kit.settings.lanes
        self.rules = lane_rules.adapt(pack.extraction_rules())
        self.date_of = merge.date_reader(pack)
        self.calls = service._shared(service._sort_calls, self.kit, self.kit.primary_limits.concurrency)
        steplog.tap_usage(self.kit)
        self.paused: ProcessingPaused | None = None  # once set, answers are judged and nothing new is asked

    def size_of(self, lane: int) -> int:
        """Whole pages in one call, within the lane's output allowance."""
        limits = self.kit.primary_limits
        size = extract.pages_per_call(self.kit.settings.extraction_batch_size, limits.pages_per_call)
        return max(1, min(size, int(self.config.lanes[lane].max_tokens_batch) // extract.PAGE_OUTPUT_TOKENS))

    async def load(self, page_id: uuid.UUID, page_no: int) -> _Page:
        loaded = await service._load_page(self.ctx, self.services, self.pack, self.who, page_id)
        async with self.ctx.transaction() as conn:
            confidence = await repo.word_confidences(conn, page_id)
        found = [
            PageWord(
                w.word_id, loaded.texts[w.word_id], tuple(w.polygon), confidence.get(w.word_id), w.handwritten, w.struck
            )
            for w in loaded.stored
        ]
        segments = occurrences.segment(found, self.rules.clause_splitters)
        handwritten = sum(w.handwritten for w in found)
        names = [s for s in loaded.spans if s.kind == pii.NAME]
        return _Page(
            page_id,
            page_no,
            loaded,
            found,
            segments,
            sent=point.page_text(loaded.ordered, loaded.stripped, segments) if found else "",
            plain=extract.page_text(loaded.ordered, loaded.stripped) if found else "",
            header=loaded.header if found else loaded.text,
            identifiers=loaded.spans,
            handwriting=bool(found) and handwritten / len(found) >= words.HANDWRITTEN_SHARE,
            named=frozenset(point.covered(found, names)),
        )

    async def picture(self, page: _Page) -> bytes | None:
        try:
            async with self.ctx.transaction() as conn:
                cur = await conn.execute("select image_path from app.pages where id = %s", (page.page_id,))
                row = await cur.fetchone()
                if row is None or row[0] is None:
                    return None
                sealed = await self.services.storage.get(row[0])
                return bytes(await self.services.crypto.decrypt(conn, self.ctx.case_id, sealed, purpose=row[0]))
        except Exception as exc:  # noqa: BLE001 - a page we cannot look at is read by a model; class name only
            logger.warning("page picture not read page=%d error=%s", page.page_no, type(exc).__name__)
            return None

    async def is_empty(self, page: _Page) -> bool:
        if page.loaded.read_failure:
            return False
        # Decided on the words first: the picture is only opened for a page that could be empty.
        if not lane_zero.is_empty(page.words, lane_zero.PageLook(self.rules, image_blank=True)):
            return False
        polygons = [w.polygon or () for w in page.words]
        blank, ink = look_at(await self.picture(page), polygons, page.loaded.size)
        return lane_zero.is_empty(page.words, lane_zero.PageLook(self.rules, blank, ink))

    # --- asking -------------------------------------------------------------------------------------

    async def send(self, task: Any, text: str, subject: str) -> dict[str, Any]:
        async with self.calls:
            answer: dict[str, Any] = await self.kit.run_detached(
                self.ctx.database,
                self.ctx.case_id,
                task,
                pack=self.pack,
                text=text,
                names=self.who.names,
                dates_of_birth=self.who.dates_of_birth,
                subject=subject,
                job_id=self.ctx.job_id,
            )
        return answer

    def page_task(self, lane: int, part: Sequence[_Page], max_tokens: int) -> Any:
        handwriting = any(p.handwriting for p in part)
        task = point.task_for(self.pack, max_tokens, self.rules, handwriting=handwriting)
        return replace(task, model=f"lane{lane}")

    async def ask_pages(
        self, lane: int, pages: Sequence[_Page], usage: Any, answered: dict[int, Mapping[str, Any]]
    ) -> dict[int, Mapping[str, Any]]:
        """The lane's answer for each page that got one. A cut-off group splits; why a lone page got none is kept.
        Each answer is also put in `answered` as it arrives, so it is not lost when a later ask pauses."""
        by_no = {p.page_no: p for p in pages}
        config = self.config.lanes[lane]

        async def ask(group: Sequence[tuple[uuid.UUID, int]]) -> Mapping[str, Any] | None:
            part = [by_no[no] for _, no in group]
            usage.asked(len(part))
            text = extract.batch_text([(p.page_no, p.header + p.sent) for p in part])
            subject = (
                part[0].loaded.subject
                if len(part) == 1
                else page_subject((str(p.page_no), p.loaded.subject) for p in part)
            )
            lone = part[0].flag(lane) if len(part) == 1 else None
            try:
                try:
                    output = await self.send(self.page_task(lane, part, config.max_tokens_batch), text, subject)
                except OutputTruncated:
                    if lone is None or config.max_tokens_retry <= config.max_tokens_batch:
                        raise
                    output = await self.send(self.page_task(lane, part, config.max_tokens_retry), text, subject)
                for no in extract.pages_of(output).keys() & {p.page_no for p in part}:
                    by_no[no].flags.pop(lane, None)  # an earlier ask of it that failed no longer counts
                return output
            except OutputTruncated:
                if lone is not None:
                    lone.truncated = True
                raise
            except InvalidOutput:
                if lone is not None:
                    lone.schema_invalid = True
            except ModelRequestRefused:
                if lone is not None:
                    lone.refused = True
            except (ProcessingPaused, BatchRunClosed):
                raise
            except Exception as exc:  # noqa: BLE001 - the page fails, not its neighbours; class name only
                logger.warning("lane call failed lane=%d pages=%d error=%s", lane, len(part), type(exc).__name__)
                if lone is not None:
                    lone.provider_failed = True
            return None

        size = self.size_of(lane)
        group = [(p.page_id, p.page_no) for p in pages]
        found: dict[int, Mapping[str, Any]] = {}
        for i in range(0, len(group), size):
            found.update(await asking.answer_group(group[i : i + size], ask, lambda page, answer: False, answered))
        return found

    async def ask_picture(self, lane: int, page: _Page) -> Mapping[str, Any] | None:
        """Lane 3: the masked picture of one page, or nothing."""
        run_image = getattr(self.kit, "run_image_detached", None)
        if run_image is None:
            return None
        raw = [
            OcrWord(w.word_id, w.text, w.polygon or (), w.confidence or 0.0, w.handwritten, w.struck)
            for w in page.words
        ]
        masked = masked_picture(
            await self.picture(page), raw, page.loaded.size, page.identifiers, self.who.names, self.pack
        )
        if masked is None:
            return None
        task = self.page_task(lane, [page], self.config.lanes[lane].max_tokens_batch)
        try:
            async with self.calls:
                output = await run_image(
                    self.ctx.database,
                    self.ctx.case_id,
                    task,
                    masked,
                    pack=self.pack,
                    text=extract.batch_text([(page.page_no, page.header + page.sent)]),
                    names=self.who.names,
                    dates_of_birth=self.who.dates_of_birth,
                    subject=page.loaded.subject,
                    job_id=self.ctx.job_id,
                )
        except (ProcessingPaused, BatchRunClosed):
            raise
        except Exception as exc:  # noqa: BLE001 - class name only
            logger.warning("picture call failed page=%d error=%s", page.page_no, type(exc).__name__)
            page.flag(lane).provider_failed = True
            return None
        return extract.pages_of(output).get(page.page_no)

    async def ask_regions(
        self, lane: int, page: _Page, found: Sequence[Candidate]
    ) -> tuple[sweep_ask.SweepAnswer, tuple[Candidate, ...]]:
        """The sweep's question (T-07s), every candidate in some batch, and the candidates that were put to the
        model: a pause ends the asking and keeps what was answered. An unusable answer leaves its regions not
        asked."""
        task = replace(sweep_ask.task_for(self.pack, self.config.lanes[lane].max_tokens_sweep), model=f"lane{lane}")
        pointed: list[sweep_ask.PointedAnswer] = []
        unresolved: list[UnresolvedRegion] = []
        asked: list[Candidate] = []
        refused = 0
        unknown: list[sweep_ask.UnknownCitation] = []
        for batch in sweep.batches(found, self.config.sweep_batch_regions):
            text = sweep_ask.question(batch, page.plain)
            output = None
            try:
                output = await self.send(task, text, page.loaded.subject)
            except ProcessingPaused as paused:
                self.paused = paused
                break
            except BatchRunClosed:
                raise
            except Exception as exc:  # noqa: BLE001 - the regions stay open; class name only
                logger.warning("region call failed lane=%d page=%d error=%s", lane, page.page_no, type(exc).__name__)
            asked += batch
            answer = sweep_ask.read_answer(output, batch, page.words, self.pack)
            pointed += answer.pointed
            unresolved += answer.unresolved
            refused += answer.refused
            unknown += answer.unknown
        return sweep_ask.SweepAnswer(tuple(pointed), tuple(unresolved), refused, tuple(unknown)), tuple(asked)

    # --- reading an answer --------------------------------------------------------------------------

    def read(self, page: _Page, answer: Mapping[str, Any], lane: int) -> tuple[str, point.PointResult]:
        answer_id = str(uuid.uuid4())
        page.models[answer_id] = self.config.lanes[lane].model_id
        result = point.read_page(
            answer,
            page.words,
            page.found,
            self.pack,
            self.rules,
            answer_id,
            handwriting=page.handwriting,
            sent=page.sent,
            identifiers=page.identifiers,
        )
        if page.named:
            kept = (_without_names(fact, page.named, self.rules) for fact in result.facts)
            result = replace(
                result,
                facts=tuple(fact for fact in kept if fact is not None),
                offered=tuple(_named_count(o, page.named, self.rules) for o in result.offered),
            )
        return answer_id, result

    def add(self, page: _Page, facts: Sequence[PointedFact]) -> None:
        merged = merge.merge_page([page.facts, facts], self.rules, page.order, self.date_of)
        page.facts, page.duplicates = merged.facts, merged.possible_duplicates

    def pointed_page(self, page: _Page, answer: sweep_ask.SweepAnswer) -> dict[str, Any]:
        """The sweep's pointed answers in the page answer's shape, each anchor read as the row, line or clause
        that holds the word it names."""
        where = {i: o.occurrence_id for o in page.found for i in o.word_ids}
        return {
            "facts": [
                {
                    "kind": p.kind,
                    "clinician_role": None,
                    "entry_anchor": where.get(p.entry_anchor, p.entry_anchor),
                    "record_anchor": where.get(p.record_anchor, p.record_anchor),
                    "fields": [{"name": name, "word_ids": list(ids)} for name, ids in p.fields],
                }
                for p in answer.pointed
            ]
        }

    async def lane_on(self, lane: int, page: _Page, raw: Mapping[str, Any] | None) -> lanes.Decision:
        """One lane's answer for one page: read, merged, swept and judged."""
        own = ""  # the page answer's ID
        flags = page.flag(lane)
        if raw is None and not (flags.truncated or flags.refused or flags.provider_failed):
            flags.schema_invalid = True
        result: point.PointResult | None = None
        raised: tuple[Candidate, ...] = ()
        left: tuple[UnresolvedRegion, ...] = ()
        asked: tuple[Candidate, ...] = ()
        swept_ids: list[str] = []
        codes: dict[str, None] = {}
        tally: list[point.Offered] = []  # each fact the lane offered, once
        entries: list[Any] | None = None
        if raw is not None:
            page.answers.append(page.loaded.masked.restore({**raw, "facts": []}))
            page.entries.append(self.entries(page, page.answers[-1]))
            entries = page.entries[-1][0]
            own, result = self.read(page, raw, lane)
            codes.update(dict.fromkeys(result.codes))
            tally = list(result.offered)
            first = result.offered
            self.add(page, result.facts)
            raised = sweep.candidates(page.words, page.found, page.facts, self.pack, self.rules)
            unsettled = tuple(c for c in raised if not _said_empty(page, c))  # what is settled stays settled
            # Lane 3 takes only a picture, so no text question is put to it; nor to any lane once paused.
            if lane == lanes.PICTURE_LANE or (raised and self.paused):
                asked = unsettled
                left = _not_asked(asked)
            elif raised:
                async with steplog.timed_step(self.ctx, "sweep") as step:
                    step.batch_pages = 1
                    answer, put = await self.ask_regions(lane, page, raised)
                asked = tuple(c for c in raised if c in put or c in unsettled)
                if answer.pointed:
                    answer_id, swept = self.read(page, self.pointed_page(page, answer), lane)
                    codes.update(dict.fromkeys(swept.codes))
                    _tally(tally, swept.offered)
                    swept_ids = [answer_id] if swept.facts else []
                    self.add(page, swept.facts)
                codes.update(dict.fromkeys(u.code for u in answer.unknown))
                where = {i: o.occurrence_id for o in page.found for i in o.word_ids}
                unusable = [_unusable(u, where, self.pack, self.rules) for u in answer.unknown]
                right = [o for o in first if o.sound]  # the page answer had these: a made-up word is a fault beside it
                made_up = [
                    u
                    for u, a in zip(unusable, answer.unknown, strict=True)
                    if any(not a.word_ids.issuperset(cited) for _, cited in a.fields)
                ]
                beside = [u for u in made_up if any(_overlap(o, u) for o in right)]
                _tally(tally, [u for u in unusable if u not in beside])
                tally += beside
                left = sweep_ask.still_open(put, answer, page.words, page.found, page.facts, self.pack, self.rules)
                left += _not_asked([c for c in asked if c not in put])
        else:  # with no answer the page's own words still say what may be on it
            raised = sweep.candidates(page.words, page.found, page.facts, self.pack, self.rules)
        open_regions = [r for r in left if r.reason != "no_fact"]
        page.asked.append((asked, left))
        if result:  # a lane with no answer leaves what the last one refused
            page.last_refused, page.last_codes = result.refused, tuple(codes)
        kept = [{"word_ids": f.word_ids} for f in page.facts]
        # Counted by whose reading a record is, not by how many more there are: a faulted one may have given way.
        # A record an earlier lane also read is not this lane's find.
        mine = {own, *swept_ids}
        shown_by = [f.answer_ids[0] for f in page.facts if mine.issuperset(f.answer_ids)]
        recovered = sum(a in swept_ids for a in shown_by)
        outcome = lanes.LaneOutcome(
            lane=lane,
            facts_sound=sum(o.sound for o in tally),
            facts_faulted=sum(not o.sound for o in tally),
            coverage_reason=(
                coverage.reason_for(ordered=page.loaded.ordered, struck=page.loaded.struck, kept=kept, entries=entries)
                if result
                else None
            ),
            entry_share=coverage.entry_coverage(
                ordered=page.loaded.ordered, struck=page.loaded.struck, entries=entries or []
            ),
            unresolved_regions=len(open_regions),
            candidates=len(raised),
            candidate_kinds=frozenset(k for c in raised for k in c.kinds),
            fact_kinds=frozenset(f.kind for f in page.facts),
            page_refused=flags.refused,
            truncated=flags.truncated,
            schema_invalid=flags.schema_invalid,
            provider_failed=flags.provider_failed,
            handwriting=page.handwriting,
        )
        sampler = lanes.HashSampler(str(self.ctx.case_id), str(page.page_id), str(STAGE_VERSION))
        decision = lanes.decide(outcome, self.config, self.rules, sampler)
        why = [r.code for r in decision.reasons]
        if flags.refused and "refused_with_candidates" not in why:
            why.append("refused")  # kept even where the router accepts: a refused second look says nothing
        page.report.append(
            {
                "lane": lane,
                "action": decision.action,
                "reasons": why,
                "groups": sorted({r.group for r in decision.reasons}),
                "facts": len(page.facts),
                "added": len(shown_by),
                "regions_raised": len(raised),
                "regions_open": len(open_regions),
                "sweep_recovered": recovered,
                "sweep_answer_ids": swept_ids,
                "flagged": list(dict.fromkeys(w for c in raised for w in c.word_ids)),
            }
        )
        page.stop = decision.action == "stop"
        return decision

    def entries(self, page: _Page, answer: Mapping[str, Any]) -> tuple[list[Any], int]:
        lines = dates.line_numbers([(w.word_id, w.polygon or ()) for w in page.words])
        return service._entries_of(
            answer,
            page.loaded.ordered,
            page.loaded.struck,
            self.pack,
            self.who.dates_of_birth,
            lines,
            self.received,
        )

    def regions(self, page: _Page) -> list[tuple[list[str], str]]:
        """The regions to keep: the last question about a part governs, except that `no_fact` stands only if every
        lane asked about it refused it (`merge.regions`). Nothing now cited by a fact is kept."""
        if not page.asked:
            return []
        uncovered = {
            w for c in sweep.candidates(page.words, page.found, page.facts, self.pack, self.rules) for w in c.word_ids
        }
        kept: list[UnresolvedRegion] = []
        later: set[str] = set()
        for number, (asked, left) in reversed(list(enumerate(page.asked))):
            for region in left:
                if later.intersection(region.word_ids):
                    continue
                if region.reason == "no_fact":
                    earlier = [
                        r
                        for _, before in page.asked[:number]
                        for r in before
                        if r.reason != "no_fact" and set(r.word_ids) & set(region.word_ids)
                    ]
                    region = replace(region, reason=earlier[-1].reason) if earlier else region
                kept.append(region)
            later.update(w for c in asked for w in c.word_ids)
        out = merge.regions([kept])
        return [
            (
                list(r.word_ids),
                "unresolved_after_escalation" if page.stop and r.reason == "not_asked" else r.reason,
            )
            for r in out
            if uncovered.intersection(r.word_ids)
        ]

    # --- storing ------------------------------------------------------------------------------------

    def heading(self, page: _Page) -> bool:
        """Whether the page's first row reads as a heading (a date, a colon or capitals)."""
        if not page.found:
            return False
        first = page.found[0]
        opening = [(w.word_id, w.text) for w in page.words if w.word_id in first.word_ids]
        texts = [t for _, t in opening]
        return bool(
            dates.find(opening, self.pack) or dates.month_dates(texts, self.pack) or sweep.marked_heading(texts)
        )

    async def link(self) -> None:
        """A fact carried over a page break takes that entry's anchor, only when there is one single link. Worked out
        again from the stored rows each time, in page order, so neither the order pages were read in, a failure part
        way nor a new reading of the page before makes a difference. A page-batch child links within its own range
        (the write guard); the links between two batches are made once every batch has finished. Each page has its own
        transaction, and only suggested facts change."""
        first, last = (None, None) if self.scope is None else (self.scope.first_page_no, self.scope.last_page_no)
        async with self.ctx.transaction() as conn:
            targets = await repo.linkable_pages(conn, self.ctx.case_id, first=first, last=last)
        for page_id, page_no, held in targets:
            heading = held and self.heading(await self.load(page_id, page_no))
            await self.link_page(page_id, heading)

    async def link_page(self, page_id: uuid.UUID, heading: bool) -> None:
        """The facts of the page's opening entry continue the last entry of the page before, or have their own."""
        async with self.ctx.transaction() as conn:
            await page_states.lock_bundle_revisions(conn)
            if self.scope is not None and not await service._may_write(conn, self.scope, page_id):
                return
            before = await repo.previous_page_facts(conn, self.ctx.case_id, page_id)
            top = [
                (fact_id, fact)
                for fact_id, fact in await repo.anchored_facts(conn, self.ctx.case_id, page_id)
                if fact.opening_anchor
            ]
            links: tuple[tuple[int, int], ...] = ()
            end = ""
            if before:
                # The page's own last entry: word IDs are each page's own, so where the facts stand on it decides.
                end = max(before, key=lambda fact: max(map(_position, fact.word_ids), default=0)).entry_anchor or ""
                previous = [_held_as_pointed(f) for f in before if f.entry_anchor == end]
                links = merge.continues(
                    previous,
                    [replace(_held_as_pointed(f), entry_anchor=end) for _, f in top],
                    heading,
                    self.date_of,
                )
            anchors: dict[str, list[uuid.UUID]] = {}
            for j, (fact_id, fact) in enumerate(top):
                single = sum(1 for _, after in links if after == j) == 1
                anchors.setdefault(end if single else str(fact.opening_anchor), []).append(fact_id)
            changed = [await repo.set_entry_anchor(conn, ids, anchor) for anchor, ids in anchors.items()]
            if any(changed):
                await page_states.record_revision(conn, self.ctx.case_id)

    def already_held(
        self,
        fact: PointedFact,
        held: Sequence[repo.HeldFact],
        texts: Mapping[str, str],
        matched: set[int],
        subsets: bool = True,
    ) -> bool:
        """A fact the case holds is left exactly as it is: the same record is not written beside it, nor is a new
        reading of the words of one the expert has checked, changed or refused. Word IDs are only compared where the
        held fact's still belong to this reading; one from another reading is matched by its values, each standing
        for one new fact (`matched`): exactly, or, for a verified or edited one and with `subsets`, by an answer that
        only adds fields. A refusal stands only for exactly what was refused."""
        cited = set(fact.word_ids)
        gone: list[tuple[int, repo.HeldFact]] = []
        for n, old in enumerate(held):
            if old.kind != fact.kind:
                continue
            if not _of_this_reading(old, texts):
                gone.append((n, old))
                continue
            theirs = set(old.word_ids)
            if not cited & theirs:
                continue
            if old.occurrence_id is None:
                return True  # read by the one-call path
            if old.status == "rejected":
                if _values({k: f.value for k, f in fact.fields.items()}) == _values(old.fields):
                    return True
                continue
            if merge.same_record(_held_as_pointed(old), fact, self.rules, self.date_of):
                return True
            if old.status != "suggested":
                if old.occurrence_id == fact.occurrence_id or cited <= theirs or theirs <= cited:
                    return True
                if _same_field_words(old, fact):
                    return True
                mine, checked = _values({k: f.value for k, f in fact.fields.items()}), _values(old.fields)
                if all(mine[k] == checked[k] for k in mine.keys() & checked.keys()):
                    return True
        read_as = _values({k: f.value for k, f in fact.fields.items()})
        free = [(n, old.status, _values(old.fields)) for n, old in gone if n not in matched]
        found = [n for n, _, held_as in free if held_as == read_as]
        if subsets:
            found += [
                n
                for n, status, held_as in free
                if status in ("verified", "edited") and held_as and held_as.items() <= read_as.items()
            ]
        matched.update(found[:1])
        return bool(found)

    def value_of(self, page: _Page, fact: PointedFact) -> str:
        """The value rebuilt from the merged fact's words, each unbroken run checked against the page (rule 2)."""
        order, texts = page.order, page.loaded.texts
        runs: list[list[str]] = []
        for word_id in sorted(fact.word_ids, key=order.__getitem__):
            if runs and order[word_id] == order[runs[-1][-1]] + 1:
                runs[-1].append(word_id)
            else:
                runs.append([word_id])

        def text(ids: Sequence[str]) -> str:
            return point.joined(texts, ids)

        for run in runs:
            if provenance.atoms(text(run)):
                provenance.check(text(run), run, texts)
        return text([i for run in runs for i in run])

    async def new_facts(self, conn: Any, page: _Page) -> tuple[list[repo.NewFact], list[tuple[int, int]]]:
        held = await repo.held_facts(conn, self.ctx.case_id, page.page_id)
        merged = page.facts
        kept = [
            {
                "kind": fact.kind,
                "value": self.value_of(page, fact),
                "word_ids": list(fact.word_ids),
                "fields": {name: f.value for name, f in fact.fields.items()},
            }
            for fact in merged
        ]
        stored = page.loaded.stored
        width, height = page.loaded.size or (
            max((x for w in stored for x in w.polygon[0::2]), default=1.0) or 1.0,
            max((y for w in stored for y in w.polygon[1::2]), default=1.0) or 1.0,
        )
        checked = service._new_facts(
            kept,
            page.loaded.ordered,
            page.loaded.struck,
            dates.line_numbers([(w.word_id, w.polygon) for w in stored]),
            {w.word_id: w.polygon for w in stored},
            (width, height),
            self.pack,
            self.who,
            self.received,
            from_lanes=True,
        )
        # Compared as it would be stored: a field the checks leave out is not in a held fact either.
        matched: set[int] = set()
        places = list(range(len(merged)))
        for subsets in (False, True):  # every exact match first: a subset never takes the place of one
            places = [
                i
                for i in places
                if not self.already_held(
                    replace(merged[i], fields={n: f for n, f in merged[i].fields.items() if n in checked[i].fields}),
                    held,
                    page.loaded.texts,
                    matched,
                    subsets,
                )
            ]
        facts = [checked[i] for i in places]
        position = {old: new for new, old in enumerate(places)}
        pairs = [(position[a], position[b]) for a, b in page.duplicates if a in position and b in position]
        doubled = {n for pair in pairs for n in pair}
        out = []
        for n, (i, new) in enumerate(zip(places, facts, strict=True)):
            fact = merged[i]
            lost = any(name not in new.fields for name in self.rules.mandatory_fields.get(fact.kind, ()))
            needs = [
                name
                for name, applies in (
                    ("incomplete", fact.incomplete or lost),
                    ("conflict", bool(fact.conflicts)),
                    ("possible_duplicate", n in doubled),
                )
                if applies
            ]
            columns = repo.LaneColumns(
                model_id=page.models[fact.answer_ids[0]],
                occurrence_id=fact.occurrence_id,
                entry_anchor=fact.entry_anchor,
                opening_anchor=fact.entry_anchor
                if page.found and fact.entry_anchor == page.found[0].occurrence_id
                else None,
                field_word_ids={name: list(f.word_ids) for name, f in fact.fields.items()},
                alternate_word_ids={
                    name: [list(ids) for ids in f.alternates] for name, f in fact.fields.items() if f.alternates
                },
                conflict_word_ids={name: [list(v.word_ids) for v in values] for name, values in fact.conflicts.items()},
                answer_ids=[uuid.UUID(a) for a in fact.answer_ids],
                needs_resolution=needs,
            )
            out.append(replace(new, lane=columns))
        return out, pairs

    async def write(self, conn: Any, page: _Page) -> None:
        """One page's rows, inside the group's transaction."""
        answered = bool(page.answers)
        failed = page.failed
        stage = FAILED_STAGE if failed else STAGE
        if await repo.has_stage_result(conn, page.page_id, STAGE, STAGE_VERSION):
            await repo.mark_extracted(conn, page.page_id)
            return
        ordered, struck = page.loaded.ordered, page.loaded.struck
        output: dict[str, Any] | None = None
        entries: list[Any] | None = None
        rejected = 0
        facts: list[repo.NewFact] = []
        pairs: list[tuple[int, int]] = []
        reason: str | None = None
        if answered:
            output = _combined(page.answers)
            facts, pairs = await self.new_facts(conn, page)
            entries, rejected = max(
                page.entries,
                key=lambda found: coverage.entry_coverage(ordered=ordered, struck=struck, entries=found[0]),
            )
            output["facts"] = [
                {"kind": f.kind, "value": f.value, "word_ids": f.word_ids, "fields": f.fields} for f in facts
            ]
            if page.last_refused:
                reason = "not_in_words"
            kept = [{"word_ids": f.word_ids} for f in page.facts]
            reason = (
                reason
                or coverage.reason_for(ordered=ordered, struck=struck, kept=kept, entries=entries)
                or coverage.few_words_reason(ordered=ordered, struck=struck, kept=kept, entries=entries)
            )
        elif page.empty:
            entries = []  # lane 0: nothing to read, which is not a page left for a person
        elif page.report:
            reason = "invalid_output"
        else:
            reason = page.loaded.read_failure or ("invalid_output" if page.loaded.stored else "no_words")
        sealed = None
        if output is not None:
            first = await service._first_answer(conn, self.services, self.ctx.case_id, page.page_id)
            answer = {**output, service.FIRST_ANSWER: first} if first is not None else output
            sealed = await self.services.crypto.encrypt(
                conn, self.ctx.case_id, json.dumps(answer).encode(), purpose=paths.extraction_purpose(page.page_id)
            )
        model_id = self.config.lanes[page.lane_reached].model_id if page.lane_reached else NO_MODEL
        live = [(w, t) for w, t in ordered if w not in struck]
        ids = await repo.store_extraction(
            conn,
            self.ctx.case_id,
            page.page_id,
            source_type=output.get("source_type") if output else None,
            facts=facts,
            sealed=sealed,
            needs_human=reason is not None and reason not in coverage.LIGHT_REASONS,
            reason=reason,
            task=extract.TASK_ID,
            model_id=model_id,
            prompt_version=point.PROMPT_VERSION,
            printed_dates=dates.printed_dates(dates.find(live, self.pack), self.who.dates_of_birth),
            availability_evidence=extract.sort_evidence(output, ordered, struck, self.pack),
            entries=entries,
            entries_rejected=rejected,
            refusal_codes=[c for c in page.last_codes if c not in point.NOT_REFUSALS] if answered else None,
            crypto=self.services.crypto,
        )
        await repo.add_possible_duplicates(conn, self.ctx.case_id, [(ids[a], ids[b]) for a, b in pairs])
        if page.unread:
            return
        await repo.add_page_result(
            conn,
            page.page_id,
            stage,
            STAGE_VERSION,
            [uuid.UUID(a) for a in page.models],
            failed=failed,
            lane_reached=page.lane_reached,
        )
        for lane in page.report:
            suffix = "_failed" if failed else ""
            await repo.add_lane_result(conn, page.page_id, f"lane{lane['lane']}{suffix}", STAGE_VERSION, lane)

    async def store(self, pages: Sequence[_Page]) -> list[int]:
        """The group's finished pages in one transaction. P2s's lock order: the revision lock of every case on the
        bundle first, then page moves, region changes and facts. A page that cannot be written
        is rolled back alone. Returns the numbers written."""
        written: list[int] = []
        error: Exception | None = None
        async with self.ctx.transaction() as conn:
            await page_states.lock_bundle_revisions(conn)  # before any page row is locked
            if self.scope is not None:
                pages = [p for p in pages if await service._may_write(conn, self.scope, p.page_id)]
            pages = [p for p in pages if await self.still_read_so(conn, p)]
            if not pages:
                return written
            pages = sorted(pages, key=lambda p: p.page_no)
            await self.move(conn, pages)
            unwritten: list[uuid.UUID] = []
            for page in pages:
                try:
                    async with conn.transaction():
                        if page.answers and not await repo.has_stage_result(conn, page.page_id, STAGE, STAGE_VERSION):
                            changed = await repo.replace_regions(conn, page.page_id, self.regions(page))
                            await page_states.record_region_changes(conn, changed)
                        await self.write(conn, page)
                        if pipeline_progressive_ready():
                            await self.finish(conn, page)
                    written.append(page.page_no)
                except Exception as exc:  # noqa: BLE001 - raised once the other pages are kept
                    error = error or exc
                    unwritten.append(page.page_id)
            await self.mark_unwritten(conn, unwritten)
            await page_states.record_revision(conn, self.ctx.case_id)
        if error is not None:
            raise error
        return written

    async def finish(self, conn: Any, page: _Page) -> None:
        """Lanes and sweep are done and the rows are stored: the page is `checked`, unless no lane could read it."""
        if page.loaded.read_failure or page.failed:
            return  # already `failed`
        await repo.walk(conn, {page.page_id: ("checked", None)})

    async def still_read_so(self, conn: Any, page: _Page) -> bool:
        """Whether the page's words are still the ones its answers cite. When it was read again meanwhile, the job that
        read it extracts it, so nothing of the old reading is written. Asked under the revision lock, which a new
        reading takes too; every reading seals its words anew. Readings without words differ by why."""
        now = await repo.words_of(conn, page.page_id)
        if [(w.word_id, w.sealed) for w in now] != [(w.word_id, w.sealed) for w in page.loaded.stored]:
            return False
        return bool(await repo.read_failure(conn, page.page_id) == page.loaded.read_failure)

    async def mark_unwritten(self, conn: Any, page_ids: Sequence[uuid.UUID]) -> None:
        """A page moved on in this transaction whose write was rolled back is not left looking extracted."""
        states = await repo.page_states_of(conn, page_ids)
        await page_states.advance_pages(
            conn,
            [
                page_states.PageMove(page_id, "failed", "extraction_failed")
                for page_id, state in states.items()
                if state in ("words_available", "extracted")
            ],
        )

    async def move(self, conn: Any, pages: Sequence[_Page]) -> None:
        states = await repo.page_states_of(conn, [p.page_id for p in pages])
        moves: list[page_states.PageMove] = []
        for page in pages:
            state = states.get(page.page_id)
            if page.loaded.read_failure or state is None:
                continue  # its reading of words, not its extraction, says where this page is
            if page.failed:
                if state != "failed":
                    moves.append(page_states.PageMove(page.page_id, "failed", "extraction_failed"))
                continue
            if state in ("cut", "failed"):
                moves.append(page_states.PageMove(page.page_id, "words_available"))
            if state in ("cut", "failed", "words_available"):
                moves.append(page_states.PageMove(page.page_id, "extracted"))
        await page_states.advance_pages(conn, moves)

    # --- a group of pages ---------------------------------------------------------------------------

    async def group(self, batch: Sequence[tuple[uuid.UUID, int]], usage: Any) -> int:
        pages: dict[uuid.UUID, _Page] = {}

        async def load(item: tuple[uuid.UUID, int]) -> None:
            pages[item[0]] = await self.load(*item)

        await service.bounded(
            list(batch), load, service._width(service.CONCURRENCY), service._stop(self.ctx, self.scope)
        )
        done: list[_Page] = []
        waiting: dict[int, list[_Page]] = {}
        first = min(self.config.lanes)
        async with self.ctx.transaction() as conn:
            for page in pages.values():
                page.held = await repo.has_stage_result(conn, page.page_id, STAGE, STAGE_VERSION)
        for page_id, _ in batch:
            page = pages[page_id]
            if page.held:
                done.append(page)
            elif await self.is_empty(page):
                page.empty = True  # lane 0
                done.append(page)
            elif not page.loaded.stored or first == lanes.PICTURE_LANE:
                done.append(page)
            else:
                waiting.setdefault(first, []).append(page)
        error: Exception | None = None
        for lane in sorted(self.config.lanes):
            part = waiting.pop(lane, [])
            if not part:
                continue
            if self.paused:
                error = self.paused
                break
            try:
                async with steplog.timed_step(self.ctx, f"lane{lane}") as step:
                    step.batch_pages = len(part)
                    await self.lane(lane, part, waiting, done, usage)
            except Exception as exc:  # noqa: BLE001 - what is finished is stored, then it is raised
                error = exc
                break
        if isinstance(error, ProcessingPaused):
            # An answer already paid for is not dropped: its page is stored as it stands, what was still to be asked
            # left open with its reason.
            finished = {p.page_id for p in done}
            done += [p for p in pages.values() if p.answers and p.page_id not in finished]
        written = await self.store(done)
        if error is not None:
            raise error
        return len(written)

    async def lane(
        self, lane: int, part: Sequence[_Page], waiting: dict[int, list[_Page]], finished: list[_Page], usage: Any
    ) -> None:
        """The lane's pages asked and judged. Those that are done go to `finished`, so they are kept even when a
        later page's call pauses the job: an answer already received is judged, asking nothing new, before the pause
        is raised."""
        answers: dict[int, Mapping[str, Any]] = {}
        try:
            if lane == lanes.PICTURE_LANE:
                for page in part:
                    answer = await self.ask_picture(lane, page)
                    if answer is not None:
                        answers[page.page_no] = answer
            else:
                answers = await self.ask_pages(lane, part, usage, answers)
        except ProcessingPaused as paused:
            self.paused = paused
        for page in part:
            if self.paused and page.page_no not in answers:
                continue
            if lane == lanes.PICTURE_LANE and page.page_no not in answers and not page.flag(lane).provider_failed:
                page.stop = True  # no sure mask: nothing was sent
                finished.append(page)
                continue
            decision = await self.lane_on(lane, page, answers.get(page.page_no))
            if decision.action == "escalate" and decision.next_lane is not None:
                waiting.setdefault(decision.next_lane, []).append(page)
            else:
                finished.append(page)
        if self.paused:
            raise self.paused


def _not_asked(found: Sequence[Candidate]) -> tuple[UnresolvedRegion, ...]:
    return tuple(UnresolvedRegion(c.word_ids, "not_asked") for c in found)


def _said_empty(page: _Page, candidate: Candidate) -> bool:
    """Whether the last lane asked about this part said it holds nothing."""
    said = [r.reason for _, left in page.asked for r in left if set(r.word_ids) & set(candidate.word_ids)]
    return said[-1:] == ["no_fact"]


def _position(word_id: str) -> int:
    """Where a word stands on its page: `p1w12` and `e12` are the twelfth."""
    return int(word_id.rsplit("w", 1)[-1].lstrip("e"))


def _same_field_words(old: repo.HeldFact, fact: PointedFact) -> bool:
    """Whether the new fact shows every field of the held one with the very same words, whatever else it adds."""
    cited = {name: set(ids) for name, ids in old.field_word_ids.items() if ids}
    return bool(cited) and all(
        name in fact.fields and set(fact.fields[name].word_ids) == ids for name, ids in cited.items()
    )


def _values(fields: Mapping[str, Any]) -> dict[str, Any]:
    return {k: provenance.atoms(v) if isinstance(v, str) else v for k, v in fields.items()}


def _of_this_reading(old: repo.HeldFact, texts: Mapping[str, str]) -> bool:
    """Whether the held fact's word IDs still name its words. A new reading may reuse an ID for other text, and a
    refused fact is not moved onto the new words. Suggestions are superseded with their reading, and a checked fact
    is moved; one the expert changed need not read as its words."""
    if not old.word_ids or not set(old.word_ids) <= texts.keys():
        return False
    if old.status in ("suggested", "edited"):
        return True
    return all(
        provenance.supported(value, [i for i in old.field_word_ids.get(name, ()) if i in texts] or old.word_ids, texts)
        for name, value in old.fields.items()
        if isinstance(value, str)
    )


def _named_count(offered: point.Offered, named: frozenset[str], rules: Any) -> point.Offered:
    """The count once names are taken out. A fact removed altogether keeps what it counted as."""
    fact = None if offered.fact is None else _without_names(offered.fact, named, rules)
    if fact is None:
        return offered
    return replace(offered, sound=not (fact.field_refused or fact.incomplete), fact=fact)


def _unusable(answer: sweep_ask.UnknownCitation, where: Mapping[str, str], pack: Any, rules: Any) -> point.Offered:
    record = where.get(answer.record_anchor)
    key = point.key_words(answer.kind, answer.fields, answer.word_ids, pack, rules)
    stands = frozenset(
        name
        for name, cited in answer.fields
        if answer.word_ids.issuperset(cited) and (record is None or record in {where.get(w) for w in cited})
    )
    names = point.naming_fields(answer.kind, pack, rules)
    return point.Offered(answer.kind, answer.word_ids, key, names, stands, record or answer.record_anchor, False)


_ALL_WORDS = 10_000  # more than any fact cites, so the same words always outrank shared ones


def _told_apart(old: point.Offered, new: point.Offered) -> bool:
    """Whether a field both give cites different words. Not when the old one was refused and the new one stands: that
    is the old fact put right. With a fault on either side, sharing some words (one unit after two values) is not
    enough: one field must hold the other."""

    def differ(a: frozenset[str], b: frozenset[str]) -> bool:
        return not a & b if old.sound and new.sound else not (a <= b or b <= a)

    return any(
        differ(old.key[name], new.key[name]) and (name in old.stands or name not in new.stands)
        for name in old.key.keys() & new.key.keys()
    )


def _overlap(old: point.Offered, new: point.Offered) -> int:
    """How far two counted facts are one fact told twice; 0 when they are two.

    The same words are one fact. Otherwise two facts told apart by any field are two (two tests, or two values of one
    test), and two are one when they share the words of a field that names them and stands in both. A refused field
    shows nothing: its words may be a neighbour's. Kinds with no such field go by their words, then their record."""
    if old.kind != new.kind:
        return 0
    if not old.words or not new.words:
        return int(old.words == new.words and old.record == new.record)
    if old.words == new.words:
        return 2 * _ALL_WORDS
    if _told_apart(old, new):
        return 0
    both = old.names & old.stands & new.stands & old.key.keys() & new.key.keys()
    shared = sum(len(old.key[name] & new.key[name]) for name in both)
    keyed = bool(old.names & old.key.keys() and new.names & new.key.keys())
    within = old.words <= new.words or new.words <= old.words
    if within and (shared or not keyed or old.record == new.record):
        return _ALL_WORDS + len(old.words & new.words)
    return shared if keyed else int(old.record == new.record)


def _with_key_of(kept: point.Offered, other: point.Offered) -> point.Offered:
    """`kept`, told apart from the next fact by what only the other reading of it gave as well."""
    only = other.key.keys() - kept.key.keys()
    return replace(kept, key={**other.key, **kept.key}, stands=kept.stands | (other.stands & only))


def _tally(tally: list[point.Offered], swept: Sequence[point.Offered]) -> None:
    """Counts the sweep's facts into `tally`, each fact once: one already counted (the nearest by `_overlap`) is
    replaced by its newest reading, but a faulted reading never replaces a sound one. The sound ones go first, so the
    sweep's order cannot hide a fault."""
    for new in sorted(swept, key=lambda o: not o.sound):
        near = [_overlap(old, new) for old in tally]
        if not any(near):
            tally.append(new)
            continue
        at = near.index(max(near))
        old = tally[at]
        tally[at] = _with_key_of(new, old) if new.sound or not old.sound else _with_key_of(old, new)


def _without_names(fact: PointedFact, named: frozenset[str], rules: Any) -> PointedFact | None:
    """The fact without any field whose words print a name of the case (rule 7: it is never stored as a value), or
    None when nothing is left of it."""
    fields = {n: f for n, f in fact.fields.items() if not named.intersection(f.word_ids)}
    if len(fields) == len(fact.fields):
        return fact
    cited = {w for f in fields.values() for w in f.word_ids}
    gone = named | {w for n, f in fact.fields.items() if n not in fields for w in f.word_ids if w not in cited}
    word_ids = tuple(w for w in fact.word_ids if w not in gone)
    if not word_ids:
        return None
    incomplete = fact.incomplete or any(n not in fields for n in rules.mandatory_fields.get(fact.kind, ()))
    return replace(fact, fields=fields, word_ids=word_ids, incomplete=incomplete)


def _held_as_pointed(fact: repo.HeldFact) -> PointedFact:
    return PointedFact(
        kind=fact.kind,
        entry_anchor=fact.entry_anchor or "",
        occurrence_id=fact.occurrence_id or "",
        fields={
            name: FieldValue(value, tuple(fact.field_word_ids.get(name, ())))
            for name, value in fact.fields.items()
            if isinstance(value, str | bool)
        },
        value="",
        word_ids=tuple(fact.word_ids),
    )


_LISTS = ("references_out", "availability_evidence", "actions_requested_of_clinician")


def _combined(answers: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """What the answers say besides facts: everything any of them listed, once."""
    out: dict[str, Any] = dict(answers[-1])
    out.pop("page_no", None)
    out["source_type"] = next((a["source_type"] for a in answers if a.get("source_type")), None)
    for name in _LISTS:
        out[name] = list({json.dumps(i, sort_keys=True): i for a in answers for i in a.get(name, [])}.values())
    return out


async def extract_by_lanes(
    ctx: JobContext,
    services: Any,
    scope: Any,
    waiting: Sequence[tuple[uuid.UUID, int]],
    pack: MergedPack,
    who: Any,
    received: date,
    quiet: bool = False,  # the caller reports progress (progressive.py)
) -> int:
    run = _Run(ctx, services, pack, who, received, scope)
    size = run.size_of(min(run.config.lanes))
    batches = [list(waiting[i : i + size]) for i in range(0, len(waiting), size)]
    done = 0
    halted: Exception | None = None

    async def one(batch: Sequence[tuple[uuid.UUID, int]]) -> None:
        nonlocal done, halted
        if halted is not None:
            raise halted
        with steplog.batch_usage([no for _, no in batch]) as usage:
            try:
                done += await run.group(batch, usage)
            except BatchRunClosed:
                raise
            except Exception as exc:
                halted = halted or exc
                raise
            finally:
                usage.log(ctx.job_id, ctx.case_id)
        if not quiet:
            await service._report_batch(ctx, scope, done, len(waiting))

    if scope is None and not quiet:
        service._start_sort_clock(ctx)
    try:
        with service._database_gate(ctx):
            limit = service._width(service._extract_concurrency(ctx, services))
            await service.bounded(batches, one, limit, service._stop(ctx, scope))
            await run.link()
    except BatchRunClosed:
        return 0
    except Exception:
        try:
            await run.link()  # what was stored before the failure is not read again, so it is linked now
        except Exception as exc:  # noqa: BLE001 - the first error is the one raised; class name only
            logger.warning("linking after a failure failed error=%s", type(exc).__name__)
        raise
    if scope is None and not quiet:
        await ctx.progress(55, step="sort", step_done=len(waiting), step_total=len(waiting))
    return len(waiting)


async def link_stored(ctx: JobContext, services: Any, scope: Any) -> None:
    """The links over page breaks that the stored rows call for: after a run that found nothing left to read (an
    earlier attempt stopped before linking), and once every page batch has finished."""
    async with ctx.transaction() as conn:
        pack = services.packs.for_case(await repo.case_codes(conn, ctx.case_id))
        who = await services.identity(conn, ctx.case_id)
        received = await repo.received_day(conn, ctx.case_id)
    try:
        await _Run(ctx, services, pack, who, received, scope).link()
    except BatchRunClosed:
        return
