"""Rule 7: identifiers out before AI (architecture 6.1 M9, 6.2.1).

`pii.strip` removes the names on the case's name list, the identifiers the case's jurisdiction pack
recognises (a modulus-11 check-digit number and a postcode under the launch pack, a `ZZ-ID-`
number under the fixture pack) and dates of birth, labelled or known. Dates of events stay: the
model needs them. Every value below is made up.
"""

from __future__ import annotations

from datetime import date

import pytest

from app.core.ai import pii
from app.core.packs import MergedPack, PackLibrary, default_library
from tests.support.ai import NAME, mod11_number, spaced
from tests.support.packs import FIXTURE, LAUNCH, Combo


@pytest.fixture(scope="module")
def library() -> PackLibrary:
    return default_library()


def merged(library: PackLibrary, combo: Combo) -> MergedPack:
    return library.combine(*combo.codes)


def assert_gone(text: str, *values: str) -> None:
    for value in values:
        assert value.lower() not in text.lower(), "an identifier survived stripping"


def test_launch_pack_names_numbers_postcodes_and_dates_of_birth_are_removed(library: PackLibrary) -> None:
    number = mod11_number("943476591")
    text = (
        f"Patient: {NAME}. Number {spaced(number)}. Address 12 High Street, ZZ9 9ZZ. DOB: 12/03/1961.\n"
        f"Seen 14/03/2020: PEMBERTON-VALE, Ada complains of cough. Mrs Pemberton-Vale advised. Ref {number}."
    )
    out = pii.strip(text, pack=merged(library, LAUNCH), names=[NAME])
    assert_gone(out.text, NAME, "Pemberton-Vale", "Ada ", spaced(number), number, "ZZ9 9ZZ", "12/03/1961")
    assert "14/03/2020" in out.text, "an event date was removed"
    assert "cough" in out.text
    assert sum(out.counts.values()) >= 7


def test_a_number_failing_the_check_digit_is_not_an_identifier(library: PackLibrary) -> None:
    out = pii.strip("Lab batch 123 456 7890 received.", pack=merged(library, LAUNCH))  # noqa: B005
    assert "123 456 7890" in out.text
    assert sum(out.counts.values()) == 0


def test_known_dates_of_birth_are_removed_in_any_written_form_and_event_dates_stay(library: PackLibrary) -> None:
    text = "Born 1961-03-12. Also written 12.03.1961 and 12 March 1961 and 12/3/61. Seen 12/03/2020 and 13/03/1961."
    out = pii.strip(text, pack=merged(library, LAUNCH), dates_of_birth=[date(1961, 3, 12)])
    assert_gone(out.text, "1961-03-12", "12.03.1961", "12 March 1961", "12/3/61")
    assert "12/03/2020" in out.text
    assert "13/03/1961" in out.text


def test_fixture_pack_identifiers_and_date_order_drive_stripping(library: PackLibrary) -> None:
    """Rule 11: the same code strips the fixture jurisdiction's identifier and reads its dates month first."""
    text = f"{NAME} ZZ-ID-123456 Birthdate: 07/04/1950. Known birthday 03/12/1961. Seen 12/03/1961 and 04/05/2021."
    out = pii.strip(text, pack=merged(library, FIXTURE), names=[NAME], dates_of_birth=[date(1961, 3, 12)])
    assert_gone(out.text, NAME, "ZZ-ID-123456", "07/04/1950", "03/12/1961")
    assert "12/03/1961" in out.text, "read month first, 12/03/1961 is not the date of birth"
    assert "04/05/2021" in out.text


def test_the_same_value_gets_the_same_placeholder(library: PackLibrary) -> None:
    out = pii.strip(f"{NAME} called. {NAME} called again.", pack=merged(library, LAUNCH), names=[NAME])
    first, second = (part.strip() for part in out.text.split("called")[:2])
    assert first.startswith("[") and first == second.lstrip(". ")


def test_stripping_result_never_shows_the_original_in_its_repr(library: PackLibrary) -> None:
    out = pii.strip(f"{NAME} seen.", pack=merged(library, LAUNCH), names=[NAME])
    assert "Pemberton" not in repr(out)


def test_the_ids_a_prompt_uses_to_name_rows_survive_stripping(library: PackLibrary) -> None:
    """A prompt names each row by its id so the model can point back at it (architecture 6.2). A digit
    run inside an id can look like a phone or record number: if it is replaced the model is shown an id
    that belongs to nothing, and its answer cannot be linked back. Both ids below are made up."""
    ids = ("add18449-b555-4514-84d1-030772676465", "3c9f0e21-7d44-4a66-9b10-020773441620")
    text = "\n".join(f"[paragraph {one}] The later visit is noted." for one in ids)
    out = pii.strip(text, pack=merged(library, LAUNCH), names=[NAME])
    for one in ids:
        assert one in out.text, "an id was mangled by stripping"
    assert sum(out.counts.values()) == 0


# Made-up values shaped like the ones OCR gave back from the synthetic bundle (check digit valid).
BORN = date(1969, 3, 14)
NOISY_NUMBERS = ["999 447 1015", "999.447 1015", "999 .447 1015", "999:447 1015", "999 447.1015", "999-447-1015"]
SURROUNDS = ["Seen {} today.", "({})", "[{}]", "NHS number: {}, GP letter", "{}.", "{};", "No.{}"]


@pytest.mark.parametrize("written", NOISY_NUMBERS)
@pytest.mark.parametrize("sentence", SURROUNDS)
def test_an_identifier_number_with_ocr_noise_between_its_groups_is_removed(
    library: PackLibrary, written: str, sentence: str
) -> None:
    out = pii.strip(sentence.format(written), pack=merged(library, LAUNCH))
    assert "447" not in out.text and "1015" not in out.text, "an identifier number survived stripping"
    assert out.counts.get("NHS_NUMBER") == 1


@pytest.mark.parametrize("written", ["123.456 7890", "123 .456 7890", "123:456 7890"])
def test_a_noisy_number_failing_the_check_digit_is_still_not_an_identifier(library: PackLibrary, written: str) -> None:
    out = pii.strip(f"Lab batch {written} received.", pack=merged(library, LAUNCH))
    assert written in out.text
    assert sum(out.counts.values()) == 0


@pytest.mark.parametrize("written", ["NM4 7QT", "NM47QT", "NM4  7QT", "nm4 7qt"])
@pytest.mark.parametrize("sentence", ["{}", "{} is the address.", "({})", "Lives at {}.", "Line one.\n{}\nLine three."])
def test_a_postcode_is_removed_at_the_start_of_a_line_and_whatever_its_spacing(
    library: PackLibrary, written: str, sentence: str
) -> None:
    """A line that starts with a postcode must not be taken for a word-per-line prompt's id ("NM4 " is not one)."""
    out = pii.strip(sentence.format(written), pack=merged(library, LAUNCH))
    assert "7qt" not in out.text.lower(), "a postcode survived stripping"
    assert out.counts.get("POSTCODE") == 1


@pytest.mark.parametrize(
    "written",
    ["14/03/1969", "(14/03/1969)", "14-Mar-1969", "(14-Mar-1969)", "14.03.1969", "14 / 03 / 1969", "14/03/69"],
)
@pytest.mark.parametrize(
    "sentence",
    ["Born {}.", "SMITH, Ada ({}) seen", "Ada Smith{} seen", "DOB:{}", "seen;{};ok", "{}", "-{}-", "{}\nNext line"],
)
def test_a_known_date_of_birth_is_removed_with_brackets_and_punctuation_attached(
    library: PackLibrary, written: str, sentence: str
) -> None:
    out = pii.strip(sentence.format(written), pack=merged(library, LAUNCH), dates_of_birth=[BORN])
    assert "1969" not in out.text and "14/03/69" not in out.text, "a date of birth survived stripping"
    assert out.counts.get("DATE_OF_BIRTH") == 1


def test_a_date_of_birth_beside_a_hyphenated_name_is_removed_and_event_dates_stay(library: PackLibrary) -> None:
    text = "PEMBERTON-VALE, Ada (14/03/1969) seen 14-Mar-2021 and 15-Mar-1969."
    out = pii.strip(text, pack=merged(library, LAUNCH), names=[NAME], dates_of_birth=[BORN])
    assert_gone(out.text, "Pemberton", "14/03/1969")
    assert "14-Mar-2021" in out.text and "15-Mar-1969" in out.text, "an event date was removed"


# The same shapes under the fixture jurisdiction (month first, other identifiers): no pattern is launch-pack-only.
FIXTURE_BORN = date(1961, 3, 12)


@pytest.mark.parametrize("written", ["03/12/1961", "(03/12/1961)", "12-Mar-1961", "(12-MAR-1961)", "Mar-12-1961"])
def test_fixture_pack_a_known_date_of_birth_is_removed_in_brackets_and_with_month_words(
    library: PackLibrary, written: str
) -> None:
    text = f"{NAME} {written} seen. Seen 12/03/1961 and 13-Mar-1961."
    out = pii.strip(text, pack=merged(library, FIXTURE), names=[NAME], dates_of_birth=[FIXTURE_BORN])
    assert written not in out.text
    assert "12/03/1961" in out.text, "month first: 12/03/1961 is 3 December, an event date"
    assert "13-Mar-1961" in out.text


@pytest.mark.parametrize("written", ["Z4 77Z", "Z477Z", "Z4  77Z"])
def test_fixture_pack_an_address_code_at_the_start_of_a_line_is_removed(library: PackLibrary, written: str) -> None:
    out = pii.strip(f"{written}\nSeen again.", pack=merged(library, FIXTURE))
    assert "77Z" not in out.text, "an address code survived stripping"
    assert out.counts.get("ZZ_AREA") == 1


def test_fixture_pack_word_per_line_prompts_still_keep_their_ids(library: PackLibrary) -> None:
    out = pii.strip("w1\tZ4\nw2\t77Z\nw3\tseen", pack=merged(library, FIXTURE))  # noqa: B005
    assert [line.split("\t")[0] for line in out.text.split("\n")] == ["w1", "w2", "w3"]
    assert "77Z" not in out.text


@pytest.mark.parametrize("sep", ["\t", " "])
@pytest.mark.parametrize("word", ["2nd", "1st", "3rd", "5AB", "5ab", "9th"])
def test_a_row_id_followed_by_a_word_that_looks_like_the_end_of_a_postcode_keeps_its_id(
    library: PackLibrary, sep: str, word: str
) -> None:
    """`w12<tab>2nd` reads like the postcode `W12 2ND`. In a word-per-line prompt it is a row id and a word: the id
    must stay (the answer cites it) and the word is not an identifier."""
    text = f"w11{sep}the\nw12{sep}{word}\nw13{sep}dose"
    out = pii.strip(text, pack=merged(library, LAUNCH))
    assert out.text == text
    assert sum(out.counts.values()) == 0


def test_a_row_id_of_the_p_w_form_keeps_its_id_before_an_ordinal(library: PackLibrary) -> None:
    text = "p1w4\tthe\np1w5\t2nd\np1w6\tdose"
    assert pii.strip(text, pack=merged(library, LAUNCH)).text == text


def test_fixture_pack_a_row_id_before_a_word_shaped_like_an_address_code_keeps_its_id(library: PackLibrary) -> None:
    text = "z4\tthe\nz5\t77z\nz6\tdose"
    out = pii.strip(text, pack=merged(library, FIXTURE))
    assert [line.split("\t")[0] for line in out.text.split("\n")] == ["z4", "z5", "z6"]
    assert out.text == text


@pytest.mark.parametrize(
    ("written", "gone"),
    [
        ("12 High Street, ZZ9 9ZZ", ["12 High Street"]),
        ("Flat 2, 14 Elm Grove, Exampleton, ZZ9 9ZZ", ["Flat 2", "14 Elm Grove"]),
        ("7a St Mary's Road", ["7a St Mary's Road"]),
        ("3, Orchard Close", ["Orchard Close"]),
        ("221 QUEENS AVENUE", ["QUEENS AVENUE"]),
        ("48 Mill Lane\nLittle Exampleton\nZZ9 9ZZ", ["48 Mill Lane"]),
    ],
)
def test_street_addresses_are_removed(library: PackLibrary, written: str, gone: list[str]) -> None:
    """Architecture 6.2.1: addresses are replaced before every model call, not only their postcode."""
    out = pii.strip(f"Dear Doctor, the patient's address: {written}. She has a cough.", pack=merged(library, LAUNCH))
    assert_gone(out.text, *gone)
    assert "[ADDRESS_1]" in out.text
    assert "She has a cough." in out.text


def test_a_street_address_sent_one_word_per_line_is_removed(library: PackLibrary) -> None:
    words = ["Lives", "at", "12", "High", "Street,", "alone."]
    text = "\n".join(f"w{i}\t{word}" for i, word in enumerate(words, start=1))
    out = pii.strip(text, pack=merged(library, LAUNCH))
    assert_gone(out.text, "\t12\n", "High", "Street")
    assert "w1\tLives" in out.text and "w6\talone." in out.text


@pytest.mark.parametrize(
    "clinical",
    [
        "Listed for 3 March Court hearing.",
        "Pain for 2 weeks, worse on the drive to work.",
        "Took 2 Paracetamol tablets the same way.",
        "Reviewed on 14/03/2020 Lane clinic.",
        "In 2019 road traffic collision.",
        "Grade 2 St John ambulance attended.",
    ],
)
def test_clinical_wording_is_not_taken_for_an_address(library: PackLibrary, clinical: str) -> None:
    out = pii.strip(clinical, pack=merged(library, LAUNCH))
    assert out.text == clinical


def test_the_fixture_pack_decides_what_an_address_looks_like(library: PackLibrary) -> None:
    """Rule 11: street words belong to the jurisdiction."""
    text = "Lives at 12 Nowhere Zway. Seen at 12 High Street."
    out = pii.strip(text, pack=merged(library, FIXTURE))
    assert "Nowhere" not in out.text
    assert "12 High Street" in out.text


@pytest.mark.parametrize(
    "clinical",
    [
        "REVIEW IN 2 WEEKS CLOSE MONITORING",
        "48 HOURS CLOSE OBSERVATION",
        "500 MG TABLETS\nHIGH STREET",
        "12 Mar 14 Dr Peter Lane",
        "Completed the 6 Minute Walk test.",
        "Seen 3 times on the road.",
        "Took 2 more on the way.",
    ],
)
def test_doses_intervals_and_dates_survive_the_address_rule(library: PackLibrary, clinical: str) -> None:
    assert pii.strip(clinical, pack=merged(library, LAUNCH)).text == clinical


@pytest.mark.parametrize("address", ["12 high street", "12-14 High Street", "12 Oak Walk", "12 Broadway"])
def test_these_address_shapes_are_removed(library: PackLibrary, address: str) -> None:
    out = pii.strip(f"Lives at {address}. She has a cough.", pack=merged(library, LAUNCH))
    assert out.text == "Lives at [ADDRESS_1]. She has a cough."


@pytest.mark.parametrize(
    ("written", "gone"),
    [
        ("Lives at 12 meadow close, ZZ9 9ZZ.", "meadow close"),
        ("Lives at 4 old mill way, exampleton.", "old mill way"),
        ("Lives at Rose Cottage, Mill Lane.", "Rose Cottage"),
        ("Home: Hill Farm, ZZ9 9ZZ.", "Hill Farm"),
    ],
)
def test_unnumbered_houses_and_small_letter_close_or_way_are_removed(
    library: PackLibrary, written: str, gone: str
) -> None:
    assert_gone(pii.strip(written, pack=merged(library, LAUNCH)).text, gone)


@pytest.mark.parametrize(
    "clinical",
    [
        "keep 2 eyes close to the screen",
        "took 1 step either way",
        "review in 2 weeks close monitoring, then stop",
        "Stayed at the Nursing Home, then discharged.",
        "Dressing changed at Health House, then home.",
    ],
)
def test_small_letter_close_and_way_and_house_words_in_clinical_text_survive(
    library: PackLibrary, clinical: str
) -> None:
    assert pii.strip(clinical, pack=merged(library, LAUNCH)).text == clinical


@pytest.mark.parametrize(
    "written",
    [
        "Penicillin Allergy Rose Cottage, Mill Lane.",
        "Warfarin Stopped. Rose Cottage, Mill Lane.",
        "penicillin allergy rose cottage, mill lane.",
    ],
)
def test_a_house_name_with_no_anchor_is_left(library: PackLibrary, written: str) -> None:
    """R5-01, R6-01: what stands before the house name may be an allergy or a drug."""
    assert pii.strip(written, pack=merged(library, LAUNCH)).text == written


@pytest.mark.parametrize(
    "clinical",
    [
        "2 wounds healing close, no infection",
        "1 suture close, dressing",
        "Tube 2 fingers part way, resited",
        "1 syringe drive, running",
    ],
)
def test_wound_and_tube_notes_are_not_addresses(library: PackLibrary, clinical: str) -> None:
    assert pii.strip(clinical, pack=merged(library, LAUNCH)).text == clinical


@pytest.mark.parametrize(
    "address",
    [
        "ROSE COTTAGE, MILL LANE",
        "rose cottage, mill lane",
        "The Old Rectory, Church Road",
        "Rose Bungalow, Mill Lane",
        "Rose Cottage, Oxted, RH8 0AA",
        "Rose Cottage, 3 Mill Lane",
    ],
)
def test_named_houses_are_removed_in_any_case(library: PackLibrary, address: str) -> None:
    out = pii.strip(f"Lives at {address}. She has a cough.", pack=merged(library, LAUNCH))
    assert out.text.startswith("Lives at [ADDRESS_1]"), out.text
    assert out.text.endswith("She has a cough.")
    words = address.replace(",", "").replace("Oxted", "").split()  # a town is not part of the shape (R6-01)
    assert_gone(out.text, *[w for w in words if len(w) > 3])


def test_a_small_letter_drive_is_removed_only_when_anchored(library: PackLibrary) -> None:
    pack = merged(library, LAUNCH)
    assert_gone(pii.strip("12 meadow drive, oxted RH8 0AA", pack=pack).text, "meadow drive")
    assert pii.strip("12 meadow drive, oxted", pack=pack).text == "12 meadow drive, oxted"


@pytest.mark.parametrize(
    "clinical",
    [
        "Epworth score 18 should not drive, informed.",
        "COPD stage 3 reduced respiratory drive, drowsy.",
        "2 low sex drive, fatigue.",
        "Manor House\nLeft Hip Row",
        "penicillin cottage, mill lane",
        "Nursing home 3 ulcers nearly close",
        "At home 2 wounds healing close, no infection",
        "Home: 2 falls on the way",
        "Penicillin Allergy Rose Cottage, Mill Lane",
        "Tube 2 fingers part way, resited",
        "2 WEEKS CLOSE",
        "Amoxicillin 500\nHIGH STREET",
        "Will address 3 ulcers nearly close",
        "Lives at\n12 High Street",
        "Lives at 12\nHigh Street",
    ],
)
def test_text_with_no_anchored_address_comes_through_unchanged(library: PackLibrary, clinical: str) -> None:
    """R6-01: an address needs a postcode or an address label before it on the same line; clinical words win."""
    assert pii.strip(clinical, pack=merged(library, LAUNCH)).text == clinical


@pytest.mark.parametrize(
    ("written", "expected"),
    [
        ("Rose Cottage, asthma, RH8 0AA", "[ADDRESS_1], asthma, [POSTCODE_1]"),
        ("Manor House, Diabetic, Smoker, RH8 0AA", "[ADDRESS_1], Diabetic, Smoker, [POSTCODE_1]"),
        (
            "2 low sex drive, fatigue. Sleeping poorly. Seen again, RH8 0AA",
            "2 low sex drive, fatigue. Sleeping poorly. Seen again, [POSTCODE_1]",
        ),
        ("lives at 12 Mill Lane, Oxted", "lives at [ADDRESS_1], Oxted"),
        ("Address: The Old Rectory, Church Road, Oxted RH8 0AA", "Address: [ADDRESS_1], Oxted [POSTCODE_1]"),
        ("12 Mill Lane, Oxted RH8 0AA", "[ADDRESS_1], Oxted [POSTCODE_1]"),
        ("Home address: Sunny Bank Cottage, asthma", "Home address: [ADDRESS_1], asthma"),
    ],
)
def test_an_anchored_address_loses_only_its_house_and_street(
    library: PackLibrary, written: str, expected: str
) -> None:
    assert pii.strip(written, pack=merged(library, LAUNCH)).text == expected
