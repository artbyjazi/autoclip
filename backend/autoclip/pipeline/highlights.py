"""Highlight detection — transcript in, ranked clips out.

The transcript is cut into overlapping windows so that long videos fit inside
small context windows, each window is scored by the configured provider, and the
resulting candidates are merged, deduplicated, boundary-refined, and ranked.

Overlap matters: a clip straddling a window edge would otherwise be seen only in
halves by both windows and proposed by neither. The overlap costs tokens and
buys back the clips that live on the seams.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from pathlib import Path

from ..db.models import Clip, new_id
from ..providers import ClipCandidate, DetectionConfig, LLMProvider, TranscriptWindow
from . import boundaries
from .prepare import Silence
from .text import normalised_tokens
from .transcript import Transcript

log = logging.getLogger(__name__)

#: Window length and overlap in seconds of speech.
WINDOW_S = 8 * 60
OVERLAP_S = 60

#: Two candidates covering this much of the same words are the same clip.
DEDUPE_IOU = 0.4

#: Hosted providers tolerate parallel windows; a local model is already
#: saturating the GPU, so extra concurrency only adds contention.
HOSTED_CONCURRENCY = 3
LOCAL_CONCURRENCY = 1

# Editorial scoring is deliberately deterministic. Small models are useful for
# proposing moments, but their absolute 0-100 scores are not trustworthy enough
# to be the final ranking signal.
IDEAL_MIN_DURATION_S = 18.0
IDEAL_MAX_DURATION_S = 35.0
MIN_PUBLISHABLE_SCORE = 50
MAX_INTERNAL_PAUSE_S = 2.5

_OPENING_PRONOUNS = {
    "he",
    "her",
    "hers",
    "him",
    "his",
    "it",
    "its",
    "she",
    "that",
    "they",
    "this",
}
_WEAK_OPENERS = {"and", "anyway", "because", "but", "so", "then", "um", "well", "yeah"}


class HighlightError(RuntimeError):
    """Highlight detection produced nothing usable."""


def build_windows(
    transcript: Transcript,
    *,
    window_s: float = WINDOW_S,
    overlap_s: float = OVERLAP_S,
    max_words: int = 1200,
) -> list[TranscriptWindow]:
    """Split a transcript into overlapping windows.

    Preconditions:
        overlap_s is less than window_s, otherwise windows would never advance.
    """
    if not transcript.words:
        return []
    if overlap_s >= window_s:
        raise ValueError("overlap_s must be smaller than window_s")
    if window_s <= 0 or overlap_s < 0 or max_words < 2:
        raise ValueError("window_s/max_words must be positive and overlap_s non-negative")

    windows: list[TranscriptWindow] = []
    total_words = len(transcript.words)
    cursor = 0
    warnings = transcript.quality_warnings()

    while cursor < total_words:
        window_start_time = transcript.words[cursor].start
        window_end_time = window_start_time + window_s

        last = cursor
        while (
            last + 1 < total_words
            and last - cursor + 1 < max_words
            and transcript.words[last + 1].end <= window_end_time
        ):
            last += 1

        windows.append(_make_window(transcript, cursor, last, warnings))

        if last >= total_words - 1:
            break

        # Step forward by (window - overlap), measured in time then converted
        # back to a word index so overlap stays constant regardless of pace.
        next_time = transcript.words[last].end - overlap_s
        next_cursor = transcript.index_at_time(next_time)
        # Dense speech can hit the word budget before the time limit. Bound
        # overlap by half a window to avoid advancing just one word per request.
        cursor = max(cursor + max(1, (last - cursor + 1) // 2), next_cursor)

    return windows


def _make_window(
    transcript: Transcript, first: int, last: int, warnings: list[str] | None = None
) -> TranscriptWindow:
    start_s, end_s = transcript.time_range(first, last)
    words = transcript.slice(first, last)
    speakers = sorted({w.speaker for w in words if w.speaker})
    return TranscriptWindow(
        text=render_window_text(transcript, first, last),
        first_word=first,
        last_word=last,
        duration_s=end_s - start_s,
        speakers=speakers,
        language=transcript.language,
        quality_warnings=warnings if warnings is not None else transcript.quality_warnings(),
    )


def render_window_text(transcript: Transcript, first: int, last: int) -> str:
    """Render words as ``[index]word`` so the model can cite exact positions.

    Tagging every word is verbose, but it's the reason the model can't
    miscount — it never has to derive an index, only copy one.
    """
    parts: list[str] = []
    current_speaker: str | None = None

    for index in range(first, min(last + 1, len(transcript.words))):
        word = transcript.words[index]
        if word.speaker and word.speaker != current_speaker:
            current_speaker = word.speaker
            parts.append(f"\n<{word.speaker}>")
        parts.append(f"[{index}]{word.text} ({word.start:.2f}-{word.end:.2f}s)")

    return " ".join(parts).strip()


# --------------------------------------------------------------------------
# Detection
# --------------------------------------------------------------------------


async def detect(
    transcript: Transcript,
    provider: LLMProvider,
    config: DetectionConfig,
    *,
    job_id: str,
    silences: list[Silence] | None = None,
    on_progress: Callable[[float], None] | None = None,
    diagnostics_path: Path | None = None,
) -> list[Clip]:
    """Run detection across the whole transcript and return ranked clips."""
    windows = (
        build_windows(transcript, window_s=120, overlap_s=20, max_words=120)
        if provider.name == "ollama"
        else build_windows(transcript)
    )
    if not windows:
        raise HighlightError("The transcript is empty, so there is nothing to clip.")

    log.info("Detecting highlights across %d window(s) with %s.", len(windows), provider.name)

    concurrency = LOCAL_CONCURRENCY if provider.name == "ollama" else HOSTED_CONCURRENCY
    semaphore = asyncio.Semaphore(concurrency)
    completed = 0
    lock = asyncio.Lock()
    outcomes: list[dict] = []
    quality_warnings = transcript.quality_warnings()
    for warning in quality_warnings:
        log.warning("Transcript review: %s", warning)

    def save_diagnostics(clips: list[Clip] | None = None) -> None:
        if diagnostics_path is None:
            return
        payload = {
            "provider": provider.name,
            "model": provider.model,
            "prompt_version": config.prompt_version,
            "duration_range_s": [config.min_duration_s, config.max_duration_s],
            "temperature": config.temperature,
            "language": transcript.language,
            "quality_warnings": quality_warnings,
            "windows": outcomes,
            "final_clip_count": len(clips or []),
        }
        diagnostics_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = diagnostics_path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(diagnostics_path)

    async def run_window(window: TranscriptWindow) -> list[ClipCandidate]:
        nonlocal completed
        async with semaphore:
            outcome = {
                "first_word": window.first_word,
                "last_word": window.last_word,
                "duration_s": window.duration_s,
                "prompt_characters": len(window.text),
            }
            try:
                result = await provider.detect_highlights(window, config)
                candidates = result.clips
                outcome.update(status="ok", candidates=[c.model_dump() for c in candidates])
            except Exception as exc:
                # One bad window shouldn't lose the whole video's other windows.
                log.warning(
                    "Window %d-%d failed (%s); continuing with the remaining windows.",
                    window.first_word,
                    window.last_word,
                    exc,
                )
                candidates = []
                outcome.update(status="failed", error=str(exc))
            outcomes.append(outcome)
            async with lock:
                completed += 1
                if on_progress:
                    on_progress(completed / len(windows))
            return candidates

    results = await asyncio.gather(*(run_window(w) for w in windows))
    candidates = [c for group in results for c in group]
    save_diagnostics()

    failures = [outcome for outcome in outcomes if outcome["status"] == "failed"]
    if failures and not candidates:
        raise HighlightError(
            f"{provider.name}: {len(failures)} of {len(windows)} highlight windows failed; "
            f"no candidates were returned. First provider error: {failures[0]['error']}"
        )

    if not candidates:
        raise HighlightError(
            f"{provider.name} completed {len(windows)} highlight windows but proposed no clips. "
            f"Transcript language: {transcript.language or 'undetermined'}. "
            "Review transcription quality, language and clip duration settings. "
            + (" ".join(quality_warnings) if quality_warnings else "")
        )

    log.info("Providers proposed %d raw candidates.", len(candidates))
    decisions: list[dict] = []
    clips = build_clips(
        transcript,
        candidates,
        config,
        job_id=job_id,
        silences=silences or [],
        decisions=decisions,
    )
    outcomes.append({"status": "editorial_checks", "decisions": decisions})
    save_diagnostics(clips)
    if not clips:
        counts: dict[str, int] = {}
        for decision in decisions:
            status = decision["status"]
            counts[status] = counts.get(status, 0) + 1
        raise HighlightError(
            f"{provider.name} proposed {len(candidates)} candidates, but none passed "
            f"editorial validation: {counts}. See highlights_diagnostics.json in the job workspace."
        )
    return clips


def build_clips(
    transcript: Transcript,
    candidates: list[ClipCandidate],
    config: DetectionConfig,
    *,
    job_id: str,
    silences: list[Silence] | None = None,
    decisions: list[dict] | None = None,
) -> list[Clip]:
    """Validate and refine all proposals, then deduplicate and rank survivors."""
    clips: list[Clip] = []
    clip_decisions: dict[str, dict] = {}
    for candidate in candidates:
        decision = {"candidate": candidate.model_dump(), "status": "accepted"}
        if decisions is not None:
            decisions.append(decision)
        if not 0 <= candidate.start_word_index < candidate.end_word_index < len(transcript.words):
            decision["status"] = "invalid_indices"
            continue
        # Verify what the provider actually proposed before our sentence snap
        # adds context. Never punish the provider for our own boundary change.
        hook_status = _hook_status(
            transcript, candidate.hook, candidate.start_word_index, candidate.end_word_index
        )
        if hook_status != "match":
            decision["status"] = "shifted_hook" if hook_status == "shifted" else "unverifiable_hook"
            continue
        boundary = boundaries.refine(
            transcript,
            candidate.start_word_index,
            candidate.end_word_index,
            silences=silences or [],
            min_duration_s=config.min_duration_s,
            max_duration_s=config.max_duration_s,
        )
        if boundary is None:
            decision["status"] = "invalid_duration_or_boundary"
            log.debug(
                "Dropped candidate %d-%d: no valid boundary within the duration range.",
                candidate.start_word_index,
                candidate.end_word_index,
            )
            continue

        largest_pause = max(
            (
                transcript.pause_before(index)
                for index in range(boundary.start_word + 1, boundary.end_word + 1)
            ),
            default=0.0,
        )
        decision["largest_internal_pause_s"] = largest_pause
        if largest_pause > MAX_INTERNAL_PAUSE_S:
            decision["status"] = "excessive_internal_silence"
            continue

        score, penalties = _editorial_score(
            transcript,
            boundary.start_word,
            boundary.end_word,
            candidate.score,
            hook_status=hook_status,
            ideal_min_duration_s=(
                config.min_duration_s if config.campaign_duration_ranking else IDEAL_MIN_DURATION_S
            ),
            ideal_max_duration_s=(
                config.max_duration_s if config.campaign_duration_ranking else IDEAL_MAX_DURATION_S
            ),
        )
        decision.update(score=score, penalties=penalties, hook_status=hook_status)
        decision["refined_range"] = {
            "start_word": boundary.start_word,
            "end_word": boundary.end_word,
            "start_s": boundary.start_s,
            "end_s": boundary.end_s,
        }
        if score < MIN_PUBLISHABLE_SCORE:
            decision["status"] = "below_score_threshold"
            log.debug(
                "Dropped candidate %d-%d: deterministic score %d (%s).",
                candidate.start_word_index,
                candidate.end_word_index,
                score,
                ", ".join(penalties),
            )
            continue

        reason = candidate.reason.strip()
        if penalties:
            note = "Auto checks: " + "; ".join(penalties) + "."
            reason = f"{reason} {note}".strip()

        clips.append(
            Clip(
                id=new_id(),
                job_id=job_id,
                start_s=boundary.start_s,
                end_s=boundary.end_s,
                start_word=boundary.start_word,
                end_word=boundary.end_word,
                title=candidate.title.strip()
                or transcript.text_between(
                    boundary.start_word, min(boundary.start_word + 8, boundary.end_word)
                ),
                hook=transcript.text_between(
                    boundary.start_word, min(boundary.start_word + 7, boundary.end_word)
                ),
                score=score,
                reason=reason,
            )
        )
        clip_decisions[clips[-1].id] = decision

    # Refinement can move edges enough that two survivors now overlap.
    clips = _dedupe_clips(clips)
    distinct_ids = {clip.id for clip in clips}
    clips.sort(key=lambda c: c.score, reverse=True)
    clips = clips[: config.max_clips]
    kept_ids = {clip.id for clip in clips}
    for clip_id, decision in clip_decisions.items():
        if clip_id not in kept_ids:
            decision["status"] = "rank_limit" if clip_id in distinct_ids else "duplicate_proposal"

    for rank, clip in enumerate(clips, start=1):
        clip.rank = rank

    log.info("Produced %d final clips.", len(clips))
    return clips


def _normalised_tokens(text: str) -> list[str]:
    return normalised_tokens(text)


def _hook_status(transcript: Transcript, hook: str, start_word: int, end_word: int) -> str:
    """Return ``match``, ``shifted``, ``absent``, or ``missing`` for a hook.

    A hook found later inside the candidate is conclusive evidence that the
    model described a different opening than the indices it returned. That
    candidate is rejected. A hook not found at all receives a score penalty:
    it may be a paraphrase from a weaker model, but it is not silently trusted.
    """
    hook_tokens = _normalised_tokens(hook)
    if not hook_tokens:
        return "missing"

    actual = [_normalised_tokens(word.text) for word in transcript.slice(start_word, end_word)]
    actual_tokens = [token for tokens in actual for token in tokens]
    size = len(hook_tokens)
    if actual_tokens[:size] == hook_tokens:
        return "match"

    for offset in range(1, len(actual_tokens) - size + 1):
        if actual_tokens[offset : offset + size] == hook_tokens:
            return "shifted"
    return "absent"


def _editorial_score(
    transcript: Transcript,
    start_word: int,
    end_word: int,
    raw_score: int,
    *,
    hook_status: str,
    ideal_min_duration_s: float = IDEAL_MIN_DURATION_S,
    ideal_max_duration_s: float = IDEAL_MAX_DURATION_S,
) -> tuple[int, list[str]]:
    """Apply reproducible penalties to a model's subjective score."""
    penalties: list[tuple[int, str]] = []
    words = transcript.slice(start_word, end_word)
    tokens = [_normalised_tokens(word.text) for word in words]
    flat = [part for token in tokens for part in token]

    if hook_status == "absent":
        penalties.append((20, "quoted hook is not in the selected range"))
    elif hook_status == "missing":
        penalties.append((8, "model supplied no verifiable hook"))

    segment_starts = {segment.first_word for segment in transcript.segments}
    complete_opening = (
        start_word == 0
        or transcript.words[start_word - 1].ends_sentence
        or start_word in segment_starts
    )
    if not complete_opening:
        penalties.append((18, "opening is not a sentence or transcript-segment boundary"))

    if flat and flat[0] in _WEAK_OPENERS:
        penalties.append((10, f"weak opening word '{flat[0]}'"))
    if flat and flat[0] in _OPENING_PRONOUNS:
        penalties.append((12, f"opening pronoun '{flat[0]}' may lack context"))

    segment_ends = {segment.last_word for segment in transcript.segments}
    if not transcript.words[end_word].ends_sentence and end_word not in segment_ends:
        penalties.append((15, "ending has no complete payoff boundary"))

    repeated = any(flat[index : index + 4] == [flat[index]] * 4 for index in range(len(flat) - 3))
    if repeated:
        penalties.append((5, "long consecutive repetition needs transcript review"))

    duration = transcript.words[end_word].end - transcript.words[start_word].start
    if duration > ideal_max_duration_s:
        amount = min(20, max(5, round(duration - ideal_max_duration_s)))
        penalties.append((amount, f"{duration:.1f}s exceeds the {ideal_max_duration_s:.0f}s ideal"))
    elif duration < ideal_min_duration_s:
        penalties.append((5, f"{duration:.1f}s is shorter than the ideal range"))

    score = max(0, min(100, raw_score - sum(amount for amount, _ in penalties)))
    return score, [label for _, label in penalties]


def dedupe(
    candidates: list[ClipCandidate], *, iou_threshold: float = DEDUPE_IOU
) -> list[ClipCandidate]:
    """Greedily keep the highest-scoring candidate from each overlapping cluster.

    Overlapping windows mean the same moment is often proposed two or three
    times, sometimes with slightly different edges. Highest score wins.
    """
    ordered = sorted(candidates, key=lambda c: c.score, reverse=True)
    kept: list[ClipCandidate] = []

    for candidate in ordered:
        if any(
            _iou(
                candidate.start_word_index,
                candidate.end_word_index,
                existing.start_word_index,
                existing.end_word_index,
            )
            > iou_threshold
            for existing in kept
        ):
            continue
        kept.append(candidate)

    return kept


def _dedupe_clips(clips: list[Clip], *, iou_threshold: float = DEDUPE_IOU) -> list[Clip]:
    ordered = sorted(clips, key=lambda c: c.score, reverse=True)
    kept: list[Clip] = []
    for clip in ordered:
        if any(
            _iou(clip.start_word, clip.end_word, other.start_word, other.end_word) > iou_threshold
            for other in kept
        ):
            continue
        kept.append(clip)
    return kept


def _iou(a_start: int, a_end: int, b_start: int, b_end: int) -> float:
    """Intersection over union of two inclusive index ranges."""
    intersection = max(0, min(a_end, b_end) - max(a_start, b_start) + 1)
    if intersection == 0:
        return 0.0
    union = (a_end - a_start + 1) + (b_end - b_start + 1) - intersection
    return intersection / union if union else 0.0
