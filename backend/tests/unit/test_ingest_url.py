"""T14 (URL allowlist, rejected before download), disk check and chat parsing.

No network: chat uses a fake transport.
"""

import json
import threading
from collections import namedtuple

import pytest
from sqlmodel import select

from app import db, media, proc
from app.ingest_stage import request_ingest
from app.media import ChatUnavailable, MediaError, TwitchGqlChat, UrlRejected
from app.models import Job, Vod
from tests.dbutil import migrated_engine

REJECTED = [
    # credentials
    ("https://user:pw@www.twitch.tv/videos/123", "url_credentials"),
    ("https://user@twitch.tv/videos/123", "url_credentials"),
    ("https://www.twitch.tv@evil.example/videos/123", "url_credentials"),
    ("https://:@twitch.tv/videos/123", "url_credentials"),
    # IP literals
    ("https://127.0.0.1/videos/123", "url_ip_literal"),
    ("https://[::1]/videos/123", "url_ip_literal"),
    ("https://151.101.2.167/videos/123", "url_ip_literal"),
    ("https://[2001:db8::1]:443/videos/123", "url_ip_literal"),
    # other hosts
    ("https://evil.example/videos/123", "url_host"),
    ("https://www.twitch.tv.evil.example/videos/123", "url_host"),
    ("https://eviltwitch.tv/videos/123", "url_host"),
    ("https://m.twitch.tv/videos/123", "url_host"),
    ("https://clips.twitch.tv/videos/123", "url_host"),
    ("https://twitch.tv./videos/123", "url_host"),
    ("https://2130706433/videos/123", "url_host"),
    ("https://localhost/videos/123", "url_host"),
    ("https:///videos/123", "url_host"),
    # scheme, port, path
    ("http://www.twitch.tv/videos/123", "url_scheme"),
    ("ftp://www.twitch.tv/videos/123", "url_scheme"),
    ("//www.twitch.tv/videos/123", "url_scheme"),
    ("www.twitch.tv/videos/123", "url_scheme"),
    ("file:///etc/passwd", "url_scheme"),
    ("https://www.twitch.tv:8443/videos/123", "url_port"),
    ("https://www.twitch.tv:99999/videos/123", "url_invalid"),
    ("https://www.twitch.tv/lacy", "url_path"),
    ("https://www.twitch.tv/videos/abc", "url_path"),
    ("https://www.twitch.tv/videos/", "url_path"),
    ("https://www.twitch.tv/videos/123/extra", "url_path"),
    ("https://www.twitch.tv//videos/123", "url_path"),
    ("https://www.twitch.tv/videos/%31%32", "url_path"),
    ("https://www.twitch.tv/lacy/clip/Abc", "url_path"),
    # characters
    ("https://www.twitch.tv\\@evil.example/videos/123", "url_characters"),
    ("https://www.twitch.tv/videos/123 ", "url_characters"),
    ("https://www.twitch.tv/videos/123\n", "url_characters"),
    ("https://www.twitch.tv\x00.evil.example/videos/123", "url_characters"),
    ("https://www.twitсh.tv/videos/123", "url_characters"),  # Cyrillic "с"
    ("https://www.twitch.tv/videos/" + "1" * 2050, "url_too_long"),
]


@pytest.mark.parametrize(("url", "code"), REJECTED)
def test_t14_rejected_urls(url, code):
    with pytest.raises(UrlRejected) as e:
        media.parse_twitch_vod_url(url)
    assert e.value.code == code


@pytest.mark.parametrize("bad", [None, 123, b"https://www.twitch.tv/videos/1", ["x"]])
def test_t14_non_string_rejected(bad):
    with pytest.raises(UrlRejected) as e:
        media.parse_twitch_vod_url(bad)
    assert e.value.code == "url_type"


@pytest.mark.parametrize(("url", "video_id"), [
    ("https://www.twitch.tv/videos/2947333708", "2947333708"),
    ("https://twitch.tv/videos/2947333708", "2947333708"),
    ("https://www.twitch.tv/videos/2947333708/", "2947333708"),
    ("https://www.twitch.tv/videos/2947333708?t=1h2m3s", "2947333708"),
    ("https://www.twitch.tv/videos/2947333708#frag", "2947333708"),
    ("HTTPS://WWW.TWITCH.TV/videos/5", "5"),
    ("https://www.twitch.tv:443/videos/5", "5"),
    ("https://www.twitch.tv/videos/0042", "42"),
    ("https://www.twitch.tv/videos/0", "0"),
])
def test_allowed_urls_canonicalise(url, video_id):
    vod = media.parse_twitch_vod_url(url)
    assert vod.video_id == video_id
    assert vod.canonical_url == f"https://www.twitch.tv/videos/{video_id}"


def test_t14_request_ingest_rejects_before_any_row(tmp_path):
    engine = migrated_engine(tmp_path)
    with db.session(engine) as s:
        for url, _code in REJECTED:
            with pytest.raises(UrlRejected):
                request_ingest(s, url)
        assert s.exec(select(Vod)).all() == []
        assert s.exec(select(Job)).all() == []


def test_request_ingest_creates_vod_and_job_once(tmp_path):
    engine = migrated_engine(tmp_path)
    with db.session(engine) as s:
        vod_id, job_id = request_ingest(s, "https://twitch.tv/videos/42?t=10s")
        assert job_id is not None
        again, job2 = request_ingest(s, "https://www.twitch.tv/videos/42")
        assert (again, job2) == (vod_id, None)
        vod = s.get(Vod, vod_id)
        assert vod.source_url == "https://www.twitch.tv/videos/42"
        assert (vod.platform, vod.state) == ("twitch", "importing")
        job = s.get(Job, job_id)
        assert (job.stage, job.vod_id, job.run_key) == ("ingest", vod_id, f"ingest:{vod_id}")
        # A failed VOD is not reused.
        vod.state = "failed"
        s.add(vod)
        s.commit()
        third, job3 = request_ingest(s, "https://www.twitch.tv/videos/42")
        assert third != vod_id and job3 is not None


# Resolved URL (redirect) checks ------------------------------------------------

VOD = media.TwitchVod("42")
GOOD_INFO = {"extractor_key": "TwitchVod", "id": "v42", "webpage_url": "https://www.twitch.tv/videos/42",
             "original_url": "https://www.twitch.tv/videos/42"}


def test_check_resolved_accepts_same_vod():
    media.check_resolved(dict(GOOD_INFO), VOD)


@pytest.mark.parametrize("change", [
    {"webpage_url": "https://evil.example/videos/42"},
    {"webpage_url": "http://www.twitch.tv/videos/42"},
    {"webpage_url": "https://127.0.0.1/videos/42"},
    {"webpage_url": "https://www.twitch.tv/videos/43"},
    {"original_url": "https://user:pw@www.twitch.tv/videos/42"},
    {"extractor_key": "Generic"},
    {"extractor_key": None},
    {"id": "v43"},
])
def test_t14_off_list_redirect_rejected(change):
    info = {**GOOD_INFO, **change}
    with pytest.raises(UrlRejected) as e:
        media.check_resolved(info, VOD)
    assert e.value.code == "url_redirect"


def fake_run(stdout="", returncode=0, stderr=""):
    calls = []

    def run(argv, *, timeout_s=None):
        calls.append(argv)
        return proc.Completed(returncode=returncode, stdout=stdout, stderr=stderr)

    return run, calls


def test_fetch_vod_info_argv_is_locked_down(tmp_path):
    run, calls = fake_run(json.dumps({**GOOD_INFO, "live_status": "was_live", "duration": 100, "formats": []}))
    info = media.fetch_vod_info(run, VOD, tmp_path / "info.json")
    assert info.duration_s == 100
    (argv,) = calls
    assert isinstance(argv, list) and all(isinstance(a, str) for a in argv)
    for flag in ("--ignore-config", "--no-cookies", "--no-cookies-from-browser", "--no-plugin-dirs",
                 "--dump-single-json"):
        assert flag in argv
    assert argv[argv.index("--use-extractors") + 1] == "twitch:vod"
    assert argv[-2:] == ["--", "https://www.twitch.tv/videos/42"]
    assert (tmp_path / "info.json").is_file()


@pytest.mark.parametrize("extra", [{"live_status": "is_live"}, {"live_status": "post_live"},
                                   {"live_status": "is_upcoming"}, {"live_status": None, "is_live": True}])
def test_live_vod_refused(tmp_path, extra):
    run, _ = fake_run(json.dumps({**GOOD_INFO, **extra, "duration": 100}))
    with pytest.raises(MediaError) as e:
        media.fetch_vod_info(run, VOD, tmp_path / "info.json")
    assert e.value.code == "vod_live" and not e.value.transient
    assert not (tmp_path / "info.json").exists()


@pytest.mark.parametrize("extra", [{"live_status": "was_live"}, {"live_status": "not_live"},
                                   {"is_live": None, "was_live": True}, {}])
def test_finished_vod_accepted(tmp_path, extra):
    # yt-dlp leaves live_status unset for a finished VOD without a preview thumbnail.
    run, _ = fake_run(json.dumps({**GOOD_INFO, **extra, "duration": 100}))
    assert media.fetch_vod_info(run, VOD, tmp_path / "info.json").duration_s == 100


@pytest.mark.parametrize(("stderr", "transient"), [
    ("ERROR: [twitch:vod] 42: HTTP Error 429: Too Many Requests", True),
    ("ERROR: Unable to download JSON metadata: <urlopen error timed out>", True),
    ("ERROR: [twitch:vod] 42: HTTP Error 503: Service Unavailable", True),
    ("ERROR: [twitch:vod] 42: Video 42 does not exist", False),
    ("ERROR: [twitch:vod] 42: This video is only available to subscribers", False),
])
def test_ytdlp_error_classification(tmp_path, stderr, transient):
    run, _ = fake_run(returncode=1, stderr=stderr)
    with pytest.raises(MediaError) as e:
        media.fetch_vod_info(run, VOD, tmp_path / "info.json")
    assert e.value.code == "source_unavailable"
    assert e.value.transient is transient


# Format choice and disk -------------------------------------------------------


def vod_info(formats, duration=3600.0):
    return media.VodInfo(video_id="42", duration_s=duration, live_status="was_live", title="", formats=formats)


def test_choose_audio_only_when_offered():
    choice = media.choose_audio_format(vod_info([
        {"format_id": "160p", "vcodec": "avc1", "acodec": "mp4a", "height": 160, "tbr": 300},
        {"format_id": "Audio_Only", "vcodec": "none", "acodec": "mp4a", "tbr": 160},
    ]))
    assert (choice.format_id, choice.kind) == ("Audio_Only", "audio_only")
    assert choice.est_bytes == 160 * 1000 // 8 * 3600


def test_choose_lowest_video_without_audio_only():
    choice = media.choose_audio_format(vod_info([
        {"format_id": "1080p60", "vcodec": "avc1", "acodec": "mp4a", "height": 1080, "tbr": 6000},
        {"format_id": "160p", "vcodec": "avc1", "acodec": "mp4a", "height": 160, "filesize_approx": 12345},
        {"format_id": "360p", "vcodec": "avc1", "acodec": "mp4a", "height": 360, "tbr": 600},
    ]))
    assert (choice.format_id, choice.kind, choice.est_bytes) == ("160p", "lowest_video", 12345)


def test_choose_fails_without_formats():
    with pytest.raises(MediaError) as e:
        media.choose_audio_format(vod_info([]))
    assert e.value.code == "no_audio"


Usage = namedtuple("Usage", "total used free")


def test_disk_check_needs_estimate_plus_reserve(tmp_path, monkeypatch):
    gb = 1024**3
    monkeypatch.setattr(media.shutil, "disk_usage", lambda p: Usage(100 * gb, 0, 6 * gb))
    media.check_disk(tmp_path, 1 * gb)  # 1 + 5 reserve == 6 free
    with pytest.raises(MediaError) as e:
        media.check_disk(tmp_path, 1 * gb + 1)
    assert e.value.code == "disk_space" and not e.value.transient
    assert "5 GB reserve" in e.value.message


def test_ingest_estimate_for_4h_audio():
    info = vod_info([], duration=4 * 3600)
    need = media.ingest_bytes_needed(info, media.AudioChoice("Audio_Only", "audio_only", 288_000_000))
    # 2 x audio + 0.46 GB of 16 kHz PCM (docs/SPEC.md "Disk") + chat allowance
    assert need == 2 * 288_000_000 + 4 * 3600 * 32_000 + media.CHAT_ALLOWANCE_BYTES


# Chat -------------------------------------------------------------------------


def gql_page(offsets, *, has_next, cursor_prefix="c"):
    edges = [{"cursor": f"{cursor_prefix}{i}",
              "node": {"contentOffsetSeconds": t, "commenter": {"displayName": "someone"},
                       "message": {"fragments": [{"text": "hi "}, {"text": "{\\an8}KEKW"}]}}}
             for i, t in enumerate(offsets)]
    return json.dumps([{"data": {"video": {"id": "42", "comments": {
        "edges": edges, "pageInfo": {"hasNextPage": has_next}}}}}]).encode()


def test_chat_pages_until_done():
    pages = [gql_page([5, 1], has_next=True), gql_page([9], has_next=False, cursor_prefix="d")]
    bodies = []

    def post(body, timeout_s):
        bodies.append(json.loads(body))
        return pages[len(bodies) - 1]

    msgs = TwitchGqlChat(post).fetch("42", cancel=threading.Event())
    assert [m.t_ms for m in msgs] == [1000, 5000, 9000]
    assert msgs[0].text == "hi {\\an8}KEKW"  # stored as data, untouched
    assert bodies[0][0]["variables"] == {"videoID": "42", "contentOffsetSeconds": 0}
    assert bodies[1][0]["variables"] == {"videoID": "42", "cursor": "c1"}


@pytest.mark.parametrize("response", [
    json.dumps([{"errors": [{"message": "failed integrity check"}]}]).encode(),
    json.dumps([{"data": {"video": None}}]).encode(),
    b"<html>nope</html>",
    json.dumps([{"data": {"video": {"comments": {"edges": [{"node": {}}]}}}}]).encode(),
    json.dumps([{"data": {"video": {"comments": {"edges": [], "pageInfo": {"hasNextPage": True}}}}}]).encode(),
])
def test_chat_bad_responses_are_unavailable(response):
    with pytest.raises(ChatUnavailable):
        TwitchGqlChat(lambda b, t: response).fetch("42", cancel=threading.Event())


def test_chat_network_error_is_unavailable():
    def post(body, timeout_s):
        raise TimeoutError("timed out")

    with pytest.raises(ChatUnavailable, match="network error"):
        TwitchGqlChat(post).fetch("42", cancel=threading.Event())


def test_chat_page_cap_is_unavailable():
    chat = TwitchGqlChat(lambda b, t: gql_page([1], has_next=True), max_pages=3)
    with pytest.raises(ChatUnavailable, match="more than 3 pages"):
        chat.fetch("42", cancel=threading.Event())


def test_chat_cancel_is_not_unavailable():
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(proc.Cancelled):
        TwitchGqlChat(lambda b, t: gql_page([1], has_next=False)).fetch("42", cancel=cancel)
