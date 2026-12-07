"""Post tracker API (docs/SPEC.md "API and routes", "Data model > posts"), including T42.

Posts are entered by hand and never change clip state.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.apiclient import api_client
from sqlmodel import select

from app import db
from app.main import create_app
from app.models import Clip, Post
from tests.dbutil import make_clip

URL = "https://www.tiktok.com/@someone/video/7400000000000000000"


@pytest.fixture
def data_dir(tmp_path) -> Path:
    return tmp_path / "data"


@pytest.fixture
def client(data_dir):
    with api_client(create_app(data_dir)) as c:
        yield c


@pytest.fixture
def session(client, data_dir):
    engine = db.make_engine(data_dir / "app.db")
    with db.session(engine) as s:
        yield s
    engine.dispose()


@pytest.fixture
def clip(session) -> Clip:
    c = make_clip(session, clip_id="clp_a")
    c.status = "ready"
    session.add(c)
    session.commit()
    return c


def assert_error(res, status: int, code: str | None = None) -> dict:
    assert res.status_code == status, res.text
    body = res.json()
    assert set(body) == {"code", "message", "retryable"}
    if code is not None:
        assert body["code"] == code, body
    return body


def clip_state(session, clip_id: str) -> tuple:
    session.expire_all()
    c = session.get(Clip, clip_id)
    return (c.status, c.current_revision, c.delivery_revision, c.ready_render_id, c.review_state, c.warnings_json)


def test_t42_log_a_post_and_update_views(client, session, clip):
    before = clip_state(session, "clp_a")
    res = client.post("/clips/clp_a/posts", json={"platform": "TikTok", "url": URL, "notes": "first one"})
    assert res.status_code == 201, res.text
    post = res.json()
    assert post["id"].startswith("pst_")
    assert post["clip_id"] == "clp_a" and post["platform"] == "TikTok" and post["url"] == URL
    assert post["views"] is None and post["views_checked_at"] is None
    assert isinstance(post["posted_at"], int) and post["posted_at"] > 0
    assert post["clip"]["generation_id"] == "gen_0"
    assert clip_state(session, "clp_a") == before

    res = client.patch(f"/posts/{post['id']}", json={"views": 1234})
    assert res.status_code == 200, res.text
    updated = res.json()
    assert updated["views"] == 1234 and updated["views_checked_at"] >= post["posted_at"]
    assert updated["notes"] == "first one" and updated["url"] == URL  # untouched fields kept

    session.expire_all()
    row = session.get(Post, post["id"])
    assert (row.views, row.platform, row.url) == (1234, "TikTok", URL)
    assert clip_state(session, "clp_a") == before

    listed = client.get("/posts").json()
    assert [p["id"] for p in listed["posts"]] == [post["id"]]
    assert listed["posts"][0]["views"] == 1234


def test_views_on_create_set_checked_time_and_posted_at_is_kept(client, clip):
    res = client.post("/clips/clp_a/posts",
                      json={"platform": "YouTube Shorts", "url": "https://youtube.com/shorts/abc",
                            "posted_at": 1_700_000_000_000, "views": 0})
    assert res.status_code == 201, res.text
    p = res.json()
    assert p["posted_at"] == 1_700_000_000_000
    assert p["views"] == 0 and p["views_checked_at"] is not None


def test_patch_views_null_clears_checked_time(client, clip):
    p = client.post("/clips/clp_a/posts", json={"platform": "X", "url": URL, "views": 5}).json()
    res = client.patch(f"/posts/{p['id']}", json={"views": None})
    assert res.status_code == 200, res.text
    assert res.json()["views"] is None and res.json()["views_checked_at"] is None


def test_patch_other_fields_leaves_views_checked_time(client, clip):
    p = client.post("/clips/clp_a/posts", json={"platform": "X", "url": URL, "views": 5}).json()
    res = client.patch(f"/posts/{p['id']}", json={"notes": "pinned", "platform": "Instagram"})
    assert res.status_code == 200, res.text
    out = res.json()
    assert (out["notes"], out["platform"], out["views"]) == ("pinned", "Instagram", 5)
    assert out["views_checked_at"] == p["views_checked_at"]


@pytest.mark.parametrize("body", [
    {"platform": "TikTok"},  # no url
    {"url": URL},  # no platform
    {"platform": "", "url": URL},
    {"platform": "x" * 41, "url": URL},
    {"platform": "TikTok", "url": "javascript:alert(1)"},
    {"platform": "TikTok", "url": "ftp://example.com/v"},
    {"platform": "TikTok", "url": "https://"},
    {"platform": "TikTok", "url": "not a url"},
    {"platform": "TikTok", "url": "https://user:pw@example.com/v"},
    {"platform": "TikTok", "url": "https://example.com/" + "a" * 2000},
    {"platform": "TikTok", "url": URL, "views": -1},
    {"platform": "TikTok", "url": URL, "views": 1.5},
    {"platform": "TikTok", "url": URL, "views": "12"},
    {"platform": "TikTok", "url": URL, "posted_at": -5},
    {"platform": "TikTok", "url": URL, "notes": "n" * 2001},
    {"platform": "TikTok", "url": URL, "status": "posted"},  # unknown field
])
def test_invalid_posts_are_rejected_and_nothing_is_stored(client, session, clip, body):
    assert_error(client.post("/clips/clp_a/posts", json=body), 422)
    session.expire_all()
    assert session.exec(select(Post)).all() == []


def test_invalid_patch_is_rejected_and_not_saved(client, clip):
    p = client.post("/clips/clp_a/posts", json={"platform": "X", "url": URL}).json()
    assert_error(client.patch(f"/posts/{p['id']}", json={"url": "javascript:alert(1)"}), 422)
    assert_error(client.patch(f"/posts/{p['id']}", json={"platform": None}), 422)
    assert_error(client.patch(f"/posts/{p['id']}", json={"url": None}), 422)
    assert client.get("/posts").json()["posts"][0]["url"] == URL


def test_unknown_clip_or_post_is_404(client, session, clip):
    assert_error(client.post("/clips/clp_nope/posts", json={"platform": "X", "url": URL}), 404, "not_found")
    assert_error(client.patch("/posts/pst_nope", json={"views": 1}), 404, "not_found")
    session.expire_all()
    assert session.exec(select(Post)).all() == []


def test_same_url_twice_for_a_clip_is_409(client, clip):
    assert client.post("/clips/clp_a/posts", json={"platform": "X", "url": URL}).status_code == 201
    assert_error(client.post("/clips/clp_a/posts", json={"platform": "X", "url": URL}), 409, "duplicate_post")
    assert len(client.get("/posts").json()["posts"]) == 1


def test_list_is_newest_first_with_clip_details_and_pages(client, session, clip):
    make_clip(session, clip_id="clp_b", n=1)
    for i, cid in enumerate(["clp_a", "clp_b", "clp_a"]):
        res = client.post(f"/clips/{cid}/posts",
                          json={"platform": "X", "url": f"https://x.com/p/{i}", "posted_at": 1_000 + i})
        assert res.status_code == 201, res.text
    body = client.get("/posts").json()
    assert [p["url"][-1] for p in body["posts"]] == ["2", "1", "0"]
    first = body["posts"][0]["clip"]
    assert first["id"] == "clp_a" and first["generation_id"] == "gen_0"
    assert (first["start_ms"], first["end_ms"]) == (0, 10_000)
    assert first["status"] == "ready"
    assert first["source_url"] == "https://www.twitch.tv/videos/1"
    assert "hook_text" in first and "rank" in first

    page = client.get("/posts", params={"limit": 2}).json()
    assert len(page["posts"]) == 2 and page["next_offset"] == 2
    rest = client.get("/posts", params={"limit": 2, "offset": 2}).json()
    assert len(rest["posts"]) == 1 and rest["next_offset"] is None

    only_b = client.get("/posts", params={"clip_id": "clp_b"}).json()
    assert [p["clip_id"] for p in only_b["posts"]] == ["clp_b"]
