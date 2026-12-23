"""Fixture identifiers: ZZ-ID-123456 (6 digits) and a date after "Birthdate:" (month first)."""
from __future__ import annotations

import re

ZZ_ID = re.compile(r"\bZZ-ID-\d{6}\b")
ZZ_PHONE = re.compile(r"\b555-\d{4}\b")
ZZ_HOSPITAL = re.compile(r"\bZZ-HOSP-\d{4}\b")
BIRTHDATE = re.compile(r"\bBirthdate:\s*(\d{1,2}/\d{1,2}/\d{4})")
# An address code shaped like a letter and digit, then two digits and a letter (Z4 77Z): it can start a line.
ZZ_AREA = re.compile(r"\bZ\d\s*\d{2}Z\b", re.I)
# A fixture street address: a house number, capitalised words and the made-up street word "Zway".
ZZ_ADDRESS = re.compile(r"\b\d{1,4}\s+(?:[A-Z][a-z]+\s+){1,3}Zway\b")


def find_identifiers(text: str) -> list[tuple[int, int, str]]:
    spans = [(m.start(), m.end(), "ZZ_ID") for m in ZZ_ID.finditer(text)]
    spans += [(m.start(), m.end(), "ZZ_PHONE") for m in ZZ_PHONE.finditer(text)]
    spans += [(m.start(), m.end(), "ZZ_HOSPITAL") for m in ZZ_HOSPITAL.finditer(text)]
    spans += [(m.start(), m.end(), "ADDRESS") for m in ZZ_ADDRESS.finditer(text)]
    spans += [(m.start(), m.end(), "ZZ_AREA") for m in ZZ_AREA.finditer(text)]
    spans += [(m.start(1), m.end(1), "DATE_OF_BIRTH") for m in BIRTHDATE.finditer(text)]
    return spans


def normalise_identifier(value: str) -> str | None:
    """ZZ-ID-123456 in capitals, or None."""
    text = value.strip().upper()
    return text if re.fullmatch(r"ZZ-ID-\d{6}", text) else None
