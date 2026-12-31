"""A case of about 900 pages, as a long bundle leaves it, for slice F's tests of speed (screens 16 and 17).

`fill_big_case()` adds to a case that exists already (`tests.fixtures.report.world.build`, or `Seed.case`), so the same
case can go on to be made ready, built, checked and signed. Everything is written in bulk, as the local admin role:
pages with their analysis, their sealed words, entries, facts, the expert's reads, AI calls, finished jobs, a confirmed
focus with every entry in a pile, and a built draft report. The words are a few made-up ones; nothing here is a real
record.

    big = await fill_big_case(admin, aconn, CRYPTO, w.case, w.expert)
    reads.rows |= {(w.case, page, no, w.expert) for no, page in big.read_pages.items()}  # only for a stand-in read log

The words are nearly all of the rows and of the time: a test that does not read them asks for few (`words_per_page`).
The tables' statistics are left as they are; `analyze()` brings them up to date, as autovacuum does in a cell.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import psycopg

from app.core.contracts.served import PARAGRAPH_PURPOSE
from app.core.crypto import CaseCrypto
from app.features.pipeline.paths import word_purpose
from tests.fixtures.report.focus import confirm_focus

WORDS = ("zzalpha", "zzbeta", "zzgamma", "zzdelta", "zzepsilon", "zzzeta", "zzeta", "zztheta", "zziota", "zzkappa")
SECTIONS = ("background", "opinion", "chronology", "methodology")
FILLED = (
    "documents pages page_analysis ocr_words record_entries facts page_reads ai_calls jobs entry_focus_scores"
    " focus_versions report_versions report_paragraphs"
).split()
_FACT_WORDS = 2


@dataclass(frozen=True)
class BigCase:
    case: uuid.UUID
    expert: uuid.UUID
    pages: dict[int, uuid.UUID]  # the pages added, by bundle page number
    read_pages: dict[int, uuid.UUID]  # those of them the expert has marked read
    set_aside: int  # those of them confirmed as copies
    facts: int
    entries: int
    ai_calls: int
    focus_version: uuid.UUID
    report_version: uuid.UUID
    paragraphs: int


def word_on(page_no: int, n: int) -> str:
    """The made-up word at position `n` (from 1) of a page."""
    return WORDS[(page_no * 7 + n) % len(WORDS)]


async def fill_big_case(
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    crypto: CaseCrypto,
    case: uuid.UUID,
    expert: uuid.UUID,
    *,
    pages: int = 900,
    words_per_page: int = 300,
    facts_per_page: int = 4,
    entries_per_page: int = 3,
    ai_calls_per_page: int = 4,
    paragraphs: int = 120,
    unread_every: int = 10,
) -> BigCase:
    """Add `pages` pages after the case's last one, and what a finished bundle has beside them.

    One page in `unread_every` is not read (0: all are), one in fifty is a confirmed copy, half have words read from
    an image. Half the facts are verified. `words_per_page` is at least the words the facts and entries point at."""
    words = max(words_per_page, facts_per_page * _FACT_WORDS, entries_per_page)
    with admin.transaction():
        ids = _pages(admin, case, pages)
        await _words(admin, aconn, crypto, case, ids, words)
        entries = _entries(admin, case, entries_per_page, words)
        facts = _facts(admin, case, facts_per_page)
        # one row at a time through the log's own trigger, which numbers and chains them
        admin.execute(
            "insert into app.page_reads (case_id, page_id, person_id, dwell_seconds)"
            " select %s, id, %s, 20 from zz_big where coalesce(no %% nullif(%s, 0), 1) <> 0 order by no",
            (case, expert, unread_every),
        )
        calls = _ai_calls_and_jobs(admin, case, ai_calls_per_page)
        version = confirm_focus(admin, case, expert, words=WORDS[:2])
        admin.execute(
            "insert into app.entry_focus_scores (entry_id, case_id, focus_version_id, band, score, core, core_reason)"
            " select e.id, %s, %s, (array['match', 'possible', 'none', 'none', 'none'])[1 + b.no %% 5], 0,"
            " b.no %% 25 = 0, case when b.no %% 25 = 0 then 'kind' end"
            " from app.record_entries e join zz_big b on b.id = e.page_id",
            (case, version),
        )
        admin.execute("drop table zz_big")
    report = await _report(admin, aconn, crypto, case, paragraphs)
    return BigCase(
        case=case,
        expert=expert,
        pages=ids,
        read_pages={no: page for no, page in ids.items() if not unread_every or no % unread_every},
        set_aside=sum(1 for no in ids if no % 50 == 1),
        facts=facts,
        entries=entries,
        ai_calls=calls,
        focus_version=version,
        report_version=report,
        paragraphs=paragraphs,
    )


def analyze(admin: psycopg.Connection) -> None:
    """Bring the statistics of the filled tables up to date, as autovacuum does in a cell."""
    for table in FILLED:
        admin.execute(f"analyze app.{table}")


def drop_words(admin: psycopg.Connection, big: BigCase) -> None:
    """Take the case's words out again, so later tests on the same database do not carry them."""
    admin.execute("delete from app.ocr_words where page_id = any(%s)", (list(big.pages.values()),))


def _count(cur: psycopg.Cursor) -> int:
    return max(cur.rowcount, 0)


def _pages(admin: psycopg.Connection, case: uuid.UUID, pages: int) -> dict[int, uuid.UUID]:
    """Pages in three files, with their analysis. `zz_big` holds the new pages for the statements that follow."""
    admin.execute(
        "create temp table zz_big on commit drop as"
        " select gen_random_uuid() as id, c.bundle_id, n, n + (select coalesce(max(p.bundle_page_no), 0)"
        " from app.pages p where p.bundle_id = c.bundle_id) as no"
        " from app.cases c, generate_series(1, %s) n where c.id = %s",
        (pages, case),
    )
    admin.execute(
        "with d as (insert into app.documents (bundle_id, kind, filename, sha256, pages)"
        " select bundle_id, 'records', 'big-' || f || '.pdf', repeat('0', 64), count(*)"
        " from (select bundle_id, n * 3 / (%s + 1) as f from zz_big) x group by bundle_id, f returning id, filename)"
        " insert into app.pages (id, bundle_id, document_id, bundle_page_no, text_source, ocr_confidence)"
        " select b.id, b.bundle_id, d.id, b.no, case when b.no %% 2 = 0 then 'ocr' else 'embedded' end, 0.95"
        " from zz_big b join d on d.filename = 'big-' || (b.n * 3 / (%s + 1)) || '.pdf'",
        (pages, pages),
    )
    admin.execute(  # a copy is of the page before it
        "update app.pages p set duplicate_of_page_id = o.id from zz_big b join zz_big o on o.no = b.no - 1"
        " where p.id = b.id and b.no % 50 = 1"
    )
    admin.execute(
        "insert into app.page_analysis (page_id, bundle_id, stage, word_count, extracted_at, entries_extracted_at,"
        " duplicate_status) select b.id, b.bundle_id, 'extract', 300, now(), now(),"
        " case when p.duplicate_of_page_id is not null then 'confirmed' end"
        " from zz_big b join app.pages p on p.id = b.id"
    )
    rows = admin.execute("select no, id from zz_big order by no").fetchall()
    return {int(no): page for no, page in rows}


async def _words(
    admin: psycopg.Connection,
    aconn: psycopg.AsyncConnection,
    crypto: CaseCrypto,
    case: uuid.UUID,
    ids: dict[int, uuid.UUID],
    words: int,
) -> None:
    """Every word sealed under its own purpose, as the pipeline seals it, in lines of ten."""
    row = admin.execute("select bundle_id from app.cases where id = %s", (case,)).fetchone()
    assert row is not None
    copy_sql = (
        "copy app.ocr_words (page_id, bundle_id, n, word_id, text, polygon, confidence, source) from stdin"
        " (format binary)"
    )
    boxes = []
    for n in range(1, words + 1):
        x, y = ((n - 1) % 10) / 10, ((n - 1) // 10) * 0.02
        boxes.append([x, y, x + 0.08, y, x + 0.08, y + 0.015, x, y + 0.015])
    with admin.cursor().copy(copy_sql) as copy:
        copy.set_types(["uuid", "uuid", "int4", "text", "bytea", "float4[]", "float4", "text"])
        for no, page in ids.items():
            for n in range(1, words + 1):
                word_id = f"w{n}"
                sealed = await crypto.encrypt(aconn, case, word_on(no, n).encode(), purpose=word_purpose(page, word_id))
                copy.write_row((page, row[0], n, word_id, sealed, boxes[n - 1], 0.95, "ocr"))


def _entries(admin: psycopg.Connection, case: uuid.UUID, per_page: int, words: int) -> int:
    each = max(words // per_page, 1) if per_page else 1
    return _count(
        admin.execute(
            "insert into app.record_entries (page_id, bundle_id, kind, first_n, last_n, event_date, extraction_version)"
            " select id, bundle_id, 'consultation', (k - 1) * %(each)s + 1, k * %(each)s,"
            " date '2015-01-01' + no * 3, 'v1' from zz_big, generate_series(1, %(per)s) k",
            {"each": each, "per": per_page},
        )
    )


def _facts(admin: psycopg.Connection, case: uuid.UUID, per_page: int) -> int:
    """Each fact is two words that stand next to each other on its page. The odd ones are verified."""
    made = _count(
        admin.execute(
            "insert into app.facts (case_id, page_id, kind, value, word_ids, event_date)"
            " select %(case)s, id, 'zz_result',"
            " (%(words)s::text[])[1 + (no * 7 + 2 * k - 1) %% %(size)s] || ' ' ||"
            " (%(words)s::text[])[1 + (no * 7 + 2 * k) %% %(size)s],"
            " array['w' || (2 * k - 1), 'w' || (2 * k)], date '2015-01-01' + no * 3"
            " from zz_big, generate_series(1, %(per)s) k",
            {"case": case, "words": list(WORDS), "size": len(WORDS), "per": per_page},
        )
    )
    admin.execute(
        "update app.facts set status = 'verified'"
        " where page_id in (select id from zz_big) and right(word_ids[1], 1) in ('1', '5')"
    )
    return made


def _ai_calls_and_jobs(admin: psycopg.Connection, case: uuid.UUID, per_page: int) -> int:
    """One finished job for each hundred pages, and the calls it made: a few tasks, each with one prompt version."""
    admin.execute(
        "create temp table zz_big_jobs on commit drop as"
        " select gen_random_uuid() as id, g from generate_series(0, (select max(n) from zz_big) / 100) g"
    )
    admin.execute("insert into app.jobs (id, case_id, kind) select id, %s, 'process_pages' from zz_big_jobs", (case,))
    for status in ("running", "done"):
        admin.execute(
            "update app.jobs set status = %s where id in (select id from zz_big_jobs)",
            (status,),
        )
    calls = _count(
        admin.execute(
            "insert into app.ai_calls (case_id, task_id, model_id, region, prompt_version, input_tokens, output_tokens,"
            " outcome, at, job_id) select %s, 'T-zz' || k, 'zz.model-in-region-v1', 'zz', 'v1', 900, 90, 'ok',"
            " now() - make_interval(secs => b.n), j.id"
            " from zz_big b join zz_big_jobs j on j.g = b.n / 100, generate_series(1, %s) k",
            (case, per_page),
        )
    )
    admin.execute("drop table zz_big_jobs")
    return calls


async def _report(
    admin: psycopg.Connection, aconn: psycopg.AsyncConnection, crypto: CaseCrypto, case: uuid.UUID, paragraphs: int
) -> uuid.UUID:
    """A built draft: its paragraphs sealed as `build_report` seals them, shared out over a few sections."""
    row = admin.execute(
        "insert into app.report_versions (case_id, version_no, type, display_name)"
        " select %s, coalesce(max(version_no), 0) + 1, 'main', 'Report' from app.report_versions where case_id = %s"
        " returning id",
        (case, case),
    ).fetchone()
    assert row is not None
    rows = []
    for n in range(1, paragraphs + 1):
        text = " ".join(word_on(n, k) for k in range(1, 61))
        sealed = await crypto.encrypt(aconn, case, text.encode(), purpose=PARAGRAPH_PURPOSE)
        section = SECTIONS[(n - 1) * len(SECTIONS) // paragraphs]
        rows.append((case, row[0], n, section, f"zz_{section}", sealed))
    with admin.cursor() as cur:
        cur.executemany(
            "insert into app.report_paragraphs"
            " (case_id, report_version_id, para_no, section, content_control_id, text)"
            " values (%s, %s, %s, %s, %s, %s)",
            rows,
        )
    return uuid.UUID(str(row[0]))
