# Data dictionary (plain English)

Every table and field, explained in everyday words. Tables appear in the same order as `docs/architecture.md` section 4. Fields every table has (`id`, `created_at`, `case_id` on case tables) are explained once here and not repeated:

- **id**: a unique reference number the system gives each row. Other tables point to a row using it.
- **case_id**: which case this row belongs to. Used to keep each expert's cases private and to delete everything when a case ends.
- **created_at / at**: when the row was made (always stored in UTC and shown in the person's own time zone).

A field ending in `_id` points to a row in another table (e.g. `page_id` → a page). A field ending in `[]` holds a list. "From the pack" means the allowed values come from the case's packs, not from code.

## People

### people (anyone who can sign in)
| Field | In plain words |
|---|---|
| full_name | The person's name as shown in the app |
| email | Their sign-in email (unique within a country's system) |
| locale | Their language and spelling (e.g. British English) |
| timezone | Their local time zone, used to show dates and deadlines |
| home_region | Which country's system they belong to (UK, Australia, Canada) |
| records_custodian | Someone they nominate to look after their served cases if they die or can't work (name and email, both or neither; `PUT /me/custodian`, step-up) |
| focus_review_default | Whether their new cases start with focused review on (decision 0039). Each case keeps the setting it was made with, so changing this changes no case that exists. Off until they choose. Shown on Account and security only while the staff flag is on for them; `PUT /me/focus-default`, no step-up |
| closed_at | When they closed their account (empty if active). From then on they can only sign in to read the served cases they are named on |
| email_bounced_at | When an email to them bounced; no more emails until the address changes |
| must_change_password | They signed in with a temporary password from Avodeck support and must choose their own before anything else (cleared when they change or reset it; the app cannot set it directly) |
| (shown, not stored) greeting_name | The short form Today greets them with ("Dr Morgan"): the title their jurisdiction's pack gives their profession plus their surname; empty when the pack has no title |
| (shown, not stored) password_changed_at | When they last reset their password, read from the audit log; empty if they never have. Account and security says "Changed 3 months ago" |
| (shown, not stored) member_count | On each of their memberships: how many people currently belong to that organisation (1 reads "just you") |

### experts (the professional side of a person who gives evidence)
| Field | In plain words |
|---|---|
| person_id | Which person this expert profile belongs to |
| profession | Their profession (doctor, nurse, physiotherapist…) from the packs |
| specialties[] | Their fields of practice (e.g. general practice); a person can have several |
| registration_body | Their regulator (e.g. GMC), offered by the country pack for their profession |
| registration_number | Their registration number with that regulator |
| hourly_rate / currency | What they charge per hour and in which currency |
| default_retention | How long they normally keep a case after it ends |
| default_jurisdiction | The country/legal system their new cases usually use |

### expert_roles
| Field | In plain words |
|---|---|
| expert_id | Which expert held this role |
| specialty | The field the role was in |
| role_title | The job title (e.g. "GP partner") |
| setting | Where (e.g. in-hours practice, out of hours), from the specialty pack |
| period | From and to dates |

### expert_training
| Field | In plain words |
|---|---|
| title / year | The course or qualification and the year |

### report_templates
| Field | In plain words |
|---|---|
| owner_type / owner_id | Whether the template belongs to a person or an organisation, and which |
| storage_path | Where the Word file is kept |
| sha256 | A fingerprint of the file, proving it hasn't changed |
| style_map / heading_map | Which styles and headings in the file match which report sections |
| style_details (not stored) | What each style looks like (bold, italic, point size, numbered, indented), read from the Word file each time the template is shown |
| version | Goes up each time the template is replaced |

### declarations
| Field | In plain words |
|---|---|
| expert_id | Whose declaration |
| jurisdiction | Which legal system it's for |
| kind | Which declaration (e.g. expert's declaration) |
| text | Any wording the expert adds (court wording itself comes from the pack) |
| locked_at | When it became fixed (after their first served report) |

### signatures
| Field | In plain words |
|---|---|
| storage_path | Where the signature image is kept |
| method | Drawn on screen or photographed |

### sessions
| Field | In plain words |
|---|---|
| person_id | Whose sign-in |
| token_hash | A scrambled copy of the random token in the browser's cookie (the token itself is never stored) |
| csrf_hash | A scrambled copy of the second token the web app sends with every change, so another site cannot act for the person |
| device_label | Which device (e.g. "Chrome on Windows laptop") |
| aal | `aal1` after the password, `aal2` once the authenticator code is entered |
| mfa_verified_at | When the authenticator code was last entered (risky actions need it within 10 minutes) |
| auth_access_token, auth_refresh_token | Supabase Auth's own tokens, kept here so they never reach the browser |
| last_seen_at | When it was last used (30 minutes without use signs it out) |
| revoked_at | When it was signed out |
| revoked_reason | Why: signed out, signed out everywhere, idle, too old (12 hours), password reset |

### mfa_recovery_codes
| Field | In plain words |
|---|---|
| code_hash | A scrambled copy of a one-time backup code (the real code is only shown once) |
| used_at | When the code was used (each works once) |

### password_change_attempts
| Field | In plain words |
|---|---|
| failures / window_started_at | How many wrong current passwords were given when changing password in the current 15 minutes (5 lock it until the window ends) |

### mfa_attempts
| Field | In plain words |
|---|---|
| failures / window_started_at | How many wrong authenticator codes in the current 15 minutes (5 lock MFA until the window ends) |
| last_code_hash / last_code_at | A scrambled copy of the last code accepted and when, so the same code cannot be used twice |

### email_changes
| Field | In plain words |
|---|---|
| new_email | The address the person wants to sign in with |
| old_token_hash, new_token_hash | Scrambled copies of the links sent to the old and the new address |
| old_confirmed_at, new_confirmed_at | When each link was opened; the email changes once both are |
| completed_at | When the sign-in email changed |
| cancelled_at | When a newer request replaced this one |
| expires_at | Links stop working a day after the request |

## Organisations

### organisations
| Field | In plain words |
|---|---|
| name | The organisation's name (a person's own practice or a team) |
| kind | Personal (one person) or team |
| region | Which country's system it lives in |
| billing_profile_id | Which billing details its invoices use |
| policy | Its rules for members' cases (e.g. must use our template, keep records at least X years) |
| closed_at | When it was closed |

### memberships
| Field | In plain words |
|---|---|
| organisation_id / person_id | Which person belongs to which organisation |
| role | What they can do there: owner, admin, expert, assistant, viewer (see permissions) |
| started_at / ended_at | When they joined and left (history is kept) |

### invites
| Field | In plain words |
|---|---|
| email | Who was invited |
| role | The role they'll have when they accept |
| invited_by | Who sent it |
| token_hash | A scrambled copy of the secret in the email's link; the link itself is never kept |
| status | Waiting, accepted, cancelled or expired (a waiting invite past its expiry date reads as expired) |
| expires_at / accepted_at / accepted_by | When it stops working (7 days after sending); when it was accepted, and by whom |
| cancelled_at | When an owner or admin cancelled it |

### billing_profiles
| Field | In plain words |
|---|---|
| owner_type / owner_id | Whether these are a person's or an organisation's billing details |
| legal_name / address | The name and address printed on invoices |
| tax_number | VAT/GST number if registered |
| currency | Invoice currency |
| next_invoice_no | The next invoice number, so numbers never skip or repeat |
| bank_account_name / bank_sort_code / bank_account_number / bank_iban / bank_bic | Optional bank details printed in the invoice's "How to pay" box; never put in an email |

### notification_preferences
| Field | In plain words |
|---|---|
| person_id / organisation_id | Whose preferences, for which organisation's cases |
| channel | In the app, by email, or both |
| enabled | Whether messages go this way at all |
| digest | Whether to bundle emails into one a day |
| muted_kinds[] | Types of message they don't want |

### support_access_grants
| Field | In plain words |
|---|---|
| granted_by / granted_to | The expert giving permission and the support person receiving it (empty: anyone in support). Only a grant from the case's current named expert counts |
| reason | Why support needs to look, as a short code (never free text) |
| granted_at | When the permission was given (set by the database) |
| expires_at / revoked_at | When the permission ends by itself (at most 24 hours after it was given, checked every time) or was cancelled. A cancellation is never undone |

### custody_transfers
| Field | In plain words |
|---|---|
| case_id | The served case whose records pass on |
| from_person_id | The named expert who can no longer act (set by the database from the case) |
| to_person_id / to_organisation_id | Who now holds the records: the records custodian the expert named, or the case's own organisation, whose current owners and admins hold them (exactly one of the two; never a support staff member) |
| evidence_note | A short note of the evidence support saw (at most 200 characters, about the expert, never the patient) |
| transferred_by / transferred_at | The support staff member who recorded it, and when (set by the database) |
| revoked_at | When support undid a mistaken transfer. Never undone; the custodian then sees nothing |

### case_replacements
| Field | In plain words |
|---|---|
| case_id | The new case for the replacement expert |
| replaces_case_id | The served case it replaces (also linked `replaces` in `case_links`). A served case has one replacement at a time; asking again returns it |
| instructing_party_consented | Whether the instructing party agreed to the bundle being copied into the new case; the bundle is copied only when yes |
| recorded_by / recorded_at | The owner or admin who created the replacement, and when |

### support_staff
| Field | In plain words |
|---|---|
| person_id | The person who works for Avodeck support (they sign in like anyone else, with MFA) |
| added_at / removed_at | When they joined support and when they left it; only current staff can use a grant |

The support console stores nothing of its own. Its person look-up shows, for an account: when it closed, whether MFA is set up (from the latest sign-in), until when the code step is locked after too many wrong codes, how many backup codes are left, the last completed MFA, whether a new email waits to be confirmed, whether a records custodian is named, and which cases stop the account closing. Its organisation look-up shows members' roles and dates, invites' state (pending, accepted, cancelled, or expired once past `expires_at`), sent and expiry dates, owners, open cases and named expert changes. Its service check shows whether dictation and the key service are set up, seconds since the worker last checked in, and how many jobs wait or are paused. No names, emails, invite tokens or dates of birth.
### support_accounts
| Field | In plain words |
|---|---|
| person_id | The person whose account support created (they choose their own password and set up MFA at first sign-in) |
| created_by | The support staff member who created it |
| created_at | When the account was created |
| last_sent_at | When support last made a temporary password for the account (a new one at most once a minute) |
| (shown once, not stored) temporary_password | The password Avodeck made, in the answer that created or renewed it only; a repeat of that request says `password_shown` instead |

## Case

### cases
| Field | In plain words |
|---|---|
| organisation_id | Which organisation owns the case (and pays for it) |
| bundle_id | The bundle of pages this case reads; more than one case can point at the same bundle (ADR 0034) |
| named_expert_id | The expert whose evidence this is; only they sign and verify |
| verification_duty_roles | Which case roles may check a fact, set from the pack when the case is made (default: the named expert only) |
| jurisdiction / case_type / specialty | The three pack codes that set the case's rules and words |
| expert_role | What the expert was asked to do (e.g. breach of duty), from the pack |
| pack_versions | Which version of each pack the case uses, frozen for served reports |
| label | A short, non-identifying name for the case (e.g. "Mrs A") |
| subject_status | Whether the person the records are about is living, deceased, or a child |
| party_role | Which side instructed the expert (wording from the pack) |
| court_track | The court track, where the country has them (optional) |
| court_number | The court or claim number the expert typed (optional); the country's pack names it |
| due_date | When the report is due |
| period_start / period_end | The period of care the questions are about |
| stage | Where the case is in the workflow (prepare, read, understand, write, court) |
| status | Its state: draft, processing, active, served, settled, withdrawn, archived, deleted |
| on_hold | Paused (e.g. court stay); reminders stop and processing waits until it is cleared |
| retention_policy / delete_after | How long to keep the case after it ends (a short code), and the resulting deletion date |
| settled_at | When the case was last settled; set by the system, kept when archived, cleared when reopened. The retention clock runs from it |
| closed_at | When the case was last settled or withdrawn; set by the system, kept when archived or deleted, cleared when reopened. A withdrawn case's retention clock runs from it |

### case_members
| Field | In plain words |
|---|---|
| person_id | Who has been added to the case |
| case_role | What they do on it: assistant, supervisor, co-expert or viewer |
| added_by / added_at / removed_at | Who added them and when; when removed |

### case_parties
| Field | In plain words |
|---|---|
| role_key | Their side in the claim (from the pack, e.g. other side) |
| name | The party's name (e.g. a hospital trust) |
| representative | Their lawyer or representative, if known |

### case_instructing_parties
| Field | In plain words |
|---|---|
| type_key | What sort of instructing party (solicitor, insurer, coroner…) from the pack |
| name / firm / email | Who they are and where to send things (plain text, not encrypted under the case key; see the slice C brief) |
| reference | Their own reference for the case, if given |
| effective_from / effective_to | When this party took over or stopped (e.g. a change of firm) |
| replaces_id | The earlier row this one took over from, after a change of firm |

A joint expert is one with two or more current instructing parties; no separate flag is stored.

### case_links
| Field | In plain words |
|---|---|
| linked_case_id | The other case |
| kind | How they relate: related claim, inquest, previous instruction, replaces |

### instruction_versions
| Field | In plain words |
|---|---|
| version_no | 1 for the first instructions, then 2, 3… in the order they arrived |
| kind | Original letter, supplementary letter, or oral instructions |
| document_id | The letter itself (if written) |
| received_on | When the instructions were received |
| locked_at / locked_by | When and by whom the questions in this version were locked; never undone |

### case_instructions
| Field | In plain words |
|---|---|
| instruction_version_id | The oral instruction version these words belong to |
| text | The words of the oral instructions, encrypted under the case key |
| source | Typed, or dictated (from a saved transcript) |
| transcript_id | The dictation they came from, if dictated |
| received_on | The date the instructions were given |

### case_subject_identity
| Field | In plain words |
|---|---|
| name | The person's own name, sealed with the case key; only used to hide it from the reading tools |
| other_names | Other names they are known by (a list), sealed |
| date_of_birth | Their date of birth, read in the pack's date order and sealed |

### case_subject_keys
| Field | In plain words |
|---|---|
| key_hash | A keyed fingerprint of the subject's identifier, used only to warn about duplicate cases; the identifier itself is never kept |

### conflict_answers
| Field | In plain words |
|---|---|
| question_key | Which conflict question (e.g. "have you treated this person?"), from the jurisdiction pack |
| answer / detail | Yes or no, and the expert's explanation (kept encrypted; only with a yes, and required where the pack says so) |
| answered_by | Who answered (the named expert) |
| version / created_at / updated_at | Goes up on each change; when first and last answered (conflicts can be declared later too) |

### conflict_answer_history
| Field | In plain words |
|---|---|
| question_key / answer / detail | One answer exactly as it was given or changed (the detail stays encrypted) |
| answered_by / created_at / recorded_at | Who gave it and when (`recorded_at` is the exact moment, for order); the answers behind a declaration are the latest ones before it |

### conflict_declarations
| Field | In plain words |
|---|---|
| outcome | No conflicts, or conflicts disclosed |
| declared_by / created_at | Who declared and when; the latest one is the current declaration |

### case_withdrawals
| Field | In plain words |
|---|---|
| reason | Why the expert withdrew (kept encrypted) |
| withdrawn_by / created_at | Who withdrew and when |

### questions
| Field | In plain words |
|---|---|
| instruction_version_id | Which set of instructions asked it |
| source_instruction_version_id | The instruction version this question was extracted from (immutable; stays fixed even when a new letter re-points instruction_version_id) |
| source | Who found this question: `letter` (AI extraction) or `expert` (the doctor added it) |
| number | Its number in the letter |
| text_verbatim | The exact words of the question |
| removed_at | When the expert removed a question they added. A removed question is kept and hidden from the app, and the issue it gave is removed. A question with an opinion or range note on it cannot be removed |
| short_title | A label of at most 40 characters for tabs and lists: the model's label, or the first clause of the question when it gave none. A label only; never replaces the question |
| source_word_ids[] | Where those words are in the letter, as proof |
| para_ref | The paragraph of the letter |
| kind | Type of question (e.g. breach, causation) from the pack |
| outside_expertise | Flag that it may be outside the expert's field (they decide) |
| answer_parts[] | The parts of the question the expert answers (e.g. timing only); empty means all of it. Locked once the question is confirmed |
| outside_expertise_source | Who says it is outside the expert's field: `pack` (suggested it is) or `expert` (their yes or their no, which a change of kind then leaves alone); empty when nobody has said. Locked once confirmed |
| status / confirmed_text | Whether the expert has confirmed it, and any tidied wording (the original is kept) |
| seeded_issue_id | The issue this question gave once it was confirmed (or the one that already stood for the same words), while focused review is on; empty until then. It stops a question being made an issue twice and an issue the expert removed coming back |
| version | Goes up each time the question changes |

### assumptions
| Field | In plain words |
|---|---|
| number / para_ref | Its order and the paragraph of the letter |
| text_verbatim / source_word_ids[] | The exact words the expert is told to assume, and where they are (plain text, not encrypted under the case key; see the slice C brief) |
| status / confirmed_text | Suggested, confirmed or edited, and any tidied wording (the original is kept) |

### instruction_extractions
| Field | In plain words |
|---|---|
| instruction_version_id / job_id | Which letter was read, by which job |
| questions / assumptions / rejected | How many were kept, and how many suggestions were refused because the letter did not say them |
| reopened | Whether this letter reopened a confirmed set of questions |
| model_task / prompt_version | Which AI task and prompt version read it |

### prefill_suggestions
| Field | In plain words |
|---|---|
| field | Which case detail: instructing party's name, firm or type, the side they act for, due date, court track, a name on the other side. Never who the case is about: the expert writes that |
| value | The suggestion (kept encrypted): words from the letter, a pack key, or a date |
| word_ids[] | Where in the letter it comes from, as proof |
| status / decided_by / decided_at | Waiting, accepted or dismissed, by whom and when (decided once) |
| model_task / prompt_version | Which AI task and prompt version suggested it |

### prefill_runs
| Field | In plain words |
|---|---|
| job_id | The job that read the letter |
| kept / rejected | How many suggestions were kept, and how many refused |

## Bundle

### bundles
| Field | In plain words |
|---|---|
| source_case_id | The case the bundle was first created for (lineage only; never read when deciding access or deleting, ADR 0034) |
| page_count | How many pages it has |
| page_high_water | The highest page number ever given out in this bundle. New pages are numbered after it, so a number a deleted file gave up is never handed to another page (never goes down) |

### documents
| Field | In plain words |
|---|---|
| kind | What it is: records, instructions, witness statement, written questions, agenda, other expert's report, court bundle, other |
| filename / storage_path | The file's name and where it's kept (encrypted) |
| sha256 | Fingerprint proving the file is exactly as received |
| sha256_verified_at | When the server last re-read the stored parts and confirmed they match the fingerprint (set when the upload finished; empty for older documents) |
| pages | How many pages it has |
| pages_declared | The page count the PDF itself states. When it is higher than `pages`, the file may have lost pages and the bundle summary says so (`page_shortfalls`). Empty for files we converted ourselves |
| received_on / obtained_how | When it arrived and from whom/how |
| bundle_version | Which delivery of records it came in (v1, v2…) |
| unreadable_reason | Why we couldn't open it: password-protected (`locked`), `damaged`, `altered` (the stored file no longer matches the fingerprint or the number of parts that were uploaded, so it was not read), or too long (`too_many_pages`: more pages than one document or the whole bundle may hold). Empty for every file that opened. A file with a reason has no pages; the instructing party is asked for a readable copy |
| split_of_page_id | If these pages were made by cutting a two-page scan in two, the page that was cut |
| one_pass | The one pass (ADR 0050) was left to scan and cut this records file, so it finishes that way even if `PIPELINE_PROGRESSIVE_READY` is turned off |

### document_scans
| Field | In plain words |
|---|---|
| clean / signature | Whether the safety scan passed, and what it found if not |
| media_type | What kind of file it really is (PDF, email, image, Word, zip, audio…), read from its contents |
| scanned_at / split_at | When it was scanned and when its pages were numbered |
| sha256 / size_bytes | With `PIPELINE_PROGRESSIVE_READY` on: a fingerprint and the length of what the scanner was sent, so a later read that differs is refused. Empty otherwise |
| first_page_no | With the flag on: the bundle number of the file's first page, set before any page is drawn. `split_at` is then set when its last page is stored |

### document_parts
| Field | In plain words |
|---|---|
| parent_document_id | The email or zip file it came inside |
| document_id | The part itself, kept as a document of its own |
| part_no | Its place in the parent (attachments in order, zip files by name) |
| media_type | What kind of file the part is |
| size | How big the part was when it was unpacked; one upload may only unpack so much in total, however deeply its zips and emails sit inside each other |

### exhibits
| Field | In plain words |
|---|---|
| document_id | The file it was received as (or found inside) |
| media_type | Audio, video, medical image, etc. |
| size | How big the file is |
| storage_path / sha256 | Where it's kept and its fingerprint |
| note | The expert's description (Avodeck can't read these) |

### pages
| Field | In plain words |
|---|---|
| document_id | Which file the page came from |
| source_page_index | The page's place in its file, counting from 0, set when the pages were numbered and never changed. The page is always cut from here, whatever happens to the pages around it |
| bundle_page_no | Its permanent page number (never changes) |
| source_type | Where the page is from (GP record, hospital, results…) from the pack. It is the software's reading of the page, never confirmed by a person, and the sorted-pages answer marks it `suggested` (`source_type_status`) |
| image_path | Where the picture of the page is kept |
| content_sha256 | Fingerprint of the page's own file when it was cut. It is checked each time the page is read again; a page file that no longer matches is not read and is listed as unreadable |
| text_source | Whether its words came from the file itself or from OCR |
| ocr_confidence | How sure the computer is that it read the page correctly |
| handwriting | Whether it's handwritten |
| rotation | How it has been turned for reading (by you, or by us when a scan came in sideways or upside down) |
| straightened | Yes when we turned a scanned page the right way up ourselves when first reading it (the page angle the reading service detected, snapped to a quarter turn; small tilts are left). The page keeps its number and its words keep their places. Counted on "Your bundle is ready" |
| duplicate_of_page_id | If it's a copy, which page it copies |
| superseded_by_page_id | If a clearer copy arrived, which page replaces it |
| split_of_page_id | If this page is one half of a two-page scan, the page it was cut from (that page keeps its number and facts) |
| quarantined | Marked as another person's record: hidden, and when, why and by whom |
| unreadable | The computer couldn't read it; it's in "Pages we couldn't read". Clears when you type the page out yourself, or when a page the computer first failed to cut is cut again and read |
| needs_clearer_copy | The expert asked for a clearer copy; the page goes on the next request to the instructing party |
| relevance | The expert's judgement: relevant, background, or nothing relevant on the page |
| language | The page's language, if not the pack's |
| transcribed_by_expert_text | The expert's own typing of a page the computer couldn't read, sealed with the case key (never stored as plain text) |

### page_analysis
| Field | In plain words |
|---|---|
| stage | How far the worker has got with the page |
| word_count / typed_words | How many words were read, and how many were typed rather than handwritten |
| phash / minhash | Fingerprints of the picture and the words, used to find duplicates |
| printed_dates | Dates printed on the page (used to find gaps) |
| extraction | What was read from the page, sealed with the case key. When the page is read again, the page's first answer is kept inside it (`first_answer`) beside the latest one |
| availability_evidence | When the page was received, filed, seen or sent to the clinician: each with its words on the page and the date read by code in the pack's date order (empty when the printed date could be read two ways) |
| needs_human / reason | Whether a person must check the page, with a short reason: OCR or words-check reasons (`ocr_failed` when the reading service failed, `altered` when the page file no longer matches its fingerprint, `no_words` when the page was read and is really empty, `invalid_output`, and the words check's own codes `not_in_words`, `unknown_word`, `not_contiguous`, `empty_value`, `hidden_characters`, `no_cited_words`), or, when the page reads cleanly but extraction found too little of it, `no_facts` (nothing kept) or `low_coverage` (under half the page's words covered). A short page with some words but no facts gets the lighter `few_words` (fewer than 40 countable words, the line below which the coverage check never speaks); it does not ask for a person to check. A suggested copy (`duplicate_status` = `suggested`) is still read and extracted; only an expert-confirmed copy is set aside |
| model_id | Which model read the page |
| refusal_codes | Every reason a suggestion on the page was refused for the words check (`not_in_words`, `unknown_word`, `not_contiguous`, `empty_value`, `hidden_characters`, `no_cited_words`), or dropped because it cites a crossed-out word (`crossed_out`): codes only, never text. With the model lanes (ADR 0049) the codes are the last answering lane's, and may also be `unknown_kind`, `anchor_not_offered`, `unknown_field`, `repeated_field`, `masked_identifier`, `wrong_shape`, `anchor_mismatch` or `other_record`. `reason` keeps the first |
| read_failure | Why the page has no words: `ocr_failed` (the reading service failed) or `altered` (the page file changed). Empty for a page read as it is, including one read as empty (`reason` = `no_words`) |
| duplicate_status / duplicate_by / duplicate_at / duplicate_version | Whether it was set aside as a duplicate, who decided and when (If-Match) |
| references_checked_at | When its mentions of other documents were checked |

### page_embeddings
| Field | In plain words |
|---|---|
| page_id | The page the vector describes (one per page) |
| model | Which embedder made it; a page made by an older one is made again |
| embedding | The search vector, made from the page's words with names and identifiers taken out |
| created_at / updated_at | When it was first made and last remade |

### entry_embeddings
| Field | In plain words |
|---|---|
| entry_id | The record entry the vector describes (one per entry) |
| bundle_id | The bundle the entry is in |
| model | Which embedder made it; an entry made by an older one is made again |
| embedding | The search vector, made from the entry's words with names and identifiers taken out |
| created_at / updated_at | When it was first made and last remade |

### pipeline_runs
| Field | In plain words |
|---|---|
| job_id | The bundle job that was cut into page batches (one run per job) |
| state | Where the run is: waiting for the reading batches, ready for the next step, finishing, done, or closed |
| batch_pages / window | How many pages a batch has and how many batches may run at once |
| child_queue | The queue the batches run on |
| date_anchor | The latest printed date found when the run was planned, used to read two-digit years |
| planned_at / ready_at / reopened_at / finished_at / closed_at | When each thing happened |
| closed_by_job_id | The newer bundle job that took the run over |

### pipeline_batches
| Field | In plain words |
|---|---|
| run_job_id | The run this batch belongs to |
| phase | Reading the words (`ocr`) or finding what is on the pages (`sort`) |
| seq | The batch's place in its phase |
| first_page_no / last_page_no / page_count | The page numbers it covers and how many pages still needed work |
| child_job_id | The job that reads it (empty until queued; set once) |
| completed_at | When it finished |

### page_quarantines
| Field | In plain words |
|---|---|
| page_id | The page that may belong to someone else |
| status | Suggested, confirmed, dismissed, undone, or deleted (purged) |
| reason | A short label (e.g. not this person) |
| suggested_by | Who suggested it (empty when the worker did) |
| confirmed_by / confirmed_at | The named expert who confirmed it, and when |
| closed_by / closed_at | Who dismissed or undid it, and when |
| purged_at | When the page's image and text were deleted (the number stays) |
| prior_facts | Which suggestions were set aside, so an undo restores them |
| version | Changes each time it is changed (If-Match) |

### page_replacements
| Field | In plain words |
|---|---|
| page_id | The page a clearer copy replaces |
| document_id | The later records holding the clearer copy |
| new_page_id / linked_at | The new page that supersedes it, and when the link was made |
| requested_by | Who said which page it replaces |

### ocr_words
| Field | In plain words |
|---|---|
| page_id / word_index | Which page, and which word in reading order |
| text | The word |
| polygon | Where it sits on the page (used to highlight it) |
| confidence | How sure the computer is about the word |
| source | Whether it came from OCR, the file's own text, or the expert's transcription |

### facts
| Field | In plain words |
|---|---|
| page_id | The page it was found on |
| kind | What sort of thing it is (consultation, result, prescription…) from the pack |
| fields | The details (e.g. test name, units) |
| value | The key value (e.g. "9 ug/L"), as plain text only on rows stored before it was sealed (0242); empty once sealed. A later migration drops the column |
| value_sealed | The same value sealed with the case key, like page text (purpose `facts/{fact_id}/value`); it can hold names. New rows are written here; the `seal_fact_values` job moves older ones without changing anything else about the fact (no new version, no line in the check log). A row never holds both (0242) |
| word_ids[] | The exact words on the page it came from, the proof |
| bbox | The box drawn around it on the page |
| event_date / date_basis | When it happened, and how the date was read. `printed`: a full date printed on the page. `printed_century`: a two-digit year (such as 87) with the century worked out by a fixed rule from the latest clear date in the bundle; please check. `line_above`: no date on the fact itself, so the nearest date on the same line or the line above was used; please check. `please_check`: the date was unclear or not printed where the fact is, and none was set; or a date is set that may belong to another entry, or cannot be right, for the expert to check (ADR 0017). `expert_entered`: the expert typed the date, or changed the one read from the page (0227); never shown as read from the page |
| date_word_ids | The words on the page that print the date: in the words the fact cites, or above them. Empty when the date was stored before this was kept (0165), was typed by the expert, or the page was read again |
| available_at / availability_basis | When the clinician could first have seen it, and how we know. Set through `app.set_fact_availability()`, which keeps the fact version |
| status | Suggested, checked by the expert, not right, or changed |
| withdrawn_reason | Set when the system, not the expert, withdrew a suggestion: `reread` (the page was read again), `replaced` (a clearer copy or a new run), `split` (the page was cut in two), `duplicate` (the same fact was stored twice on the page). Empty for the expert's own "not right". A withdrawn fact is not shown to the expert and not counted as checked |
| version | Goes up when the fact is changed, so citations know |
| model_task / model_id / prompt_version | Which AI task, model and instructions suggested it |

### fact_verifications
| Field | In plain words |
|---|---|
| person_id | Who checked it; empty only for `remapped` rows, which the reading job writes (0207) |
| seq | Its place in the case's list of checks |
| action | Correct, not right, changed, moved to a clearer copy, `undo`: the check, or the "not right", was taken back (decision 0042, 0237, 0240), or `remapped`: the page was read again (turned or typed out) and the fact was moved onto the same words in the new reading (0207). Rows with reason `repair_0241` were written by the repair of checks the old Undo made (0241) |
| old_value / new_value / reason | What it was, what it became, and why. The two values are plain only when the fact stored them plain; earlier rows are never rewritten |
| old_value_sealed / new_value_sealed | What it was and what it became, when the fact stored them sealed: copies of `facts.value_sealed`, opened the same way. Part of the row's hash (0242) |
| (shown to the client) | A fact read by the client carries `verified_by` and `verified_at`: the person and time of its latest check, taken from this log; empty while the fact is only suggested |
| old_fields / new_fields | The details before and after a change |
| old_word_ids / new_word_ids | The words it pointed to before and after a change |
| old_page_id / new_page_id | The page it was on before and after a move to a clearer copy |
| at | When the check was made |
| correction_id | The expert's reading of misread words (`word_corrections`) the check relied on, if any (0211) |
| old_event_date / new_event_date | The date of the fact before and after the check (0227); empty on checks that predate the column. Part of the row's hash |
| old_date_basis / new_date_basis | How that date was read before and after: as for `facts.date_basis`, and `expert_entered` when the expert typed or changed the date (0227). Part of the row's hash |
| prev_hash / hash | Links to the previous check so any tampering is obvious |

### page_reads
| Field | In plain words |
|---|---|
| page_id / person_id | Which page was read, by whom |
| seq | Its place in the case's list of reads |
| at / dwell_seconds | When, and how long they spent on it |
| counts_for_citing | Whether it was the named expert's read (only those let a fact be cited) |
| via | How the page was read: `page` (on its own screen), `transcript` (by reading its entries, 0215) or `entry` ("I've read this" on a group entry, after its picture was shown, 0233) |
| source_version_id | The version of the page's picture the person had been sent (0250). Empty on reads made before, and on a transcript or typing read of a page whose current picture they were never sent |
| prev_hash / hash | Links to the previous entry so any tampering is obvious |

### second_readings
| Field | In plain words |
|---|---|
| page_id | The page that was read again; one row per page |
| status | `queued` (waiting), `done`, `refused` (we could not hide the names safely, so nothing was sent) or `failed` |
| reason | A short code for a refusal or failure; never any text from the page |
| lines | The model's copy of the handwriting, sealed with the case key; shown beside the page, never merged into the expert's words |
| requested_by / requested_at / finished_at | Who asked, when, and when it ended (0216). A job records its outcome only for the request it read, so asking again is never overwritten by an older job |
| page_rotation | How the page was turned when the expert asked; if it differs when the job runs, the request is refused (`page_changed`, 0217) |
| image_sha256 | A fingerprint of the page picture as stored when the expert asked; if the picture was redrawn since, the request is refused (`page_changed`, 0218) |
| prompt_version | The version of the instructions the model was given for this reading, so the screen can say the lines were read by the software (0224) |
| job_id | The job queued for this page's reading (0225); asking again for a page turned and drawn as before answers with this job, never another page's |
| ocr_model_id | The OCR model that read the page again to find where its words are (only for a page the expert typed out; empty otherwise). The call itself is also an `ai_calls` row with the service version, region and job (0230) |

### transcript_views
| Field | In plain words |
|---|---|
| page_id / person_id / entry_id | Which page, whose view, and which entry of the records transcript was on screen |
| dwell_ms | How long the entry was on screen (milliseconds); the server adds these up to decide a page is read (1.5 seconds per entry) |
| picture_opened | True when the person opened the picture of a page that has no entries; that also counts as reading it |
| at | When it was reported. Never edited or removed (0215) |

### fact_flags
| Field | In plain words |
|---|---|
| fact_id / person_id | Which fact, flagged by whom; no person for `recheck` flags, which the reading job writes (0205) |
| flagged_for | Why it was flagged: `points` (to consider under points against), or `recheck` ("Please check": its page was read again and its words were not found; the flag goes when the expert checks the fact again; also set on a new result whose name, figure and unit are not printed on one row, or that has a name and no value) (0205) |
| at | When it was flagged |

### word_corrections
| Field | In plain words |
|---|---|
| page_id | The page the words are on; the correction goes with the page (decision 0018) |
| word_ids | The run of words the computer misread, among the words a fact cites |
| text | What the named expert says those words really say; sealed with the case key, never logged |
| person_id | The named expert who typed it |
| created_at / superseded_at | When it was typed, and when a later reading of any of the same words, or new words for the page (turned, read again, typed out), replaced it (set once; 0211) |

### page_turns
| Field | In plain words |
|---|---|
| page_id | The page; the turn goes with the page (no case_id, like `word_corrections`) (0213) |
| degrees | How far the page is turned for reading, clockwise: 0 (upright), 90, 180 or 270. Only how it is shown: the picture, the words and the facts never change |
| person_id | Who turned it last (the named expert or an assistant) |
| created_at | When the page was first turned |
| updated_at | When it was last turned |

### clips
| Field | In plain words |
|---|---|
| id | The clip |
| case_id, page_id | The case and the page it was cut from (0235) |
| region | Where on the page: left, top, right and bottom as shares of the page (0 to 1) as it was shown when the clip was made |
| rotation | How the page was turned (0, 90, 180 or 270 clockwise) where the expert drew the box; the picture was cut in that turn |
| label | The expert's own name for the clip, sealed with the case key, never logged; empty when none |
| image_path | Where the sealed picture is kept, under the case's own folder |
| sha256 | Fingerprint of the picture, so a report can show it has not changed |
| width_px, height_px | The size of the picture |
| created_by, created_at | Who made it and when |
| removed_at | When it was taken off the list; its picture is kept so a figure already placed still shows |

### page_transcriptions
| Field | In plain words |
|---|---|
| page_id | The unreadable page the expert typed out; the rows go with the page (no case_id) (0228) |
| person_id | Who typed it |
| text | What they typed; sealed with the case key, never logged. The page holds the latest; this keeps every typing |
| at | When it was saved |

### page_changes
| Field | In plain words |
|---|---|
| page_id | The page; the rows go with the page (no case_id) (0228) |
| person_id | Who changed it |
| field | `relevance` or `needs_clearer_copy` |
| old_value / new_value | What it was, and what it became (`true` or `false` for the clearer-copy field); the old value is empty the first time |
| at | When it was changed |

### fact_flag_history
| Field | In plain words |
|---|---|
| fact_id / page_id | The fact that was flagged and the page it was on; the rows go with them (no case_id). Read only through the fact's case: a flag is one case's own work, so the other case on a shared bundle does not see it (0228) |
| flagged_for | Why it was flagged (`points` or `recheck`) |
| flagged_by / flagged_at | Who flagged it (empty for `recheck`) and when |
| removed_by / at | Who took the flag off (empty when the reading job did) and when. Written by the database when the flag row is deleted |

### transcript_files
| Field | In plain words |
|---|---|
| job_id | The export job that built the file; the row goes with the job (no case_id) (0229) |
| fmt | `docx` (Word) or `pdf` |
| sha256 | The fingerprint of the file as built. The download recomputes it and refuses a file that no longer matches, or one of a job made from 2026-11-12 on that has no fingerprint at all (409 `hash_mismatch`); it is also sent as `X-Content-SHA256`. Never changed or deleted by the application |
| at | When the file was built |

### page_notes
| Field | In plain words |
|---|---|
| page_id | The page; the note goes with the page (no case_id, like `page_turns`) (0214) |
| person_id | Whose bookmark and note this is; only they see it |
| bookmarked | Whether they bookmarked the page |
| note | Their private note on the page, up to 2,000 characters; sealed; not part of the records and never sent to AI |
| created_at | When they first bookmarked or noted the page |
| updated_at | When they last changed it |

### missing_items
| Field | In plain words |
|---|---|
| description | The document that seems to be missing (e.g. colonoscopy report), only in words from the page; sealed |
| citing_page_id | The page that mentions it |
| reference_key | Which mention on that page (r1, r2, ...); each mention is listed once |
| word_ids | The words on the page that mention it |
| reference_date | The date printed with the mention, if any |
| confidence | How sure the model was that no page holds it |
| status | Open, requested, received, not available |
| reason | Why it is not available (required for not available); sealed |
| received_page_id | The page added later that holds it (required for received) |
| updated_by | Who last changed it |
| version | Changes each time it is changed (If-Match) |

### record_gaps
| Field | In plain words |
|---|---|
| source_type | Which record source goes quiet |
| fact_kind | Which kind of entry stops (e.g. the list of consultations) |
| gap_start / gap_end | The quiet period: from the month after the last entry to the end of the source's last month |
| last_page_id | The page with the last entry before the gap |
| confirmed | Whether the expert agrees it's a real gap (empty until reviewed; reviewed gaps are not recalculated) |
| confirmed_by / confirmed_at | Who reviewed it and when |
| version | Changes each time it is changed (If-Match) |

### record_entries
| Field | In plain words |
|---|---|
| page_id | The page the entry is on |
| kind | What sort of entry it is (from the pack's list) |
| first_n / last_n | Where the entry starts and ends, as the number of its first and last word on the page |
| author_role / specialty | Who wrote it and which speciality, when the page says (from the pack's lists) |
| event_date | The date printed inside the entry, read by code in the pack's date order (empty when none). A known date of birth is never used. When several dates are printed, the one on the entry's first line is used, but never while a date with a two-digit year is printed in the entry; later the repair job may fill it from a two-digit year on the first line read in the century before the bundle's latest date, or, when the entry printed no date at all, from the line directly above. An entry that has a date is never changed by the repair |
| date_basis | Whether the date is plainly printed, read with a century, taken from the line above, or needs the expert to check it |
| extraction_version | Which version of the reading produced it |

### entry_focus_scores
| Field | In plain words |
|---|---|
| entry_id | The record entry that was sorted |
| focus_version_id | Which confirmed list of issues it was sorted against |
| band | The pile: match (a listed word is in it), possible (it reads close to the issue), always (a kind of entry always shown, or an entry dated within the pack's days either side of the index date the expert gave), unreadable (could not be read) or none |
| score | How strong the sign is, 0 to 1; only used to order entries inside a pile |
| matched | The ids of the listed words that were found (ids only, never text) |
| core | The expert must read this entry whatever the searches find |
| core_reason | Why: period (dated in the period the expert set), undated (no date), kind or source (the pack always shows that kind of entry or source). Empty when it is not in the core |

### entry_focus_raises
| Field | In plain words |
|---|---|
| entry_id | The record entry that was found |
| focus_version_id | Which confirmed list of issues the search used |
| route | Which search found it: words, codes, meaning, rules or ai_read |
| reason_key | A short key from a closed list saying why; empty for a word match, where the word is the reason |
| mention | How the mention reads: negated (it was absent), historical (it was in the past) or family (a relative); empty for a plain mention. It never lowers the entry |
| term_id | The id of the listed word it belongs to, for a word match |
| word_ids | The ids of the words on the page (ids only, never text) |
| model_id / prompt_version | The model that found it, and its instructions' version, when a model did |

### focus_ai_reads
| Field | In plain words |
|---|---|
| entry_id | The record entry the AI was asked about: one that no other search had found |
| focus_version_id | Which confirmed list of issues it was asked with |
| status | asking (a job is asking about it now, or died while it did), read (it was answered), not_read (there was no usable answer), not_eligible (it cannot be asked about) or stale (the page's words changed while it was asked). Only a read entry counts as covered |
| not_eligible_reason | Why it cannot be asked about: no words, or too long |
| page_id / text_version_id | The page, and the version of its words the question was asked about |
| grade | The strongest of the issue grades: clear (it bears on an issue), may (it could), cannot_assess (the AI could not tell for an issue) or none. The first two add a find to `entry_focus_raises`; "none" is kept as a record, never shown, and lowers nothing. Empty when not read |
| issue_results | One item for each confirmed issue: its id, grade, reason key and the ids of the words the answer rests on (ids only, never text). Empty when not read |
| assessed_word_ids | The ids of every word the entry was asked about with |
| reason_key | A short key from the pack's closed list saying why; empty for none and when not read |
| word_ids | The ids of the entry's own words the answer rests on (ids only, never text) |
| model_id / prompt_version | The model that answered, and its instructions' version |
| times_asked | How many sorts of the version asked the AI about the entry. Counted just before the AI is asked, so an answer that was lost or could not be used counts; taken off again only when the question cannot have reached the AI (it was not there, or the cost limit was reached). A busy service or a refusal counts. After two without a usable answer it is not asked again for that version |
| batch_id / job_id | Which batch and which job the answer came from, or is asking now. Only the run that wrote the batch may end its question |

### focus_job_marks
| Field | In plain words |
|---|---|
| job_id | The AI read job the times belong to |
| sorted_at | When the sort this job follows finished |
| first_ai_answer_at | When this job stored its first answer; empty if it stored none |
| screened_at | When this job ended with every entry it is for answered, out of tries or with no words; empty otherwise |
| core_graded_at | When every must-read entry already owed its page a read, written with `screened_at`; empty otherwise, and when there are none. The AI does not grade these |
| created_at | When the row was written |

### focus_batch_usage
| Field | In plain words |
|---|---|
| job_id / batch_id | Which job asked, and which batch |
| entries / issues / calls | How many entries were in the batch, how many issues they were asked about, and how many answers the model gave |
| input_tokens / output_tokens / thinking_tokens | What the model counted; empty when there was no answer, and thinking is always empty because no model client reports it |
| estimated_input_tokens | A rough count (a quarter of the characters) of each request that was answered, to compare with the model's own count; empty when there was no answer |
| limiter_wait_ms / rate_limited / wall_ms | Time waiting for a request slot or for room in the token quota, how often a send failed because the service was busy or could not be reached, and the time the whole batch took |
| at | When the row was written |
### stage_timings
| job_id / stage / attempt | Which job, which stage of it (split, ocr, sort, duplicates, missing, embed, lane1, lane2, lane3 or sweep) and which try. One row for every run: a stage resumed after a pause has two rows with the same try |
| pages | How many pages the stage worked on |
| ms / slowest_page_ms | How long the stage took, and how long its slowest page took (empty when pages are not timed one by one) |
| model_calls / input_tokens / output_tokens | How many calls the AI made for the stage and how many tokens they used. Numbers only |
| outcome | ok, paused, cancelled or failed |
| started_at / finished_at | When the stage began and ended |
| first_page_ms / last_page_ms | The one pass only (`split` stage, flag on): milliseconds from the start of the stage to the first and the last page stored. Empty otherwise |
Time from upload complete to the end of each stage, for one run (`:job_id` is the bundle job, queued at upload complete; its page-batch children are found through `pipeline_batches`):
```sql
select t.stage, max(t.finished_at) - j.created_at as since_upload_complete
from app.jobs j
join app.stage_timings t on t.case_id = j.case_id
  and (t.job_id = j.id or t.job_id in (select b.child_job_id from app.pipeline_batches b where b.run_job_id = j.id))
where j.id = :job_id
group by t.stage, j.created_at
order by max(t.finished_at);
```

### focus_route_runs
| Field | In plain words |
|---|---|
| focus_version_id | Which confirmed list of issues was searched for |
| route | Which search |
| status | ran (it looked at every entry that counts), partial (some could not be looked at), failed (none could) or off (not switched on, or nothing to look for) |
| considered / raised / not_covered | How many entries it looked at, how many of those it raised, and how many it could not look at. None of the three counts an entry on a page set aside |
| missed_entry_ids | Which entries it could not look at (ids only), on pages set aside too, so that it says so again when the page is back. An entry whose words moved is added at once. Empty when not recorded (before 0158, and the AI read) |
| pack_versions / rule_set | Which packs and which set of rules it ran under |
| started_at / finished_at | When it ran |

### page_pictures_served
The receipt: written before a full-size page picture is sent, so a read can only name a picture the person was sent.

| Field | In plain words |
|---|---|
| page_id / person_id / source_version_id | Which page, who it was sent to, and which picture of it (thumbnails do not count). One row for each |
| case_id | The case that holds the page's versions (cases can share a bundle) |
| first_served_at / created_at | When it was first sent, with focused review on or off. Needed before a page is marked read; the report's "What I reviewed" counts these as the pages opened |

### focus_spot_checks
| Field | In plain words |
|---|---|
| focus_version_id | Which confirmed list of issues the check was made for |
| seed | The number that chose the entries, kept so the same ones show again |
| sample_size | How many entries the check was meant to cover when it was made (a hundred since decision 0048). Empty means it was made under the old rule of five. Never changed |
| entry_ids | The entries drawn from the "not matched" group (ids only). It changes only to repair the draw: an entry still to answer that can be read is never dropped, and an entry added is one of this case's, not sorted into another group (the database refuses anything else) |
| answers | For each drawn entry, whether the named expert said it matters or does not matter; never changed once given |
| words | The expert's own words added during the check, kept until it is finished. At most 100; a word is never taken away |
| words_applied_at | When those words were added to the issues, all together (empty until then); no word can be added to the check after that |
| created_by | Who asked for the draw |
| answered_at | When the last drawn entry was answered (empty until then, or at once when nothing was left to draw; emptied again if the draw grows back and has entries to answer) |

### instructing_party_requests
| Field | In plain words |
|---|---|
| items | What's being asked for |
| body_text | The email wording |
| sent_via / sent_at / message_id | How and when it was sent |
| follow_up_on | When to chase |
| quarantined_page_ids | Pages of someone else this request tells the instructing party about (their image and text are then deleted) |

### case_processing
| Field | In plain words |
|---|---|
| cancel_requested_at / cancel_requested_by | Who asked to stop reading the bundle, and when (it stops at the next page) |
| reprocess_opted_at / reprocess_opted_by | Who chose to have the pages read again with a newer model, and when (verified facts never change) |
| request_draft | The email to the instructing party you opened and haven't yet said you sent, as you had it (encrypted); cleared when you say it was sent |
| ready_told_at | When you were last told the bundle is ready, so the same pages are only announced once |
| reopened_with_bundle | Another case on the same bundle read or extracted shared pages again and took this case out of `ready`; that job puts it back and clears this. Holds nothing about the other case (added by 0174) |

### processing_revisions
| Field | In plain words |
|---|---|
| number | 1, 2, 3… for each case, one more each time the computer changes a page, its facts or its unresolved parts |
| hash | A fingerprint of the page states, fact versions and unresolved parts at that moment (for audit only) |
| created_at | When |

### page_stage_results
What the model readers did with each reading of a page. When a page's words are read again, or the expert asks for it to be extracted again, the page counts one reading more and is read afresh: the earlier rows are kept, and no longer count.

| Field | In plain words |
|---|---|
| page_id | The page |
| stage / stage_version | Which step of reading ran, and which version of it |
| reading | Which reading of the page the row belongs to; only the page's current one counts |
| answer_ids | Which model answers it came from (ids only) |
| failed / lane_reached | On the page's own row: whether no reader gave a usable answer, and the last one asked (0 for an empty page that went to none) |
| lane / action / reasons / reason_groups | On a reader's row: which reader, whether its answer stood, and the codes for why not (a closed list, never words) |
| facts / added / regions_raised / regions_open / sweep_recovered | Counts after that reader: facts held, facts it added, parts of the page looked at again, still open, and facts the second look found |
| sweep_answer_ids / flagged_word_ids | Which answers came from the second look, and the ids of the words it flagged |

### page_regions
| Field | In plain words |
|---|---|
| page_id | The page |
| word_ids | The words on the page that may hold something no fact covers (ids only) |
| reason | A short code for why it is left for you to check |
| created_at / superseded_at | When it was found, and when a later reading settled it |

### fact_possible_duplicates
| Field | In plain words |
|---|---|
| fact_id / other_fact_id | Two facts that may be the same record |
| resolved_at | When you said whether they are |

### late_fact_acknowledgements
| Field | In plain words |
|---|---|
| case_id / page_id / person_id / at | Who said they had checked new information, on which page, and when |
| revision | The case's processing revision at that moment |
| fact_ids / fact_versions | The facts they were shown, and which system version of each |
| result_hash | A fingerprint of the page's facts at that moment |

### fact_resolutions
| Field | In plain words |
|---|---|
| fact_id / result_version | The fact, as it stood when they settled it |
| item / field | What was open: something missing, two readings of one part, or a possible duplicate; which part |
| choice | What they chose (a short code) |
| word_ids | The words they chose (ids only, never the words) |

### region_dispositions
| Field | In plain words |
|---|---|
| region_id | The part of the page to check yourself |
| disposition | What they found there (a short code); a change of mind is a new row |

### own_eyes_checks
| Field | In plain words |
|---|---|
| image_sha256 | A fingerprint of the page picture they looked at, worked out by the server |
| region_id | The part looked at; empty means the whole page |
| outcome | Legible, partly legible, illegible, or nothing relevant |
| fact_ids / region_ids | The facts or parts it refers to |
| limitation_sealed | Any limitation in their own words (encrypted) |

### pages and facts (added by 0169 and 0170)
| Field | In plain words |
|---|---|
| facts.result_version | How many times the system (never the expert) has changed what a fact says or what is open on it. An acknowledgement or an answer counts only for the version it was given against (added by 0244) |
| pages.state | How far the computer has got with the page: cut, words found, facts found, checked over, or could not be processed |
| pages.reading | How many times the page has been read afresh, counting from 1 (added by 0171) |
| pages.state_reason / state_changed_at | Why it could not be processed (a code, seen by support), and when the state last changed |
| pages.extract_job / extract_claimed_at | Which job is reading facts from the page now, and since when, so two jobs never send the same page to a model. Renewed while the job works; a claim older than 15 minutes lapses (ids and times only; added by 0174) |
| cases.processing_state | How far the computer has got with the whole bundle (not the case's status) |
| facts.opening_anchor | The entry a fact was read under, when it is the first on its page (a word id), so a link over a page break can be worked out again |
| facts.occurrence_id / entry_anchor | Which line or row, and which entry, a fact came from (ids only) |
| facts.field_word_ids / alternate_word_ids / conflict_word_ids | For each part of a fact, the words that show it, other words that show the same, and words that show something different (ids only) |
| facts.answer_ids | Which model answers the fact came from |
| facts.needs_resolution | What you must settle before the fact can be checked or cited: something missing, two readings that differ, a possible copy, or added after you read the page |

### pipeline_job_retries
| Field | In plain words |
|---|---|
| job_id | The failed processing job a person has put back with "Try again" |
| retries | How many times, in the job's whole life (at most 5; after that only Avodeck support can put it back) |

## Understand

### fact_question_links
| Field | In plain words |
|---|---|
| fact_id / question_id | Which fact relates to which question (the question is cleared, and the link turns stale, if the question is removed) |
| status / reason | Suggested, confirmed, rejected or stale, and the short reason |

### check_config
| Field | In plain words |
|---|---|
| check_key | Which "Things to look at" check |
| enabled | On or off (a check the pack starts off stays off until switched on) |
| window_days | The expert's own number of days for the check, if they changed it |
| label | The name the expert gave a check they added themselves |
| custom | For a check the expert added: which entry it starts from, what should follow, and within how many days |

### findings
| Field | In plain words |
|---|---|
| check_key | Which check found it |
| evidence_fact_ids[] | The facts behind it |
| decision / reason | The expert's decision (relevant, not relevant, explained elsewhere) and why |
| status | Open, or gone when a later run no longer finds it (never deleted; a decided gone finding stays listed). One finding per check and set of evidence facts |
| gentle | Whether the screen uses the softer wording |
| title / icon | Not stored: the check's title and icon word are read from the packs when the finding is shown |

### check_runs
| Field | In plain words |
|---|---|
| pack_version | Which version of the packs the checks came from |
| checks | Which checks ran |
| acted_on | For each check that asks the software to label which entries count as the follow-up, how many entries it labelled that way (numbers only, no words), so a label that hides a finding stays visible |

### case_guideline_versions
| Field | In plain words |
|---|---|
| code / version_label | Which guideline and which version the case was shown |
| table_reviewed_at | When that entry of the guidance table was last reviewed |
| entry_hash | A fingerprint of the guidance entry as the case was shown it; a different fingerprint now shows a notice until checks are run again |

### availability_overrides
| Field | In plain words |
|---|---|
| available_at / unknown | The expert's corrected date, or "not known" |
| reason | Why they changed it |

### consultation_notes
| Field | In plain words |
|---|---|
| fact_id / text | Which consultation, and the note |
| person_id | Who wrote it: each person keeps their own note, and only they see it |

### guideline_versions
Not a database table: these fields are the rows of the overlay pack's `guidelines.yaml`, read with `pack.guidelines()` (ADR 0016).

| Field | In plain words |
|---|---|
| jurisdiction / specialty / source | Which country, field and guidance body |
| guideline_code / title | The guideline's reference and name |
| version_label | Which version |
| in_force_from / in_force_to | The dates it applied |
| url / licence | Where to read it and the terms of use |
| table_version | Which edition of our table this row belongs to |
| reviewed_at | When we last checked it |

### comments
| Field | In plain words |
|---|---|
| author_id | Who wrote it |
| target_type / target_id | What it's about (a page, fact or paragraph) |
| text / resolved_at | The comment, and when it was dealt with |

## Write

### points
| Field | In plain words |
|---|---|
| question_id / fact_id | Which fact, for which question |
| side | Supports the claim, supports the clinician, or neutral (wording from the pack) |
| status / reason | Accepted or not, and why |

### range_notes
| Field | In plain words |
|---|---|
| question_id / text | The expert's note on what other reasonable clinicians might have done |
| created_at | The day the note was first written; screen 14 shows it as "Dictated 14 Oct" |

### relevant_facts
| Field | In plain words |
|---|---|
| question_id / fact_id | Which checked fact, for which question's draft |
| why_relevant | A short label for what the fact may bear on (never wording for the draft) |
| status | Still suggested, or dismissed by the expert |
| fact_version | The fact as it was when suggested |
| job_id / model_task / prompt_version | Which run suggested it |
| decided_by / decided_at | Who dismissed it and when |
| version | A stamp that stops two windows overwriting each other |

### witness_claims
| Field | In plain words |
|---|---|
| document_id | Which witness statement |
| text_verbatim / word_ids[] | The exact statement and where it is |
| verdict / fact_ids[] | Whether the records support or contradict it, and which facts |
| claim_index | The claim's place in the list the model returned |
| status | Whether the expert has confirmed it, given their own verdict, or dismissed it |
| expert_verdict | The expert's own verdict, when they disagree with the label |
| fact_versions | The facts as they were when compared |
| job_id / model_task / prompt_version | Which run found it |
| decided_by / decided_at | Who decided it and when |
| version | A stamp that stops two windows overwriting each other |

### witness_comparisons
| Field | In plain words |
|---|---|
| document_id | Which witness statement the expert asked to compare |
| job_id | The background job doing the comparison |
| requested_by | Who asked |
| status | Waiting, waiting for the expert to read the statement's page, done, or refused (the answer could not be checked) |
| claims | How many claims were kept |
| created_at / finished_at | When asked and when finished |

### opinions
| Field | In plain words |
|---|---|
| question_id | Which question this answers |
| body | The expert's own words |
| citation_refs | The page references inside the text |
| clip_refs | The clips (pictures cut from a page) placed between the paragraphs, in the order they appear; empty when none |
| view | The expert's overall answer (e.g. within or below the standard), from the pack |
| provisional | Marked as not final |
| test_text | The legal test as the expert phrased it |
| has_words | Whether any words are written, so Today can count answered questions without opening the text; older opinions were filled in from the stored length of the text (migration 0515) |
| updated_at / etag | When last saved; a stamp that stops two windows overwriting each other |

### opinion_versions
| Field | In plain words |
|---|---|
| version_no / body / citation_refs / clip_refs / test_text | Each saved version of the text, its references, the clips placed in it and the test in the expert's words |
| created_at / saved_by | When and by whom it was saved |

### lint_issues
| Field | In plain words |
|---|---|
| sentence_index / type / words | Which sentence, what kind of warning, which words |
| (shown, not stored) sentence_start / sentence_end | Where that sentence sits in the saved text, worked out when the warning is sent, so screen 15 can mark it |
| dismissed_reason | Why the expert chose to ignore it |

### opinion_lint_checks
| Field | In plain words |
|---|---|
| opinion_id / opinion_version | Which opinion, and which saved version of its text the model check was made on |
| model_answered | Whether the model answered (false: the check could not be made and shows as not run, never as passed) |
| case_id | The case the opinion belongs to |
| checked_at / created_at | When the check was last made; when the row was first made |

## Report

### report_versions
| Field | In plain words |
|---|---|
| version_no / type / display_name | Its number; draft, served, supplementary or answers; and the name shown (e.g. "Report 1") |
| status | Draft, signed and frozen (locked), served, or withdrawn |
| docx_path / pdf_path | Where the Word and PDF files are |
| sha256 | Fingerprint proving it hasn't changed |
| locked_at | When it was signed and frozen; after this nothing in the row can change except serving or withdrawing it |
| withdrawn_at / withdrawn_reason | If the expert later withdrew it, when and why (it's never deleted) |
| prev_version_id | The version it follows on from |
| (shown on a signed supplementary report) | Who signed it is the case's named expert and the day is `locked_at` in the court's time zone; neither is stored separately |

### report_snapshots
| Field | In plain words |
|---|---|
| kind | What was frozen (CV, declaration, signature, template, pack versions…). `screening_appendix`: the appendix's lines about the AI screening, with unopened `may` pages by issue, shown once served |
| content_ref / sha256 | The frozen copy and its fingerprint |
| (supplementary report, written-question answers) | Signing also freezes the declarations, the expert, and the pack and guideline versions it was signed with (PV-19a); its Word file's snapshot is its only file |

### report_paragraphs
| Field | In plain words |
|---|---|
| para_no / section / text | Each paragraph's number, section and words |
| content_control_id | Where it sits in the Word file |
| question_id | Which question it answers |

### citations
| Field | In plain words |
|---|---|
| fact_id / fact_version | Which fact, and which version of it |
| value_snapshot / quote_verbatim | The fact's value and the exact quote at the time of citing |
| page_id | The page referred to |

### report_servings
| Field | In plain words |
|---|---|
| recipient_party_id | Who it was sent to |
| served_on / sent_via | When and how |
| correction_of / reason | If this row corrects a mistaken serving record, which one and why (rows are never edited) |

### final_check_runs
| Field | In plain words |
|---|---|
| results / passed / at | Each check's result, whether all passed, and when. A result may carry how much it looked at (a number, an optional total and a unit word such as fact, quote, page, question or guideline) and, for a pack check, the pack's one-line explanation |
| rules_sha | A marker (no words) of the required contents and page limits the check used. A check with an older marker, or none, is out of date until it is run again. A signed report is never compared |
| processing_revision / manifest_hash | With `PIPELINE_PROGRESSIVE_READY` on: the case's processing revision and the fingerprint of the page manifest the check ran on. Empty otherwise |

### report_page_manifests
| Field | In plain words |
|---|---|
| report_version_id / case_id | The signed version and its case |
| revision_number / manifest_hash | The processing revision at signing and the fingerprint of the rows |
| manifest_rows | One entry for each page: its number and state, who has read it, how many facts and open items, region decisions, checks by eye, and whether the report relies on it, leaves it out or carries it as a limitation. No page text |

### spot_checks
| Field | In plain words |
|---|---|
| reviewer_email | The colleague asked to check |
| fact_ids[] | The sample of facts sent |
| token_hash / expires_at | The scrambled link code and when it stops working |
| code_hash / code_sent_at | The scrambled emailed code and when it was sent |
| code_attempts / verified_at | Wrong codes so far (five lock the link) and when the code was first right |
| responses / responded_at | The colleague's answers (agrees or not, a short reason label) and when |

### spot_check_address_tries
| Field | In plain words |
|---|---|
| address_hash | A scrambled copy of the internet address that opened or answered a spot-check link |
| tries / window_started_at | How many tries from that address in the current 15 minutes (over 20 are refused) |

### report_settings
| Field | In plain words |
|---|---|
| citation_style | Page references or paragraph references |
| acknowledged_declaration_version | The pack declaration version the expert has read |
| build_for_job | The final check run that must first build the report again if it would now print something else ("Check my report") |

### report_section_texts
| Field | In plain words |
|---|---|
| section | Which report section (a pack key) |
| body | What the expert wrote, sealed |
| citation_refs | The facts it cites |
| clip_refs | The clips placed in it, in the order they print, each with an optional caption (decision 0040) |
| version | Goes up on each save (for If-Match) |
| id | What each kept earlier body points to |

### report_section_versions
| Field | In plain words |
|---|---|
| section_text_id / version_no | Which section, and which save of it |
| body / citation_refs / clip_refs | What the expert had written at that save (sealed), the facts it cited and the clips it placed |
| recorded_by / created_at | Who saved it and when. Never changed or deleted |

### report_builds
| Field | In plain words |
|---|---|
| citation_style / template_id / template_fallback | How the draft was laid out, and whether the standard layout replaced an unusable template |
| page_count / pack_versions | Length of the PDF and the pack versions used |
| front_matter_sha | A fingerprint (no words) of the title page, conflicts statement, added declaration lines and questions as printed, so a draft whose details have since changed cannot be signed |
| writing_sha | A fingerprint (no words) of the opinions and report sections the draft was built from, so a draft whose words have since changed cannot be signed |
| builder_version | A marker (no words) of Avodeck's wording and layout when the draft was built. A draft with an older marker, or none, is out of date until it is built again. A signed report is never compared |
| printed_sha | A fingerprint (no words) of everything the draft printed: words, citations, pictures, headings, citation style and template. "Check my report" makes a new draft only when this would be different now; a draft with none is built again |
| clips | The pictures the draft printed (number, clip, picture fingerprint, page, place) and any picture that could not be printed or any marker left in while pictures were off (with its reason). No captions and no words |

## Money

### time_entries
| Field | In plain words |
|---|---|
| person_id / stage | Who worked, on which part |
| started_at / ended_at / seconds | When and how long |
| adjusted_by_expert | Whether the expert corrected it |

### time_estimates
| Field | In plain words |
|---|---|
| stage | Which part of the work (a workflow step from the pack), or `whole_case` for one figure covering the whole case |
| hours / fee | The hours the expert expects, and a fixed fee if one was agreed |
| created_by / created_at | Who gave the estimate and when; a change is a new row and the newest counts |

### invoices
| Field | In plain words |
|---|---|
| billing_profile_id | Who the invoice is from |
| number | Invoice number (never skips or repeats) |
| lines / total / currency / tax | What was charged, the total, currency and tax |
| tax_rate / issuer | The tax rate and who it is from (name, address, tax number, bank details) as they were when it was drafted |
| statements | The lines the pack requires on every invoice (for example that fees do not depend on the outcome), as they were when it was drafted |
| estimate_amount | The time estimate in money when it was drafted, shown against the invoice's total; empty without an estimate |
| status | Draft, sent, part paid, paid, written off |
| paid_amount | How much has been paid: the sum of its payments |
| pdf_path / sent_at | The invoice file and when it was sent |

### invoice_payments
| Field | In plain words |
|---|---|
| invoice_id / amount | Which invoice was paid and how much (more than nothing, never more than is owed) |
| recorded_by / recorded_at | Who recorded the payment and when |

### credit_notes
| Field | In plain words |
|---|---|
| invoice_id / number / amount / reason | Which invoice it corrects, its own number, how much and why |

## Court

### court_directions
| Field | In plain words |
|---|---|
| made_on / reference / text | When the court made the order, its reference, and what it says |
| created_deadline_ids[] | The deadlines it set or changed |

### deadlines
| Field | In plain words |
|---|---|
| kind / rule_ref | What's due and which rule sets it (from the pack) |
| due_on | The date it's due (in the court's own time zone) |
| calendar | Counted in calendar days or working days |
| source | From the pack's default, a court order, or entered by hand |
| pack_version / done_at | Which pack version worked it out; when it was done |
| days_left (shown, not stored) | Whole days from today to due_on, counted in the deadline's own time zone; below zero when late |
| cancelled_at | When it was cancelled because the case was withdrawn (never cleared; no reminder goes out; the deadline can no longer change) |

### deadline_changes
| Field | In plain words |
|---|---|
| old_due_on / new_due_on / reason / source_id | How the date moved, why, and the order or note behind it |

### hearings
| Field | In plain words |
|---|---|
| type | Trial, case management hearing, inquest… (from the pack) |
| starts_on / ends_on / venue | When and where (can be several days) |
| status | Scheduled, adjourned, vacated, heard |
| replaced_by_hearing_id | The new date if it was adjourned |

### written_question_rounds
| Field | In plain words |
|---|---|
| from_party_id / received_on | Which side sent the questions, and when |
| deadline_id | When the answers are due |
| none_found_at | Set when the worker read the document and found no questions, so it is not asked again; the round is still shown as not read, and the expert asking to read it again clears it |

### written_questions
| Field | In plain words |
|---|---|
| round_id / number / text_verbatim / word_ids[] | Which batch, its number, the exact words and where they are |
| classification | E.g. asks for clarification or goes beyond the report (from the pack) |
| paragraph_ids[] | Which report paragraphs it relates to |
| page_nos (not stored) | The bundle pages those paragraphs cite, worked out on request; shown as page chips beside the question |
| answer_text / status | The expert's answer and whether it's done |

### opposing_reports
| Field | In plain words |
|---|---|
| document_id / received_on | The other expert's report (an uploaded document) and when it arrived |
| expert_name / expert_role | Who wrote it and in what role, as the expert typed them when adding it (both optional). The page count comes from the document. |
| job_id / checked_at / claims_found | The check that read it, when it finished and how many statements it found |
| claims_expected | How many sentences naming a page our own code counted in their report (page numbers such as "Page 3 of 20" are not counted); if the check found fewer, the gap is shown as needing the expert's attention until the expert has confirmed every claim that was found |
| positions | Each question's answer in their report beside ours, for the expert to compare (no new wording) |

### opposing_claims
| Field | In plain words |
|---|---|
| text_verbatim / word_ids[] | The other expert's statement and where it is in their report |
| cited_page_ref / cited_value | The page and value they quote |
| status | Matches, wrong page, wrong value, not on page, contradicted; shown as "read this page first" (with our words hidden) until the viewer has read our page |
| checked_by | Who settled it: the code, the larger model, or our expert (when the check left it unchecked and the expert gave their own verdict) |
| evidence_word_ids[] / expert_confirmed | The words on our page that show it, and whether our expert agrees |

### report_changes
| Field | In plain words |
|---|---|
| kind | Correction or change of opinion |
| paragraph_id / old_text / new_text / reason | What changed and why |
| dependent_paragraph_ids[] | Other paragraphs that may need changing too |
| supplementary_version_id | The supplementary report it went into |

### expert_meetings
| Field | In plain words |
|---|---|
| type | Joint statement, joint report, conclave… (from the pack) |
| discussion_on / sign_by / send_by | When the experts meet and the deadlines to sign and send |
| sign_rule_phrase / send_rule_phrase (API only) | How the pack words each deadline on the screen (e.g. "7 days after the discussion"); not stored, read from the pack's deadline rule |
| served_text (API only, on an agenda item) | The served report's own words for the item's paragraph(s), quoted beside a changed position; never altered |
| status | Draft, out for signature, signed, signed outside Avodeck |
| signed_document_id / signed_hash | The signed document and its fingerprint |

### expert_meeting_participants
| Field | In plain words |
|---|---|
| name / discipline / side | Each expert in the meeting, their field, and which side instructed them |
| person_id | Their Avodeck account, if they have one |

### agenda_versions
| Field | In plain words |
|---|---|
| version_no / document_id / received_on | Each version of the agenda, the file, and when it arrived |
| unread_numbers[] | The item numbers printed in the agenda that were not copied (numbers only, never words); the agenda is then shown as "please check it yourself" |

### agenda_items
| Field | In plain words |
|---|---|
| number / text_verbatim | The agenda question |
| own_position / other_positions | Our expert's answer and the others' answers |
| agreed / reason | Whether they agree, and why not |
| served_paragraph_ids[] / deviation_status | Links to the served report, and whether the position has changed from it |

### court_bundles
| Field | In plain words |
|---|---|
| version / section_prefix | Which issue of the court bundle, and its section letter (e.g. "C") |
| superseded_by_id | The newer issue that replaced it |
| pages / received_on | Page count and when it arrived |

### concordance
| Field | In plain words |
|---|---|
| page_id / trial_page_no | Our page and its number in the court bundle |
| score / method / confirmed | How sure the match is, how it was found, and whether the expert confirmed it |

A trial page number belongs to one page of the bundle: no two pages of one court bundle share one.

### concordance_history
| Field | In plain words |
|---|---|
| concordance_id / page_id / page_no | The row that was changed, and our page |
| previous_trial_page_no / previous_method / previous_score / previous_confirmed | What the row held before the expert changed it: the number, how it was found, how sure the match was, and whether it was confirmed |
| new_trial_page_no | The number the expert gave it (empty: "not in the bundle") |
| changed_by / created_at | Who changed it and when. Rows are only ever added |

### trial_pack_settings
| Field | In plain words |
|---|---|
| sections / include_guidance | Which parts go in the trial pack, and whether the pack's guidance pages are added |
| hearing_id | Which hearing the pack is for |
| requested_job_id | The build that is running now, if any |
| version | Changes each time the choice is saved, so two edits cannot overwrite each other |

### trial_packs
| Field | In plain words |
|---|---|
| hearing_id | Which hearing it's for |
| sections / pdf_path / sha256 / built_at | What's in it, the file, fingerprint and build date |
| stale / stale_reason / stale_at | New material has arrived since it was built, why (a short key such as `hearing_adjourned`), and when it was marked |
| built_hearing_version / built_last_page_no / built_served_version_id | What it was built from: the hearing's version, the last numbered page and the newest served version; it reads as stale when any of them has moved on |

### offline_packages
| Field | In plain words |
|---|---|
| hearing_id / device_label | Which hearing and which device |
| format_version | The package format, so older apps can refuse newer ones |
| built_at / expires_at / revoked_at | When made, when it stops opening, and if it was cancelled |
| stale / stale_reason / stale_at | New material has arrived since it was made, why (a short key), and when it was marked; a stale copy never becomes current again |
| court_bundle_id / built_hearing_version / built_last_page_no / built_served_version_id | What it was made from: the court bundle whose page numbers it carries, the hearing's version, the last numbered page and the newest served version |
| case_label / source_types / each fact's source_type (inside the sealed copy only) | The case's label for the witness-box bar, the pack's record sources (name and colour) and which source each fact came from, so results are coloured by source; never stored or sent in plain |

### readiness_replies
| Field | In plain words |
|---|---|
| question_no | Which question the reply answers |
| reply / replied_at / replied_by | The expert's own reply (sealed), when it was written and by whom; printed on the question's sheet in the pack |

### trial_notes
| Field | In plain words |
|---|---|
| text / text_sha256 | A sentence of a pasted note found in nothing served (sealed), and its fingerprint so a re-check finds the same row |
| choice / decided_at / decided_by | Tell the instructing party or leave it out of the pack, when, and by whom |

Also: `court_bundles.missing_told_at` (when the expert told the instructing party about missing pages) and `trial_packs.section_pages` (the pages each section took when built).

## Close

### legal_holds
| Field | In plain words |
|---|---|
| reason / set_by | Why deletion is paused (e.g. appeal) and who paused it |
| until / released_at / released_by | Until when, when it was lifted and by whom (expired holds are lifted by the daily run). Lifted once, at the moment and in the name of the person lifting it; never put back |

### deletion_certificates
| Field | In plain words |
|---|---|
| deleted_at / counts / hashes | When the case was deleted, how many items, and their fingerprints |
| log_chain_heads | The final fingerprints of the reading and checking logs, proving they existed |
| backup_expiry_on | The date the last backup copy disappears |
| sent_to | Who received it, as role codes (never addresses); each is recorded as its email goes, so a retried deletion never sends twice. Nothing changes once `deleted_at` is set |
| created_at | When the deletion started; `deleted_at` stays empty until it finishes |

### deletion_ledger
| Field | In plain words |
|---|---|
| case_id / deleted_at | A deleted case, replayed after any backup restore so it stays deleted |
| created_at | When the line was written |

## System

### case_keys
| Field | In plain words |
|---|---|
| wrapped_key | The case's encryption key, locked by the key service |
| key_ref | Which master key locks it (a reference, never the key) |
| created_at | When the key was made (first time anything in the case was encrypted) |
| destroyed_at | When it was destroyed at deletion (after this nothing in the case can be read) |

### jobs
| Field | In plain words |
|---|---|
| kind / status / priority | What the background work is, its state, and how urgent |
| attempts | How many times it has been tried (a resume after a pause, a restart or a stalled worker is not counted) |
| requeued_stall | Set when the worker's sweep put the job back after its worker stalled; the next run starts without counting an attempt, then clears it |
| stall_requeues | How many times the worker's sweep has put the job back after its worker stalled; past `JOB_MAX_STALL_REQUEUES` (default 5) the next stall fails the job (`stalled_too_often`) instead |
| step / pct / eta_seconds | Which step it is on (a short code), progress and time left |
| step_done / step_total | Whole numbers for the current step ("page 40 of 900"); empty until the job reports them, and start again when the step changes |
| code_version / error_code | Which version of Avodeck ran it; what went wrong if it failed (including `stalled_too_often`, a job whose worker stalled more often than allowed), or `case_on_hold` while it waits for its case to resume (a short code, never text) |
| requested_by | The person who asked for it; empty for work started by another job or the daily run. Set by the system |
| last_granted_at | When this job was last let through the Bedrock request limit; used to pick fairly among jobs waiting for a turn |

### job_kind_actions
| Field | In plain words |
|---|---|
| kind / action | A kind of background job and the case action a person needs to start it |
| interactive | Whether the kind is something a person waits for (on screen) or bulk work; it decides the queue and priority the job gets, so a caller cannot choose a faster lane |
| max_active | How many queued or running jobs of this kind one case may have at once; empty means the standard 5 |

### job_lock_scopes
| Field | In plain words |
|---|---|
| kind / scope | A kind of background job that waits only behind jobs of the same scope on its case, not behind all the case's jobs |
| created_at | When the row was added |

### job_steps
| Field | In plain words |
|---|---|
| job_id / case_id | Which job, on which case |
| step | A step that finished (a short code), so a retry skips it |
| created_at | When it finished |

### deferred_work
| Field | In plain words |
|---|---|
| kind / name | An email (named by its template) or a call a feature registered (named by the feature) |
| sealed | The contents (for an email: the address, any one-time code or link), scrambled under the cell key and tied to this row; gone as soon as the row ends |
| requested_by | The person whose request made it |
| status | Waiting, done, failed after 8 tries, or expired (not worth sending any more) |
| attempts / run_after / last_error | How many tries, when the next one is due, and the kind of error (its type only, never its message) |
| expires_at | When it stops being worth sending (a one-time code: its own lifetime; never more than 7 days) |
| created_at / finished_at | When it was written and when it ended; an ended row is deleted a week later |

### ai_request_slots
| Field | In plain words |
|---|---|
| job_id / case_id | Which job is waiting for a turn to call Claude, and its case |
| requested_at | When the job asked for a turn |
| granted_at | When it was let through; empty while it still waits. The limit on requests per minute of the provider it is for decides when |
| in_flight | Whether the call the turn was granted for is still running (migration 0056): set when it is let through, cleared when the call answers or fails. A call that never reported back stops counting after ten minutes |
| provider | Which model service the turn is for: `bedrock` (the default) or `anthropic` (the temporary direct API, dummy data only, ADR 0036), `azure_ocr`, or `lane1` to `lane3` (a Bedrock model lane, decision 0049). Each provider has its own pool and its own limit, counted over every case on the account, not one case |
| polled_at | Model lanes only: when a waiting call last asked. One that stops asking no longer holds up the queue |
| input_tokens / max_tokens | Model lanes only: the tokens reserved when the call was let through (the estimate of what it sends, and the most it may answer with) |
| spent_input / spent_output | Model lanes only: what the call was charged when it ended (output weighted as the provider counts it); nothing after a failed call, the reservation after one that timed out |
| settled_at | Model lanes only: when the call was charged; the charge counts for a minute, and for a day against a daily limit |

### job_support_actions
| Field | In plain words |
|---|---|
| job_id | Which job Avodeck support acted on |
| action | `resume` (a paused job put back on the queue) or `requeue` (a failed job started again) |
| reason_code | Why, from a fixed list: `service_restored`, `fault_fixed`, `expert_asked` |
| from_status / error_code / attempts | What the job was just before: its status, its error code and how many attempts it had made (a requeue sets the job's attempts back to 0, so they are kept here) |
| person_id | The support staff member who did it |
| created_at | When |

### scheduled_runs
| Field | In plain words |
|---|---|
| name / run_date | Which daily job, for which date; each date runs once |
| started_at | When that date's run started |

### uploads
| Field | In plain words |
|---|---|
| case_id / person_id | Which case the file is for and who is sending it |
| kind / filename / size / sha256 | What the file is (a kind from the case's packs), its name, size and checksum |
| chunk_size / chunk_count / received | The 8 MB parts it is sent in, how many, and which have arrived |
| chunk_sha256 | The fingerprint the server worked out for each part it received, by part number; a part sent again replaces its entry; the database refuses any change once the upload is no longer open |
| status | `open`, `finalizing` (the file is being checked in the background), `complete`, `cancelled`, `expired` or `failed` (the stored file did not match its fingerprint or a part was unreadable; closed for good) |
| finalize_job_id / finalizing_at / failure | The background job checking the file, when checking began, and why a failed upload failed (`sha256_mismatch`, `size_mismatch` or `chunk_unreadable`) |
| document_id | The document it became when complete |
| append | Whether these are later records added to a case that already has its bundle (their pages are numbered after the last page) |
| expires_at / completed_at | When an unfinished upload is given up (7 days) and when it finished |

### notifications
| Field | In plain words |
|---|---|
| person_id / organisation_id / case_id | Who it's for, about which organisation and case |
| kind | What happened (e.g. bundle ready), as a short code the app turns into words |
| in_app | Whether it shows in the app (false when the person only wants email) |
| read_at / emailed_at | When seen and when emailed |
| held_at | Set while the message waits because its case is on hold; it is not shown or emailed until the case resumes |

### feature_flags
| Field | In plain words |
|---|---|
| key / scope / scope_id / enabled | Which feature, switched on for whom (everyone, a region, an organisation or a person) |

### audit_log
| Field | In plain words |
|---|---|
| person_id / organisation_id | Who did it and on behalf of which organisation |
| action / target | What they did and to what |
| at | When it was written, always by the database's own clock (a writer cannot choose it) |
| prev_hash / hash | Links each entry to the last so tampering shows; a worker check re-verifies them in turn and raises an alert on a break |

### chain_checks
| Field | In plain words |
|---|---|
| name | Which chain is being checked: the audit log, or the per-case reading and checking logs |
| last_seq / last_hash / last_case | How far the check has got, so each round carries on from there and starts again at the end |
| breaks / last_break_at | How many broken links it has named and when it last did; ids and counts only, never any content |

### case_purge_marks
| Field | In plain words |
|---|---|
| purged_case | The case whose purge is running; the guards on history rows and locked reports let a delete through only while this row exists |
| xid | The transaction that wrote it; the row counts only inside that transaction, and is removed before the purge ends. No app role can read or write it |

### idempotency_keys
| Field | In plain words |
|---|---|
| person_id / key | Whose request and the key their app sent with it |
| case_id | The case the request was about (a repeat on another case is refused; removed with the case) |
| fingerprint | A checksum of the request, so the same key with a different request is refused |
| status_code / response_body / response_headers | The first answer (body sealed with the cell key), returned again for a repeat only after the route's access and step-up checks pass |
| created_at / expires_at | When it was kept and when it is forgotten (24 hours) |

### rate_limit_hits
| Field | In plain words |
|---|---|
| person_id | Whose requests are counted (removed with the person) |
| endpoint | Which route, as its method and path template; never an id or any text from a request |
| window_start / hits | The minute being counted and the requests seen in it; a new minute starts again at one |
| created_at | When the first request for this person and route was counted |

### ai_calls
| Field | In plain words |
|---|---|
| task_id / model_id / region | Which AI job, which model, and where it ran |
| prompt_version | Which version of the instructions was used |
| input_tokens / output_tokens | How much text went in and out (for cost); never the text itself |
| case_id / person_id | Which case it was for (empty for work outside a case) and who asked, if anyone |
| outcome | `ok`, or `invalid_output` when the answer did not fit its schema |
| job_id | The background job that made the call; its `code_version` says which build of the software it was |
| api_version | For reading a page (OCR): which version of the reading service answered; empty for a language-model call |

### transcripts
| Field | In plain words |
|---|---|
| context / text / duration_seconds | What the dictation was for (a short code), the final words (encrypted under the case's key), and how long |

### may_matter
| Field | In plain words |
|---|---|
| fact_id / question_id / why | A new fact that might affect an answer, and why |
| seen_at | When the expert looked at it |

### focus_issues
Decision 0039, flag `focus_filter`.
| Field | In plain words |
|---|---|
| instruction_version_id | Which letter the issue was taken from |
| number | Its order in the list of issues |
| text_verbatim | The exact words of the issue in the letter (sealed), or the expert's own words if they added it |
| source_word_ids[] | Where those words are in the letter, as proof |
| origin | `letter` (found by the computer, checked against the letter, or a confirmed question in the letter's own words) or `expert` (the doctor added it, or a question the doctor reworded or added by hand, which has no letter words to cite) |
| status | `suggested`, `confirmed`, `edited` or `removed` |

### focus_terms
Decision 0039, flags `focus_filter` and `focus_ai_terms`.
| Field | In plain words |
|---|---|
| issue_id | The issue this word helps find records for |
| term | A word or short phrase to search for (never a fact about the patient) |
| origin | `pack` (the specialty's own list), `ai` (suggested by the model, short words only) or `expert` |
| topic_key | The pack topic it came from, if any. One row for each issue, topic and word: a word two topics share is two rows |
| auto | The pack marks the word as searched without a tick (migration 0386; nothing acts on it yet). Never changes after insert |
| strength | `strong`, `moderate` or `weak`, as the row's own pack topic says; the meaning is the pack's, and none is computed across topics. The expert's own words are `weak`. Never changes after insert |
| strength_conditions | What the pack says lifts the word's strength (words nearby, kinds of entry); empty for the expert's own words. Nothing acts on it yet. Never changes after insert |
| guards | What the pack says stops a match (words before or after, exact only); empty for the expert's own words. Nothing acts on it yet. Never changes after insert |
| enabled_by_expert | True while the expert's tick is on (read from `status`; cannot be written) |
| status | `suggested`, `accepted` or `removed`; only accepted words are used, and a word is accepted only when the expert typed it or ticked it |
| retired | True when a pack word is unticked because the expert reworded the issue (not because they unticked it); rewording back offers such a word again, unticked. Cleared by any tick or untick |
| chosen | How the expert chose the word when they last did: `typed` or `ticked`; empty while it is not chosen, and for a word chosen before this was kept (then `expert` words count as typed, the others as ticked) |
| unticked_for_you | True when migration 0384 unticked the word because an earlier confirm had ticked it by itself. The issues screen says so; cleared when the expert next confirms there |

### focus_versions
Decision 0039, flag `focus_filter`.
| Field | In plain words |
|---|---|
| version_no | 1, 2, 3 in order; a change to an issue or a word makes the next one |
| issue_ids[] / term_ids[] | The issues and words in force in this version, as they were |
| confirmed_by / confirmed_at | The named expert and when they confirmed it |
| snapshot | The issues, the words (each ticked word once for each issue, taken from its row first in pack order, with that row's topic, `strength`, `auto`, `guards` and `strength_conditions` since migration 0386; each with where it came from, `origin`: `pack`, `ai` or `expert`, and what the expert did with it, `chosen`: `typed` or `ticked`; a snapshot written before `chosen` was kept has none, because words were then ticked without being shown) and, if one was given, `index_date`, as confirmed. A snapshot written before origins were kept has none; that alone never counts as a change |
| snapshot, decision 0048 | What the version froze: `period_start` and `period_end` (the days the expert reads in full), `pack_versions` (each pack layer and its version), `rule_set` (the number of the sorting rules), `routes` (the searches that were on: the words and the meaning search always, `codes`, `rules` and `ai_read` only with the flags `focus_codes`, `focus_rules` and `focus_ai_read`, all beneath `focus_filter`) and `meaning_by_entry` (true when the flag `focus_meaning` was on, so the meaning search compared each entry and not each whole page; left out otherwise). A version without them is read as rule set 1, with the period taken as the pack's days either side of `index_date`, or no period when there is no index date |

### focus_settings
Decision 0039, flag `focus_filter`. One row per case, made on the first save.
| Field | In plain words |
|---|---|
| index_date | The date of the event the case is about, if the expert gave one; empty when cleared. Never a future date. Used only so that records from the days around it (how many days comes from the pack) are always shown to the expert; nothing is hidden |
| period_start / period_end | The first and last day of the period the expert will read in full (decision 0048), both included; empty until given, and the end is never before the start. Every record inside it is on the must-read list |
| created_at / updated_at | When a date was first given and when one last changed |
It takes effect only when the expert confirms: confirming writes it into the version (`index_date`, left out when none), and `pending_changes` is true while the saved date differs from the last version's. The period works the same way: confirming freezes it into the version with the pack versions, the rule set and the routes (all left out when no period is set). A pack, a rule set or a set of routes that has changed since the last confirm is not the expert's change: `pending_changes` stays false and `packs_updated` is true until they confirm again.

### focus_case_choices
Decision 0039 (amended), flag `focus_filter`. One row per case, made with the case (migration 0092; cases made before it got theirs then).
| Field | In plain words |
|---|---|
| enabled | On or off for this case. It starts as the expert's account setting on the day the case is made, and only the case's own switch changes it |
| set_by | The named expert, in whose name the choice stands: carried over from their account setting, or made with the case's own switch (that leaves an audit row, `focus.choice_changed`) |
| created_at / set_at | When the row was made and when it last changed |
Switching it off deletes nothing: confirmed focus versions, scores and spot checks stay, and a served report stays locked. The staff flag is still the kill switch: with it off for the named expert, focused review is off whatever is chosen here.

### page_source_versions
| Field | In plain words |
|---|---|
| page_id | The page |
| picture_sha256 | A fingerprint of the picture file the expert is shown; empty for pages that existed before versions |
| rotation / straightened | How the picture is turned, and whether Avodeck turned it |
| source_event | What made this version (for example the upload, or straightening) |
| legacy | Made for a page that existed before versions |
| from_at / superseded_at | From when until when it was the current picture |

### page_text_versions
| Field | In plain words |
|---|---|
| source_version_id | The picture the words were read from |
| words_fingerprint | A keyed fingerprint of the words, so two copies with the same words can be told apart from different ones. Never logged |
| word_count | How many words |
| source_event / from_at / superseded_at | What made it, and from when until when it was current |

### page_review_obligations
| Field | In plain words |
|---|---|
| page_id / source_version_id | The picture that has to be read |
| origin | core, processing_exception or ai_positive (a grade of the AI screening that needs a read) |
| label_key | A short key saying why |
| issue_id / run_id | The issue, for ai_positive, and the screening run that wrote it; empty otherwise |
| entry_id, entry_kind, entry_first_n, entry_last_n | What the record entry was at the time; the entry itself may be gone |
| text_version_id | The words it was judged on, where any |
| created_at | When it was written |

An obligation is open (still to read) while it has no disposition, the named expert has no read of its picture that counts for citing, and its page is not quarantined, split or replaced by a clearer copy. A quarantine writes nothing here: it can be undone, and the obligation is then open again. A reading a confirmed copy gave to the page kept (`transferred_to_duplicate`) is the copy's again, on the copy's current picture, while the page kept is quarantined or replaced with it unread, until the named expert reads the copy; down a chain of copies the nearest page not removed has it. What a removed page (quarantined, split or replaced) owed is also asked of every page that holds its words and can be read. Pages are joined by links followed both ways: a confirmed copy and its original, a split page and its halves, a replaced page and its replacement; superseded and suggested copies take no part. The links are walked from the removed page, through removed pages too; the walk goes down from a page it came up to from a half only once it has crossed a copy link, because the other half does not hold those words. Every page reached that is not quarantined, split or replaced owes it, under its current picture; one with no current picture is listed only while none reached has one. This asks a page too many before it loses a duty. A removed page is never listed. These are computed on each read, each under an id of its own, write nothing and change no stored record. A reading that has come back to a copy is moved (a transfer row) to the page it is later confirmed a copy of, when picture and words match. A split page counts as read only when every half is. Two obligations on a split page that differ only by the words judged are equal on a half; the second is copied there under a made-up `entry_id` from it and the half (a row takes one transfer), so `entry_id` may name no entry. A half that has a copy of an obligation on any of its pictures is not given another; its new pictures carry the one it has.

### page_review_obligation_transfers
| Field | In plain words |
|---|---|
| from_obligation_id / to_obligation_id | The old one and the copy |
| kind | carried to a new version, to a split half, or to a duplicate |
| at | When |

### page_review_dispositions
| Field | In plain words |
|---|---|
| obligation_id | The obligation that ended |
| kind | transferred or page_removed |
| by_person_id / at | Who removed the page, and when |

### case_review_ledgers
| Field | In plain words |
|---|---|
| initialised_at | When every page first had a picture version |
| reconciled_at | When the obligations were last complete; empty means not. A run empties it as it starts |
| reconciled_job_id | The job that completed them, if any. That job ends just after, and its own end does not put the ledger in doubt; the end of any other run does. Empty while the case is not reconciled |
| pages_total / pages_versioned / pages_reconciled | How many pages, and how many are done |
| core_basis | What decided which entries must be read when this was last worked out: focused review off, or on with which confirmed issues and which of the pack's rules, or on with no dates set. Empty means not known |
| core_code_version | The release of the software that worked it out |
| updated_at | When this last changed |

### focus_runs
| Field | In plain words |
|---|---|
| focus_version_id | Which confirmed issues were asked about |
| model_id / prompt_version / prompt_hash | Which model was asked, and with which instructions and answer shape |
| pack_versions / code_version | Which packs, and which release of the software asked (not the one that queued the job) |
| max_output_tokens / batch_settings | How large an answer could be, and how many entries and pages went in one request |
| config_hash | One value for all of the above: a different one is a new run |
| started_at | When it began |

### focus_run_events
| Field | In plain words |
|---|---|
| kind | A job joined or left, a batch was sent or answered, an entry's state changed, or the run finished |
| job_id / batch_id / entry_id | Which background job, which request, which entry |
| state / entries | The entry's state (waiting, asking, read, not_read, not_eligible, stale), or how many entries |

### focus_run_results
| Field | In plain words |
|---|---|
| run_id / entry_id / page_id | Which run got this answer, and about what |
| text_version_id | Which reading of the page's words the answer was about; empty when the page had none yet |
| status / grade / reason_key / word_ids / issue_results / assessed_word_ids | The answer, as in `focus_ai_reads`. Content |
| batch_id / model_id | Which request got the answer, and which model gave it |
| supersedes_id | The earlier answer about the same entry that this one takes over from; that one is not changed. Reading a page again gives its entries new ids, so an answer about earlier words is also superseded when its `text_version_id` is (`page_text_versions.superseded_at`) |

