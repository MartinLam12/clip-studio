"""W4-X2: the chat signal ignores bot accounts and command-only messages."""

from __future__ import annotations

import json
import threading

import numpy as np
import pytest

from app.analysis import chat_filter as cf
from app.analysis import score
from app.analysis import signals as sig
from app.media import ChatMessage, TwitchGqlChat


def msg(t_ms, text="KEKW", author="viewer"):
    return {"t_ms": t_ms, "text": text, "author": author}


# --- settings ---------------------------------------------------------------

def test_default_bot_list():
    assert cf.chat_bots_setting({}) == ("nightbot", "streamelements", "streamlabs", "fossabot", "moobot")
    assert cf.DEFAULT_CHAT_BOTS == cf.chat_bots_setting({})


def test_bot_list_from_env_is_lowercased_and_trimmed():
    env = {cf.CHAT_BOTS_ENV: " Nightbot, SomeBot ,,nightbot "}
    assert cf.chat_bots_setting(env) == ("nightbot", "somebot")


def test_empty_env_turns_the_bot_list_off():
    assert cf.chat_bots_setting({cf.CHAT_BOTS_ENV: ""}) == ()
    assert cf.chat_bots_setting({cf.CHAT_BOTS_ENV: " , "}) == ()


def test_setting_reads_os_environ(monkeypatch):
    monkeypatch.setenv(cf.CHAT_BOTS_ENV, "OnlyThis")
    assert cf.chat_bots_setting() == ("onlythis",)


# --- commands ---------------------------------------------------------------

@pytest.mark.parametrize("text,expected", [
    ("!title", True),
    ("!", True),
    ("  !drops now", True),
    ("hi !title", False),
    ("W", False),
    ("", False),
    ("¡hola", False),
])
def test_is_command(text, expected):
    assert cf.is_command(text) is expected


# --- filtering ----------------------------------------------------------------

def test_filter_drops_bots_and_commands_and_counts_them():
    messages = [
        msg(1000, "W"),
        msg(2000, "Thanks for the 5 gifted subs!", "StreamElements"),  # display-name casing
        msg(3000, "!title"),
        msg(4000, "!discord", "Nightbot"),  # a bot's command counts once, as a bot
        msg(5000, "lol", None),  # unknown sender: kept
        msg(6000, "!watchtime", None),  # unknown sender, still a command
        msg(7000, "nightbot is cool", "nightbot_fan"),  # whole name only
    ]
    out = cf.filter_chat(messages, cf.DEFAULT_CHAT_BOTS)
    assert out.times_ms == [1000, 5000, 7000]
    assert out.counts() == {"total": 7, "kept": 3, "bots": 2, "commands": 2, "no_author": 2}


def test_filter_with_empty_bot_list_keeps_bot_messages():
    out = cf.filter_chat([msg(1, "hype", "Nightbot"), msg(2, "!so x", "Nightbot")], ())
    assert out.times_ms == [1]
    assert (out.bots, out.commands) == (0, 1)


def test_filter_skips_malformed_messages():
    out = cf.filter_chat([{"t_ms": "5"}, {"t_ms": 5.0, "text": "x"}, {"text": "x"}, {"t_ms": True, "text": "x"},
                          {"t_ms": 9, "text": None}, {"t_ms": 10}], ())
    assert out.times_ms == [9, 10]  # text is optional; a non-int time is unusable
    assert out.total == 2


def test_legacy_messages_without_author_field():
    out = cf.filter_chat([{"t_ms": 1, "text": "hi"}, {"t_ms": 2, "text": "!end"}], cf.DEFAULT_CHAT_BOTS)
    assert out.times_ms == [1]
    assert out.no_author == 2


def test_settings_json_is_stable():
    assert cf.settings_json(("streamelements", "nightbot")) == {"bots": ["nightbot", "streamelements"],
                                                               "drop_commands": True}


# --- synthetic donation burst ------------------------------------------------

def test_bot_donation_burst_is_not_a_moment():
    """A StreamElements alert burst makes a chat peak; filtered, the peak is gone and a real one stays."""
    duration_ms = 3600_000
    rng = np.random.default_rng(7)
    background = sorted(int(t) for t in rng.uniform(0, duration_ms, 6000))  # ~8 messages per 5 s bin
    viewers = [msg(t) for t in background]
    real = [msg(2400_000 + i * 50, "OMEGALUL") for i in range(200)]  # a real chat reaction at 40:00
    alerts = [msg(1200_000 + i * 50, f"user{i} just tipped $5!", "StreamElements") for i in range(200)]  # 20:00
    spam = [msg(3000_000 + i * 50, "!gamble all") for i in range(200)]  # a command flood at 50:00
    everything = sorted(viewers + real + alerts + spam, key=lambda m: m["t_ms"])
    audio_db = np.full(sig.bin_count(duration_ms), -30.0) + rng.normal(0, 0.01, sig.bin_count(duration_ms))
    weights = {"audio": 1.0, "chat": 1.0}

    def peaks(times):
        s = sig.compute_signals(duration_ms, audio_db=audio_db, chat_times_ms=times)
        return [c.peak_ms for c in score.rank(s, weights)]

    def near(ps, t_ms):
        return any(abs(p - t_ms) <= 30_000 for p in ps)

    unfiltered = peaks([m["t_ms"] for m in everything])
    assert near(unfiltered, 1200_000 - 15_000) and near(unfiltered, 3000_000 - 15_000)  # chat lag 15 s
    out = cf.filter_chat(everything, cf.DEFAULT_CHAT_BOTS)
    assert (out.bots, out.commands) == (200, 200)
    filtered = peaks(out.times_ms)
    assert not near(filtered, 1200_000 - 15_000)
    assert not near(filtered, 3000_000 - 15_000)
    assert near(filtered, 2400_000 - 15_000)


# --- the chat source keeps the sender -------------------------------------------

def _page(nodes):
    edges = [{"cursor": f"c{i}", "node": n} for i, n in enumerate(nodes)]
    return json.dumps([{"data": {"video": {"id": "42", "comments": {
        "edges": edges, "pageInfo": {"hasNextPage": False}}}}}]).encode()


def test_gql_chat_records_the_sender_login():
    frag = {"fragments": [{"text": "hi"}]}
    page = _page([
        {"contentOffsetSeconds": 1, "commenter": {"login": "streamelements", "displayName": "StreamElements"},
         "message": frag},
        {"contentOffsetSeconds": 2, "commenter": {"displayName": "Nightbot"}, "message": frag},
        {"contentOffsetSeconds": 3, "commenter": None, "message": frag},  # deleted account
        {"contentOffsetSeconds": 4, "message": frag},
    ])
    msgs = TwitchGqlChat(lambda b, t: page).fetch("42", cancel=threading.Event())
    assert [m.author for m in msgs] == ["streamelements", "nightbot", None, None]


def test_chat_message_author_defaults_to_none():
    assert ChatMessage(5, "x").author is None
