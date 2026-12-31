// S28: nothing is posted on a first click, a box is checked before the code is asked (rule 10 still holds for
// the change itself), one name for the code, "Saved" after a preference, and the cancel notice goes by itself.
import { act, screen, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { apiError, http, HttpResponse, json, server, signedIn } from "../../test/api";
import { device, me } from "../../test/fixtures";
import { renderAt } from "../../test/render";

function account() {
  signedIn({ me: me({ email: "j.morgan@example.test" }) });
  server.use(http.get("/v1/me/sessions", () => json([device()])));
}

afterEach(() => vi.useRealTimers());

test("Change beside Password opens a box first and posts nothing until the link is asked for", async () => {
  account();
  let posts = 0;
  server.use(
    http.post("/v1/auth/password/forgot", () => {
      posts += 1;
      return json({ status: "sent" }, 202);
    }),
  );
  const { user } = renderAt("/account");
  await user.click(await screen.findByRole("button", { name: "Change password" }));
  expect(screen.getByText("We'll email j.morgan@example.test a link to choose a new password.")).toBeInTheDocument();
  expect(posts).toBe(0);
  await user.click(screen.getByRole("button", { name: "Send the link" }));
  expect(await screen.findByText("We've sent you a link to choose a new password.")).toBeInTheDocument();
  expect(posts).toBe(1);
  expect(screen.queryByRole("button", { name: "Send the link" })).toBeNull();
});

test.each([
  ["", "Type your new email address."],
  ["jane@", "That doesn't look like an email address."],
  ["J.Morgan@example.test", "That's already your email address."],
])("an email box holding %j is refused before the code is asked", async (typed, problem) => {
  account();
  let posts = 0;
  server.use(
    http.post("/v1/me/email-change", () => {
      posts += 1;
      return apiError(403, "step_up_required");
    }),
  );
  const { user } = renderAt("/account");
  await user.click(await screen.findByRole("button", { name: "Change email" }));
  if (typed) await user.type(screen.getByLabelText("New email address"), typed);
  await user.click(screen.getByRole("button", { name: "Send the links" }));
  expect(await screen.findByText(problem)).toBeInTheDocument();
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(posts).toBe(0);
});

test("the code is named the same way in the dialog, and the cancel notice goes away by itself", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  account();
  server.use(http.post("/v1/auth/mfa/recovery-codes", () => apiError(403, "step_up_required")));
  const { user } = renderAt("/account");
  await user.click(await screen.findByRole("button", { name: "Make new codes" }));
  const dialog = await screen.findByRole("dialog");
  expect(within(dialog).getByText("For your safety, we ask for the 6-digit code from your phone again before you make new backup codes.")).toBeInTheDocument();
  await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
  const said = "Nothing was changed. You need the 6-digit code from your phone to do this.";
  expect(await screen.findByText(said)).toBeInTheDocument();
  await act(() => vi.advanceTimersByTimeAsync(10_000));
  expect(screen.queryByText(said)).toBeNull();
});

test("a changed preference says Saved", async () => {
  account();
  server.use(
    http.get("/v1/me/notification-preferences", () =>
      json([{ organisation_id: "11111111-1111-4111-8111-111111111111", organisation_name: "Practice", organisation_kind: "personal", in_app: true, email: true, digest: false, muted_kinds: [] }]),
    ),
    http.put("/v1/me/notification-preferences", () => new HttpResponse(null, { status: 204 })),
  );
  const { user } = renderAt("/account");
  const box = await screen.findByRole("checkbox", { name: "By email" });
  expect(screen.queryByText("Saved")).toBeNull();
  await user.click(box);
  expect(await screen.findByText("Saved")).toBeInTheDocument();
});
