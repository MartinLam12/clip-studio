// W2-U2: the layout setup page (drag face and gameplay boxes on three frames)
// and the post tracker page. The backend is tests/e2e_server.py: every Twitch
// URL is the 60 s facecam fixture (a 400×300 "facecam" at 1490,760 for the
// first 30 s). Screenshots at desktop and phone widths go to ../tmp/screens/.
import { expect, test, type APIRequestContext, type Locator, type Page } from "@playwright/test";
import path from "node:path";
import { csrfHeaders } from "./csrf";

const SCREENS = path.resolve(__dirname, "../../tmp/screens");
const VOD_URL = "https://www.twitch.tv/videos/222222222";
const POST_URL = "https://www.tiktok.com/@clipper/video/7400000000000000001";

async function shoot(page: Page, name: string) {
  const size = page.viewportSize()!;
  await page.screenshot({ path: `${SCREENS}/${name}-desktop.png`, fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.waitForTimeout(300); // let the layout settle
  await page.screenshot({ path: `${SCREENS}/${name}-phone.png`, fullPage: true });
  await page.setViewportSize(size);
}

async function api<T>(request: APIRequestContext, p: string): Promise<T> {
  const res = await request.get(`/api${p}`);
  expect(res.ok(), `${p}: ${res.status()}`).toBeTruthy();
  return (await res.json()) as T;
}

/** Drag on `target` between two points given as fractions of its box. */
async function drag(page: Page, target: Locator, from: [number, number], to: [number, number]) {
  const b = (await target.boundingBox())!;
  await page.mouse.move(b.x + from[0] * b.width, b.y + from[1] * b.height);
  await page.mouse.down();
  await page.mouse.move(b.x + to[0] * b.width, b.y + to[1] * b.height, { steps: 8 });
  await page.mouse.up();
}

async function numbers(page: Page, kind: "Face" | "Gameplay") {
  const out: Record<string, number> = {};
  for (const k of ["x", "y", "w", "h"]) out[k] = Number(await page.getByLabel(`${kind} ${k}`, { exact: true }).inputValue());
  return out;
}

test("layout setup and post tracker", async ({ page, request }) => {
  // A finished one-clip generation with no streamer profile.
  const csrf = await csrfHeaders(request);
  const created = await request.post("/api/generations", {
    headers: { ...csrf, "Idempotency-Key": "w2u2-e2e" },
    data: { source_url: VOD_URL, permission_confirmed: true, mode: "manual", intervals: [{ start_ms: 3_000, end_ms: 9_000, hook_text: "Setup test" }] },
  });
  expect(created.status()).toBe(202);
  const { generation_id: genId, vod_id: vodId } = await created.json();

  await page.goto("/posts");
  await expect(page.getByText("No posts yet.")).toBeVisible();
  await shoot(page, "w2u2-posts-empty");

  await page.goto(`/generations/${genId}`);
  await expect(page.getByTestId("generation-state")).toHaveText("Completed", { timeout: 200_000 });
  const banner = page.getByTestId("layout-banner");
  await expect(banner).toContainText("Set up this streamer's layout once for better clips.");
  await shoot(page, "w2u2-gallery-banner");

  // --- layout setup -----------------------------------------------------
  await banner.getByRole("link", { name: "Set up layout" }).click();
  await page.waitForURL(/\/profiles\/new\?/);
  const editor = page.getByTestId("box-editor");
  await expect(editor).toBeVisible();
  await expect(page.getByRole("button", { name: /^Show frame \d at / })).toHaveCount(3);
  await expect(page.getByText("Draw the face and gameplay boxes to see a preview")).toBeVisible();
  await shoot(page, "w2u2-profile-new");

  // Saving without a name or boxes says what is missing and sends nothing.
  await page.getByRole("button", { name: "Save and use this layout" }).click();
  const errors = page.getByTestId("form-errors");
  await expect(errors).toContainText("Give the streamer a name");
  await expect(errors).toContainText("Stacked facecam needs a face box");
  await expect(errors).toContainText("Stacked facecam needs a gameplay box");
  expect(new URL(page.url()).pathname).toBe("/profiles/new");

  // Draw the face box over the fixture's facecam (1490,760 400×300 of 1920×1080).
  await drag(page, editor, [0.776, 0.704], [0.984, 0.982]);
  await expect(page.getByTestId("box-face")).toBeVisible();
  await expect(errors).toHaveCount(0); // editing clears the old messages
  await expect(page.getByText("Draw the gameplay box to see a preview")).toBeVisible();
  await page.getByText(/^Exact numbers/).click();
  const face = await numbers(page, "Face");
  expect(Math.abs(face.x - 1490)).toBeLessThanOrEqual(8);
  expect(Math.abs(face.y - 760)).toBeLessThanOrEqual(8);
  expect(Math.abs(face.w - 400)).toBeLessThanOrEqual(8);
  expect(Math.abs(face.h - 300)).toBeLessThanOrEqual(8);

  // Moving: drag from inside the box; the size stays.
  await drag(page, editor, [0.88, 0.84], [0.78, 0.74]);
  const moved = await numbers(page, "Face");
  expect(Math.abs(moved.x - (face.x - 192))).toBeLessThanOrEqual(8);
  expect(Math.abs(moved.y - (face.y - 108))).toBeLessThanOrEqual(8);
  expect(moved.w).toBe(face.w);

  // Exact numbers put it back precisely.
  for (const [k, v] of Object.entries({ x: 1490, y: 760, w: 400, h: 300 })) await page.getByLabel(`Face ${k}`, { exact: true }).fill(String(v));
  expect(await numbers(page, "Face")).toEqual({ x: 1490, y: 760, w: 400, h: 300 });

  // The gameplay box: a centre column, drawn after switching tools.
  await page.getByRole("radio", { name: "Draw gameplay box" }).click();
  await drag(page, editor, [0.25, 0.02], [0.75, 0.98]);
  await expect(page.getByTestId("box-game")).toBeVisible();
  const game = await numbers(page, "Gameplay");
  expect(Math.abs(game.x - 480)).toBeLessThanOrEqual(8);
  expect(Math.abs(game.w - 960)).toBeLessThanOrEqual(10);
  // Resizing from a corner keeps the opposite corner.
  await drag(page, editor, [0.75, 0.98], [0.7, 0.98]);
  const resized = await numbers(page, "Gameplay");
  expect(resized.x).toBe(game.x);
  expect(Math.abs(resized.w - (game.w - 96))).toBeLessThanOrEqual(8);

  await expect(page.getByRole("img", { name: "9:16 preview" })).toBeVisible();
  await page.getByRole("button", { name: /^Show frame 2 at / }).click();

  await page.getByLabel("Streamer name").fill("Test Streamer");
  await page.getByLabel(/^Credit/).fill("Clips by @test (with permission)");
  await page.getByLabel(/I have this streamer's permission/).check();
  await shoot(page, "w2u2-profile-boxes");
  await page.getByRole("button", { name: "Save and use this layout" }).click();
  await page.waitForURL(/\/profiles\/prf_[^/?]+\?/);
  await expect(page.getByTestId("saved")).toContainText("New clips for Test Streamer use the stacked facecam layout.");
  const profileId = new URL(page.url()).pathname.split("/").pop()!;

  const saved = await api<{
    confirmed: boolean;
    source_width: number;
    source_height: number;
    default_preset: string;
    face_rect: { x: number; y: number; w: number; h: number };
    game_rect: { x: number; y: number; w: number; h: number };
    rights_confirmed_at: number | null;
    credit: string;
  }>(request, `/profiles/${profileId}`);
  expect(saved.confirmed).toBe(true);
  expect([saved.source_width, saved.source_height]).toEqual([1920, 1080]);
  expect(saved.default_preset).toBe("stacked-facecam");
  expect(saved.face_rect.x).toBeCloseTo(1490 / 1920, 3);
  expect(saved.face_rect.y).toBeCloseTo(760 / 1080, 3);
  expect(saved.face_rect.w).toBeCloseTo(400 / 1920, 3);
  expect(saved.face_rect.h).toBeCloseTo(300 / 1080, 3);
  expect(saved.game_rect.x).toBeCloseTo(resized.x / 1920, 3);
  expect(saved.rights_confirmed_at).not.toBeNull();
  expect(saved.credit).toBe("Clips by @test (with permission)");
  await expect(page.getByTestId("box-face")).toBeVisible();
  await shoot(page, "w2u2-profile-saved");

  // Reopening shows the saved boxes (still with this VOD's frames).
  await page.reload();
  await expect(page.getByTestId("box-face")).toBeVisible();
  await expect(page.getByTestId("box-game")).toBeVisible();
  await expect(page.getByLabel("Streamer name")).toHaveValue("Test Streamer");

  // The VOD is now linked: the profile finds its frames without ?vod=, and
  // the gallery's setup banner is gone.
  await page.goto(`/profiles/${profileId}`);
  await expect(page.getByTestId("box-face")).toBeVisible();
  await page.goto(`/generations/${genId}`);
  await expect(page.getByTestId("generation-state")).toHaveText("Completed");
  await expect(page.getByTestId("layout-banner")).toHaveCount(0);

  // A profile with no VOD has no frames, but its details can still be edited.
  const bare = await (await request.post("/api/profiles", { headers: csrf, data: { name: "No Video Yet" } })).json();
  await page.goto(`/profiles/${bare.id}`);
  await expect(page.getByTestId("no-frames")).toBeVisible();
  await expect(page.getByRole("button", { name: "Save details" })).toBeVisible();
  await page.getByLabel(/I have this streamer's permission/).check();
  await page.getByRole("button", { name: "Save details" }).click();
  await expect(page.getByTestId("saved")).toBeVisible();
  expect((await api<{ rights_confirmed_at: number | null }>(request, `/profiles/${bare.id}`)).rights_confirmed_at).not.toBeNull();

  // Skip goes back to the gallery without creating anything.
  const before = (await api<{ profiles: unknown[] }>(request, "/profiles")).profiles.length;
  await page.goto(`/profiles/new?vod=${vodId}&from=${encodeURIComponent(`/generations/${genId}`)}`);
  await expect(editor).toBeVisible();
  await page.getByTestId("skip").click();
  await page.waitForURL(new RegExp(`/generations/${genId}$`));
  expect((await api<{ profiles: unknown[] }>(request, "/profiles")).profiles.length).toBe(before);
  // An unsafe ?from= is ignored.
  for (const bad of ["//evil.example/x", "/\t/evil.example"]) {
    await page.goto(`/profiles/new?from=${encodeURIComponent(bad)}`);
    await expect(page.getByTestId("skip")).toHaveAttribute("href", "/");
  }

  // --- post tracker -----------------------------------------------------
  type Clips = { clips: { status: string; revision: number | null; warnings: unknown[] }[] };
  const clipBefore = (await api<Clips>(request, `/generations/${genId}/clips`)).clips[0];
  await page.goto(`/generations/${genId}`);
  await page.getByTestId("log-post").first().click();
  await page.waitForURL(/\/posts\?/);
  await expect(page.getByTestId("log-clip")).toContainText("#1 · 0:03–0:09 · “Setup test”");

  await page.getByRole("button", { name: "Log post" }).click();
  await expect(page.getByTestId("form-errors")).toContainText("Say where you posted it");
  await expect(page.getByTestId("form-errors")).toContainText("Paste the post's link");

  await page.getByLabel("Platform").fill("TikTok");
  await page.getByLabel("Link to the post").fill("javascript:alert(1)");
  await page.getByRole("button", { name: "Log post" }).click();
  await expect(page.getByTestId("form-errors")).toContainText("http or https");
  await expect(page.getByTestId("post-row")).toHaveCount(0);

  await page.getByLabel("Link to the post").fill(POST_URL);
  await page.getByLabel(/^Views/).fill("1500");
  await page.getByLabel(/^Notes/).fill("posted at 6pm");
  await page.getByRole("button", { name: "Log post" }).click();
  const row = page.getByTestId("post-row");
  await expect(row).toHaveCount(1);
  await expect(row).toContainText("TikTok");
  await expect(row.getByRole("link", { name: POST_URL })).toHaveAttribute("href", POST_URL);
  await expect(page.getByTestId("post-summary")).toHaveText("1 post · 1,500 views");

  // Update views later.
  await row.getByTestId("views-input").fill("2500");
  await row.getByRole("button", { name: "Update" }).click();
  await expect(row.getByTestId("views-checked")).toContainText("2,500 views · checked");
  await expect(page.getByTestId("post-summary")).toHaveText("1 post · 2,500 views");
  await shoot(page, "w2u2-posts");

  const posts = await api<{ posts: { views: number; clip: { status: string } }[] }>(request, "/posts");
  expect(posts.posts[0].views).toBe(2500);
  // Logging a post never changes the clip.
  expect((await api<Clips>(request, `/generations/${genId}/clips`)).clips[0]).toEqual(clipBefore);

  // The tracker without ?clip= is just the list.
  await page.goto("/posts");
  await expect(page.getByRole("button", { name: "Log post" })).toHaveCount(0);
  await expect(page.getByTestId("post-row")).toHaveCount(1);
});
