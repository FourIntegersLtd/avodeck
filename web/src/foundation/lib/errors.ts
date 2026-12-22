import { t } from "../i18n";
import { ApiError } from "../platform-client";
import { screenPath } from "./screens";

const SHARED: Record<string, string> = {
  network_error: "errors.network",
  too_many_attempts: "errors.too_many_attempts",
  busy: "errors.busy",
  slow_down: "errors.slow_down",
  too_many_streams: "errors.too_many_streams",
  invalid_code: "errors.invalid_code",
  invalid_token: "errors.invalid_token",
  already_confirmed: "errors.already_confirmed",
  questions_locked: "errors.questions_locked",
  served_use_supplementary: "errors.served_use_supplementary",
  mfa_required: "errors.mfa_required",
  file_too_large: "errors.file_too_large",
  upload_closed: "errors.upload_closed",
  upload_expired: "errors.upload_expired",
  upload_wrong_file: "errors.upload_wrong_file",
  upload_failed: "errors.upload_failed",
  upload_busy: "errors.upload_failed",
  hash_failed: "errors.upload_failed",
  chunk_out_of_range: "errors.upload_part_failed",
  chunk_size_wrong: "errors.upload_part_failed",
  chunk_corrupted: "errors.upload_part_failed",
  chunks_missing: "errors.chunks_missing",
  sha256_mismatch: "errors.sha256_mismatch",
  size_mismatch: "errors.size_mismatch",
  chunk_unreadable: "errors.chunk_unreadable",
  chunk_hash_mismatch: "errors.upload_part_failed",
  file_hash_mismatch: "errors.file_hash_mismatch",
  chunk_sha_missing: "errors.upload_part_failed",
  file_sha_missing: "errors.upload_part_failed",
  not_checked: "errors.not_checked",
  stale_link: "errors.stale_link",
};

/** Plain words for an error: a screen's own key for a code, else the shared ones. Never the code itself. */
export function errorMessage(error: unknown, own: Record<string, string> = {}): string {
  const code = error instanceof ApiError ? error.code : "server_error";
  if (own[code]) return t(own[code]);
  return t(SHARED[code] ?? "errors.generic");
}

/** A next step a screen shows beside the error words, as a link button. */
/** The boxes a refused save (422 `invalid`) names, as the server sends them minus where they were sent. */
export function invalidFields(error: unknown): string[] {
  if (!(error instanceof ApiError) || error.code !== "invalid") return [];
  const { fields, field } = error.extra;
  const names = Array.isArray(fields) ? fields : [field];
  return names.flatMap((n) => (typeof n === "string" && n ? [n.replace(/^(body|query|path)\./, "")] : []));
}

export interface FieldErrors {
  /** Field name to the message to show beside its box. */
  fields: Record<string, string>;
  /** The one line to show beside the button, or null when there is no error. */
  summary: string | null;
}

/** For a form: a message for each refused box and one line for beside the button. `words` maps a field name
 * to the screen's i18n key for it; `own` maps error codes, as for `errorMessage`. */
export function fieldErrors(error: unknown, words: Record<string, string> = {}, own: Record<string, string> = {}): FieldErrors {
  if (!error) return { fields: {}, summary: null };
  const names = invalidFields(error);
  const fields = Object.fromEntries(names.map((n) => [n, t(words[n] ?? "errors.field_invalid")]));
  return { fields, summary: names.length ? t("errors.check_fields") : errorMessage(error, own) };
}

export interface ErrorAction {
  label: string;
  to: string;
}

// Codes whose next step is another screen, by its registered key (lib/screens).
const NEXT_SCREEN: Record<string, { screen: string; label: string }> = {
  served_use_supplementary: { screen: "S21b", label: "errors.served_use_supplementary_action" },
};

/** The next step for an error, if it has one and that screen is registered; else null. */
export function errorAction(error: unknown, caseId?: string | null): ErrorAction | null {
  const next = error instanceof ApiError ? NEXT_SCREEN[error.code] : undefined;
  if (!next) return null;
  const to = screenPath(next.screen, { caseId });
  return to ? { label: t(next.label), to } : null;
}
