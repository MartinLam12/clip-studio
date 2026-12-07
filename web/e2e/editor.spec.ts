// W5-E2: the clip editor /clips/[id]: trim, caption words, hook text, preset,
// revision history with revert, and T39's stale save (409, edits kept in the
// form). The backend is tests/e2e_server.py (60 s facecam fixture, fake ASR
// with a word every 400 ms, real renderer). Screenshots go to ../tmp/screens/.
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import path from "node:path";
import { csrfHeaders } from "./csrf";

const SCREENS = path.resolve(__dirname, "../../tmp/screens");
const VOD_URL = "https://www.twitch.tv/videos/333333333";
// The fixture's facecam: 400x300 at 1490,760 of 1920x1080.
const FACE = { x: 1490 / 1920, y: 760 / 1080, w: 400 / 1920, h: 300 / 1080 };
const GAME = { x: 0.245, y: 0, w: 0.51, h: 1 };

type Spec = {
  revision: number;
  preset: { id: string };
  segments: { source_in_ms: number; source_out_ms: number }[];
  layers: { id: string }[];
  captions: { words: { text: string; start_offset_ms: number }[] };
  overlays: { kind: string; text: string; end_ms: number }[];
};
type Detail = { current_revision: number; spec: Spec; ready_render: { id: string; spec_revision: number } | null };

async function shoot(page: Page, name: string) {
  const size = page.viewportSize()!;
  await page.screenshot({ path: `${SCREENS}/${name}-desktop.png`, fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.waitForTimeout(300);
  await page.screenshot({ path: `${SCREENS}/${name}-phone.png`, fullPage: true });
  await page.setViewportSize(size);
}

async function api<T>(request: APIRequestContext, p: string): Promise<T> {
  const res = await request.get(`/api${p}`);
  expect(res.ok(), `${p}: ${res.status()}`).toBeTruthy();
  return (await res.json()) as T;
}

test("editor: trim, words, hook, preset, stale save, revert", async ({ page, request }) => {
  // A confirmed stacked-facecam profile, so every preset can be offered.
  const csrf = await csrfHeaders(request);
  const profile = await (
    await request.post("/api/profiles", {
      headers: csrf,
      data: { name: "Editor Test", face_rect: FACE, game_rect: GAME, source_width: 1920, source_height: 1080, default_preset: "stacked-facecam", confirmed: true, rights_confirmed: true },
    })
  ).json();
  const created = await request.post("/api/generations", {
    headers: { ...csrf, "Idempotency-Key": "w5e2-e2e" },
    data: {
      source_url: VOD_URL,
      permission_confirmed: true,
      mode: "manual",
      intervals: [{ start_ms: 3_000, end_ms: 9_000, hook_text: "Edit me" }],
      overrides: { profile_id: profile.id },
    },
  });
  expect(created.status(), await created.text()).toBe(202);
  const { generation_id: genId } = await created.json();

  await page.goto(`/generations/${genId}`);
  await expect(page.getByTestId("generation-state")).toHaveText("Completed", { timeout: 200_000 });
  await page.getByTestId("edit-clip").first().click();
  await page.waitForURL(/\/clips\/[^/]+$/);
  const clipId = new URL(page.url()).pathname.split("/").pop()!;

  const rev1 = await api<Detail>(request, `/clips/${clipId}`);
  expect(rev1.current_revision).toBe(1);
  expect(rev1.spec.preset.id).toBe("stacked-facecam");
  const rev1Render = rev1.ready_render!.id;
  const [seg] = rev1.spec.segments;

  await expect(page.getByTestId("current-revision")).toHaveText("Revision 1");
  await expect(page.getByLabel("Start", { exact: true })).toHaveValue(fmt(seg.source_in_ms));
  await expect(page.getByLabel("End", { exact: true })).toHaveValue(fmt(seg.source_out_ms));
  await expect(page.locator("#hook")).toHaveValue("Edit me");
  await expect(page.getByRole("radio", { name: /Stacked facecam/ })).toBeChecked();
  // A stacked layout's 4:3 facecam box is not offered as a full-frame talking head.
  await expect(page.getByRole("radio", { name: /Talking head/ })).toBeDisabled();
  await expect(page.getByRole("radio", { name: /Blurred safe fit/ })).toBeEnabled();
  await expect(page.getByTestId("save")).toBeDisabled(); // nothing changed yet
  await expect(page.getByTestId("player")).toHaveAttribute("src", `/api/renders/${rev1Render}/file`);
  await expect(page.getByTestId("revision")).toHaveCount(1);
  await shoot(page, "w5e2-editor");

  // Client-side checks name the problem and send nothing.
  await page.getByLabel("End", { exact: true }).fill(fmt(seg.source_in_ms - 1_000));
  await page.getByTestId("save").click();
  await expect(page.getByTestId("form-errors")).toContainText("The end must be after the start");
  await page.getByLabel("End", { exact: true }).fill(fmt(seg.source_out_ms));
  await page.locator("#hook").fill("x".repeat(41));
  await expect(page.getByText("41/40 characters")).toBeVisible();
  await page.getByTestId("save").click();
  await expect(page.getByTestId("form-errors")).toContainText("The hook is 41 characters");
  expect((await api<Detail>(request, `/clips/${clipId}`)).current_revision).toBe(1);

  // The edits: trim 1 s off the start (with the nudge button twice), a word, the hook, the preset.
  await page.getByRole("button", { name: "start 0.5 s later" }).click();
  await page.getByRole("button", { name: "start 0.5 s later" }).click();
  await expect(page.getByLabel("Start", { exact: true })).toHaveValue(fmt(seg.source_in_ms + 1_000));
  await expect(page.getByTestId("trim-length")).toHaveText("Length 5.0 s");
  const firstWord = page.getByTestId("words").locator("input").first();
  await firstWord.fill("WAIT");
  await page.locator("#hook").fill("Edited {hook}");
  await page.getByRole("radio", { name: /Blurred safe fit/ }).check();
  await expect(page.getByTestId("save")).toBeEnabled();

  // T39: another tab saves revision 2 first.
  const other = { ...rev1.spec, overlays: rev1.spec.overlays.map((o) => ({ ...o, text: "Other tab" })) };
  const otherRes = await request.post(`/api/clips/${clipId}/specs`, { headers: csrf, data: { base_revision: 1, spec: other } });
  expect(otherRes.status()).toBe(202);

  await page.getByTestId("save").click();
  await expect(page.getByTestId("stale")).toContainText("Revision 2 was saved while you were editing revision 1");
  // Every edit is still in the form.
  await expect(page.getByLabel("Start", { exact: true })).toHaveValue(fmt(seg.source_in_ms + 1_000));
  await expect(firstWord).toHaveValue("WAIT");
  await expect(page.locator("#hook")).toHaveValue("Edited {hook}");
  await expect(page.getByRole("radio", { name: /Blurred safe fit/ })).toBeChecked();
  expect((await api<Detail>(request, `/clips/${clipId}`)).current_revision).toBe(2);
  await shoot(page, "w5e2-editor-stale");

  // Save them on top of revision 2.
  await page.getByRole("button", { name: "Save mine as revision 3" }).click();
  await expect(page.getByTestId("saved")).toContainText("Saved as revision 3");
  await expect(page.getByTestId("current-revision")).toHaveText("Revision 3");
  // The old video keeps playing while revision 3 renders. (Revision 2's render
  // may have finished in between, so read which one is playing.)
  // The real renderer can finish a 5 s clip before these checks run, so they
  // follow the server: while revision 3 renders, an older one plays. (The
  // mocked T40 test below and backend T40 pin this down without timing.)
  // One snapshot of the page's render state, so nothing races the poll.
  const state = await page.getByTestId("render-state").innerText();
  if (state.includes("Rendering revision 3")) {
    expect(state).toMatch(/Showing revision [12]\.\s*Rendering revision 3… Revision [12] plays until it is ready\./);
    await shoot(page, "w5e2-editor-rendering");
  } else {
    expect(state).toContain("Showing revision 3.");
  }

  const rev3 = (await api<Detail>(request, `/clips/${clipId}`)).spec;
  expect(rev3.revision).toBe(3);
  expect(rev3.preset.id).toBe("safe-fit-blur");
  expect(rev3.layers.map((l) => l.id)).toEqual(["bg", "fg"]);
  expect(rev3.segments[0]).toMatchObject({ source_in_ms: seg.source_in_ms + 1_000, source_out_ms: seg.source_out_ms });
  expect(rev3.overlays).toEqual([expect.objectContaining({ kind: "hook", text: "Edited {hook}", end_ms: 5_000 })]);
  expect(rev3.captions.words[0].text).toBe("WAIT");
  expect(rev3.captions.words.every((w) => w.start_offset_ms >= 0)).toBe(true);

  await expect(page.getByText("Showing revision 3.")).toBeVisible({ timeout: 120_000 });
  await expect(page.getByTestId("rendering")).toHaveCount(0);
  const player = page.getByTestId("player");
  await expect.poll(() => player.evaluate((v: HTMLVideoElement) => v.readyState), { timeout: 20_000 }).toBeGreaterThanOrEqual(1);
  expect(await player.evaluate((v: HTMLVideoElement) => v.duration)).toBeCloseTo(5, 1);
  await player.evaluate((v: HTMLVideoElement) => (v.currentTime = 1));
  await page.waitForTimeout(500);
  await expect(page.getByTestId("revision")).toHaveCount(3);
  await shoot(page, "w5e2-editor-saved");

  // Revert copies revision 1 into revision 4.
  await page.locator('[data-revision="1"]').getByRole("button", { name: "Revert to this" }).click();
  await expect(page.getByTestId("saved")).toContainText("Revision 1 copied into revision 4");
  await expect(page.getByTestId("current-revision")).toHaveText("Revision 4");
  const rev4 = (await api<Detail>(request, `/clips/${clipId}`)).spec;
  expect(rev4).toEqual({ ...rev1.spec, revision: 4 });
  await expect(page.locator("#hook")).toHaveValue("Edit me");
  await expect(page.getByRole("radio", { name: /Stacked facecam/ })).toBeChecked();
  await expect(page.getByText("Showing revision 4.")).toBeVisible({ timeout: 120_000 });
  await shoot(page, "w5e2-editor-reverted");

  // Revert is held back while the form has unsaved edits.
  await page.locator("#hook").fill("unsaved");
  await expect(page.locator('[data-revision="3"]').getByRole("button", { name: "Revert to this" })).toBeDisabled();
  await page.getByRole("button", { name: "Discard changes" }).click();
  await expect(page.locator("#hook")).toHaveValue("Edit me");

  // The gallery shows the current hook.
  await page.getByRole("link", { name: "← Back to the clips" }).click();
  await expect(page.getByTestId("clip-card").first()).toContainText("Edit me");
});

// T40 in the editor: the API is mocked so the render failure is certain.
// A failed edit shows its error beside the old video; Retry queues a new
// render, and the new revision plays only once it is ready.
test("T40 editor: a failed render keeps the old video, shows the error and retries", async ({ page }) => {
  const spec = {
    schema_version: 1,
    clip_id: "clp_mock",
    revision: 2,
    source: { vod_id: "vod_m", asset_id: "ast_m", sha256: "a".repeat(64), offset_ms: 0, duration_ms: 60_000, canonical_width: 1920, canonical_height: 1080 },
    preset: { id: "safe-fit-blur", version: 1 },
    output: { width: 1080, height: 1920, fps: 30, video_codec: "h264", audio_codec: "aac", target_lufs: -14 },
    segments: [{ id: "seg_01", source_in_ms: 3_000, source_out_ms: 8_000 }],
    layers: [
      { id: "bg", source_crop: { x: 0, y: 0, w: 1, h: 1 }, destination: { x: 0, y: 0, w: 1, h: 1 }, fit: "cover", effect: "blur" },
      { id: "fg", source_crop: { x: 0, y: 0, w: 1, h: 1 }, destination: { x: 0, y: 0, w: 1, h: 1 }, fit: "contain", effect: "none" },
    ],
    captions: { style: { font_asset_id: "font_1", anchor_y: 0.7 }, words: [{ segment_id: "seg_01", start_offset_ms: 100, end_offset_ms: 400, text: "hello" }] },
    overlays: [],
    audio: { source_gain_db: 0, normalize: true },
    meta: { title: "", description: "", hashtags: [], credit: "" },
  };
  const render = (id: string, rev: number, status: string, jobId: number, error: string | null = null) => ({
    id,
    spec_revision: rev,
    kind: "final",
    status,
    job_id: jobId,
    error: error ? { job_id: jobId, status: "failed", code: "render_failed", message: error } : null,
    url: status === "ready" ? `/renders/${id}/file` : null,
    created_at: 1_765_000_000_000 + rev,
  });
  const summary = { preset: "safe-fit-blur", start_ms: 3_000, end_ms: 8_000, length_ms: 5_000, hook_text: null, words: 1 };
  const old = render("rnd_1", 1, "ready", 10);
  let current = render("rnd_2", 2, "failed", 77, "ffmpeg exited with status 1");
  const retries: string[] = [];

  await page.route("**/api/clips/clp_mock", (route) =>
    route.fulfill({
      json: {
        id: "clp_mock",
        generation_id: "gen_mock",
        status: current.status === "ready" ? "ready" : current.status === "failed" ? "ready" : "rendering",
        current_revision: 2,
        warnings: [],
        layout: null,
        spec,
        video_range: { start_ms: 0, end_ms: 60_000 },
        ready_render: current.status === "ready" ? current : old,
        current_render: current,
        edit_error: current.status === "failed" ? { stage: "render", code: "render_failed", message: current.error!.message } : null,
        revisions: [
          { revision: 2, content_hash: "h2", created_at: 1_765_000_000_002, summary },
          { revision: 1, content_hash: "h1", created_at: 1_765_000_000_001, summary: { ...summary, end_ms: 9_000, length_ms: 6_000 } },
        ],
        renders: [current, old],
      },
    }),
  );
  await page.route("**/api/jobs/*/retry", (route) => {
    retries.push(new URL(route.request().url()).pathname);
    current = render("rnd_3", 2, "pending", 78);
    return route.fulfill({ status: 202, json: { job_id: 78, retry_of: 77 } });
  });
  await page.route("**/api/renders/**", (route) => route.fulfill({ status: 404, body: "" }));

  await page.goto("/clips/clp_mock");
  const failed = page.getByTestId("render-failed");
  await expect(failed).toContainText("Revision 2 failed to render: ffmpeg exited with status 1. Revision 1 is still the video.");
  await expect(page.getByTestId("player")).toHaveAttribute("src", "/api/renders/rnd_1/file");
  await expect(page.getByText("Showing revision 1.")).toBeVisible();
  await shoot(page, "w5e2-editor-failed");

  await failed.getByRole("button", { name: "Retry render" }).click();
  // The POST waits for the CSRF token (GET /api/session) first.
  await expect.poll(() => retries).toEqual(["/api/jobs/77/retry"]);
  await expect(page.getByTestId("rendering")).toContainText("Rendering revision 2… Revision 1 plays until it is ready.");
  await expect(page.getByTestId("render-failed")).toHaveCount(0);
  await expect(page.getByTestId("player")).toHaveAttribute("src", "/api/renders/rnd_1/file");

  // Promoted only once the retry succeeds (the page polls while it renders).
  current = render("rnd_3", 2, "ready", 78);
  await expect(page.getByText("Showing revision 2.")).toBeVisible({ timeout: 10_000 });
  await expect(page.getByTestId("player")).toHaveAttribute("src", "/api/renders/rnd_3/file");
  await expect(page.getByTestId("rendering")).toHaveCount(0);
});

test("unknown clip id shows a not-found page", async ({ page }) => {
  await page.goto("/clips/clp_does_not_exist");
  await expect(page.getByRole("heading", { name: "Clip not found" })).toBeVisible();
});

function fmt(ms: number): string {
  const total = Math.floor(ms / 1000);
  const m = Math.floor(total / 60);
  const s = total % 60;
  const rest = ms % 1000 ? `.${String(ms % 1000).padStart(3, "0").replace(/0+$/, "")}` : "";
  return `${m}:${String(s).padStart(2, "0")}${rest}`;
}
