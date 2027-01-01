"""What each in-region model family accepts: the thinking, temperature and tool-choice fields of a call (P4a).

Pure. The family is read from the model ID (`...claude-sonnet-5-5...` is `sonnet-5-5`) or named by the cell
setting `AI_MODEL_FAMILIES`; no full ID is written here. A family that is not listed is refused before anything
is sent. The refusals carry no content (rule 6).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.core.ai.bedrock import ModelRequest, ModelRequestRefused, ModelUnavailable
from app.core.ai.prompt import answer_rule

# Added to the system prompt when a model may not be forced to call the tool. The live client fills in its name.
ANSWER_RULE = answer_rule("{tool}")

EFFORTS = ("low", "medium", "high", "xhigh", "max")
_EFFORTS_4_6 = ("low", "medium", "high", "max")


class UnknownModel(ModelUnavailable):
    """No known request shape for this model. Never retried, and processing pauses as for a withdrawn model."""


class ShapeNotSupported(ModelRequestRefused):
    """The model cannot take the thinking value asked for."""


@dataclass(frozen=True)
class _Family:
    off: str | None  # the `thinking.type` that turns thinking off; None: it cannot be turned off
    temperature: bool = False  # takes a temperature
    forced_tool: bool = True  # may be forced to call a tool while not thinking
    efforts: tuple[str, ...] = EFFORTS  # the efforts adaptive thinking takes; none: it takes no effort


# `sonnet-5` is sent as it was before this table: temperature and all.
_FAMILIES = {
    "haiku-4-5": _Family("disabled", temperature=True, efforts=()),
    "haiku-5-5": _Family("disabled"),
    "sonnet-4-6": _Family("disabled", temperature=True, efforts=_EFFORTS_4_6),
    "sonnet-5": _Family("disabled", temperature=True),
    "sonnet-5-5": _Family("between_tools", forced_tool=False),
    "sonnet-5-6": _Family(None, forced_tool=False),
    "opus-4-6": _Family("disabled", temperature=True, efforts=_EFFORTS_4_6),
    "opus-4-7": _Family("disabled"),
    "opus-4-8": _Family("disabled"),
    "opus-5": _Family("disabled"),
    "opus-5-5": _Family(None, forced_tool=False),
    "opus-5-6": _Family(None, forced_tool=False),
}
# One-digit version numbers only, and no further number but a release date (eight digits): `sonnet-5-10` is no
# known family, not `sonnet-5`.
_ID = re.compile(r"anthropic\.claude-([a-z]+)-(\d)(?:-(\d))?(?!-\d{1,7}(?!\d))(?=$|[-:])")


@dataclass(frozen=True)
class RequestShape:
    fields: dict[str, Any]  # the model's own request fields (thinking, effort)
    temperature: float | None  # None: not sent
    tool_choice: dict[str, Any]
    answer_rule: bool  # the model is told to call the tool, because it cannot be forced to


def model_family(model_id: str, families: Mapping[str, str] | None = None) -> str | None:
    """The family the cell setting names for this ID, else the one the ID says; None if it says none."""
    if families and model_id in families:
        return families[model_id]
    found = _ID.match(model_id)
    return "-".join(part for part in found.groups() if part) if found else None


def plain_shape(request: ModelRequest, *, tool: str) -> RequestShape:
    """The shape when the family is not looked up: a temperature and a forced tool, unless the model thinks."""
    if request.thinking == "off":
        return RequestShape({"thinking": {"type": "disabled"}}, request.temperature, {"tool": {"name": tool}}, False)
    fields = {"thinking": {"type": "adaptive"}, "output_config": {"effort": request.thinking}}
    return RequestShape(fields, None, {"auto": {}}, True)


def request_shape(
    model_id: str, request: ModelRequest, *, tool: str, families: Mapping[str, str] | None = None
) -> RequestShape:
    family = _FAMILIES.get(model_family(model_id, families) or "")
    if family is None:
        raise UnknownModel("unknown_model_family")
    thinks = request.thinking != "off"
    if thinks and request.thinking not in family.efforts:
        raise ShapeNotSupported("thinking_not_supported")
    # A model that cannot turn thinking off is asked for as little as it will do.
    effort = request.thinking if thinks else "low" if family.off is None else None
    forced = effort is None and family.forced_tool
    fields: dict[str, Any] = (
        {"thinking": {"type": family.off}}
        if effort is None
        else {"thinking": {"type": "adaptive"}, "output_config": {"effort": effort}}
    )
    return RequestShape(
        fields=fields,
        temperature=request.temperature if family.temperature and effort is None else None,
        tool_choice={"tool": {"name": tool}} if forced else {"auto": {}},
        answer_rule=not forced,
    )
