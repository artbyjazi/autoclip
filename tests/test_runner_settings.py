"""Queued and retried jobs must retain their submitted configuration."""

from autoclip.config import Settings, save
from autoclip.db.models import Job, Source
from autoclip.pipeline.runner import PipelineRunner


def test_job_snapshot_wins_over_changed_global_settings():
    original = Settings()
    original.whisper.language = "hi"
    original.clips.max_clips = 2
    job = Job(id="snapshot", source_id="source", settings=original.model_dump())
    changed = Settings()
    changed.whisper.language = "en"
    save(changed)
    source = Source(id="source", type="upload", path="unused")
    runner = PipelineRunner(job, source)
    assert runner.settings.whisper.language == "hi"
    assert runner.settings.clips.max_clips == 2


def test_legacy_job_without_snapshot_uses_global_settings():
    settings = Settings()
    settings.whisper.language = "hi"
    save(settings)
    runner = PipelineRunner(
        Job(id="legacy", source_id="source"),
        Source(id="source", type="upload", path="unused"),
    )
    assert runner.settings.whisper.language == "hi"
