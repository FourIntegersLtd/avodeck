"""Words Avodeck itself writes into a report document (not interface strings, which are i18n keys).

They are keyed by the pack's language. Packs do not carry section labels or document words yet (foundation
request in the slice F brief), so a section the expert's template does not name gets its key in plain words.
No court, party or profession word appears here (rule 11); those come from the packs.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Final

_WORDS: Final[dict[str, dict[str, str]]] = {
    "en": {
        "draft": "Draft {n}",
        "report": "Report {n}",
        "supplementary": "Supplementary report {n}",
        "question": "Question {n}",
        "references": "References",
        "pages_read": "Pages marked as read: {read} / {total}",
        # What the software did, one sentence per kind of help: the technical list stays in the audit record.
        "help_read_one": "The software read the text on 1 scanned page.",
        "help_read_other": "The software read the text on {n} scanned pages.",
        "help_second_reading": "The software made a second reading of pages that were hard to read.",
        "help_instructions": "The software read the instructions to suggest the case details.",
        "help_questions": "The software suggested the questions and issues in the case.",
        "help_facts": "The software picked out facts from the pages, each linked to the words on the page.",
        "help_missing": "The software listed records that appear to be missing.",
        "help_links": "The software suggested which facts bear on which question.",
        "help_checks": "The software ran extra checks on the records.",
        "help_wording": "The software checked the wording of my report and pointed out phrases to look at again.",
        # true of an answer nobody could use, too: the words were sent, and that is all these two say
        "help_wording_earlier": (
            "An earlier draft of this report was sent to the software to have its wording checked."
        ),
        "help_wording_opinion": "My opinion was sent to the software to have its wording checked while I wrote it.",
        "help_court": "The software helped to prepare papers for the court stage.",
        "help_other": "The software also helped to sort and check the records.",
        "no_tasks": "No automated reading was used.",
        "pages_set_aside": "Pages set aside (copies, removed or replaced) and not counted above: {n}",
        "pages_suggested_copies": "Pages suggested as copies, not confirmed by the expert when this"
        " report was built, so counted above: {n}",
        "incomplete_unreadable": "Pages that could not be read and were not typed in by the expert: {n}",
        "incomplete_processing": "The records were still being read when this report was built.",
        "incomplete_shortfall": "Files that stated more pages than were found: {n}",
        "date_basis_expert_entered": "date entered by the expert",
        "date_basis_other": "date as recorded",
        "undated_entries": "Entries with no date: {n}",
        "document": "{name}: pages {first} to {last}",
        "reference": "[{n}] p.{page}",
        "signed_on": "Dated {date}",
        "invoice": "Invoice {number}",
        "invoice_draft": "Draft invoice",
        "invoice_from": "From: {name}",
        "invoice_to": "To: {name}",
        "invoice_ref": "Reference: {ref}",
        "invoice_date": "Date: {date}",
        "invoice_tax_number": "Tax number: {number}",
        "invoice_time": "{hours} hours at {rate}",
        "invoice_expenses": "Expenses",
        "invoice_tax": "Tax at {rate}%",
        "invoice_total": "Total due",
        "invoice_credit": "Credit note {number}",
        "invoice_estimate": "Estimate given: {estimate}. This invoice: {amount}.",
        "invoice_how_to_pay": "How to pay",
        "invoice_bank_account_name": "Account name",
        "invoice_bank_sort_code": "Sort code",
        "invoice_bank_account_number": "Account number",
        "invoice_bank_iban": "IBAN",
        "invoice_bank_bic": "SWIFT/BIC",
        "spot_check_watermark": "Check by a colleague {ref}",
        "page_one": "{n} page",
        "page_other": "{n} pages",
        "entry_one": "{n} entry",
        "entry_other": "{n} entries",
        "scope_records": "I received {total}.{aside} I read {read} in full.",
        "scope_set_aside": " Set aside (copies, removed or replaced) and not counted below: {n}.",
        "scope_suggested_copies": " Pages suggested as copies, which I have not confirmed and so did not"
        " set aside: {n}.",
        "scope_all_read_aside": "I received {total}.{aside} I read in full every page that was not set aside.",
        "scope_via_entry": " I marked {via} as read from an entry on the page.",
        "scope_opened_unread": " I opened {opened} but did not read {them}; {listed}.",
        "scope_not_opened": " I did not open {unopened}; {listed}.",
        "scope_not_readable": " I have not read {unreadable} that the computer could not read and nobody has typed in;"
        " {listed}.",
        "scope_all_read": "I received {total} and read all of them in full.",
        "listed_one": "its page number is listed at the end of this appendix",
        "listed_other": "their page numbers are listed at the end of this appendix",
        "them_one": "it",
        "them_other": "them",
        "scope_issue": "Issue {number}: {text} (words used: {words})",
        "scope_issue_no_words": "Issue {number}: {text} (no words used)",
        "scope_spot": "I looked at {drawn} chosen at random from the records the searches did not pick up. I marked"
        " {relevant} as relevant and {not_relevant} as not relevant.",
        "scope_spot_whole": "I looked at every entry there was to choose a sample from: {drawn}"
        " the searches did not pick up. I marked {relevant}"
        " as relevant and {not_relevant} as not relevant.",
        "scope_spot_short": "I looked at {drawn} from the records the searches did not pick up. I marked {relevant}"
        " as relevant and {not_relevant} as not relevant.",
        "scope_spot_smaller": " This check was smaller than intended: it was meant to cover {intended}.",
        "scope_spot_smaller_aside": " This check was smaller than intended: it was meant to cover {intended}, and the"
        " others are on pages that were set aside.",
        "scope_spot_all_aside": "I could not check a sample of the records the searches did not pick up. The check"
        " was meant to cover {intended}, and all of them are on pages that were set aside.",
        "scope_spot_gone": " No longer in the records: {gone}.",
        "scope_spot_nothing": "No sample was checked, because there were no entries to choose one from.",
        "scope_spot_none": "I have not yet checked a sample of the records the searches did not pick up.",
        "scope_ai": "Avodeck numbered and read the pages by computer and suggested facts, each linked to the words on"
        " the page. It sorted the records using the issues and words above. It wrote none of my opinion. I checked"
        " every fact I cite against the page.",
        "scope_pack_terms": "Some of the words above came from a list kept in Avodeck.",
        "scope_ai_terms": "Some of the words above were suggested by Avodeck.",
        # the facts of a focused review (decision 0048): counts and dates only, never how well the searches work
        "scope_period_expert": "I set the dates I would read in full: {start} to {end}.",
        "scope_period_index_date": "The dates I was to read in full were {start} to {end}: a set number of days either"
        " side of the date of the event.",
        "scope_period_none": "No dates to read in full were set.",
        "scope_core": "{period} I was to read {total} in full whatever the searches found: {in_period} dated in that"
        " period, {undated} with no date, {kind} of a kind that is always read, {source} from a source that is always"
        " read. I marked {read} of them as read. An entry counts as read when its page was marked as read.",
        "scope_core_no_period": "{period} I was to read {total} in full whatever the searches found: {undated} with no"
        " date, {kind} of a kind that is always read, {source} from a source that is always read. I marked {read} of"
        " them as read. An entry counts as read when its page was marked as read.",
        "scope_core_copies": " The list I was to read in full includes {copies} on pages suggested as copies,"
        " which I have not confirmed.",
        "scope_core_empty": "{period} No entry was on the list I had to read in full whatever the searches found.",
        "scope_core_not_sorted": "No list of entries to read in full was made when these records were sorted.",
        "scope_unsorted": "Entries that were not sorted, so no search looked at them: {total}. I marked {read} of them"
        " as read.",
        "scope_unlisted": "The entries on these pages could not be listed by computer, so no search looked at them:"
        " {pages}",
        "scope_entries": "The records hold {total} on the pages that were not set aside. I opened {opened} and did not"
        " open {unopened}. An entry counts as opened when its page was opened.",
        "scope_entries_copies": " The total includes {copies} on pages suggested as copies, which I have"
        " not confirmed.",
        "scope_by_type": "Entries by type: {groups}.",
        "scope_by_year": "Entries by year: {groups}.",
        "scope_opened_group": "{name}: {opened} opened, {unopened} not opened",
        "scope_no_date": "no date",
        "scope_date_to_check": "date to check",
        "scope_search_words": "Search for the words above",
        "scope_search_codes": "Search for codes in the records",
        "scope_search_meaning": "Search for pages close in meaning to the issues above",
        "scope_search_meaning_by_entry": "Search for entries close in meaning to the issues above and to set questions",
        "scope_search_rules": "Search by set rules",
        "scope_search_ai_read": "Search by reading each entry",
        "scope_search_ai_read_ran": "Search by an AI model reading each entry",
        "scope_run_ran": "{search}: ran. It looked at {considered} and put forward {raised}.",
        "scope_run_partial": "{search}: ran in part. It looked at {considered} and put forward {raised}. It could not"
        " look at {missed}.",
        "scope_run_failed": "{search}: did not run. It could not look at {missed}.",
        "scope_run_ran_aside": "{search}: ran. When the records were last sorted, it looked at {considered} and put"
        " forward {raised}, not counting pages already set aside then.",
        "scope_run_partial_aside": "{search}: ran in part. When the records were last sorted, it looked at {considered}"
        " and put forward {raised}, not counting pages already set aside then. It could not look at {missed}. This can"
        " include entries on pages that were set aside.",
        "scope_run_failed_aside": "{search}: when the records were last sorted, it looked at no entries, not counting"
        " pages already set aside then. It could not look at {missed}. This can include entries on pages that were set"
        " aside.",
        "scope_run_off": "{search}: switched off.",
        "scope_run_nothing": "{search}: did not run. It had nothing to look for.",
        "scope_run_missing": "{search}: there is no record that it ran.",
        "scope_runs_none": "No record was kept of which searches ran.",
        # what the software could not read reliably, with the figures of the slices that own them (WRONG-006)
        "scope_software_pages": "Avodeck listed no facts from {total}: it could not read {failed} properly, and it"
        " found nothing to list on {empty}.",
        "scope_software_pages_failed": "Avodeck listed no facts from {pages} because it could not read {them}"
        " properly.",
        "scope_software_pages_empty": "Avodeck listed no facts from {pages} because it found nothing to list on"
        " {them}.",
        "scope_software_entries": "Avodeck could not read {entries} reliably: {each} on a page that is handwritten or"
        " was hard for Avodeck to read. The searches may have missed words there.",
        "scope_software_each_one": "it is",
        "scope_software_each_other": "each is",
        "scope_software_about": "These figures are about Avodeck's reading, not mine. They leave out pages set aside"
        " and the entries on them. Pages and entries are counted separately, and one page can hold several entries.",
        "scope_software_copies_one": "Avodeck suggested 1 page with no facts listed as a copy of another page, which"
        " I have not confirmed. Avodeck's count of pages with no facts listed does not include it; any entries on"
        " it are counted in the entry figures.",
        "scope_software_copies_other": "Avodeck suggested {n} pages with no facts listed as copies of other pages,"
        " which I have not confirmed. Avodeck's count of pages with no facts listed does not include them; any"
        " entries on them are counted in the entry figures.",
        "scope_earlier_check": "In an earlier check (version {version}) I looked at {drawn} the searches did not"
        " pick up. I marked {relevant} as relevant and {not_relevant} as not relevant.",
        "scope_earlier_unfinished": "An earlier check (version {version}) was not finished. I marked {answered} of"
        " {drawn}: {relevant} as relevant and {not_relevant} as not relevant.",
        "scope_sample_limit": "A sample shows only what is in the entries I looked at. It does not show what is in the"
        " entries I did not look at.",
        "scope_order": "A computer sorted the records and set the order they were shown to me in.",
        "scope_order_ai_read": "The AI model only suggested the order in which to read the entries.",
        "section_review_scope": "What I reviewed",
        "section_references": "References",
        # the title page, the view taken on a question, and the instructions in the list of documents
        "title_parties": "Parties: {names}",
        "title_instructed_by": "Instructed by: {name}, {firm}",
        "title_reference": "Their reference: {reference}",
        "title_expert": "Prepared by: {name}",
        "title_registration": "Registration: {body} {number}",
        "opinion_view": "View: {view}",
        "instruction_document": "{name}: instructions received {date}",
        "instruction_other": "Instructions received {date}",
        "instruction_document_undated": "{name}: instructions",
        "instruction_other_undated": "Instructions received",
        "scope_unopened": "Pages not opened: {pages}",
        "scope_opened_not_read": "Pages opened but not read: {pages}",
        "scope_unreadable": "Pages I have not read, that the computer could not read and nobody has typed in: {pages}",
        "screening_incomplete": "The list of pages that had to be read was not complete when this was written.",
        "screening_rows_head": "Pages the review required me to read, and when I read them:",
        "screening_read": "Page {page}: {why}. Read on {date} at {time}.",
        "screening_open": "Page {page}: I have not read it yet.",
        "screening_other_picture": "Page {page}: I have read it, but there is no record that I read the picture it has"
        " now.",
        "screening_moved": "Page {page}: what had to be read was moved to page {numbers}.",
        "screening_new_picture": "Page {page}: the page has a new picture, so the new picture had to be read.",
        "screening_removed": "Page {page}: closed on {date} because the page was removed.",
        "screening_replaced": "Page {page}: replaced by a clearer copy, page {numbers}.",
        "screening_replaced_open": "Page {page}: replaced by a clearer copy, page {numbers}, which I have not read"
        " yet.",
        "screening_why_period": "it is dated in the period I had to read in full",
        "screening_why_undated": "it has no date",
        "screening_why_kind": "its type is always read in full",
        "screening_why_source": "its source is always read in full",
        "screening_why_no_words": "the computer could not read an entry on it",
        "screening_why_ocr_failed": "the computer could not read it",
        "screening_why_extraction_failed": "the computer could not list its entries",
        "screening_why_too_long": "an entry on it was too long to screen",
        "screening_why_screening_failed": "the screening gave no answer for an entry on it",
        "screening_why_screening_cannot_assess": "the screening could not tell whether an entry on it is linked to an"
        " issue",
        "screening_why_ai": "the screening marked it as linked to an issue",
        "screening_why_ai_issue": "the screening marked it as linked to issue {number}",
        "screening_why_other": "it was listed for reading",
        "screening_may": "Pages the screening marked as possibly linked to an issue that I did not open ({pages}):"
        " {numbers}.",
        "screening_may_issue": "Possibly linked to issue {number}, and not opened: pages {numbers}.",
        "screening_earlier": "Flagged by an earlier screening, not by the final one: pages {numbers}.",
        "screening_share": "The screening marked {clear} of the {screened} entries it looked at as clearly linked to an"
        " issue. That is more than the limit set for this kind of case.",
    },
}


# The statement made from the page manifest (ADR 0050, behind `PIPELINE_PROGRESSIVE_READY`): counts and page numbers
# only. Kept out of `_WORDS`, which marks the drafts built before today's wording (`builder_version`): these are printed
# only with the flag on, where the draft's own statement is compared word for word (`statement_moved_on`).
_MANIFEST_WORDS: Final[dict[str, dict[str, str]]] = {
    "en": {
        "scope_processed": "Avodeck processed {processed}. I have read {read}.",
        "scope_eye_expert": "Page images I checked by eye and found {outcome}: {pages}",
        "scope_eye_other": "Page images checked by someone assisting me and found {outcome}: {pages}",
        "outcome_legible": "legible",
        "outcome_partly_legible": "partly legible",
        "outcome_illegible": "illegible",
        "outcome_no_relevant_information": "to hold no relevant information",
        "scope_failed": "Pages that could not be processed automatically: {pages}",
        "scope_regions": "Parts of pages recorded as unresolved: {n}, on pages {pages}",
    },
}


def manifest_word(language: str, key: str, **values: object) -> str:
    return _MANIFEST_WORDS.get(language.split("-")[0].lower(), _MANIFEST_WORDS["en"])[key].format(**values)


# Month names (full and short) a written date may use, by language, for the "every date is cited" check.
_MONTHS: Final[dict[str, tuple[str, ...]]] = {
    "en": (
        "january",
        "february",
        "march",
        "april",
        "may",
        "june",
        "july",
        "august",
        "september",
        "october",
        "november",
        "december",
        "jan",
        "feb",
        "mar",
        "apr",
        "jun",
        "jul",
        "aug",
        "sep",
        "sept",
        "oct",
        "nov",
        "dec",
    ),
}


def months(language: str) -> tuple[str, ...]:
    return _MONTHS.get(language.split("-")[0].lower(), _MONTHS["en"])


def long_date(language: str, date_order: str, day: date) -> str:
    """A date written out for a signed document, in the pack's date order ("18 October 2026")."""
    month = months(language)[day.month - 1].capitalize()
    if date_order.upper().startswith("M"):
        return f"{month} {day.day}, {day.year}"
    if date_order.upper().startswith("Y"):
        return f"{day.year} {month} {day.day}"
    return f"{day.day} {month} {day.year}"


def wording(language: str) -> dict[str, str]:
    """The words table of a language, English when there is none."""
    return _WORDS.get(language.split("-")[0].lower(), _WORDS["en"])


def word(language: str, key: str, **values: object) -> str:
    return wording(language)[key].format(**values)


def counted(language: str, noun: str, n: int) -> str:
    """ "1 page", "3 pages": a count with its noun (`page` or `entry`)."""
    return word(language, f"{noun}_one" if n == 1 else f"{noun}_other", n=n)


def by_number(language: str, key: str, n: int) -> str:
    """The singular or plural wording of `key` (`<key>_one` or `<key>_other`) for a count of `n`."""
    return word(language, f"{key}_one" if n == 1 else f"{key}_other")


def page_ranges(numbers: Sequence[int]) -> str:
    """Page numbers as the expert would list them: "3-6, 9"."""
    runs: list[list[int]] = []
    for n in sorted(set(numbers)):
        if runs and n == runs[-1][1] + 1:
            runs[-1][1] = n
        else:
            runs.append([n, n])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in runs)


def section_label(key: str, language: str = "en") -> str:
    """A section's heading for a section the expert's template has no heading for: the per-language words table's
    `section_<key>` when it has one, else the key in plain words."""
    return wording(language).get(f"section_{key}") or key.replace("_", " ").capitalize()
