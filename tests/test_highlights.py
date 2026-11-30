"""Editorial validation and scoring for model-proposed highlights."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from autoclip.pipeline import boundaries, captions, highlights
from autoclip.pipeline.transcript import Segment, Transcript, Word
from autoclip.providers import ClipCandidate, DetectionConfig
from autoclip.providers.base import render_window_prompt


@pytest.mark.parametrize("start,end", [(60, 106), (292, 341)])
def test_actual_llama_bad_ranges_cannot_survive_even_with_corrected_hooks(start, end):
    transcript = Transcript.load(Path(__file__).parent / "fixtures" / "jwst_editorial.json")
    candidate = ClipCandidate(
        start_word_index=start,
        end_word_index=end,
        hook=transcript.text_between(start, start + 5),
        score=100,
    )
    assert (
        highlights.build_clips(
            transcript,
            [candidate],
            DetectionConfig(min_duration_s=20, max_duration_s=60),
            job_id="test",
        )
        == []
    )


def test_complete_jwst_explanation_is_preserved():
    transcript = Transcript.load(Path(__file__).parent / "fixtures" / "jwst_editorial.json")
    candidate = ClipCandidate(
        start_word_index=90,
        end_word_index=140,
        hook="in order to see",
        score=90,
    )
    clips = highlights.build_clips(transcript, [candidate], DetectionConfig(), job_id="test")
    assert len(clips) == 1
    assert clips[0].start_word == 90
    assert clips[0].end_word == 140


def test_unverifiable_hook_is_rejected_regardless_of_score():
    transcript = jwst_boundary_excerpt()
    candidate = ClipCandidate(
        start_word_index=0, end_word_index=50, hook="Invented hook", score=100
    )
    decisions = []
    assert (
        highlights.build_clips(
            transcript, [candidate], DetectionConfig(), job_id="test", decisions=decisions
        )
        == []
    )
    assert decisions[0]["status"] == "unverifiable_hook"


def test_complete_sentences_separated_by_long_silence_are_not_one_clip():
    transcript = Transcript(
        words=[
            Word("Opening", 0, 1),
            Word("today.", 1, 8),
            Word("Another", 21, 22),
            Word("thought.", 22, 30),
        ]
    )
    candidate = ClipCandidate(start_word_index=0, end_word_index=3, hook="Opening today", score=100)
    decisions = []
    assert (
        highlights.build_clips(
            transcript, [candidate], DetectionConfig(), job_id="test", decisions=decisions
        )
        == []
    )
    assert decisions[0]["status"] == "excessive_internal_silence"


@pytest.mark.parametrize("opening", ["नमस्ते दुनिया", "Don’t stop", "cafe\u0301 now", "नमस्ते world"])
def test_exact_multilingual_hook_matches_original_words(opening):
    transcript = Transcript(words=[Word(opening, 0, 1), Word("Next.", 1, 2)])
    assert highlights._hook_status(transcript, opening, 0, 1) == "match"


def test_valid_hook_survives_context_added_by_sentence_snap():
    transcript = jwst_boundary_excerpt()
    candidate = ClipCandidate(
        start_word_index=14,
        end_word_index=50,
        hook="Bang",
        score=95,
    )
    clips = highlights.build_clips(transcript, [candidate], DetectionConfig(), job_id="test")
    assert len(clips) == 1
    assert clips[0].start_word == 0
    assert clips[0].hook.startswith("in order to see")


def test_invalid_high_score_does_not_discard_overlapping_valid_candidate():
    transcript = jwst_boundary_excerpt()
    invalid = ClipCandidate(start_word_index=14, end_word_index=50, hook="we need", score=99)
    valid = ClipCandidate(start_word_index=0, end_word_index=50, hook="in order", score=90)
    decisions = []
    clips = highlights.build_clips(
        transcript, [invalid, valid], DetectionConfig(), job_id="test", decisions=decisions
    )
    assert len(clips) == 1
    assert clips[0].start_word == 0
    assert decisions[0]["status"] == "shifted_hook"
    assert decisions[1]["status"] == "accepted"


def test_prompt_contains_measured_times_and_actual_language():
    transcript = jwst_boundary_excerpt()
    transcript.language = "hi"
    window = highlights.build_windows(transcript)[0]
    prompt = render_window_prompt(window, DetectionConfig(language="en"))
    assert "55.47-56.13s" in prompt
    assert "Transcript language: hi" in prompt
    assert "last word's end minus the first word's start" in prompt


def test_word_budget_windows_cover_dense_speech_with_bounded_overlap():
    transcript = Transcript(words=[Word(f"word{i}", i * 0.1, i * 0.1 + 0.1) for i in range(1000)])
    windows = highlights.build_windows(transcript, window_s=120, overlap_s=20, max_words=120)
    assert all(window.word_count <= 120 for window in windows)
    assert windows[0].first_word == 0
    assert windows[-1].last_word == 999
    assert len(windows) < 20
    assert all(
        right.first_word <= left.last_word
        for left, right in zip(windows, windows[1:], strict=False)
    )


def test_quality_warnings_are_observations_not_a_rejection():
    transcript = Transcript(words=[Word("हाँ", i, i + 0.5) for i in range(5)])
    original = transcript.to_dict()
    assert any("consecutively" in warning for warning in transcript.quality_warnings())
    assert transcript.to_dict() == original


def test_shifted_hindi_hook_is_still_detected():
    transcript = Transcript(words=[Word("पहले", 0, 1), Word("नमस्ते दुनिया", 1, 2)])
    assert highlights._hook_status(transcript, "नमस्ते दुनिया", 0, 1) == "shifted"


async def test_provider_failure_is_preserved(tmp_path) -> None:
    async def fail(*args):
        raise RuntimeError("API quota exhausted")

    provider = SimpleNamespace(name="openai", model="test", detect_highlights=fail)
    path = tmp_path / "diagnostics.json"
    with pytest.raises(highlights.HighlightError, match="API quota exhausted"):
        await highlights.detect(
            jwst_boundary_excerpt(),
            provider,
            DetectionConfig(),
            job_id="test",
            diagnostics_path=path,
        )
    assert json.loads(path.read_text())["windows"][0]["status"] == "failed"


async def test_no_proposals_is_a_successful_empty_result(tmp_path) -> None:
    async def propose(*args):
        return SimpleNamespace(clips=[])

    provider = SimpleNamespace(name="ollama", model="test", detect_highlights=propose)
    path = tmp_path / "diagnostics.json"
    assert (
        await highlights.detect(
            jwst_boundary_excerpt(),
            provider,
            DetectionConfig(),
            job_id="test",
            diagnostics_path=path,
        )
        == []
    )
    assert json.loads(path.read_text())["windows"][0]["status"] == "ok"


async def test_rejected_candidates_return_empty_with_diagnostics(tmp_path) -> None:
    async def propose(*args):
        return SimpleNamespace(
            clips=[ClipCandidate(start_word_index=14, end_word_index=50, hook="we need", score=92)]
        )

    provider = SimpleNamespace(name="ollama", model="test", detect_highlights=propose)
    path = tmp_path / "diagnostics.json"
    assert (
        await highlights.detect(
            jwst_boundary_excerpt(),
            provider,
            DetectionConfig(),
            job_id="test",
            diagnostics_path=path,
        )
        == []
    )
    assert json.loads(path.read_text())["windows"][-1]["decisions"][0]["status"] == "shifted_hook"


def jwst_boundary_excerpt() -> Transcript:
    """Exact words 90-140 from the reviewed JWST transcript.

    The failed candidate began at original word 104 ("Bang") while claiming
    "we need" as its hook. Indices here are rebased by 90 for a focused fixture.
    """
    spec = [
        ("in", 55.47, 56.13),
        ("order", 56.13, 56.39),
        ("to", 56.39, 56.55),
        ("see", 56.55, 56.69),
        ("the", 56.69, 56.85),
        ("very", 56.85, 57.07),
        ("first", 57.07, 57.61),
        ("galaxies", 57.61, 58.23),
        ("that", 58.23, 58.53),
        ("were", 58.53, 58.63),
        ("formed", 58.63, 58.95),
        ("after", 58.95, 59.49),
        ("the", 59.49, 59.67),
        ("Big", 59.67, 59.85),
        ("Bang", 59.85, 60.17),
        ("we", 60.17, 60.83),
        ("need", 60.83, 61.19),
        ("to", 61.19, 61.59),
        ("look", 61.59, 62.07),
        ("in", 62.07, 62.31),
        ("infrared", 62.31, 62.77),
        ("light", 62.77, 63.09),
        ("because", 63.09, 63.39),
        ("those", 63.39, 63.73),
        ("galaxies", 63.73, 64.27),
        ("we", 64.27, 64.55),
        ("can", 64.55, 64.67),
        ("only", 64.67, 65.03),
        ("see", 65.03, 65.25),
        ("them", 65.25, 65.49),
        ("in", 65.49, 65.75),
        ("the", 65.75, 65.87),
        ("infrared", 65.87, 66.31),
        ("part", 66.31, 66.63),
        ("of", 66.63, 66.75),
        ("the", 66.75, 66.87),
        ("spectrum", 66.87, 67.23),
        ("and", 67.23, 67.77),
        ("this", 67.77, 67.89),
        ("is", 67.89, 68.01),
        ("actually", 68.01, 68.31),
        ("exactly", 68.31, 68.95),
        ("what", 68.95, 69.47),
        ("JWST", 69.47, 70.31),
        ("was", 70.31, 70.65),
        ("designed", 70.65, 71.19),
        ("to", 71.19, 71.49),
        ("be", 71.49, 71.61),
        ("able", 71.61, 71.77),
        ("to", 71.77, 71.93),
        ("do.", 71.93, 72.19),
    ]
    return Transcript(
        words=[Word(text=text, start=start, end=end) for text, start, end in spec],
        segments=[
            Segment("order to see … we", 56.13, 60.83, 1, 15),
            Segment("need to look … them in", 60.83, 65.75, 16, 30),
            Segment("the infrared … JWST was", 65.75, 70.65, 31, 44),
            Segment("designed to be able to do.", 70.65, 72.19, 45, 50),
        ],
    )


def test_jwst_candidate_never_starts_at_bang() -> None:
    transcript = jwst_boundary_excerpt()

    boundary = boundaries.refine(transcript, 14, 50, min_duration_s=15.0, max_duration_s=35.0)

    assert boundary is not None
    assert transcript.words[boundary.start_word].text == "in"
    assert transcript.words[boundary.start_word].text != "Bang"


def test_shifted_jwst_hook_is_rejected() -> None:
    transcript = jwst_boundary_excerpt()
    candidate = ClipCandidate(
        start_word_index=14,
        end_word_index=50,
        title="Why JWST sees the first galaxies",
        hook="we need",
        score=92,
        reason="Claims a hook that occurs after the selected opening.",
    )

    clips = highlights.build_clips(
        transcript,
        [candidate],
        DetectionConfig(min_duration_s=15.0, max_duration_s=35.0),
        job_id="jwst-regression",
    )

    assert clips == []


def test_missing_hook_and_incomplete_opening_reduce_score() -> None:
    transcript = jwst_boundary_excerpt()

    score, penalties = highlights._editorial_score(transcript, 14, 50, 95, hook_status="missing")

    assert score < 95
    assert any("hook" in penalty for penalty in penalties)
    assert any("opening" in penalty for penalty in penalties)


def test_new_campaign_ranking_respects_effective_duration_range() -> None:
    transcript = Transcript(
        words=[Word(f"word{i}" + ("." if i == 39 else ""), i, i + 1) for i in range(40)]
    )
    candidate = ClipCandidate(
        start_word_index=0, end_word_index=39, hook="word0 word1 word2 word3", score=90
    )
    base = {"min_duration_s": 20, "max_duration_s": 45}
    old = highlights.build_clips(transcript, [candidate], DetectionConfig(**base), job_id="old")
    new = highlights.build_clips(
        transcript,
        [candidate],
        DetectionConfig(**base, campaign_duration_ranking=True),
        job_id="new",
    )
    assert len(old) == len(new) == 1
    assert new[0].score == old[0].score + 5
    assert "exceeds" in old[0].reason
    assert "exceeds" not in new[0].reason


def test_exact_jwst_run_on_is_cleaned_without_changing_alignment() -> None:
    spec = [
        ("the", 175.74, 175.84),
        ("very", 175.84, 176.10),
        ("first", 176.10, 176.54),
        ("galaxies", 176.54, 177.14),
        ("that", 177.14, 177.44),
        ("were", 177.44, 177.56),
        ("that", 177.56, 177.94),
        ("formed", 177.94, 178.18),
        ("after", 178.18, 178.62),
        ("the", 178.62, 178.80),
        ("Big", 178.80, 178.96),
        ("Bang", 178.96, 179.20),
        ("part", 179.20, 179.56),
        ("of", 179.56, 179.70),
        ("space", 179.70, 179.92),
        ("we've", 179.92, 180.16),
        ("never", 180.16, 180.40),
        ("seen", 180.40, 180.70),
        ("before", 180.70, 181.06),
    ]
    words = [Word(text=text, start=start, end=end) for text, start, end in spec]

    cleaned = captions.clean_display_words(words)
    groups = captions.group_words(cleaned, max_words=20)

    assert "were that formed" not in " ".join(word.text for word in cleaned)
    assert groups[0].text.endswith("Big Bang.")
    assert groups[1].text.startswith("Part of space")
    assert cleaned[-1].end == words[-1].end
