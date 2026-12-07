"""T45: bad Host, bad Origin, missing CSRF token and path traversal are all rejected.

docs/SPEC.md "Security and rights": bind to 127.0.0.1; check Host and Origin;
no wildcard CORS; JSON-only mutations with a per-session CSRF token; imports
resolve under one import root (no escaping symlinks, regular files only);
served files are looked up by ID only.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from app import db
from app.files import ImportRejected, resolve_import_path
from app.main import create_app
from app.models import Asset, Candidate, Clip, ClipSpecRow, Generation, Render, StreamerProfile, Vod, new_id
from app.security import CSRF_HEADER, SESSION_COOKIE
from tests.apiclient import API_BASE, api_client

URL = "https://www.twitch.tv/videos/123456789"
WEB_ORIGIN = "http://127.0.0.1:3000"


def gen_body(**over) -> dict:
    return {"source_url": URL, "permission_confirmed": True, "mode": "manual",
            "intervals": [{"start_ms": 10_000, "end_ms": 30_000}]} | over


@pytest.fixture
def data_dir(tmp_path) -> Path:
    return tmp_path / "data"


@pytest.fixture
def raw(data_dir):
    """A client with a loopback Host but no CSRF token."""
    with TestClient(create_app(data_dir), base_url=API_BASE) as c:
        yield c


@pytest.fixture
def client(data_dir):
    with api_client(create_app(data_dir)) as c:
        yield c


def count(data_dir: Path, model) -> int:
    with db.session(db.make_engine(data_dir / "app.db")) as s:
        return len(s.exec(select(model)).all())


def assert_error(res, status: int, code: str) -> None:
    assert res.status_code == status, res.text
    body = res.json()
    assert body["code"] == code, body
    assert body["message"] and body["retryable"] is False


# --- Host -----------------------------------------------------------------

@pytest.mark.parametrize("host", [
    "evil.example",
    "evil.example:8000",
    "127.0.0.1.evil.example",
    "localhost.evil.example:8000",
    "0.0.0.0:8000",
    "192.168.1.5:8000",
    "127.0.0.1:notaport",
    "[::1",
    "",
])
def test_bad_host_rejected_on_reads_and_mutations(raw, client, data_dir, host):
    assert_error(raw.get("/generations", headers={"host": host}), 400, "bad_host")
    assert_error(raw.get("/session", headers={"host": host}), 400, "bad_host")
    res = client.post("/generations", json=gen_body(), headers={"host": host, "Idempotency-Key": "k1"})
    assert_error(res, 400, "bad_host")
    assert count(data_dir, Generation) == 0


@pytest.mark.parametrize("host", ["127.0.0.1:8000", "localhost:8000", "[::1]:8000", "127.0.0.1", "localhost"])
def test_loopback_hosts_allowed(raw, host):
    assert raw.get("/generations", headers={"host": host}).status_code == 200


def test_testclient_default_host_is_rejected(data_dir):
    # TestClient's default Host is "testserver": not loopback.
    with TestClient(create_app(data_dir)) as c:
        assert_error(c.get("/profiles"), 400, "bad_host")


@pytest.mark.parametrize("fwd", ["evil.example", "evil.example:3000", "127.0.0.1:3000, evil.example"])
def test_bad_forwarded_host_rejected(raw, fwd):
    # The Next proxy passes the browser's Host as X-Forwarded-Host; a DNS
    # rebinding page shows up there even when Host is the loopback target.
    assert_error(raw.get("/generations", headers={"x-forwarded-host": fwd}), 400, "bad_host")


def test_loopback_forwarded_host_allowed(raw):
    assert raw.get("/generations", headers={"x-forwarded-host": "127.0.0.1:3000"}).status_code == 200


# --- Origin ---------------------------------------------------------------

@pytest.mark.parametrize("origin", [
    "http://evil.example",
    "https://127.0.0.1:3000",
    "http://127.0.0.1:9999",
    "http://127.0.0.1:3000.evil.example",
    "null",
    "",
])
def test_bad_origin_rejected(client, data_dir, origin):
    assert_error(client.get("/generations", headers={"origin": origin}), 403, "bad_origin")
    assert_error(client.get("/session", headers={"origin": origin}), 403, "bad_origin")
    res = client.post("/generations", json=gen_body(), headers={"origin": origin, "Idempotency-Key": "k1"})
    assert_error(res, 403, "bad_origin")
    res = client.post("/profiles", json={"name": "X"}, headers={"origin": origin})
    assert_error(res, 403, "bad_origin")
    assert count(data_dir, Generation) == 0
    assert count(data_dir, StreamerProfile) == 0


def test_no_cors_headers_and_preflight_fails(client):
    res = client.get("/generations", headers={"origin": WEB_ORIGIN})
    assert res.status_code == 200
    assert "access-control-allow-origin" not in res.headers
    pre = client.options("/profiles", headers={"origin": "http://evil.example",
                                               "access-control-request-method": "POST"})
    assert pre.status_code == 403
    assert "access-control-allow-origin" not in pre.headers


def test_allowed_origin_mutation_succeeds(client):
    res = client.post("/profiles", json={"name": "Lacy"}, headers={"origin": WEB_ORIGIN})
    assert res.status_code == 201, res.text


def test_allowed_origins_configurable(data_dir, monkeypatch):
    with api_client(create_app(data_dir, allowed_origins=["http://127.0.0.1:3100"])) as c:
        assert c.get("/generations", headers={"origin": "http://127.0.0.1:3100"}).status_code == 200
        assert_error(c.get("/generations", headers={"origin": WEB_ORIGIN}), 403, "bad_origin")
    monkeypatch.setenv("CLIPSTUDIO_ALLOWED_ORIGINS", "http://localhost:4000, http://127.0.0.1:4000")
    with api_client(create_app(data_dir)) as c:
        assert c.get("/generations", headers={"origin": "http://localhost:4000"}).status_code == 200
        assert_error(c.get("/generations", headers={"origin": WEB_ORIGIN}), 403, "bad_origin")


def test_wildcard_origin_config_refused(data_dir):
    with pytest.raises(ValueError):
        create_app(data_dir, allowed_origins=["*"])


# --- CSRF -----------------------------------------------------------------

MUTATIONS = [
    ("POST", "/profiles", {"name": "X"}),
    ("PATCH", "/profiles/prf_x", {"name": "Y"}),
    ("POST", "/generations", gen_body()),
    ("POST", "/generations/gen_x/cancel", None),
    ("POST", "/generations/gen_x/retry", None),
    ("POST", "/clips/clp_x/specs", {"base_revision": 1, "spec": {}}),
    ("POST", "/jobs/1/retry", None),
    ("POST", "/clips/clp_x/posts", {"platform": "tiktok", "url": "https://example.com/p"}),
    ("PATCH", "/posts/pst_x", {"views": 3}),
    ("DELETE", "/vods/vod_x", None),
    ("PUT", "/profiles/prf_x", {"name": "Y"}),
]


@pytest.mark.parametrize("method,path,body", MUTATIONS)
def test_missing_csrf_token_rejected(raw, data_dir, method, path, body):
    raw.get("/session")  # has the session cookie, but sends no token
    res = raw.request(method, path, json=body, headers={"Idempotency-Key": "k1", "origin": WEB_ORIGIN})
    assert_error(res, 403, "csrf_missing")
    assert count(data_dir, Generation) == 0
    assert count(data_dir, StreamerProfile) == 0


def test_wrong_or_unbound_csrf_token_rejected(data_dir):
    app = create_app(data_dir)
    # Only `a` runs the app's lifespan; the others' requests are rejected
    # before any route (or database) is reached.
    with api_client(app) as a:
        b = api_client(app)
        token_a = a.headers[CSRF_HEADER]
        assert token_a != b.headers[CSRF_HEADER], "each session gets its own token"
        # b's cookie with a's token
        assert_error(b.post("/profiles", json={"name": "X"}, headers={CSRF_HEADER: token_a}), 403, "csrf_invalid")
        # garbage token
        assert_error(a.post("/profiles", json={"name": "X"}, headers={CSRF_HEADER: "0" * 64}), 403, "csrf_invalid")
        # a's token without any session cookie
        bare = TestClient(app, base_url=API_BASE)
        assert_error(bare.post("/profiles", json={"name": "X"}, headers={CSRF_HEADER: token_a}),
                     403, "csrf_invalid")
        # forged cookie with a's token
        forged = TestClient(app, base_url=API_BASE, cookies={SESSION_COOKIE: "forged"})
        assert_error(forged.post("/profiles", json={"name": "X"}, headers={CSRF_HEADER: token_a}),
                     403, "csrf_invalid")
        # a's own token still works
        assert a.post("/profiles", json={"name": "A"}).status_code == 201
    assert count(data_dir, StreamerProfile) == 1


def test_token_from_another_app_instance_rejected(data_dir, tmp_path):
    # A restarted backend has a new secret: old tokens stop working.
    with api_client(create_app(data_dir)) as old:
        token, cookie = old.headers[CSRF_HEADER], old.cookies[SESSION_COOKIE]
    with TestClient(create_app(data_dir), base_url=API_BASE, cookies={SESSION_COOKIE: cookie}) as new:
        assert_error(new.post("/profiles", json={"name": "X"}, headers={CSRF_HEADER: token}), 403, "csrf_invalid")


def test_session_issues_token_and_cookie(raw):
    res = raw.get("/session")
    assert res.status_code == 200
    token = res.json()["csrf_token"]
    assert len(token) >= 32
    cookie = res.headers["set-cookie"]
    assert f"{SESSION_COOKIE}=" in cookie
    lowered = cookie.lower()
    assert "httponly" in lowered and "samesite=strict" in lowered and "path=/" in lowered
    assert res.headers.get("cache-control") == "no-store"
    # Same session again: same token, no new cookie (tabs share one session).
    again = raw.get("/session")
    assert again.json()["csrf_token"] == token
    assert "set-cookie" not in again.headers
    ok = raw.post("/profiles", json={"name": "Lacy"}, headers={CSRF_HEADER: token})
    assert ok.status_code == 201, ok.text


@pytest.mark.parametrize("ctype", [
    "application/x-www-form-urlencoded",
    "multipart/form-data; boundary=x",
    "text/plain",
    "application/jsonx",
])
def test_non_json_mutation_rejected(client, data_dir, ctype):
    res = client.post("/profiles", content=b'{"name": "X"}', headers={"content-type": ctype})
    assert_error(res, 415, "json_only")
    assert count(data_dir, StreamerProfile) == 0


def test_body_without_content_type_rejected(client, data_dir):
    res = client.post("/profiles", content=b'{"name": "X"}', headers={"content-type": ""})
    assert_error(res, 415, "json_only")
    assert count(data_dir, StreamerProfile) == 0


def test_json_with_charset_and_empty_post_allowed(client):
    res = client.post("/profiles", content=b'{"name": "X"}',
                      headers={"content-type": "application/json; charset=utf-8"})
    assert res.status_code == 201, res.text
    # A body-less POST (cancel) passes the checks and reaches the route.
    assert_error(client.post("/generations/gen_nope/cancel"), 404, "not_found")


@pytest.mark.parametrize("method,path", [("GET", "/vods/vod_x/frames"), ("GET", "/generations"),
                                         ("GET", "/session"), ("POST", "/profiles")])
def test_cross_site_fetch_metadata_rejected(client, data_dir, method, path):
    # A cross-site <img src> sends no Origin, but the browser marks it cross-site.
    res = client.request(method, path, json={"name": "X"} if method == "POST" else None,
                         headers={"sec-fetch-site": "cross-site"})
    assert_error(res, 403, "bad_origin")
    assert count(data_dir, StreamerProfile) == 0


@pytest.mark.parametrize("site", ["same-origin", "none", "same-site"])
def test_other_fetch_sites_allowed(client, site):
    assert client.get("/generations", headers={"sec-fetch-site": site}).status_code == 200


def test_websocket_refused(client):
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect) as e:
        with client.websocket_connect("/generations"):
            pass
    assert e.value.code == 1008  # the middleware's policy close, not the router's "no route"


def test_reads_need_no_token(raw):
    assert raw.get("/generations").status_code == 200
    assert raw.get("/profiles").status_code == 200
    assert raw.head("/generations").status_code in (200, 405)


# --- path traversal ---------------------------------------------------------

def _seed_render(data_dir: Path, relative_path: str) -> str:
    """A ready render whose asset row points at ``relative_path``."""
    with db.session(db.make_engine(data_dir / "app.db")) as s:
        vod = Vod(id=new_id("vod"), source_url=URL, platform="twitch", state="ready")
        gen = Generation(id=new_id("gen"), vod_id=vod.id, mode="manual", state="completed",
                         request_key=new_id("key"), request_hash="h")
        cand = Candidate(id=new_id("cnd"), vod_id=vod.id, origin="manual", start_ms=0, end_ms=20_000)
        clip = Clip(id=new_id("clp"), generation_id=gen.id, candidate_id=cand.id, status="ready",
                    current_revision=1)
        spec = ClipSpecRow(clip_id=clip.id, revision=1, schema_version=1, spec_json="{}", content_hash="h")
        asset = Asset(id=new_id("ast"), vod_id=vod.id, kind="render", relative_path=relative_path,
                      sha256="0" * 64, size_bytes=13, state="ready")
        render = Render(id=new_id("rnd"), clip_id=clip.id, spec_revision=1, kind="final", status="ready",
                        asset_id=asset.id)
        clip.ready_render_id = render.id
        for row in (vod, gen, cand, clip, spec, asset, render):
            s.add(row)
            s.flush()
        s.commit()
        return render.id


def test_served_files_looked_up_by_id_only(client, data_dir):
    (data_dir / "secret.txt").write_text("secret")
    # Encoded only: httpx would normalise a literal "/../" before sending it.
    for path in ["/renders/..%2F..%2Fapp.db/file", "/renders/%2e%2e/file", "/renders/%2e%2e%2fapp.db/file",
                 "/exports/..%2Fsecret.txt/file"]:
        res = client.get(path)
        assert res.status_code in (404, 422), (path, res.status_code)
        assert b"secret" not in res.content and b"SQLite" not in res.content
    for name in ["../app.db", "../../secret.txt", "/etc/passwd", "clip.mp4/../../app.db"]:
        res = client.get("/exports/exp_x/file", params={"file": name})
        assert_error(res, 422, "invalid")


@pytest.mark.parametrize("rel", ["../outside.mp4", "/etc/passwd", "clips/../../outside.mp4", ""])
def test_tampered_asset_path_not_served(client, data_dir, tmp_path, rel):
    (tmp_path / "outside.mp4").write_bytes(b"outside-bytes")
    render_id = _seed_render(data_dir, rel)
    res = client.get(f"/renders/{render_id}/file")
    assert_error(res, 410, "file_missing")
    assert b"outside-bytes" not in res.content


def test_symlink_escaping_data_dir_not_served(client, data_dir, tmp_path):
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"outside-bytes")
    (data_dir / "clips").mkdir(parents=True, exist_ok=True)
    os.symlink(outside, data_dir / "clips" / "link.mp4")
    render_id = _seed_render(data_dir, "clips/link.mp4")
    res = client.get(f"/renders/{render_id}/file")
    assert_error(res, 410, "file_missing")
    assert b"outside-bytes" not in res.content


@pytest.mark.parametrize("path", ["../../etc/passwd", "/etc/passwd", "imports/../../app.db"])
def test_import_path_refused_while_imports_are_disabled(client, data_dir, path):
    # Import ingest is not built: every import_path is refused before any row
    # exists. The traversal rules themselves are tested on resolve_import_path below.
    res = client.post("/generations", json=gen_body(source_url=None, import_path=path),
                      headers={"Idempotency-Key": f"k-{path}"})
    assert_error(res, 422, "import_unavailable")
    assert count(data_dir, Generation) == 0
    assert count(data_dir, Vod) == 0


# --- import root resolver ---------------------------------------------------

@pytest.fixture
def import_root(tmp_path) -> Path:
    root = tmp_path / "imports"
    (root / "sub").mkdir(parents=True)
    (root / "a.mp4").write_bytes(b"a")
    (root / "sub" / "b.mp4").write_bytes(b"b")
    (tmp_path / "outside.mp4").write_bytes(b"x")
    return root


def test_import_inside_root_resolves(import_root):
    assert resolve_import_path(import_root, "a.mp4") == (import_root / "a.mp4").resolve()
    assert resolve_import_path(import_root, "sub/b.mp4") == (import_root / "sub" / "b.mp4").resolve()
    assert resolve_import_path(import_root, str(import_root / "sub" / "b.mp4")) == \
        (import_root / "sub" / "b.mp4").resolve()
    os.symlink(import_root / "a.mp4", import_root / "inner_link.mp4")
    assert resolve_import_path(import_root, "inner_link.mp4") == (import_root / "a.mp4").resolve()


@pytest.mark.parametrize("make,path,code", [
    (None, "../outside.mp4", "import_outside_root"),
    (None, "sub/../../outside.mp4", "import_outside_root"),
    (None, "/etc/hosts", "import_outside_root"),
    (None, "missing.mp4", "import_missing"),
    (None, "sub", "import_not_file"),
    (None, "", "import_path"),
    (None, "a\x00.mp4", "import_path"),
    ("escape_link", "escape.mp4", "import_outside_root"),
    ("dir_link", "linked_dir/outside.mp4", "import_outside_root"),
    ("fifo", "pipe.mp4", "import_not_file"),
])
def test_import_traversal_rejected(import_root, tmp_path, make, path, code):
    if make == "escape_link":
        os.symlink(tmp_path / "outside.mp4", import_root / "escape.mp4")
    elif make == "dir_link":
        os.symlink(tmp_path, import_root / "linked_dir")
    elif make == "fifo":
        os.mkfifo(import_root / "pipe.mp4")
    with pytest.raises(ImportRejected) as e:
        resolve_import_path(import_root, path)
    assert e.value.code == code
