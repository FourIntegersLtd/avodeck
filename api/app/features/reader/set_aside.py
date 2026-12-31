"""When a page counts as set aside as a copy (PV-09).

A page is set aside as a copy only once the expert has confirmed it (`page_analysis.duplicate_status = 'confirmed'`).
A copy the pipeline merely suggested, or one the expert chose to keep, is still read and still counted. The fragment
needs only the pages table aliased `p`, so every reader query can use it as it is.

Which pages are set aside for any reason (a copy, replaced, held back) is `core/contracts/set_aside`, and every count
and list uses that. This fragment is only for saying of a page that it is a copy.
"""

from __future__ import annotations

CONFIRMED_COPY = (
    "(p.duplicate_of_page_id is not null and exists (select 1 from app.page_analysis dup"
    " where dup.page_id = p.id and dup.duplicate_status = 'confirmed'))"
)
