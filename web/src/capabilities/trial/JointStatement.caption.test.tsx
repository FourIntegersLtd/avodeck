// The "send by" date rests on the pack's two periods (to sign, then to send), so its caption gives both,
// in the server's words, not the second alone.
import { screen } from "@testing-library/react";
import { expect, test } from "vitest";
import { renderAt } from "../../test/render";
import { CASE, meetingOut, serveMeeting } from "./testing";

test("the send-by date carries the server's caption for both periods", async () => {
  const send_caption = "Zz 5 working days after the conference, then Zz within 10 working days";
  serveMeeting("fixture", { meeting: meetingOut({ send_caption } as never) });
  renderAt(`/cases/${CASE}/joint-statement`);
  expect(await screen.findByText(send_caption, { exact: false })).toBeInTheDocument();
});
