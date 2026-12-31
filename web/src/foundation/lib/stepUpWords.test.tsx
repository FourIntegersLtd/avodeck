// The code box says what it is for and what went wrong (N-044). Rule 10 is unchanged: nothing is sent
// again until the server accepts a code.
import { screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, test } from "vitest";
import { apiError, http, json, server } from "../../test/api";
import { renderUi } from "../../test/render";
import { api, unwrap } from "../platform-client";
import { useAskingForCode } from "./stepUp";

const CASE = "11111111-1111-4111-8111-111111111111";
const VERSION = "22222222-2222-4222-8222-222222222222";
const SIGN = "/v1/cases/:caseId/report/versions/:versionId/sign";
const SUPPORT = "/v1/cases/:caseId/support-access";
const EMPTY = "Please enter the 6-digit code from your phone.";
const WRONG = "That code didn't work. Please check your phone and try again.";

const sign = () =>
  unwrap(api.POST("/v1/cases/{case_id}/report/versions/{version_id}/sign", { params: { path: { case_id: CASE, version_id: VERSION } }, body: {} as never }));
const grant = () =>
  unwrap(api.POST("/v1/cases/{case_id}/support-access", { params: { path: { case_id: CASE } }, body: {} as never }));

function Caller({ action }: { action: () => Promise<unknown> }) {
  const [busy, setBusy] = useState(false);
  const asking = useAskingForCode();
  return (
    <button
      onClick={() => {
        setBusy(true);
        void action().finally(() => setBusy(false)).catch(() => undefined);
      }}
    >
      {busy && !asking ? "Signing…" : "Sign"}
    </button>
  );
}

function needsCode(path: string) {
  const sent: number[] = [];
  server.use(http.post(path, () => (sent.push(1), apiError(403, "step_up_required"))));
  return sent;
}

describe("the code box", () => {
  test.each(["", "12345"])("Carry on with %j in the box asks for the code and checks nothing", async (typed) => {
    const sent = needsCode(SIGN);
    let checked = 0;
    server.use(http.post("/v1/auth/mfa/verify", () => (checked++, json({ status: "signed_in" }))));
    const { user } = renderUi(<Caller action={sign} />);
    await user.click(screen.getByRole("button", { name: "Sign" }));
    const box = await screen.findByLabelText("6-digit code");
    if (typed) await user.type(box, typed);
    await user.click(screen.getByRole("button", { name: "Carry on" }));
    expect(await screen.findByText(EMPTY)).toBeInTheDocument();
    expect(screen.queryByText("Something went wrong. Please try again.")).toBeNull();
    expect([checked, sent.length]).toEqual([0, 1]);
  });

  test("a wrong code says so, keeps the box open and sends nothing again", async () => {
    const sent = needsCode(SIGN);
    server.use(http.post("/v1/auth/mfa/verify", () => apiError(400, "invalid_code")));
    const { user } = renderUi(<Caller action={sign} />);
    await user.click(screen.getByRole("button", { name: "Sign" }));
    await user.type(await screen.findByLabelText("6-digit code"), "000000");
    await user.click(screen.getByRole("button", { name: "Carry on" }));
    expect(await screen.findByText(WRONG)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Carry on" })).toBeInTheDocument();
    expect(sent).toHaveLength(1);
  });

  test.each([
    ["signing", SIGN, sign, "before you sign."],
    ["support access", SUPPORT, grant, "before you change who from support can see this case."],
  ])("names the action: %s", async (_, path, action, ending) => {
    needsCode(path);
    const { user } = renderUi(<Caller action={action} />);
    await user.click(screen.getByRole("button", { name: "Sign" }));
    expect(await screen.findByText(`For your safety, we ask for the 6-digit code from your phone again ${ending}`)).toBeInTheDocument();
  });

  test("the calling button does not claim progress until the code is accepted", async () => {
    let calls = 0;
    let finish = () => {};
    server.use(
      http.post(SIGN, async () => {
        if (++calls === 1) return apiError(403, "step_up_required");
        await new Promise<void>((resolve) => (finish = resolve));
        return json({});
      }),
      http.post("/v1/auth/mfa/verify", () => json({ status: "signed_in" })),
    );
    const { user } = renderUi(<Caller action={sign} />);
    await user.click(screen.getByRole("button", { name: "Sign" }));
    await user.type(await screen.findByLabelText("6-digit code"), "123456");
    expect(screen.queryByText("Signing…")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Carry on" }));
    expect(await screen.findByText("Signing…")).toBeInTheDocument();
    finish();
    await waitFor(() => expect(screen.queryByText("Signing…")).toBeNull());
  });
});

// Deleting and keeping share one address: the box names what is being asked for.
describe("the code box on how long a case is kept", () => {
  test.each([
    ["delete_now", "before you delete this case."],
    ["keep_default", "before you change how long this case is kept."],
  ] as const)("a %s call reads '%s'", async (policy, ending) => {
    server.use(http.put("/v1/cases/:caseId/retention", () => apiError(403, "step_up_required")));
    const keep = () => unwrap(api.PUT("/v1/cases/{case_id}/retention", { params: { path: { case_id: CASE } }, body: { policy } }));
    const { user } = renderUi(<Caller action={keep} />);
    await user.click(screen.getByRole("button", { name: "Sign" }));
    expect(await screen.findByText(`For your safety, we ask for the 6-digit code from your phone again ${ending}`)).toBeInTheDocument();
  });
});
