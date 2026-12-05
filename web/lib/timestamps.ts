// Parse the "Clip these timestamps" box: one clip per line,
//   <start> - <end> [hook text]
// Times are h:mm:ss, m:ss or seconds, each with optional .fraction.
// Blank lines and lines starting with # are ignored.

export const MAX_INTERVALS = 12;
export const MAX_HOOK_TEXT = 40;
const MIN_LEN_MS = 1000;
const MAX_LEN_MS = 90_000;

export type Interval = { start_ms: number; end_ms: number; hook_text: string | null };
export type ParseResult = { intervals: Interval[]; errors: string[] };

const TIME = String.raw`\d+(?::\d{1,2}){0,2}(?:\.\d{1,3})?`;
const LINE = new RegExp(String.raw`^(${TIME})\s*(?:-|–|—|to)\s*(${TIME})(?:\s+(.*))?$`, "i");

export function parseTime(text: string): number | null {
  const m = /^(\d+(?::\d{1,2}){0,2})(?:\.(\d{1,3}))?$/.exec(text.trim());
  if (!m) return null;
  const parts = m[1].split(":").map(Number);
  // Minutes and seconds after a colon must be below 60.
  if (parts.slice(1).some((p) => p >= 60)) return null;
  const seconds = parts.reduce((acc, p) => acc * 60 + p, 0);
  const frac = m[2] ? Number(m[2].padEnd(3, "0")) : 0;
  return seconds * 1000 + frac;
}

export function formatTime(ms: number): string {
  const total = Math.floor(ms / 1000);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const rest = ms % 1000 ? `.${String(ms % 1000).padStart(3, "0").replace(/0+$/, "")}` : "";
  const mm = h ? String(m).padStart(2, "0") : String(m);
  return `${h ? `${h}:` : ""}${mm}:${String(s).padStart(2, "0")}${rest}`;
}

export function parseIntervals(text: string): ParseResult {
  const intervals: Interval[] = [];
  const errors: string[] = [];
  text.split(/\r?\n/).forEach((raw, i) => {
    const line = raw.trim();
    if (!line || line.startsWith("#")) return;
    const where = `Line ${i + 1}`;
    const m = LINE.exec(line);
    if (!m) {
      errors.push(`${where}: expected "start - end [hook text]", e.g. "1:02:03 - 1:02:40 he did not see that"`);
      return;
    }
    const start = parseTime(m[1]);
    const end = parseTime(m[2]);
    if (start === null || end === null) {
      errors.push(`${where}: minutes and seconds must be below 60`);
      return;
    }
    if (end <= start) {
      errors.push(`${where}: the end must be after the start`);
      return;
    }
    const len = end - start;
    if (len < MIN_LEN_MS || len > MAX_LEN_MS) {
      errors.push(`${where}: a clip must be 1 to 90 seconds long (this one is ${len / 1000} s)`);
      return;
    }
    const hook = (m[3] ?? "").trim();
    const chars = [...hook].length; // code points, as the API counts them
    if (chars > MAX_HOOK_TEXT) {
      errors.push(`${where}: hook text is ${chars} characters; the limit is ${MAX_HOOK_TEXT}`);
      return;
    }
    intervals.push({ start_ms: start, end_ms: end, hook_text: hook || null });
  });
  if (intervals.length + errors.length === 0) errors.push("Add at least one line of timestamps");
  if (intervals.length > MAX_INTERVALS) errors.push(`At most ${MAX_INTERVALS} clips per generation (got ${intervals.length})`);
  return { intervals, errors };
}
