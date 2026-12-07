// T23 (docs/SPEC.md "Test plan"): the manual flow on a fixture URL gives 5
// downloadable clips with no editor clicks. The backend is tests/e2e_server.py:
// every Twitch URL is the 60 s facecam fixture, ASR is fake, rendering is real.
// Screenshots of each page at desktop and phone widths go to ../tmp/screens/.
import { expect, test, type Page } from "@playwright/test";
import path from "node:path";

const SCREENS = path.resolve(__dirname, "../../tmp/screens");
const VOD_URL = "https://www.twitch.tv/videos/2947333708";
const TIMESTAMPS = [
  "0:03 - 0:09 he did not see that coming",
  "0:12 - 0:18",
  "0:21 - 0:27 {braces} stay text",
  "0:33 - 0:39",
  "0:45 - 0:51 last one",
].join("\n");

async function shoot(page: Page, name: string) {
  const size = page.viewportSize()!;
  await page.screenshot({ path: `${SCREENS}/${name}-desktop.png`, fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: `${SCREENS}/${name}-phone.png`, fullPage: true });
  await page.setViewportSize(size);
}

test("T23 manual flow: 5 timestamps give 5 downloadable clips", async ({ page, request }) => {
  const visited: string[] = [];
  page.on("framenavigated", (f) => f === page.mainFrame() && visited.push(new URL(f.url()).pathname));

  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Make clips from a Twitch VOD" })).toBeVisible();
  await page.getByRole("tab", { name: "Clip these timestamps" }).click();
  await expect(page.getByRole("tab", { name: "Clip these timestamps" })).toHaveAttribute("aria-selected", "true");
  await shoot(page, "w2u1-home");

  // Client-side checks name the problems and send nothing.
  await page.getByLabel("Twitch VOD URL").fill(VOD_URL);
  await page.getByLabel(/^Timestamps/).fill(TIMESTAMPS + "\n0:50 - 0:40");
  await page.getByRole("button", { name: "Clip these timestamps" }).click();
  const alert = page.getByTestId("form-errors");
  await expect(alert).toContainText("Line 6: the end must be after the start");
  await expect(alert).toContainText("Confirm you have permission");
  await shoot(page, "w2u1-home-errors");

  // Server-side errors are shown too (the URL allowlist lives in the API).
  await page.getByLabel(/^Timestamps/).fill(TIMESTAMPS);
  await page.getByLabel(/I have permission/).check();
  await page.getByLabel("Twitch VOD URL").fill("https://example.com/videos/1");
  await page.getByRole("button", { name: "Clip these timestamps" }).click();
  await expect(alert).toContainText("is not www.twitch.tv or twitch.tv");
  expect(new URL(page.url()).pathname).toBe("/");

  await page.getByLabel("Twitch VOD URL").fill(VOD_URL);
  await expect(page.getByText("5 clips: 0:03–0:09, 0:12–0:18")).toBeVisible();
  await page.getByRole("button", { name: "Clip these timestamps" }).click();
  await page.waitForURL(/\/generations\/[^/]+$/);
  const generationId = new URL(page.url()).pathname.split("/").pop()!;

  const cards = page.getByTestId("clip-card");
  await expect(cards).toHaveCount(5);
  await expect(cards.first()).toContainText("he did not see that coming");
  await expect(cards.nth(2)).toContainText("{braces} stay text");
  await shoot(page, "w2u1-gallery-progress");

  // Wait for the pipeline: the gallery polls until a final state.
  await expect(page.getByTestId("generation-state")).toHaveText(/Completed|Partly done|Failed/, { timeout: 280_000 });
  await expect(page.getByTestId("generation-state")).toHaveText("Completed");
  await expect(page.getByText("5 of 5 clips ready")).toBeVisible();
  const downloads = page.getByTestId("download");
  await expect(downloads).toHaveCount(5);

  // Polling stops at the final state (docs/SPEC.md "Browser routes").
  await page.waitForTimeout(1000); // let a request already in flight finish
  let polls = 0;
  const countPolls = (r: { url(): string }) => {
    if (new URL(r.url()).pathname.startsWith(`/api/generations/${generationId}`)) polls += 1;
  };
  page.on("request", countPolls);
  await page.waitForTimeout(5000);
  page.off("request", countPolls);
  expect(polls).toBe(0);

  // Each download link serves an MP4 (through the /api proxy).
  for (const href of await downloads.evaluateAll((els) => els.map((a) => a.getAttribute("href")!))) {
    expect(href).toMatch(/^\/api\/exports\/[^/]+\/file$/);
    const res = await request.get(href);
    expect(res.status()).toBe(200);
    expect(res.headers()["content-type"]).toBe("video/mp4");
    const body = await res.body();
    expect(body.length).toBeGreaterThan(10_000);
    expect(body.subarray(4, 8).toString("latin1")).toBe("ftyp");
  }
  // Range requests survive the proxy (the <video> element relies on them).
  const href0 = (await downloads.first().getAttribute("href"))!;
  const ranged = await request.get(href0, { headers: { Range: "bytes=0-99" } });
  expect(ranged.status()).toBe(206);
  expect((await ranged.body()).length).toBe(100);

  // A real browser download of the first clip.
  const [file] = await Promise.all([page.waitForEvent("download"), downloads.first().click()]);
  expect(file.suggestedFilename()).toMatch(/\.mp4$/);
  expect(await file.failure()).toBeNull();

  // Download all (W5-D1, T41): one stored ZIP with the 5 videos and a manifest.
  const all = page.getByTestId("download-all");
  await expect(all).toHaveText("Download all (5)");
  const zipHref = (await all.getAttribute("href"))!;
  expect(zipHref).toBe(`/api/generations/${generationId}/download-all`);
  const zipRes = await request.get(zipHref);
  expect(zipRes.status()).toBe(200);
  expect(zipRes.headers()["content-type"]).toBe("application/zip");
  const zip = await zipRes.body();
  expect(zip.subarray(0, 4).toString("latin1")).toBe("PK\x03\x04");
  const names = centralDirectoryNames(zip);
  expect(names[0]).toBe("manifest.json");
  expect(names.slice(1)).toHaveLength(5);
  for (const n of names.slice(1)) expect(n).toMatch(/^0[1-5]_clp_[^/]+\.mp4$/);
  const [zipFile] = await Promise.all([page.waitForEvent("download"), all.click()]);
  expect(zipFile.suggestedFilename()).toBe(`${generationId}.zip`);
  expect(await zipFile.failure()).toBeNull();

  // The inline player loads the render.
  await expect
    .poll(() => page.locator("video").first().evaluate((v: HTMLVideoElement) => v.readyState), { timeout: 20_000 })
    .toBeGreaterThanOrEqual(1);
  await page.locator("video").first().evaluate((v: HTMLVideoElement) => (v.currentTime = 2));
  await page.waitForTimeout(500);
  await shoot(page, "w2u1-gallery-done");

  // No editor was opened along the way.
  expect(visited.some((p) => p.startsWith("/clips/"))).toBe(false);

  // The home page lists the generation.
  await page.goto("/");
  const row = page.locator(".history a").first();
  await expect(row).toHaveAttribute("href", `/generations/${generationId}`);
  await expect(row).toContainText("Timestamps · 5/5 clips");
  await expect(row).toContainText("Completed");
  await shoot(page, "w2u1-home-recent");
});

/** File names from a ZIP's central directory, with the compression method checked to be "stored". */
function centralDirectoryNames(zip: Buffer): string[] {
  // End of central directory record (no archive comment, small enough for no ZIP64).
  const eocd = zip.length - 22;
  expect(zip.subarray(eocd, eocd + 4).toString("latin1")).toBe("PK\x05\x06");
  const count = zip.readUInt16LE(eocd + 10);
  let i = zip.readUInt32LE(eocd + 16);
  const names: string[] = [];
  for (let n = 0; n < count; n++) {
    expect(zip.subarray(i, i + 4).toString("latin1")).toBe("PK\x01\x02");
    expect(zip.readUInt16LE(i + 10)).toBe(0); // method 0 = stored
    const [nameLen, extraLen, commentLen] = [zip.readUInt16LE(i + 28), zip.readUInt16LE(i + 30), zip.readUInt16LE(i + 32)];
    names.push(zip.subarray(i + 46, i + 46 + nameLen).toString("utf8"));
    i += 46 + nameLen + extraLen + commentLen;
  }
  return names;
}

test("unknown generation id shows a not-found page", async ({ page }) => {
  await page.goto("/generations/gen_does_not_exist");
  await expect(page.getByRole("heading", { name: "Generation not found" })).toBeVisible();
});
