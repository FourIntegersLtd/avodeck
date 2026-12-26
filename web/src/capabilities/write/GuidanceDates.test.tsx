// WRONG-014: the guidance card says which dates it used and where they came from.
import { screen, within } from "@testing-library/react";
import { expect, test } from "vitest";
import { CASE_A } from "../../test/fixtures";
import { axeViolations, renderAt } from "../../test/render";
import { Q1, serve, workspace } from "./testing";
import { WRITE_MESSAGES as M } from "./words";

const old = { code: "g1", title: "Guidance one", version_label: "2015 version", source: "Source one", url: null, in_force_from: "2015-01-01", in_force_to: "2020-01-01" };
const now = { ...old, version_label: "2020 version", in_force_from: "2020-01-01", in_force_to: null };

async function card(over: object) {
  serve("launch", { workspace: { ...workspace("launch"), ...over } as never });
  const { container } = renderAt(`/cases/${CASE_A}/opinion?q=${Q1}`);
  const heading = await screen.findByRole("heading", { name: /^Guidance/ });
  return { container, heading, card: within(heading.closest("section")!) };
}

test("a period shows every version in force across it, each with its own dates", async () => {
  const { container, heading, card: c } = await card({
    guidance_on: "2018-03-01",
    guidance_dates: [{ start: "2018-03-01", end: "2021-06-03", source: "question" }],
    guidance: [old, now],
  });
  expect(heading).toHaveTextContent("Guidance from 1 March 2018 to 3 June 2021");
  expect(c.getByText(M["write.opinion.guidance_from.question"]!)).toBeInTheDocument();
  expect(c.getAllByText("Guidance one")).toHaveLength(2);
  expect(c.getByText("In force from 1 January 2015 until 1 January 2020")).toBeInTheDocument();
  expect(c.getByText("In force from 1 January 2020")).toBeInTheDocument();
  expect(c.queryByText(M["write.opinion.guidance_force"]!)).not.toBeInTheDocument();
  expect(await axeViolations(container)).toEqual([]);
});

test("the date of one fact is said plainly to be only that", async () => {
  const { heading, card: c } = await card({ guidance_dates: [{ start: "2024-05-15", end: "2024-05-15", source: "entry" }] });
  expect(heading).toHaveTextContent("Guidance on 15 May 2024");
  expect(c.getByText(/We could not find a date of care in the question.*A letter's date does not count\..*This is the date of one of your facts\. Check it is the right time\./)).toBeInTheDocument();
  expect(c.getByText(M["write.opinion.guidance_force"]!)).toBeInTheDocument();
});

test("two sets of dates are both named", async () => {
  const { heading, card: c } = await card({
    guidance_dates: [
      { start: "2017-01-01", end: "2018-12-31", source: "period" },
      { start: "2021-06-03", end: "2021-06-03", source: "question" },
    ],
    guidance: [old, now],
    other_guidance: [{ ...old, code: "g2", title: "Guidance two" }],
  });
  expect(heading).toHaveTextContent("Guidance for these dates");
  expect(c.getByText(/^From 1 January 2017 to 31 December 2018\./)).toHaveTextContent(M["write.opinion.guidance_from.period"]!);
  expect(c.getByText(/^On 3 June 2021\./)).toHaveTextContent(M["write.opinion.guidance_from.question"]!);
  expect(c.getByRole("heading", { name: "Other guidance in force at that time, not matched to the questions (1)" })).toBeInTheDocument();
});

test("with nothing in force it still says which dates it looked at", async () => {
  const { heading, card: c } = await card({ guidance: [], guidance_on: "2012-03-01", guidance_dates: [{ start: "2012-03-01", end: "2012-03-31", source: "question" }] });
  expect(heading).toHaveTextContent("Guidance from 1 March 2012 to 31 March 2012");
  expect(c.getByText("None of the guidance on our list was in force then.")).toBeInTheDocument();
});

test.each(["entry", "event"] as const)("with no date of care in the question, the card says a letter's date does not count (%s)", async (source) => {
  const { card: c } = await card({ guidance_dates: [{ start: "2024-05-15", end: "2024-05-15", source }] });
  expect(c.getByText(/We could not find a date of care in the question.*A letter's date does not count\./)).toBeInTheDocument();
});
