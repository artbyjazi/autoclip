"""Retry must never trust stale or partially written intermediate artifacts."""

import wave
from pathlib import Path

import pytest
from autoclip.config import Settings
from autoclip.db import store
from autoclip.db.models import Clip, Job, Source
from autoclip.pipeline import cache
from autoclip.pipeline.runner import PipelineError, PipelineRunner
from autoclip.pipeline.transcript import Transcript, Word


def test_artifact_requires_matching_inputs_and_complete_content(tmp_path):
    artifact = tmp_path / "transcript.json"
    artifact.write_text("complete", encoding="utf-8")
    assert not cache.matches(artifact, "inputs")
    cache.record(artifact, "inputs")
    assert cache.matches(artifact, "inputs")
    assert not cache.matches(artifact, "other model")
    artifact.write_text("truncated", encoding="utf-8")
    assert not cache.matches(artifact, "inputs")


def make_runner(tmp_path):
    source_path = tmp_path / "source.wav"
    source_path.write_bytes(b"source-a")
    source = store.create_source(
        Source(id="source", type="upload", path=str(source_path), duration_s=1, has_video=False)
    )
    job = store.create_job(Job(id="job", source_id=source.id))
    return PipelineRunner(job, source, settings=Settings())


def test_transcript_reuse_requires_matching_source_and_whisper_settings(
    initialised_db, tmp_path, monkeypatch
):
    from autoclip.pipeline import runner as module

    runner = make_runner(tmp_path)
    audio = runner.workspace.audio
    with wave.open(str(audio), "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        stream.writeframes(b"\0\0" * 16000)
    calls = []

    def transcribe(*args, **kwargs):
        calls.append(True)
        return Transcript(words=[Word("Hello.", 0, 1)])

    monkeypatch.setattr(module.transcribe, "transcribe", transcribe)
    runner._stage_transcribe(audio)
    runner._stage_transcribe(audio)
    assert len(calls) == 1
    runner.settings.whisper.model = "base"
    runner._stage_transcribe(audio)
    assert len(calls) == 2
    # A new retry computes source identity again, even if its size is unchanged.
    Path(runner.source.path).write_bytes(b"source-b")
    PipelineRunner(runner.job, runner.source, settings=runner.settings)._stage_transcribe(audio)
    assert len(calls) == 3


def test_prepare_rechecks_content_and_missing_thumbnail_files(
    initialised_db, tmp_path, monkeypatch
):
    from autoclip.pipeline import runner as module

    runner = make_runner(tmp_path)
    runner.source.has_video = True
    calls = []

    def extract(source, destination, **kwargs):
        calls.append("audio")
        with wave.open(str(destination), "wb") as stream:
            stream.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            stream.writeframes(b"\0\0" * 16000)

    def thumbnails(source, destination, **kwargs):
        calls.append("thumbnail")
        destination.mkdir()
        (destination / "thumb.jpg").write_bytes(b"frame")

    monkeypatch.setattr(module.prepare, "extract_audio", extract)
    monkeypatch.setattr(module.prepare, "generate_thumbnails", thumbnails)
    runner._stage_prepare()
    runner._stage_prepare()
    assert calls == ["audio", "thumbnail"]
    (runner.workspace.thumbnails / "thumb.jpg").unlink()
    runner._stage_prepare()
    assert calls == ["audio", "thumbnail", "thumbnail"]
    Path(runner.source.path).write_bytes(b"source-b")
    PipelineRunner(runner.job, runner.source, settings=runner.settings)._stage_prepare()
    assert calls[-2:] == ["audio", "thumbnail"]


async def test_stale_selection_preserves_reviewed_clips(initialised_db, tmp_path):
    runner = make_runner(tmp_path)
    store.replace_clips(
        runner.job.id, [Clip(id="kept", job_id=runner.job.id, status="kept", start_s=0, end_s=1)]
    )
    with pytest.raises(PipelineError, match="existing edits and exports have been preserved"):
        await runner._stage_highlights(Transcript(), [])
    assert store.get_clip("kept").status == "kept"


async def test_empty_highlight_result_is_reused_but_config_change_recomputes(
    initialised_db, tmp_path, monkeypatch
):
    from types import SimpleNamespace

    from autoclip.pipeline import runner as module

    runner = make_runner(tmp_path)
    calls = []

    async def release():
        pass

    async def detect(*args, **kwargs):
        calls.append(True)
        return []

    monkeypatch.setattr(
        module, "build_provider", lambda *a: SimpleNamespace(name="local", release=release)
    )
    monkeypatch.setattr(module.highlights, "detect", detect)
    await runner._stage_highlights(Transcript(), [])
    await runner._stage_highlights(Transcript(), [])
    assert len(calls) == 1
    runner.settings.clips.max_clips = 2
    await runner._stage_highlights(Transcript(), [])
    assert len(calls) == 2


@pytest.mark.parametrize("ranking_version,expected", [(None, False), (2, True)])
async def test_campaign_ranking_version_is_snapshotted(
    initialised_db, tmp_path, monkeypatch, ranking_version, expected
):
    from types import SimpleNamespace

    from autoclip.pipeline import runner as module

    runner = make_runner(tmp_path)
    runner.job.campaign = {"name": "Campaign", "category": "gaming"}
    if ranking_version is not None:
        runner.job.campaign["ranking_version"] = ranking_version
    seen = []

    async def detect(transcript, provider, config, **kwargs):
        seen.append(config.campaign_duration_ranking)
        return []

    async def release():
        pass

    monkeypatch.setattr(
        module, "build_provider", lambda *a: SimpleNamespace(name="local", release=release)
    )
    monkeypatch.setattr(module.highlights, "detect", detect)
    await runner._stage_highlights(Transcript(), [])
    await runner._stage_highlights(Transcript(), [])
    assert seen == [expected]
