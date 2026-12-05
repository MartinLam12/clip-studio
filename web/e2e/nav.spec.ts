// Unit tests for the ?from= return-path check (no browser needed).
import { expect, test } from "@playwright/test";

import { safeReturn } from "../lib/nav";

test("safeReturn keeps same-site paths", () => {
  expect(safeReturn("/generations/gen_1")).toBe("/generations/gen_1");
  expect(safeReturn("/posts?clip=a&generation=b")).toBe("/posts?clip=a&generation=b");
});

test("safeReturn refuses anything that could leave the site", () => {
  for (const bad of [
    null,
    "",
    "https://evil.example/",
    "//evil.example/x",
    "/\\evil.example",
    "/\t/evil.example",
    "/\n/evil.example",
    "/\r/evil.example",
    "/ /evil.example",
    "javascript:alert(1)",
    "generations/x",
  ]) {
    expect(safeReturn(bad, "/home")).toBe("/home");
  }
});
