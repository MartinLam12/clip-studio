"""Per-window ASR results (app.pipeline): a window is cached as complete only if ASR covered all of it."""

from __future__ import annotations

from app.caption_words import FailedWindow, Transcript, VodWord, Window
from app.pipeline import NOT_COVERED, _part_of, merge_transcripts


def t(windows=(), words=(), failed=()) -> Transcript:
    return Transcript(windows=tuple(Window(start_ms=a, end_ms=b) for a, b in windows),
                      words=tuple(VodWord(text=x, start_ms=a, end_ms=b) for x, a, b in words),
                      failed=tuple(FailedWindow(start_ms=a, end_ms=b, error=e) for a, b, e in failed))


def test_fully_covered_window_is_complete():
    p = _part_of(t([(0, 10_000)], [("hi", 100, 400)]), 0, 10_000)
    assert p.failed == () and [w.text for w in p.words] == ["hi"]


def test_partly_covered_window_reports_the_gaps():
    src = t([(2_000, 5_000)], [("a", 2_100, 2_400)], [(6_000, 8_000, "boom")])
    p = _part_of(src, 0, 10_000)
    assert [(f.start_ms, f.end_ms, f.error) for f in p.failed] == [
        (0, 2_000, NOT_COVERED), (5_000, 6_000, NOT_COVERED), (6_000, 8_000, "boom"), (8_000, 10_000, NOT_COVERED)]
    assert [(w.start_ms, w.end_ms) for w in p.windows] == [(2_000, 5_000)]


def test_window_asr_said_nothing_about_is_failed():
    p = _part_of(t([(20_000, 30_000)]), 0, 10_000)
    assert p.windows == () and [(f.start_ms, f.end_ms) for f in p.failed] == [(0, 10_000)]


def test_parts_split_and_merge_back():
    src = t([(0, 10_000), (20_000, 30_000)], [("a", 100, 300), ("b", 20_100, 20_300)])
    parts = [_part_of(src, 0, 10_000), _part_of(src, 20_000, 30_000)]
    assert [len(p.words) for p in parts] == [1, 1]
    assert merge_transcripts(parts[::-1]) == src
