"""Extraction through the model lanes (decision 0049): what `_extract` does with `PIPELINE_LANES=1`.

For each page: lane 0 (is it empty?), then the first lane pointing at words, the recall sweep, the checks, the router,
the next lane where a check or a second look asks for it, and a merge that never loses a fact. A page is stored once
its last lane has answered, in its group's one transaction, keyed (page, stage, stage version): reading it again at the
same version changes nothing, and a fact already held is never written over. Logs and reports hold counts, codes, ids
and word ids only (rule 6)."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import time
import uuid
from collections.abc import Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from typing import Any

from PIL import Image, ImageDraw

from app.core.ai import mask, pii, provenance
from app.core.ai.answers import page_subject
from app.core.ai.bedrock import ModelRequestRefused
from app.core.ai.kit import InvalidOutput, OutputTruncated, UsageEvent
from app.core.ai.ocr import OcrWord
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
    stage_timings,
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
PAGE_OUTPUT_TOKENS = 1000  # what one page's answer averages (`extract.MAX_PAGES_PER_CALL`)
NO_MODEL = "none"  # lane 0
_INK = 160  # a grey level below this is a mark
_MAX_STRAY_PIXELS = 20  # more marks than this outside the words and the page is not empty
_BOX_PAD = 6
_KEPT_ANYWAY = frozenset({"field_elsewhere"})  # a code for a field that is kept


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
    facts: tuple[PointedFact, ...] = ()
    duplicates: tuple[tuple[int, int], ...] = ()
    answers: list[dict[str, Any]] = field(default_factory=list)  # each lane's answer, names put back, facts left out
    asked: list[tuple[tuple[Candidate, ...], tuple[UnresolvedRegion, ...]]] = field(default_factory=list)
    models: dict[str, str] = field(default_factory=dict)  # answer id -> model id
    report: list[dict[str, Any]] = field(default_factory=list)
    flags: dict[int, _Flags] = field(default_factory=dict)
    last_refused: int = 0
    stop: bool = False
    empty: bool = False  # lane 0
    held: bool = False  # already stored at this stage version: no model is asked

    @property
    def unread(self) -> bool:
        """Its words were never read: nothing is stored that would stand in the way of a later reading."""
        return bool(self.loaded.read_failure) or not (self.loaded.stored or self.empty)

    @property
    def order(self) -> dict[str, int]:
        return {w.word_id: n for n, w in enumerate(self.words)}

    @property
    def lane_reached(self) -> int:
        return int(self.report[-1]["lane"]) if self.report else 0

    def flag(self, lane: int) -> _Flags:
        return self.flags.setdefault(lane, _Flags())


# --- usage, for the lane's stage timing ---------------------------------------------------------------

_USAGE: ContextVar[list[UsageEvent] | None] = ContextVar("pipeline_lane_usage", default=None)


def _count_usage(event: UsageEvent) -> None:
    held = _USAGE.get()
    if held is not None:
        held.append(event)


async def _timed(ctx: JobContext, stage: str, pages: int, work: Any) -> Any:
    calls: list[UsageEvent] = []
    token = _USAGE.set(calls)
    started, clock, outcome = datetime.now(UTC), time.monotonic(), "failed"
    try:
        result = await work
        outcome = "ok"
        return result
    except ProcessingPaused:
        outcome = "paused"
        raise
    except asyncio.CancelledError:
        outcome = "cancelled"
        raise
    finally:
        _USAGE.reset(token)
        await stage_timings.write(
            ctx,
            stage_timings.Timing(
                ctx.case_id, ctx.job_id, stage, ctx.attempt, pages, int((time.monotonic() - clock) * 1000), None,
                len(calls), sum(c.input_tokens for c in calls), sum(c.output_tokens for c in calls), outcome,
                started, datetime.now(UTC),
            ),
        )  # fmt: skip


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
        self.calls = service._shared(service._sort_calls, self.kit, self.kit.primary_limits.concurrency)
        if _count_usage not in self.kit.usage_hooks:
            self.kit.usage_hooks.append(_count_usage)

    def size_of(self, lane: int) -> int:
        """Whole pages in one call, within the lane's output allowance."""
        limits = self.kit.primary_limits
        size = extract.pages_per_call(self.kit.settings.extraction_batch_size, limits.pages_per_call)
        return max(1, min(size, int(self.config.lanes[lane].max_tokens_batch) // PAGE_OUTPUT_TOKENS))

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
        plain = extract.plain_text(loaded.ordered)
        names, born = self.who.names, self.who.dates_of_birth
        stripped = pii.strip(plain, pack=self.pack, names=names, dates_of_birth=born).text
        segments = occurrences.segment(found, self.rules.clause_splitters)
        bare = extract.page_text(loaded.ordered, stripped) if found else ""
        handwritten = sum(w.handwritten for w in found)
        return _Page(
            page_id,
            page_no,
            loaded,
            found,
            segments,
            sent=point.page_text(loaded.ordered, stripped, segments) if found else "",
            plain=bare,
            header=loaded.text[: len(loaded.text) - len(bare)],
            identifiers=list(pii.spans(plain, pack=self.pack, names=names, dates_of_birth=born)),
            handwriting=bool(found) and handwritten / len(found) >= words.HANDWRITTEN_SHARE,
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

    async def ask_pages(self, lane: int, pages: Sequence[_Page], usage: Any) -> dict[int, Mapping[str, Any]]:
        """The lane's answer for each page that got one. A cut-off group splits; why a lone page got none is kept."""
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
                    return await self.send(self.page_task(lane, part, config.max_tokens_batch), text, subject)
                except OutputTruncated:
                    if lone is None or config.max_tokens_retry <= config.max_tokens_batch:
                        raise
                    return await self.send(self.page_task(lane, part, config.max_tokens_retry), text, subject)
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
            found.update(await asking.answer_group(group[i : i + size], ask, lambda page, answer: False))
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

    async def ask_regions(self, lane: int, page: _Page, found: Sequence[Candidate]) -> sweep_ask.SweepAnswer:
        """The sweep's question (T-07s), every candidate in some batch. An unusable answer leaves its regions
        not asked."""
        task = replace(sweep_ask.task_for(self.pack, self.config.lanes[lane].max_tokens_sweep), model=f"lane{lane}")
        pointed: list[sweep_ask.PointedAnswer] = []
        unresolved: list[UnresolvedRegion] = []
        refused = 0
        for batch in sweep.batches(found, self.config.sweep_batch_regions):
            text = sweep_ask.question(batch, page.plain)
            output = None
            try:
                output = await self.send(task, text, page.loaded.subject)
            except (ProcessingPaused, BatchRunClosed):
                raise
            except Exception as exc:  # noqa: BLE001 - the regions stay open; class name only
                logger.warning("region call failed lane=%d page=%d error=%s", lane, page.page_no, type(exc).__name__)
            answer = sweep_ask.read_answer(output, batch, page.words, self.pack)
            pointed += answer.pointed
            unresolved += answer.unresolved
            refused += answer.refused
        return sweep_ask.SweepAnswer(tuple(pointed), tuple(unresolved), refused)

    # --- reading an answer --------------------------------------------------------------------------

    def read(self, page: _Page, answer: Mapping[str, Any], lane: int) -> point.PointResult:
        answer_id = str(uuid.uuid4())
        page.models[answer_id] = self.config.lanes[lane].model_id
        return point.read_page(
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

    def add(self, page: _Page, facts: Sequence[PointedFact]) -> None:
        merged = merge.merge_page([page.facts, facts], self.rules, page.order)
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
        before = len(page.facts)
        flags = page.flag(lane)
        if raw is None and not (flags.truncated or flags.refused or flags.provider_failed):
            flags.schema_invalid = True
        result: point.PointResult | None = None
        raised: tuple[Candidate, ...] = ()
        left: tuple[UnresolvedRegion, ...] = ()
        recovered = 0
        swept_ids: list[str] = []
        codes: set[str] = set()
        entries: list[Any] | None = None
        if raw is not None:
            page.answers.append(page.loaded.masked.restore({**raw, "facts": []}))
            entries, _ = self.entries(page, page.answers[-1])
            result = self.read(page, raw, lane)
            codes |= set(result.codes) - _KEPT_ANYWAY
            self.add(page, result.facts)
            raised = sweep.candidates(page.words, page.found, page.facts, self.pack, self.rules)
            if lane == lanes.PICTURE_LANE:  # it takes only a picture: no text question is put to it
                left = tuple(UnresolvedRegion(c.word_ids, "not_asked") for c in raised)
            elif raised:
                answer = await _timed(self.ctx, "sweep", 1, self.ask_regions(lane, page, raised))
                held = len(page.facts)
                if answer.pointed:
                    swept = self.read(page, self.pointed_page(page, answer), lane)
                    codes |= set(swept.codes) - _KEPT_ANYWAY
                    swept_ids = [i for f in swept.facts for i in f.answer_ids][:1]
                    self.add(page, swept.facts)
                recovered = len(page.facts) - held
                left = sweep_ask.still_open(raised, answer, page.words, page.found, page.facts, self.pack, self.rules)
        else:  # with no answer the page's own words still say what may be on it
            raised = sweep.candidates(page.words, page.found, page.facts, self.pack, self.rules)
        open_regions = [r for r in left if r.reason != "no_fact"]
        page.asked.append((raised if raw is not None else (), left))
        page.last_refused = result.refused if result else 0
        kept = [{"word_ids": f.word_ids} for f in page.facts]
        outcome = lanes.LaneOutcome(
            lane=lane,
            facts_kept=len(result.facts) if result else 0,
            facts_refused=result.refused if result else 0,
            refused_value=bool(codes) or bool(result and any(f.incomplete for f in result.facts)),
            coverage_reason=(
                coverage.reason_for(ordered=page.loaded.ordered, struck=page.loaded.struck, kept=kept, entries=entries)
                if result
                else None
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
        page.report.append(
            {
                "lane": lane,
                "action": decision.action,
                "reasons": [r.code for r in decision.reasons],
                "groups": sorted({r.group for r in decision.reasons}),
                "facts": len(page.facts),
                "added": len(page.facts) - before,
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

    def continued(self, page: _Page, before: Sequence[repo.HeldFact]) -> tuple[PointedFact, ...]:
        """A fact carried over a page break takes that entry's anchor, only when there is one single link."""
        if not before or not page.found:
            return page.facts

        def number(anchor: str) -> int:
            return int(anchor.rsplit("w", 1)[-1])

        last = max((f.entry_anchor or "" for f in before), key=number)
        previous = [_held_as_pointed(f) for f in before if f.entry_anchor == last]
        first = page.found[0]
        opening = [(w.word_id, w.text) for w in page.words if w.word_id in first.word_ids]
        texts = [t for _, t in opening]
        letters = [c for t in texts for c in t if c.isalpha()]
        heading = bool(
            dates.find(opening, self.pack)
            or dates.month_dates(texts, self.pack)
            or texts[-1].endswith(":")
            or (letters and all(c.isupper() for c in letters))
        )
        top = [i for i, f in enumerate(page.facts) if f.entry_anchor == first.occurrence_id]
        links = merge.continues(previous, [replace(page.facts[i], entry_anchor=last) for i in top], heading)
        facts = list(page.facts)
        for j, i in enumerate(top):
            if sum(1 for _, after in links if after == j) == 1:
                facts[i] = replace(facts[i], entry_anchor=last)
        return tuple(facts)

    def already_held(self, fact: PointedFact, held: Sequence[repo.HeldFact]) -> bool:
        """A fact the case holds is left exactly as it is: the same record is not written beside it, nor is a new
        reading of the words of one the expert has checked, changed or refused."""
        cited = set(fact.word_ids)
        for old in held:
            if old.kind != fact.kind or not cited.intersection(old.word_ids):
                continue
            if old.occurrence_id is None:
                return True  # read by the one-call path
            if old.occurrence_id == fact.occurrence_id and old.status != "suggested":
                return True
            if merge.same_record(_held_as_pointed(old), fact, self.rules):
                return True
        return False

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
            return " ".join(" ".join(provenance.without_ignorable(texts[i]).split()) for i in ids)

        for run in runs:
            if provenance.atoms(text(run)):
                provenance.check(text(run), run, texts)
        return text([i for run in runs for i in run])

    async def new_facts(self, conn: Any, page: _Page) -> tuple[list[repo.NewFact], list[tuple[int, int]]]:
        held = await repo.held_facts(conn, self.ctx.case_id, page.page_id)
        before = await repo.previous_page_facts(conn, self.ctx.case_id, page.page_id)
        merged = self.continued(page, before)
        places = [i for i, fact in enumerate(merged) if not self.already_held(fact, held)]
        kept = [
            {
                "kind": merged[i].kind,
                "value": self.value_of(page, merged[i]),
                "word_ids": list(merged[i].word_ids),
                "fields": {name: f.value for name, f in merged[i].fields.items()},
            }
            for i in places
        ]
        stored = page.loaded.stored
        width, height = page.loaded.size or (
            max((x for w in stored for x in w.polygon[0::2]), default=1.0) or 1.0,
            max((y for w in stored for y in w.polygon[1::2]), default=1.0) or 1.0,
        )
        facts = service._new_facts(
            kept,
            page.loaded.ordered,
            page.loaded.struck,
            dates.line_numbers([(w.word_id, w.polygon) for w in stored]),
            {w.word_id: w.polygon for w in stored},
            (width, height),
            self.pack,
            self.who,
            self.received,
        )
        position = {old: new for new, old in enumerate(places)}
        pairs = [(position[a], position[b]) for a, b in page.duplicates if a in position and b in position]
        doubled = {n for pair in pairs for n in pair}
        out = []
        for n, (i, new) in enumerate(zip(places, facts, strict=True)):
            fact = merged[i]
            needs = [
                name
                for name, applies in (
                    ("incomplete", fact.incomplete),
                    ("conflict", bool(fact.conflicts)),
                    ("possible_duplicate", n in doubled),
                )
                if applies
            ]
            columns = repo.LaneColumns(
                model_id=page.models[fact.answer_ids[0]],
                occurrence_id=fact.occurrence_id,
                entry_anchor=fact.entry_anchor,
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
        failed = bool(page.report) and not answered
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
            if page.report:
                facts, pairs = await self.new_facts(conn, page)
            entries, rejected = max(
                (self.entries(page, a) for a in page.answers),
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
            refusal_codes=None,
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
            if not pages:
                return written
            pages = sorted(pages, key=lambda p: p.page_no)
            await self.move(conn, pages)
            changed: list[uuid.UUID] = []
            for page in pages:
                if page.answers and not await repo.has_stage_result(conn, page.page_id, STAGE, STAGE_VERSION):
                    changed += await repo.replace_regions(conn, page.page_id, self.regions(page))
            await page_states.record_region_changes(conn, changed)
            unwritten: list[uuid.UUID] = []
            for page in pages:
                try:
                    async with conn.transaction():
                        await self.write(conn, page)
                    written.append(page.page_no)
                except Exception as exc:  # noqa: BLE001 - raised once the other pages are kept
                    error = error or exc
                    unwritten.append(page.page_id)
            await self.mark_unwritten(conn, unwritten)
            await page_states.record_revision(conn, self.ctx.case_id)
        if error is not None:
            raise error
        return written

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
            if page.report and not page.answers:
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
            try:
                await _timed(self.ctx, f"lane{lane}", len(part), self.lane(lane, part, waiting, done, usage))
            except Exception as exc:  # noqa: BLE001 - what is finished is stored, then it is raised
                error = exc
                break
        count = len(await self.store(done))
        if error is not None:
            raise error
        return count

    async def lane(
        self, lane: int, part: Sequence[_Page], waiting: dict[int, list[_Page]], finished: list[_Page], usage: Any
    ) -> None:
        """The lane's pages asked and judged. Those that are done go to `finished`, so they are kept even when a
        later page's call pauses the job."""
        if lane == lanes.PICTURE_LANE:
            answers = {}
            for page in part:
                answer = await self.ask_picture(lane, page)
                if answer is not None:
                    answers[page.page_no] = answer
        else:
            answers = await self.ask_pages(lane, part, usage)
        for page in part:
            if lane == lanes.PICTURE_LANE and page.page_no not in answers and not page.flag(lane).provider_failed:
                page.stop = True  # no sure mask: nothing was sent
                finished.append(page)
                continue
            decision = await self.lane_on(lane, page, answers.get(page.page_no))
            if decision.action == "escalate" and decision.next_lane is not None:
                waiting.setdefault(decision.next_lane, []).append(page)
            else:
                finished.append(page)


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
        await service._report_batch(ctx, scope, done, len(waiting))

    if scope is None:
        service._start_sort_clock(ctx)
    try:
        with service._database_gate(ctx):
            limit = service._width(service._extract_concurrency(ctx, services))
            await service.bounded(batches, one, limit, service._stop(ctx, scope))
    except BatchRunClosed:
        return 0
    if scope is None:
        await ctx.progress(55, step="sort", step_done=len(waiting), step_total=len(waiting))
    return len(waiting)
