"""Request and response shapes for clips (decision 0040). A clip's name is the expert's own words: never logged."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

MIN_SIDE = 0.02
LABEL_MAX = 120
_SLACK = 1e-9  # a rectangle drawn 0.02 wide is 0.01999999… in floating point


class Region(BaseModel):
    """Where on the page, as fractions 0..1 of the page as shown (x across from the left, y down from the top)."""

    model_config = ConfigDict(extra="forbid")
    x0: float
    y0: float
    x1: float
    y1: float

    @model_validator(mode="after")
    def _inside_the_page(self) -> Region:
        if not (0 <= self.x0 < self.x1 <= 1 and 0 <= self.y0 < self.y1 <= 1):
            raise ValueError("a clip lies inside the page")
        if self.x1 - self.x0 < MIN_SIDE - _SLACK or self.y1 - self.y0 < MIN_SIDE - _SLACK:
            raise ValueError("a clip is at least 2% of the page each way")
        return self


class ClipIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    region: Region
    label: str | None = Field(default=None, max_length=LABEL_MAX)
    turn: Literal[0, 90, 180, 270] | None = Field(
        default=None,
        description=(
            "How the page was turned (clockwise degrees) where the box was drawn. Left out: the page's saved turn."
        ),
    )


class ClipRename(BaseModel):
    """Only the name changes; the page, region and picture are fixed once saved."""

    model_config = ConfigDict(extra="forbid")
    label: str = Field(max_length=LABEL_MAX)


class ClipOut(BaseModel):
    id: uuid.UUID
    page_no: int
    region: Region
    rotation: int = Field(description="How the page was turned (clockwise degrees) when the clip was made.")
    label: str = Field(description="The expert's name for it; empty when none.")
    width_px: int
    height_px: int
    sha256: str = Field(description="Hash of the stored picture (plain JPEG bytes).")
    created_by: uuid.UUID
    created_at: datetime
    removed_at: datetime | None


class ClipList(BaseModel):
    clips: list[ClipOut]
