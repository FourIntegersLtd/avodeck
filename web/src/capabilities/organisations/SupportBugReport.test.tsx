// Report a bug, on the support console: screenshots only after the no-patient-data tick.
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import { apiError, http, json, server, signedIn } from "../../test/api";
import { axeViolations, renderAt } from "../../test/render";

vi.setConfig({ testTimeout: 30_000 });

const TICK = "These screenshots show no patient or case data";
const png = (name = "a.png", size = 4) => new File([new Uint8Array(size).fill(65)], name, { type: "image/png" });
let made = 0;
const revoke = vi.fn();
// jsdom has neither; each test file has its own environment, and the screen unmounts after the test ends.
beforeEach(() => {
  made = 0;
  revoke.mockClear();
  URL.createObjectURL = () => `blob:shot-${++made}`;
  URL.revokeObjectURL = revoke;
});

async function open(from = "/support") {
  signedIn();
  const view = renderAt(from);
  if (from !== "/support") {
    await screen.findByRole("heading", { level: 1 });
    await act(() => view.router.navigate("/support"));
  }
  const form = within(await screen.findByRole("region", { name: "Report a bug or feature" }));
  const zone = form.getByRole("group", { name: "Screenshots (up to 3)" });
  const files = zone.querySelector<HTMLInputElement>("input[type=file]")!;
  return { ...view, form, zone, files };
}
const drop = (zone: HTMLElement, ...dropped: File[]) => fireEvent.drop(zone, { dataTransfer: { files: dropped } });

test("until the tick is given the zone is off, says why and takes no drop; unticking takes the images off", async () => {
  const { user, form, zone, files } = await open();
  const empty = form.getByRole("button", { name: /Drop screenshots here or tap to choose/ });
  expect(empty).toBeDisabled();
  expect(empty).toHaveTextContent("Tick the box above to add screenshots.");
  expect(files).toBeDisabled();
  fireEvent.dragEnter(zone);
  expect(zone).not.toHaveClass("av-dropzone--over");
  drop(zone, png());
  expect(form.queryByRole("img")).toBeNull();

  await user.click(form.getByRole("checkbox", { name: TICK }));
  expect(empty).toBeEnabled();
  expect(empty).toHaveTextContent("Up to 3 images. PNG, JPEG or WebP, 2 MB each.");
  expect(form.queryByText("Tick the box above to add screenshots.")).toBeNull();
  await user.upload(files, png());
  expect(await form.findByRole("img", { name: "Screenshot 1" })).toHaveAttribute("src", "blob:shot-1");

  await user.click(form.getByRole("checkbox", { name: TICK }));
  expect(form.queryByRole("img")).toBeNull();
  expect(revoke).toHaveBeenCalledWith("blob:shot-1");
});

test("dropped images are added; the zone lights up only while something is over it", async () => {
  const { user, form, zone } = await open();
  await user.click(form.getByRole("checkbox", { name: TICK }));
  const inner = form.getByText("Drop screenshots here or tap to choose");
  fireEvent.dragEnter(zone);
  expect(zone).toHaveClass("av-dropzone--over");
  fireEvent.dragEnter(inner);
  fireEvent.dragLeave(zone); // into a child is not leaving
  expect(zone).toHaveClass("av-dropzone--over");
  drop(zone, png("a.png"));
  expect(zone).not.toHaveClass("av-dropzone--over");
  expect(await form.findAllByRole("img")).toHaveLength(1);
});

test("three images fill the grid; removing one brings back Add another", async () => {
  const { user, form, zone, files } = await open();
  await user.click(form.getByRole("checkbox", { name: TICK }));
  await user.upload(files, [png("a.png"), png("b.png")]);
  expect(form.getByRole("button", { name: "Add another" })).toBeInTheDocument();
  drop(zone, png("c.png"));
  expect(await form.findAllByRole("img")).toHaveLength(3);
  expect(form.queryByRole("button", { name: "Add another" })).toBeNull();
  expect(form.getByText("That's 3 images. Remove one to swap it.")).toBeInTheDocument();
  await user.click(form.getByRole("button", { name: "Remove a.png" }));
  expect(form.getAllByRole("img")).toHaveLength(2);
  expect(form.getByRole("button", { name: "Add another" })).toBeInTheDocument();
  expect(revoke).toHaveBeenCalledWith("blob:shot-1");
});

test("focus stays in the screenshots as they are added and removed, and the count is said", async () => {
  const { user, form, zone, files } = await open();
  await user.click(form.getByRole("checkbox", { name: TICK }));
  const count = within(zone).getByRole("status");
  expect(count).toHaveTextContent("0 of 3 screenshots attached");
  // As a browser does it: the hidden input never takes focus, the button that opened it keeps it.
  form.getByRole("button", { name: /Drop screenshots here/ }).focus();
  fireEvent.change(files, { target: { files: [png("a.png")] } });
  expect(form.getByRole("button", { name: "Add another" })).toHaveFocus();
  expect(count).toHaveTextContent("1 of 3 screenshots attached");
  drop(zone, png("b.png"), png("c.png"));
  expect(zone).toHaveFocus();
  expect(count).toHaveTextContent("3 of 3 screenshots attached");
  await user.click(form.getByRole("button", { name: "Remove a.png" }));
  expect(form.getByRole("button", { name: "Add another" })).toHaveFocus();
  await user.click(form.getByRole("button", { name: "Remove b.png" }));
  await user.click(form.getByRole("button", { name: "Remove c.png" }));
  expect(form.getByRole("button", { name: /Drop screenshots here/ })).toHaveFocus();
  expect(count).toHaveTextContent("0 of 3 screenshots attached");
});

test("unticking takes the images off without moving focus", async () => {
  const { user, form, files } = await open();
  const tick = form.getByRole("checkbox", { name: TICK });
  await user.click(tick);
  await user.upload(files, png());
  await user.click(tick);
  expect(tick).toHaveFocus();
});

test("a retry has the same key until the report changes", async () => {
  const keys: (string | null)[] = [];
  server.use(
    http.post("/v1/support/bug-reports", ({ request }) => {
      keys.push(request.headers.get("Idempotency-Key"));
      return apiError(502, "bug_report_not_sent");
    }),
  );
  const { user, form } = await open();
  const send = () => user.click(form.getByRole("button", { name: "Send the report" }));
  await user.type(form.getByLabelText("What went wrong"), "The search does nothing");
  await send();
  await send();
  await user.type(form.getByLabelText("What went wrong"), " at all");
  await send();
  await waitFor(() => expect(keys).toHaveLength(3));
  expect(keys[0]).toBe(keys[1]);
  expect(keys[2]).not.toBe(keys[0]);
});

test("a screenshot the server refuses is said in plain words", async () => {
  server.use(http.post("/v1/support/bug-reports", () => apiError(422, "invalid_screenshot")));
  const { user, form } = await open();
  await user.type(form.getByLabelText("What went wrong"), "The search does nothing");
  await user.click(form.getByRole("button", { name: "Send the report" }));
  expect(await form.findByText("One of the screenshots can't be used. Remove it and try another.")).toBeInTheDocument();
});

test("files of the wrong type or size, or more than three, are not attached", async () => {
  const { user, form, zone, files } = await open();
  await user.click(form.getByRole("checkbox", { name: TICK }));
  drop(zone, new File(["x"], "a.gif", { type: "image/gif" }));
  expect(form.getByText("Use PNG, JPEG or WebP images, each 2 MB or smaller.")).toBeInTheDocument();
  await user.upload(files, png("big.png", 2 * 1024 * 1024 + 1));
  expect(form.queryByRole("img")).toBeNull();
  drop(zone, png("1.png"), png("2.png"), png("3.png"), png("4.png"));
  expect(form.getByText("You can add up to 3 screenshots.")).toBeInTheDocument();
  expect(form.queryByRole("img")).toBeNull();
});

test("the page is the one the person came from, not the console", async () => {
  const { form } = await open("/help");
  expect(form.getByLabelText("Page where it happened")).toHaveValue("/help");
});

test("sends the report with an idempotency key, then empties the form", async () => {
  let sent: { body: unknown; key: string | null } | null = null;
  server.use(
    http.post("/v1/support/bug-reports", async ({ request }) => {
      sent = { body: await request.json(), key: request.headers.get("Idempotency-Key") };
      return json({ ok: true });
    }),
  );
  const { user, form, files } = await open("/help");
  await user.type(form.getByLabelText("What went wrong"), "The search does nothing");
  await user.selectOptions(form.getByLabelText("Which part"), "api");
  await user.click(form.getByRole("checkbox", { name: TICK }));
  await user.upload(files, png());
  await user.click(form.getByRole("button", { name: "Send the report" }));
  expect(await form.findByText("Thank you. The report has been sent.")).toBeInTheDocument();
  expect(sent!.body).toEqual({
    kind: "bug",
    message: "The search does nothing",
    page: "/help",
    app: "api",
    no_patient_data: true,
    screenshots: [{ type: "image/png", data: "QUFBQQ==" }],
  });
  expect(sent!.key).toBeTruthy();
  expect(form.getByLabelText("What went wrong")).toHaveValue("");
  await waitFor(() => expect(form.queryByRole("img")).toBeNull());
  expect(form.getByRole("checkbox", { name: TICK })).not.toBeChecked();
});

test("a feature request is sent as a feature, with its own wording", async () => {
  let sent: { kind?: string } | null = null;
  server.use(
    http.post("/v1/support/bug-reports", async ({ request }) => {
      sent = (await request.json()) as { kind?: string };
      return json({ ok: true });
    }),
  );
  const { user, form } = await open();
  expect(form.getByLabelText("Type")).toHaveValue("bug");
  await user.selectOptions(form.getByLabelText("Type"), "feature");
  expect(form.getByLabelText("What it should do, who uses it and where it goes")).toBeInTheDocument();
  await user.type(form.getByLabelText("What it should do, who uses it and where it goes"), "Export the audit list");
  await user.click(form.getByRole("button", { name: "Send the report" }));
  expect(await form.findByText("Thank you. The report has been sent.")).toBeInTheDocument();
  expect(sent!.kind).toBe("feature");
});

test("a short message is not sent", async () => {
  const { user, form } = await open();
  await user.type(form.getByLabelText("What went wrong"), "broken");
  await user.click(form.getByRole("button", { name: "Send the report" }));
  expect(form.getByText("Write at least 10 characters.")).toBeInTheDocument();
});

test("the button waits while sending, and a failure says so and keeps what was written", async () => {
  let release: () => void = () => {};
  const held = new Promise<void>((resolve) => (release = resolve));
  server.use(
    http.post("/v1/support/bug-reports", async () => {
      await held;
      return apiError(502, "bug_report_not_sent");
    }),
  );
  const { user, form } = await open();
  await user.type(form.getByLabelText("What went wrong"), "The search does nothing");
  await user.click(form.getByRole("button", { name: "Send the report" }));
  expect(form.getByRole("button", { name: "Send the report" })).toBeDisabled();
  release();
  expect(await form.findByText("We couldn't send the report. Please try again.")).toBeInTheDocument();
  expect(form.getByLabelText("What went wrong")).toHaveValue("The search does nothing");
  expect(await axeViolations(document.body)).toEqual([]);
});

test("someone who is not staff is shown the not found page", async () => {
  server.use(http.post("/v1/support/bug-reports", () => apiError(404, "not_found")));
  const { user, form } = await open();
  await user.type(form.getByLabelText("What went wrong"), "The search does nothing");
  await user.click(form.getByRole("button", { name: "Send the report" }));
  await waitFor(() => expect(screen.queryByRole("region", { name: "Report a bug or feature" })).toBeNull());
  expect(screen.getByRole("heading", { level: 1 })).not.toHaveTextContent("Support");
});
