"""Editorial validation and scoring for model-proposed highlights."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from autoclip.pipeline import boundaries, captions, highlights
from autoclip.pipeline.transcript import Segment, Transcript, Word
from autoclip.providers import ClipCandidate, DetectionConfig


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


async def test_rejected_candidates_do_not_report_success(tmp_path) -> None:
    async def propose(*args):
        return SimpleNamespace(
            clips=[ClipCandidate(start_word_index=14, end_word_index=50, hook="we need", score=92)]
        )

    provider = SimpleNamespace(name="ollama", model="test", detect_highlights=propose)
    with pytest.raises(highlights.HighlightError, match="editorial validation"):
        await highlights.detect(
            jwst_boundary_excerpt(),
            provider,
            DetectionConfig(),
            job_id="test",
            diagnostics_path=tmp_path / "diagnostics.json",
        )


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
