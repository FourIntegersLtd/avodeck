// The bell's words for "your bundle is ready" (U-058).
import { describe, expect, test } from "vitest";
import { hasMessage, t } from "../../foundation/i18n";
import "./words";

describe("the bundle ready message", () => {
  test("says the bundle is ready, naming the case", () => {
    expect(hasMessage("notifications.kind.bundle_ready")).toBe(true);
    expect(t("notifications.kind.bundle_ready", { case: "Mrs A" })).toBe("Your bundle for Mrs A is ready.");
  });
});
