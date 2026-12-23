"""The launch packs give a form for a registration body, so "abc" is refused for it (N-040)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from app.core.packs import load_library
from app.features.setup.routes_profile import _number_fits, _registration_fault
from tests.support.packs import FIXTURE_ROOT, LAUNCH, LAUNCH_ROOT


def test_letters_are_refused_where_the_body_has_a_form_and_taken_where_it_has_none() -> None:
    library = load_library(LAUNCH_ROOT, FIXTURE_ROOT)
    pack = library.combine(*LAUNCH.codes)
    body = next(b for b in pack.registration_bodies() if pack.registration_number_format(b))
    state = SimpleNamespace(packs=library, region="uk")
    request: Any = SimpleNamespace(app=SimpleNamespace(state=state))
    assert not _number_fits(request, LAUNCH.codes[0], body, "abc")
    assert _number_fits(request, LAUNCH.codes[0], "Another body", "abc")


def test_a_number_with_no_body_chosen_asks_for_the_body_first() -> None:
    library = load_library(LAUNCH_ROOT, FIXTURE_ROOT)
    state = SimpleNamespace(packs=library, region="uk")
    request: Any = SimpleNamespace(app=SimpleNamespace(state=state))
    assert _registration_fault(request, LAUNCH.codes[0], None, "1234567") == "registration_body"
    assert _registration_fault(request, LAUNCH.codes[0], None, "") is None
    assert _registration_fault(request, LAUNCH.codes[0], "Another body", "abc") is None
