"""R4-11 (rule 7): the letter goes to a model only once the name of the person it is about is recorded, so
identifier stripping has something to hide. Recording the name starts the reading. Synthetic words only."""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import AsyncIterator, Iterator
from typing import Any

import psycopg
import pytest

from app.core.ai.bedrock import ModelResponse
from app.core.ai.kit import AiKit
from app.core.crypto import CaseCrypto, LocalKeyProvider
from app.core.db import Database
from app.core.jobs import JobContext, registry
from app.core.packs import default_library
from app.features.setup import routes_case, routes_questions
from app.features.setup.identity import save_identity
from app.features.setup.jobs import extract_questions, prefill_case
from app.features.setup.services import SetupServices, configure
from tests.security.test_setup_ai_letter import FakeOcr, letter
from tests.support.ai import ScriptedBedrock, cell, response
from tests.support.db import scope_for
from tests.support.packs import LAUNCH
from tests.support.seed import Seed

pytestmark = pytest.mark.anyio

NAME = "Zelda Quuxmore"
DATA = b"a made-up letter"
NEEDS_NAME = "setup.questions.warning.needs_name"


@pytest.fixture(autouse=True)
def reset_services() -> Iterator[None]:
    yield
    configure(None)


@pytest.fixture
async def worker_db(worker_dsn: str) -> AsyncIterator[Database]:
    database = Database(worker_dsn, max_size=2)
    await database.open()
    yield database
    await database.close()


class Store:
    """The stored letter, sealed as an upload seals it."""

    def __init__(self) -> None:
        self.parts: dict[str, bytes] = {}

    async def list(self, prefix: str) -> list[str]:
        return [p for p in self.parts if p.startswith(prefix)]

    async def get(self, path: str) -> bytes:
        return self.parts[path]


class Case:
    def __init__(self, admin: psycopg.Connection, seed: Seed, api_db: Database, worker_db: Database) -> None:
        self.admin, self.api_db, self.worker_db = admin, api_db, worker_db
        self.expert = seed.person()
        org = seed.org(kind="personal", members={self.expert: "owner"})
        self.id = seed.case(org, self.expert, status="active", packs=LAUNCH.case_row())
        self.crypto = CaseCrypto(LocalKeyProvider.generate())
        self.store = Store()
        answers: list[ModelResponse | Exception] = [
            response({"questions": [], "assumptions": []}),
            response({"suggestions": []}),
        ]
        self.model = ScriptedBedrock(answers)
        self.ocr = FakeOcr({hashlib.sha256(DATA).hexdigest(): letter(f"Records of {NAME} are enclosed.")})
        configure(
            SetupServices(
                kit=AiKit(cell(), self.model),
                ocr=self.ocr,
                storage=self.store,  # type: ignore[arg-type]
                crypto=self.crypto,
                packs=default_library(),
            )
        )

    async def add_letter(self) -> None:
        prefix = f"test/{uuid.uuid4()}/"
        document = uuid.uuid4()
        self.admin.execute(
            "insert into app.documents (id, bundle_id, kind, filename, sha256, storage_path) values (%s,"
            " (select bundle_id from app.cases where id = %s), 'instructions', 'l.pdf', %s, %s)",
            (document, self.id, "0" * 64, prefix),
        )
        self.admin.execute(
            "insert into app.document_scans (document_id, bundle_id, clean)"
            " select id, bundle_id, true from app.documents where id = %s",
            (document,),
        )
        self.admin.execute(
            "insert into app.instruction_versions (case_id, version_no, kind, document_id)"
            " values (%s, 1, 'letter', %s)",
            (self.id, document),
        )
        async with self.api_db.request(scope_for(self.expert)) as conn:
            path = f"{prefix}1"
            self.store.parts[path] = await self.crypto.encrypt(conn, self.id, DATA, purpose=path)

    async def run(self) -> None:
        for kind, job in (("extract_questions", extract_questions), ("prefill_case", prefill_case)):
            async with self.api_db.request(scope_for(self.expert)) as conn:
                job_id = await registry.enqueue(conn, self.id, kind)
            await job(JobContext(self.worker_db, job_id, self.id, kind, 1))

    def queued(self) -> list[str]:
        rows = self.admin.execute("select kind from app.jobs where case_id = %s order by kind", (self.id,))
        return [str(r[0]) for r in rows.fetchall()]


@pytest.fixture
async def case(admin: psycopg.Connection, seed: Seed, api_db: Database, worker_db: Database) -> Case:
    made = Case(admin, seed, api_db, worker_db)
    await made.add_letter()
    return made


async def test_with_no_name_recorded_no_model_is_asked(case: Case) -> None:
    await case.run()
    assert case.model.requests == []


async def test_the_recorded_name_is_not_in_what_the_model_is_given(case: Case) -> None:
    async with case.api_db.request(scope_for(case.expert)) as conn:
        await save_identity(conn, case.crypto, case.id, name=NAME, other_names=[], date_of_birth=None)
    await case.run()
    assert len(case.model.requests) == 2
    for request in case.model.requests:
        assert "[NAME_" in request.text
        assert not any(part in request.text for part in NAME.split())


async def test_saving_the_name_starts_the_reading_once(case: Case, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(routes_case, "library", lambda request: default_library())
    body = routes_case.SubjectIdentityIn(name=NAME)
    for _ in range(2):
        async with case.api_db.request(scope_for(case.expert)) as conn:
            await routes_case.save_subject_identity(
                case.id,
                body,
                access=None,  # type: ignore[arg-type]
                request=None,  # type: ignore[arg-type]
                conn=conn,
                crypto=case.crypto,
            )
    assert case.queued() == ["extract_questions", "prefill_case"]


async def test_until_then_the_questions_say_the_name_is_needed(case: Case) -> None:
    async def asked() -> Any:
        async with case.api_db.request(scope_for(case.expert)) as conn:
            return await routes_questions.list_questions(case.id, None, conn, answerable=False)  # type: ignore[arg-type]

    got = await asked()
    assert (got.unread, got.reading) == (True, False)
    assert NEEDS_NAME in got.warnings
    async with case.api_db.request(scope_for(case.expert)) as conn:
        await save_identity(conn, case.crypto, case.id, name=NAME, other_names=[], date_of_birth=None)
    got = await asked()
    assert got.reading is True
    assert NEEDS_NAME not in got.warnings
