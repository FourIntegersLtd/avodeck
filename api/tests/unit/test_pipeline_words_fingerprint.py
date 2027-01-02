"""The words fingerprint (ninth review 1.5): keyed per case, over every stored word field, never printed."""

from __future__ import annotations

import dataclasses
import logging
from typing import Any

import pytest

from app.core.crypto import DataKey
from app.core.words_fingerprint import WordForFingerprint, words_fingerprint

KEY = DataKey(plaintext=b"k" * 32, wrapped=b"")
OTHER_KEY = DataKey(plaintext=b"j" * 32, wrapped=b"")
BOX = (0.1, 0.1, 0.2, 0.1, 0.2, 0.2, 0.1, 0.2)
WORDS = [
    WordForFingerprint("p1w1", 1, BOX, b"zzalpha", False, False),
    WordForFingerprint("p1w2", 2, BOX, b"zzbeta", False, False),
]
CHANGES = [
    {"word_id": "p1w9"},
    {"n": 7},
    {"polygon": (*BOX[:7], 0.3)},
    {"text": b"zzalphb"},
    {"text": b"zzAlpha"},
    {"handwritten": True},
    {"struck": True},
]


@pytest.mark.parametrize("change", CHANGES)
def test_any_word_field_change_changes_the_fingerprint(change: dict[str, Any]) -> None:
    changed = [dataclasses.replace(WORDS[0], **change), *WORDS[1:]]
    changed.sort(key=lambda w: w.n)
    assert bytes(words_fingerprint(KEY, changed)) != bytes(words_fingerprint(KEY, WORDS))


def test_text_boundaries_are_not_ambiguous() -> None:
    first = [WordForFingerprint("p1w1", 1, BOX, b"ab", False, False)]
    second = [WordForFingerprint("p1w1a", 1, BOX, b"b", False, False)]
    assert bytes(words_fingerprint(KEY, first)) != bytes(words_fingerprint(KEY, second))


def test_words_must_be_in_n_order() -> None:
    with pytest.raises(ValueError, match="order"):
        words_fingerprint(KEY, list(reversed(WORDS)))


def test_fingerprint_is_32_bytes_and_zero_words_hash_too() -> None:
    assert len(words_fingerprint(KEY, WORDS)) == 32
    assert len(words_fingerprint(KEY, [])) == 32
    assert bytes(words_fingerprint(KEY, WORDS)) == bytes(words_fingerprint(KEY, list(WORDS)))


def test_fingerprint_is_keyed_per_case() -> None:
    assert bytes(words_fingerprint(KEY, WORDS)) != bytes(words_fingerprint(OTHER_KEY, WORDS))


def test_fingerprint_never_appears_in_repr_or_logs(caplog: pytest.LogCaptureFixture) -> None:
    found = words_fingerprint(KEY, WORDS)
    raw = bytes(found)
    caplog.set_level(logging.DEBUG)
    logging.getLogger("app.test").info("%s %r %s", found, found, [found])
    for shown in (repr(found), str(found), f"{found}", caplog.text):
        assert raw.hex() not in shown
        assert repr(raw)[2:-1] not in shown
