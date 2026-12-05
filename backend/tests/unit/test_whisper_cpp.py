"""whisper.cpp adapter (W2-A2): token grouping and guards. No model is loaded here."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from app.analysis.asr import AsrError, WhisperCppAsr, WhisperToken, normalize_words, words_from_tokens
from app.proc import Cancelled


def tok(text: str | bytes, t0: int, t1: int, p: float | None = 0.9) -> WhisperToken:
    return WhisperToken(data=text.encode() if isinstance(text, str) else text, t0=t0, t1=t1, p=p)


def test_tokens_group_into_words_on_leading_space():
    seg = [tok(" Hein", 74, 689, 0.5), tok("z", 726, 878, 1.0), tok("?", 886, 888, 0.4), tok(" Yeah", 888, 902)]
    words = words_from_tokens([seg])
    assert [(w.text, w.start_s, w.end_s, w.prob) for w in words] == [
        (" Heinz?", 0.74, 8.88, 0.4), (" Yeah", 8.88, 9.02, 0.9)]


def test_each_segment_starts_a_new_word():
    words = words_from_tokens([[tok("Hi", 0, 10)], [tok("there", 20, 30)]])
    assert [w.text for w in words] == ["Hi", "there"]


def test_split_multibyte_character_is_rejoined():
    e = "é".encode()
    words = words_from_tokens([[tok(b" caf" + e[:1], 0, 10), tok(e[1:], 10, 20)]])
    assert words[0].text == " café"


def test_grouped_words_pass_normalize():
    seg = [tok(" a", 0, 50), tok(" b", 40, 90), tok(" ", 90, 95)]
    out = normalize_words(words_from_tokens([seg]), duration_ms=1_000)
    assert [(w.text, w.start_ms, w.end_ms) for w in out] == [("a", 0, 500), ("b", 500, 900)]


def test_identity_has_backend_model_language():
    assert WhisperCppAsr().identity() == {"backend": "whisper.cpp", "model": "large-v3-turbo", "language": "en"}


def test_other_language_is_an_error_not_silence(tmp_path: Path):
    with pytest.raises(AsrError):
        WhisperCppAsr().transcribe(tmp_path / "x.wav", duration_ms=1_000, language="fr")


def test_cancel_before_start_does_not_load_the_model(tmp_path: Path):
    a = WhisperCppAsr()
    ev = threading.Event()
    ev.set()
    with pytest.raises(Cancelled):
        a.transcribe(tmp_path / "x.wav", duration_ms=1_000, cancel=ev)
    assert a._model is None


def test_binding_failure_is_asr_error(tmp_path: Path, monkeypatch):
    a = WhisperCppAsr()

    def boom():
        raise RuntimeError("no model")

    monkeypatch.setattr(a, "_load", boom)
    with pytest.raises(AsrError, match="no model"):
        a.transcribe(tmp_path / "x.wav", duration_ms=1_000)
