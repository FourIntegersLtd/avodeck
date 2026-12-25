// The case frame: slices' case routes render inside it, get the case and its pack from it, and the
// pack step that holds the route's screen key is marked as the current step (rule 11: steps from packs).
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { afterEach, describe, expect, test, vi } from "vitest";
import { useCaseFrame } from "../foundation/lib/caseFrame";
import { registerScreen, resetScreens } from "../foundation/lib/screens";
import { apiError, http, json, server, signedIn } from "../test/api";
import { renderAt } from "../test/render";
import { CASE_A, fixturePack, launchPack, PERSONAL_ORG, PERSON_ID, type Schemas } from "../test/fixtures";
import { AppProviders } from "./AppProviders";
import { CaseLayout } from "./CaseLayout";

const theCase: Schemas["Case"] = {
  id: CASE_A,
  organisation_id: PERSONAL_ORG,
  named_expert_id: PERSON_ID,
  jurisdiction: "gb-eaw",
  case_type: "clin-neg-breach",
  specialty: "general-practice",
  expert_role: "single",
  label: "Mrs A",
  party_role: "other_side",
  instructing_party_type: null,
  court_track: null,
  due_date: "2026-11-30",
  status: "open",
  on_hold: false,
  created_at: "2026-10-01T09:00:00Z",
  updated_at: "2026-10-01T09:00:00Z",
  allowed_actions: ["case.view_content"],
} as Schemas["Case"];

function Probe() {
  const { item, pack } = useCaseFrame();
  return <p data-testid="probe">{`${item.label}|${pack.locale}`}</p>;
}

function renderCase(path: string, screenKey: string) {
  const router = createMemoryRouter(
    [{ path: "/cases/:caseId", element: <CaseLayout />, children: [{ path: "probe", handle: { screen: screenKey }, element: <Probe /> }] }],
    { initialEntries: [path] },
  );
  return render(
    <AppProviders>
      <RouterProvider router={router} />
    </AppProviders>,
  );
}

describe.each([
  { name: "launch packs", pack: launchPack },
  { name: "fixture packs", pack: fixturePack },
])("under the $name", ({ pack }) => {
  const steps = pack.workflow_steps as Array<{ key: string; screens?: string[] }>;
  const last = steps[steps.length - 1]!;

  test("a child route renders in the frame with the case and pack, and its step is current", async () => {
    signedIn({ pack });
    server.use(http.get(`/v1/cases/${CASE_A}`, () => json(theCase)));
    const screenKey = last.screens?.[0] ?? "probe";
    renderCase(`/cases/${CASE_A}/probe`, screenKey);
    expect(await screen.findByTestId("probe")).toHaveTextContent(`Mrs A|${pack.locale}`);
    expect(screen.queryByText("This part of the case is not ready yet.")).toBeNull();
    const current = screen.getAllByRole("listitem").find((li) => li.getAttribute("aria-current") === "step");
    expect(current).toBeDefined();
    expect(screen.getAllByRole("listitem").indexOf(current!)).toBe(steps.length - 1);
  });

  test("a screen key no step holds marks no step", async () => {
    signedIn({ pack });
    server.use(http.get(`/v1/cases/${CASE_A}`, () => json(theCase)));
    renderCase(`/cases/${CASE_A}/probe`, "no_such_screen");
    await screen.findByTestId("probe");
    expect(screen.getAllByRole("listitem").some((li) => li.hasAttribute("aria-current"))).toBe(false);
  });
});

describe.each([
  { name: "launch packs", pack: launchPack },
  { name: "fixture packs", pack: fixturePack },
])("time on case screens under the $name", ({ pack }) => {
  afterEach(() => vi.useRealTimers());
  const steps = pack.workflow_steps as Array<{ key: string; screens?: string[] }>;

  async function beatsFor(screenKey: string): Promise<unknown[]> {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const bodies: unknown[] = [];
    signedIn({ pack });
    server.use(
      http.get(`/v1/cases/${CASE_A}`, () => json(theCase)),
      http.post(`/v1/cases/${CASE_A}/time/heartbeat`, async ({ request }) => (bodies.push(await request.json()), json({ counted: true, stage: steps[0]!.key }))),
    );
    renderCase(`/cases/${CASE_A}/probe`, screenKey);
    await screen.findByTestId("probe");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000);
    });
    return bodies;
  }

  test("a screen a pack step holds sends its screen key every 30 seconds", async () => {
    const screenKey = steps[steps.length - 1]!.screens![0]!;
    const bodies = await beatsFor(screenKey);
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({ screen: screenKey, visible: true });
  });

  test("a screen no step holds sends nothing", async () => {
    const bodies = await beatsFor("no_such_screen");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000);
    });
    expect(bodies).toEqual([]);
  });
});

describe("the case bar is one bar", () => {
  afterEach(() => resetScreens());

  test("logo, divider, case name, case type and due date, step links and the avatar are in one banner", async () => {
    const steps = launchPack.workflow_steps as Array<{ key: string; screens?: string[] }>;
    registerScreen(steps[1]!.screens![0]!, ({ caseId }) => `/cases/${caseId}/read-here`);
    signedIn();
    server.use(http.get(`/v1/cases/${CASE_A}`, () => json(theCase)));
    renderAt(`/cases/${CASE_A}`);
    const bar = await screen.findByRole("banner");
    expect(await within(bar).findByRole("heading", { level: 1, name: "Mrs A" })).toBeInTheDocument();
    expect(screen.getAllByRole("banner")).toHaveLength(1);
    expect(within(bar).getByRole("link", { name: "Avodeck home page" })).toBeInTheDocument();
    expect(bar.querySelector(".av-case-bar__divider")).not.toBeNull();
    expect(bar).toHaveTextContent(/due 30 Nov/);
    const nav = within(bar).getByRole("navigation", { name: "Steps for this case" });
    expect(within(nav).getAllByRole("listitem")).toHaveLength(steps.length);
    expect(within(bar).queryByRole("navigation", { name: "Main" })).toBeNull();
    expect(within(bar).getByRole("link", { name: "Account" })).toHaveAttribute("href", "/account");
  });

  test("each step is a link to the first registered screen of that step, and a plain pill when none is", async () => {
    const steps = launchPack.workflow_steps as Array<{ key: string; screens?: string[] }>;
    registerScreen(steps[1]!.screens![1]!, ({ caseId }) => `/cases/${caseId}/second`);
    signedIn();
    server.use(http.get(`/v1/cases/${CASE_A}`, () => json(theCase)));
    renderAt(`/cases/${CASE_A}`);
    const nav = await screen.findByRole("navigation", { name: "Steps for this case" });
    expect(within(nav).getByRole("link", { name: /Read/ })).toHaveAttribute("href", `/cases/${CASE_A}/second`);
    expect(within(nav).getAllByRole("link")).toHaveLength(1);
  });
});

describe("the case home", () => {
  afterEach(() => resetScreens());

  function homeRouter() {
    return createMemoryRouter(
      [{ path: "/cases/:caseId", element: <CaseLayout />, children: [{ path: "home", handle: { screen: "case_home" }, element: <p>Home screen</p> }] }],
      { initialEntries: [`/cases/${CASE_A}`] },
    );
  }

  test("opening a case lands on its home when a slice registers one", async () => {
    registerScreen("case_home", ({ caseId }) => `/cases/${caseId}/home`);
    signedIn();
    server.use(http.get(`/v1/cases/${CASE_A}`, () => json({ ...theCase, stage: "read" })));
    const router = homeRouter();
    render(
      <AppProviders>
        <RouterProvider router={router} />
      </AppProviders>,
    );
    expect(await screen.findByText("Home screen")).toBeInTheDocument();
    expect(router.state.location.pathname).toBe(`/cases/${CASE_A}/home`);
  });

  test("the case name in the bar links to the home", async () => {
    registerScreen("case_home", ({ caseId }) => `/cases/${caseId}/home`);
    signedIn();
    server.use(http.get(`/v1/cases/${CASE_A}`, () => json(theCase)));
    const router = homeRouter();
    render(
      <AppProviders>
        <RouterProvider router={router} />
      </AppProviders>,
    );
    await screen.findByText("Home screen");
    const bar = await screen.findByRole("banner");
    expect(await within(bar).findByRole("link", { name: "Mrs A" })).toHaveAttribute("href", `/cases/${CASE_A}/home`);
  });

  test("the case name is plain text when no slice registers a home", async () => {
    signedIn();
    server.use(http.get(`/v1/cases/${CASE_A}`, () => json(theCase)));
    renderAt(`/cases/${CASE_A}`);
    const bar = await screen.findByRole("banner");
    expect(await within(bar).findByRole("heading", { level: 1, name: "Mrs A" })).toBeInTheDocument();
    expect(within(bar).queryByRole("link", { name: "Mrs A" })).toBeNull();
  });
});

describe.each([
  { name: "launch packs", pack: launchPack },
  { name: "fixture packs", pack: fixturePack },
])("the step's screens row in the frame under the $name", ({ pack }) => {
  afterEach(() => resetScreens());
  const steps = pack.workflow_steps as Array<{ key: string; screens?: string[] }>;
  const step = steps.find((s) => (s.screens ?? []).length >= 3)!;
  const screens = step.screens!;

  test("shows the current route's step screens, current one marked, others linked", async () => {
    for (const key of screens) registerScreen(key, ({ caseId }) => `/cases/${caseId}/s-${key}`);
    signedIn({ pack });
    server.use(
      http.get(`/v1/cases/${CASE_A}`, () => json(theCase)),
      // Every screen of the step has a tab only when each has something to show (U-059: Issues needs focused review).
      http.get(`/v1/cases/${CASE_A}/focus-choice`, () => json({ available: true, case_choice: true, account_default: false, on: true })),
    );
    const router = createMemoryRouter(
      [{ path: "/cases/:caseId", element: <CaseLayout />, children: screens.map((k) => ({ path: `s-${k}`, handle: { screen: k }, element: <p>{`Screen ${k}`}</p> })) }],
      { initialEntries: [`/cases/${CASE_A}/s-${screens[1]}`] },
    );
    render(
      <AppProviders>
        <RouterProvider router={router} />
      </AppProviders>,
    );
    await screen.findByText(`Screen ${screens[1]}`);
    const row = await screen.findByRole("navigation", { name: "Screens in this step" });
    const links = within(row).getAllByRole("link");
    expect(links).toHaveLength(screens.length);
    expect(links[1]).toHaveAttribute("aria-current", "page");
    expect(links[0]).toHaveAttribute("href", `/cases/${CASE_A}/s-${screens[0]}`);
  });
});

test.each([
  { on: false, links: 0 },
  { on: true, links: 1 },
])("the Issues tab shows only when there are issues to show (on: $on)", async ({ on, links }) => {
  for (const key of ["new_case", "issues", "conflicts"]) registerScreen(key, ({ caseId }) => `/cases/${caseId}/${key}`);
  signedIn({ pack: launchPack });
  let asked = false;
  server.use(
    http.get(`/v1/cases/${CASE_A}`, () => json(theCase)),
    http.get(`/v1/cases/${CASE_A}/focus-choice`, () => {
      asked = true;
      return json({ available: true, case_choice: on, account_default: false, on });
    }),
  );
  renderCase(`/cases/${CASE_A}/probe`, "new_case");
  const row = await screen.findByRole("navigation", { name: "Screens in this step" });
  await waitFor(() => expect(asked).toBe(true));
  await waitFor(() => expect(within(row).queryAllByRole("link", { name: /Issues/ })).toHaveLength(links));
});

describe.each([
  { name: "launch packs", pack: launchPack },
  { name: "fixture packs", pack: fixturePack },
])("the issues and their dates from every step under the $name (FR-15)", ({ pack }) => {
  afterEach(() => resetScreens());
  const link = "Go to Issues and the dates you will read in full";
  // The issues screen sits in one pack step; these packs may or may not have it, so the test puts it in the first.
  const steps = (pack.workflow_steps as Array<{ key: string; screens?: string[] }>).map((s, i) => ({
    ...s,
    screens: [...(s.screens ?? []).filter((k) => k !== "issues"), ...(i === 0 ? ["issues"] : [])],
  }));

  async function openStep(at: string, on: boolean) {
    registerScreen("issues", ({ caseId }) => `/cases/${caseId}/issues`);
    signedIn({ pack: { ...pack, workflow_steps: steps } as typeof pack });
    const asked = vi.fn();
    server.use(
      http.get(`/v1/cases/${CASE_A}`, () => json(theCase)),
      http.get(`/v1/cases/${CASE_A}/focus-choice`, () => {
        asked();
        return json({ available: true, case_choice: on, account_default: false, on });
      }),
    );
    renderCase(`/cases/${CASE_A}/probe`, at);
    await screen.findByTestId("probe");
    await waitFor(() => expect(asked).toHaveBeenCalled());
  }

  test.each(steps.filter((s) => s.screens.length > 0).map((s) => ({ key: s.key, at: s.screens[0]! })))("focus on: listed once from $key", async ({ at }) => {
    await openStep(at, true);
    // The reader keeps its menu behind the Steps button.
    const menu = screen.queryByRole("button", { name: "Steps" });
    if (menu) await userEvent.setup().click(menu);
    expect(await screen.findAllByRole("link", { name: link })).toHaveLength(1);
    expect(screen.getByRole("link", { name: link })).toHaveAttribute("href", `/cases/${CASE_A}/issues`);
  });

  test("focus off: listed from no step", async () => {
    await openStep(steps[1]!.screens[0]!, false);
    expect(screen.queryByRole("link", { name: link })).toBeNull();
  });
});

describe("a case address that does not exist (N-028)", () => {
  async function open(status: number, code: string) {
    signedIn({ pack: fixturePack });
    server.use(
      http.get(`/v1/cases/${CASE_A}`, () => apiError(status, code)),
      http.get(`/v1/cases/${CASE_A}/pack`, () => apiError(status, code)),
    );
    renderCase(`/cases/${CASE_A}/probe`, "no_such_screen");
  }

  test.each([
    [404, "not_found"],
    [422, "invalid"],
  ])("%i says the case cannot be found and offers Your cases, not a retry", async (status, code) => {
    await open(status, code);
    const said = await screen.findByText("We can't find that case.");
    // in the message itself, not only the bar above it
    expect(within(said.closest(".av-notice") as HTMLElement).getByRole("link", { name: "Your cases" })).toHaveAttribute("href", "/cases");
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  });

  test("any other failure still offers to try again", async () => {
    await open(500, "server_error");
    expect(await screen.findByRole("button", { name: "Try again" })).toBeInTheDocument();
    expect(screen.queryByText("We can't find that case.")).toBeNull();
  });
});
