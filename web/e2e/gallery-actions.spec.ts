// W5-R1: gallery buttons for generation cancel and retry, and per-clip
// regenerate (POST /generations/{id}/cancel, /generations/{id}/retry,
// /jobs/{id}/retry). Failures can't be forced on the real worker, so the
// button states are checked with a mocked API; one test cancels a real
// generation through the proxy. Screenshots go to ../tmp/screens/.
import { expect, test, type Page, type Route } from "@playwright/test";
import path from "node:path";
import { csrfHeaders } from "./csrf";

const SCREENS = path.resolve(__dirname, "../../tmp/screens");

async function shoot(page: Page, name: string) {
  const size = page.viewportSize()!;
  await page.screenshot({ path: `${SCREENS}/${name}-desktop.png`, fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.waitForTimeout(300);
  await page.screenshot({ path: `${SCREENS}/${name}-phone.png`, fullPage: true });
  await page.setViewportSize(size);
}

type Clip = Record<string, unknown> & { id: string; status: string };

function clip(id: string, rank: number, status: string, over: Partial<Clip> = {}): Clip {
  const ready = status === "ready";
  return {
    id,
    rank,
    status,
    start_ms: 60_000 * rank,
    end_ms: 60_000 * rank + 25_000,
    hook_text: rank === 1 ? "He did NOT see that coming" : null,
    preset: "stacked-facecam",
    revision: status === "queued" || status === "failed" ? null : 1,
    warnings: [],
    layout: null,
    error: null,
    render: ready ? { id: `rnd_${id}`, spec_revision: 1, url: `/renders/rnd_${id}/file` } : null,
    export: ready ? { id: `exp_${id}`, status: "ready", url: `/exports/exp_${id}/file` } : null,
    retry: null,
    ...over,
  };
}

function generation(state: string, clips: Clip[], errors: unknown[] = []) {
  return {
    id: "gen_mock",
    vod_id: "vod_mock",
    source_url: "https://www.twitch.tv/videos/555555555",
    mode: "manual",
    state,
    stage: state === "running" ? "render" : "done",
    counts: {
      selected: clips.length,
      ready: clips.filter((c) => c.status === "ready" || c.status === "needs_attention").length,
      warning: 0,
      failed: clips.filter((c) => c.status === "failed").length,
    },
    errors,
    retryable: errors.length > 0 && state !== "cancelled",
    profile: { id: "prf_mock", name: "Lacy", confirmed: true },
    created_at: 1_765_000_000_000,
    finished_at: null,
  };
}

/** Serve GET /generations/gen_mock(/clips) from `state()`; count polls. */
async function mockGallery(page: Page, state: () => { gen: ReturnType<typeof generation>; clips: Clip[] }) {
  const polls = { n: 0 };
  await page.route("**/api/generations/gen_mock", (route) => {
    polls.n += 1;
    return route.fulfill({ json: state().gen });
  });
  await page.route("**/api/generations/gen_mock/clips", (route) =>
    route.fulfill({ json: { generation_id: "gen_mock", clips: state().clips } }),
  );
  await page.route("**/api/renders/**", (route) => route.fulfill({ status: 404, body: "" }));
  return polls;
}

test("cancel: confirm, stop the generation, keep the ready clip", async ({ page }) => {
  let clips = [clip("clp_a", 1, "ready"), clip("clp_b", 2, "rendering"), clip("clp_c", 3, "queued")];
  let gen = generation("running", clips);
  const calls: string[] = [];
  await mockGallery(page, () => ({ gen, clips }));
  await page.route("**/api/generations/gen_mock/cancel", (route: Route) => {
    calls.push(route.request().method());
    // B's render was asked to stop and is still running: "cancelling" first.
    clips = [clip("clp_a", 1, "ready"), clip("clp_b", 2, "rendering"), clip("clp_c", 3, "cancelled")];
    gen = { ...generation("running", clips), stage: "cancelling" };
    return route.fulfill({ status: 202, json: gen });
  });

  await page.goto("/generations/gen_mock");
  const cancel = page.getByTestId("cancel-generation");
  await expect(cancel).toBeVisible();
  await expect(page.getByTestId("retry-generation")).toHaveCount(0); // nothing failed, still running
  await expect(page.getByTestId("download-all")).toHaveText("Download all (1)");
  await shoot(page, "w5r1-gallery-running");

  // Dismissing the confirm sends nothing.
  page.once("dialog", (d) => d.dismiss());
  await cancel.click();
  await page.waitForTimeout(300);
  expect(calls).toEqual([]);

  page.once("dialog", (d) => {
    expect(d.message()).toContain("Clips that are ready stay ready");
    return d.accept();
  });
  await cancel.click();
  await expect(page.locator(".summary")).toContainText("Cancelling: stopping the running step");
  await expect(page.getByTestId("cancel-generation")).toHaveCount(0); // the cancel took; no second confirm
  expect(calls).toEqual(["POST"]);
  await shoot(page, "w5r1-gallery-cancelling");

  // The worker stops B's render: the generation ends cancelled.
  clips = [clip("clp_a", 1, "ready"), clip("clp_b", 2, "cancelled"), clip("clp_c", 3, "cancelled")];
  gen = generation("cancelled", clips);
  await expect(page.getByTestId("generation-state")).toHaveText("Cancelled", { timeout: 6_000 });
  await expect(page.getByTestId("cancel-generation")).toHaveCount(0);
  await expect(page.getByTestId("retry-generation")).toHaveCount(0); // a cancelled generation is not retried
  await expect(page.getByTestId("regenerate")).toHaveCount(0);
  const cards = page.getByTestId("clip-card");
  await expect(cards.nth(0)).toHaveAttribute("data-status", "ready");
  await expect(cards.nth(0).getByTestId("download")).toBeVisible();
  await expect(cards.nth(1)).toHaveAttribute("data-status", "cancelled");
  await expect(cards.nth(1).locator(".frame")).toHaveText("No video"); // ended, not "Cancelled…"
  await expect(page.getByTestId("download-all")).toHaveText("Download all (1)");
  await shoot(page, "w5r1-gallery-cancelled");
});

test("regenerate one clip, then retry the rest of a partial generation", async ({ page }) => {
  const failedB = clip("clp_b", 2, "failed", {
    error: { stage: "render", code: "render_failed", message: "ffmpeg exited with status 1" },
    revision: 1,
    retry: { job_id: 41, stage: "render" },
  });
  const failedC = clip("clp_c", 3, "failed", {
    error: { stage: "package", code: "section_failed", message: "the section download timed out" },
    retry: { job_id: 52, stage: "package" },
  });
  const exportFailedD = clip("clp_d", 4, "ready", {
    export: { id: "exp_clp_d", status: "failed", url: null },
    retry: { job_id: 63, stage: "export" },
  });
  const errors = [
    { job_id: 41, stage: "render", clip_id: "clp_b", code: "render_failed", message: "ffmpeg exited with status 1", status: "failed" },
    { job_id: 52, stage: "package", clip_id: "clp_c", code: "section_failed", message: "timed out", status: "failed" },
    { job_id: 63, stage: "export", clip_id: "clp_d", code: "disk_full", message: "disk full", status: "failed" },
  ];
  let clips = [clip("clp_a", 1, "ready"), failedB, failedC, exportFailedD];
  let gen = generation("partial", clips, errors);
  const posts: string[] = [];
  const polls = await mockGallery(page, () => ({ gen, clips }));
  let jobRetry: (route: Route) => Promise<void> = async () => {};
  await page.route("**/api/jobs/*/retry", (route) => {
    posts.push(new URL(route.request().url()).pathname);
    return jobRetry(route);
  });
  await page.route("**/api/generations/gen_mock/retry", (route) => {
    posts.push(new URL(route.request().url()).pathname);
    clips = [clip("clp_a", 1, "ready"), clip("clp_b", 2, "rendering"), clip("clp_c", 3, "rendering"), clip("clp_d", 4, "ready")];
    gen = generation("running", clips);
    return route.fulfill({ status: 202, json: { generation_id: "gen_mock", retried: [], generation: gen } });
  });

  await page.goto("/generations/gen_mock");
  await expect(page.getByTestId("generation-state")).toHaveText("Partly done");
  await expect(page.getByTestId("cancel-generation")).toHaveCount(0);
  await expect(page.getByTestId("retry-generation")).toHaveText("Retry failed");
  const cards = page.getByTestId("clip-card");
  await expect(cards.nth(0).getByTestId("regenerate")).toHaveCount(0);
  await expect(cards.nth(1).getByTestId("regenerate")).toHaveText("Regenerate");
  await expect(cards.nth(2).getByTestId("regenerate")).toHaveText("Regenerate");
  await expect(cards.nth(3).getByTestId("regenerate")).toHaveText("Retry export");
  await shoot(page, "w5r1-gallery-partial");

  // Per-clip regenerate: only clip C's package job, and polling starts again.
  jobRetry = async (route) => {
    clips = [clip("clp_a", 1, "ready"), failedB, clip("clp_c", 3, "queued"), exportFailedD];
    gen = generation("running", clips, errors.filter((e) => e.clip_id !== "clp_c"));
    await route.fulfill({ status: 202, json: { job_id: 99, retry_of: 52 } });
  };
  const before = polls.n;
  await cards.nth(2).getByTestId("regenerate").click();
  await expect(cards.nth(2)).toHaveAttribute("data-status", "queued");
  expect(posts).toEqual(["/api/jobs/52/retry"]);
  await expect(cards.nth(2).getByTestId("regenerate")).toHaveCount(0);
  await expect(cards.nth(1).getByTestId("regenerate")).toBeVisible(); // other clips untouched
  await expect(page.getByTestId("cancel-generation")).toBeVisible(); // active again
  await expect.poll(() => polls.n, { timeout: 6_000 }).toBeGreaterThan(before + 1); // still polling
  await shoot(page, "w5r1-gallery-regenerating");

  // It settles partial again; a 409 from a stale button shows its message.
  clips = [clip("clp_a", 1, "ready"), failedB, clip("clp_c", 3, "ready"), exportFailedD];
  gen = generation("partial", clips, errors.filter((e) => e.clip_id !== "clp_c"));
  await expect(page.getByTestId("generation-state")).toHaveText("Partly done", { timeout: 6_000 });
  jobRetry = (route) =>
    route.fulfill({ status: 409, json: { code: "wrong_state", message: "job 41 is pending; only failed or interrupted jobs can be retried", retryable: false } });
  await cards.nth(1).getByTestId("regenerate").click();
  await expect(page.getByTestId("action-error")).toContainText("job 41 is pending");

  // Generation retry: everything failed goes again.
  await page.getByTestId("retry-generation").click();
  await expect(page.getByTestId("generation-state")).toHaveText("Running");
  expect(posts.at(-1)).toBe("/api/generations/gen_mock/retry");
  await expect(page.getByTestId("action-error")).toHaveCount(0);
  await expect(page.getByTestId("retry-generation")).toHaveCount(0);
  await expect(page.getByTestId("regenerate")).toHaveCount(0);
});

// The real endpoint through the /api proxy: cancel right after creating, so
// the worker has no time to finish.
test("cancel a real generation through the API proxy", async ({ page, request }) => {
  const csrf = await csrfHeaders(request);
  const res = await request.post("/api/generations", {
    headers: { ...csrf, "Idempotency-Key": `w5r1-${Date.now()}` },
    data: {
      // A new VOD each run: a VOD already ready would start transcription at
      // once, and the worker could claim it before the cancel lands.
      source_url: `https://www.twitch.tv/videos/${4_000_000_000 + (Date.now() % 1_000_000_000)}`,
      permission_confirmed: true,
      mode: "manual",
      intervals: [10_000, 20_000, 30_000].map((s) => ({ start_ms: s, end_ms: s + 6_000 })),
    },
  });
  expect(res.status()).toBe(202);
  const { generation_id } = await res.json();
  // Without the token the API refuses it (T45).
  const forged = await request.post(`/api/generations/${generation_id}/cancel`);
  expect(forged.status()).toBe(403);
  expect((await forged.json()).code).toBe("csrf_missing");
  const cancel = await request.post(`/api/generations/${generation_id}/cancel`, { headers: csrf });
  expect(cancel.status(), await cancel.text()).toBe(202);
  expect((await cancel.json()).state).toBe("cancelled");

  await page.goto(`/generations/${generation_id}`);
  await expect(page.getByTestId("generation-state")).toHaveText("Cancelled");
  await expect(page.getByTestId("cancel-generation")).toHaveCount(0);
  await expect(page.getByTestId("retry-generation")).toHaveCount(0);

  const again = await request.post(`/api/generations/${generation_id}/retry`, { headers: csrf });
  expect(again.status()).toBe(409);
  expect((await again.json()).code).toBe("wrong_state");
});
