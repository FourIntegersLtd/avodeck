// The bell's lines for the message kinds slice O sends (U-058).
import { expect, test } from "vitest";
import { t } from "../../foundation/i18n";
import "./words";

test("a change of named expert has words, with and without a case name", () => {
  expect(t("notifications.kind.case.reassigned", { case: "Mrs A" })).toBe("Mrs A has a new named expert.");
  // Someone who no longer has the case gets no case name from the server.
  expect(t("notifications.kind.case.reassigned.no_case")).toBe("One of your cases has a new named expert.");
});
