// T34 (docs/SPEC.md "Test plan"): the one-click auto flow gives ranked,
// downloadable clips with no approve or editor clicks. The backend is
// tests/e2e_server.py: this VOD id is a synthetic 180 s VOD with one loud audio
// burst (8-18 s) and one chat burst (112-127 s), so the real scorer finds two
// moments: 0:00-0:20 and 1:27.5-1:57.5. yt-dlp, chat and ASR are faked;
// signals, scoring, rendering and export are real.
// Screenshots at desktop and phone widths go to ../tmp/screens/.
import { expect, test, type Page } from "@playwright/test";
import path from "node:path";

const SCREENS = path.resolve(__dirname, "../../tmp/screens");
const AUTO_URL = "https://www.twitch.tv/videos/2946439768";

async function shoot(page: Page, name: string) {
  const size = page.viewportSize()!;
  await page.screenshot({ path: `${SCREENS}/${name}-desktop.png`, fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: `${SCREENS}/${name}-phone.png`, fullPage: true });
  await page.setViewportSize(size);
}

test("T34 auto flow: one click gives ranked downloadable clips", async ({ page, request }) => {
  const visited: string[] = [];
  page.on("framenavigated", (f) => f === page.mainFrame() && visited.push(new URL(f.url()).pathname));
  const posted: unknown[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST") posted.push({ path: new URL(r.url()).pathname, body: r.postDataJSON() });
  });

  // Generate is the default tab: a URL box and one button, no timestamps.
  await page.goto("/");
  const generateTab = page.getByRole("tab", { name: "Generate" });
  await expect(generateTab).toHaveAttribute("aria-selected", "true");
  await expect(page.getByLabel(/^Timestamps/)).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Generate", exact: true })).toBeVisible();
  await shoot(page, "w3u1-home-auto");

  // Missing URL and permission are named; nothing is sent.
  await page.getByRole("button", { name: "Generate", exact: true }).click();
  const alert = page.getByTestId("form-errors");
  await expect(alert).toContainText("Paste a Twitch VOD URL");
  await expect(alert).toContainText("Confirm you have permission");
  expect(posted).toHaveLength(0);

  // Switching tabs keeps the URL and shows the timestamps box; switching back hides it.
  await page.getByLabel("Twitch VOD URL").fill(AUTO_URL);
  await page.getByRole("tab", { name: "Clip these timestamps" }).click();
  await expect(page.getByLabel(/^Timestamps/)).toBeVisible();
  await expect(page.getByLabel("Twitch VOD URL")).toHaveValue(AUTO_URL);
  await generateTab.click();
  await expect(page.getByLabel(/^Timestamps/)).toHaveCount(0);

  // The one click.
  await page.getByLabel(/I have permission/).check();
  await page.getByRole("button", { name: "Generate", exact: true }).click();
  await page.waitForURL(/\/generations\/[^/]+$/);
  const generationId = new URL(page.url()).pathname.split("/").pop()!;
  expect(posted).toEqual([
    { path: "/api/generations", body: { source_url: AUTO_URL, permission_confirmed: true, mode: "auto" } },
  ]);
  await shoot(page, "w3u1-gallery-progress");

  // The gallery polls until a final state; clips appear without any approval.
  const state = page.getByTestId("generation-state");
  await expect(state).toHaveText(/Completed|Partly done|Failed|No clips found/, { timeout: 280_000 });
  await expect(state).toHaveText("Completed");
  await expect(page.getByText("2 of 2 clips ready")).toBeVisible();
  await expect(page.getByText("Ranked best first")).toBeVisible();

  // Ranked: cards in rank order, with the scorer's two moments.
  const cards = page.getByTestId("clip-card");
  await expect(cards).toHaveCount(2);
  // Ranks are deterministic (T29), so the order is pinned.
  const labels = await cards.evaluateAll((els) => els.map((e) => e.querySelector(".meta span")!.textContent!));
  // Card times are the current spec's range (W5-E2): packaging's edge-silence
  // trim (W4-T1) starts clip 1 at 0.2 s rather than the selected 0:00.
  expect(labels).toEqual(["#1 · 0:00.2–0:20", "#2 · 1:27.5–1:57.5"]);

  // Each download serves an MP4.
  const downloads = page.getByTestId("download");
  await expect(downloads).toHaveCount(2);
  for (const href of await downloads.evaluateAll((els) => els.map((a) => a.getAttribute("href")!))) {
    expect(href).toMatch(/^\/api\/exports\/[^/]+\/file$/);
    const res = await request.get(href);
    expect(res.status()).toBe(200);
    expect(res.headers()["content-type"]).toBe("video/mp4");
    const body = await res.body();
    expect(body.length).toBeGreaterThan(10_000);
    expect(body.subarray(4, 8).toString("latin1")).toBe("ftyp");
  }
  const [file] = await Promise.all([page.waitForEvent("download"), downloads.first().click()]);
  expect(file.suggestedFilename()).toMatch(/\.mp4$/);
  expect(await file.failure()).toBeNull();

  await expect
    .poll(() => page.locator("video").first().evaluate((v: HTMLVideoElement) => v.readyState), { timeout: 20_000 })
    .toBeGreaterThanOrEqual(1);
  await page.locator("video").first().evaluate((v: HTMLVideoElement) => (v.currentTime = 5));
  await page.waitForTimeout(500);
  await shoot(page, "w3u1-gallery-done");

  // No approve step and no editor: one POST, and no /clips/ page visited.
  await expect(page.getByRole("button", { name: /approve/i })).toHaveCount(0);
  expect(posted).toHaveLength(1);
  expect(visited.some((p) => p.startsWith("/clips/"))).toBe(false);

  // The home page lists it as an auto generation.
  await page.goto("/");
  const row = page.locator(".history a").first();
  await expect(row).toHaveAttribute("href", `/generations/${generationId}`);
  await expect(row).toContainText("Auto · 2/2 clips");
  await expect(row).toContainText("Completed");
  await shoot(page, "w3u1-home-recent");
});
