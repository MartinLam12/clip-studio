"""whisper.cpp adapter (W2-A2): token grouping and guards. No model is loaded here."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from app.analysis.asr import (AsrError, WhisperCppAsr, WhisperSegment, WhisperToken, dtw_setting, normalize_words,
                              words_from_tokens)
from app.proc import Cancelled


def tok(text: str | bytes, t0: int, t1: int, p: float | None = 0.9, dtw: int | None = None) -> WhisperToken:
    return WhisperToken(data=text.encode() if isinstance(text, str) else text, t0=t0, t1=t1, t_dtw=dtw, p=p)


def seg(*tokens: WhisperToken, t1: int | None = None) -> WhisperSegment:
    return WhisperSegment(tokens=tokens, t1=t1 if t1 is not None else (tokens[-1].t1 if tokens else 0))


def test_tokens_group_into_words_on_leading_space():
    words = words_from_tokens([seg(tok(" Hein", 74, 689, 0.5), tok("z", 726, 878, 1.0), tok("?", 886, 888, 0.4),
                                   tok(" Yeah", 888, 902))])
    assert [(w.text, w.start_s, w.end_s, w.prob) for w in words] == [
        (" Heinz?", 0.74, 8.88, 0.4), (" Yeah", 8.88, 9.02, 0.9)]


def test_each_segment_starts_a_new_word():
    words = words_from_tokens([seg(tok("Hi", 0, 10)), seg(tok("there", 20, 30))])
    assert [w.text for w in words] == ["Hi", "there"]


def test_split_multibyte_character_is_rejoined():
    e = "é".encode()
    words = words_from_tokens([seg(tok(b" caf" + e[:1], 0, 10), tok(e[1:], 10, 20))])
    assert words[0].text == " café"


def test_grouped_words_pass_normalize():
    out = normalize_words(words_from_tokens([seg(tok(" a", 0, 50), tok(" b", 40, 90), tok(" ", 90, 95))]),
                          duration_ms=1_000)
    assert [(w.text, w.start_ms, w.end_ms) for w in out] == [("a", 0, 500), ("b", 500, 900)]


def test_dtw_word_starts_at_first_token_and_ends_at_next_word():
    # Shapes from the W2-A2 probe on sample_a: t0 of " Hein" is 7 s early; DTW is not.
    s = seg(tok(" Hein", 74, 689, dtw=856), tok("z", 726, 878, dtw=876), tok("?", 886, 888, dtw=888),
            tok(" Yeah", 888, 902, dtw=896), tok(",", 902, 905, dtw=904), t1=1034)
    words = words_from_tokens([s], dtw=True)
    assert [(w.text, w.start_s, w.end_s) for w in words] == [(" Heinz?", 8.56, 8.96), (" Yeah,", 8.96, 10.34)]


def test_dtw_missing_time_falls_back_to_t0_and_end_never_precedes_start():
    s = seg(tok(" a", 100, 120, dtw=None), tok(" b", 130, 140, dtw=200), t1=150)
    assert [(w.start_s, w.end_s) for w in words_from_tokens([s], dtw=True)] == [(1.0, 2.0), (2.0, 2.0)]


def test_dtw_off_ignores_dtw_times():
    s = seg(tok(" a", 100, 120, dtw=500), t1=150)
    assert [(w.start_s, w.end_s) for w in words_from_tokens([s], dtw=False)] == [(1.0, 1.2)]


def test_identity_has_backend_model_language_dtw():
    assert WhisperCppAsr().identity() == {"backend": "whisper.cpp", "model": "large-v3-turbo", "language": "en",
                                          "dtw": True}
    assert WhisperCppAsr(dtw=False).identity()["dtw"] is False


@pytest.mark.parametrize(("value", "on"), [(None, True), ("1", True), ("0", False), ("off", False), ("False", False)])
def test_dtw_setting(value, on):
    env = {} if value is None else {"CLIPSTUDIO_ASR_DTW": value}
    assert dtw_setting(env) is on
    assert WhisperCppAsr.from_env(env).dtw is on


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
