"""Queued and retried jobs must retain their submitted configuration."""

import pytest
from autoclip.config import Settings, save
from autoclip.db import store
from autoclip.db.models import Job, Source
from autoclip.pipeline import Stage
from autoclip.pipeline import runner as runner_module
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


def test_stage_wall_time_is_persisted_even_when_the_stage_fails(initialised_db, monkeypatch):
    source = store.create_source(Source(id="source", type="upload", path="unused"))
    job = store.create_job(Job(id="timed", source_id=source.id))
    runner = PipelineRunner(job, source)
    readings = iter((10.0, 12.75))
    monkeypatch.setattr(runner_module.time, "perf_counter", lambda: next(readings))

    with (
        pytest.raises(RuntimeError, match="failed stage"),
        runner._timed_stage(Stage.HIGHLIGHTS),
    ):
        raise RuntimeError("failed stage")

    assert store.get_job(job.id).stage_timings == {"highlights": 2.75}
