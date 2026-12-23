"""The one check for an email address that papers or a report are sent to.

`is_email` for code; `EMAIL_PATTERN` for a pydantic `Field(pattern=...)`, with `max_length=EMAIL_MAX` beside it.
name@domain.ending: one "@", no spaces, no character that would add a recipient or a header to a `mailto:` link,
no empty part between the dots and an ending of two characters or more.
"""

from __future__ import annotations

import re

EMAIL_MAX = 320
_PART = r'[^@\s,;?&<>"]'
_LABEL = r'[^@\s,;?&<>".]'
EMAIL_PATTERN = rf"^{_PART}+@{_LABEL}+(\.{_LABEL}+)*\.{_LABEL}{{2,}}$"
_EMAIL = re.compile(EMAIL_PATTERN)


def is_email(value: str | None) -> bool:
    return value is not None and len(value) <= EMAIL_MAX and _EMAIL.fullmatch(value) is not None
