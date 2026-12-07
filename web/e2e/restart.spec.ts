// W6-R1: restart recovery seen from the gallery. The e2e backend runs the
// worker as its own process and starts a new one when it exits
// (backend/tests/e2e_server.py). This test SIGKILLs it while clip B renders,
// then reopens the generation: it must read "Partly done" with B interrupted
// and retryable, and a retry must complete it. The backend side is covered in
// backend/tests/integration/test_restart_recovery.py. Screenshots go to ../tmp/screens/.
import { expect, test, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { csrfHeaders } from "./csrf";

const SCREENS = path.resolve(__dirname, "../../tmp/screens");
const DATA = path.resolve(__dirname, "../../tmp/e2e/data");

async function shoot(page: Page, name: string) {
  const size = page.viewportSize()!;
  await page.screenshot({ path: `${SCREENS}/${name}-desktop.png`, fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.waitForTimeout(300);
  await page.screenshot({ path: `${SCREENS}/${name}-phone.png`, fullPage: true });
  await page.setViewportSize(size);
}

/** The pid in data/worker.lock; 0 while a starting worker is rewriting it. */
function workerPid(): number {
  return Number(fs.readFileSync(path.join(DATA, "worker.lock"), "utf8").trim()) || 0;
}

/**
 * A render of `vodId` that is writing output: data/tmp/{job_id}/render/video.partial.mp4
 * has bytes, and the job's ffmpeg (pid in tmp/{job_id}/pgid) reads that VOD's source.
 * Without `vodId`, any partial render output.
 */
function partialRender(vodId?: string): string | null {
  const tmp = path.join(DATA, "tmp");
  if (!fs.existsSync(tmp)) return null;
  for (const job of fs.readdirSync(tmp)) {
    const file = path.join(tmp, job, "render", "video.partial.mp4");
    try {
      if (fs.statSync(file).size === 0) continue;
      if (!vodId) return file;
      const { pgid } = JSON.parse(fs.readFileSync(path.join(tmp, job, "pgid"), "utf8")) as { pgid: number };
      const command = execFileSync("ps", ["-o", "command=", "-p", String(pgid)], { encoding: "utf8" });
      if (command.includes(`/media/${vodId}/`)) return file;
    } catch {
      /* not this job, or it just ended */
    }
  }
  return null;
}

function alive(pid: number): boolean {
  try {
    process.kill(pid, 0);
    return true;
  } catch {
    return false;
  }
}

test("worker killed mid-render: reopening shows the interrupted clip; retry completes", async ({ page, request }) => {
  const csrf = await csrfHeaders(request);
  const res = await request.post("/api/generations", {
    headers: { ...csrf, "Idempotency-Key": `w6r1-${Date.now()}` },
    data: {
      source_url: `https://www.twitch.tv/videos/${5_000_000_000 + (Date.now() % 1_000_000_000)}`,
      permission_confirmed: true,
      mode: "manual",
      // A: short, renders first. B: 25 s, long enough to kill the worker mid-render.
      intervals: [
        { start_ms: 2_000, end_ms: 4_000 },
        { start_ms: 3_000, end_ms: 28_000 },
      ],
    },
  });
  expect(res.status(), await res.text()).toBe(202);
  const { generation_id: id, vod_id: vodId } = await res.json();

  await page.goto(`/generations/${id}`);
  await expect(page.getByTestId("generation-state")).toHaveText(/^(Queued|Running)$/);

  // Wait until A has a video and B's ffmpeg is writing (A renders first, so
  // this VOD's running render is B's).
  await expect
    .poll(
      async () => {
        const { clips } = await (await request.get(`/api/generations/${id}/clips`)).json();
        return clips[0].render !== null && clips[1].status === "rendering" && partialRender(vodId) !== null;
      },
      { timeout: 120_000, intervals: [200] },
    )
    .toBe(true);

  const pid = workerPid();
  expect(pid).toBeGreaterThan(0);
  process.kill(pid, "SIGKILL");
  await expect.poll(() => alive(pid), { timeout: 10_000 }).toBe(false);
  // The supervisor starts a new worker, which writes its pid into the lock file and recovers.
  await expect
    .poll(
      () => {
        const next = workerPid();
        return next > 0 && next !== pid && alive(next);
      },
      { timeout: 60_000 },
    )
    .toBe(true);

  // Reopen the generation.
  await page.goto(`/generations/${id}`);
  await expect(page.getByTestId("generation-state")).toHaveText("Partly done", { timeout: 60_000 });
  await expect(page.getByText("1 of 2 clips ready")).toBeVisible();
  const cards = page.getByTestId("clip-card");
  await expect(cards).toHaveCount(2);
  await expect(cards.nth(0)).toHaveAttribute("data-status", /^(ready|needs_attention)$/);
  await expect(cards.nth(0).getByTestId("download")).toBeVisible();
  await expect(cards.nth(1)).toHaveAttribute("data-status", "failed");
  await expect(cards.nth(1).getByTestId("clip-error")).toHaveAttribute("data-code", "interrupted");
  await expect(cards.nth(1).getByTestId("clip-error")).toContainText("Rendering clips was interrupted");
  await expect(cards.nth(1).getByTestId("regenerate")).toBeVisible();
  await expect(page.getByTestId("retry-generation")).toBeVisible();
  expect(partialRender()).toBeNull(); // the new worker removed the partial output
  await shoot(page, "w6r1-interrupted");

  // Retry: only B runs again; the generation completes.
  await page.getByTestId("retry-generation").click();
  await expect(page.getByTestId("generation-state")).toHaveText("Completed", { timeout: 120_000 });
  await expect(page.getByText("2 of 2 clips ready")).toBeVisible();
  await expect(cards.nth(1)).toHaveAttribute("data-status", /^(ready|needs_attention)$/);
  await expect(page.getByTestId("download")).toHaveCount(2);
  await expect(page.getByTestId("clip-error")).toHaveCount(0);
  await expect(page.getByTestId("retry-generation")).toHaveCount(0);
  await shoot(page, "w6r1-retried");
});
