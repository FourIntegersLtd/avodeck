// Screen 26's words (docs/spec/glossary.md). Registered with registerMessages under "close.";
// `w()` only accepts keys defined here, so a missing key fails the type check.
// Pack words (the instructing party, retention years) arrive as parameters, never written here.
import { registerMessages, t } from "../../foundation/i18n";

const WORDS = {
  title: "Close the case",
  "heading.active": "Close this case",
  "heading.served": "Close this case",
  "heading.settled": "The case has settled",
  "heading.archived": "This case is in your archive",
  "heading.withdrawn": "This case was withdrawn",
  "heading.deleted": "This case has been deleted",
  "heading.draft": "This case is not ready to close yet",
  "heading.processing": "We are still preparing the records",
  "status.active": "open",
  "status.served": "report sent",
  "status.settled": "settled",
  "status.archived": "archived",
  "status.withdrawn": "withdrawn",
  "status.deleted": "deleted",
  "status.draft": "not started",
  "status.processing": "being prepared",
  "intro.open": "Three steps to close the case.",
  "intro.settled": "Settled on {{date}}. Three steps to close the case.",
  "intro.settled_by": "The {{party}} told us on {{date}}. Three steps to close the case.",
  "intro.draft": "The records on this case have not been prepared yet. You can close the case once they are ready.",
  "intro.processing": "You can close this case once the records are ready. This page will show when they are.",
  "unsent": "No report has been served on this case.",
  "unsent.open": "No report has been served on this case. If the case has ended without one, you can still close it here.",
  "wait.draft": "Go to the case",
  "wait.processing": "See how far we've got",

  "drop.heading": "Don't need this case?",
  "drop.lead": "You can delete it now. Everything on it is deleted and we send you a certificate. This can't be undone.",
  "drop.button": "Delete this case",

  "intro.deleting": "We are deleting this case now. Nothing else can change.",

  "copies.heading": "Keep your copies",
  "copies.lead": "Download your own record of the work. These are yours to keep.",
  "copies.reports": "Every version of your report",
  "copies.method": "How you worked: the method log",
  "copies.reads": "Pages you read, with dates",
  "copies.invoice": "Your invoice and hours",
  "copies.admin_lead": "As an administrator you get the reports, file checks and logs. The medical records are not included.",
  "copies.make": "Get my files ready",
  "copies.download_n_one": "Download {{count}} file",
  "copies.download_n_other": "Download {{count}} files",
  "copies.count_one": "{{count}} item",
  "copies.count_other": "{{count}} items",
  "copies.making": "We're getting your files ready. This can take a few minutes.",
  "copies.ready": "Your files are ready. You can download them once.",
  "copies.download": "Download my files",
  "copies.downloaded": "Downloaded. Keep the file somewhere safe.",
  "copies.gone": "These files were already downloaded. Get them ready again if you need another copy.",
  "copies.failed": "We couldn't get your files ready. Please try again.",
  "copies.slow": "This is taking longer than usual. Please check back in a little while. There is no need to start it again.",

  "keep.heading": "How long we hold the records",
  "keep.lead": "The medical records belong to the case, not to you. Pick what your instructions say.",
  "keep.legend": "How long we hold the records",
  "keep.delete_now": "Delete now",
  "keep.delete_now_hint": "Only for a case where no report was sent.",
  "keep.delete_now_served": "Not available: a report was sent on this case.",
  "keep.delete_now_held": "Not available while deletion is paused.",
  "keep.keep_default": "Keep for {{years}} years",
  "keep.usual": "Your usual setting",
  "keep.limited": "Your organisation allows at most {{years}} years.",
  "keep.return_then_delete": "Return to the {{party}}, then delete",
  "keep.return_then_delete_plain": "Return the records to whoever sent them, then delete",
  "keep.save": "Save this choice",
  "keep.saved": "Saved.",
  "keep.confirm_title": "Delete this case now?",
  "keep.confirm_body": "Everything on this case is deleted today: the records, your notes and your report drafts. We'll send you a certificate. We may first ask for the 6-digit code from your phone, to make sure it is you, because deleting can't be undone.",
  "keep.confirm_yes": "Yes, delete it now",
  "keep.confirm_no": "No, keep it",

  "proof.heading": "Proof of deletion",
  "proof.lead": "On the day, we delete the records and send you a certificate.",
  "proof.lead_party": "On the day, we delete the records and send you and the {{party}} a certificate.",
  "proof.case": "Case: {{case}}",
  "proof.records": "Records: the whole bundle and all copies",
  "proof.date_pending": "Deleted on: set when the case is closed",
  "proof.kept": "Kept by you: report and logs only",
  "proof.kept_unsent": "Kept by you: only the copies you download",
  "proof.certificate": "Certificate of deletion",
  "proof.scheduled": "Scheduled for {{date}}",
  "proof.not_scheduled": "Not scheduled yet. The date is set when the case is closed.",
  "proof.paused": "Paused. Nothing is deleted while deletion is paused.",
  "proof.deleted_on": "Deleted on {{date}}",
  "proof.backups": "Last backup copy gone by {{date}}",
  "proof.removed": "Items removed: {{count}}",
  "proof.files": "Files removed: {{count}}",
  "proof.when": "Deleted on",
  "proof.items": "Items removed",
  "proof.stored_files": "Files removed",

  "hold.question": "Is there an appeal or a related claim?",
  "hold.lead": "Pause deletion until a date you choose. We'll remind you before it ends. Nothing is deleted while it's paused.",
  "hold.pause": "Pause deletion",
  "hold.paused_until": "Deletion paused until {{date}}",
  "hold.paused": "Deletion paused until you resume it",
  "hold.resume": "Resume deletion",
  "hold.dialog_title": "Pause deletion",
  "hold.reason": "Why?",
  "hold.reason.appeal": "An appeal",
  "hold.reason.related_claim": "A related claim",
  "hold.reason.complaint": "A complaint",
  "hold.reason.other": "Something else",
  "hold.until": "Pause until (optional)",
  "hold.until_hint": "Leave empty to pause until you resume it.",
  "hold.confirm": "Pause deletion",
  "hold.cancel": "Cancel",

  "close.note": "Closed cases move to your archive. You can reopen one if you're contacted again.",
  "close.note_party": "Closed cases move to your archive. You can reopen one if the {{party}} gets back in touch.",
  "close.settle": "Close case",
  "close.archive": "Close case",
  "close.reopen": "Reopen case",
  "close.done": "Done.",

  "error.conflict": "This can't be done at this stage of the case.",
  "error.forbidden": "Only the expert on this case can do this.",
} as const;

export type CloseKey = keyof typeof WORDS;

export const CLOSE_MESSAGES: Record<string, string> = Object.fromEntries(
  Object.entries(WORDS).map(([key, value]) => [`close.${key}`, value]),
);

/** The deletion-paused message on the bell (notifications.kind.<kind>). */
export const NOTIFICATION_MESSAGES: Record<string, string> = {
  "notifications.kind.deletion_paused": "Deletion of {{case}} is paused while it is on hold.",
};

export function registerCloseMessages(): void {
  registerMessages({ ...CLOSE_MESSAGES, ...NOTIFICATION_MESSAGES });
}

export function w(key: CloseKey, params: Record<string, string | number | null | undefined> = {}): string {
  return t(`close.${key}`, params);
}

registerCloseMessages();
