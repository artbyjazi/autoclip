"""Offline checks for the YouTube caption path from import to transcription."""

from __future__ import annotations

import io
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
import yt_dlp
from autoclip.config import Settings
from autoclip.db import store
from autoclip.db.models import Job, new_id
from autoclip.pipeline import ffmpeg, highlights, ingest, transcribe, youtube_captions
from autoclip.pipeline.runner import PipelineRunner
from autoclip.pipeline.transcript import Transcript, Word
from yt_dlp.networking.exceptions import RequestError

MANUAL = {
    "events": [
        {
            "tStartMs": 1500,
            "dDurationMs": 1200,
            "segs": [{"utf8": "A manual caption."}],
        },
        {
            "tStartMs": 5000,
            "dDurationMs": 2000,
            "segs": [{"utf8": "After the gap."}],
        },
    ],
}
ROLLING = {
    "events": [
        {
            "tStartMs": 1000,
            "dDurationMs": 1500,
            "segs": [{"utf8": "hello"}, {"utf8": " world", "tOffsetMs": 500}],
        },
        {
            "tStartMs": 1800,
            "dDurationMs": 2200,
            "segs": [{"utf8": "world"}, {"utf8": " again", "tOffsetMs": 1000}],
        },
        {
            "tStartMs": 5000,
            "dDurationMs": 1000,
            "segs": [{"utf8": "again"}],
        },
    ],
}


@pytest.fixture
def fake_youtube(monkeypatch):
    metadata = {"title": "Synthetic YouTube import", "language": "en"}
    tracks = {}
    fetched = []

    def add_track(kind, language, data):
        url = f"https://www.youtube.com/api/timedtext/{kind}/{language}"
        metadata.setdefault(kind, {})[language] = [{"url": url, "ext": "json3"}]
        tracks[url] = data if isinstance(data, (bytes, RequestError)) else json.dumps(data).encode()

    class FakeYoutubeDL:
        def __init__(self, options):
            self.output = Path(options["outtmpl"].replace("%(ext)s", "mp4"))

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def extract_info(self, _url, *, download):
            assert download
            self.output.touch()
            return metadata

        def urlopen(self, request):
            fetched.append(request.url)
            data = tracks[request.url]
            if isinstance(data, RequestError):
                raise data
            return io.BytesIO(data)

    media = ffmpeg.MediaInfo(
        path=Path("source.mp4"), duration_s=10.0, has_video=True, has_audio=True
    )
    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYoutubeDL)
    monkeypatch.setattr(ingest, "_probe_and_validate", lambda _path: media)
    return add_track, fetched


def transcribe_source(source, settings):
    store.create_source(source)
    job = store.create_job(Job(id=new_id(), source_id=source.id))
    runner = PipelineRunner(job, source, settings=settings)
    transcript = runner._stage_transcribe(runner.workspace.audio)
    assert Transcript.load(runner.workspace.transcript) == transcript
    assert store.get_transcript(job.id).source == transcript.source
    return transcript


def test_manual_captions_skip_whisper_and_keep_cue_times(initialised_db, fake_youtube, monkeypatch):
    add_track, fetched = fake_youtube
    add_track("subtitles", "en-GB", MANUAL)
    add_track("automatic_captions", "en-orig", ROLLING)
    whisper = Mock(side_effect=AssertionError("YouTube captions should skip Whisper"))
    monkeypatch.setattr(transcribe, "transcribe", whisper)

    settings = Settings()
    source = ingest.ingest_youtube("https://youtu.be/synthetic", settings.ingest)
    transcript = transcribe_source(source, settings)

    whisper.assert_not_called()
    assert len(fetched) == 1
    assert transcript.source == "youtube"
    assert transcript.language == "en-GB"
    assert highlights.render_window_text(transcript, 0, 1) == (
        "[0]A manual caption. [1]After the gap."
    )
    assert transcript.time_range(0, 0) == (1.5, 2.7)
    assert transcript.time_range(1, 1) == (5.0, 7.0)
    assert transcript.pause_before(1) == pytest.approx(2.3)


def test_matching_automatic_track_deduplicates_rolling_captions(
    initialised_db, fake_youtube, monkeypatch
):
    add_track, fetched = fake_youtube
    add_track("subtitles", "de", MANUAL)
    add_track("subtitles", "en", b"invalid JSON")
    add_track("automatic_captions", "en-orig", ROLLING)
    whisper = Mock(side_effect=AssertionError("YouTube captions should skip Whisper"))
    monkeypatch.setattr(transcribe, "transcribe", whisper)

    settings = Settings()
    settings.whisper.language = "en"
    source = ingest.ingest_youtube(
        "https://youtu.be/synthetic", settings.ingest, language=settings.whisper.language
    )
    transcript = transcribe_source(source, settings)

    whisper.assert_not_called()
    assert len(fetched) == 2
    assert transcript.language == "en"
    assert transcript.words == [
        Word("hello", 1.0, 1.5),
        Word("world", 1.5, 2.5),
        Word("again", 2.8, 4.0),
        Word("again", 5.0, 6.0),
    ]


@pytest.mark.parametrize(
    "captions, enabled",
    [
        (None, True),
        (b"invalid JSON", True),
        (RequestError("caption request failed"), True),
        ({"events": []}, True),
        ({"events": [{"tStartMs": -1, "dDurationMs": 10, "segs": [{"utf8": "hi"}]}]}, True),
        (MANUAL, False),
    ],
)
def test_unusable_or_disabled_youtube_captions_fall_back_to_whisper(
    initialised_db, fake_youtube, monkeypatch, captions, enabled
):
    add_track, fetched = fake_youtube
    if captions is not None:
        add_track("subtitles", "en", captions)
    expected = Transcript(words=[Word("Whisper", 0.1, 1.0)])
    whisper = Mock(return_value=expected)
    monkeypatch.setattr(transcribe, "transcribe", whisper)

    settings = Settings()
    settings.ingest.prefer_youtube_captions = enabled
    source = ingest.ingest_youtube("https://youtu.be/synthetic", settings.ingest)
    assert transcribe_source(source, settings) == expected
    whisper.assert_called_once()
    assert bool(fetched) == (captions is not None and enabled)


def test_local_source_still_uses_whisper(initialised_db, fake_youtube, monkeypatch, tmp_path):
    media = tmp_path / "local.mp4"
    media.touch()
    source = ingest.ingest_file(media)
    expected = Transcript(words=[Word("local", 0.1, 1.0)])
    whisper = Mock(return_value=expected)
    monkeypatch.setattr(transcribe, "transcribe", whisper)

    assert transcribe_source(source, Settings()) == expected
    whisper.assert_called_once()


def test_corrupt_saved_captions_fall_back_to_whisper(initialised_db, fake_youtube, monkeypatch):
    add_track, _ = fake_youtube
    add_track("subtitles", "en", MANUAL)
    settings = Settings()
    source = ingest.ingest_youtube("https://youtu.be/synthetic", settings.ingest)
    sidecar = Path(source.path).with_name(youtube_captions.SIDECAR)
    assert sidecar.is_file()
    sidecar.write_text("invalid JSON", encoding="utf-8")
    expected = Transcript(words=[Word("Whisper", 0.1, 1.0)])
    whisper = Mock(return_value=expected)
    monkeypatch.setattr(transcribe, "transcribe", whisper)

    assert transcribe_source(source, settings) == expected
    whisper.assert_called_once()
