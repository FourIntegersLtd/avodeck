"""Helper of `scripts/rehearse_focus_upgrade.sh`: made-up cases in every state that matters, and what each one's
final check says. Local throwaway database only. Run from an `api/` directory (its code is the code under test), with
`PYTHONPATH=.`. Prints case names, ids, counts and check keys, never page text.

    seed   STATE.json   create the cases (run on the `main` code and schema)
    late   STATE.json   add the case an old worker finishes after the migrations (run on the `main` code)
    probe  STATE.json LABEL  open and read pages through the API, and list the facts of pages already read
    check  STATE.json LABEL  run "Check my report" on every case with a signed-in named expert
    finish STATE.json        read every page the small cases still have to read, and say which the screen hides
    work   SETTLE_SECONDS    the real job worker (local storage, no model) until no reconciliation job is waiting
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import uuid
from datetime import date
from typing import Any

import httpx
import psycopg
from psycopg.types.json import Jsonb

from app.core.auth.supabase import SupabaseAuth
from app.core.config import auth_settings
from app.core.crypto import CaseCrypto, key_provider_from_env
from app.core.db import Database
from app.core.email import OutboxMailer
from app.core.jobs import JobContext, registry
from app.core.packs import default_library
from app.core.scan import scanner_from_env
from app.features.pipeline import paths, wiring
from app.features.pipeline.focus_job import score_focus
from app.features.report.jobs import build_report, final_check
from app.features.report.services import ReportServices, configure
from app.main import READER_LOG, create_app
from app.worker.main import build_worker
from tests.fixtures.report import world as world_mod
from tests.support.auth import APP_ORIGIN, add_csrf, cookie_header
from tests.support.files import local_storage
from tests.support.packs import BOTH
from tests.support.seed import Seed, SeededSession

COMBO = BOTH[1]  # the fixture packs: no launch-pack words
CRYPTO = CaseCrypto(key_provider_from_env())
world_mod.CRYPTO = CRYPTO
ADMIN = os.environ["TEST_DATABASE_ADMIN_URL"]
READING = (
    "all_pages_read",
    "words_confirmed",
    "core_read_in_full",
    "review_scope_stated",
    "spot_check_done",
    "obligations_read",
)
PERIOD = {"issues": [], "terms": [], "period_start": "2025-01-01", "period_end": "2025-12-31"}
LARGE_PAGES = int(os.environ.get("REHEARSE_LARGE_PAGES", "4000"))
BULK_PAGES = int(os.environ.get("REHEARSE_BULK_PAGES", "40000"))  # read pages with no words, for the migrations' locks
PICTURE = b"\xff\xd8\xff\xe0 made-up picture \xff\xd9"
# Page number -> the entry's date: in the period (core), outside it (not core), none (core, undated).
DATES = (date(2025, 3, 1), date(2019, 3, 1), None)


def auth_env() -> dict[str, str]:
    names = ("SUPABASE_URL", "SUPABASE_ANON_KEY", "SUPABASE_SERVICE_ROLE_KEY")
    return {**{n: os.environ[n] for n in names}, "APP_ORIGIN": APP_ORIGIN}


async def add_pages(
    aconn: psycopg.AsyncConnection, case: uuid.UUID, pages: list[tuple[uuid.UUID, int]], words_each: int
) -> None:
    """Give pages what processing leaves: sealed words, a searched analysis row and one entry each."""
    bundle = (await (await aconn.execute("select bundle_id from app.cases where id = %s", (case,))).fetchone())[0]
    async with aconn.transaction():
        await CRYPTO.key(aconn, case, create=True)
    key = await CRYPTO.key(aconn, case)
    words, analysis, entries = [], [], []
    for page, number in pages:
        await aconn.execute(
            "update app.pages set text_source = 'ocr', image_path = %s where id = %s",
            (f"cases/{case}/pages/{page}.jpg", page),
        )
        for n in range(1, words_each + 1):
            wid = f"p{number}w{n}"
            sealed = await CRYPTO.seal_with(key, case, f"zz{n}".encode(), purpose=paths.word_purpose(page, wid))
            words.append((page, bundle, n, wid, sealed, [0, 0, 1, 0, 1, 1, 0, 1], 0.9, "ocr"))
        analysis.append((page, bundle, words_each, number, [number, n], words_each))
        entries.append((bundle, page, "zz_kind", 1, words_each, "zz", DATES[(number - 1) % 3]))
    async with aconn.cursor() as cur:
        async with cur.copy(
            "copy app.ocr_words (page_id, bundle_id, n, word_id, text, polygon, confidence, source) from stdin"
        ) as copy:
            for row in words:
                await copy.write_row(row)
        await cur.executemany(
            "insert into app.page_analysis (page_id, bundle_id, word_count, phash, minhash, typed_words,"
            " duplicate_checked_at, extracted_at, entries_extracted_at)"
            " values (%s, %s, %s, %s, %s, %s, now(), now(), now())",
            analysis,
        )
        await cur.executemany(
            "insert into app.record_entries (bundle_id, page_id, kind, first_n, last_n, extraction_version,"
            " event_date) values (%s, %s, %s, %s, %s, %s, %s)",
            entries,
        )


def focus_on(admin: psycopg.Connection, case: uuid.UUID, expert: uuid.UUID) -> None:
    # The staff switch, which must be on for a case's own choice to count.
    admin.execute("update app.feature_flags set enabled = true where key = 'focus_filter' and scope = 'global'")
    admin.execute(
        "insert into app.focus_versions (case_id, version, snapshot, confirmed_by) values (%s, 1, %s, %s)",
        (case, Jsonb(PERIOD), expert),
    )
    with admin.transaction():
        admin.execute("select set_config('app.person_id', %s, true)", (str(expert),))
        admin.execute(
            "insert into app.focus_case_choices (case_id, enabled, set_by) values (%s, true, %s)"
            " on conflict (case_id) do update set"
            " enabled = true, set_by = excluded.set_by",
            (case, expert),
        )


def focus_off(admin: psycopg.Connection, case: uuid.UUID, expert: uuid.UUID) -> None:
    with admin.transaction():
        admin.execute("select set_config('app.person_id', %s, true)", (str(expert),))
        admin.execute(
            "insert into app.focus_case_choices (case_id, enabled, set_by) values (%s, false, %s)"
            " on conflict (case_id) do update set enabled = false, set_by = excluded.set_by",
            (case, expert),
        )


def read(admin: psycopg.Connection, case: uuid.UUID, page: uuid.UUID, person: uuid.UUID) -> None:
    admin.execute(
        "insert into app.page_reads (case_id, page_id, person_id, dwell_seconds, via) values (%s, %s, %s, 30, 'page')",
        (case, page, person),
    )


class Api:
    def __init__(self, database: Database, worker: Database, storage: Any) -> None:
        self.worker = worker
        self.app = create_app(
            database=database,
            region=str(COMBO.raw("jurisdiction", "pack.yaml")["cell"]),
            auth=SupabaseAuth(auth_settings(auth_env())),
            mailer=OutboxMailer(),
            crypto=CRYPTO,
            storage=storage,
            packs=default_library(),
        )

    def client(self, session: SeededSession) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app, raise_app_exceptions=False),  # a fault is a 500, as live
            base_url="https://test",
            headers={"origin": APP_ORIGIN, "cookie": cookie_header(session)},
            event_hooks={"request": [add_csrf]},
        )

    async def job(self, client: httpx.AsyncClient, url: str, handler: Any, case: uuid.UUID, kind: str) -> str | None:
        queued = await client.post(url)
        if queued.status_code != 202:
            return f"{queued.status_code} {queued.json().get('error', {}).get('code', '')}"
        job = queued.json()["job_id"]
        try:
            await handler(JobContext(self.worker, uuid.UUID(job), case, kind, 1))
        except Exception as exc:  # noqa: BLE001 - the rehearsal reports it and goes on
            return f"job failed: {type(exc).__name__}"
        async with self.worker.job(case) as conn:
            await conn.execute("update app.jobs set status = 'running' where id = %s", (job,))
            await conn.execute("update app.jobs set status = 'done', finished_at = now() where id = %s", (job,))
        return None

    async def final_check(self, client: httpx.AsyncClient, case: uuid.UUID) -> str:
        """One line: whether the report can be signed, and every check that is not passed."""
        url = f"/v1/cases/{case}/report/final-check"
        error = await self.job(client, url + "?build=true", final_check, case, "final_check")
        if error:
            return f"cannot check: {error}"
        latest = await client.get(url + "/latest")
        if latest.status_code != 200:
            return f"cannot read check: {latest.status_code}"
        run = latest.json()
        shown = [
            f"{r['key']}={r['outcome']}{'/' + r['code'] if r.get('code') else ''}"
            for r in run["results"]
            if r["outcome"] == "failed" or (r["key"] in READING and r["outcome"] != "passed")
        ]
        return f"{'CAN SIGN' if run['passed'] else 'blocked'} [{' '.join(shown)}]"


async def with_api(work: Any) -> None:
    database = Database(os.environ["TEST_DATABASE_URL"], max_size=3)
    worker = Database(os.environ["TEST_DATABASE_URL_DIRECT"], max_size=3)
    storage = await local_storage(auth_env())
    await database.open()
    await worker.open()
    configure(ReportServices(crypto=CRYPTO, storage=storage, reads=READER_LOG, kit=None))
    try:
        with psycopg.connect(ADMIN, autocommit=True) as admin:
            async with await psycopg.AsyncConnection.connect(ADMIN, autocommit=True) as aconn:
                await work(Api(database, worker, storage), Seed(admin), admin, aconn, storage)
    finally:
        await database.close()
        await worker.close()
        await storage.aclose()


async def seed_cases(state_path: str, *, late: bool = False) -> None:
    async def work(api: Api, seed: Seed, admin: Any, aconn: Any, storage: Any) -> None:
        cases: dict[str, dict[str, str]] = {}
        if late:
            with open(state_path) as f:
                cases = json.load(f)

        async def sort_by_focus(case: uuid.UUID) -> None:
            """The focus sort the confirm queues, run as the worker runs it."""
            job = seed.job(case, kind="score_focus")
            with wiring.use(pipeline_services(storage)):
                await score_focus(JobContext(api.worker, job, case, "score_focus", 1))
            admin.execute("update app.jobs set status = 'running' where id = %s", (job,))
            admin.execute("update app.jobs set status = 'done', finished_at = now() where id = %s", (job,))

        def record(name: str, case: uuid.UUID, expert: uuid.UUID) -> None:
            s = seed.session(expert)
            cases[name] = {"case": str(case), "expert": str(expert), "token": s.token, "csrf": s.csrf, "sid": str(s.id)}

        async def ready(name: str, *, focus: bool, reads: int, report: str = "") -> Any:
            """A processed case with three pages; `reads` of them read; `report` drafted or served."""
            w = world_mod.build(seed, admin, COMBO, world_mod.Reads())
            await add_pages(aconn, w.case, [(p, n) for n, p in enumerate(w.pages, 1)], 4)
            focus_on(admin, w.case, w.expert) if focus else focus_off(admin, w.case, w.expert)
            for page in w.pages[:reads]:
                read(admin, w.case, page, w.expert)
            record(name, w.case, w.expert)
            if focus:
                await sort_by_focus(w.case)
            await world_mod.make_ready(seed, admin, aconn, w, world_mod.Reads(), read_all=False)
            await world_mod.store_signature(storage, admin, w)
            if not report:
                return w
            async with api.client(SeededSession(**_session(cases[name]))) as client:
                error = await api.job(client, w.url("report/build"), build_report, w.case, "build_report")
                print(f"seed {name}: build {error or 'ok'}")
                if report == "served":
                    print(f"seed {name}: check {await api.final_check(client, w.case)}")
                    signed = await client.post(w.url("report/sign"), json={"declaration_confirmed": True})
                    print(f"seed {name}: sign {signed.status_code}")
                    if signed.status_code == 200:
                        version = signed.json()["version"]["id"]
                        served = await client.post(
                            w.url(f"report/versions/{version}/serve"),
                            json={"served_on": date.today().isoformat(), "sent_via": "post"},
                        )
                        print(f"seed {name}: serve {served.status_code} {served.text[:200]}")
            return w

        if late:
            await ready("arrived_in_gap", focus=False, reads=0)
            with open(state_path, "w") as out:
                json.dump(cases, out)
            return

        # Not started: no file yet.
        expert = seed.person()
        org = seed.org(kind="team", members={expert: "expert"})
        case = seed.case(org, expert, status="draft", packs=COMBO.case_row())
        record("not_started", case, expert)

        # Processing: pages split, only the first read so far, the bundle job running.
        case = seed.case(org, expert, status="processing", packs=COMBO.case_row())
        doc = seed.document(case)
        pages = [seed.page(case, doc, n) for n in (1, 2, 3)]
        await add_pages(aconn, case, [(pages[0], 1)], 4)
        job = seed.job(case, kind="process_bundle")
        admin.execute("update app.jobs set status = 'running' where id = %s", (job,))
        record("processing", case, expert)

        await ready("ready_focus_off", focus=False, reads=0)
        await ready("ready_focus_on", focus=True, reads=0)
        await ready("read_part", focus=True, reads=1)
        await ready("read_full_focus_on", focus=True, reads=3)
        await ready("read_full_focus_off", focus=False, reads=3)
        await ready("drafted_read_full", focus=False, reads=3, report="drafted")
        await ready("drafted_read_part", focus=True, reads=1, report="drafted")
        await ready("served", focus=False, reads=3, report="served")

        w = await ready("on_hold", focus=True, reads=3, report="drafted")
        admin.execute("update app.cases set on_hold = true where id = %s", (w.case,))
        w = await ready("closed", focus=False, reads=3, report="served")
        seed.case_status(w.case, "settled")
        w = await ready("deleted", focus=True, reads=1)
        seed.case_status(w.case, "withdrawn")
        seed.case_status(w.case, "deleted")

        # Edge pages: a scan cut in two, a confirmed copy, an entry with no words and a page that failed to read.
        w = await ready("edge_pages", focus=True, reads=3)
        halves = seed.document(w.case)
        admin.execute("update app.documents set split_of_page_id = %s where id = %s", (w.pages[0], halves))
        half = [(seed.page(w.case, halves, n), n) for n in (4, 5)]
        await add_pages(aconn, w.case, half, 4)
        copy_doc = seed.document(w.case)
        copy = seed.page(w.case, copy_doc, 6)
        await add_pages(aconn, w.case, [(copy, 6)], 4)
        admin.execute("update app.pages set duplicate_of_page_id = %s where id = %s", (w.pages[1], copy))
        admin.execute("update app.page_analysis set duplicate_status = 'confirmed' where page_id = %s", (copy,))
        wordless = seed.page(w.case, copy_doc, 7)
        await add_pages(aconn, w.case, [(wordless, 7)], 4)
        admin.execute("update app.record_entries set first_n = 90, last_n = 91 where page_id = %s", (wordless,))
        failed = seed.page(w.case, copy_doc, 8)
        await add_pages(aconn, w.case, [(failed, 8)], 4)
        admin.execute("update app.page_analysis set read_failure = 'ocr_failed' where page_id = %s", (failed,))
        await sort_by_focus(w.case)

        # For `probe`: unread pages, one for each time it runs.
        w = await ready("probed", focus=False, reads=0)
        more = seed.document(w.case)
        await add_pages(aconn, w.case, [(seed.page(w.case, more, n), n) for n in range(4, 11)], 4)

        # Many read pages, each picture sent once: what the migrations copy and lock.
        expert = seed.person()
        case = seed.case(seed.org(kind="team", members={expert: "expert"}), expert, packs=COMBO.case_row())
        admin.execute(
            "insert into app.pages (bundle_id, document_id, bundle_page_no)"
            " select c.bundle_id, %s, n from app.cases c, generate_series(1, %s) n where c.id = %s",
            (seed.document(case), BULK_PAGES, case),
        )
        admin.execute(
            "insert into app.page_pictures_served (page_id, person_id)"
            " select p.id, %s from app.pages p join app.cases c on c.bundle_id = p.bundle_id where c.id = %s",
            (expert, case),
        )
        record("bulk", case, expert)

        # The large case: every page with words and an entry, half of them read.
        w = await ready("large", focus=True, reads=3)
        big = seed.document(w.case)
        rows = [(uuid.uuid4(), n) for n in range(4, LARGE_PAGES + 1)]
        bundle = admin.execute("select bundle_id from app.cases where id = %s", (w.case,)).fetchone()[0]
        with admin.cursor() as cur:
            cur.executemany(
                "insert into app.pages (id, bundle_id, document_id, bundle_page_no) values (%s, %s, %s, %s)",
                [(p, bundle, big, n) for p, n in rows],
            )
        await add_pages(aconn, w.case, rows, 30)
        with admin.cursor() as cur:
            cur.executemany(
                "insert into app.page_reads (case_id, page_id, person_id, dwell_seconds, via)"
                " values (%s, %s, %s, 30, 'page')",
                [(w.case, p, w.expert) for p, n in rows if n <= LARGE_PAGES // 2],
            )

        await sort_by_focus(w.case)

        with open(state_path, "w") as out:
            json.dump(cases, out)
        print(f"seeded {len(cases)} cases, large case {LARGE_PAGES} pages")

    await with_api(work)


def _session(c: dict[str, str]) -> dict[str, Any]:
    return {"id": uuid.UUID(c["sid"]), "person_id": uuid.UUID(c["expert"]), "token": c["token"], "csrf": c["csrf"]}


async def check_cases(state_path: str, label: str) -> None:
    with open(state_path) as f:
        cases = json.load(f)

    async def work(api: Api, seed: Seed, admin: Any, aconn: Any, storage: Any) -> None:
        for name, c in cases.items():
            async with api.client(SeededSession(**_session(c))) as client:
                try:
                    line = await api.final_check(client, uuid.UUID(c["case"]))
                except Exception as exc:  # noqa: BLE001
                    line = f"request failed: {type(exc).__name__}"
            print(f"CHECK {label} {name}: {line}")

    await with_api(work)


async def probe_cases(state_path: str, label: str) -> None:
    """Status codes only. `probed`: open the first unread page, mark it read, list its facts. Others: open page 1 and
    list its facts, which the expert read before the upgrade."""
    with open(state_path) as f:
        cases = json.load(f)

    async def work(api: Api, seed: Seed, admin: Any, aconn: Any, storage: Any) -> None:
        for name in ("probed", "arrived_in_gap", "read_full_focus_off", "on_hold", "closed", "large"):
            if name not in cases:
                continue
            case = uuid.UUID(cases[name]["case"])
            fresh = name in ("probed", "arrived_in_gap")
            row = admin.execute(
                "select p.id, p.bundle_page_no, p.image_path from app.pages p join app.cases c"
                " on c.bundle_id = p.bundle_id where c.id = %s and (not %s or not exists"
                " (select 1 from app.page_reads r where r.page_id = p.id)) order by p.bundle_page_no limit 1",
                (case, fresh),
            ).fetchone()
            assert row is not None, f"{name}: no page left to open"
            _, number, path = row
            await storage.put(path, await CRYPTO.encrypt(aconn, case, PICTURE, purpose=path))
            url = f"/v1/cases/{case}/pages/{number}"
            async with api.client(SeededSession(**_session(cases[name]))) as client:
                picture = await client.get(f"{url}/image")
                steps = [f"open {picture.status_code}"]
                if fresh:
                    version = picture.headers.get("x-avodeck-page-version")
                    if version:  # what a browser tab opened before the upgrade sends
                        old_tab = await client.post(f"{url}/read", json={"dwell_seconds": 5})
                        steps.append(f"read from an old tab {old_tab.status_code}")
                    named = {"source_version_id": version} if version else {}
                    done = await client.post(f"{url}/read", json={"dwell_seconds": 5, **named})
                    steps.append(f"read {done.status_code}")
                steps.append(f"facts {(await client.get(f'{url}/facts')).status_code}")
            print(f"PROBE {label} {name}: {', '.join(steps)}")

    await with_api(work)


async def finish_cases(state_path: str) -> None:
    """What the expert does when the new check lists pages: open and read each one. `hidden` counts the pages that say
    they are read already, where the reading screen shows no "I've read this page" button."""
    from app.core.contracts.review_obligations import open_obligations  # the new code only

    with open(state_path) as f:
        cases = json.load(f)

    async def work(api: Api, seed: Seed, admin: Any, aconn: Any, storage: Any) -> None:
        for name, c in cases.items():
            case = uuid.UUID(c["case"])
            owed = {o.page_no: o.page_id for o in await open_obligations(aconn, case)}
            if not owed or len(owed) > 20:
                continue
            hidden = refused = 0
            async with api.client(SeededSession(**_session(c))) as client:
                for number, page in owed.items():
                    path = paths.page_image_path(case, page)
                    admin.execute("update app.pages set image_path = %s where id = %s", (path, page))
                    await storage.put(path, await CRYPTO.encrypt(aconn, case, PICTURE, purpose=path))
                    url = f"/v1/cases/{case}/pages/{number}"
                    hidden += bool((await client.get(url)).json().get("read"))
                    version = (await client.get(f"{url}/image")).headers.get("x-avodeck-page-version")
                    done = await client.post(f"{url}/read", json={"dwell_seconds": 5, "source_version_id": version})
                    refused += done.status_code != 200
            left = len({o.page_id for o in await open_obligations(aconn, case)})
            print(f"FINISH {name}: {len(owed)} pages to read, {hidden} hidden, {refused} refused, {left} left")

    await with_api(work)


WAITING = (
    "select count(*) from app.jobs where kind in ('compare_copies', 'reconcile_review') and status in ('queued', 'running')"
    " and error_code is distinct from 'case_on_hold'"
)


def pipeline_services(storage: Any) -> wiring.PipelineServices:
    return wiring.PipelineServices(
        storage=storage,
        crypto=CRYPTO,
        scanner=scanner_from_env(),
        ocr=None,
        kit=None,
        packs=default_library(),
        registry=registry,
        identity=wiring.identity_with(CRYPTO),
    )


async def work_jobs(settle: int) -> None:
    storage = await local_storage(auth_env())
    services = pipeline_services(storage)
    worker = build_worker(mailer=OutboxMailer())
    await worker.database.open()
    try:
        with wiring.use(services), psycopg.connect(ADMIN, autocommit=True) as admin:
            async with worker:
                running = asyncio.create_task(worker.run(concurrency=4))
                await asyncio.sleep(10)  # a worker's first housekeeping round, at its start, queues what is due
                for _ in range(1800):
                    if admin.execute(WAITING).fetchone()[0] == 0:
                        break
                    await asyncio.sleep(1)
                await asyncio.sleep(settle)
                running.cancel()
                await asyncio.gather(running, return_exceptions=True)
    finally:
        await worker.database.close()
        await storage.aclose()


if __name__ == "__main__":
    if sys.argv[1] == "work":
        asyncio.run(work_jobs(int(sys.argv[2])))
    elif sys.argv[1] in ("seed", "late"):
        asyncio.run(seed_cases(sys.argv[2], late=sys.argv[1] == "late"))
    elif sys.argv[1] == "finish":
        asyncio.run(finish_cases(sys.argv[2]))
    elif sys.argv[1] == "probe":
        asyncio.run(probe_cases(sys.argv[2], sys.argv[3]))
    else:
        asyncio.run(check_cases(sys.argv[2], sys.argv[3]))
