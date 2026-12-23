"""Where a page's files live in Storage. Each file is sealed with its own path as the purpose."""

from __future__ import annotations

import uuid

from app.core.contracts.document_words import page_pdf_path as page_pdf_path
from app.core.contracts.document_words import word_purpose as word_purpose  # shared with slices B, D and E


def page_prefix(case_id: uuid.UUID, page_id: uuid.UUID) -> str:
    return f"cases/{case_id}/pages/{page_id}"


def part_prefix(case_id: uuid.UUID, document_id: uuid.UUID) -> str:
    """Where a file taken out of an email or a zip is kept, as a document of its own."""
    return f"cases/{case_id}/parts/{document_id}"


def page_image_path(case_id: uuid.UUID, page_id: uuid.UUID) -> str:
    return f"{page_prefix(case_id, page_id)}/image.jpg"


def thumbnail_path(case_id: uuid.UUID, page_id: uuid.UUID) -> str:
    return f"{page_prefix(case_id, page_id)}/thumbnail.jpg"


def extraction_purpose(page_id: uuid.UUID) -> str:
    """The purpose a page's sealed extraction (`page_analysis.extraction`) is sealed under."""
    return f"page_analysis/{page_id}/extraction"


def missing_description_purpose(item_id: object) -> str:
    """The purpose a missing item's description (`missing_items.description`) is sealed under."""
    return f"missing_items/{item_id}/description"


def missing_reason_purpose(item_id: object) -> str:
    """The purpose the reason a missing item is not available (`missing_items.reason`) is sealed under."""
    return f"missing_items/{item_id}/reason"


def request_subject_purpose(request_id: object) -> str:
    """Key-derivation label for a logged request's sealed subject line."""
    return f"instructing_party_requests/{request_id}/subject"


def request_body_purpose(request_id: object) -> str:
    """Key-derivation label for a logged request's sealed text."""
    return f"instructing_party_requests/{request_id}/body"


def opened_request_purpose(case_id: object) -> str:
    """Key-derivation label for the sealed email that was opened and not yet confirmed as sent."""
    return f"case_processing/{case_id}/request_draft"
