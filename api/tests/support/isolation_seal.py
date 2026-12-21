"""Real ciphertext for the two-tenant world (`isolation_world.py`).

The shared seeders put the placeholder `b"sealed"` in every encrypted column, which no key opens, so a route that
decrypts one answered 500 even to the owner and proved nothing about who may read it. `seal_tenant` replaces every
placeholder of a tenant with its marker, sealed under the case's own key for the purpose the route opens it with.
Two things follow: the owner's own request succeeds, and a leak through an encrypted column shows the marker.

The columns are read from the database, so a new encrypted column that a seeder fills must be given its purpose in
`_PURPOSES`; until it is, building the world fails and says which one. `CRYPTO` uses the key in the
environment (`conftest.py` makes one per run), so the services each feature builds for itself open the values too.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from app.core.contracts import report_changes
from app.core.contracts.case_identity import SUBJECT_NAME
from app.core.contracts.case_names import PARTY_NAME_PURPOSE
from app.core.contracts.document_words import word_purpose
from app.core.contracts.instructing_parties import ORAL_INSTRUCTION_PURPOSE
from app.core.contracts.opinions import BODY_PURPOSE
from app.core.contracts.pipeline import transcription_purpose
from app.core.crypto import CaseCrypto, _seal, key_provider_from_env
from app.features.after_serving import common as after_serving
from app.features.pipeline import paths
from app.features.report import assemble
from app.features.setup.jobs import PREFILL_VALUE
from app.features.setup.routes_conflicts import _REASON as WITHDRAWAL_REASON
from app.features.trial import common as trial
from app.features.write.lint_store import lint_purpose
from app.features.write.routes_range_note import TEXT as RANGE_NOTE
from app.features.write.routes_witness import claim_purpose

CRYPTO = CaseCrypto(key_provider_from_env())
PLACEHOLDER = b"sealed"

_Purpose = str | Callable[[dict[str, Any]], str]  # fixed, or made from the row it is stored in
_PURPOSES: dict[str, _Purpose] = {
    "agenda_items.text": trial.AGENDA_TEXT,
    "case_instructions.text": ORAL_INSTRUCTION_PURPOSE,
    "case_parties.name": PARTY_NAME_PURPOSE,
    "case_subject_identity.name": SUBJECT_NAME,
    "case_withdrawals.reason": WITHDRAWAL_REASON,
    "citations.quote_verbatim": assemble.QUOTE_PURPOSE,
    "citations.value_snapshot": assemble.VALUE_PURPOSE,
    "court_directions.text": after_serving.DIRECTION,
    "instructing_party_requests.body_text": lambda r: paths.request_body_purpose(r["id"]),
    "instructing_party_requests.subject": lambda r: paths.request_subject_purpose(r["id"]),
    "lint_issues.words": lambda r: lint_purpose(r["opinion_id"]),
    "missing_items.description": lambda r: paths.missing_description_purpose(r["id"]),
    "ocr_words.text": lambda r: word_purpose(r["page_id"], r["word_id"]),
    "opinion_versions.body": BODY_PURPOSE,
    "opinions.body": BODY_PURPOSE,
    "opposing_claims.text_verbatim": after_serving.CLAIM,
    "page_transcriptions.text": lambda r: transcription_purpose(r["page_id"]),
    "prefill_suggestions.value": PREFILL_VALUE,
    "range_notes.text": RANGE_NOTE,
    "readiness_replies.reply": trial.READINESS_REPLY,
    "report_changes.new_text": report_changes.NEW_PURPOSE,
    "report_changes.old_text": report_changes.OLD_PURPOSE,
    "report_changes.reason": report_changes.REASON_PURPOSE,
    "report_paragraphs.text": assemble.PARAGRAPH_PURPOSE,
    "report_section_texts.body": assemble.SECTION_PURPOSE,
    "report_section_versions.body": assemble.SECTION_PURPOSE,
    "transcripts.text": "",
    "trial_notes.text": trial.NEW_NOTE,
    "witness_claims.text_verbatim": lambda r: claim_purpose(r["document_id"], r["claim_index"]),
    "written_questions.text_verbatim": after_serving.QUESTION,
}

# How a table's rows are tied to a case: the first of these columns the table has.
_SCOPES = {
    "case_id": "case_id = %(case)s",
    "bundle_id": "bundle_id = (select bundle_id from app.cases where id = %(case)s)",
    "page_id": "page_id in (select p.id from app.pages p join app.cases c using (bundle_id) where c.id = %(case)s)",
    "section_text_id": "section_text_id in (select id from app.report_section_texts where case_id = %(case)s)",
}


def _encrypted_columns(admin: psycopg.Connection) -> list[tuple[str, str, str]]:
    """(table, column, how its rows are tied to a case) for every bytea column of a base table that has a tie."""
    rows = admin.execute(
        "select c.table_name, c.column_name, array(select o.column_name::text from information_schema.columns o"
        " where o.table_schema = 'app' and o.table_name = c.table_name)"
        " from information_schema.columns c join information_schema.tables t using (table_schema, table_name)"
        " where c.table_schema = 'app' and c.data_type = 'bytea' and t.table_type = 'BASE TABLE' order by 1, 2"
    ).fetchall()
    found = []
    for table, column, columns in rows:
        tie = next((s for name, s in _SCOPES.items() if name in columns), None)
        assert tie is not None, f"{table}.{column}: say in _SCOPES how its rows belong to a case"
        found.append((table, column, tie))
    return found


def seal_tenant(admin: psycopg.Connection, case: uuid.UUID, marker: str) -> dict[str, int]:
    """Seal the marker into every placeholder of the case, and give the case its key; column -> rows sealed.
    Run with user triggers off (many of these rows are locked once written)."""
    data_key = CRYPTO.provider.generate_data_key(CRYPTO._context(case))
    admin.execute(
        "insert into app.case_keys (case_id, wrapped_key, key_ref) values (%s, %s, %s)",
        (case, data_key.wrapped, CRYPTO.provider.key_ref),
    )
    sealed: dict[str, int] = {}
    for table, column, tie in _encrypted_columns(admin):
        name = f"{table}.{column}"
        with admin.cursor(row_factory=dict_row) as cur:
            rows = cur.execute(
                sql.SQL("select ctid::text as row_ctid, * from app.{} where {} = %(placeholder)s and " + tie).format(
                    sql.Identifier(table), sql.Identifier(column)
                ),
                {"placeholder": PLACEHOLDER, "case": case},
            ).fetchall()
        if not rows:
            continue
        assert name in _PURPOSES, f"{name} holds a placeholder: give its purpose in _PURPOSES"
        purpose = _PURPOSES[name]
        for row in rows:
            aad = CRYPTO._case_aad(case, purpose if isinstance(purpose, str) else purpose(row))
            admin.execute(
                sql.SQL("update app.{} set {} = %s where ctid = %s::tid").format(
                    sql.Identifier(table), sql.Identifier(column)
                ),
                (_seal(data_key.plaintext, marker.encode(), aad), row["row_ctid"]),
            )
        sealed[name] = len(rows)
    return sealed
