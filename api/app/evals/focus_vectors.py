"""Stored vectors for the focused review bundles, so the meaning search runs offline (decision 0048, point 10).

`make eval-focus-vectors` embeds every bundle row, and the question each bundle's issue gives, once with the pinned
local model (free, in this process, no network) and writes `vectors.npz` beside the bundles. A vector is kept under a
hash of the text it was made from, so a row or a pack word changed since has no vector instead of a wrong one. Each
number is two bytes: only the angle between two vectors is used, and one byte moved rows across the pack's thresholds.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

FILE = "vectors.npz"
Vector = tuple[float, ...]


def _key(kind: str, text: str) -> str:
    return hashlib.sha256(f"{kind}\0{text}".encode()).hexdigest()[:24]


@dataclass(frozen=True)
class Stored:
    model: str
    row_ids: tuple[str, ...]
    vectors: Mapping[str, Vector]

    def passage(self, text: str) -> Vector | None:
        """The vector of a row's text; None when that text was never embedded."""
        return self.vectors.get(_key("passage", text))

    def question(self, text: str) -> Vector | None:
        return self.vectors.get(_key("question", text))


def write(
    folder: Path, model: str, rows: Mapping[str, str], passages: Mapping[str, Vector], questions: Mapping[str, Vector]
) -> Path:
    """`rows`: row id to its text. `passages` and `questions`: text to its vector."""
    keyed = {_key("passage", t): v for t, v in passages.items()} | {
        _key("question", t): v for t, v in questions.items()
    }
    keys = sorted(keyed)
    path = folder / FILE
    np.savez_compressed(
        path,
        model=np.array(model),
        row_ids=np.array(sorted(rows)),
        keys=np.array(keys),
        vectors=np.stack([_small(keyed[k]) for k in keys]),
    )
    return path


def read(folder: Path) -> Stored | None:
    path = folder / FILE
    if not path.is_file():
        return None
    with np.load(path, allow_pickle=False) as data:
        return Stored(
            model=str(data["model"]),
            row_ids=tuple(str(i) for i in data["row_ids"]),
            vectors={str(k): tuple(float(x) for x in v) for k, v in zip(data["keys"], data["vectors"], strict=True)},
        )


def _small(vector: Sequence[float]) -> np.ndarray:
    values = np.asarray(vector, dtype=np.float64)
    small: np.ndarray = np.round(values * (32767 / np.abs(values).max())).astype(np.int16)
    return small
