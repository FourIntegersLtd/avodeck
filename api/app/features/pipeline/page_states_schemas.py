"""Responses of the page-state and region routes (ADR 0050). No failure reason: only support sees it."""

from __future__ import annotations

import uuid

from pydantic import BaseModel

from app.core.contracts.page_states import PageStateName, RegionReason


class PageStateCounts(BaseModel):
    cut: int = 0
    words_available: int = 0
    extracted: int = 0
    checked: int = 0
    failed: int = 0


class PageStateItem(BaseModel):
    page_no: int
    state: PageStateName


class PageStates(BaseModel):
    revision: int
    counts: PageStateCounts
    pages: list[PageStateItem]


class UnresolvedRegion(BaseModel):
    id: uuid.UUID
    word_ids: list[str]
    reason: RegionReason


class UnresolvedRegions(BaseModel):
    regions: list[UnresolvedRegion]
