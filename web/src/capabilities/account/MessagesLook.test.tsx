// A-19: the link on a message is a full-size target, and the list has room inside its card.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { screen } from "@testing-library/react";
import { expect, test } from "vitest";
import { http, json, server, signedIn } from "../../test/api";
import { renderAt } from "../../test/render";

test("the case link in a message is drawn with the 52px link style", async () => {
  signedIn();
  server.use(
    http.get("/v1/notifications", () =>
      json({ items: [{ id: "n1", kind: "bundle.ready", case_id: "c1", case_label: "Smith", created_at: new Date().toISOString(), read_at: null }] }),
    ),
  );
  renderAt("/messages");
  expect(await screen.findByRole("link", { name: /Smith/ })).toHaveClass("av-text-link");
});

test("a list inside a card keeps the card's side padding", () => {
  const styles = readFileSync(join(__dirname, "../../foundation/ui/styles.css"), "utf8");
  expect(styles).toMatch(/\.av-card\.av-rows\s*\{[^}]*padding:\s*0 var\(--space-6\)/);
});
