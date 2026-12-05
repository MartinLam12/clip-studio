// Unit tests for the timestamp box parser (no browser needed).
import { expect, test } from "@playwright/test";

import { formatTime, parseIntervals, parseTime } from "../lib/timestamps";

test("parseTime accepts h:mm:ss, m:ss, seconds and fractions", () => {
  expect(parseTime("1:02:03")).toBe(3_723_000);
  expect(parseTime("2:05")).toBe(125_000);
  expect(parseTime("45")).toBe(45_000);
  expect(parseTime("0:01.5")).toBe(1_500);
  expect(parseTime("0:01.25")).toBe(1_250);
  expect(parseTime("1:60")).toBeNull();
  expect(parseTime("1:2:3:4")).toBeNull();
  expect(parseTime("abc")).toBeNull();
});

test("formatTime round-trips", () => {
  for (const t of ["0:03", "12:05", "1:02:03", "0:01.5"]) expect(formatTime(parseTime(t)!)).toBe(t);
});

test("parseIntervals reads ranges and hook text", () => {
  const r = parseIntervals("1:02:03 - 1:02:40 he did not see that\n\n# note\n2:15:00–2:15:45\n10 to 20  {braces} \\N ok");
  expect(r.errors).toEqual([]);
  expect(r.intervals).toEqual([
    { start_ms: 3_723_000, end_ms: 3_760_000, hook_text: "he did not see that" },
    { start_ms: 8_100_000, end_ms: 8_145_000, hook_text: null },
    { start_ms: 10_000, end_ms: 20_000, hook_text: "{braces} \\N ok" },
  ]);
});

test("parseIntervals reports each bad line", () => {
  const r = parseIntervals("0:10 - 0:05\n0:00 - 0:00.5\n0:00 - 1:31\nnonsense\n0:00 - 0:10 " + "x".repeat(41));
  expect(r.intervals).toEqual([]);
  expect(r.errors).toHaveLength(5);
  expect(r.errors[0]).toMatch(/^Line 1: the end must be after the start/);
  expect(r.errors[1]).toMatch(/^Line 2: a clip must be 1 to 90 seconds/);
  expect(r.errors[2]).toMatch(/^Line 3: a clip must be 1 to 90 seconds/);
  expect(r.errors[3]).toMatch(/^Line 4: expected/);
  expect(r.errors[4]).toMatch(/^Line 5: hook text is 41 characters/);
});

test("parseIntervals counts emoji as one character and caps at 12 clips", () => {
  expect(parseIntervals("0:00 - 0:05 " + "😀".repeat(40)).errors).toEqual([]);
  const many = Array.from({ length: 13 }, (_, i) => `${i * 10} - ${i * 10 + 5}`).join("\n");
  expect(parseIntervals(many).errors).toEqual(["At most 12 clips per generation (got 13)"]);
  expect(parseIntervals("  \n").errors).toEqual(["Add at least one line of timestamps"]);
});
