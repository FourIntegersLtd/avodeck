// S03 as one card per case (U-078, U-017, U-046, U-061): each case says its next step once, a late
// report comes first and is said plainly, and nothing offers a button that leads nowhere.
import { screen, waitFor, within } from "@testing-library/react";
import { beforeAll, expect, test } from "vitest";
import { registerMessages } from "../../foundation/i18n";
import { registerScreen } from "../../foundation/lib/screens";
import { http, json, server, signedIn } from "../../test/api";
import { CASE_A, CASE_B, caseCard, message, messages, PERSONAL_ORG, today, type Schemas } from "../../test/fixtures";
import { axeViolations, renderAt } from "../../test/render";

beforeAll(() => {
  registerMessages({ "cards.read.label": "{{case}} · {{count}} pages still to read", "cards.read.action": "Carry on reading", "cards.check.label": "{{count}} things to look at", "cards.check.action": "Look at them" });
  registerScreen("cards_reader", ({ caseId }) => `/cases/${caseId}/cards`);
  registerScreen("cards_prepare", ({ caseId }) => `/cases/${caseId}/prepare`);
});

type Need = Schemas["NeedsYouItem"];
const need = (case_id: string, over: Partial<Need> = {}): Need => ({ kind: "pages", case_id, rank: 10, label_key: "cards.read.label", action_key: "cards.read.action", screen: "cards_reader", count: 12, minutes: null, due_at: null, params: {}, ...over });
const card = (over: Record<string, unknown>) => caseCard(over as Partial<Schemas["CaseCard"]>);

test("a case with two things to do has one card with one next step", async () => {
  signedIn({ today: today({ needs_you: [need(CASE_A), need(CASE_A, { kind: "look", rank: 20, label_key: "cards.check.label", action_key: "cards.check.action", count: 3 })] }) });
  const { container } = renderAt("/today");
  const needs = await screen.findByRole("region", { name: "1 thing needs you" });
  expect(within(needs).getAllByRole("listitem")).toHaveLength(1);
  expect(within(needs).getByRole("link", { name: "Carry on reading" })).not.toHaveClass("av-button--quiet", "av-button--secondary");
  expect(needs).toHaveTextContent("3 things to look at");
  expect(within(needs).getByRole("link", { name: "Look at them" })).toHaveClass("av-button--quiet");
  expect(await axeViolations(container)).toEqual([]);
});

test("a late report comes first and is said plainly, even with nothing else to do on it", async () => {
  const cases = [
    card({ case_id: CASE_B, label: "Ms C", due_date: "2026-09-01", late: true, carry_on: { step: "prepare", screens: ["cards_prepare"] } }),
    card({ case_id: CASE_A, label: "Mrs A", due_date: null }),
  ];
  signedIn({ today: today({ cases, needs_you: [need(CASE_A)] }) });
  renderAt("/today");
  const needs = await screen.findByRole("region", { name: "2 things need you" });
  const [first] = within(needs).getAllByRole("listitem") as [HTMLElement];
  expect(first).toHaveTextContent("Ms C");
  expect(first).toHaveTextContent("Your report was due 1 September 2026. It is late.");
  expect(within(first).getByRole("link", { name: "Carry on" })).toHaveAttribute("href", `/cases/${CASE_B}/prepare`);
});

test("pick up where you left off is the case last worked in", async () => {
  const cases = [caseCard({ case_id: CASE_A, label: "Mrs A" }), caseCard({ case_id: CASE_B, label: "Ms C" })];
  signedIn({ today: { ...today({ cases, needs_you: [need(CASE_A)] }), last_case_id: CASE_B } as Schemas["Today"] });
  renderAt("/today");
  expect(await screen.findByRole("region", { name: "Pick up where you left off" })).toHaveTextContent("Ms C");
});

test("with nothing due this week there is no button to see what is due", async () => {
  signedIn({ today: today({ cases: [caseCard({ due_date: null })] }) });
  renderAt("/today");
  const week = await screen.findByRole("region", { name: "This week" });
  expect(week).toHaveTextContent("Nothing due this week");
  expect(within(week).queryByRole("button")).toBeNull();
});

test("the bell says Messages beside its count", async () => {
  signedIn({ messages: messages({ items: [message()], unread_count: 3 }) });
  renderAt("/today");
  const banner = await screen.findByRole("banner");
  const bell = await within(banner).findByRole("link", { name: "Messages, 3 unread" });
  expect(within(bell).getByText("Messages")).toBeInTheDocument();
});

test("a half-made case says Not finished and offers Carry on", async () => {
  signedIn({ today: today({ cases: [card({ status: "draft", carry_on: { step: "prepare", screens: ["cards_prepare"] } })] }) });
  renderAt("/cases");
  const row = await screen.findByRole("link", { name: /Mrs A/ });
  expect(row).toHaveTextContent("Not finished");
  expect(row).toHaveTextContent("Carry on");
  expect(row).toHaveAttribute("href", `/cases/${CASE_A}/prepare`);
});

test("a search that finds nothing leaves the counts and the footer alone", async () => {
  const org = { id: PERSONAL_ORG, name: "Jane Morgan", kind: "personal" as const, open_count: 4 };
  signedIn();
  server.use(
    http.get("/v1/me/stats/balance", () => json({ counts: { other_side: 2 }, months: 12 })),
    http.get("/v1/today", ({ request }) => {
      const found = new URL(request.url).searchParams.get("q") ? [] : [caseCard()];
      return json(today({ cases: found, organisations: [org], open_count: found.length ? 4 : 0, closed_count: 2 }));
    }),
  );
  renderAt("/cases?q=zzz");
  expect(await screen.findByText("4 open · 2 closed")).toBeInTheDocument();
  await waitFor(() => expect(screen.getByTestId("today-balance")).not.toHaveTextContent("Other side"));
});
