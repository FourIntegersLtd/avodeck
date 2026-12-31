"""Slice F, R6-02 (decided 23 Dec): the signed report prints the conflicts wording the expert was shown, and so
declared, on the conflicts screen (conflicts.yaml `statement`), under the report's own heading."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, cast

import pytest

from app.core.contracts import profile
from app.core.packs import default_library
from app.features.report import assemble
from app.features.setup.routes_conflicts import ConflictQuestion, _paragraph
from tests.support.packs import BOTH, Combo

pytestmark = pytest.mark.anyio

DETAIL = "Zz worked beside them once."


class Opened:
    """The case's seal, opened: the conflict detail is the only thing the section reads."""

    async def decrypt(self, conn: Any, case_id: uuid.UUID, sealed: bytes, *, purpose: str) -> bytes:
        return sealed


@pytest.mark.parametrize("disclosed", [False, True], ids=["none", "disclosed"])
@pytest.mark.parametrize("combo", BOTH, ids=["launch", "fixture"])
async def test_the_report_prints_the_statement_the_expert_was_shown(
    combo: Combo, disclosed: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    pack = default_library().combine(*combo.codes)
    questions = [
        ConflictQuestion(key=q["key"], text=str(q["text"]), detail_required=False, answer="no", detail=None)
        for q in pack.conflicts()["questions"]
    ]
    answers = []
    if disclosed:
        questions[0] = questions[0].model_copy(update={"answer": "yes", "detail": DETAIL})
        answers = [profile.ConflictAnswer(question_key=questions[0].key, answer="yes", detail=DETAIL.encode())]

    async def declaration(conn: Any, case_id: uuid.UUID) -> profile.ConflictDeclaration:
        return profile.ConflictDeclaration(
            outcome="disclosed" if disclosed else "none",
            declared_at=datetime.now(UTC),
            out_of_date=False,
            answers=cast("tuple[profile.ConflictAnswer, ...]", answers),
        )

    monkeypatch.setattr(profile, "conflict_declaration", declaration)
    printed = await assemble._conflicts(None, uuid.uuid4(), pack, Opened())  # type: ignore[arg-type]

    shown = _paragraph(pack, questions)
    assert shown is not None
    assert [p.text for p in printed] == [pack.conflicts_wording()["heading"], *shown.split("\n")]
