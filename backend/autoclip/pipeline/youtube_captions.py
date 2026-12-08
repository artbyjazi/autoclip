"""Use YouTube JSON3 captions on the original media timeline."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlsplit

from .transcript import Segment, Transcript, Word

if TYPE_CHECKING:
    from yt_dlp import YoutubeDL

log = logging.getLogger(__name__)
SIDECAR = "youtube-captions.json"


def _language_key(language: str) -> str:
    return language.lower().replace("_", "-").removesuffix("-orig")


def _matches(language: str, requested: str) -> bool:
    return _language_key(language).split("-")[0] == _language_key(requested).split("-")[0]


def download(
    ydl: YoutubeDL, metadata: dict, directory: Path, *, language: str, duration_s: float
) -> None:
    """Save the first usable track, trying matching manual captions before ASR."""
    from yt_dlp.networking import Request
    from yt_dlp.networking.exceptions import RequestError

    manual = metadata.get("subtitles") or {}
    automatic = metadata.get("automatic_captions") or {}
    desired = (
        language
        or metadata.get("language")
        or next((key for key in automatic if key.endswith("-orig")), "")
    )
    if not desired and len(manual) == 1:
        desired = next(iter(manual))

    for tracks in (manual, automatic):
        ordered = sorted(
            tracks,
            key=lambda key: (
                _language_key(key) != _language_key(desired),
                not key.endswith("-orig"),
            ),
        )
        for tag in ordered:
            if desired and not _matches(tag, desired):
                continue
            for track in tracks[tag]:
                url = track.get("url")
                if track.get("ext") != "json3" or not url:
                    continue
                try:
                    # yt-dlp also lists machine-translated variants as automatic captions.
                    if tracks is automatic and "tlang" in parse_qs(urlsplit(url).query):
                        continue
                    headers = track.get("http_headers") or metadata.get("http_headers")
                    with ydl.urlopen(Request(url, headers=headers)) as response:
                        data = json.loads(response.read())
                    if _parse(data, _language_key(tag), duration_s) is None:
                        continue
                    sidecar = {"language": tag.removesuffix("-orig"), "captions": data}
                    (directory / SIDECAR).write_text(
                        json.dumps(sidecar, ensure_ascii=False), encoding="utf-8"
                    )
                    return
                except (OSError, RequestError, ValueError):
                    # Caption failure must not turn a successful media download into an error.
                    log.debug("Could not use YouTube captions for language %s.", tag)


def load(directory: Path, *, language: str, duration_s: float) -> Transcript | None:
    try:
        sidecar = json.loads((directory / SIDECAR).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(sidecar, dict):
        return None
    tag = sidecar.get("language")
    if not isinstance(tag, str) or not tag or (language and not _matches(tag, language)):
        return None
    return _parse(sidecar.get("captions"), tag, duration_s)


def _parse(data: Any, language: str, duration_s: float) -> Transcript | None:
    if not isinstance(data, dict) or not isinstance(data.get("events"), list):
        return None

    transcript = Transcript(language=language, model="json3", source="youtube")
    previous_tokens: list[str] = []
    previous_end = 0.0
    previous_window = None
    for event in data["events"]:
        if not isinstance(event, dict):
            return None
        if "segs" not in event:
            continue  # Window positioning and style events carry no speech.
        spans = _event_spans(event, duration_s)
        if spans is None:
            return None
        if not spans:
            continue

        tokens = [token.casefold() for span in spans for token in span.text.split()]
        window = event.get("wWinId")
        repeats = 0
        if not event.get("aAppend") and window == previous_window and spans[0].start < previous_end:
            # Rolling captions can repeat the end of one cue at the start of the next.
            for size in range(min(len(previous_tokens), len(tokens)), 0, -1):
                if previous_tokens[-size:] == tokens[:size]:
                    repeats = size
                    break
        previous_tokens, previous_end, previous_window = tokens, spans[-1].end, window

        first = len(transcript.words)
        for span in spans:
            words = span.text.split()
            if repeats >= len(words):
                repeats -= len(words)
                continue
            if transcript.words and span.start < transcript.words[-1].start:
                return None
            transcript.words.append(Word(" ".join(words[repeats:]), span.start, span.end))
            repeats = 0
        if first < len(transcript.words):
            words_added = transcript.words[first:]
            transcript.segments.append(
                Segment(
                    text=" ".join(word.text for word in words_added),
                    start=words_added[0].start,
                    end=words_added[-1].end,
                    first_word=first,
                    last_word=len(transcript.words),
                )
            )
    return transcript if transcript.words else None


def _event_spans(event: dict, duration_s: float) -> list[Word] | None:
    chunks = event["segs"]
    if not isinstance(chunks, list):
        return None
    if any(
        not isinstance(chunk, dict) or not isinstance(chunk.get("utf8"), str) for chunk in chunks
    ):
        return None
    if not any(chunk["utf8"].strip() for chunk in chunks):
        return []
    start = event.get("tStartMs")
    duration = event.get("dDurationMs")
    if type(start) is not int or type(duration) is not int or start < 0 or duration <= 0:
        return None
    # Cap implausible timestamps before conversion to seconds.
    if start + duration > 2**53:
        return None
    end = (start + duration) / 1000
    if duration_s > 0:
        end = min(end, duration_s)

    text_at: dict[int, list[str]] = {}
    offset = 0
    for chunk in chunks:
        next_offset = chunk.get("tOffsetMs", offset)
        if type(next_offset) is not int or not offset <= next_offset <= duration:
            return None
        offset = next_offset
        text_at.setdefault(offset, []).append(chunk["utf8"])

    # One indexed span per observed timestamp. With cue-only timing, the whole
    # cue shares a single index instead of inventing word boundaries.
    spans = []
    times = list(text_at)
    for index, offset in enumerate(times):
        text = " ".join("".join(text_at[offset]).split())
        if not text:
            continue
        span_start = (start + offset) / 1000
        span_end = min(end, (start + times[index + 1]) / 1000) if index + 1 < len(times) else end
        if span_end <= span_start:
            return None
        spans.append(Word(text, span_start, span_end))
    return spans
