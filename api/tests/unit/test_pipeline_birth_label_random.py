"""Seeded random pages around birth labels (F12): the rules the date paths keep on any page. Pure, made-up words."""

from __future__ import annotations

import datetime as dt
import random
import re
import time
from typing import Any

import pytest

from app.core.packs import MergedPack, default_library
from app.features.pipeline import date_repair, dates, extract
from tests.support.packs import LAUNCH
from tests.unit.test_pipeline_entries import laid_out, whole

ANCHOR = dt.date(2026, 1, 10)
KIND = "result"
B, V, W = "14/03/1969", "01/06/2019", "02/07/2019"
BIRTH, VISIT, OTHER = dt.date(1969, 3, 14), dt.date(2019, 6, 1), dt.date(2019, 7, 2)
LABELS = [
    "DOB",
    "DOB:",
    "Born",
    "born",
    "Date of birth",
    "DOB ____",
    "DOB [ ]",
    "Born ( )",
    "born <",
    "born 37 weeks",
    "Born =",
    "DOB ________",
    "DOB:____",
    "DOB____",
    "DOB : ____",
    "DOB ____:",
    "DOB - ____",
    "Born=",
    "DOB:=",
    "born<",
]
PARTS = [B, V, W, "seen", "note", "review", "fasting"]


@pytest.fixture(scope="module")
def pack() -> MergedPack:
    return default_library().combine(*LAUNCH.codes)


def made_up(rng: random.Random) -> list[str]:
    rows = []
    for _ in range(rng.randint(1, 4)):
        row = [rng.choice(PARTS) for _ in range(rng.randint(0, 2))]
        if rng.random() < 0.45:
            row.insert(rng.randint(0, len(row)), rng.choice(LABELS))
        rows.append(" ".join(row) or "note")
    rows.insert(rng.randint(0, len(rows)), rng.choice(["TSH 4", f"{V} TSH 4", f"{B} TSH 4"]))
    return rows


class Page:
    def __init__(self, pack: MergedPack, rows: list[str], born: list[dt.date], pointed: str | None) -> None:
        self.pack, self.born = pack, born
        self.ordered, self.lines = laid_out(rows)
        texts = [t for _, t in self.ordered]
        at = next(i for i in range(len(texts)) if texts[i : i + 2] == ["TSH", "4"])
        self.fact = [w for w, _ in self.ordered[at : at + 2]]
        self.fields = {"date": pointed} if pointed else {}

    def ingest(self) -> date_repair.Dated:
        return date_repair.date_a_fact(
            KIND, self.fields, self.fact, self.ordered, set(), self.lines, self.pack, anchor=ANCHOR,
            dates_of_birth=self.born,
        )  # fmt: skip

    def repair(self, state: tuple[Any, ...], checked: bool = False) -> tuple[Any, ...]:
        """(date, basis, cited, has words) after one run of the repair."""
        stored, basis, cited, has_words = state
        now = date_repair.repaired(
            KIND, self.fields, cited, self.ordered, set(), self.lines, self.pack, stored=stored, basis=basis,
            has_words=has_words, checked=checked, anchor=ANCHOR, dates_of_birth=self.born,
        )  # fmt: skip
        if now is None:
            return state
        if now.cite:
            cited = date_repair.cited_with(cited, now.cite, self.ordered)
        return now.when, now.basis, cited, bool(now.date_word_ids)


BLANKS = set("_=<>[](){}")


def withheld_by_a_label(rows: list[str], born: list[dt.date], first: int, last: int) -> bool:
    """Whether, among the page's words from `first` to `last`, a date that is not the recorded one follows a label
    with no date of its own on it: another line, or only a blank field (alone, glued to the label or behind its
    punctuation), stands between the two. A date printed again further down is as doubtful as the first."""
    words = [(token, line) for line, row in enumerate(rows) for token in row.split()]
    doubtful: set[str] = set()
    for i, (token, line) in enumerate(words[: last + 1]):
        if token not in (B, V, W) or (born and token == B):
            continue
        if i >= first and token in doubtful:
            return True
        at = i - 1
        while at >= 0 and not any(c.isalpha() for c in words[at][0]):
            at -= 1
        label = re.fullmatch(r"(.*[^\W\d_])(.*)", words[at][0]) if at >= 0 else None
        if not label or not label[1].lower().rstrip(":").endswith(("dob", "born", "birth")):
            continue
        gap = label[2] + "".join(t for t, _ in words[at + 1 : i])
        if any(c.isalnum() for c in gap):
            continue  # something is written on the label already
        behind = words[at][1] == line and bool(set(gap) & BLANKS)
        if behind or words[at][1] != line:
            if i >= first:
                return True
            if behind or not born:
                doubtful.add(token)
    return False


def entry_rules(pack: MergedPack, page: Page, rows: list[str], born: list[dt.date], broken: dict[str, str]) -> None:
    """The same rules for the page's entries: as read, as the repair leaves them, and after a second run."""
    ordered, lines = page.ordered, page.lines
    kw: dict[str, Any] = {"dates_of_birth": born, "anchor": ANCHOR, "page_size": len(ordered)}
    where = f"{rows} born={bool(born)}"
    for piece in extract.split_at_dated_lines(whole(ordered), ordered, set(), lines, pack, born):
        when, basis = extract.entry_date(piece, ordered, set(), pack, born, lines, len(ordered), anchor=ANCHOR)
        if born and when == BIRTH:
            broken.setdefault("an entry was given the recorded date of birth", where)
        if when is None and basis is None and withheld_by_a_label(rows, born, piece.first_n - 1, piece.last_n - 1):
            broken.setdefault("an entry is undated and unmarked because of a label", where)
        state = (when, basis)
        for _ in range(2):
            got = extract.repair_entry_row(
                piece, ordered, set(), lines, pack, stored=state[0], basis=state[1], page_entries=[piece], **kw
            )
            if got is not None and len(got) == 1:
                state = got[0][1:]
            if state != (when, basis):
                broken.setdefault("an entry's repair differs from ingest", f"{where}: {(when, basis)} -> {state}")


def test_the_rules_hold_on_any_page(pack: MergedPack) -> None:
    rng = random.Random(20261225)  # noqa: S311 - a fixed seed makes the pages repeatable
    broken: dict[str, str] = {}
    started = time.perf_counter()
    for _ in range(5000):
        rows = made_up(rng)
        born = rng.choice([[], [BIRTH]])
        pointed = rng.choice([None, None, V, W, B])
        page = Page(pack, rows, born, pointed)
        where = f"{rows} born={bool(born)} pointed={pointed}"
        got = page.ingest()
        cited = date_repair.cited_with(page.fact, got.cite, page.ordered) if got.cite else page.fact
        ingested = (got.when, got.basis, cited, bool(got.date_word_ids))
        if born and got.when == BIRTH:
            broken.setdefault("ingest gave the recorded date of birth", where)
        again = page.repair(ingested)
        if again[:2] != ingested[:2]:
            broken.setdefault("repair of what ingest stored differs", f"{where}: {ingested[:2]} -> {again[:2]}")
        if (got.when, got.basis) == (None, None):
            plain = [
                " ".join(t for t in row.split() if t.rstrip(":").lower() not in ("dob", "born")) or "x" for row in rows
            ]
            birth_dates = {BIRTH, *dates.labelled_births(page.ordered, pack, ANCHOR)[1]}
            if plain != rows and Page(pack, plain, born, pointed).ingest().when not in (None, *birth_dates):
                broken.setdefault("a label withheld a date without a mark", where)
            if withheld_by_a_label(rows, born, 0, int(page.fact[-1][1:]) - 1):
                broken.setdefault("undated and unmarked because of a label", where)
        stored = rng.choice([None, VISIT, OTHER, BIRTH])
        basis = None if stored is None else rng.choice(["printed", "line_above", "please_check", "printed_century"])
        if stored is None and pointed and rng.random() < 0.5:
            basis = "please_check"  # refused before, and a pointer to read it from
        start = (stored, basis, page.fact, rng.random() < 0.5)
        once = page.repair(start)
        twice = page.repair(once)
        if born and once[0] == BIRTH and once != start:
            broken.setdefault("repair gave the recorded date of birth", f"{where} from {start[:2]}")
        if once[:2] != twice[:2]:
            broken.setdefault("repair is not idempotent", f"{where} from {start[:2]}: {once[:2]} -> {twice[:2]}")
        label_on_page = any(t.rstrip(":").lower() in ("dob", "born", "birth") for _, t in page.ordered)
        if label_on_page and basis == dates.PLEASE_CHECK and once[1] != dates.PLEASE_CHECK:
            broken.setdefault("a mark came off on a page with a birth label", f"{where} from {start[:2]}: {once[:2]}")
        if stored is not None and page.repair(start, checked=True) != start:
            broken.setdefault("a checked fact was touched", where)
        entry_rules(pack, page, rows, born, broken)
    assert not broken, "\n".join(f"{k}: {v}" for k, v in broken.items())
    assert time.perf_counter() - started < 120.0


def test_a_repair_of_an_entry_follows_the_reading_on_a_label_page(pack: MergedPack) -> None:
    """As the job runs them: reading a page takes no two-digit year and no line above; the repair may read both,
    but never past a label that keeps a date or has one behind a blank."""
    rng = random.Random(7)  # noqa: S311
    labels = [*LABELS, "DOB ____"]
    broken: list[str] = []
    for _ in range(4000):
        rows = []
        for _ in range(rng.randint(2, 5)):
            row = [rng.choice([B, V, W, "seen", "review", "12/06/18"]) for _ in range(rng.randint(0, 2))]
            if rng.random() < 0.4:
                row.insert(rng.randint(0, len(row)), rng.choice(labels))
            rows.append(" ".join(row) or "note")
        born = rng.choice([[], [BIRTH]])
        ordered, lines = laid_out(rows)
        starts = [i for i, (w, _) in enumerate(ordered, 1) if i == 1 or lines[w] != lines[ordered[i - 2][0]]]
        piece = extract.split_at_dated_lines(whole(ordered, rng.choice(starts)), ordered, set(), lines, pack, born)[0]
        read = extract.entry_date(piece, ordered, set(), pack, born, lines, len(ordered), received=ANCHOR)
        live = list(ordered)
        reading = date_repair.birth_reading(live, lines, pack, ANCHOR, born)
        if read[0] is not None or not (reading.soft or reading.blank):
            continue
        got = extract.repair_entry_row(
            piece, ordered, set(), lines, pack, stored=None, basis=read[1], dates_of_birth=born, anchor=ANCHOR,
            page_size=len(ordered), page_entries=[piece],
        )  # fmt: skip
        if got is not None and got[0][1] is not None:
            broken.append(f"{rows} born={bool(born)}: {read} -> {got[0][1:]}")
    assert not broken, f"{len(broken)}: {broken[:3]}"
