"""Patient identifier recognisers for England and Wales (used by core/ai/pii.py)."""
from __future__ import annotations

import re

UK_POSTCODE = re.compile(r"\b[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}\b", re.I)
# OCR leaves stray marks between the groups ("999.447 1015", "999 .447 1015", "999:447 1015"): up to two of them.
_NOISE = r"[\s.:·-]{0,2}"
NHS_CANDIDATE = re.compile(rf"\b(\d{{3}}){_NOISE}(\d{{3}}){_NOISE}(\d{{4}})\b")
# A street address: an optional flat, a house number, up to four name words and a street word, then the town
# when a postcode follows. The number, name and street word stay on one line. A dose, unit, interval, month or
# title is never part of a street name ("48 HOURS CLOSE", "3 March Court", "14 Dr Peter Lane"): a rare address
# shape is left to the postcode rule rather than eating clinical text.
# Street words that are ordinary words too ("close", "way") need a capital; the others are taken in any case.
_PLAIN_STREET = "Street Road Lane Avenue Crescent Gardens Terrace Mews Parade".split()
_OTHER_STREET = "St Rd Ave Close Drive Court Way Place Grove Square Park Row Walk".split()
_STREET = (
    f"(?:(?i:{'|'.join(_PLAIN_STREET)})|{'|'.join(_OTHER_STREET + [w.upper() for w in _OTHER_STREET])})"
)
_NOT_NAME = (
    "January February March April May June July August September October November December "
    "Jan Feb Mar Apr Jun Jul Aug Sep Sept Oct Nov Dec Dr Mr Mrs Ms Miss Prof "
    "mg mcg microgram micrograms g gram grams kg ml l mm cm m km metre metres meter meters mile miles yard yards "
    "mmol mmhg iu unit units tablet tablets tab tabs capsule capsules cap caps puff puffs drop drops spray sprays "
    "dose doses second seconds sec secs minute minutes min mins hour hours hr hrs day days week weeks wk wks "
    "month months year years yr yrs time times daily weekly monthly nightly"
).split()
_SMALL_WORDS = (
    "a an and at by down for from her his in into is my no of off on or out per same side their to up was with"
).split()


def _not(words: list[str]) -> str:
    return rf"(?!(?i:{'|'.join(words)})(?![A-Za-z]))"


_GAP = r"[^\S\n]+"  # spaces on one line
_TAIL = r"(?:['’\-][A-Za-z]+)*\.?"
_WORD = rf"{_not(_NOT_NAME + _SMALL_WORDS)}[A-Z][A-Za-z]*{_TAIL}"
# All in small letters ("12 high street"): one or two words before a plain street word.
_SMALL_WORD = rf"{_not(_NOT_NAME + _SMALL_WORDS + ['the'])}[a-z]+{_TAIL}"
_NUMBER = r"\d{1,4}[A-Za-z]?"
STREET_ADDRESS = re.compile(
    r"(?<![\w/.:\-])"
    r"(?:(?i:Flat|Apartment|Apt|Unit)[^\S\n]+\w{1,4}[^\S\n]*,?[^\S\n]*)?"
    rf"(?!(?:19|20)\d\d\b){_NUMBER}(?:[^\S\n]?[-–][^\S\n]?{_NUMBER})?[^\S\n]*,?{_GAP}"
    rf"(?:(?:(?:{_WORD}{_GAP}){{1,4}}{_STREET}"
    rf"|(?:{_SMALL_WORD}{_GAP}){{1,2}}(?i:{'|'.join(_PLAIN_STREET)}))\b"
    rf"|(?:(?i:The){_GAP})?(?i:Broadway)\b)"  # a street whose name is the whole of it
    rf"(?:(?:[,\s]+{_WORD}){{1,4}}(?=[,\s]+(?i:{UK_POSTCODE.pattern})))?"
)
# All in small letters before "close" or "way", which are ordinary words too ("2 wounds healing close, no
# infection"): only after words that say an address follows, or where a postcode ends it.
_SMALL_STREET = rf"{_NUMBER}{_GAP}(?:{_SMALL_WORD}{_GAP}){{1,2}}(?:close|way)\b"
_AFTER_TOWN = rf"(?=(?:[,\s]+[A-Za-z]+){{0,2}}[,\s]+(?i:{UK_POSTCODE.pattern}))"
SMALL_CLOSE_OR_WAY = re.compile(
    rf"(?:(?i:\b(?:(?:lives?|living|resides?|residing)\s+at|address|home)\b[ \t]*:?)[ \t]*(?P<cued>{_SMALL_STREET})"
    rf"|(?<![\w/.:\-])(?P<posted>{_SMALL_STREET}){_AFTER_TOWN})"
)
# "12 meadow drive, oxted": a town ends the line or sentence. A syringe drive is not one.
SMALL_DRIVE = re.compile(
    rf"(?<![\w/.:\-]){_NUMBER}{_GAP}(?:(?!syringe\b){_SMALL_WORD}{_GAP}){{1,2}}drive\b"
    rf"(?=[^\S\n]*,[^\S\n]*[a-z]+[^\S\n]*(?:[.\n]|$))"
)
# A house with a name and no number, in any case: only when a street or a postcode follows ("Rose Cottage,
# Mill Lane"). The name is one word, with "the", "old" and the like before it: anything further back is left, as
# it may be an allergy or a drug (R5-01), so the first word of a longer house name stays.
_HOUSE = r"(?i:Cottages?|House|Farm|Lodge|Villa|Barn|Bungalow|Rectory|Vicarage)\b"
_QUALIFIER = rf"(?:(?i:the|old|little|upper|lower){_GAP})*"
_NAME = rf"(?:{_WORD}|{_SMALL_WORD})(?<!\.)"
_STREET_NEXT = (
    rf"(?:{_NUMBER}[^\S\n]*,?{_GAP})?"
    rf"(?:(?:{_WORD}{_GAP}){{1,3}}{_STREET}\b"
    rf"|(?:{_SMALL_WORD}{_GAP}){{1,3}}(?i:{'|'.join(_PLAIN_STREET)})\b)"
)
NAMED_HOUSE = re.compile(
    rf"(?<![\w'’\-]){_QUALIFIER}{_NAME}{_GAP}{_HOUSE}"
    rf"(?:(?:[,\n][^\S\n]*[A-Za-z]+){{0,2}}(?=[,\s]+(?i:{UK_POSTCODE.pattern}))"
    rf"|[,\n][^\S\n]*{_STREET_NEXT})"
)
# A date written after a date-of-birth label ("DOB: 12/03/1961", "Date of birth 12 March 1961").
_DATE = (
    r"\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}|\d{4}-\d{1,2}-\d{1,2}|"
    r"\d{1,2}(?:st|nd|rd|th)?[\s.\-/,]+[A-Za-z]{3,9}[\s.\-/,]+\d{2,4}"
)
DOB_LABELLED = re.compile(
    r"\b(?:D\.?\s?O\.?\s?B\.?|Date\s+of\s+birth|Born(?:\s+on)?)\s*[:\-]?\s*(" + _DATE + r")", re.I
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
    for pattern in (STREET_ADDRESS, SMALL_DRIVE, NAMED_HOUSE):
        for m in pattern.finditer(text):
            spans.append((m.start(), m.end(), "ADDRESS"))
    for m in SMALL_CLOSE_OR_WAY.finditer(text):
        spans.append((*m.span(m.lastgroup or 0), "ADDRESS"))
    for m in DOB_LABELLED.finditer(text):
        spans.append((m.start(1), m.end(1), "DATE_OF_BIRTH"))
    return spans


def normalise_identifier(value: str) -> str | None:
    """The subject's NHS number as 10 digits (spaces and hyphens dropped), or None if it is not a valid one."""
    digits = re.sub(r"[\s.:·-]", "", value)
    return digits if valid_nhs_number(digits) else None
