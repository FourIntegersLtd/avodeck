"""Set a page aside, or only suggest it, as the local admin role (`app/core/contracts/set_aside.py`)."""

from __future__ import annotations

import uuid
from typing import Literal

import psycopg

SetAside = Literal["quarantined", "replaced", "confirmed copy"]
SET_ASIDE: tuple[SetAside, ...] = ("quarantined", "replaced", "confirmed copy")


def mark_page(
    admin: psycopg.Connection, page: uuid.UUID, how: SetAside | Literal["suggested copy"], other: uuid.UUID
) -> None:
    """`other`: the page that replaced this one, or the page it is a copy of (not used for a quarantine)."""
    if how == "quarantined":
        admin.execute("update app.pages set quarantined = true where id = %s", (page,))
    elif how == "replaced":
        admin.execute("update app.pages set superseded_by_page_id = %s where id = %s", (other, page))
    else:
        admin.execute("update app.pages set duplicate_of_page_id = %s where id = %s", (other, page))
        admin.execute(
            "insert into app.page_analysis (page_id, bundle_id, duplicate_status)"
            " select id, bundle_id, %s from app.pages where id = %s"
            " on conflict (page_id) do update set duplicate_status = excluded.duplicate_status",
            (how.removesuffix(" copy"), page),
        )
