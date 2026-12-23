"""The subject's own name, other names and date of birth, sealed under the case key (rule 7).

Slice C stores them (table `case_subject_identity`, migration 0396); only the named expert writes them
and only the worker and AI paths open them. They are identifiers: never log them (rule 6).
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import date

import dateparser
from psycopg import AsyncConnection

from app.core.crypto import CaseCrypto
from app.core.packs import MergedPack

SUBJECT_NAME = "subject_name"
SUBJECT_OTHER_NAMES = "subject_other_names"
SUBJECT_DOB = "subject_dob"


_NUMBERS = re.compile(r"(\d+)\s*[/.\- ]\s*(\d+)\s*[/.\- ]\s*(\d+)\.?")
_FOUR_FIGURES = re.compile(r"(?<!\d)\d{4}(?!\d)")


def read_date_of_birth(text: str, pack: MergedPack) -> date | None:
    """A whole date of birth with a four-figure year, not in the future; else None.

    Numbers are read in the pack's date order (or year first), never in another order when a month or day
    cannot be: a guessed date would leave the real one in what the model is sent (rule 7)."""
    written = text.strip()
    if numbers := _NUMBERS.fullmatch(written):
        parts = numbers.groups()
        named = dict(zip("YMD" if len(parts[0]) == 4 else pack.date_order, parts, strict=True))
        if len(named["Y"]) != 4:
            return None
        try:
            born = date(int(named["Y"]), int(named["M"]), int(named["D"]))
        except ValueError:
            return None
    else:
        got = dateparser.parse(
            written,
            languages=[pack.language],
            settings={
                "DATE_ORDER": pack.date_order,
                "REQUIRE_PARTS": ["day", "month", "year"],
                "STRICT_PARSING": True,
            },
        )
        if got is None or not _FOUR_FIGURES.search(written):
            return None
        born = got.date()
    return born if born <= date.today() else None


async def save_identity(
    conn: AsyncConnection,
    crypto: CaseCrypto,
    case_id: uuid.UUID,
    *,
    name: str,
    other_names: list[str],
    date_of_birth: date | None,
) -> None:
    sealed_name = await crypto.encrypt(conn, case_id, name.encode(), purpose=SUBJECT_NAME)
    sealed_other = await crypto.encrypt(conn, case_id, json.dumps(other_names).encode(), purpose=SUBJECT_OTHER_NAMES)
    sealed_dob = (
        await crypto.encrypt(conn, case_id, date_of_birth.isoformat().encode(), purpose=SUBJECT_DOB)
        if date_of_birth
        else None
    )
    await conn.execute(
        "insert into app.case_subject_identity (case_id, name, other_names, date_of_birth)"
        " values (%s, %s, %s, %s) on conflict (case_id) do update set name = excluded.name,"
        " other_names = excluded.other_names, date_of_birth = excluded.date_of_birth",
        (case_id, sealed_name, sealed_other, sealed_dob),
    )


async def name_recorded(conn: AsyncConnection, case_id: uuid.UUID) -> bool:
    """The API's answer to whether the person the case is about is named, without reading who they are."""
    cur = await conn.execute("select app.case_identity_recorded(%s)", (case_id,))
    row = await cur.fetchone()
    return bool(row and row[0])
