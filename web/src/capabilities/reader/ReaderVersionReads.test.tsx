// P1b, version-bound reads (ninth review 3.2, row u): the reader sends the version of the picture it showed,
// reloads a changed page, and fetches a picture again when the server says it was never shown.
import { screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { forgetPages, pageImage, peekPage } from "../../foundation/lib/pageImageCache";
import { api } from "../../foundation/platform-client";
import { fixturePack, launchPack } from "../../test/fixtures";
import { renderAt } from "../../test/render";
import { server } from "../../test/server";
import { CASE_ID, pageDetail } from "./testData";
import { mockReader, PAGE_VERSION } from "./testing";
import "./index";

beforeEach(() => {
  forgetPages();
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:page"), revokeObjectURL: vi.fn() }));
});

const PATH = `/cases/${CASE_ID}/read/118`;
const C = `/v1/cases/${CASE_ID}`;
const OLD = "00000000-0000-4000-8000-00000000aaaa";
const OTHER = "00000000-0000-4000-8000-00000000cccc";
const NEW = "00000000-0000-4000-8000-00000000bbbb";

/** Each full-size fetch serves the next version in `served`; each read gets the next answer in `answers`. */
function serve(served: string[], answers: Array<() => Response>) {
  const seen = { images: 0, reads: [] as Array<Record<string, unknown>> };
  server.use(
    http.get(`${C}/pages/:n/image`, ({ request }) => {
      const small = new URL(request.url).searchParams.get("size") === "small";
      const version = served[Math.min(seen.images, served.length - 1)]!;
      if (!small) seen.images += 1;
      return new HttpResponse(new Uint8Array([255, 216, 255]), {
        headers: { "content-type": "image/jpeg", ...(small ? {} : { etag: `"${version}"`, "x-avodeck-page-version": version }) },
      });
    }),
    http.post(`${C}/pages/:n/read`, async ({ request }) => {
      seen.reads.push((await request.json()) as Record<string, unknown>);
      return answers[Math.min(seen.reads.length - 1, answers.length - 1)]!();
    }),
  );
  return seen;
}

const done = (page_changed: boolean) => () =>
  HttpResponse.json({ page_no: 118, read: true, first_read_at: "2026-10-18T10:00:00Z", page_changed });
const notShown = () => HttpResponse.json({ error: { code: "not_shown", message: "no" } }, { status: 409 });

describe.each([
  { name: "launch packs", pack: launchPack },
  { name: "fixture packs", pack: fixturePack },
])("Version-bound reads under the $name", ({ pack }) => {
  const picture = () => waitFor(() => expect(screen.getByRole("img", { name: "Page 118" })).toHaveAttribute("src", expect.stringMatching(/^blob:/)));

  test("the read carries the version of the picture that was shown", async () => {
    mockReader(pack);
    const seen = serve([OLD], [done(false)]);
    const { user } = renderAt(PATH);
    await picture();
    await user.click(await screen.findByRole("button", { name: "I've read this page" }));
    await waitFor(() => expect(seen.reads).toHaveLength(1));
    expect(seen.reads[0]!.source_version_id).toBe(OLD);
  });

  test("a changed page is fetched again, says so, and stays unread", async () => {
    const api = mockReader(pack);
    const seen = serve([OLD, NEW], [done(true), done(false)]);
    const { user } = renderAt(PATH);
    await picture();
    await user.click(await screen.findByRole("button", { name: "I've read this page" }));
    expect(await screen.findByText("This page has changed since you opened it. Here is the new picture. Please read it again.")).toBeVisible();
    await waitFor(() => expect(seen.images).toBe(2));
    expect(api.factRequests).toBe(0);
    await picture();
    await user.click(screen.getByRole("button", { name: "I've read this page" }));
    await waitFor(() => expect(seen.reads).toHaveLength(2));
    expect(seen.reads[1]!.source_version_id).toBe(NEW);
  });

  test("a page the server has not shown says so and the picture is fetched again", async () => {
    const api = mockReader(pack);
    const seen = serve([OLD, NEW], [notShown, done(false)]);
    const { user } = renderAt(PATH);
    await picture();
    await user.click(await screen.findByRole("button", { name: "I've read this page" }));
    expect(await screen.findByText("This page has not been shown to you yet. We are fetching the picture again.")).toBeVisible();
    await waitFor(() => expect(seen.images).toBe(2));
    expect(api.factRequests).toBe(0);
    expect(screen.getByRole("button", { name: "I've read this page" })).toBeVisible();
  });

  test("pressed while the picture is on its way, the read waits for it and names it", async () => {
    let arrive = () => {};
    mockReader(pack, { holdImage: new Promise<void>((resolve) => (arrive = resolve)) });
    const reads: Array<Record<string, unknown>> = [];
    server.use(
      http.post(`${C}/pages/:n/read`, async ({ request }) => {
        reads.push((await request.json()) as Record<string, unknown>);
        return done(false)();
      }),
    );
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: "I've read this page" }));
    expect(reads).toHaveLength(0);
    arrive();
    await waitFor(() => expect(reads).toHaveLength(1));
    expect(reads[0]!.source_version_id).toBe(PAGE_VERSION);
  });

  test("a page left before its picture came is not read, and its picture is kept", async () => {
    let arrive = () => {};
    const held = new Promise<void>((resolve) => (arrive = resolve));
    mockReader(pack);
    const images: string[] = [];
    const reads: string[] = [];
    server.use(
      http.get(`${C}/pages/:n/image`, async ({ params, request }) => {
        if (new URL(request.url).searchParams.get("size") !== "small") {
          images.push(String(params.n));
          if (params.n === "118") await held;
        }
        return new HttpResponse(new Uint8Array([255, 216, 255]), { headers: { "content-type": "image/jpeg", etag: `"${OLD}"` } });
      }),
      http.post(`${C}/pages/:n/read`, ({ params }) => {
        reads.push(String(params.n));
        return done(false)();
      }),
    );
    const { user } = renderAt(PATH);
    await user.click(await screen.findByRole("button", { name: "I've read this page" }));
    await user.click(screen.getByRole("button", { name: "Page after" }));
    await waitFor(() => expect(screen.getByRole("img", { name: "Page 119" })).toHaveAttribute("src", expect.stringMatching(/^blob:/)));
    arrive();
    await pageImage(CASE_ID, 118);
    await new Promise((resolve) => setTimeout(resolve, 50)); // long enough for a read to be sent, if one were
    expect(reads).toEqual([]);
    expect(peekPage(CASE_ID, 118)).not.toBeNull();
    expect(images.filter((n) => n === "118")).toHaveLength(1);
  });

  test("the read names the picture on the screen, not a newer one another screen fetched", async () => {
    mockReader(pack);
    const seen = serve([OLD, OTHER, NEW], [done(true)]); // 118, 119, then 118 again from another screen
    const { user } = renderAt(PATH);
    await picture();
    await user.click(await screen.findByRole("button", { name: "Page after" }));
    await waitFor(() => expect(screen.getByRole("img", { name: "Page 119" })).toHaveAttribute("src", expect.stringMatching(/^blob:/)));
    await api.GET("/v1/cases/{case_id}/pages/{page_no}/image", { params: { path: { case_id: CASE_ID, page_no: 118 } }, parseAs: "blob" });
    await user.click(screen.getByRole("button", { name: "Page before" }));
    await picture(); // the one kept from before
    expect(seen.images).toBe(3);
    await user.click(await screen.findByRole("button", { name: "I've read this page" }));
    await waitFor(() => expect(seen.reads).toHaveLength(1));
    expect(seen.reads[0]!.source_version_id).toBe(OLD);
  });

  test("a page read before whose picture changed since is locked again and can be read again", async () => {
    mockReader(pack);
    const seen = serve([NEW], [done(false)]);
    server.use(
      http.get(`${C}/pages/118`, () => HttpResponse.json(pageDetail(118, { read: true }))),
      http.get(`${C}/pages/118/facts`, () => HttpResponse.json({ error: { code: "blind_read", message: "no" } }, { status: 423 })),
    );
    const { user } = renderAt(PATH);
    await picture();
    await user.click(await screen.findByRole("button", { name: "I've read this page" }));
    await waitFor(() => expect(seen.reads).toHaveLength(1));
    expect(seen.reads[0]!.source_version_id).toBe(NEW);
  });

  test("a page with no words to suggest from stays read once it is, and the keys go on", async () => {
    mockReader(pack);
    const seen = serve([NEW], [done(false)]);
    server.use(http.get(`${C}/pages/118/facts`, () => HttpResponse.json({ error: { code: "blind_read", message: "no" } }, { status: 423 })));
    const { user, router } = renderAt(PATH);
    await picture();
    await user.click(await screen.findByRole("button", { name: "I've read this page" }));
    await waitFor(() => expect(seen.reads).toHaveLength(1));
    await waitFor(() => expect(screen.queryByRole("button", { name: "I've read this page" })).not.toBeInTheDocument());
    await user.keyboard("j");
    await waitFor(() => expect(router.state.location.pathname).toBe(`/cases/${CASE_ID}/read/119`));
  });
});
