"""A long case for the timeline (slice D): made-up words and dates, put in with a few bulk statements.

Everything the timeline reads is there: words, entries (checked and suggested), pages read, dated marks, links,
things to look at, availability changes, flags and quiet spells. No entry has a stored arrival, as on a case nobody
has run "Check again" on. Counts and ids only; no page text (rule 6)."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import LiteralString

import psycopg


@dataclass(frozen=True)
class Size:
    pages: int
    words: int = 40
    facts: int = 6
    links: int = 50
    findings: int = 20
    overrides: int = 10


def fill(
    admin: psycopg.Connection,
    case: uuid.UUID,
    document: uuid.UUID,
    person: uuid.UUID,
    kinds: Sequence[str],
    size: Size,
    question: uuid.UUID,
) -> None:
    """Pages numbered from 1, all read by `person`, with `size.facts` entries each; two in three are checked."""
    args = {
        "case": case, "doc": document, "person": person, "kinds": list(kinds), "question": question,
        "pages": size.pages, "words": size.words, "facts": size.facts, "links": size.links,
        "findings": size.findings, "overrides": size.overrides,
    }  # fmt: skip
    steps: tuple[LiteralString, ...] = (
        "insert into app.pages (bundle_id, document_id, bundle_page_no, source_type)"
        " select c.bundle_id, %(doc)s, n, 'zz_source' from app.cases c, generate_series(1, %(pages)s) n"
        " where c.id = %(case)s",
        "insert into app.ocr_words (page_id, bundle_id, n, word_id, text, polygon, confidence, source)"
        " select p.id, p.bundle_id, w, 'w' || w, '\\x00'::bytea, '{0,0,1,0,1,1,0,1}', 0.9, 'ocr'"
        " from app.pages p, generate_series(1, %(words)s) w where p.document_id = %(doc)s",
        "insert into app.facts (case_id, page_id, kind, value, word_ids, event_date)"
        " select %(case)s, p.id, (%(kinds)s::text[])[1 + (p.bundle_page_no + k) %% cardinality(%(kinds)s::text[])],"
        " 'zz', array['w' || (3 * k - 2), 'w' || (3 * k - 1), 'w' || (3 * k)],"
        " case when (p.bundle_page_no + k) %% 40 <> 0 then date '2015-01-01' + p.bundle_page_no * 3 + k end"
        " from app.pages p, generate_series(1, %(facts)s) k where p.document_id = %(doc)s",
        "update app.facts set status = 'verified' where case_id = %(case)s and word_ids[1] not in ('w1', 'w10')",
        "insert into app.page_source_versions (case_id, page_id, source_event, legacy)"
        " select %(case)s, id, 'zz:1', true from app.pages where document_id = %(doc)s",
        "insert into app.page_text_versions (case_id, page_id, source_version_id, words_fingerprint, word_count,"
        " source_event) select case_id, page_id, id, decode(repeat('00', 32), 'hex'), 0, 'zz:1'"
        " from app.page_source_versions where case_id = %(case)s",
        "insert into app.page_reads (case_id, page_id, person_id, dwell_seconds, counts_for_citing)"
        " select %(case)s, id, %(person)s, 5, true from app.pages where document_id = %(doc)s",
        "insert into app.page_analysis (page_id, bundle_id, availability_evidence)"
        " select id, bundle_id, jsonb_build_array(jsonb_build_object('kind', 'received', 'date',"
        " to_char(date '2015-01-09' + bundle_page_no * 3, 'YYYY-MM-DD'), 'word_ids', jsonb_build_array('w20', 'w21')))"
        " from app.pages where document_id = %(doc)s",
        "insert into app.fact_question_links (case_id, fact_id, question_id, source, status)"
        " select %(case)s, id, %(question)s, 'expert', 'confirmed' from app.facts where case_id = %(case)s"
        " and status = 'verified' order by event_date, id limit %(links)s",
        "insert into app.findings (case_id, check_key, rule, evidence_fact_ids, pack_version)"
        " select %(case)s, 'zz_check', 'zz_rule', array[id], 'zz' from app.facts where case_id = %(case)s"
        " and status = 'verified' and event_date is not null order by event_date, id limit %(findings)s",
        "insert into app.availability_overrides (case_id, fact_id, available_at, reason, person_id)"
        " select %(case)s, id, now(), 'zz', %(person)s from app.facts where case_id = %(case)s"
        " order by event_date desc, id limit %(overrides)s",
        "insert into app.record_gaps (case_id, source_type, fact_kind, gap_start, gap_end)"
        " select distinct %(case)s::uuid, 'zz_source', k, date '2015-06-01', date '2015-12-01'"
        " from unnest(%(kinds)s::text[]) k",
    )
    for step in steps:
        admin.execute(step, args)
