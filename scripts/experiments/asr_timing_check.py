"""W2-A2 timing check: the app's whisper.cpp adapter, DTW on and off, against WhisperX.

Not app code. Runs ``app.analysis.asr.WhisperCppAsr`` exactly as the app does
(normalize_words, then the window-tail rule as for a window inside the VOD)
on the W2-A1 sample, writes each run in the asr_bench result format, and
prints word-start agreement with the WhisperX run (forced alignment) using
the same token matching as ``asr_bench.py compare``:

    cd backend && PYTHONPATH=. uv run python ../scripts/experiments/asr_timing_check.py \
        --wav ../tmp/asr_bench/sample_a.wav --results ../tmp/asr_bench/results
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import statistics
import time
from pathlib import Path

from app.analysis.asr import WhisperCppAsr, drop_window_tail

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("asr_bench", HERE / "asr_bench.py")
bench = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bench)  # type: ignore[union-attr]


def run(wav: Path, dtw: bool, repeats: int) -> dict:
    dur_s = bench._wav_seconds(wav)
    dur_ms = round(dur_s * 1000)
    asr = WhisperCppAsr(dtw=dtw)
    times, res = [], None
    for _ in range(repeats):  # the first run includes the model load
        t0 = time.perf_counter()
        res = drop_window_tail(asr.transcribe(wav, duration_ms=dur_ms), window_ms=dur_ms, at_vod_end=False)
        times.append(time.perf_counter() - t0)
    assert res is not None
    return {"backend": "whisper.cpp(app)", "model": asr.model, "opts": {"dtw": dtw}, "wav": str(wav),
            "audio_s": dur_s, "load_s": times[0] - min(times[1:] or times), "transcribe_s": times[1:] or times,
            "peak_rss_mb": bench._peak_rss_mb(),
            "words": [{"text": w.text, "start": w.start_ms / 1000, "end": w.end_ms / 1000, "prob": w.prob}
                      for w in res.words]}


def agreement(ref: dict, hyp: dict) -> dict:
    rt, ht = bench._tokens(ref["words"]), bench._tokens(hyp["words"])
    dist, pairs = bench._align([t for t, _ in rt], [t for t, _ in ht])
    signed = [(ht[j][1] - rt[i][1]) * 1000 for i, j in pairs]
    dts = sorted(abs(x) for x in signed)
    p90 = dts[min(len(dts) - 1, math.ceil(0.9 * len(dts)) - 1)]
    return {"matched": len(pairs), "ref_tokens": len(rt), "wer": 100 * dist / max(1, len(rt)),
            "median_ms": statistics.median(dts), "p90_ms": p90, "signed_median_ms": statistics.median(signed),
            "within_100": sum(d <= 100 for d in dts) / len(dts), "within_300": sum(d <= 300 for d in dts) / len(dts)}


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--wav", type=Path, required=True)
    p.add_argument("--results", type=Path, required=True)
    p.add_argument("--ref", default="whisperx__large-v3-turbo")
    p.add_argument("--repeats", type=int, default=2)
    a = p.parse_args()
    ref = json.loads((a.results / f"{a.ref}.json").read_text())
    rows = []
    for dtw in (True, False):
        out = run(a.wav, dtw, a.repeats)
        dest = a.results / f"whisper.cpp-app__dtw-{'on' if dtw else 'off'}.json"
        tmp = dest.with_suffix(".json.part")
        tmp.write_text(json.dumps(out, indent=1))
        tmp.rename(dest)
        rows.append((f"DTW {'on' if dtw else 'off'}", len(out["words"]), min(out["transcribe_s"]),
                     agreement(ref, out)))
    print(f"reference: {a.ref}\n")
    print("| Run | Words | Warm s | Matched | WER % | Median ms | p90 ms | Signed median ms | <=100 ms | <=300 ms |")
    print("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for name, n, warm, g in rows:
        print(f"| {name} | {n} | {warm:.1f} | {g['matched']}/{g['ref_tokens']} | {g['wer']:.1f} | "
              f"{g['median_ms']:.0f} | {g['p90_ms']:.0f} | {g['signed_median_ms']:+.0f} | "
              f"{100 * g['within_100']:.0f}% | {100 * g['within_300']:.0f}% |")


if __name__ == "__main__":
    main()
