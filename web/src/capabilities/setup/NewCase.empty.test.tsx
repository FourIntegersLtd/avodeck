// S04 after the 23 Dec 2026 re-audit (N-012): "Save and finish later" on a form with no name and no file
// creates nothing and says what to add.
import { screen } from "@testing-library/react";
import { expect, test } from "vitest";
import { http, json, server, signedIn } from "../../test/api";
import { me } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { caseItem, casePack, combination, jurisdiction } from "./testing";

test("saving an empty new case for later creates nothing and says to add a name or a file", async () => {
  signedIn({ me: me(), pack: casePack("launch") });
  let made = 0;
  server.use(
    http.get("/v1/packs", () => json([combination("launch")])),
    http.get("/v1/jurisdictions/:code", () => json(jurisdiction("launch"))),
    http.post("/v1/cases", () => ((made += 1), json(caseItem("launch"), 201))),
  );
  const { user } = renderAt("/cases/new");
  await user.click(await screen.findByRole("button", { name: "Save and finish later" }));
  expect(await screen.findByText("Add a name or a file first.")).toBeInTheDocument();
  expect(made).toBe(0);
  expect(screen.getByRole("button", { name: "Save and finish later" })).toBeInTheDocument();
});
