"""Which chat messages count toward the chat signal (W4-X2).

Bot accounts (alerts, timers, donation thank-yous) and command-only messages
("!title", "!gamble all") make chat bursts that are not reactions to the
stream. Both are dropped before binning (docs/SPEC.md "Moment scoring > Bin").

- **Bots.** A message whose sender login is in the bot list. Names are
  compared case-insensitively and whole: "nightbot_fan" is not "nightbot".
  The list comes from ``CLIPSTUDIO_CHAT_BOTS`` (comma-separated; set but
  empty turns it off; unset uses :data:`DEFAULT_CHAT_BOTS`).
- **Commands.** A message whose text, after leading whitespace, starts
  with "!". Applies to every sender.

Chat files written before W4-X2 (schema version 1) have no sender; their
messages are never treated as bots (counted as ``no_author``, and the run
summary says ``senders_recorded: false``), but the command rule still
applies.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

CHAT_BOTS_ENV = "CLIPSTUDIO_CHAT_BOTS"
SENDERS_SINCE_SCHEMA = 2  # chat files from this schema version on record each message's sender
DEFAULT_CHAT_BOTS: tuple[str, ...] = ("nightbot", "streamelements", "streamlabs", "fossabot", "moobot")


def chat_bots_setting(environ: Mapping[str, str] | None = None) -> tuple[str, ...]:
    """The bot list, lowercased, trimmed and without duplicates, in the given order."""
    env = os.environ if environ is None else environ
    raw = env.get(CHAT_BOTS_ENV)
    if raw is None:
        return DEFAULT_CHAT_BOTS
    return tuple(dict.fromkeys(n for n in (p.strip().casefold() for p in raw.split(",")) if n))


def settings_json(bots: Iterable[str]) -> dict[str, Any]:
    """The filter as it goes into the signals cache key and the run summary."""
    return {"bots": sorted({b.casefold() for b in bots}), "drop_commands": True}


def is_command(text: str) -> bool:
    return text.lstrip().startswith("!")


@dataclass
class Filtered:
    times_ms: list[int] = field(default_factory=list)
    total: int = 0  # messages with a usable time
    bots: int = 0
    commands: int = 0  # commands from senders that are not bots
    no_author: int = 0  # messages without a sender (kept unless a command)

    def counts(self) -> dict[str, int]:
        return {"total": self.total, "kept": len(self.times_ms), "bots": self.bots,
                "commands": self.commands, "no_author": self.no_author}


def filter_chat(messages: Iterable[Mapping[str, Any]], bots: Iterable[str]) -> Filtered:
    """VOD times of the messages that count. Messages without an int ``t_ms`` are skipped."""
    bot_set = {b.casefold() for b in bots}
    out = Filtered()
    for m in messages:
        t = m.get("t_ms")
        if isinstance(t, bool) or not isinstance(t, int):
            continue
        out.total += 1
        author = m.get("author")
        if not isinstance(author, str) or not author:
            out.no_author += 1
        elif author.casefold() in bot_set:
            out.bots += 1
            continue
        text = m.get("text")
        if isinstance(text, str) and is_command(text):
            out.commands += 1
            continue
        out.times_ms.append(t)
    return out
