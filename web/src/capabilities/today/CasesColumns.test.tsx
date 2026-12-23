// A-05: on a narrowed desktop window "Your cases" keeps its column headings, and due dates say the year.
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { screen } from "@testing-library/react";
import { expect, test } from "vitest";
import { signedIn } from "../../test/api";
import { CASE_A, caseCard, today } from "../../test/fixtures";
import { renderAt } from "../../test/render";

test("a due date on Your cases says the year", async () => {
  signedIn({ today: today({ cases: [caseCard({ case_id: CASE_A, label: "Mrs A", due_date: "2027-02-19" })] }) });
  renderAt("/cases");
  expect(await screen.findByText("19 Feb 2027")).toBeInTheDocument();
  // And the year is on the screen itself, under the day.
  expect(screen.getByText("2027")).toBeInTheDocument();
});

test("the column headings are only hidden on a phone-sized window", () => {
  const styles = readFileSync(resolve(process.cwd(), "src/foundation/ui/styles.css"), "utf8");
  const phone = /@media \(max-width: 640px\) \{\s*\.av-cases-row \{[^}]*\}\s*\.av-cases-row--head \{ display: none; \}/;
  expect(styles).toMatch(phone);
  expect(styles.match(/\.av-cases-row--head \{ display: none/g)).toHaveLength(1);
});
