"""The report's "how the review was done" sentences: which kinds of software help were used (N-003). Task ids and
fixed wording keys only, never anything a model wrote; kept apart from the report builder."""

from __future__ import annotations

from collections.abc import Collection
from collections.abc import Set as AbstractSet
from typing import TYPE_CHECKING

from app.features.report.words import word

if TYPE_CHECKING:
    from app.features.report.assemble import Methodology

# The software reading the expert's words, and what says of each only that the words were sent: the opinion screen's
# check, and the report's own.
SENT = {"T-15a": "help_wording_opinion", "T-17": "help_wording_earlier"}
CHECKED = "help_wording"  # this draft's words were read: it covers both
WORDING_TASKS = frozenset(SENT)


def owed(listed: AbstractSet[str]) -> list[str]:
    """The keys of the sentences a report that does not claim its words were checked must print: one for each wording
    task the panel lists (`listed`)."""
    return [key for task, key in SENT.items() if task in listed]


def says_less(printed: Collection[str], listed: AbstractSet[str], language: str) -> bool:
    """The one rule for signing, the final check and the screen: whether a methodology of the paragraphs `printed`
    says less than the panel, which lists the tasks `listed`."""
    if word(language, CHECKED) in printed:
        return False
    return any(word(language, key) not in printed for key in owed(listed))


# The kinds of help in the order the report says them, each with the AI tasks (architecture 6) it covers.
_HELP: tuple[tuple[str, frozenset[str]], ...] = (
    ("help_read", frozenset({"ocr.page_read"})),
    ("help_second_reading", frozenset({"T-10"})),
    ("help_instructions", frozenset({"T-04"})),
    ("help_questions", frozenset({"T-06", "T-06b", "T-06c"})),
    ("help_facts", frozenset({"T-07b"})),
    ("help_missing", frozenset({"T-07c"})),
    ("help_links", frozenset({"T-11", "T-14a", "T-14b", "T-14c"})),
    ("help_checks", frozenset({"T-13a"})),
    ("help_wording", WORDING_TASKS),
    ("help_court", frozenset({"T-22a", "T-22b", "T-22c", "T-24"})),
)


def sentences(found: Methodology, language: str) -> list[str]:
    """One plain sentence per kind of help used: no task, model, region, prompt version or date (N-003). A task not
    listed above is still declared, by the general sentence."""
    used = {t.task_id for t in found.tasks}
    on_panel = frozenset(used)
    if found.wording_check_due is not None:
        # T-17 counts only for the words this draft prints; the opinion screen's check was used whatever came after,
        # and the report never says less than the panel
        used = used - {"T-17"} | ({"T-17"} if found.wording_check_due else set())
    said = []
    for key, tasks in _HELP:
        if key == "help_wording" and found.wording_check_due is False:
            said += [word(language, sent) for sent in owed(on_panel)]  # this draft's words were not read
            continue
        if not used & tasks:
            continue
        if key == "help_read":
            # one call a page, but a page read again is still one page, and no more than were read from an image
            calls = sum(t.calls for t in found.tasks if t.task_id in tasks)
            n = max(1, min(calls, found.pages_scanned or found.pages_total))
            said.append(word(language, "help_read_one" if n == 1 else "help_read_other", n=n))
        else:
            said.append(word(language, key))
    if used - frozenset().union(*(tasks for _, tasks in _HELP)):
        said.append(word(language, "help_other"))
    return said
