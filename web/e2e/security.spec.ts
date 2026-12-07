// T45 through the real Next /api proxy (backend/app/security.py). A
// DNS-rebinding page reaches Next with its own Host; the proxy passes that on
// as X-Forwarded-Host, which the API must refuse. Fails if Next stops sending it.
import { expect, test } from "@playwright/test";
import { csrfHeaders } from "./csrf";

test("rebound Host, foreign Origin and missing token are refused through the proxy", async ({ request, baseURL }) => {
  const WEB_PORT = new URL(baseURL!).port;
  for (const path of ["/api/generations", "/api/session"]) {
    const rebound = await request.get(path, { headers: { Host: `evil.example:${WEB_PORT}` } });
    expect(rebound.status(), path).toBe(400);
    expect((await rebound.json()).code).toBe("bad_host");
  }

  const foreign = await request.get("/api/generations", { headers: { Origin: "http://evil.example" } });
  expect(foreign.status()).toBe(403);
  expect((await foreign.json()).code).toBe("bad_origin");

  const crossSite = await request.get("/api/generations", { headers: { "Sec-Fetch-Site": "cross-site" } });
  expect(crossSite.status()).toBe(403);

  const noToken = await request.post("/api/profiles", { data: { name: "Nope" } });
  expect(noToken.status()).toBe(403);
  expect((await noToken.json()).code).toBe("csrf_missing");

  const form = await request.post("/api/profiles", {
    headers: { ...(await csrfHeaders(request)), "Content-Type": "application/x-www-form-urlencoded" },
    data: "name=Nope",
  });
  expect(form.status()).toBe(415);

  // The normal path still works.
  const ok = await request.get("/api/generations");
  expect(ok.status()).toBe(200);
});
