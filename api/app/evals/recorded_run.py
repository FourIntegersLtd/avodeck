"""Process the 900-page synthetic bundle once with recorded OCR and recorded answers, and save what the miss
profile (`miss_profile.py`) needs, as one JSON file outside the repository.

No model is called: OCR and T-07b answers replay from the recordings `make eval-data` writes. The job is the
real `process_bundle`, wired the way `tests/repository/test_pipeline_acceptance.py` does it, on a scratch
database. Run from `api/` with the three scratch database URLs in the environment (only the local scratch
database the live check uses, `extraction_live.check_scratch_dsn`: never the app's or the founder's):

    TEST_DATABASE_ADMIN_URL=... TEST_DATABASE_URL=... TEST_DATABASE_URL_DIRECT=... \\
        poetry run python -m app.evals.recorded_run --out /path/outside/the/repo/run.json

The file: `{"recorded": true, "pages": 900, "facts": [{"page", "kind", "value", "lane"}], "detail": {...}}`.
`detail[page]` holds the page's words (id, text, struck, confidence), the answers in the order the job asked
for them (each fact with `status` kept, refused or struck), the index of the answer that stood, and whether the
page was set aside as a copy. It holds page text, so keep it out of the repository and out of logs (rule 6):
nothing here prints it.

An answer after the first is marked `coverage` when the first had nothing refused (the job asks again on its
own for a page with little extracted), and `retry` when the first had a refusal. That is read from the answers,
since the request does not say why it was made.
"""

from __future__ import annotations

import argparse
import asyncio
import collections
import datetime as dt
import json
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from app.core.ai.bedrock import ModelRequest, ModelResponse
from app.evals.extraction_live import PAGE_LINE, check_scratch_dsn, likeness, most_like
from app.features.pipeline import extract

ENV = ("TEST_DATABASE_ADMIN_URL", "TEST_DATABASE_URL", "TEST_DATABASE_URL_DIRECT")


class Recorder:
    """Passes every request to the recorded book and keeps each T-07b answer with the page it was for."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.endpoint = inner.endpoint
        self.answers: dict[int, list[dict[str, Any]]] = collections.defaultdict(list)

    @property
    def requests(self) -> list[ModelRequest]:
        return self.inner.requests  # type: ignore[no-any-return]

    async def invoke(self, request: ModelRequest) -> ModelResponse:
        answer = await self.inner.invoke(request)
        if request.task_id == "T-07b":
            match = PAGE_LINE.search(request.text)
            self.answers[int(match.group(1)) if match else 1].append(dict(answer.output))
        return answer  # type: ignore[no-any-return]


def check_dsn(dsn: str) -> None:
    try:
        check_scratch_dsn(dsn)
    except ValueError as problem:
        raise SystemExit(f"refusing to run: {problem}") from None


def fact_statuses(answer: Mapping[str, Any], words: Mapping[str, str], struck: set[str]) -> list[dict[str, Any]]:
    """Each fact of an answer with what the job's own check says of it: struck (cites a crossed-out word),
    refused (provenance) or kept."""
    out = []
    for f in answer.get("facts") or []:
        checked = extract.sort_facts({"facts": [f]}, words, struck)
        status = "kept" if checked.kept else ("struck" if checked.struck else "refused")
        out.append(
            {
                "kind": str(f.get("kind")),
                "value": str(f.get("value")),
                "word_ids": list(f.get("word_ids") or []),
                "status": status,
            }
        )
    return out


def answers_of(raws: Sequence[Mapping[str, Any]], words: Mapping[str, str], struck: set[str]) -> list[dict[str, Any]]:
    """A page's answers in the order asked, each marked `first`, `retry` or `coverage` (module docstring)."""
    answers: list[dict[str, Any]] = []
    first_refused = False
    for i, raw in enumerate(raws):
        facts = fact_statuses(raw, words, struck)
        if i == 0:
            origin = "first"
            first_refused = any(f["status"] == "refused" for f in facts)
        else:
            origin = "retry" if first_refused else "coverage"
        answers.append({"origin": origin, "facts": facts})
    return answers


def stood_of(
    raws: Sequence[Mapping[str, Any]],
    words: Mapping[str, str],
    struck: set[str],
    stored: collections.Counter[tuple[str, str]],
) -> int:
    """The index of the answer that stood, chosen as the live check chooses it."""
    return most_like(raws, lambda answer: likeness(answer, words, struck, stored))


def facts_out(stored: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The stored facts as the run file holds them. `lane` is null until the pipeline records which lane a fact
    came from."""
    return [
        {"page": int(f["bundle_page_no"]), "kind": str(f["kind"]), "value": str(f["value"]), "lane": f.get("lane")}
        for f in stored
    ]


async def record(out: Path) -> dict[str, Any]:
    import psycopg

    from app.core.ai.recordings import FixtureStore
    from app.core.db import Database
    from tests.repository.test_pipeline_support import BUNDLE, expected, facts_of, harness, page_words, recorded_book
    from tests.support.files import local_storage
    from tests.support.packs import LAUNCH
    from tests.support.seed import Seed

    admin_dsn, api_dsn, worker_dsn = (os.environ[name] for name in ENV)
    for dsn in (admin_dsn, api_dsn, worker_dsn):
        check_dsn(dsn)
    from tests.support.auth import APP_ORIGIN

    # the test app is built with an auth client that is never called: the session is seeded directly
    auth_env = {
        "SUPABASE_URL": "http://127.0.0.1:1",
        "SUPABASE_ANON_KEY": "x",
        "SUPABASE_SERVICE_ROLE_KEY": "x",
        "APP_ORIGIN": APP_ORIGIN,
    }
    case = expected("case.json")
    store = FixtureStore(BUNDLE / "recordings")
    recorder = Recorder(recorded_book(store))
    storage = await local_storage(auth_env)
    api_db = Database(api_dsn, max_size=4)
    await api_db.open()
    try:
        with psycopg.connect(admin_dsn, autocommit=True) as admin:
            seed = Seed(admin)
            expert = seed.person()
            case_id = seed.case(seed.org(members={expert: "owner"}), expert, packs=LAUNCH.case_row())
            async with harness(
                admin=admin,
                api_db=api_db,
                worker_dsn=worker_dsn,
                auth_env=auth_env,
                client_for=None,
                storage=storage,
                expert=expert,
                case_id=case_id,
                ocr_store=store,
                bedrock=recorder,
                names=case["case_names"],
                dates_of_birth=[dt.date.fromisoformat(case["dob"])],
            ) as h:
                await h.upload((BUNDLE / "records.pdf").read_bytes())
                finished = await h.drain(timeout=3600)
                if set(finished.values()) != {"done"}:
                    raise SystemExit(f"the run did not finish: {sorted(set(finished.values()))}")
                numbered = {int(p["bundle_page_no"]): p for p in h.pages()}
                stored = facts_of(h)
                by_page: dict[int, collections.Counter[tuple[str, str]]] = collections.defaultdict(collections.Counter)
                for f in stored:
                    by_page[int(f["bundle_page_no"])][(str(f["kind"]), str(f["value"]))] += 1
                detail: dict[str, Any] = {}
                for n, page in sorted(numbered.items()):
                    words = await page_words(h, page["id"])
                    confidence: dict[str, float] = dict(
                        h.admin.execute(
                            "select word_id, confidence from app.ocr_words where page_id = %s", (page["id"],)
                        )
                    )
                    texts = {w: t for w, (t, _) in words.items()}
                    struck = {w for w, (_, s) in words.items() if s}
                    raws = recorder.answers.get(n, [])
                    reason = h.admin.execute(
                        "select reason from app.page_analysis where page_id = %s", (page["id"],)
                    ).fetchone()
                    detail[str(n)] = {
                        "words": [
                            {"id": w, "text": t, "struck": s, "conf": float(confidence.get(w, 1.0))}
                            for w, (t, s) in words.items()
                        ],
                        "answers": answers_of(raws, texts, struck),
                        "stood": stood_of(raws, texts, struck, by_page[n]),
                        "copy": page["duplicate_of_page_id"] is not None,
                        "reason": reason[0] if reason else None,
                        "unreadable": bool(page["unreadable"]),
                        "handwriting": bool(page["handwriting"]),
                    }
                result = {
                    "recorded": True,
                    "pages": len(numbered),
                    "facts": facts_out(stored),
                    "detail": detail,
                }
    finally:
        await api_db.close()
        await storage.aclose()
    out.write_text(json.dumps(result))
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", type=Path, required=True, help="where to write the run file (outside the repo)")
    args = parser.parse_args(argv)
    from app.core.packs import REPO

    if REPO in args.out.resolve().parents:
        raise SystemExit("the run file holds page text: write it outside the repository")
    result = asyncio.run(record(args.out))
    print(f"pages={result['pages']} facts={len(result['facts'])}")  # counts only
    return 0


if __name__ == "__main__":
    sys.exit(main())
