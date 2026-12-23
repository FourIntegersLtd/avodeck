"""N-018: T-04 also suggests the firm, the other side and who the case is about.

The date of birth is never asked of the model: the identifier strip takes it out of the letter (rule 7), so
code offers the one the strip itself found, citing the letter's words.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.features.setup.ai_tasks import PREFILL_FIELDS, t04
from app.features.setup.jobs import check_suggestion, date_of_birth_suggestion
from tests.support.packs import BOTH, Combo
from tests.unit.test_setup_prefill_checks import ids, item, letter_of, pack_for

NAME_FIELDS = ("instructing_party_firm", "other_side_name", "subject_name")
BORN = {"gb-eaw": (["Date", "of", "birth", "4", "March", "1961)."], 3), "zz-test": (["Birthdate:", "3/4/1961."], 1)}


def schema_fields(pack: Any) -> list[str]:
    return list(t04(pack).schema["properties"]["suggestions"]["items"]["properties"]["field"]["enum"])


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
def test_the_model_is_asked_for_names_but_never_for_a_date_of_birth(combo: Combo) -> None:
    asked = schema_fields(pack_for(combo))
    assert set(NAME_FIELDS) <= set(asked)
    assert "subject_date_of_birth" not in asked
    assert "subject_date_of_birth" in PREFILL_FIELDS


@pytest.mark.parametrize("field", NAME_FIELDS)
@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
def test_a_new_name_field_is_the_letters_own_words_and_never_a_placeholder(combo: Combo, field: str) -> None:
    pack = pack_for(combo)
    letter = letter_of("About", "Jane", "Sample", "today")
    assert check_suggestion(letter, pack, item(field, "jane sample", ids(1, 2))) == (ids(1, 2), "Jane Sample")
    assert check_suggestion(letter, pack, item(field, "John Other", ids(1, 2))) is None
    letter.masked["w1"] = "[NAME_1]"
    assert check_suggestion(letter, pack, item(field, "[NAME_1] Sample", ids(1, 2))) is None


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
def test_a_date_of_birth_from_the_model_is_refused(combo: Combo) -> None:
    letter = letter_of("born", "1961-03-04")
    assert check_suggestion(letter, pack_for(combo), item("subject_date_of_birth", "1961-03-04", ["w1"])) is None


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
def test_the_date_of_birth_the_strip_found_is_offered_with_its_words(combo: Combo) -> None:
    words, start = BORN[combo.jurisdiction]
    found = date_of_birth_suggestion(letter_of(*words), pack_for(combo))
    cited = ids(start, len(words) - start)
    assert found == (cited, "1961-03-04")


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
def test_two_different_dates_of_birth_or_none_offer_nothing(combo: Combo) -> None:
    pack = pack_for(combo)
    words = BORN[combo.jurisdiction][0]
    other = [w.replace("1961", "1958") for w in words]
    assert date_of_birth_suggestion(letter_of(*words, *other), pack) is None
    assert date_of_birth_suggestion(letter_of(*words, *words), pack) is not None
    assert date_of_birth_suggestion(letter_of("Seen", "on", "4", "March", "2024."), pack) is None
