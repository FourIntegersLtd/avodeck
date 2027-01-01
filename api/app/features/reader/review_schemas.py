"""Request and response shapes for the page-review routes (ADR 0050). Ids, word ids and codes; the only free text
is the expert's own limitation going in (rule 1), which is never sent back."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.core.contracts.page_reviews import Disposition, Outcome
from app.core.contracts.page_states import PageStateName, RegionReason

Item = Literal["incomplete", "conflict", "possible_duplicate"]
Choice = Literal["keep_first", "keep_other", "both_stand", "same_record", "complete_as_is"]
WordId = str


class ReadingStatePage(BaseModel):
    page_no: int
    state: PageStateName
    checked_by_you: bool


class ReadingState(BaseModel):
    enabled: bool = Field(description="False while `PIPELINE_PROGRESSIVE_READY` is off; the rest is then empty.")
    total: int = 0
    processed: int = 0
    pages_with_facts: int = 0
    complete: bool = True
    pages: list[ReadingStatePage] = Field(default_factory=list)


class ConflictOut(BaseModel):
    field: str
    first_word_ids: list[WordId]
    other_word_ids: list[list[WordId]]


class DuplicateOut(BaseModel):
    """The other fact of a possible pair. Both are null while its page is unread (rule 3)."""

    fact_id: uuid.UUID | None
    page_no: int | None


class OpenItem(BaseModel):
    fact_id: uuid.UUID
    needs: list[Item]
    conflicts: list[ConflictOut] = Field(default_factory=list)
    duplicates: list[DuplicateOut] = Field(default_factory=list)


class RegionOut(BaseModel):
    id: uuid.UUID
    word_ids: list[WordId]
    reason: RegionReason
    disposition: Disposition | None


class OwnEyesOut(BaseModel):
    id: uuid.UUID
    at: datetime
    scope: Literal["page", "region"]
    region_id: uuid.UUID | None
    outcome: Outcome
    by_named_expert: bool


class PageReviewOut(BaseModel):
    result_hash: str = Field(description="Send it back with an action: 409 when the page's facts have moved on.")
    new_information: bool = Field(description="Facts arrived or changed after the page was read.")
    late_facts: list[uuid.UUID]
    items: list[OpenItem]
    regions: list[RegionOut]
    own_eyes: list[OwnEyesOut]


class Seen(BaseModel):
    result_hash: str = Field(pattern=r"^[0-9a-f]{64}$")


class AcknowledgeIn(Seen):
    pass


class ResolveIn(Seen):
    item: Item
    choice: Choice
    field: str | None = Field(default=None, max_length=40)
    word_ids: list[WordId] = Field(default_factory=list, max_length=400)
    other_fact_id: uuid.UUID | None = None


class DispositionIn(Seen):
    disposition: Disposition


class OwnEyesIn(Seen):
    outcome: Outcome
    region_id: uuid.UUID | None = None
    fact_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)
    region_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)
    limitation: str | None = Field(default=None, max_length=2000)


class Done(BaseModel):
    new_information: bool
