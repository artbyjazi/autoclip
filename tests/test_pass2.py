"""Regressions for resource ownership, cancellation and durable export resume."""

from __future__ import annotations

import asyncio
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from autoclip.config import Settings
from autoclip.db import store
from autoclip.db.models import Clip, Job, Source
from autoclip.jobs.queue import JobQueue
from autoclip.pipeline import captions, export, ffmpeg, resources
from autoclip.pipeline.reframe.croppath import centre_crop
from autoclip.pipeline.runner import JobCancelled, PipelineRunner
from autoclip.pipeline.transcript import Transcript


async def test_repeated_request_cancellation_retains_gate_until_thread_finishes():
    entered = threading.Event()
    release = threading.Event()
    finished = threading.Event()

    def render():
        entered.set()
        release.wait(3)
        finished.set()

    @resources.serialized
    async def request():
        await asyncio.to_thread(render)

    task = asyncio.create_task(request())
    assert await asyncio.to_thread(entered.wait, 1)
    try:
        task.cancel()
        await asyncio.sleep(0.01)
        task.cancel()
        await asyncio.sleep(0.01)
        acquired = resources._gate.acquire(blocking=False)
        if acquired:
            resources._gate.release()
        assert not acquired
        assert not task.done()
    finally:
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert finished.is_set()


def test_stalled_ffmpeg_progress_can_be_cancelled():
    # A real idle child process reproduces the blocking stdout-read failure
    # without requiring FFmpeg or encoding a long video.
    with subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        stdout=subprocess.PIPE,
        text=True,
    ) as proc:
        try:
            with pytest.raises(JobCancelled):
                ffmpeg._pump_progress(proc, 30, lambda value: None, lambda: True)
            assert proc.poll() is not None
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait()


async def test_cancelled_provider_request_releases_model(initialised_db, monkeypatch):
    from types import SimpleNamespace

    from autoclip.pipeline import runner as module

    source = store.create_source(Source(id="source", type="upload", path="unused"))
    job = store.create_job(Job(id="job", source_id=source.id))
    cancelled = False
    released = False
    interrupted = False

    async def release():
        nonlocal released
        released = True

    async def detect(*args, **kwargs):
        nonlocal cancelled, interrupted
        cancelled = True
        try:
            await asyncio.Event().wait()
        finally:
            interrupted = True

    monkeypatch.setattr(
        module,
        "build_provider",
        lambda *args: SimpleNamespace(
            name="ollama",
            release=release,
        ),
    )
    monkeypatch.setattr(module.highlights, "detect", detect)
    runner = PipelineRunner(job, source, is_cancelled=lambda: cancelled)
    with pytest.raises(JobCancelled):
        await asyncio.wait_for(runner._stage_highlights(Transcript(), []), timeout=2)
    assert released and interrupted


async def test_manual_render_waits_for_pipeline_resources():
    entered = threading.Event()

    def render():
        with resources.resources():
            entered.set()

    async with resources.async_resources():
        # Start from a fresh context: an independent HTTP request does not
        # inherit the running pipeline's resource ownership.
        import contextvars

        task = contextvars.Context().run(asyncio.create_task, asyncio.to_thread(render))
        await asyncio.sleep(0.05)
        assert not entered.is_set()
    await asyncio.wait_for(task, timeout=2)
    assert entered.is_set()


async def test_waiting_job_cancels_without_acquiring_resources():
    import contextvars

    async def waiting():
        async with resources.async_resources(lambda: True):
            pytest.fail("Cancelled job acquired the gate")

    async with resources.async_resources():
        task = contextvars.Context().run(asyncio.create_task, waiting())
        with pytest.raises(JobCancelled):
            await task


async def test_shutdown_joins_pipeline_thread(initialised_db, monkeypatch):
    source = store.create_source(Source(id="source", type="upload", path="unused"))
    job = store.create_job(Job(id="job", source_id=source.id))
    started = threading.Event()
    finished = threading.Event()

    async def run(runner):
        started.set()
        try:
            while not runner._is_cancelled():
                await asyncio.sleep(0.01)
            raise JobCancelled("stopped")
        finally:
            finished.set()

    monkeypatch.setattr(PipelineRunner, "run", run)
    queue = JobQueue()
    await queue.start()
    assert await asyncio.to_thread(started.wait, 2)
    await asyncio.wait_for(queue.stop(), timeout=2)
    assert finished.is_set()
    assert store.get_job(job.id).status == "queued"
    assert queue.status().running_job_id is None
    assert job.id not in queue._cancel_requested


def test_failed_render_does_not_publish_partial_output(tmp_path, monkeypatch):
    destination = tmp_path / "clip.mp4"
    destination.write_bytes(b"previous-complete-render")

    def fail(args, **kwargs):
        Path(args[-1]).write_bytes(b"partial")
        raise ffmpeg.FFmpegError("interrupted", command=[])

    monkeypatch.setattr(ffmpeg, "run", fail)
    request = export.ExportRequest(
        source=tmp_path / "source.mp4",
        destination=destination,
        start_s=0,
        end_s=20,
        crop_path=centre_crop(1920, 1080, 20),
        words=[],
        style=captions.get_style("bold_pop"),
    )
    settings = Settings().export
    settings.prefer_hardware_encoder = False
    with pytest.raises(export.ExportError):
        export.export_clip(request, work_dir=tmp_path / "work", settings=settings)
    assert destination.read_bytes() == b"previous-complete-render"
    assert not destination.with_suffix(".complete.json").exists()


def test_retry_reuses_completed_exports_and_preserves_duplicate_titles(
    initialised_db, tmp_path, monkeypatch
):
    source_path = tmp_path / "source.mp4"
    source_path.write_bytes(b"source")
    source = store.create_source(Source(id="source", type="upload", path=str(source_path)))
    job = store.create_job(Job(id="job", source_id=source.id))
    clips = [
        Clip(id=f"clip{i}", job_id=job.id, title="Same title", start_s=i * 20, end_s=(i + 1) * 20)
        for i in range(2)
    ]
    store.replace_clips(job.id, clips)
    calls = []

    def render(args, **kwargs):
        calls.append(args[-1])
        Path(args[-1]).write_bytes(b"complete video")

    monkeypatch.setattr(ffmpeg, "run", render)
    settings = Settings()
    settings.export.prefer_hardware_encoder = False
    runner = PipelineRunner(job, source, settings=settings)
    paths = {clip.id: centre_crop(1920, 1080, 20) for clip in clips}
    runner._stage_export(clips, Transcript(), paths)
    first_paths = [store.list_exports(clip.id)[0].path for clip in clips]
    assert len(set(first_paths)) == 2
    runner._stage_export(clips, Transcript(), paths)
    assert len(calls) == 2
    assert all(len(store.list_exports(clip.id)) == 1 for clip in clips)
    # A trim changes the fingerprint and creates a fresh immutable export.
    clips[0].start_s += 1
    runner._stage_export(clips[:1], Transcript(), paths)
    assert len(calls) == 3
    assert all(Path(path).read_bytes() == b"complete video" for path in first_paths)
