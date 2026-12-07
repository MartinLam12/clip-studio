"""The ``ingest`` job stage: Twitch VOD URL -> audio asset + optional chat asset.

docs/SPEC.md "Architecture > Pipeline order" step 1 and "Security and rights":

1. The VOD's URL passes the allowlist (``request_ingest`` already checked it
   before creating any row; checked again here).
2. yt-dlp (Twitch VOD extractor only) resolves it without downloading media;
   the resolved URLs must pass the allowlist again and name the same VOD, and
   the stream must have ended.
3. Disk check: estimated need plus the 5 GB reserve, before any download.
4. Download ``Audio_Only`` (else the lowest video rendition) into
   tmp/{job_id}/, copy its audio into an .m4a, probe it (duration within
   12 s of the VOD's) and decode it end to end.
5. Chat is allowed to fail: the VOD still becomes ready, with chat marked
   unavailable (and why) on the audio asset's metadata.
6. Publish: fsync, rename into media/{vod_id}/audio|chat/, then commit the
   asset rows and ``vods.state = ready`` with the job's success.
"""

from __future__ import annotations

import json
import os
from pathlib import Path, PurePosixPath

from sqlmodel import Session, select

from app import generations, jobs, media, proc
from app.files import fsync_dir, fsync_file, sha256_file, write_synced
from app.jobs import NewJob, Outcome
from app.media import ChatSource, ChatUnavailable, MediaError, TwitchGqlChat, UrlRejected
from app.models import Asset, Job, Vod, new_id
from app.worker import JobContext, JobError

CHAT_SCHEMA_VERSION = 2  # 2: messages carry the sender's login ("author")
# Metadata duration is whole seconds and HLS ends on a segment boundary
# (Twitch segments are up to 10 s); anything shorter is a truncated download.
AUDIO_DURATION_TOLERANCE_S = 12.0


def ingest_run_key(vod_id: str) -> str:
    return f"ingest:{vod_id}"


def request_ingest(session: Session, source_url: str) -> tuple[str, int | None]:
    """Validate the URL, then create the VOD row and its ingest job. Commits.

    A rejected URL raises ``UrlRejected`` before any row or job exists (T14).
    A VOD already importing or ready for the same canonical URL is reused
    (returns its ID and ``None``).
    """
    vod_url = media.parse_twitch_vod_url(source_url)
    try:
        vod, job_id = ensure_vod(session, vod_url)
        session.commit()
    except BaseException:
        session.rollback()
        raise
    return vod.id, job_id


def ensure_vod(session: Session, vod_url: media.TwitchVod) -> tuple[Vod, int | None]:
    """The VOD row for an allowlisted URL, created with its ingest job if needed. No commit.

    A VOD already importing or ready for the same canonical URL is reused
    (job id ``None``); a failed one is not.
    """
    existing = session.exec(select(Vod).where(Vod.source_url == vod_url.canonical_url, Vod.state != "failed")
                            .order_by(Vod.created_at.desc())).first()
    if existing is not None:
        return existing, None
    vod = Vod(id=new_id("vod"), source_url=vod_url.canonical_url, platform="twitch", state="importing")
    session.add(vod)
    session.flush()
    job_id = jobs.enqueue(session, NewJob(stage="ingest", run_key=ingest_run_key(vod.id), vod_id=vod.id))
    return vod, job_id


def chat_status(session: Session, vod_id: str) -> dict:
    """``{"available": bool, "reason": str | None, ...}`` from the VOD's ready audio asset."""
    audio = session.exec(select(Asset).where(Asset.vod_id == vod_id, Asset.kind == "audio",
                                             Asset.state == "ready")).first()
    if audio is None:
        return {"available": False, "reason": "not ingested"}
    return json.loads(audio.metadata_json).get("chat", {"available": False, "reason": "unknown"})


class IngestStage:
    def __init__(self, *, chat: ChatSource | None = None, run: media.Runner | None = None,
                 disk_reserve_bytes: int = media.DISK_RESERVE_BYTES) -> None:
        self.chat = chat if chat is not None else TwitchGqlChat()
        self._run = run  # tests replace yt-dlp; None means ctx.run (own process group, cancellable)
        self.disk_reserve_bytes = disk_reserve_bytes

    def run(self, ctx: JobContext) -> Outcome:
        try:
            return self._ingest(ctx)
        except UrlRejected as e:
            raise JobError("url_rejected", f"{e.code}: {e.message}") from e
        except MediaError as e:
            raise JobError(e.code, e.message, transient=e.transient) from e
        except media.ProbeTimeout as e:
            raise JobError("probe_timeout", str(e), transient=True) from e
        except media.ProbeError as e:
            raise JobError("audio_invalid", str(e)) from e
        except proc.Timeout as e:
            raise JobError("timeout", str(e), transient=True) from e

    def _ingest(self, ctx: JobContext) -> Outcome:
        run = self._run or ctx.run
        with ctx.session() as s:
            vod = s.get(Vod, ctx.job.vod_id) if ctx.job.vod_id else None
            if vod is None:
                raise JobError("vod_missing", f"job {ctx.job.id} has no VOD")
            vod_id, source_url = vod.id, vod.source_url

        vod_url = media.parse_twitch_vod_url(source_url)
        info = media.fetch_vod_info(run, vod_url, ctx.tmp_dir / "info.json")
        choice = media.choose_audio_format(info)
        media.check_disk(ctx.data_dir, media.ingest_bytes_needed(info, choice), self.disk_reserve_bytes)

        dl_dir = ctx.tmp_dir / "download"
        dl_dir.mkdir()
        downloaded = media.download_format(run, ctx.tmp_dir / "info.json", choice.format_id, dl_dir,
                                           timeout_s=600 + info.duration_s / 10)
        audio_tmp = ctx.tmp_dir / "audio.m4a"
        media.extract_audio(run, downloaded, audio_tmp, timeout_s=300 + info.duration_s / 50)
        downloaded.unlink()
        audio = media.probe_audio(audio_tmp)
        if audio.duration_s < info.duration_s - AUDIO_DURATION_TOLERANCE_S:
            raise JobError("audio_incomplete", f"audio is {audio.duration_s:.1f} s but the VOD is "
                                               f"{info.duration_s:.1f} s", transient=True)
        media.decode_check_audio(run, audio_tmp, timeout_s=300 + info.duration_s / 20)

        chat_tmp = ctx.tmp_dir / "chat.json"
        try:
            messages = self.chat.fetch(vod_url.video_id, cancel=ctx.cancel)
        except ChatUnavailable as e:
            messages, chat_reason = None, str(e)[:500] or "chat unavailable"
        else:
            chat_reason = None
            write_synced(chat_tmp, json.dumps({
                "schema_version": CHAT_SCHEMA_VERSION, "video_id": vod_url.video_id,
                "messages": [{"t_ms": m.t_ms, "text": m.text, "author": m.author} for m in messages],
            }, ensure_ascii=False))

        audio_id = new_id("ast")
        chat_id = new_id("ast") if messages is not None else None
        audio_rel = PurePosixPath("media", vod_id, "audio", f"{audio_id}.m4a")
        chat_rel = PurePosixPath("media", vod_id, "chat", f"{chat_id}.json") if chat_id else None
        audio_sha, audio_size = sha256_file(audio_tmp), audio_tmp.stat().st_size
        chat_sha = sha256_file(chat_tmp) if chat_rel else None
        chat_size = chat_tmp.stat().st_size if chat_rel else None
        fsync_file(audio_tmp)

        if ctx.cancel.is_set():  # last point where cancel wins
            raise proc.Cancelled("cancelled before publish")
        published = [(audio_tmp, ctx.data_dir / audio_rel)]
        if chat_rel is not None:
            published.append((chat_tmp, ctx.data_dir / chat_rel))
        for src, dst in published:
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.replace(src, dst)
            fsync_dir(dst.parent)

        chat_meta = ({"available": True, "reason": None, "asset_id": chat_id, "messages": len(messages)}
                     if messages is not None else {"available": False, "reason": chat_reason})
        audio_meta = {
            "codec": audio.codec, "sample_rate": audio.sample_rate, "channels": audio.channels,
            "duration_ms": round(audio.duration_s * 1000), "start_ms": round(audio.start_s * 1000),
            "source": choice.kind, "format_id": choice.format_id, "video_id": vod_url.video_id,
            "metadata_duration_ms": round(info.duration_s * 1000), "chat": chat_meta,
        }

        def apply(s: Session) -> None:
            s.add(Asset(id=audio_id, vod_id=vod_id, kind="audio", relative_path=str(audio_rel), sha256=audio_sha,
                        size_bytes=audio_size, offset_ms=0, metadata_json=json.dumps(audio_meta, sort_keys=True)))
            if chat_rel is not None:
                s.add(Asset(id=chat_id, vod_id=vod_id, kind="chat", relative_path=str(chat_rel), sha256=chat_sha,
                            size_bytes=chat_size, offset_ms=0,
                            metadata_json=json.dumps({"messages": len(messages)})))
            v = s.get(Vod, vod_id, populate_existing=True)
            v.duration_ms = round(audio.duration_s * 1000)  # probed, not yt-dlp's whole seconds
            v.platform = "twitch"
            v.state = "ready"
            s.add(v)
            s.flush()
            # Generations that were waiting for this VOD move on to
            # transcription in the same transaction (none can be missed).
            generations.start_waiting(s, vod_id)

        return Outcome(apply=apply)

    def on_end(self, session: Session, job: Job, status: str) -> None:
        jobs.end_ingest(session, job, status)
        if job.vod_id is not None and status != "retrying":
            session.flush()
            generations.fail_for_vod(session, job.vod_id, status)


def remove_unrecorded_ingest_files(data_dir: Path, recorded: set[str]) -> list[Path]:
    """Files renamed into media/ by a worker that died before committing their rows.

    Audio and chat (ingest), fetched sections and transcripts (pipeline),
    signals (analyze).
    Only ``ast_*`` names the stages create; anything else is left alone.
    """
    removed = []
    media_dir = data_dir / "media"
    if not media_dir.is_dir():
        return removed
    for pattern in ("*/audio/ast_*.m4a", "*/chat/ast_*.json", "*/source/ast_*", "*/derived/*/words_ast_*.json",
                    "*/derived/*/signals_ast_*.json"):
        for path in media_dir.glob(pattern):
            rel = str(path.relative_to(data_dir))
            if path.is_file() and rel not in recorded:
                path.unlink(missing_ok=True)
                removed.append(path)
    return removed
