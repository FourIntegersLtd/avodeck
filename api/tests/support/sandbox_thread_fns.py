"""What a parser child sees of its native thread pools. Run inside the child (`app.core.sandbox.run`)."""

from __future__ import annotations

import os

POOL_VARIABLES = ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS")


def pool_variables() -> dict[str, str | None]:
    return {name: os.environ.get(name) for name in POOL_VARIABLES}


def hash_then_count_threads(thumbnail: bytes) -> tuple[int, int]:
    """The picture hash, and the process's threads afterwards (Linux: `/proc/self/status`)."""
    from app.features.pipeline import parsing

    value = parsing.picture_hash(thumbnail)
    with open("/proc/self/status") as status:
        threads = next(int(line.split()[1]) for line in status if line.startswith("Threads:"))
    return value, threads
