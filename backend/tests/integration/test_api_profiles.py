"""Profiles API and the layout-setup frames endpoint (docs/SPEC.md "API and routes")."""

from __future__ import annotations

import base64
import hashlib
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from tests.apiclient import api_client

from app import db
from app.main import create_app
from app.media import probe
from app.models import Asset, Vod

FACE = {"x": 0.776, "y": 0.704, "w": 0.208, "h": 0.278}
GAME = {"x": 0.0, "y": 0.0, "w": 0.75, "h": 1.0}


@pytest.fixture
def data_dir(tmp_path) -> Path:
    return tmp_path / "data"


@pytest.fixture
def client(data_dir):
    with api_client(create_app(data_dir)) as c:
        yield c


def stacked(**kw) -> dict:
    body = {"name": "Lacy", "face_rect": FACE, "game_rect": GAME, "source_width": 1920, "source_height": 1080,
            "default_preset": "stacked-facecam"}
    body.update(kw)
    return body


def assert_error(res, status: int, code: str | None = None) -> dict:
    assert res.status_code == status, res.text
    body = res.json()
    assert set(body) == {"code", "message", "retryable"}
    if code is not None:
        assert body["code"] == code
    return body


# --- profiles -------------------------------------------------------------

def test_create_get_list_profile(client):
    res = client.post("/profiles", json=stacked())
    assert res.status_code == 201, res.text
    p = res.json()
    assert p["id"].startswith("prf_")
    assert p["face_rect"] == FACE and p["game_rect"] == GAME
    assert p["confirmed"] is False  # draft unless confirmed
    assert p["rights_confirmed_at"] is None
    assert client.get(f"/profiles/{p['id']}").json() == p
    assert client.get("/profiles").json() == {"profiles": [p]}


def test_patch_confirms_and_moves_boxes(client):
    pid = client.post("/profiles", json=stacked()).json()["id"]
    face2 = {"x": 0.7, "y": 0.6, "w": 0.3, "h": 0.4}
    res = client.patch(f"/profiles/{pid}", json={"face_rect": face2, "confirmed": True, "rights_confirmed": True})
    assert res.status_code == 200, res.text
    p = res.json()
    assert p["face_rect"] == face2 and p["game_rect"] == GAME and p["confirmed"] is True
    stamp = p["rights_confirmed_at"]
    assert isinstance(stamp, int)
    # Confirming rights again keeps the first timestamp; false clears it.
    assert client.patch(f"/profiles/{pid}", json={"rights_confirmed": True}).json()["rights_confirmed_at"] == stamp
    assert client.patch(f"/profiles/{pid}", json={"rights_confirmed": False}).json()["rights_confirmed_at"] is None


def test_changing_boxes_unconfirms_unless_confirmed_again(client):
    pid = client.post("/profiles", json=stacked(confirmed=True)).json()["id"]
    assert client.patch(f"/profiles/{pid}", json={"credit": "x"}).json()["confirmed"] is True
    face2 = {"x": 0.7, "y": 0.6, "w": 0.3, "h": 0.4}
    assert client.patch(f"/profiles/{pid}", json={"face_rect": face2}).json()["confirmed"] is False
    assert client.patch(f"/profiles/{pid}", json={"confirmed": True}).json()["confirmed"] is True
    p = client.patch(f"/profiles/{pid}", json={"source_width": 1280, "source_height": 720, "confirmed": True})
    assert p.json()["confirmed"] is True
    assert client.patch(f"/profiles/{pid}", json={"face_rect": face2}).json()["confirmed"] is True  # unchanged


def test_patch_null_clears_optional_but_not_required_fields(client):
    pid = client.post("/profiles", json=stacked(default_preset=None, language="en")).json()["id"]
    p = client.patch(f"/profiles/{pid}", json={"game_rect": None, "language": None}).json()
    assert p["game_rect"] is None and p["language"] is None
    assert_error(client.patch(f"/profiles/{pid}", json={"name": None}), 422)
    assert_error(client.patch(f"/profiles/{pid}", json={"confirmed": None}), 422)


@pytest.mark.parametrize("body", [
    stacked(face_rect={"x": 0.9, "y": 0, "w": 0.2, "h": 0.5}),  # x + w > 1
    stacked(face_rect={"x": 0, "y": 0, "w": 0, "h": 0.5}),  # zero area
    stacked(face_rect={"x": -0.1, "y": 0, "w": 0.5, "h": 0.5}),
    stacked(game_rect=None),  # stacked needs both boxes
    stacked(default_preset="talking-head", face_rect=None),
    stacked(source_width=None, source_height=None),  # boxes need a source size
    stacked(source_height=None),
    stacked(default_preset="filter_complex"),
    stacked(name=""),
    stacked(extra="x"),
    stacked(source_width=0),
])
def test_invalid_profiles_are_rejected(client, body):
    assert_error(client.post("/profiles", json=body), 422)
    assert client.get("/profiles").json() == {"profiles": []}


def test_patch_that_breaks_the_profile_is_rejected_and_not_saved(client):
    pid = client.post("/profiles", json=stacked()).json()["id"]
    assert_error(client.patch(f"/profiles/{pid}", json={"face_rect": None}), 422, "invalid_profile")
    assert client.get(f"/profiles/{pid}").json()["face_rect"] == FACE


def test_unknown_profile_is_404(client):
    assert_error(client.get("/profiles/prf_nope"), 404, "not_found")
    assert_error(client.patch("/profiles/prf_nope", json={"name": "x"}), 404, "not_found")


def test_nan_in_a_rect_is_rejected(client):
    res = client.post("/profiles", content=b'{"name":"a","source_width":1920,"source_height":1080,'
                                            b'"face_rect":{"x":NaN,"y":0,"w":0.5,"h":0.5}}',
                      headers={"content-type": "application/json"})
    assert_error(res, 422)


# --- frames ---------------------------------------------------------------

@pytest.fixture(scope="module")
def section_file(fixtures, tmp_path_factory) -> Path:
    """flash_beep.mp4 cut like a yt-dlp section: pts keep the 1 s gap (video starts at 1.0 s).

    Registered as a section requested at VOD 100 s, so the flash at file 3.0-3.1 s is VOD 103.0-103.1 s.
    """
    out, meta = fixtures
    path = tmp_path_factory.mktemp("section") / "section.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-ss", "1", "-i", str(out / meta["flash_beep"]["file"]), "-copyts",
         "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-ar", "48000",
         str(path)],
        check=True, capture_output=True, timeout=120,
    )
    assert probe(path).video_start_s == pytest.approx(1.0, abs=0.02)
    return path


def add_vod(data_dir: Path, vod_id: str = "vod_1") -> None:
    engine = db.make_engine(data_dir / "app.db")
    with db.session(engine) as s:
        s.add(Vod(id=vod_id, source_url="https://www.twitch.tv/videos/1", platform="twitch", state="ready"))
        s.commit()
    engine.dispose()


def add_video(data_dir: Path, src: Path, *, vod_id: str = "vod_1", asset_id: str, offset_ms: int,
              kind: str = "section") -> None:
    rel = Path("media") / vod_id / "source" / f"{asset_id}.mp4"
    dest = data_dir / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dest)
    engine = db.make_engine(data_dir / "app.db")
    with db.session(engine) as s:
        s.add(Asset(id=asset_id, vod_id=vod_id, kind=kind, relative_path=str(rel),
                    sha256=hashlib.sha256(dest.read_bytes()).hexdigest(), size_bytes=dest.stat().st_size,
                    offset_ms=offset_ms))
        s.commit()
    engine.dispose()


def jpeg_gray(data_url: str) -> np.ndarray:
    assert data_url.startswith("data:image/jpeg;base64,")
    jpeg = base64.b64decode(data_url.split(",", 1)[1])
    assert jpeg[:2] == b"\xff\xd8"
    res = subprocess.run(["ffmpeg", "-v", "error", "-f", "image2pipe", "-c:v", "mjpeg", "-i", "pipe:0",
                          "-f", "rawvideo", "-pix_fmt", "gray", "pipe:1"],
                         input=jpeg, capture_output=True, check=True, timeout=30)
    return np.frombuffer(res.stdout, dtype=np.uint8).reshape(1080, 1920)


def test_frames_are_seeked_on_the_vod_timeline(client, data_dir, section_file):
    add_vod(data_dir)
    add_video(data_dir, section_file, asset_id="sec_a", offset_ms=100_000)
    res = client.get("/vods/vod_1/frames", params={"t": "103050,102900,103200"})
    assert res.status_code == 200, res.text
    body = res.json()
    assert [f["t_ms"] for f in body["frames"]] == [103_050, 102_900, 103_200]
    assert all((f["width"], f["height"], f["asset_id"]) == (1920, 1080, "sec_a") for f in body["frames"])
    means = [jpeg_gray(f["image"]).mean() for f in body["frames"]]
    assert means[0] > 200, means  # inside the flash
    assert means[1] < 128 and means[2] < 128, means  # just before and after
    (avail,) = body["available"]
    assert avail["asset_id"] == "sec_a"
    assert avail["start_ms"] == pytest.approx(101_000, abs=20)  # content starts 1 s into the section
    assert avail["end_ms"] == pytest.approx(115_000, abs=50)


def test_default_frames_come_from_different_sections(client, data_dir, section_file):
    add_vod(data_dir)
    for i, offset in enumerate((100_000, 3_600_000, 7_200_000)):
        add_video(data_dir, section_file, asset_id=f"sec_{i}", offset_ms=offset)
    body = client.get("/vods/vod_1/frames").json()
    assert [f["asset_id"] for f in body["frames"]] == ["sec_0", "sec_1", "sec_2"]
    for f, a in zip(body["frames"], body["available"]):
        assert a["start_ms"] <= f["t_ms"] < a["end_ms"]
        jpeg_gray(f["image"])


def test_time_outside_fetched_video_is_rejected(client, data_dir, section_file):
    add_vod(data_dir)
    add_video(data_dir, section_file, asset_id="sec_a", offset_ms=100_000)
    # 100.5 s is inside the requested section but before its first keyframe.
    for t in ("100500", "50000", "116000"):
        assert_error(client.get("/vods/vod_1/frames", params={"t": t}), 422, "t_not_available")


@pytest.mark.parametrize("t", ["-1", "1.5", "abc", "1,2,3,4", "1;2", "１２", "99999999999999"])
def test_bad_t_is_rejected(client, data_dir, section_file, t):
    add_vod(data_dir)
    add_video(data_dir, section_file, asset_id="sec_a", offset_ms=100_000)
    assert_error(client.get("/vods/vod_1/frames", params={"t": t}), 422)


def test_frames_for_unknown_vod_or_vod_without_video(client, data_dir):
    assert_error(client.get("/vods/vod_nope/frames"), 404, "not_found")
    add_vod(data_dir)
    assert_error(client.get("/vods/vod_1/frames"), 409, "no_video")


def test_profile_names_its_newest_vod_with_video_for_setup(client, data_dir, section_file):
    prof = client.post("/profiles", json={"name": "Lacy"}).json()
    assert prof["frames_vod_id"] is None
    engine = db.make_engine(data_dir / "app.db")
    with db.session(engine) as s:
        s.add(Vod(id="vod_old", profile_id=prof["id"], source_url="https://www.twitch.tv/videos/1",
                  platform="twitch", state="ready", created_at=1_000))
        s.add(Vod(id="vod_new_no_video", profile_id=prof["id"], source_url="https://www.twitch.tv/videos/2",
                  platform="twitch", state="ready", created_at=3_000))
        s.add(Vod(id="vod_other", source_url="https://www.twitch.tv/videos/3", platform="twitch",
                  state="ready", created_at=4_000))
        s.commit()
    engine.dispose()
    add_video(data_dir, section_file, vod_id="vod_old", asset_id="sec_old", offset_ms=0)
    add_video(data_dir, section_file, vod_id="vod_other", asset_id="sec_other", offset_ms=0)
    assert client.get(f"/profiles/{prof['id']}").json()["frames_vod_id"] == "vod_old"


def test_profile_created_from_a_vod_links_it_once(client, data_dir, section_file):
    """Setup from the gallery banner: the new profile is linked to that VOD (if it has none)."""
    add_vod(data_dir)
    add_video(data_dir, section_file, asset_id="sec_a", offset_ms=0)
    first = client.post("/profiles", json={"name": "Lacy", "vod_id": "vod_1"})
    assert first.status_code == 201, first.text
    assert first.json()["frames_vod_id"] == "vod_1"
    assert "vod_id" not in first.json()
    # A VOD that already has a profile keeps it.
    second = client.post("/profiles", json={"name": "Other", "vod_id": "vod_1"}).json()
    assert second["frames_vod_id"] is None
    assert client.get(f"/profiles/{first.json()['id']}").json()["frames_vod_id"] == "vod_1"


def test_profile_for_unknown_vod_is_rejected_and_not_created(client):
    assert_error(client.post("/profiles", json={"name": "Lacy", "vod_id": "vod_nope"}), 422, "unknown_vod")
    assert client.get("/profiles").json()["profiles"] == []


def test_audio_asset_is_not_used_for_frames(client, data_dir, section_file):
    add_vod(data_dir)
    add_video(data_dir, section_file, asset_id="aud_a", offset_ms=0, kind="audio")
    assert_error(client.get("/vods/vod_1/frames"), 409, "no_video")


def test_asset_path_outside_data_dir_is_refused(client, data_dir, section_file):
    add_vod(data_dir)
    engine = db.make_engine(data_dir / "app.db")
    with db.session(engine) as s:
        s.add(Asset(id="sec_x", vod_id="vod_1", kind="section", relative_path="../../etc/passwd",
                    sha256="0" * 64, size_bytes=1, offset_ms=0))
        s.commit()
    engine.dispose()
    assert_error(client.get("/vods/vod_1/frames"), 409, "asset_path")


def test_one_unreadable_section_does_not_block_the_others(client, data_dir, section_file, tmp_path):
    add_vod(data_dir)
    junk = tmp_path / "junk.mp4"
    junk.write_bytes(b"not a video")
    add_video(data_dir, junk, asset_id="sec_bad", offset_ms=0)
    add_video(data_dir, section_file, asset_id="sec_ok", offset_ms=100_000)
    body = client.get("/vods/vod_1/frames").json()
    assert [a["asset_id"] for a in body["available"]] == ["sec_ok"]
    assert len(body["frames"]) == 3


def test_only_unreadable_sections_is_409(client, data_dir, tmp_path):
    add_vod(data_dir)
    junk = tmp_path / "junk.mp4"
    junk.write_bytes(b"not a video")
    add_video(data_dir, junk, asset_id="sec_bad", offset_ms=0)
    assert_error(client.get("/vods/vod_1/frames"), 409, "probe_failed")
