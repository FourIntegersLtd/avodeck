"""U-040: "Where you're signed in" names a device by browser and machine, never by its raw browser string."""

from __future__ import annotations

import pytest

from app.core.auth.session import DEVICE_LABEL_MAX, readable_device

WEBKIT = "AppleWebKit/537.36 (KHTML, like Gecko)"
MAC = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"
WINDOWS = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"


@pytest.mark.parametrize(
    ("agent", "name"),
    [
        (f"{MAC} {WEBKIT} Chrome/141.0.0.0 Safari/537.36", "Chrome on Mac"),
        (f"{WINDOWS} {WEBKIT} Chrome/141.0.0.0 Safari/537.36 Edg/141.0.0.0", "Edge on Windows"),
        (f"{MAC} AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15", "Safari on Mac"),
        ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Version/18.0 Safari/604.1", "Safari on iPhone"),
        ("Mozilla/5.0 (iPad; CPU OS 18_0 like Mac OS X) CriOS/141.0 Safari/604.1", "Chrome on iPad"),
        ("Mozilla/5.0 (Linux; Android 10; K) Chrome/141.0 Mobile Safari/537.36", "Chrome on Android"),
        ("Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0", "Firefox on Linux"),
        (f"{MAC} {WEBKIT}", "Mac"),  # an older row, cut short before the browser's name
        ("Mozilla/5.0 (Unknown)", ""),
        ("Chrome on Windows", "Chrome on Windows"),
        ("", ""),
    ],
)
def test_a_browser_string_becomes_a_short_name(agent: str, name: str) -> None:
    assert readable_device(agent) == name


def test_anything_else_still_fits_the_column() -> None:
    assert len(readable_device("x" * 500)) == DEVICE_LABEL_MAX
