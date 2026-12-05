"""W2-A1 ASR benchmark: run candidate local backends on one speech sample.

Not app code. Each backend runs in a throwaway uv environment so nothing is added
to backend/pyproject.toml until W2-A2 picks one, e.g.:

    uv run --no-project --with faster-whisper python scripts/experiments/asr_bench.py \
        run --backend faster-whisper --model large-v3-turbo --wav tmp/asr_bench/sample_a.wav \
        --out tmp/asr_bench/results

    uv run --no-project python scripts/experiments/asr_bench.py compare \
        --results tmp/asr_bench/results --ref mlx-whisper__large-v3

Each run loads the model once, transcribes the sample ``--repeats`` times and
records load time, every transcribe time, peak RSS, and the words (text, start,
end, prob) in seconds from the file start. ``compare`` prints a table: real-time
factor, word count, WER against a reference run, and word-start agreement.

There is no human transcript, so "accuracy" is agreement with the reference
run (the largest model) and is only rough.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import resource
import statistics
import sys
import time
import wave
from pathlib import Path


def _wav_seconds(path: Path) -> float:
    with wave.open(str(path)) as w:
        if w.getframerate() != 16000 or w.getnchannels() != 1 or w.getsampwidth() != 2:
            raise SystemExit("sample must be 16 kHz mono 16-bit PCM WAV")
        return w.getnframes() / w.getframerate()


def _wav_f32(path: Path):
    import numpy as np

    with wave.open(str(path)) as w:
        pcm = w.readframes(w.getnframes())
    return np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0


# --- backends: each returns (load_fn, transcribe_fn) --------------------------
# transcribe_fn(path, language) -> list of (text, start_s, end_s, prob|None)


def faster_whisper(model: str, opts: dict):
    from faster_whisper import WhisperModel

    def load():
        return WhisperModel(model, device="cpu", compute_type=opts.get("compute_type", "int8"),
                            cpu_threads=opts.get("threads", 0))

    def run(m, path, language):
        # Pass samples, not a path: faster-whisper's own decoder breaks on newer PyAV.
        segs, _info = m.transcribe(_wav_f32(path), language=language, word_timestamps=True,
                                   vad_filter=opts.get("vad", False), beam_size=opts.get("beam", 5))
        return [(w.word, w.start, w.end, w.probability) for s in segs for w in (s.words or [])]

    return load, run


def mlx_whisper(model: str, opts: dict):
    import mlx_whisper as mw

    repo = model if "/" in model else f"mlx-community/whisper-{model}"
    if model in {"large-v3", "small", "medium", "base", "tiny"} and "/" not in model:
        repo = f"mlx-community/whisper-{model}-mlx"

    def load():
        from mlx_whisper.load_models import load_model
        load_model(repo)  # warms the download/cache; transcribe reuses ModelHolder
        return repo

    def run(m, path, language):
        res = mw.transcribe(str(path), path_or_hf_repo=m, language=language, word_timestamps=True)
        return [(w["word"], w["start"], w["end"], w.get("probability"))
                for s in res["segments"] for w in s.get("words", [])]

    return load, run


def whisper_cpp(model: str, opts: dict):
    from pywhispercpp.model import Model

    def load():
        return Model(model, n_threads=opts.get("threads", 8), print_progress=False,
                     print_realtime=False, token_timestamps=True, max_len=1, split_on_word=True)

    def run(m, path, language):
        segs = m.transcribe(str(path), language=language or "auto")
        # max_len=1 + split_on_word: one segment per word; t0/t1 in centiseconds.
        return [(s.text, s.t0 / 100, s.t1 / 100, None) for s in segs]

    return load, run


def whisperx(model: str, opts: dict):
    import whisperx as wx

    def load():
        asr = wx.load_model(model, "cpu", compute_type=opts.get("compute_type", "int8"),
                            language=opts.get("language", "en"))
        align, meta = wx.load_align_model(language_code=opts.get("language", "en"), device="cpu")
        return asr, align, meta

    def run(m, path, language):
        asr, align, meta = m
        audio = wx.load_audio(str(path))
        res = asr.transcribe(audio, batch_size=opts.get("batch", 8), language=language)
        res = wx.align(res["segments"], align, meta, audio, "cpu", return_char_alignments=False)
        return [(w["word"], w.get("start", float("nan")), w.get("end", float("nan")), w.get("score"))
                for s in res["segments"] for w in s.get("words", [])]

    return load, run


BACKENDS = {"faster-whisper": faster_whisper, "mlx-whisper": mlx_whisper,
            "whisper.cpp": whisper_cpp, "whisperx": whisperx}


def _peak_rss_mb() -> float:
    r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return r / (1024 * 1024) if sys.platform == "darwin" else r / 1024


def cmd_run(a: argparse.Namespace) -> None:
    opts = json.loads(a.opts)
    opts.setdefault("language", a.language)  # whisperx loads its models per language
    wav = Path(a.wav)
    dur = _wav_seconds(wav)
    load, run = BACKENDS[a.backend](a.model, opts)
    t0 = time.perf_counter()
    m = load()
    load_s = time.perf_counter() - t0
    times, words = [], []
    for _ in range(a.repeats):
        t0 = time.perf_counter()
        words = run(m, wav, a.language)
        times.append(time.perf_counter() - t0)
    out = {
        "backend": a.backend, "model": a.model, "opts": opts, "wav": str(wav), "audio_s": dur,
        "load_s": load_s, "transcribe_s": times, "peak_rss_mb": _peak_rss_mb(),
        "words": [{"text": t, "start": s, "end": e, "prob": p} for t, s, e, p in words],
    }
    tag = a.tag or f"{a.backend}__{a.model.replace('/', '_')}"
    dest = Path(a.out) / f"{tag}.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".json.part")
    tmp.write_text(json.dumps(out, indent=1))
    tmp.rename(dest)
    print(f"{tag}: load {load_s:.1f}s, transcribe {[round(t, 1) for t in times]}s, "
          f"{len(words)} words, peak RSS {out['peak_rss_mb']:.0f} MB -> {dest}")


# --- compare ----------------------------------------------------------------

_NORM = re.compile(r"[^a-z0-9' ]+")


def _tokens(words: list[dict]) -> list[tuple[str, float]]:
    out = []
    for w in words:
        for tok in _NORM.sub(" ", w["text"].lower().replace("’", "'")).split():
            out.append((tok.strip("'"), w["start"]))
    return [(t, s) for t, s in out if t]


def _align(ref: list[str], hyp: list[str]) -> tuple[int, list[tuple[int, int]]]:
    """Levenshtein distance and the matched (ref_i, hyp_j) pairs."""
    n, m = len(ref), len(hyp)
    d = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n + 1):
        d[i][0] = i
    for j in range(m + 1):
        d[0][j] = j
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + (ref[i - 1] != hyp[j - 1]))
    pairs, i, j = [], n, m
    while i > 0 and j > 0:
        if d[i][j] == d[i - 1][j - 1] + (ref[i - 1] != hyp[j - 1]):
            if ref[i - 1] == hyp[j - 1]:
                pairs.append((i - 1, j - 1))
            i, j = i - 1, j - 1
        elif d[i][j] == d[i - 1][j] + 1:
            i -= 1
        else:
            j -= 1
    return d[n][m], pairs[::-1]


def _sanity(words: list[dict], dur: float) -> str:
    bad = 0
    prev = 0.0
    for w in words:
        s, e = w["start"], w["end"]
        if s is None or e is None or s != s or e != e or s < 0 or e > dur + 0.05 or e < s or s < prev - 0.01:
            bad += 1
        else:
            prev = e
    return f"{bad} bad"


def cmd_compare(a: argparse.Namespace) -> None:
    runs = {p.stem: json.loads(p.read_text()) for p in sorted(Path(a.results).glob("*.json"))}
    ref = runs[a.ref]
    ref_toks = _tokens(ref["words"])
    print(f"reference: {a.ref} ({len(ref_toks)} tokens)\n")
    hdr = f"{'run':42} {'load s':>7} {'warm s':>7} {'RTF':>6} {'RSS MB':>7} {'words':>6} {'WER%':>6} {'|dt| med ms':>11} {'p90 ms':>7} times"
    print(hdr)
    print("-" * len(hdr))
    for tag, r in runs.items():
        toks = _tokens(r["words"])
        dist, pairs = _align([t for t, _ in ref_toks], [t for t, _ in toks])
        wer = 100 * dist / max(1, len(ref_toks))
        dts = sorted(abs(ref_toks[i][1] - toks[j][1]) * 1000 for i, j in pairs
                     if ref_toks[i][1] == ref_toks[i][1] and toks[j][1] == toks[j][1])
        med = statistics.median(dts) if dts else float("nan")
        p90 = dts[min(len(dts) - 1, math.ceil(0.9 * len(dts)) - 1)] if dts else float("nan")
        warm = min(r["transcribe_s"])
        print(f"{tag:42} {r['load_s']:7.1f} {warm:7.1f} {warm / r['audio_s']:6.3f} {r['peak_rss_mb']:7.0f} "
              f"{len(toks):6d} {wer:6.1f} {med:11.0f} {p90:7.0f} {_sanity(r['words'], r['audio_s'])}")


def main() -> None:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--backend", choices=sorted(BACKENDS), required=True)
    r.add_argument("--model", required=True)
    r.add_argument("--wav", required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--language", default="en")
    r.add_argument("--repeats", type=int, default=2)
    r.add_argument("--opts", default="{}")
    r.add_argument("--tag")
    c = sub.add_parser("compare")
    c.add_argument("--results", required=True)
    c.add_argument("--ref", required=True)
    a = p.parse_args()
    cmd_run(a) if a.cmd == "run" else cmd_compare(a)


if __name__ == "__main__":
    main()
