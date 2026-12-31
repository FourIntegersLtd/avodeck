// Page pictures are kept in memory only, and let go when they are another person's or out of date.
import { beforeEach, expect, test, vi } from "vitest";
import { http, HttpResponse, server } from "../../test/api";
import { forgetPage, forgetPages, pageImage, smallPageImage } from "./pageImageCache";
import { claimResourceCache } from "./resourceCache";

let asked: string[] = [];

beforeEach(async () => {
  forgetPages();
  await Promise.resolve();
  asked = [];
  let made = 0;
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => `blob:page-${++made}`), revokeObjectURL: vi.fn() }));
  server.use(
    http.get("/v1/cases/:caseId/pages/:pageNo/image", ({ request }) => {
      asked.push(new URL(request.url).searchParams.get("size") ?? "full");
      return new HttpResponse(new Uint8Array([1]), { headers: { "content-type": "image/jpeg" } });
    }),
  );
});

test("a page that changed is asked for again, in the strip too", async () => {
  const small = await smallPageImage("c1", 1);
  await pageImage("c1", 1);
  forgetPage("c1", 1);
  await vi.waitFor(() => expect(URL.revokeObjectURL).toHaveBeenCalledWith(small));
  await smallPageImage("c1", 1);
  await pageImage("c1", 1);
  expect(asked).toEqual(["small", "full", "small", "full"]);
});

test("a different person on this tab is not left the last one's pictures", async () => {
  claimResourceCache("person-a");
  const full = await pageImage("c1", 1);
  const small = await smallPageImage("c1", 1);
  claimResourceCache("person-a");
  await pageImage("c1", 1);
  expect(asked).toEqual(["full", "small"]);
  claimResourceCache("person-b");
  await vi.waitFor(() => expect(URL.revokeObjectURL).toHaveBeenCalledWith(full));
  expect(URL.revokeObjectURL).toHaveBeenCalledWith(small);
  await pageImage("c1", 1);
  expect(asked).toEqual(["full", "small", "full"]);
});
