// The parts slices had copied: "add the records first", a list of page links, and a note to send or copy.
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, test, vi } from "vitest";
import { mail, mailtoLink } from "../lib/mail";
import { registerScreen, screenPath } from "../lib/screens";
import { NoRecordsYet, PageLinks, SendOrCopy } from ".";

const show = (ui: React.ReactNode) => render(<MemoryRouter>{ui}</MemoryRouter>);

// A slice registers the screen in the app.
registerScreen("add_papers", ({ caseId }) => `/cases/${caseId}/papers/add`);

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

test("a case with no records says to add them, and links there when this person may", () => {
  show(<NoRecordsYet caseId="c1" actions={["case.upload"]} />);
  expect(screen.getByRole("heading", { level: 1, name: "Add the records first" })).toBeInTheDocument();
  expect(screen.getByText("You haven't added the patient's records yet.")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Add the patient's records" })).toHaveAttribute("href", screenPath("add_papers", { caseId: "c1" }));
});

test("someone who may not upload gets no link, and a screen can give its own words and heading level", () => {
  show(<NoRecordsYet caseId="c1" actions={["case.read"]} title="Nothing yet" level={3} />);
  expect(screen.getByRole("heading", { level: 3, name: "Nothing yet" })).toBeInTheDocument();
  expect(screen.queryByRole("link")).toBeNull();
});

test("page links open each page in the reader", () => {
  show(<PageLinks caseId="c1" pages={[4, 12]} title="Look at these" label={(page) => `Open page ${page}`} />);
  expect(screen.getByText("Look at these")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Open page 12" })).toHaveAttribute("href", "/cases/c1/read/12");
});

test("no pages, nothing shown", () => {
  const { container } = show(<PageLinks caseId="c1" pages={[]} title="Look at these" />);
  expect(container).toBeEmptyDOMElement();
});

test("a mail link encodes the words and skips missing addresses", () => {
  expect(mailtoLink(["a@b.co", null, "c@d.co"], "A & B", "one\ntwo")).toBe("mailto:a@b.co,c@d.co?subject=A%20%26%20B&body=one%0Atwo");
});

test("sending opens the person's own email program", () => {
  const open = vi.spyOn(mail, "open").mockImplementation(() => undefined);
  show(<SendOrCopy to={["a@b.co"]} subject="S" body="B" />);
  fireEvent.click(screen.getByRole("button", { name: "Open in my email" }));
  expect(open).toHaveBeenCalledWith("mailto:a@b.co?subject=S&body=B");
});

test("copying puts the subject and words on the clipboard and says so", async () => {
  const writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal("navigator", { clipboard: { writeText } });
  show(<SendOrCopy subject="S" body="B" />);
  fireEvent.click(screen.getByRole("button", { name: "Copy the words" }));
  expect(await screen.findByText("Copied.")).toBeInTheDocument();
  expect(writeText).toHaveBeenCalledWith("S\n\nB");
});

test("a copy that fails says so", async () => {
  vi.stubGlobal("navigator", { clipboard: { writeText: vi.fn().mockRejectedValue(new Error("denied")) } });
  show(<SendOrCopy subject="S" body="B" />);
  fireEvent.click(screen.getByRole("button", { name: "Copy the words" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Copying did not work. Select the words and copy them yourself.");
  expect(screen.queryByText("Copied.")).toBeNull();
});
