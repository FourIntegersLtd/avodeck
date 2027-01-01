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
page was set aside as a copy. It also holds the numbers the router reads (`lanes.py`): each answer's `sound` and
`faulted` counts, the standing answer's `entry_share`, and `open_regions`, the regions the sweep raises on the
stored facts (no sweep question is asked on recordings, so none is closed). It holds page text, so keep it out of
the repository and out of logs (rule 6): nothing here prints it.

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
from app.features.pipeline import coverage, dates, extract, lane_rules, occurrences, service, sweep
from app.features.pipeline.lane_types import FieldValue, PageWord, PointedFact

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
    """Each fact of an answer as the router sees it: struck (every cited word is crossed out), refused
    (provenance) or kept. `dropped` says the recorded job drops it all the same, for any crossed-out word."""
    out = []
    for f in answer.get("facts") or []:
        cited = [str(w) for w in f.get("word_ids") or []]
        if cited and struck.issuperset(cited):
            status = "struck"
        else:
            status = "kept" if extract.sort_facts({"facts": [f]}, words, set()).kept else "refused"
        out.append(
            {
                "kind": str(f.get("kind")),
                "value": str(f.get("value")),
                "word_ids": list(f.get("word_ids") or []),
                "status": status,
                "dropped": bool(struck.intersection(cited)),
            }
        )
    return out


def _faulted(
    fact: Mapping[str, Any], ordered: Sequence[tuple[str, str]], struck: set[str], pack: Any, rules: Any
) -> bool:
    """Whether the router would count this kept fact as faulted: a field the page does not print, or a mandatory
    one left empty or crossed out."""
    kind = str(fact.get("kind"))
    given = {n: v for n, v in (fact.get("fields") or {}).items() if v is not None and str(v).strip()}
    wanted = dates.pointer(str(given.get(dates.date_field(pack, kind) or "", "")), pack)

    def months(crossed: set[str]) -> set[Any]:
        """The first day of each month printed with its year and no day, as the recordings write it."""
        texts = [t for i, t in ordered if i not in crossed]
        places = dates.month_dates(texts, pack)
        return {dates.read_date(" ".join(["1", *(texts[n] for n in at)]), pack) for at in places} - {None}

    def printed(crossed: set[str]) -> dict[str, Any]:
        found = dates.find([(i, t) for i, t in ordered if i not in crossed], pack)
        date = wanted if any(wanted in (d.value, d.other) for d in found) or wanted in months(crossed) else None
        return extract.checked_fields(kind, given, fact.get("word_ids") or [], ordered, crossed, date, pack)

    live = printed(struck)
    return not given.keys() <= printed(set()).keys() or any(
        name not in live for name in rules.mandatory_fields.get(kind, ())
    )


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


def page_detail(
    pack: Any,
    *,
    words: Sequence[Mapping[str, Any]],
    raws: Sequence[Mapping[str, Any]],
    stored: Sequence[Mapping[str, Any]],
    copy: bool,
    reason: str | None,
    unreadable: bool,
    handwriting: bool,
    dates_of_birth: Sequence[dt.date],
    received: dt.date,
) -> dict[str, Any]:
    """One page of the run file. `words` hold `id`, `text`, `struck`, `conf` and `polygon`, in reading order;
    `raws` are the page's answers in the order asked and `stored` the facts the job kept for it."""
    rules = lane_rules.adapt(pack.extraction_rules())
    ordered = [(str(w["id"]), str(w["text"])) for w in words]
    texts = dict(ordered)
    struck = {str(w["id"]) for w in words if w["struck"]}
    by_value = collections.Counter((str(f["kind"]), str(f["value"])) for f in stored)
    answers = answers_of(raws, texts, struck)
    for raw, answer in zip(raws, answers, strict=True):
        answer["sound"] = answer["faulted"] = 0
        for given, fact in zip(raw.get("facts") or [], answer["facts"], strict=True):
            if fact["status"] == "struck":
                continue
            faulted = fact["status"] == "refused" or _faulted(given, ordered, struck, pack, rules)
            answer["faulted" if faulted else "sound"] += 1
    stood = stood_of(raws, texts, struck, by_value)
    lines = dates.line_numbers([(str(w["id"]), w["polygon"] or ()) for w in words])
    entries, _ = service._entries_of(
        raws[stood] if raws else None, ordered, struck, pack, dates_of_birth, lines, received
    )
    page_words = [
        PageWord(i, t, tuple(w["polygon"] or ()), w["conf"], False, i in struck)
        for (i, t), w in zip(ordered, words, strict=True)
    ]
    found = occurrences.segment(page_words, rules.clause_splitters)
    where = {i: o.occurrence_id for o in found for i in o.word_ids}
    facts = []
    for f in stored:
        cited = tuple(f["word_ids"])
        fields = {n: FieldValue(v, cited) for n, v in (f.get("fields") or {}).items() if isinstance(v, str | bool)}
        at = where.get(cited[0], cited[0]) if cited else ""
        facts.append(PointedFact(str(f["kind"]), at, at, fields, str(f["value"]), cited))
    return {
        "words": [{k: w[k] for k in ("id", "text", "struck", "conf")} for w in words],
        "answers": answers,
        "stood": stood,
        "copy": copy,
        "reason": reason,
        "unreadable": unreadable,
        "handwriting": handwriting,
        "entry_share": coverage.entry_coverage(ordered=ordered, struck=struck, entries=entries),
        "open_regions": len(sweep.candidates(page_words, found, facts, pack, rules)),
    }


async def record(out: Path) -> dict[str, Any]:
    import psycopg

    from app.core.ai.recordings import FixtureStore
    from app.core.db import Database
    from app.core.packs import default_library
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
                by_page: dict[int, list[dict[str, Any]]] = collections.defaultdict(list)
                for f in stored:
                    by_page[int(f["bundle_page_no"])].append(f)
                pack = default_library().combine(*LAUNCH.codes)
                born = [dt.date.fromisoformat(case["dob"])]
                detail: dict[str, Any] = {}
                for n, page in sorted(numbered.items()):
                    words = await page_words(h, page["id"])
                    extra = {
                        w: (float(c), list(p))
                        for w, c, p in h.admin.execute(
                            "select word_id, confidence, polygon from app.ocr_words where page_id = %s", (page["id"],)
                        )
                    }
                    reason = h.admin.execute(
                        "select reason from app.page_analysis where page_id = %s", (page["id"],)
                    ).fetchone()
                    detail[str(n)] = page_detail(
                        pack,
                        words=[
                            {"id": w, "text": t, "struck": s, "conf": extra[w][0], "polygon": extra[w][1]}
                            for w, (t, s) in words.items()
                        ],
                        raws=recorder.answers.get(n, []),
                        stored=by_page[n],
                        copy=page["duplicate_of_page_id"] is not None,
                        reason=reason[0] if reason else None,
                        unreadable=bool(page["unreadable"]),
                        handwriting=bool(page["handwriting"]),
                        dates_of_birth=born,
                        received=dt.date.today(),
                    )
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
