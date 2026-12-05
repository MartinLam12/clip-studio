/**
 * A same-site path from a ?from= parameter, or the fallback. Rejects absolute
 * and protocol-relative URLs, backslashes, and control or space characters
 * (browsers drop tabs and newlines, so "/\t/evil" would become "//evil").
 */
export function safeReturn(from: string | null | undefined, fallback = "/"): string {
  if (!from || !from.startsWith("/") || from.startsWith("//") || from.includes("\\")) return fallback;
  for (let i = 0; i < from.length; i++) {
    const c = from.charCodeAt(i);
    if (c <= 0x20 || c === 0x7f) return fallback;
  }
  return from;
}
