"""Patient identifier recognisers for England and Wales (used by core/ai/pii.py)."""

from __future__ import annotations

import re

UK_POSTCODE = re.compile(r"\b[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}\b", re.I)
# OCR leaves stray marks between the groups ("999.447 1015", "999 .447 1015", "999:447 1015"): up to two of them.
_NOISE = r"[\s.:·-]{0,2}"
NHS_CANDIDATE = re.compile(rf"\b(\d{{3}}){_NOISE}(\d{{3}}){_NOISE}(\d{{4}})\b")
# An address is removed only when anchored (R6-01): an address label before it, or a postcode after it, on the same
# line. Only its flat, house number or name and street words are removed; the town and every other word stay.
# Anything unanchored is left, as it may be clinical text. No part of a rule crosses a line break.
_STREET_WORDS = (
    "Street Road Lane Avenue Crescent Gardens Terrace Mews Parade St Rd Ave Close Drive Court Way Place Grove "
    "Square Park Row Walk"
).split()
# Ordinary words too ("close", "way"): a capital or all capitals, unless the whole street is in small letters.
_STREET = f"(?:{'|'.join(_STREET_WORDS + [w.upper() for w in _STREET_WORDS])})"
# A dose, unit, interval, month or title is never part of a street name ("48 HOURS CLOSE", "3 March Court").
_NOT_NAME = (
    "January February March April May June July August September October November December "
    "Jan Feb Mar Apr Jun Jul Aug Sep Sept Oct Nov Dec Dr Mr Mrs Ms Miss Prof "
    "mg mcg microgram micrograms g gram grams kg ml l mm cm m km metre metres meter meters mile miles yard yards "
    "mmol mmhg iu unit units tablet tablets tab tabs capsule capsules cap caps puff puffs drop drops spray sprays "
    "dose doses second seconds sec secs minute minutes min mins hour hours hr hrs day days week weeks wk wks "
    "month months year years yr yrs time times daily weekly monthly nightly"
).split()
_SMALL_WORDS = (
    "a an and at by down for from her his in into is my no of off on or out per same side their to up was with the"
).split()


def _not(words: list[str]) -> str:
    return rf"(?!(?i:{'|'.join(words)})(?![A-Za-z]))"


_GAP = r"[^\S\n]+"  # spaces on one line
_TAIL = r"(?:['’\-][A-Za-z]+)*\.?"
_WORD = rf"{_not(_NOT_NAME + _SMALL_WORDS)}[A-Z][A-Za-z]*{_TAIL}"
_SMALL_WORD = rf"{_not(_NOT_NAME + _SMALL_WORDS)}[a-z]+{_TAIL}"
_NUMBER = r"\d{1,4}[A-Za-z]?"
_FLAT = r"(?:(?i:Flat|Apartment|Apt|Unit)[^\S\n]+\w{1,4}[^\S\n]*,?[^\S\n]*)?"
_NUMBERED = (
    rf"{_FLAT}(?!(?:19|20)\d\d\b){_NUMBER}(?:[^\S\n]?[-–][^\S\n]?{_NUMBER})?[^\S\n]*,?{_GAP}"
    rf"(?:(?:{_WORD}{_GAP}){{1,4}}{_STREET}\b"
    # all in small letters ("12 high street"); a syringe drive is not a street
    rf"|(?:(?!syringe\b){_SMALL_WORD}{_GAP}){{1,2}}(?i:{'|'.join(_STREET_WORDS)})\b"
    rf"|(?:(?i:The){_GAP})?(?i:Broadway)\b)"  # a street whose name is the whole of it
)
# A house with a name and no number ("Rose Cottage"), then the street after it on the same line.
_HOUSE = r"(?i:Cottages?|House|Farm|Lodge|Villa|Barn|Bungalow|Rectory|Vicarage)\b"
_QUALIFIER = rf"(?:(?i:the|old|little|upper|lower){_GAP})*"
_NAME = rf"(?:{_WORD}|{_SMALL_WORD})(?<!\.)"
_NEXT_STREET = (
    rf"(?:[^\S\n]*,[^\S\n]*(?:{_NUMBERED}"
    rf"|(?:{_WORD}{_GAP}){{1,3}}{_STREET}\b"
    rf"|(?:{_SMALL_WORD}{_GAP}){{1,3}}(?i:{'|'.join(_STREET_WORDS)})\b))?"
)
# A label says an address follows, so a house name may be up to three words. A postcode says less: one word only,
# as anything further back may be an allergy or a drug (R5-01).
_LABEL = (
    r"(?<![\w'’])(?:(?i:(?:lives?|living|resides?|residing)[ \t]+at)\b[ \t]*:?"
    r"|(?i:address)[ \t]*:"
    r"|(?:Address|ADDRESS)\b"  # "to address 3 ulcers" is not a label
    r"|(?i:(?:home|postal|current|new|her|his|their)[ \t]+address)\b(?:[ \t]+(?:is|of)\b)?[ \t]*:?)[ \t]*"
)
LABELLED_ADDRESS = re.compile(
    rf"{_LABEL}(?P<address>{_NUMBERED}|{_QUALIFIER}(?:{_NAME}{_GAP}){{1,3}}?{_HOUSE}{_NEXT_STREET})"
)
# Between an address and the postcode that anchors it: a few words at most (a town, a county), on one line and
# within one sentence.
_TO_POSTCODE = rf"(?=(?:[ \t,]+(?:St\.|[A-Za-z][A-Za-z'’\-]*)){{0,4}}[ \t,]+(?i:{UK_POSTCODE.pattern}))"
POSTCODED_ADDRESS = re.compile(
    rf"(?<![\w/.:\-'’])(?P<address>{_NUMBERED}|{_QUALIFIER}{_NAME}{_GAP}{_HOUSE}{_NEXT_STREET}){_TO_POSTCODE}"
)
# A date written after a date-of-birth label ("DOB: 12/03/1961", "Date of birth 12 March 1961").
_DATE = (
    r"\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}|\d{4}-\d{1,2}-\d{1,2}|"
    r"\d{1,2}(?:st|nd|rd|th)?[\s.\-/,]+"
    # A month name may be followed by any numbers. Another word may not be followed by the front of a numeric date:
    # in "born 37 weeks 01/06/2019" the "37 weeks 01" is no date.
    r"(?:(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]{0,6}[\s.\-/,]+"
    r"|[A-Za-z]{3,9}[\s.\-/,]+(?!\d{0,4}[/.\-]\d{1,2}[/.\-]\d))"
    r"\d{2,4}"
)
DOB_LABELLED = re.compile(
    # Brackets, blanks and punctuation may stand between the label and its date ("DOB (14/03/1969)", "DOB ____ ...").
    # After "born", which ends ordinary sentences ("Baby born. 12/05/2019 Discharged"), never a full stop, comma or
    # semicolon, nor a bracket closing one that did not open here. Both runs are bounded, so a long run costs nothing.
    r"\b(?:(?:D\.?\s?O\.?\s?B\.?|Date\s+of\s+birth)[\s:\-.,;=()\[\]{}<>\u2013\u2014\"'*|_]{0,40}"
    # "<" after "born" is "under" ("born <37 weeks"): taken only as an empty "< >" or right before a whole date.
    r"|Born(?:\s+on)?(?:[\s:\-\u2013\u2014|(\[{=_]|\(\s?\)|\[\s?\]|\{\s?\}|<\s?>|<(?=\s?\d{1,2}[/.\-]\d{1,2}[/.\-]))"
    r"{0,40})(" + _DATE + r")",
    re.I,
)
# UK phone numbers: +44 / 0044 / leading 0, then 9-10 digits in groups. (?<!\w) not \b so a leading "+" works.
UK_PHONE = re.compile(r"(?<![\w£$€,.])(?:(?:\+44|0044)\s*\(?0?\)?|0)\s*[1-9]\d{1,4}[\s.-]?\d{3,4}[\s.-]?\d{3,4}\b")
# Hospital, record, MRN and patient numbers: mask the value, keep the label.
HOSPITAL_NUMBER = re.compile(
    r"\b(?:Hospital\s+(?:No\.?|Number)|Record\s+(?:No\.?|Number)|MRN|Patient\s+(?:No\.?|Number|ID))\s*[:\-]?\s*([A-Z0-9][\w\-/]{2,20})\b",
    re.I,
)
NHS_LABEL = re.compile(r"\bNHS\s*(?:No\.?|Number|#)?", re.I)
_NHS_LABEL_REACH = 30


def valid_nhs_number(digits: str) -> bool:
    """NHS number check digit (modulus 11)."""
    if len(digits) != 10 or not digits.isdigit():
        return False
    total = sum(int(d) * w for d, w in zip(digits[:9], range(10, 1, -1), strict=False))
    check = 11 - (total % 11)
    if check == 11:
        check = 0
    return check != 10 and check == int(digits[9])


def find_identifiers(text: str) -> list[tuple[int, int, str]]:
    """Return (start, end, kind) spans for identifiers: NHS, phone, hospital, postcode, address, DOB."""
    spans = []
    label_ends = [m.end() for m in NHS_LABEL.finditer(text)]
    for m in NHS_CANDIDATE.finditer(text):
        # A bad check digit near an NHS label is still masked: one wrong OCR digit must not leak the number.
        near_label = any(0 <= m.start() - end <= _NHS_LABEL_REACH for end in label_ends)
        if near_label or valid_nhs_number("".join(m.groups())):
            spans.append((m.start(), m.end(), "NHS_NUMBER"))
    for m in UK_PHONE.finditer(text):
        spans.append((m.start(), m.end(), "PHONE_NUMBER"))
    for m in HOSPITAL_NUMBER.finditer(text):
        spans.append((m.start(1), m.end(1), "HOSPITAL_NUMBER"))
    for m in UK_POSTCODE.finditer(text):
        spans.append((m.start(), m.end(), "POSTCODE"))
    for pattern in (LABELLED_ADDRESS, POSTCODED_ADDRESS):
        for m in pattern.finditer(text):
            spans.append((*m.span("address"), "ADDRESS"))
    for m in DOB_LABELLED.finditer(text):
        spans.append((m.start(1), m.end(1), "DATE_OF_BIRTH"))
    return spans


def normalise_identifier(value: str) -> str | None:
    """The subject's NHS number as 10 digits (spaces and hyphens dropped), or None if it is not a valid one."""
    digits = re.sub(r"[\s.:·-]", "", value)
    return digits if valid_nhs_number(digits) else None
