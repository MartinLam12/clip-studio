import { defineConfig } from "@playwright/test";

// Pure unit tests (no browser, no servers): `npm run test:unit`.
export default defineConfig({
  testDir: "./e2e",
  testMatch: ["timestamps.spec.ts", "rects.spec.ts", "nav.spec.ts", "specEdit.spec.ts"],
  reporter: [["list"]],
});
