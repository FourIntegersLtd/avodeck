"""When records were received (screen S08): never after today in the court's time zone."""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo


def in_future(received_on: dt.date, timezone: str, now: dt.datetime) -> bool:
    return received_on > now.astimezone(ZoneInfo(timezone)).date()
