"""The fingerprint of a page's stored words (focused review, ninth review 1.5).

HMAC-SHA256 under a key derived from the case data key, over every word of the page in `n` order, with no
normalisation: equal fingerprints mean equal words within one case and nothing across cases. It is patient-class data:
never logged, never in Sentry or test output (rule 6), which is why the result prints as a placeholder.
"""

from __future__ import annotations

import hashlib
import hmac
import struct
from collections.abc import Sequence
from dataclasses import dataclass, field

from app.core.crypto import DataKey

_PURPOSE = b"avodeck-words-fingerprint"


@dataclass(frozen=True)
class WordForFingerprint:
    """One stored word, its text opened."""

    word_id: str
    n: int
    polygon: Sequence[float]
    text: bytes = field(repr=False)
    handwritten: bool = False
    struck: bool = False


class Fingerprint(bytes):
    """32 bytes that print as a placeholder."""

    def __repr__(self) -> str:
        return "<words>"

    __str__ = __repr__


def _sized(data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + data


def words_fingerprint(key: DataKey, words: Sequence[WordForFingerprint]) -> Fingerprint:
    """The words' fingerprint. `ValueError` if they are not in `n` order."""
    mac = hmac.new(hmac.new(key.plaintext, _PURPOSE, hashlib.sha256).digest(), digestmod=hashlib.sha256)
    before = None
    for word in words:
        if before is not None and word.n <= before:
            raise ValueError("the words are not in order of n")
        before = word.n
        mac.update(
            _sized(word.word_id.encode())
            + struct.pack(">q8f??", word.n, *word.polygon, word.handwritten, word.struck)  # 4-byte floats, as stored
            + _sized(word.text)
        )
    return Fingerprint(mac.digest())
