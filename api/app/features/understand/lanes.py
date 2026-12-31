"""Timeline lanes from the pack (`pack.lanes()`): which lane a fact goes in.

A lane is `{key, kinds?, when?}`. A lane whose `when` matches the fact's fields wins; otherwise the
first lane listing the fact's kind without a condition. A plain string lane lists no kinds. Facts
no lane takes are returned apart, never dropped.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any, Protocol

from app.core.packs import MergedPack
from app.features.understand import named

Lane = Mapping[str, Any] | str


def _lane(lane: Lane) -> Mapping[str, Any]:
    return {"key": lane} if isinstance(lane, str) else lane


def lane_for(kind: str, fields: Mapping[str, Any], lanes: Sequence[Lane]) -> str | None:
    plain: str | None = None
    for raw in lanes:
        lane = _lane(raw)
        if kind not in lane.get("kinds", ()):
            continue
        when = lane.get("when")
        if when:
            if all(fields.get(field) == value for field, value in when.items()):
                return str(lane["key"])
        elif plain is None:
            plain = str(lane["key"])
    return plain


def arrange[T](
    facts: Iterable[T],
    lanes: Sequence[Lane],
    *,
    kind: Callable[[T], str],
    fields: Callable[[T], Mapping[str, Any]],
) -> tuple[list[tuple[str, list[T]]], list[T]]:
    keyed: dict[str, list[T]] = {str(_lane(lane)["key"]): [] for lane in lanes}
    unplaced: list[T] = []
    for fact in facts:
        key = lane_for(kind(fact), fields(fact), lanes)
        (keyed[key] if key is not None else unplaced).append(fact)
    return list(keyed.items()), unplaced


def subtitle(vocabulary: Mapping[str, Any], key: str, count: int) -> str | None:
    """The pack's line under a lane's name ("4 visits and calls"): its singular form for one entry, else its plural."""
    if count == 0:
        return None
    words = vocabulary.get("lane_subtitle_one" if count == 1 else "lane_subtitle_other")
    template = words.get(key) if isinstance(words, Mapping) else None
    return template.replace("{count}", str(count)) if isinstance(template, str) else None


class Sourced(Protocol):
    @property
    def kind(self) -> str: ...
    @property
    def fields(self) -> Mapping[str, Any]: ...
    @property
    def source(self) -> str | None: ...


def is_own_record(pack: MergedPack, source: str | None) -> bool:
    """Whether an entry on a page of this source is the specialty's own record. A page nobody could
    classify counts as own: nothing says otherwise."""
    return source is None or source in pack.own_record_sources()


def arrange_for[F: Sourced](pack: MergedPack, facts: Iterable[F]) -> tuple[list[tuple[str, list[F]]], list[F]]:
    """`arrange` with the pack's lanes, by kind and by the page's source (N-009).

    A lane whose `when` names the `source_type` wins. Otherwise an entry bound for a visits lane, from a page
    that is not the specialty's own record, goes to the lane named after that source, else to the pack's
    last lane taking a kind that arrives from outside.
    """
    table = pack.lanes()
    keys = [str(lane["key"]) for lane in table]
    visits, arriving = named.visit_kinds(pack), pack.arriving_kinds()
    outside = next((str(x["key"]) for x in reversed(table) if arriving.intersection(x["kinds"])), None)
    visit_lanes = {str(lane["key"]) for lane in table if visits.intersection(lane["kinds"])}
    placed: dict[str, list[F]] = {key: [] for key in keys}
    unplaced: list[F] = []
    for fact in facts:
        fields = {**fact.fields, "source_type": fact.source}
        key = lane_for(fact.kind, fields, table)
        by_source = any(
            str(x["key"]) == key and "source_type" in (x.get("when") or {}) and fact.kind in x["kinds"] for x in table
        )
        if key in visit_lanes and not by_source and not is_own_record(pack, fact.source):
            key = fact.source if fact.source in placed else outside or key
        (placed[key] if key is not None else unplaced).append(fact)
    return list(placed.items()), unplaced
