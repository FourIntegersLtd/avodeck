"""One or more rows in every case table, for the deletion guard (tests/guards/test_foundation_case_purge.py).

A slice that adds a case table adds a seeder here (as the local admin role), so the guard proves
`app.purge_case()` removes it. Values are made up and short; nothing here is a real record.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass

import psycopg

from tests.support.contracts import add_fact, add_question, add_report_version
from tests.support.focus import add_focus_issue, add_focus_term, add_focus_version
from tests.support.page_versions import served
from tests.support.seed import Seed


@dataclass(frozen=True)
class CaseWorld:
    case: uuid.UUID
    expert: uuid.UUID
    org: uuid.UUID


Seeder = Callable[[psycopg.Connection, Seed, CaseWorld], int]


def _documents_pages_facts(admin: psycopg.Connection, seed: Seed, w: CaseWorld) -> dict[str, int]:
    doc = seed.document(w.case)
    first = seed.page(w.case, doc, 1)
    second = seed.page(w.case, doc, 2)
    admin.execute("update app.pages set duplicate_of_page_id = %s where id = %s", (first, second))
    admin.execute(  # PV-09: a page is set aside as a copy only when the copy is confirmed
        "insert into app.page_analysis (page_id, bundle_id, duplicate_status) select id, bundle_id, 'confirmed'"
        " from app.pages where id = %s on conflict (page_id) do update set duplicate_status = 'confirmed'",
        (second,),
    )
    add_fact(admin, w.case, first, status="verified")
    add_fact(admin, w.case, second)
    admin.execute(
        "insert into app.uploads (case_id, person_id, kind, filename, size, sha256, chunk_size, chunk_count,"
        " document_id) values (%s, %s, 'records', 'f.pdf', 10, %s, 8, 2, %s)",
        (w.case, w.expert, "0" * 64, doc),
    )
    return {"documents": 1, "pages": 2, "facts": 2, "uploads": 1}


def _jobs(admin: psycopg.Connection, seed: Seed, w: CaseWorld) -> dict[str, int]:
    job = seed.job(w.case)
    admin.execute("insert into app.job_steps (job_id, case_id, step) values (%s, %s, 'zz_step')", (job, w.case))
    # Dated ahead so another session's "empty the slot pool" (conftest) cannot take it mid-test. It outlives the
    # test, so its job is finished: the scheduler never waits its turn behind it.
    for status in ("running", "done"):
        admin.execute("update app.jobs set status = %s where id = %s", (status, job))
    admin.execute(
        "insert into app.ai_request_slots (job_id, case_id, requested_at) values (%s, %s, now() + interval '1 day')",
        (job, w.case),
    )
    admin.execute("insert into app.pipeline_job_retries (job_id) values (%s)", (job,))  # no `case_id`: not counted
    admin.execute("insert into app.transcript_files (job_id, fmt, sha256) values (%s, 'pdf', %s)", (job, "0" * 64))
    return {"jobs": 1, "job_steps": 1, "ai_request_slots": 1}


def _reports(admin: psycopg.Connection, seed: Seed, w: CaseWorld) -> dict[str, int]:
    served = add_report_version(admin, w.case, status="served")
    draft = add_report_version(admin, w.case, version_no=2)
    admin.execute("update app.report_versions set prev_version_id = %s where id = %s", (served, draft))
    return {"report_versions": 2}


def _questions(admin: psycopg.Connection, seed: Seed, w: CaseWorld) -> dict[str, int]:
    add_question(admin, w.case)
    return {"questions": 1}


def _focus_rows(admin: psycopg.Connection, seed: Seed, w: CaseWorld) -> dict[str, int]:
    issue = add_focus_issue(admin, w.case)
    add_focus_term(admin, w.case, issue, "a term")
    add_focus_version(admin, w.case, 1, w.expert)
    return {"focus_issues": 1, "focus_terms": 1, "focus_versions": 1}


def _people_rows(admin: psycopg.Connection, seed: Seed, w: CaseWorld) -> dict[str, int]:
    helper = seed.person()
    seed.membership(w.org, helper, "assistant")
    seed.case_member(w.case, helper, "assistant", added_by=w.expert)
    seed.notification(w.expert, w.org, w.case)
    admin.execute(
        "insert into app.transcripts (case_id, person_id, context, text, duration_seconds)"
        " values (%s, %s, 'zz_note', %s, 3)",
        (w.case, w.expert, b"sealed"),
    )
    admin.execute(
        "insert into app.ai_calls (case_id, task_id, model_id, region, prompt_version, input_tokens, output_tokens,"
        " outcome) values (%s, 'zz_task', 'zz-model', 'zz', 'v1', 1, 1, 'ok')",
        (w.case,),
    )
    admin.execute(
        "insert into app.idempotency_keys (person_id, key, fingerprint, status_code, response_body, case_id)"
        " values (%s, %s, 'f', 200, %s, %s)",
        (w.expert, f"k-{uuid.uuid4().hex}", b"{}", w.case),
    )
    return {"case_members": 1, "notifications": 1, "transcripts": 1, "ai_calls": 1, "idempotency_keys": 1}


def _legal_holds(admin: psycopg.Connection, seed: Seed, w: CaseWorld) -> dict[str, int]:
    """A hold that has ended (an active one would stop the purge)."""
    admin.execute(
        "insert into app.legal_holds (case_id, reason, set_by, until, released_at, released_by)"
        " values (%s, 'zz_appeal', %s, current_date - 1, now(), %s)",
        (w.case, w.expert, w.expert),
    )
    return {"legal_holds": 1}


def _deletion_certificates(admin: psycopg.Connection, seed: Seed, w: CaseWorld) -> dict[str, int]:
    """Kept after the purge (KEPT_AFTER_CASE_DELETION): counts only, no patient text."""
    admin.execute("insert into app.deletion_certificates (case_id, counts) values (%s, '{\"pages\": 2}')", (w.case,))
    return {"deletion_certificates": 1}


def _setup_rows(admin: psycopg.Connection, seed: Seed, w: CaseWorld) -> dict[str, int]:
    """Slice C's case tables (migrations 0019, 0310-0370)."""
    version = admin.execute(
        "insert into app.instruction_versions (case_id, version_no, kind) values (%s, 1, 'letter') returning id",
        (w.case,),
    ).fetchone()
    assert version is not None
    v = version[0]
    admin.execute(
        "insert into app.assumptions (case_id, instruction_version_id, number, text_verbatim)"
        " values (%s, %s, 1, 'zz assumption')",
        (w.case, v),
    )
    admin.execute(
        "insert into app.case_instructions (case_id, instruction_version_id, text, received_on)"
        " values (%s, %s, %s, current_date)",
        (w.case, v, b"sealed"),
    )
    admin.execute(
        "insert into app.instruction_extractions (instruction_version_id, case_id, questions, assumptions, rejected,"
        " model_task, prompt_version) values (%s, %s, 1, 1, 0, 'T-06', 'v1')",
        (v, w.case),
    )
    admin.execute(
        "insert into app.prefill_suggestions (case_id, instruction_version_id, field, value, word_ids, model_task,"
        " prompt_version) values (%s, %s, 'court_track', %s, '{w1}', 'T-04', 'v1')",
        (w.case, v, b"sealed"),
    )
    admin.execute("insert into app.prefill_runs (case_id, kept, rejected) values (%s, 1, 0)", (w.case,))
    admin.execute(
        "insert into app.case_parties (case_id, role_key, name) values (%s, 'zz_party', %s)", (w.case, b"sealed")
    )
    admin.execute(
        "insert into app.case_instructing_parties (case_id, type_key, name, firm, email)"
        " values (%s, 'zz_firm', 'Zed', 'Zed Firm', 'zed@example.test')",
        (w.case,),
    )
    other = seed.case(w.org, w.expert)
    admin.execute(
        "insert into app.case_links (case_id, linked_case_id, kind) values (%s, %s, 'related')", (w.case, other)
    )
    admin.execute("insert into app.case_subject_keys (case_id, key_hash) values (%s, %s)", (w.case, "a" * 64))
    admin.execute("insert into app.case_subject_identity (case_id, name) values (%s, %s)", (w.case, b"sealed"))
    admin.execute("insert into app.case_withdrawals (case_id, reason) values (%s, %s)", (w.case, b"sealed"))
    admin.execute(
        "insert into app.conflict_answers (case_id, question_key, answer) values (%s, 'zz_known', 'no')", (w.case,)
    )
    admin.execute("insert into app.conflict_declarations (case_id, outcome) values (%s, 'none')", (w.case,))
    return {
        "instruction_versions": 1,
        "assumptions": 1,
        "case_instructions": 1,
        "instruction_extractions": 1,
        "prefill_suggestions": 1,
        "prefill_runs": 1,
        "case_parties": 1,
        "case_instructing_parties": 1,
        "case_links": 1,
        "case_subject_keys": 1,
        "case_subject_identity": 1,
        "case_withdrawals": 1,
        "conflict_answers": 1,
        "conflict_answer_history": 1,
        "conflict_declarations": 1,
    }


def _pipeline_tables(admin: psycopg.Connection, seed: Seed, w: CaseWorld) -> dict[str, int]:
    """Slice A's case tables (migrations 0100-0199): one made-up row each."""
    doc = seed.document(w.case)
    part = seed.document(w.case)
    page = seed.page(w.case, doc, 101)
    new_page = seed.page(w.case, part, 102)
    admin.execute("insert into app.case_processing (case_id) values (%s)", (w.case,))
    bundle = admin.execute("select bundle_id from app.cases where id = %s", (w.case,)).fetchone()
    assert bundle is not None
    bundle_id = bundle[0]
    admin.execute(
        "insert into app.ocr_words (page_id, bundle_id, n, word_id, text, polygon, confidence, source)"
        " values (%s, %s, 1, 'w1', %s, array[0,0,1,0,1,1,0,1]::real[], 0.9, 'ocr')",
        (page, bundle_id, b"sealed"),
    )
    admin.execute("insert into app.page_analysis (page_id, bundle_id) values (%s, %s)", (page, bundle_id))
    admin.execute(
        "insert into app.page_embeddings (page_id, bundle_id, model, embedding)"
        " values (%s, %s, 'zz-model', array_fill(0.0::real, array[384])::extensions.vector)",
        (page, bundle_id),
    )
    admin.execute(
        "insert into app.page_quarantines (case_id, bundle_id, page_id, reason) values (%s, %s, %s, 'zz_reason')",
        (w.case, bundle_id, page),
    )
    admin.execute(
        "insert into app.page_replacements (case_id, bundle_id, page_id, document_id, requested_by, new_page_id)"
        " values (%s, %s, %s, %s, %s, %s)",
        (w.case, bundle_id, page, part, w.expert, new_page),
    )
    admin.execute(
        "insert into app.missing_items (case_id, citing_page_id, reference_key, word_ids, description)"
        " values (%s, %s, 'r1', array['w1'], %s)",
        (w.case, page, b"sealed"),
    )
    admin.execute(
        "insert into app.record_gaps (case_id, source_type, fact_kind, gap_start, gap_end)"
        " values (%s, 'zz_source', 'zz_kind', current_date - 30, current_date)",
        (w.case,),
    )
    admin.execute(
        "insert into app.record_entries (bundle_id, page_id, kind, first_n, last_n, extraction_version)"
        " values (%s, %s, 'zz_kind', 1, 1, 'zz')",
        (bundle_id, page),
    )
    admin.execute(
        "insert into app.entry_embeddings (entry_id, bundle_id, model, embedding)"
        " select id, bundle_id, 'zz', array_fill(0.1::real, array[384])::extensions.vector from app.record_entries"
        " where page_id = %s",
        (page,),
    )
    admin.execute(  # the focus version `_focus_rows` seeded, scored for the entry just made
        "insert into app.entry_focus_scores (entry_id, case_id, focus_version_id, band, score)"
        " select e.id, %s, v.id, 'none', 0 from app.record_entries e, app.focus_versions v"
        " where e.page_id = %s and v.case_id = %s",
        (w.case, page, w.case),
    )
    admin.execute(  # one place the words search found, and the record that the search ran
        "insert into app.entry_focus_raises (entry_id, case_id, focus_version_id, route, term_id, word_ids)"
        " select e.id, %s, v.id, 'words', gen_random_uuid(), '{w1}' from app.record_entries e, app.focus_versions v"
        " where e.page_id = %s and v.case_id = %s",
        (w.case, page, w.case),
    )
    admin.execute(
        "insert into app.focus_route_runs (case_id, focus_version_id, route, status, pack_versions, rule_set,"
        " started_at, finished_at) select %s, id, 'words', 'ran', '{}', 2, now(), now() from app.focus_versions"
        " where case_id = %s",
        (w.case, w.case),
    )
    admin.execute(  # the AI read of the entry: no link seen
        "insert into app.focus_ai_reads (entry_id, case_id, focus_version_id, status, grade, model_id, prompt_version,"
        " batch_id, job_id) select e.id, %s, v.id, 'read', 'none', 'zz', '1', gen_random_uuid(), gen_random_uuid()"
        " from app.record_entries e, app.focus_versions v where e.page_id = %s and v.case_id = %s",
        (w.case, page, w.case),
    )
    admin.execute(  # a spot check drawn from that pile, answered by nobody yet
        "insert into app.focus_spot_checks (case_id, focus_version_id, seed, entry_ids, created_by)"
        " select %s, v.id, 1, array[e.id], %s from app.record_entries e, app.focus_versions v"
        " where e.page_id = %s and v.case_id = %s",
        (w.case, w.expert, page, w.case),
    )
    admin.execute("insert into app.focus_settings (case_id, index_date) values (%s, '2025-01-02')", (w.case,))
    admin.execute(  # the expert's own choice of focused review for the case
        "insert into app.focus_case_choices (case_id, enabled, set_by) values (%s, true, %s)"
        " on conflict (case_id) do update set enabled = excluded.enabled",
        (w.case, w.expert),
    )
    admin.execute(  # a clip of the page's top left quarter
        "insert into app.clips (case_id, page_id, region, image_path, sha256, width_px, height_px, created_by)"
        " values (%s, %s, array[0, 0, 0.5, 0.5], %s, %s, 10, 10, %s)",
        (w.case, page, f"cases/{w.case}/clips/{uuid.uuid4()}.jpg", "0" * 64, w.expert),
    )
    admin.execute(
        "insert into app.document_parts (bundle_id, parent_document_id, document_id, part_no, media_type)"
        " values (%s, %s, %s, 1, 'application/pdf')",
        (bundle_id, doc, part),
    )
    admin.execute(
        "insert into app.document_scans (document_id, bundle_id, clean) values (%s, %s, true)", (doc, bundle_id)
    )
    admin.execute(
        "insert into app.exhibits (bundle_id, document_id, media_type, size, sha256, storage_path)"
        " values (%s, %s, 'image/heic', 1, %s, 'zz/path')",
        (bundle_id, part, "0" * 64),
    )
    admin.execute(
        "insert into app.instructing_party_requests (case_id, subject, body_text, sent_via, created_by)"
        " values (%s, %s, %s, 'mailto', %s)",
        (w.case, b"sealed", b"sealed", w.expert),
    )
    run_job = seed.job(w.case)  # a page-batch run and one batch (ADR 0038): ids and numbers only
    admin.execute(
        'insert into app.pipeline_runs (job_id, case_id, state, batch_pages, "window") values (%s, %s, %s, 100, 2)',
        (run_job, w.case, "ocr_waiting"),
    )
    admin.execute(
        "insert into app.pipeline_batches (run_job_id, case_id, phase, seq, first_page_no, last_page_no, page_count)"
        " values (%s, %s, 'ocr', 0, 1, 100, 100)",
        (run_job, w.case),
    )
    admin.execute(
        "insert into app.stage_timings (case_id, job_id, stage, attempt, pages, ms, outcome, started_at, finished_at)"
        " values (%s, %s, 'ocr', 1, 1, 1, 'ok', now(), now())",
        (w.case, uuid.uuid4()),
    )
    return {
        "jobs": 1,
        "pipeline_runs": 1,
        "pipeline_batches": 1,
        "documents": 2,
        "pages": 2,
        "case_processing": 1,
        "ocr_words": 1,
        "page_analysis": 2,  # this seeder's page and the confirmed copy seeded for PV-09
        "page_embeddings": 1,
        "page_quarantines": 1,
        "page_replacements": 1,
        "missing_items": 1,
        "record_gaps": 1,
        "record_entries": 1,
        "entry_embeddings": 1,
        "entry_focus_scores": 1,
        "focus_ai_reads": 1,
        "entry_focus_raises": 1,
        "focus_route_runs": 1,
        "focus_spot_checks": 1,
        "focus_settings": 1,
        "focus_case_choices": 1,
        "stage_timings": 1,
        "clips": 1,
        "document_parts": 1,
        "document_scans": 1,
        "exhibits": 1,
        "instructing_party_requests": 1,
    }


def _reader_logs(admin: psycopg.Connection, seed: Seed, w: CaseWorld) -> dict[str, int]:
    page = seed.page(w.case, seed.document(w.case), 900)
    fact = add_fact(admin, w.case, page, status="verified")
    admin.execute(
        "insert into app.page_reads (case_id, page_id, person_id, dwell_seconds) values (%s, %s, %s, 20)",
        (w.case, page, w.expert),
    )
    admin.execute(
        "insert into app.fact_verifications (case_id, fact_id, person_id, action) values (%s, %s, %s, 'correct')",
        (w.case, fact, w.expert),
    )
    admin.execute(
        "insert into app.fact_flags (case_id, fact_id, flagged_for, person_id) values (%s, %s, 'points', %s)",
        (w.case, fact, w.expert),
    )
    admin.execute(
        "insert into app.transcript_views (case_id, page_id, person_id, picture_opened) values (%s, %s, %s, true)",
        (w.case, page, w.expert),
    )
    admin.execute(
        "insert into app.second_readings (case_id, page_id, requested_by) values (%s, %s, %s)",
        (w.case, page, w.expert),
    )
    # Tables keyed by the page, the fact or the job only (no `case_id`), so they are not in the counts below.
    admin.execute(
        "insert into app.page_transcriptions (page_id, person_id, text) values (%s, %s, %s)",
        (page, w.expert, b"sealed"),
    )
    admin.execute(
        "insert into app.page_changes (page_id, person_id, field, new_value)"
        " values (%s, %s, 'needs_clearer_copy', 'x')",
        (page, w.expert),
    )
    admin.execute(
        "insert into app.fact_flag_history (fact_id, page_id, flagged_for, flagged_by, flagged_at)"
        " values (%s, %s, 'points', %s, now())",
        (fact, page, w.expert),
    )
    return {
        "documents": 1,
        "pages": 1,
        "facts": 1,
        "page_reads": 1,
        "transcript_views": 1,
        "second_readings": 1,
        "fact_verifications": 1,
        "fact_flags": 1,
    }


def _understand_rows(admin: psycopg.Connection, seed: Seed, w: CaseWorld) -> dict[str, int]:
    """Slice D's case tables (migration 0400)."""
    page = seed.page(w.case, seed.document(w.case), 9)
    fact = add_fact(admin, w.case, page, status="verified")
    question = add_question(admin, w.case)
    admin.execute(
        "insert into app.fact_question_links (case_id, fact_id, question_id, source) values (%s, %s, %s, 'ai')",
        (w.case, fact, question),
    )
    admin.execute(
        "insert into app.availability_overrides (case_id, fact_id, unknown, reason, person_id)"
        " values (%s, %s, true, 'zz', %s)",
        (w.case, fact, w.expert),
    )
    run = admin.execute(
        "insert into app.check_runs (case_id, pack_version) values (%s, 'zz@1') returning id", (w.case,)
    ).fetchone()
    assert run is not None
    admin.execute(
        "insert into app.findings (case_id, check_key, rule, evidence_fact_ids, evidence_page_ids, pack_version,"
        " run_id) values (%s, 'zz_check', 'zz_rule', %s, %s, 'zz@1', %s)",
        (w.case, [fact], [page], run[0]),
    )
    admin.execute(
        "insert into app.case_guideline_versions (case_id, code, version_label) values (%s, 'zz_g1', 'v1')",
        (w.case,),
    )
    admin.execute(
        "insert into app.consultation_notes (case_id, fact_id, body, person_id) values (%s, %s, %s, %s)",
        (w.case, fact, "zz note", w.expert),
    )
    admin.execute(
        "insert into app.comments (case_id, target_kind, target_id, body, author_id) values (%s, 'page', %s, 'zz', %s)",
        (w.case, str(page), w.expert),
    )
    return {
        "documents": 1,
        "pages": 1,
        "facts": 1,
        "questions": 1,
        "fact_question_links": 1,
        "availability_overrides": 1,
        "check_runs": 1,
        "findings": 1,
        "case_guideline_versions": 1,
        "consultation_notes": 1,
        "comments": 1,
    }


def _write_tables(admin: psycopg.Connection, seed: Seed, w: CaseWorld) -> dict[str, int]:
    """Slice E's case tables (migrations 0500-0599): one made-up row each; the opinion's version comes
    from its trigger."""
    doc = seed.document(w.case)
    page = seed.page(w.case, doc, 501)
    fact = add_fact(admin, w.case, page, status="verified")
    question = add_question(admin, w.case, number=50, status="confirmed")
    admin.execute(
        "insert into app.points (case_id, question_id, fact_id, side, status, origin, fact_version)"
        " values (%s, %s, %s, 'neutral', 'accepted', 'expert', 2)",
        (w.case, question, fact),
    )
    admin.execute(
        "insert into app.range_notes (case_id, question_id, text) values (%s, %s, %s)", (w.case, question, b"sealed")
    )
    admin.execute(
        "insert into app.witness_claims (case_id, document_id, claim_index, text_verbatim, word_ids, verdict,"
        " fact_ids, fact_versions) values (%s, %s, 0, %s, '{w1}', 'contradicts', array[%s]::uuid[], '{2}')",
        (w.case, doc, b"sealed", fact),
    )
    row = admin.execute(
        "insert into app.opinions (case_id, question_id, body) values (%s, %s, %s) returning id",
        (w.case, question, b"sealed"),
    ).fetchone()
    assert row is not None
    admin.execute(
        "insert into app.lint_issues (case_id, opinion_id, opinion_version, sentence_index, type, words, source)"
        " values (%s, %s, 1, 0, 'uncited_fact', %s, 'regex')",
        (w.case, row[0], b"sealed"),
    )
    admin.execute(
        "insert into app.opinion_lint_checks (opinion_id, case_id, opinion_version, model_answered)"
        " values (%s, %s, 1, true)",
        (row[0], w.case),
    )
    admin.execute(
        "insert into app.relevant_facts (case_id, question_id, fact_id, why_relevant, fact_version)"
        " values (%s, %s, %s, 'advice to return', 2)",
        (w.case, question, fact),
    )
    admin.execute("insert into app.witness_comparisons (case_id, document_id) values (%s, %s)", (w.case, doc))
    return {
        "documents": 1,
        "pages": 1,
        "facts": 1,
        "questions": 1,
        "points": 1,
        "range_notes": 1,
        "witness_claims": 1,
        "opinions": 1,
        "opinion_versions": 1,
        "lint_issues": 1,
        "opinion_lint_checks": 1,
        "relevant_facts": 1,
        "witness_comparisons": 1,
    }


def _report_tables(admin: psycopg.Connection, seed: Seed, w: CaseWorld) -> dict[str, int]:
    """Slice F's case tables (migrations 0600-0699): one made-up row each, on a draft and a served version."""
    doc = seed.document(w.case)
    page = seed.page(w.case, doc, 601)
    fact = add_fact(admin, w.case, page, status="verified")
    question = add_question(admin, w.case, number=60, status="confirmed")
    draft = add_report_version(admin, w.case, version_no=60)
    served = add_report_version(admin, w.case, version_no=61, status="served")
    row = admin.execute(
        "insert into app.report_paragraphs (case_id, report_version_id, para_no, section, content_control_id, text,"
        " question_id) values (%s, %s, 1, 'opinion', 'cc1', %s, %s) returning id",
        (w.case, draft, b"sealed", question),
    ).fetchone()
    assert row is not None
    admin.execute(
        "insert into app.citations (case_id, report_version_id, paragraph_id, cite_no, fact_id, fact_version,"
        " value_snapshot, quote_verbatim, page_id) values (%s, %s, %s, 1, %s, 2, %s, %s, %s)",
        (w.case, draft, row[0], fact, b"sealed", b"sealed", page),
    )
    admin.execute(
        "insert into app.final_check_runs (case_id, report_version_id, results, passed) values (%s, %s, '[]', false)",
        (w.case, draft),
    )
    admin.execute(
        "insert into app.report_snapshots (case_id, report_version_id, kind, sha256) values (%s, %s, 'zz_kind', %s)",
        (w.case, draft, "b" * 64),
    )
    admin.execute(
        "insert into app.report_page_manifests (case_id, report_version_id, revision_number, manifest_hash,"
        " manifest_rows) values (%s, %s, 0, %s, '[]')",
        (w.case, draft, "c" * 64),
    )
    admin.execute(
        "insert into app.report_servings (case_id, report_version_id, served_on, sent_via)"
        " values (%s, %s, current_date, 'email')",
        (w.case, served),
    )
    admin.execute(
        "insert into app.spot_checks (case_id, report_version_id, reviewer_email, fact_ids, token_hash, expires_at,"
        " created_by) values (%s, %s, 'z@example.test', array[%s]::uuid[], %s, now(), %s)",
        (w.case, draft, fact, uuid.uuid4().hex * 2, w.expert),
    )
    admin.execute(
        "insert into app.time_entries (case_id, person_id, stage, started_at, ended_at, seconds)"
        " values (%s, %s, 'reading', now(), now(), 0)",
        (w.case, w.expert),
    )
    admin.execute(
        "insert into app.time_estimates (case_id, stage, hours, created_by) values (%s, 'reading', 1, %s)",
        (w.case, w.expert),
    )
    admin.execute("insert into app.report_settings (case_id) values (%s)", (w.case,))
    admin.execute(
        "insert into app.report_builds (report_version_id, case_id, citation_style, page_count)"
        " values (%s, %s, 'page', 1)",
        (draft, w.case),
    )
    admin.execute(
        # updated_by is copied into report_section_versions.recorded_by, the column the isolation cases are keyed on
        "insert into app.report_section_texts (case_id, section, body, updated_by) values (%s, 'zz_section', %s, %s)",
        (w.case, b"sealed", w.expert),
    )
    profile = admin.execute(
        "insert into app.billing_profiles (owner_type, owner_id, legal_name, currency)"
        " values ('person', %s, 'Z', 'XTS')"
        " on conflict (owner_type, owner_id) do update set legal_name = excluded.legal_name returning id",
        (w.expert,),
    ).fetchone()
    assert profile is not None
    invoice = admin.execute(
        "insert into app.invoices (case_id, billing_profile_id, lines, total, currency)"
        " values (%s, %s, '[]', 10, 'XTS')"
        " returning id",
        (w.case, profile[0]),
    ).fetchone()
    assert invoice is not None
    admin.execute("update app.invoices set status = 'sent' where id = %s", (invoice[0],))
    admin.execute(
        "insert into app.credit_notes (case_id, invoice_id, amount, reason) values (%s, %s, 1, 'zz_reason')",
        (w.case, invoice[0]),
    )
    return {
        "documents": 1,
        "pages": 1,
        "facts": 1,
        "questions": 1,
        "report_versions": 2,
        "report_paragraphs": 1,
        "citations": 1,
        "final_check_runs": 1,
        "report_snapshots": 1,
        "report_page_manifests": 1,
        "report_servings": 1,
        "spot_checks": 1,
        "time_entries": 1,
        "time_estimates": 1,
        "report_settings": 1,
        "report_builds": 1,
        "report_section_texts": 1,
        "invoices": 1,
        "credit_notes": 1,
    }


def _trial_tables(admin: psycopg.Connection, seed: Seed, w: CaseWorld) -> dict[str, int]:
    doc = seed.document(w.case)
    page = seed.page(w.case, doc, 951)  # past the other seeders' page numbers and close-jobs' 901-903
    version = add_report_version(admin, w.case, status="served", version_no=7)
    row = admin.execute(
        "insert into app.expert_meetings (case_id, type, discussion_on, sign_by, sign_rule_ref, send_by,"
        " send_rule_ref) values (%s, 'zz_conference', '2026-11-02', '2026-11-09', 'Rule Z.9', '2026-11-23',"
        " 'Rule Z.9') returning id",
        (w.case,),
    ).fetchone()
    assert row is not None
    meeting = row[0]
    admin.execute(
        "insert into app.expert_meeting_participants (case_id, meeting_id, name) values (%s, %s, 'Zz')",
        (w.case, meeting),
    )
    row = admin.execute(
        "insert into app.agenda_versions (case_id, meeting_id, version_no, storage_path, sha256)"
        " values (%s, %s, 1, 'x', %s) returning id",
        (w.case, meeting, "0" * 64),
    ).fetchone()
    assert row is not None
    admin.execute(
        "insert into app.agenda_items (case_id, meeting_id, agenda_version_id, number, text)"
        " values (%s, %s, %s, 1, %s)",
        (w.case, meeting, row[0], b"sealed"),
    )
    row = admin.execute(
        "insert into app.court_bundles (case_id, storage_path, sha256) values (%s, 'x', %s) returning id",
        (w.case, "0" * 64),
    ).fetchone()
    assert row is not None
    bundle = row[0]
    admin.execute(
        "insert into app.concordance (case_id, court_bundle_id, page_id, page_no, method)"
        " values (%s, %s, %s, 1, 'none')",
        (w.case, bundle, page),
    )
    # one history row for that concordance row (changed_by is the person the isolation cases are keyed on)
    admin.execute(
        "insert into app.concordance_history (concordance_id, court_bundle_id, page_id, page_no, previous_method,"
        " previous_score, previous_confirmed, changed_by)"
        " select id, court_bundle_id, page_id, page_no, 'none', 0, false, %s from app.concordance where case_id = %s",
        (w.expert, w.case),
    )
    admin.execute("insert into app.trial_pack_settings (case_id) values (%s)", (w.case,))
    admin.execute(
        "insert into app.trial_packs (case_id, report_version_id, court_bundle_id, sections, sha256, storage_path,"
        " page_count) values (%s, %s, %s, '{report}', 'x', 'x', 1)",
        (w.case, version, bundle),
    )
    admin.execute(
        "insert into app.offline_packages (case_id, report_version_id, device_label, format_version, expires_at)"
        " values (%s, %s, 'zz', 1, now())",
        (w.case, version),
    )
    admin.execute(
        "insert into app.readiness_replies (case_id, question_no, reply) values (%s, 1, %s)", (w.case, b"sealed")
    )
    admin.execute(
        "insert into app.trial_notes (case_id, text_sha256, text) values (%s, %s, %s)", (w.case, "0" * 64, b"sealed")
    )
    return {
        "documents": 1,
        "pages": 1,
        "report_versions": 1,
        "readiness_replies": 1,
        "trial_notes": 1,
        "expert_meetings": 1,
        "expert_meeting_participants": 1,
        "agenda_versions": 1,
        "agenda_items": 1,
        "court_bundles": 1,
        "concordance": 1,
        "trial_pack_settings": 1,
        "trial_packs": 1,
        "offline_packages": 1,
    }


def _after_serving_tables(admin: psycopg.Connection, seed: Seed, w: CaseWorld) -> dict[str, int]:
    """Slice G's case tables (migration 0700): one made-up row each, on a served version."""
    doc = seed.document(w.case)
    page = seed.page(w.case, doc, 701)
    fact = add_fact(admin, w.case, page, status="verified")
    question = add_question(admin, w.case, number=70, status="confirmed")
    served = add_report_version(admin, w.case, version_no=70)
    para = admin.execute(
        "insert into app.report_paragraphs (case_id, report_version_id, para_no, section, content_control_id, text)"
        " values (%s, %s, 1, 'opinion', 'cc70', %s) returning id",
        (w.case, served, b"sealed"),
    ).fetchone()
    assert para is not None
    admin.execute("update app.report_versions set status = 'locked', sha256 = %s where id = %s", ("d" * 64, served))
    admin.execute("update app.report_versions set status = 'served' where id = %s", (served,))
    direction = admin.execute(
        "insert into app.court_directions (case_id, made_on) values (%s, current_date) returning id", (w.case,)
    ).fetchone()
    assert direction is not None
    admin.execute(
        "insert into app.hearings (case_id, type, starts_on, ends_on) values (%s, 'zz_hearing', current_date,"
        " current_date)",
        (w.case,),
    )
    deadline = admin.execute(
        "insert into app.deadlines (case_id, kind, due_on, timezone, created_from, source)"
        " values (%s, 'zz_kind', current_date, 'UTC', 'manual', 'manual') returning id",
        (w.case,),
    ).fetchone()
    assert deadline is not None
    admin.execute(
        "insert into app.deadline_changes (case_id, deadline_id, new_due_on, reason, source)"
        " values (%s, %s, current_date, 'added', 'manual')",
        (w.case, deadline[0]),
    )
    rnd = admin.execute(
        "insert into app.written_question_rounds (case_id, number, received_on) values (%s, 1, current_date)"
        " returning id",
        (w.case,),
    ).fetchone()
    assert rnd is not None
    admin.execute(
        "insert into app.written_questions (case_id, round_id, number, text_verbatim) values (%s, %s, 1, %s)",
        (w.case, rnd[0], b"sealed"),
    )
    admin.execute(
        "insert into app.opposing_reports (case_id, document_id, received_on) values (%s, %s, current_date)",
        (w.case, doc),
    )
    admin.execute(
        "insert into app.opposing_claims (case_id, document_id, claim_no, text_verbatim, word_ids)"
        " values (%s, %s, 1, %s, '{w1}')",
        (w.case, doc, b"sealed"),
    )
    admin.execute(
        "insert into app.report_changes (case_id, served_version_id, kind, paragraph_id, old_text, new_text, reason)"
        " values (%s, %s, 'correction', %s, %s, %s, %s)",
        (w.case, served, para[0], b"sealed", b"sealed", b"sealed"),
    )
    admin.execute(
        "insert into app.may_matter (case_id, page_id, fact_id, question_id, why) values (%s, %s, %s, %s, 'zz')",
        (w.case, page, fact, question),
    )
    return {
        "documents": 1,
        "pages": 1,
        "facts": 1,
        "questions": 1,
        "report_versions": 1,
        "report_paragraphs": 1,
        "court_directions": 1,
        "hearings": 1,
        "deadlines": 1,
        "deadline_changes": 1,
        "written_question_rounds": 1,
        "written_questions": 1,
        "opposing_reports": 1,
        "opposing_claims": 1,
        "report_changes": 1,
        "may_matter": 1,
    }


def _page_review_rows(admin: psycopg.Connection, seed: Seed, w: CaseWorld) -> dict[str, int]:
    """Slice A's page versions, obligations, ledger and AI runs (migrations 0180 to 0184, 0250): one obligation
    carried to a second (with its transfer and disposition), and a run with an event and an answer given twice."""
    page = seed.page(w.case, seed.document(w.case), 980)

    def one(query: str, *params: object) -> uuid.UUID:
        row = admin.execute(query, params).fetchone()
        assert row is not None
        return uuid.UUID(str(row[0]))

    source = one(
        "insert into app.page_source_versions (case_id, page_id, source_event) values (%s, %s, 'zz:1') returning id",
        w.case,
        page,
    )
    text = one(
        "insert into app.page_text_versions (case_id, page_id, source_version_id, words_fingerprint, word_count,"
        " source_event) values (%s, %s, %s, %s, 0, 'zz:1') returning id",
        w.case,
        page,
        source,
        bytes(32),
    )
    served(admin, [page], w.expert)  # a receipt on that version (0250)
    run = one(
        "insert into app.focus_runs (case_id, focus_version_id, model_id, prompt_version, prompt_hash, pack_versions,"
        " max_output_tokens, batch_settings, config_hash) select %s, id, 'zz', '1', 'zz', '{}', 1, '{}', 'zz'"
        " from app.focus_versions where case_id = %s returning id",
        w.case,
        w.case,
    )
    first, second = (
        one(
            "insert into app.page_review_obligations (case_id, page_id, source_version_id, origin, label_key, run_id,"
            " text_version_id) values (%s, %s, %s, %s, 'zz_label', %s, %s) returning id",
            w.case,
            page,
            source,
            origin,
            run,
            text,
        )
        for origin in ("core", "ai_positive")
    )
    admin.execute(
        "insert into app.page_review_obligation_transfers (case_id, from_obligation_id, to_obligation_id, kind)"
        " values (%s, %s, %s, 'carried_to_new_version')",
        (w.case, first, second),
    )
    admin.execute(
        "insert into app.page_review_dispositions (obligation_id, case_id, kind) values (%s, %s, 'transferred')",
        (first, w.case),
    )
    admin.execute(
        "insert into app.case_review_ledgers (case_id, pages_total, pages_versioned, pages_reconciled)"
        " values (%s, 1, 1, 0)",
        (w.case,),
    )
    job = seed.job(w.case, kind="read_focus_entries")
    admin.execute(
        "insert into app.focus_run_events (case_id, run_id, kind, job_id) values (%s, %s, 'job_joined', %s)",
        (w.case, run, job),
    )
    entry = uuid.uuid4()
    earlier = None
    for _ in range(2):  # the later answer points back at the earlier one
        earlier = one(
            "insert into app.focus_run_results (case_id, run_id, entry_id, page_id, text_version_id, batch_id, status,"
            " supersedes_id) values (%s, %s, %s, %s, %s, gen_random_uuid(), 'not_read', %s) returning id",
            w.case,
            run,
            entry,
            page,
            text,
            earlier,
        )
    admin.execute("insert into app.focus_job_marks (job_id) values (%s)", (job,))  # no `case_id`: not counted
    admin.execute(
        "insert into app.focus_batch_usage (job_id, batch_id, entries, issues, calls, limiter_wait_ms, rate_limited,"
        " wall_ms) values (%s, gen_random_uuid(), 1, 1, 0, 0, 0, 0)",
        (job,),
    )
    return {
        "documents": 1,
        "pages": 1,
        "jobs": 1,
        "page_source_versions": 1,
        "page_pictures_served": 1,
        "page_text_versions": 1,
        "page_review_obligations": 2,
        "page_review_obligation_transfers": 1,
        "page_review_dispositions": 1,
        "case_review_ledgers": 1,
        "focus_runs": 1,
        "focus_run_events": 1,
        "focus_run_results": 2,
    }


def _page_state_tables(admin: psycopg.Connection, seed: Seed, w: CaseWorld) -> dict[str, int]:
    """The P2s tables (0170): made-up ids, word ids and codes only."""
    page = seed.page(w.case, seed.document(w.case), 801)
    admin.execute(
        "insert into app.ocr_words (page_id, bundle_id, n, word_id, text, polygon, confidence, source)"
        " select id, bundle_id, 1, 'w1', %s, array[0,0,1,0,1,1,0,1]::real[], 0.9, 'ocr' from app.pages where id = %s",
        (b"sealed", page),
    )
    first, second = (add_fact(admin, w.case, page, word_ids=["w1"]) for _ in range(2))
    admin.execute(
        "insert into app.fact_possible_duplicates (case_id, fact_id, other_fact_id) values (%s, %s, %s)",
        (w.case, first, second),
    )
    admin.execute(
        "insert into app.processing_revisions (case_id, number, hash)"
        " select %s, coalesce(max(number), 0) + 1, %s from app.processing_revisions where case_id = %s",
        (w.case, "a" * 64, w.case),
    )
    admin.execute("insert into app.page_stage_results (page_id, stage, stage_version) values (%s, 'zz', 1)", (page,))
    admin.execute("insert into app.page_regions (page_id, word_ids, reason) values (%s, '{w1}', 'no_fact')", (page,))
    return {
        "documents": 1,
        "pages": 1,
        "ocr_words": 1,
        "facts": 2,
        "fact_possible_duplicates": 1,
        "processing_revisions": 1,
        "page_stage_results": 1,
        "page_regions": 1,
    }


def _page_review_tables(admin: psycopg.Connection, seed: Seed, w: CaseWorld) -> dict[str, int]:
    """The reader's events (0244): made-up ids, codes and hashes only."""
    page = seed.page(w.case, seed.document(w.case), 802)
    admin.execute(
        "insert into app.ocr_words (page_id, bundle_id, n, word_id, text, polygon, confidence, source)"
        " select id, bundle_id, 1, 'w1', %s, array[0,0,1,0,1,1,0,1]::real[], 0.9, 'ocr' from app.pages where id = %s",
        (b"sealed", page),
    )
    fact = add_fact(admin, w.case, page, word_ids=["w1"])
    region = admin.execute(
        "insert into app.page_regions (page_id, word_ids, reason) values (%s, '{w1}', 'no_fact') returning id",
        (page,),
    ).fetchone()
    person = admin.execute("select named_expert_id from app.cases where id = %s", (w.case,)).fetchone()
    assert region is not None and person is not None
    who = (w.case, page, person[0])
    admin.execute(
        "insert into app.late_fact_acknowledgements (case_id, page_id, person_id, revision, fact_ids,"
        " fact_versions, result_hash) values (%s, %s, %s, 0, %s, '{1}', %s)",
        (*who, [fact], "a" * 64),
    )
    admin.execute(
        "insert into app.fact_resolutions (case_id, page_id, person_id, revision, fact_id, result_version, item,"
        " choice) values (%s, %s, %s, 0, %s, 1, 'incomplete', 'complete_as_is')",
        (*who, fact),
    )
    admin.execute(
        "insert into app.region_dispositions (case_id, page_id, person_id, revision, region_id, disposition)"
        " values (%s, %s, %s, 0, %s, 'no_fact')",
        (*who, region[0]),
    )
    admin.execute(
        "insert into app.own_eyes_checks (case_id, page_id, person_id, revision, image_sha256, outcome)"
        " values (%s, %s, %s, 0, %s, 'legible')",
        (*who, "b" * 64),
    )
    return {
        "documents": 1,
        "pages": 1,
        "ocr_words": 1,
        "facts": 1,
        "page_regions": 1,
        "late_fact_acknowledgements": 1,
        "fact_resolutions": 1,
        "region_dispositions": 1,
        "own_eyes_checks": 1,
    }


SEEDERS = (
    _documents_pages_facts,
    _jobs,
    _reports,
    _questions,
    _focus_rows,
    _people_rows,
    _legal_holds,
    _deletion_certificates,
    _setup_rows,
    _pipeline_tables,
    _reader_logs,
    _understand_rows,
    _write_tables,
    _report_tables,
    _after_serving_tables,
    _trial_tables,
    _page_review_rows,
    _page_state_tables,
    _page_review_tables,
)


def fill_every_case_table(admin: psycopg.Connection, seed: Seed, world: CaseWorld) -> dict[str, int]:
    """Rows in every case table except `cases` and `case_keys`; returns how many went in each."""
    counts: dict[str, int] = {}
    for seeder in SEEDERS:
        for table, n in seeder(admin, seed, world).items():
            counts[table] = counts.get(table, 0) + n
    return counts
