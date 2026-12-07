"""W4-X1: outro penalty by content (docs/SPEC.md "Moment scoring > Select").

A clip whose own transcript (the words inside its refined interval) holds 2 or
more sign-off phrases ranks below every clip without them. It is not deleted.
"""

from __future__ import annotations

import pytest

from app.analysis import select as sl
from app.analysis.asr import AsrWord, FakeAsr
from app.caption_words import Transcript
from tests.unit.test_select import H, S, cand, sentence, transcript_for


# ------------------------------------------------------------- phrase count

@pytest.mark.parametrize("text, n", [
    ("", 0),
    ("what a play", 0),
    ("Thank you guys so much", 1),
    ("thank you guys, goodnight!", 2),
    ("Good night chat. See you tomorrow", 2),
    ("see you guys see you guys", 2),  # every occurrence counts
    ("we got raided by a raid", 1),  # word boundaries: "raided" is not "raid"
    ("RAID! raid.", 2),
    ("I'm ending the stream, peace out", 2),
    ("love you guys’ energy", 1),  # curly apostrophe is a word boundary like any punctuation
    ("goodnightmare", 0),
    ("good   night", 1),  # spacing does not matter
])
def test_count_signoffs(text, n):
    assert sl.count_signoffs(text) == n


def test_count_signoffs_custom_list_and_empty_list():
    assert sl.count_signoffs("gg go next, gg", ["gg"]) == 2
    assert sl.count_signoffs("goodnight goodnight", []) == 0
    # phrases are normalised the same way as the text
    assert sl.count_signoffs("Thanks for watching!", ["Thanks, for WATCHING"]) == 1


def test_default_phrase_list():
    assert sl.DEFAULT_SIGNOFF_PHRASES == (
        "thank you guys", "thanks for watching", "goodnight", "good night", "see you tomorrow", "see you guys",
        "ending the stream", "end the stream", "love you guys", "peace out", "raid")
    assert sl.OUTRO_MIN_SIGNOFFS == 2


def test_signoff_phrases_setting_from_env():
    assert sl.signoff_phrases_setting({}) == sl.DEFAULT_SIGNOFF_PHRASES
    assert sl.signoff_phrases_setting({sl.SIGNOFF_ENV: "gg go next, Bye Chat ,,"}) == ("gg go next", "bye chat")
    assert sl.signoff_phrases_setting({sl.SIGNOFF_ENV: ""}) == ()  # set but empty: rule off


# ------------------------------------------------------------- select

def _three(d: int):
    """Three well-separated candidates, ranks 1-3, with one sentence of speech each."""
    a, b, c = cand(1, 600 * S, d, 3.0), cand(2, 1200 * S, d, 2.5), cand(3, 1800 * S, d, 2.0)
    return a, b, c


def test_outro_clip_ranks_below_all_clips_without_signoffs():
    d = H
    a, b, c = _three(d)
    words = (sentence(["thank", "you", "guys,", "goodnight", "everyone."], 595 * S)  # a: 2 sign-offs
             + sentence(["what", "a", "play."], 1195 * S)
             + sentence(["no", "way."], 1795 * S))
    tr = transcript_for(sl.asr_windows([a, b, c], d), words)
    out = sl.select([a, b, c], tr, d)
    assert [r.candidate_id for r in out] == [b.id, c.id, a.id]  # kept, not deleted
    assert [r.rank for r in out] == [1, 2, 3]
    assert [r.signoffs for r in out] == [0, 0, 2]


def test_one_signoff_is_not_an_outro():
    d = H
    a, b, c = _three(d)
    words = sentence(["see", "you", "guys", "very", "early."], 595 * S) + sentence(["what", "a", "play."], 1195 * S)
    tr = transcript_for(sl.asr_windows([a, b, c], d), words)
    out = sl.select([a, b, c], tr, d)
    assert [r.candidate_id for r in out] == [a.id, b.id, c.id]
    assert out[0].signoffs == 1


def test_outro_clips_keep_their_order_among_themselves():
    d = H
    a, b, c = _three(d)
    bye = ["good", "night", "and", "peace", "out."]
    words = sentence(bye, 595 * S) + sentence(bye, 1195 * S) + sentence(["no", "way."], 1795 * S)
    tr = transcript_for(sl.asr_windows([a, b, c], d), words)
    out = sl.select([a, b, c], tr, d)
    assert [r.candidate_id for r in out] == [c.id, a.id, b.id]


def test_only_words_inside_the_clip_count():
    d = H
    a, b, c = _three(d)
    # Sign-offs 40 s after a's peak: inside a's +-60 s ASR window, outside its refined clip.
    words = sentence(["what", "a", "play."], 595 * S) + sentence(["thank", "you", "guys", "goodnight."], 640 * S)
    tr = transcript_for(sl.asr_windows([a, b, c], d), words)
    out = sl.select([a, b, c], tr, d)
    r = next(r for r in out if r.candidate_id == a.id)
    assert r.end_ms <= 640 * S
    assert r.signoffs == 0 and out[0].candidate_id == a.id


def test_outro_demotion_can_push_a_clip_past_the_cap():
    d = 4 * H
    cs = [cand(i + 1, (i + 1) * 300 * S, d, 20.0 - i) for i in range(13)]
    words = sentence(["goodnight", "chat,", "love", "you", "guys."], 300 * S - 5 * S)  # in cs[0]
    tr = transcript_for(sl.asr_windows(cs, d), words)
    out = sl.select(cs, tr, d)
    assert len(out) == 12
    assert [r.candidate_id for r in out] == [c.id for c in cs[1:13]]  # cs[0] ranks 13th: below the cap


def test_outro_clip_does_not_block_an_overlapping_clip_without_signoffs():
    d = H
    # a [585, 615] opens on the sign-offs; b [589, 619] starts after the sentence that holds them.
    a, b = cand(1, 600 * S, d, 3.0), cand(2, 604 * S, d, 2.0)
    words = (sentence(["thank", "you", "guys,", "good", "night."], 585_500)
             + sentence(["so", "anyway", "what", "a", "play."], 589 * S, step=600))
    tr = transcript_for(sl.asr_windows([a, b], d), words)
    plain = sl.select([a, b], tr, d, signoff_phrases=[])
    assert [r.candidate_id for r in plain] == [a.id]  # rule off: b is a's near-duplicate
    out = sl.select([a, b], tr, d)
    # Rule on: a ranks below b, so b is kept and a becomes the near-duplicate.
    assert [(r.candidate_id, r.signoffs) for r in out] == [(b.id, 0)]
    assert out[0].start_ms > 588 * S


def test_empty_phrase_list_turns_the_rule_off():
    d = H
    a, b, c = _three(d)
    words = sentence(["thank", "you", "guys,", "goodnight."], 595 * S)
    tr = transcript_for(sl.asr_windows([a, b, c], d), words)
    out = sl.select([a, b, c], tr, d, signoff_phrases=())
    assert [r.candidate_id for r in out] == [a.id, b.id, c.id]
    assert all(r.signoffs == 0 for r in out)


def test_joined_tokens_are_matched_as_one_word():
    d = H
    a, b, c = _three(d)
    words = [AsrWord(text="good", start_ms=596 * S, end_ms=596 * S + 300),
             AsrWord(text="nig", start_ms=596 * S + 300, end_ms=596 * S + 450, joins_previous=True),
             AsrWord(text="ht", start_ms=596 * S + 450, end_ms=596 * S + 600, joins_previous=True),
             AsrWord(text=" peace", start_ms=597 * S, end_ms=597 * S + 300),
             AsrWord(text=" out", start_ms=597 * S + 400, end_ms=597 * S + 700),
             AsrWord(text=".", start_ms=597 * S + 700, end_ms=597 * S + 750, joins_previous=True)]
    tr = Transcript.from_windows([(w0, w1, FakeAsr([AsrWord(text=x.text, start_ms=x.start_ms - w0,
                                                             end_ms=x.end_ms - w0, joins_previous=x.joins_previous)
                                                     for x in words if w0 <= x.start_ms < w1]
                                                    ).transcribe(None, duration_ms=w1 - w0))  # type: ignore[arg-type]
                                  for w0, w1 in sl.asr_windows([a, b, c], d)])
    out = sl.select([a, b, c], tr, d)
    # "good"+"nig"+"ht" is "goodnight" (unjoined, "good nig ht" matches nothing); "peace out." is the second.
    assert [(r.candidate_id, r.signoffs) for r in out] == [(b.id, 0), (c.id, 0), (a.id, 2)]


def test_phrase_cut_by_the_clip_edge_does_not_count():
    d = H
    a, b, c = _three(d)
    # "thank you" ends a's speech; "guys goodnight" starts 50 s later, outside any 20-60 s clip around the peak.
    words = sentence(["thank", "you"], 599 * S) + sentence(["guys", "goodnight."], 649 * S)
    tr = transcript_for(sl.asr_windows([a, b, c], d), words)
    out = sl.select([a, b, c], tr, d)
    r = next(r for r in out if r.candidate_id == a.id)
    assert r.end_ms <= 649 * S and r.signoffs == 0 and out[0].candidate_id == a.id


def test_outro_penalty_with_exclusions_and_a_smaller_cap():
    d = 4 * H
    cs = [cand(i + 1, (i + 1) * 300 * S, d, 20.0 - i) for i in range(4)]
    words = sentence(["thanks", "for", "watching,", "goodnight."], 300 * S - 5 * S)  # in cs[0]
    tr = transcript_for(sl.asr_windows(cs, d), words)
    out = sl.select(cs, tr, d, exclusions=[(600 * S - 1, 600 * S)], max_selected=2)  # cs[1] excluded
    assert [r.candidate_id for r in out] == [cs[2].id, cs[3].id]  # cs[0] demoted past the cap of 2
    out = sl.select(cs, tr, d, max_selected=4)
    assert [r.candidate_id for r in out] == [cs[1].id, cs[2].id, cs[3].id, cs[0].id]


def test_no_transcript_means_no_penalty():
    d = 4 * H
    cs = [cand(i + 1, (i + 1) * 300 * S, d, 20.0 - i) for i in range(3)]
    out = sl.select(cs, Transcript(windows=(), words=()), d)
    assert [r.candidate_id for r in out] == [c.id for c in cs]
