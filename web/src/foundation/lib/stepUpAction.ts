// What the code box says it is for (N-044), from the call that asked for the code. Every route that needs
// step-up (rule 10) has its words here; a new one without them reads "before we carry on".
import { t } from "../i18n";

const ACTIONS: Array<[RegExp, string]> = [
  [/\/(report\/.*sign|report\/sign|send-for-signature|signed-external|answers\/sign)$/, "step_up.action.sign"],
  [/\/invoices\/[^/]+\/send$/, "step_up.action.send_invoice"],
  [/\/credit-notes$/, "step_up.action.credit_note"],
  [/\/report\/versions\/[^/]+\/(serve|servings)$/, "step_up.action.serve"],
  [/\/report\/versions\/[^/]+\/withdraw$/, "step_up.action.withdraw_report"],
  [/\/cases\/[^/]+\/withdraw$/, "step_up.action.withdraw_case"],
  [/\/(export|download)(\/|$)/, "step_up.action.export"],
  [/\/offline-packages/, "step_up.action.offline_copy"],
  [/\/(retention$|legal-holds)/, "step_up.action.retention"],
  [/\/support-access/, "step_up.action.support_access"],
  [/\/(named-expert|replacement)$/, "step_up.action.named_expert"],
  [/\/jurisdiction$/, "step_up.action.case_rules"],
  [/\/close$/, "step_up.action.close_account"],
  [/\/me\/email-change$/, "step_up.action.email"],
  [/\/sessions\/revoke-all$/, "step_up.action.sign_out"],
  [/\/recovery-codes$/, "step_up.action.backup_codes"],
  [/\/me\/custodian$/, "step_up.action.custodian"],
  [/\/organisations\//, "step_up.action.organisation"],
];

// Deleting a case and changing how long it is kept share one address.
const DELETES_CASE = /"policy"\s*:\s*"delete_now"/;

export function stepUpBody(path: string | undefined, body?: string): string {
  const found = path === undefined ? undefined : ACTIONS.find(([pattern]) => pattern.test(path));
  let key = found ? found[1] : "step_up.action.other";
  if (key === "step_up.action.retention" && DELETES_CASE.test(body ?? "")) key = "step_up.action.delete_case";
  return t("step_up.body", { action: t(key) });
}
