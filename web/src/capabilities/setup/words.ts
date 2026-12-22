// Setup's own words (docs/spec/glossary.md), registered under "setup." beside the shared catalogue.
// `sw()` only accepts keys defined here.
import { registerMessages, t } from "../../foundation/i18n";

const WORDS = {
  "about.choose_profession": "Choose your profession",
  "about.choose_body": "Choose who you are registered with",
  "profile.note": "Each part has its own save button. You can stop and come back at any time.",
  "roles.need_title": "Type your role.",
  "roles.need_from": "Choose the date you started.",
  "roles.future": "This date is in the future. Choose today or an earlier day.",
  "roles.before_start": "This date is before the date you started.",
  "training.need_title": "Type the course name.",
  "training.bad_year": "Type the year as four numbers, like 2019.",
  "remove.title": "Remove {{name}}?",
  "remove.message": "This takes it off your profile.",
  "remove.yes": "Remove",
  "upload.saved": "Saved: {{files}}.",
  "upload.not_saved": "Not saved: {{files}}.",
  "questions.changed": "A question changed while you were here. We've shown the latest. Please check them and confirm again.",
  "template.stale_show": "{{count}} headings matched to report sections",
  "new_case.template_locked": "{{name}}'s report template is used for this case. You can't change it here.",
  "new_case.checking_template": "Checking the report template…",
  "new_case.oral_hint": "You need to record oral instructions too. Write them in your own words.",
  "issues.title": "Issues in this case",
  "issues.off": "You've switched off \"Focus on the issues in this case\". Switch it on again to see the issues. Nothing has been lost.",
  "issues.off_back": "Back to what you've been asked",
  "issues.intro": "These are the issues in the letter, in its own words. We use them to put the records in order, so the ones that matter come first. Nothing is hidden. You can always read every page in page order.",
  "issues.number": "Issue {{number}}",
  "issues.confirmed": "Confirmed",
  "issues.waiting": "Waiting for you",
  "issues.removed": "Taken out",
  "issues.from_page": "From page {{page}} of the letter",
  "issues.you_added": "You added this",
  "issues.letter_says": "The letter says:",
  "issues.words_title": "Related words we will look for",
  "issues.words_hint": "Tick the ones that help. Untick any that don't.",
  "issues.no_words": "We have no ready list of words for this one.",
  "issues.no_words_hint": "You can add your own words below.",
  "issues.no_words_suggest": "You can ask us to suggest some. We send only the words of the issue, never anything from the records, and you tick each word we suggest.",
  "issues.suggest": "Suggest related words",
  "issues.suggest_failed": "We couldn't suggest words just now. You can add your own.",
  "issues.add_word": "Add your own word",
  "issues.your_word": "Your word",
  "issues.add_word_submit": "Add this word",
  "issues.word_exists": "That word is already there.",
  "issues.edit": "Edit this issue",
  "issues.your_wording": "Your wording",
  "issues.save_wording": "Save the wording",
  "issues.remove": "Remove this issue",
  "issues.put_back": "Put this issue back",
  "issues.add_issue": "Add an issue of your own",
  "issues.issue_text": "The issue, in your words",
  "issues.add_issue_submit": "Add this issue",
  "issues.summary_issues_one": "{{count}} issue",
  "issues.summary_issues_other": "{{count}} issues",
  "issues.summary_words_one": "{{count}} word ticked",
  "issues.summary_words_other": "{{count}} words ticked",
  "issues.confirm": "Confirm issues",
  "issues.continue": "Continue",
  "issues.pending": "You have changes that are not confirmed yet. Please confirm so they are used.",
  "issues.confirmed_done": "Your issues are confirmed. We'll put the records in order for you.",
  "issues.none": "No issues yet. Add one of your own, or read the letter again.",
  "issues.reading": "We're still reading the letter. The issues will appear here.",
  "issues.date_label": "Date of the event the case is about",
  "issues.date_hint": "Optional. If you give a date, records from the days around it are always shown to you. Nothing is hidden.",
  "issues.date_save": "Save the date",
  "issues.date_invalid": "That date can't be used. It must be a day that has already happened.",
  "issues.changed": "Something changed while you were here. We've shown the latest. Please check it.",
};

registerMessages(Object.fromEntries(Object.entries(WORDS).map(([key, value]) => [`setup.${key}`, value])));

type Words = keyof typeof WORDS;
type Counted<K> = K extends `${infer Base}_one` ? Base : never;

/** A key above, or the base of a `_one`/`_other` pair (the count picks the form). */
export function sw(key: Words | Counted<Words>, params?: Record<string, string | number>): string {
  return t(`setup.${key}`, params);
}
