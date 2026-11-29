"""Clip boundary refinement.

An LLM proposes a word range. Turning that into a cut that sounds deliberate
takes three passes:

1. **Sentence snap** — move the edges to sentence boundaries, so a clip never
   opens or closes mid-thought.
2. **Duration clamp** — pull an overlong end back to the last complete boundary.
   Short candidates are dropped rather than padded with unrelated speech.
3. **Silence alignment** — nudge the final seconds into a measured audio trough.

Step 3 is what a fixed ±0.25s pad can't do. Padding by a constant clips breaths
and plosives, because the gap before a word varies with how the speaker breathes.
Cutting inside actual silence is where a human editor would put the blade.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from .prepare import Silence
from .text import normalised_tokens
from .transcript import Transcript

log = logging.getLogger(__name__)

#: How many words around the model's guess we'll search for a boundary. Whisper
#: punctuation is sparse, so a complete sentence can easily span more than the
#: old twelve-word radius.
SENTENCE_SEARCH_WORDS = 30

#: Fallback padding when no silence is measurable near the boundary.
FALLBACK_LEAD_S = 0.25
FALLBACK_TAIL_S = 0.35

#: How far from a boundary we'll look for a usable silence.
SILENCE_SEARCH_RADIUS_S = 0.75

#: How far into the silence before the first word the clip should start.
#: Enough to catch the breath before speech without a dead beat at the front.
SILENCE_LEAD_S = 0.12
#: How long to hold after the last word before cutting.
SILENCE_TAIL_S = 0.28

#: Never cut closer than this to the edge of a detected silence — silence
#: detection has hysteresis, and the true edge sits slightly inside.
SILENCE_MARGIN_S = 0.04

# Segment edges describe ASR decoding chunks, not complete thoughts.
_DANGLING_ENDINGS = {
    "a",
    "an",
    "the",
    "in",
    "of",
    "to",
    "with",
    "for",
    "because",
    "and",
    "or",
    "और",
    "कि",
    "के",
    "की",
    "का",
    "में",
    "से",
}


def complete_end(transcript: Transcript, index: int) -> bool:
    tokens = normalised_tokens(transcript.words[index].text)
    if not tokens or tokens[-1] in _DANGLING_ENDINGS:
        return False
    if transcript.words[index].ends_sentence:
        return True
    if index == len(transcript.words) - 1:
        return True
    return transcript.pause_before(index + 1) >= 0.6


@dataclass
class Boundary:
    start_s: float
    end_s: float
    start_word: int
    end_word: int

    @property
    def duration_s(self) -> float:
        return self.end_s - self.start_s


def refine(
    transcript: Transcript,
    start_word: int,
    end_word: int,
    *,
    silences: list[Silence] | None = None,
    min_duration_s: float = 15.0,
    max_duration_s: float = 35.0,
) -> Boundary | None:
    """Refine a proposed word range into a cuttable boundary.

    Returns None when the range cannot be made to satisfy the duration
    constraints — a candidate that would need to be butchered is better dropped.

    Preconditions:
        transcript has word-level timings; start_word and end_word are valid
        indices with start_word < end_word.
    """
    if not transcript.words:
        return None

    last_index = len(transcript.words) - 1
    start_word = max(0, min(start_word, last_index))
    end_word = max(start_word, min(end_word, last_index))

    start_word = snap_start_to_sentence(transcript, start_word)
    end_word = snap_end_to_sentence(transcript, end_word)

    if end_word <= start_word:
        return None

    end_word = _clamp_duration(transcript, start_word, end_word, min_duration_s, max_duration_s)
    if end_word is None:
        return None

    start_s, end_s = transcript.time_range(start_word, end_word)
    previous_word_end = transcript.words[start_word - 1].end if start_word > 0 else 0.0
    start_s = align_start(start_s, silences or [], not_before_s=previous_word_end)
    next_word_start = transcript.words[end_word + 1].start if end_word < last_index else end_s
    end_s = min(align_end(end_s, silences or []), max(end_s, next_word_start))

    # Alignment can only ever widen the clip, so re-check the ceiling.
    if end_s - start_s > max_duration_s:
        spoken_start, spoken_end = transcript.time_range(start_word, end_word)
        # Remove optional room tone, never trim the selected spoken word.
        start_s = max(start_s, end_s - max_duration_s)
        start_s = min(start_s, spoken_start)
        end_s = min(end_s, start_s + max_duration_s)
        if end_s < spoken_end:
            start_s, end_s = spoken_start, spoken_end

    return Boundary(
        start_s=max(0.0, start_s), end_s=end_s, start_word=start_word, end_word=end_word
    )


# --------------------------------------------------------------------------
# Sentence snapping
# --------------------------------------------------------------------------


def snap_start_to_sentence(transcript: Transcript, index: int) -> int:
    """Move ``index`` to the first word of the nearest sentence.

    A word starts a sentence if the word before it ended one. Index 0 always
    qualifies. Ties prefer moving earlier, since starting slightly wide is
    recoverable while clipping the hook is not.
    """
    if index <= 0:
        return 0
    if (
        any(segment.first_word == index + 1 for segment in transcript.segments)
        and _include_leading_phrase(transcript, index + 1) == index
    ):
        return index

    # A start may move backward to recover missing context, but never forward
    # into a later fragment. Prefer real punctuation, then use an ASR segment
    # edge as a fallback for Whisper output with little punctuation.
    lower = max(0, index - SENTENCE_SEARCH_WORDS)
    for candidate in range(index, max(1, lower) - 1, -1):
        if transcript.words[candidate - 1].ends_sentence:
            return candidate

    segment_starts = {segment.first_word for segment in transcript.segments}
    for candidate in range(index, lower - 1, -1):
        if candidate in segment_starts:
            return _include_leading_phrase(transcript, candidate)

    if lower == 0 and index < SENTENCE_SEARCH_WORDS:
        return 0

    return index


def _include_leading_phrase(transcript: Transcript, index: int) -> int:
    """Repair a segment split inside a high-confidence opening phrase."""
    if index <= 0:
        return index
    previous = transcript.words[index - 1].text.strip(".,!?;:\"'").casefold()
    current = transcript.words[index].text.strip(".,!?;:\"'").casefold()
    if (previous, current) == ("in", "order"):
        return index - 1
    return index


def snap_end_to_sentence(transcript: Transcript, index: int) -> int:
    """Move ``index`` to the last word of the nearest sentence.

    Ties prefer moving later — ending on the complete thought rather than
    truncating it.
    """
    last_index = len(transcript.words) - 1
    if index >= last_index:
        return last_index

    upper = min(last_index, index + SENTENCE_SEARCH_WORDS)
    for candidate in range(index, upper + 1):
        if complete_end(transcript, candidate):
            return candidate

    return index


def _clamp_duration(
    transcript: Transcript,
    start_word: int,
    end_word: int,
    min_duration_s: float,
    max_duration_s: float,
) -> int | None:
    """Adjust ``end_word`` so the clip fits the duration range.

    Returns the adjusted end index, or None if no sentence boundary produces a
    valid length.
    """
    start_s = transcript.words[start_word].start

    def duration_at(index: int) -> float:
        return transcript.words[index].end - start_s

    if duration_at(end_word) > max_duration_s:
        # Walk back to the last sentence end that fits.
        for candidate in range(end_word, start_word, -1):
            if duration_at(candidate) <= max_duration_s and complete_end(transcript, candidate):
                end_word = candidate
                break
        else:
            # No complete sentence or segment boundary fits. An arbitrary word
            # cut would manufacture a missing payoff, so drop the candidate.
            return None

    duration = duration_at(end_word)
    if (
        duration < min_duration_s
        or duration > max_duration_s
        or not complete_end(transcript, end_word)
    ):
        return None

    return end_word


# --------------------------------------------------------------------------
# Silence alignment
# --------------------------------------------------------------------------


def align_start(start_s: float, silences: list[Silence], *, not_before_s: float = 0.0) -> float:
    """Pull the clip start into the silence bordering the first word.

    ``not_before_s`` is normally the preceding transcript word's end. It is a
    hard editorial invariant: lead-in may include breath or room tone, never
    audible speech that has no burned caption.
    """
    not_before_s = max(0.0, min(not_before_s, start_s))
    silence = _silence_ending_near(start_s, silences, not_before_s=not_before_s)
    if silence is None:
        return max(not_before_s, start_s - FALLBACK_LEAD_S)

    # A silence shorter than twice the margin can't accommodate it; clamping to
    # the silence's own end keeps the cut out of the preceding word, which is
    # the point of aligning at all.
    earliest = max(not_before_s, min(silence.start + SILENCE_MARGIN_S, silence.end))
    preferred = silence.end - SILENCE_LEAD_S
    return min(start_s, max(not_before_s, max(earliest, min(preferred, start_s))))


def align_end(end_s: float, silences: list[Silence]) -> float:
    """Push the clip end into the silence following the last word."""
    silence = _silence_starting_near(end_s, silences)
    if silence is None:
        return end_s + FALLBACK_TAIL_S

    latest = max(silence.end - SILENCE_MARGIN_S, silence.start)
    preferred = silence.start + SILENCE_TAIL_S
    return max(end_s, min(preferred, latest))


def _silence_ending_near(
    t: float, silences: list[Silence], *, not_before_s: float = 0.0
) -> Silence | None:
    """Find a silence bordering ``t`` without crossing preceding speech."""
    best: Silence | None = None
    best_distance = SILENCE_SEARCH_RADIUS_S
    for silence in silences:
        if silence.end < not_before_s or silence.start < not_before_s - SILENCE_MARGIN_S:
            continue
        distance = abs(silence.end - t)
        if distance <= best_distance:
            best_distance = distance
            best = silence
    return best


def _silence_starting_near(t: float, silences: list[Silence]) -> Silence | None:
    """Find the silence whose start sits closest to ``t``, within the radius."""
    best: Silence | None = None
    best_distance = SILENCE_SEARCH_RADIUS_S
    for silence in silences:
        distance = abs(silence.start - t)
        if distance <= best_distance:
            best_distance = distance
            best = silence
    return best
