// The API rejects mutations without this session's CSRF token
// (backend/app/security.py). GET /session sets the session cookie on the
// request context and returns the token for the X-CSRF-Token header.
import { expect, type APIRequestContext } from "@playwright/test";

export async function csrfHeaders(request: APIRequestContext): Promise<Record<string, string>> {
  const res = await request.get("/api/session");
  expect(res.ok(), `GET /api/session: ${res.status()}`).toBeTruthy();
  const { csrf_token } = (await res.json()) as { csrf_token: string };
  return { "X-CSRF-Token": csrf_token };
}
