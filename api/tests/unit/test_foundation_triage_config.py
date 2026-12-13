"""core/config.py: the bug report relay's address and secret come from the cell config (rule 5).

Both are optional: a cell with none set sends nothing. The secret is hidden from repr so it never reaches a log.
"""

from __future__ import annotations

from app.core.config import triage_settings


def test_reads_the_relay_address_and_secret_from_the_cell_config() -> None:
    settings = triage_settings({"TRIAGE_WEBHOOK_URL": " https://relay.test/r ", "TRIAGE_WEBHOOK_SECRET": " zz-s "})
    assert (settings.url, settings.secret) == ("https://relay.test/r", "zz-s")


def test_unset_or_blank_is_none() -> None:
    assert (triage_settings({}).url, triage_settings({}).secret) == (None, None)
    blank = triage_settings({"TRIAGE_WEBHOOK_URL": " ", "TRIAGE_WEBHOOK_SECRET": ""})
    assert (blank.url, blank.secret) == (None, None)


def test_the_secret_never_shows_in_repr() -> None:
    assert "zz-secret" not in repr(triage_settings({"TRIAGE_WEBHOOK_SECRET": "zz-secret"}))
