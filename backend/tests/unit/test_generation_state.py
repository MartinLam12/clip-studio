"""T32 (unit part): generation outcomes derived from clip outcomes.

docs/SPEC.md "Data model > State transitions": completed when every selected
clip produced a valid video; partial when at least one did and at least one
failed; empty when analysis succeeded but found nothing above threshold;
failed when analysis failed or no clip produced a video; cancelled when you
stopped it, with ready clips kept.
"""

from __future__ import annotations

import pytest

from app.generations import derive_state
from app.models import Clip, Generation, Vod


def gen(state: str = "running", cancel: bool = False) -> Generation:
    return Generation(id="gen_1", vod_id="vod_1", mode="auto", request_key="k", request_hash="h", state=state,
                      cancel_requested=cancel)


def clips(*statuses: str) -> list[Clip]:
    return [Clip(id=f"clp_{i}", generation_id="gen_1", candidate_id=f"cand_{i}", status=s)
            for i, s in enumerate(statuses)]


READY_VOD = Vod(id="vod_1", source_url="u", platform="twitch", state="ready")


@pytest.mark.parametrize("statuses, expected", [
    (("ready", "ready"), "completed"),
    (("ready", "needs_attention"), "completed"),  # a valid video with warnings still counts
    (("ready", "failed"), "partial"),
    (("needs_attention", "failed", "cancelled"), "partial"),
    (("failed", "failed"), "failed"),  # no clip produced a video
    (("failed", "cancelled"), "failed"),
    (("ready", "rendering"), "running"),
    (("queued", "queued"), "running"),
])
def test_t32_outcome_from_clips(statuses, expected):
    assert derive_state(gen(), READY_VOD, clips(*statuses)) == expected


def test_t32_empty_when_analysis_found_nothing():
    assert derive_state(gen("empty"), READY_VOD, []) == "empty"


def test_t32_failed_when_analysis_failed():
    # The analyze stage stores "failed" on a generation that has no clips.
    assert derive_state(gen("failed"), READY_VOD, []) == "failed"


def test_t32_failed_when_ingest_failed():
    vod = Vod(id="vod_1", source_url="u", platform="twitch", state="failed")
    assert derive_state(gen("queued"), vod, []) == "failed"


@pytest.mark.parametrize("statuses", [("ready", "rendering"), ("queued",), ()])
def test_t32_cancelled_wins_and_keeps_ready_clips(statuses):
    cs = clips(*statuses)
    assert derive_state(gen(cancel=True), READY_VOD, cs) == "cancelled"
    assert [c.status for c in cs] == list(statuses)  # deriving never touches a clip


def test_t32_waiting_for_analysis():
    assert derive_state(gen("queued"), READY_VOD, []) == "queued"
    assert derive_state(gen("running"), READY_VOD, []) == "running"


def test_t32_running_while_exports_settle():
    assert derive_state(gen(), READY_VOD, clips("ready"), exports_active=True) == "running"
