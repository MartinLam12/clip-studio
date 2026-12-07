"""The ``analyze`` job stage: auto mode's pipeline steps 2-5, one job per generation.

docs/SPEC.md "Architecture > Pipeline order", "Moment scoring", "Cache keys",
"Data model > State transitions":

1. **Signals** (step 2). Loudness from the audio (16 kHz mono PCM) and chat
   activity, in 5 s bins; bot accounts and command-only messages are left
   out of chat (:mod:`app.analysis.chat_filter`). Cached as a ``signals``
   asset keyed by the audio and chat hashes (a missing chat is a marker),
   the VOD duration, the chat lag and the chat filter: weights and threshold
   do not change it.
2. **Rank** (step 3) with the generation's weights and threshold. Zero
   candidates is a valid result: the generation ends ``empty``, without an
   ASR call.
3. **Transcribe windows** (step 4): ASR on +-60 s around each candidate, one
   cached ``words`` asset per window, so a weight change only transcribes
   windows it has not seen (:func:`app.pipeline.transcribe_windows`).
4. **Refine and select** (step 5), then **fan out**: in the transaction that
   marks this job succeeded, freeze the selection on the generation, write
   the ranked candidates, and one clip plus one ``package`` job per selected
   candidate. Fan-out is idempotent: a generation whose selection is already
   frozen is never fanned out again, clip and candidate IDs are derived from
   the generation and the moment, and ``UNIQUE(generation_id, candidate_id)``
   and the package ``run_key`` back that up (T31).

Analysis that fails or is cancelled ends the generation ``failed`` or
``cancelled`` (it has no clips to derive a state from).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from sqlmodel import Session, select

from app import generations, media, proc
from app.analysis import chat_filter, score
from app.analysis import select as selection
from app.analysis import signals as sig
from app.files import resolve_data_path, sha256_file, write_synced
from app.jobs import NewJob, Outcome
from app.models import Asset, Candidate, Clip, Generation, Job, Vod, now_ms
from app.pipeline import (NewAsset, Transcriber, cached_asset, canonical_hash, default_transcriber, publish_derived,
                          transcribe_windows)
from app.worker import JobContext, JobError

NOT_SELECTED = "not_selected"  # ranked, but refinement, the second dedup or the cap of 12 dropped it


def _stable_id(prefix: str, *parts: object) -> str:
    digest = hashlib.sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest()
    return f"{prefix}_{digest[:16]}"


def candidate_row_id(generation_id: str, c: score.Candidate) -> str:
    return _stable_id("cand", generation_id, c.peak_ms, c.start_ms, c.end_ms)


def clip_row_id(generation_id: str, candidate_id: str) -> str:
    return _stable_id("clp", generation_id, candidate_id)


def _chat_filtered(path: Path, bots: tuple[str, ...]) -> tuple[list[int], dict[str, Any]]:
    """Times of the messages that count, and the counts for the run summary."""
    raw = json.loads(path.read_text())
    out = chat_filter.filter_chat((m for m in raw.get("messages", []) if isinstance(m, dict)), bots)
    version = raw.get("schema_version")
    senders = isinstance(version, int) and version >= chat_filter.SENDERS_SINCE_SCHEMA
    return out.times_ms, {**out.counts(), "senders_recorded": senders}


class AnalyzeStage:
    def __init__(self, transcriber: Transcriber | None = None, *, run: media.Runner | None = None) -> None:
        self.transcriber = transcriber or default_transcriber()
        self._run = run  # tests may replace ffmpeg; None means ctx.run (own process group, cancellable)

    # --- run --------------------------------------------------------------

    def run(self, ctx: JobContext) -> Outcome:
        with ctx.session() as s:
            gen = s.get(Generation, ctx.job.generation_id) if ctx.job.generation_id else None
            if gen is None:
                raise JobError("generation_missing", f"job {ctx.job.id} has no generation")
            if gen.mode != "auto":
                raise JobError("not_auto", f"generation {gen.id} is {gen.mode}, not auto")
            if gen.cancel_requested:
                raise proc.Cancelled("generation cancelled")
            sel = generations.selection(gen)
            if sel.get("frozen"):
                return self._already_frozen(s, gen)  # dispatched twice: nothing new
            vod = s.get(Vod, gen.vod_id)
            if vod is None or vod.state != "ready" or not vod.duration_ms:
                raise JobError("vod_not_ready", f"VOD {gen.vod_id} is not ingested")
            audio = s.exec(select(Asset).where(Asset.vod_id == vod.id, Asset.kind == "audio",
                                               Asset.state == "ready")).first()
            if audio is None:
                raise JobError("audio_missing", f"VOD {vod.id} has no ready audio asset")
            chat_meta = json.loads(audio.metadata_json or "{}").get("chat") or {"available": False}
            chat = s.get(Asset, chat_meta["asset_id"]) if chat_meta.get("available") and chat_meta.get("asset_id") else None
            if chat is not None and chat.state != "ready":
                chat = None
            analysis = generations.settings(gen).get("analysis") or {}
            weights = score.check_weights(analysis.get("weights"))
            chat_lag_ms = int(analysis.get("chat_lag_ms", sig.DEFAULT_CHAT_LAG_MS))
            threshold = float(analysis.get("threshold", score.DEFAULT_THRESHOLD))
            try:  # before any work: a bad value must not cost a whole transcription
                max_overlap_ms = selection.max_overlap_setting()
            except ValueError as e:
                raise JobError("bad_setting", str(e)) from e
            gen.state, gen.finished_at = "running", None
            s.add(gen)
            s.commit()
            gen_id, vod_id, duration_ms, revision = gen.id, vod.id, vod.duration_ms, gen.analysis_revision
            audio_rel, audio_sha = audio.relative_path, audio.sha256
            chat_rel, chat_sha = (chat.relative_path, chat.sha256) if chat is not None else (None, None)
            chat_reason = None if chat is not None else (chat_meta.get("reason") or "chat unavailable")

        bots = chat_filter.chat_bots_setting()
        signals, signals_asset_id, chat_counts, new_assets = self._signals(
            ctx, vod_id=vod_id, duration_ms=duration_ms, audio_rel=audio_rel, audio_sha=audio_sha,
            chat_rel=chat_rel, chat_sha=chat_sha, chat_lag_ms=chat_lag_ms, bots=bots)
        candidates = score.rank(signals, weights, threshold=threshold)
        with ctx.session() as s:  # stopped during signals: skip ASR
            g = s.get(Generation, gen_id)
            if ctx.cancel.is_set() or g is None or g.cancel_requested:
                raise proc.Cancelled("generation cancelled during analysis")

        words_ids: list[str] = []
        transcript = None
        windows = selection.asr_windows(candidates, duration_ms)
        if windows:
            res = transcribe_windows(ctx, self.transcriber, vod_id=vod_id, audio_rel=audio_rel,
                                     audio_sha=audio_sha, windows=windows, duration_ms=duration_ms)
            new_assets += res.new_assets
            words_ids, transcript = res.asset_ids, res.transcript
        signoffs = selection.signoff_phrases_setting()
        picked = (selection.select(candidates, transcript, duration_ms, signoff_phrases=signoffs,
                                   max_overlap_ms=max_overlap_ms)
                  if transcript is not None else [])

        summary = {
            "settings": {"weights": weights, "chat_lag_ms": chat_lag_ms, "threshold": threshold,
                         "signoff_phrases": list(signoffs), "outro_min_signoffs": selection.OUTRO_MIN_SIGNOFFS,
                         "max_overlap_ms": max_overlap_ms,
                         "chat_filter": chat_filter.settings_json(bots)},
            "signals_asset_id": signals_asset_id,
            "audio": {"active": signals.audio.active, "reason": signals.audio.reason},
            "chat": {"available": signals.chat.available, "active": signals.chat.active,
                     "reason": chat_reason or signals.chat.reason, "messages": chat_counts},
            "candidates": len(candidates),
            "asr_windows": [list(w) for w in windows],
        }
        return self._fan_out(gen_id, vod_id, revision, candidates, picked, words_ids, new_assets, summary)

    # --- signals ----------------------------------------------------------

    def _signals(self, ctx: JobContext, *, vod_id: str, duration_ms: int, audio_rel: str, audio_sha: str,
                 chat_rel: str | None, chat_sha: str | None, chat_lag_ms: int,
                 bots: tuple[str, ...]) -> tuple[sig.Signals, str, dict[str, Any] | None, list[NewAsset]]:
        """Signals, their asset ID, the chat message counts (None without chat) and new assets."""
        key = canonical_hash({
            "stage": "signals", "schema_version": sig.SIGNALS_SCHEMA_VERSION, "audio_sha256": audio_sha,
            "chat": {"sha256": chat_sha} if chat_sha else {"missing": True},
            "duration_ms": duration_ms, "chat_lag_ms": chat_lag_ms,
            "params": {"bin_ms": sig.BIN_MS, "audio_baseline_ms": sig.AUDIO_BASELINE_MS,
                       "chat_baseline_ms": sig.CHAT_BASELINE_MS, "chat_filter": chat_filter.settings_json(bots)},
        })
        cached = cached_asset(ctx, "signals", key)
        if cached is not None:
            path = resolve_data_path(ctx.data_dir, cached.relative_path)
            doc = json.loads(path.read_text())
            return sig.Signals.from_json(doc["signals"]), cached.id, doc.get("chat_messages"), []

        audio_path = resolve_data_path(ctx.data_dir, audio_rel)
        if not audio_path.is_file() or sha256_file(audio_path) != audio_sha:
            raise JobError("audio_missing", f"audio file is missing or changed: {audio_rel}")
        wav = ctx.tmp_dir / "audio16k.wav"
        run = self._run or ctx.run
        try:
            sig.decode_pcm16k(run, audio_path, wav, timeout_s=300 + duration_ms / 1000 / 20)
            level_db = sig.loudness_bins(wav, duration_ms)
        except sig.SignalsError as e:
            raise JobError("signals_failed", str(e)) from e
        except proc.Timeout as e:
            raise JobError("timeout", str(e), transient=True) from e
        finally:
            wav.unlink(missing_ok=True)
        chat_times, chat_counts = None, None
        if chat_rel is not None:
            chat_path = resolve_data_path(ctx.data_dir, chat_rel)
            if not chat_path.is_file() or sha256_file(chat_path) != chat_sha:
                raise JobError("chat_missing", f"chat file is missing or changed: {chat_rel}")
            chat_times, chat_counts = _chat_filtered(chat_path, bots)
        # Bins without decoded audio are NaN and get masked; chat None marks it unavailable.
        computed = sig.compute_signals(duration_ms, audio_db=level_db, chat_times_ms=chat_times,
                                       chat_lag_ms=chat_lag_ms)
        doc = computed.to_json()
        # Rank what is stored (values rounded in JSON), so a cache hit ranks identically.
        signals = sig.Signals.from_json(doc)
        tmp = ctx.tmp_dir / "signals.json"
        write_synced(tmp, json.dumps({"input_hash": key, "signals": doc, "chat_messages": chat_counts}))
        new = publish_derived(ctx, tmp, vod_id=vod_id, kind="signals", input_hash=key,
                              meta={"chat_lag_ms": chat_lag_ms, "n_bins": signals.n_bins})
        return signals, new.id, chat_counts, [new]

    # --- fan-out ----------------------------------------------------------

    @staticmethod
    def _package_jobs(gen: Generation, clip_ids: set[str]) -> list[NewJob]:
        return [NewJob(stage="package", run_key=generations.package_run_key(i["clip_id"]), generation_id=gen.id,
                       vod_id=gen.vod_id, clip_id=i["clip_id"])
                for i in generations.selection(gen)["clips"] if i["clip_id"] in clip_ids]

    def _already_frozen(self, s: Session, gen: Generation) -> Outcome:
        clip_ids = set(s.exec(select(Clip.id).where(Clip.generation_id == gen.id)).all())
        return Outcome(next_jobs=self._package_jobs(gen, clip_ids))

    def _fan_out(self, gen_id: str, vod_id: str, revision: int, candidates: list[score.Candidate],
                 picked: list[selection.Selected], words_ids: list[str], new_assets: list[NewAsset],
                 summary: dict[str, Any]) -> Outcome:
        cand_ids = {c.id: candidate_row_id(gen_id, c) for c in candidates}
        picked_ids = {p.candidate_id for p in picked}
        outcome = Outcome()

        def apply(s: Session) -> None:
            g = s.get(Generation, gen_id, populate_existing=True)
            sel = generations.selection(g)
            if sel.get("frozen"):
                # Another run froze it first (fan-out dispatched twice): keep
                # that selection and its assets, queue nothing new. This
                # run's files have no rows and are removed on worker start.
                clip_ids = set(s.exec(select(Clip.id).where(Clip.generation_id == gen_id)).all())
                outcome.next_jobs[:] = self._package_jobs(g, clip_ids)
                return
            if g.cancel_requested:
                # Stopped while analysing: no clips, no package jobs. The
                # worker records the job cancelled and on_end ends the generation.
                raise proc.Cancelled("generation cancelled during analysis")
            for new in new_assets:
                s.add(new.row())
            s.flush()
            items = []
            for c in candidates:
                s.add(Candidate(id=cand_ids[c.id], vod_id=vod_id, analysis_revision=revision, origin="detected",
                                start_ms=c.start_ms, end_ms=c.end_ms, heuristic_score=c.score,
                                rejection_reason=None if c.id in picked_ids else NOT_SELECTED))
            s.flush()
            for p in picked:
                cand_id = cand_ids[p.candidate_id]
                clip_id = clip_row_id(gen_id, cand_id)
                s.add(Clip(id=clip_id, generation_id=gen_id, candidate_id=cand_id, status="queued"))
                items.append({**p.to_json(), "clip_id": clip_id, "candidate_id": cand_id,
                              "hook_text": None})
            s.flush()
            sel.update({"clips": items, "words_asset_ids": words_ids, "frozen": True,
                        "frozen_at": now_ms(), "analysis": summary})
            g.selection_json = json.dumps(sel, sort_keys=True)
            if not items:
                g.state, g.finished_at = "empty", now_ms()  # analysis succeeded and found nothing
            s.add(g)
            s.flush()
            generations.refresh_state(s, gen_id)
            outcome.next_jobs[:] = self._package_jobs(g, {i["clip_id"] for i in items})

        outcome.apply = apply
        return outcome

    # --- end --------------------------------------------------------------

    def on_end(self, session: Session, job: Job, status: str) -> None:
        """Analysis did not succeed: a generation without a frozen selection has nothing to derive from."""
        generations.end_analysis(session, job.generation_id, status)
