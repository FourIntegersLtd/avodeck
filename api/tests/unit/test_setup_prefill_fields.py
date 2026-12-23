"""N-018: T-04 also suggests the firm and the other side.

R4-11 (rule 7): the model is never asked for the name or date of birth of the person the case is about.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.features.setup.ai_tasks import PREFILL_FIELDS, t04
from app.features.setup.jobs import check_suggestion
from tests.support.packs import BOTH, Combo
from tests.unit.test_setup_prefill_checks import ids, item, letter_of, pack_for

NAME_FIELDS = ("instructing_party_firm", "other_side_name")
SUBJECT_FIELDS = ("subject_name", "subject_date_of_birth")


def schema_fields(pack: Any) -> list[str]:
    return list(t04(pack).schema["properties"]["suggestions"]["items"]["properties"]["field"]["enum"])


@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
def test_the_model_is_asked_for_names_but_never_for_who_the_case_is_about(combo: Combo) -> None:
    pack = pack_for(combo)
    asked = schema_fields(pack)
    assert set(NAME_FIELDS) <= set(asked)
    assert not set(SUBJECT_FIELDS) & (set(asked) | set(PREFILL_FIELDS))
    assert not any(field in t04(pack).system for field in SUBJECT_FIELDS)


@pytest.mark.parametrize("field", NAME_FIELDS)
@pytest.mark.parametrize("combo", BOTH, ids=lambda c: c.jurisdiction)
def test_a_new_name_field_is_the_letters_own_words_and_never_a_placeholder(combo: Combo, field: str) -> None:
    pack = pack_for(combo)
    letter = letter_of("About", "Jane", "Sample", "today")
    assert check_suggestion(letter, pack, item(field, "jane sample", ids(1, 2))) == (ids(1, 2), "Jane Sample")
    assert check_suggestion(letter, pack, item(field, "John Other", ids(1, 2))) is None
    letter.masked["w1"] = "[NAME_1]"
    assert check_suggestion(letter, pack, item(field, "[NAME_1] Sample", ids(1, 2))) is None
