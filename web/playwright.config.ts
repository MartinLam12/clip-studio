import { defineConfig, devices } from "@playwright/test";

// Playwright runs its own backend (tests/e2e_server.py: real API, renderer and
// exporter; yt-dlp and ASR faked, no network) and a Next dev server proxying
// to it. Data lives in ../tmp/e2e/data and is wiped on every run.
const API_PORT = 8001;
const WEB_PORT = 3100;

export default defineConfig({
  testDir: "./e2e",
  timeout: 300_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  reporter: [["list"]],
  use: {
    baseURL: `http://127.0.0.1:${WEB_PORT}`,
    trace: "retain-on-failure",
  },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"], viewport: { width: 1280, height: 900 } } },
  ],
  webServer: [
    {
      command: `uv run python -m tests.e2e_server --data-dir ../tmp/e2e/data --port ${API_PORT} --web-origin http://127.0.0.1:${WEB_PORT}`,
      cwd: "../backend",
      url: `http://127.0.0.1:${API_PORT}/profiles`,
      timeout: 600_000,
      reuseExistingServer: false,
      stdout: "pipe",
    },
    {
      command: `npx next dev --hostname 127.0.0.1 --port ${WEB_PORT}`,
      url: `http://127.0.0.1:${WEB_PORT}/`,
      timeout: 180_000,
      reuseExistingServer: false,
      env: { CLIPSTUDIO_API_URL: `http://127.0.0.1:${API_PORT}` },
    },
  ],
});
