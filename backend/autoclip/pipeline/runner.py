"""Pipeline orchestration.

Runs a job stage by stage, writing each stage's artifacts into
``work/{job_id}/``. Because every stage's output is a file on disk, a retry
skips everything already done and resumes at the stage that failed — which
matters when stage two took eleven minutes and stage four hit a rate limit.

Progress is reported through a callback rather than written directly, so the
same runner serves the CLI (a progress bar) and the web API (an SSE stream).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
import wave
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from .. import paths
from ..config import ProviderSettings, Settings
from ..config import load as load_settings
from ..db import store
from ..db.models import Clip, Export, Job, Source, new_id, utcnow
from ..db.models import Transcript as TranscriptRow
from ..providers import build_provider, detection_config
from ..providers.base import load_prompt
from . import Stage, cache, captions, export, ffmpeg, highlights, prepare, transcribe
from .prepare import Silence
from .reframe import ReframeConfig, build_crop_path
from .reframe.croppath import CropPath
from .resources import PipelineCancelled, async_resources
from .transcript import Transcript, Word

log = logging.getLogger(__name__)

#: Weight of each stage in the overall progress bar. Rough proportions of wall
#: time on a mid-range machine — transcription and export dominate.
STAGE_WEIGHTS: dict[Stage, float] = {
    Stage.PREPARE: 0.05,
    Stage.TRANSCRIBE: 0.35,
    Stage.HIGHLIGHTS: 0.15,
    Stage.REFRAME: 0.20,
    Stage.CAPTIONS: 0.02,
    Stage.EXPORT: 0.23,
}


JobCancelled = PipelineCancelled


class PipelineError(RuntimeError):
    """A stage failed in a way the user should see."""

    def __init__(self, message: str, *, stage: Stage) -> None:
        super().__init__(message)
        self.stage = stage


@dataclass
class ProgressEvent:
    stage: Stage
    #: Progress within the stage, 0..1.
    stage_progress: float
    #: Progress across the whole job, 0..1.
    overall: float
    message: str = ""


ProgressHandler = Callable[[ProgressEvent], None]


class JobWorkspace:
    """Paths for one job's intermediate artifacts."""

    def __init__(self, job_id: str) -> None:
        self.root = paths.job_work_dir(job_id)
        self.root.mkdir(parents=True, exist_ok=True)

    @property
    def audio(self) -> Path:
        return self.root / "audio.wav"

    @property
    def transcript(self) -> Path:
        return self.root / "transcript.json"

    @property
    def silences(self) -> Path:
        return self.root / "silences.json"

    @property
    def thumbnails(self) -> Path:
        return self.root / "thumbnails"

    def crop_path(self, clip_id: str) -> Path:
        return self.root / "crops" / f"{clip_id}.json"

    @property
    def captions_dir(self) -> Path:
        return self.root / "captions"


class PipelineRunner:
    """Executes one job."""

    def __init__(
        self,
        job: Job,
        source: Source,
        *,
        settings: Settings | None = None,
        on_progress: ProgressHandler | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> None:
        self.job = job
        self.source = source
        # Explicit settings serve CLI/tests; persisted snapshots make queued
        # jobs and retries independent of subsequent global settings edits.
        self.settings = settings or (
            Settings.model_validate(job.settings) if job.settings else load_settings()
        )
        self.on_progress = on_progress
        self._is_cancelled = is_cancelled or (lambda: False)
        self.workspace = JobWorkspace(job.id)
        self._completed_weight = 0.0
        self._source_digest: str | None = None
        self._stage_timings: dict[str, float] = {}

    def _source_key(self) -> str:
        if self._source_digest is None:
            self._source_digest = cache.source_key(self.source)
        return self._source_digest

    # -- progress ----------------------------------------------------------

    def _check_cancelled(self) -> None:
        if self._is_cancelled():
            raise JobCancelled("Job cancelled.")

    def _emit(
        self,
        stage: Stage,
        stage_progress: float,
        message: str = "",
        *,
        overall: float | None = None,
    ) -> None:
        if overall is None:
            overall = self._completed_weight + STAGE_WEIGHTS[stage] * stage_progress
        overall = min(1.0, overall)
        store.update_job(self.job.id, current_stage=stage.value, progress=round(overall, 4))
        if self.on_progress:
            self.on_progress(
                ProgressEvent(
                    stage=stage,
                    stage_progress=stage_progress,
                    overall=overall,
                    message=message or stage.label,
                )
            )

    def _finish_stage(self, stage: Stage) -> None:
        """Mark a stage complete.

        ``overall`` is passed explicitly rather than derived. Deriving it after
        incrementing the accumulated weight counts the stage twice, so the bar
        jumped past the true total and then snapped backwards when the next
        stage reported 0 — visibly, at every stage boundary.
        """
        self._completed_weight += STAGE_WEIGHTS[stage]
        self._emit(stage, 1.0, overall=self._completed_weight)

    def _stage_progress(self, stage: Stage) -> Callable[[float], None]:
        def report(fraction: float) -> None:
            self._check_cancelled()
            self._emit(stage, max(0.0, min(1.0, fraction)))

        return report

    @contextlib.contextmanager
    def _timed_stage(self, stage: Stage):
        """Persist wall time even when a stage fails or is cancelled."""
        started = time.perf_counter()
        try:
            yield
        finally:
            elapsed = round(time.perf_counter() - started, 3)
            self._stage_timings[stage.value] = elapsed
            store.update_job(self.job.id, stage_timings=dict(self._stage_timings))
            log.info("Job %s stage %s took %.3f seconds.", self.job.id, stage.value, elapsed)

    # -- entry point -------------------------------------------------------

    async def run(self) -> list[Clip]:
        """Run the full pipeline and return the exported clips."""
        try:
            async with async_resources(self._is_cancelled):
                return await self._run_stages()
        except JobCancelled:
            store.update_job(self.job.id, status="cancelled", finished_at=utcnow(), error=None)
            raise

    async def _run_stages(self) -> list[Clip]:
        store.update_job(
            self.job.id,
            status="running",
            started_at=utcnow(),
            finished_at=None,
            error=None,
            stage_timings={},
        )
        self._stage_timings = {}

        try:
            with self._timed_stage(Stage.PREPARE):
                audio = self._stage_prepare()
            with self._timed_stage(Stage.TRANSCRIBE):
                transcript = self._stage_transcribe(audio)
            with self._timed_stage(Stage.HIGHLIGHTS):
                silences = self._load_or_detect_silences(audio)
                clips = await self._stage_highlights(transcript, silences)
            with self._timed_stage(Stage.REFRAME):
                crop_paths = self._stage_reframe(clips, transcript)
            with self._timed_stage(Stage.CAPTIONS):
                self._stage_captions(clips, transcript)
            with self._timed_stage(Stage.EXPORT):
                self._stage_export(clips, transcript, crop_paths)
            self._check_cancelled()
        except JobCancelled:
            store.update_job(self.job.id, status="cancelled", finished_at=utcnow(), progress=0.0)
            raise
        except Exception as exc:
            log.exception("Job %s failed.", self.job.id)
            store.update_job(self.job.id, status="failed", error=str(exc), finished_at=utcnow())
            raise

        store.update_job(self.job.id, status="done", progress=1.0, finished_at=utcnow())
        return clips

    # -- stages ------------------------------------------------------------

    def _stage_prepare(self) -> Path:
        stage = Stage.PREPARE
        self._check_cancelled()
        source_path = Path(self.source.path)

        audio_key = cache.fingerprint(["audio-v1", self._source_key(), prepare.AUDIO_SAMPLE_RATE])
        audio_valid = False
        if cache.matches(self.workspace.audio, audio_key):
            try:
                with wave.open(str(self.workspace.audio)) as audio_file:
                    duration = audio_file.getnframes() / audio_file.getframerate()
                    audio_valid = duration > 0 and abs(duration - self.source.duration_s) < 1.0
                    # WAV headers can advertise all frames even when a crash
                    # truncated their payload. Verify the last frame exists.
                    if audio_valid:
                        audio_file.setpos(audio_file.getnframes() - 1)
                        audio_valid = len(audio_file.readframes(1)) == (
                            audio_file.getnchannels() * audio_file.getsampwidth()
                        )
            except (OSError, EOFError, wave.Error):
                pass
        if audio_valid:
            log.info("Reusing existing audio for job %s.", self.job.id)
        else:
            self._emit(stage, 0.0, "Extracting audio")
            prepare.extract_audio(
                source_path,
                self.workspace.audio,
                duration_s=self.source.duration_s,
                on_progress=self._stage_progress(stage),
                cancelled=self._is_cancelled,
            )
            cache.record(self.workspace.audio, audio_key)

        thumbnail_manifest = self.workspace.root / "thumbnails.json"
        thumbnail_key = cache.fingerprint(
            [
                "thumbnails-v1",
                self._source_key(),
                prepare.THUMBNAIL_INTERVAL_S,
                prepare.THUMBNAIL_WIDTH,
            ]
        )
        thumbnails_valid = cache.matches(thumbnail_manifest, thumbnail_key)
        if thumbnails_valid:
            try:
                expected = json.loads(thumbnail_manifest.read_text(encoding="utf-8"))
                actual = {
                    file.name: cache.file_digest(file)
                    for file in self.workspace.thumbnails.iterdir()
                    if file.is_file()
                }
                thumbnails_valid = bool(actual) and actual == expected
            except (OSError, ValueError, TypeError):
                thumbnails_valid = False
        if self.source.has_video and not thumbnails_valid:
            # Preserve the old directory until replacement generation succeeds.
            target = self.workspace.root / f"thumbnails-{new_id()}"
            prepare.generate_thumbnails(source_path, target, cancelled=self._is_cancelled)
            if self.workspace.thumbnails.exists():
                self.workspace.thumbnails.rename(self.workspace.root / f"thumbnails-old-{new_id()}")
            target.rename(self.workspace.thumbnails)
            thumbnail_manifest.write_text(
                json.dumps(
                    {
                        file.name: cache.file_digest(file)
                        for file in self.workspace.thumbnails.iterdir()
                        if file.is_file()
                    }
                ),
                encoding="utf-8",
            )
            cache.record(thumbnail_manifest, thumbnail_key)

        self._finish_stage(stage)
        return self.workspace.audio

    def _stage_transcribe(self, audio: Path) -> Transcript:
        stage = Stage.TRANSCRIBE
        self._check_cancelled()

        transcript_key = cache.fingerprint(
            [
                "transcript-v1",
                self._source_key(),
                cache.file_digest(audio),
                self.settings.whisper.model_dump(),
            ]
        )
        if cache.matches(self.workspace.transcript, transcript_key):
            log.info("Reusing existing transcript for job %s.", self.job.id)
            transcript = Transcript.load(self.workspace.transcript)
            self._finish_stage(stage)
            return transcript

        self._emit(stage, 0.0, "Transcribing")
        transcript = transcribe.transcribe(
            audio,
            self.settings.whisper,
            duration_s=self.source.duration_s,
            on_progress=self._stage_progress(stage),
            cancelled=self._is_cancelled,
        )

        if self.settings.whisper.diarization:
            from ..config import HF_TOKEN_KEY, get_secret

            self._emit(stage, 0.95, "Identifying speakers")
            transcribe.diarize(audio, transcript, hf_token=get_secret(HF_TOKEN_KEY, self.settings))

        transcript.save(self.workspace.transcript)
        cache.record(self.workspace.transcript, transcript_key)
        store.upsert_transcript(
            TranscriptRow(
                job_id=self.job.id,
                json_path=str(self.workspace.transcript),
                language=transcript.language,
                model=transcript.model,
                has_diarization=transcript.has_diarization,
                word_count=len(transcript.words),
                source=transcript.source,
            )
        )

        self._finish_stage(stage)
        return transcript

    def _load_or_detect_silences(self, audio: Path) -> list[Silence]:
        silence_key = cache.fingerprint(["silences-v1", cache.file_digest(audio)])
        if cache.matches(self.workspace.silences, silence_key):
            raw = json.loads(self.workspace.silences.read_text(encoding="utf-8"))
            return [Silence(**item) for item in raw]

        self._check_cancelled()
        silences = prepare.detect_silences(audio, cancelled=self._is_cancelled)
        temporary = self.workspace.silences.with_suffix(".json.tmp")
        temporary.write_text(
            json.dumps([{"start": s.start, "end": s.end} for s in silences]),
            encoding="utf-8",
        )
        temporary.replace(self.workspace.silences)
        cache.record(self.workspace.silences, silence_key)
        return silences

    async def _stage_highlights(
        self, transcript: Transcript, silences: list[Silence]
    ) -> list[Clip]:
        stage = Stage.HIGHLIGHTS
        self._check_cancelled()

        provider_name = self.job.provider or self.settings.active_provider
        config = detection_config(self.settings)
        if self.job.campaign:
            from ..campaigns import Campaign, selection_guidance

            profile = Campaign.model_validate(self.job.campaign)
            config.campaign_guidance = self.job.campaign.get("selection_guidance_snapshot") or (
                selection_guidance(profile)
            )
            version = self.job.campaign.get("ranking_version")
            config.schema_output = version == 3
            config.campaign_duration_ranking = version in (2, 3)
            if version == 3:
                config.preferred_min_duration_s = profile.preferred_min_duration_s
                config.preferred_max_duration_s = profile.preferred_max_duration_s
        provider_settings = self.settings.providers.get(provider_name, ProviderSettings())
        config_key = asdict(config)
        if not config.schema_output:
            config_key.pop("schema_output")
        if config.preferred_min_duration_s is None:
            config_key.pop("preferred_min_duration_s")
        if config.preferred_max_duration_s is None:
            config_key.pop("preferred_max_duration_s")
        if not config.campaign_duration_ranking:
            config_key.pop("campaign_duration_ranking")
        if not config.campaign_guidance:
            config_key.pop("campaign_guidance")  # Preserve existing generic-job cache keys.
        highlight_key = cache.fingerprint(
            [
                "highlights-v3",
                asdict(transcript),
                [asdict(silence) for silence in silences],
                config_key,
                provider_name,
                provider_settings.model,
                provider_settings.base_url,
                load_prompt(config.prompt_version),
            ]
        )
        selection = self.workspace.root / "selection.json"
        existing = store.list_clips(self.job.id)
        if cache.matches(selection, highlight_key) and json.loads(
            selection.read_text(encoding="utf-8")
        ) == [clip.id for clip in existing]:
            log.info("Reusing %d existing clips for job %s.", len(existing), self.job.id)
            self._finish_stage(stage)
            return existing
        if existing:
            raise PipelineError(
                "Cached clip inputs changed or lack provenance. Create a new job to regenerate "
                "clips; existing edits and exports have been preserved.",
                stage=stage,
            )

        provider = build_provider(provider_name, self.settings)

        warnings = transcript.quality_warnings()
        message = f"Finding highlights with {provider.name}"
        if warnings:
            message += ". Transcript needs review: " + warnings[0]
        self._emit(stage, 0.0, message)
        try:
            task = asyncio.create_task(
                highlights.detect(
                    transcript,
                    provider,
                    config,
                    job_id=self.job.id,
                    silences=silences,
                    diagnostics_path=self.workspace.root / "highlights_diagnostics.json",
                    on_progress=self._stage_progress(stage),
                )
            )
            try:
                while not task.done():
                    self._check_cancelled()
                    await asyncio.wait({task}, timeout=0.2)
                self._check_cancelled()
                clips = await task
            finally:
                if not task.done():
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await task
        finally:
            await provider.release()

        diagnostics_file = self.workspace.root / "highlights_diagnostics.json"
        if diagnostics_file.exists():
            diagnostics = json.loads(diagnostics_file.read_text(encoding="utf-8"))
            failed = sum(item.get("status") == "failed" for item in diagnostics.get("windows", []))
            warnings = []
            if failed:
                warnings.append(
                    f"{failed} transcript window(s) failed highlight detection; "
                    "the results may omit relevant moments."
                )
            if not clips:
                warnings.append(
                    "No clips passed highlight detection and editorial checks. "
                    "Review the source and detection settings."
                )
            store.update_job(self.job.id, warnings=warnings)
        if self.job.campaign:
            for clip in clips:
                clip.visual_review_required = True
        store.replace_clips(self.job.id, clips)
        selection.write_text(json.dumps([clip.id for clip in clips]), encoding="utf-8")
        cache.record(selection, highlight_key)
        self._finish_stage(stage)
        return clips

    def _stage_reframe(self, clips: list[Clip], transcript: Transcript) -> dict[str, CropPath]:
        stage = Stage.REFRAME
        self._check_cancelled()
        source_path = Path(self.source.path)

        crop_paths: dict[str, CropPath] = {}

        if not self.source.has_video:
            # Audio-only sources render as captions on a solid background, so
            # there is nothing to reframe.
            self._finish_stage(stage)
            return crop_paths

        for index, clip in enumerate(clips):
            self._check_cancelled()
            cached = self.workspace.crop_path(clip.id)
            edit = store.get_clip_edit(clip.id)
            ratio = edit.ratio if edit else self.settings.export.ratio
            aspect = {"9:16": (9, 16), "1:1": (1, 1), "16:9": (16, 9)}[ratio]
            config = ReframeConfig(aspect_w=aspect[0], aspect_h=aspect[1])
            crop_key = cache.crop_key(
                self._source_key(), transcript, config, clip.start_s, clip.end_s
            )
            try:
                path = CropPath.load(cached) if cache.matches(cached, crop_key) else None
            except (OSError, ValueError, KeyError, TypeError):
                path = None
            if path is None or not path.matches(clip.start_s, clip.end_s, ratio):
                crop_paths[clip.id] = build_crop_path(
                    source_path,
                    start_s=clip.start_s,
                    end_s=clip.end_s,
                    transcript=transcript,
                    config=config,
                    cancelled=self._is_cancelled,
                )
                self._check_cancelled()
                crop_paths[clip.id].source_start_s = clip.start_s
                crop_paths[clip.id].source_end_s = clip.end_s
                crop_paths[clip.id].ratio = ratio
                crop_paths[clip.id].save(cached)
                cache.record(cached, crop_key)
            else:
                crop_paths[clip.id] = path

            self._emit(stage, (index + 1) / len(clips), f"Reframing clip {index + 1}")

        self._finish_stage(stage)
        return crop_paths

    def _stage_captions(self, clips: list[Clip], transcript: Transcript) -> None:
        stage = Stage.CAPTIONS
        self._check_cancelled()
        # Caption files are written during export, where the output dimensions
        # are known. This stage validates the style so a typo fails fast rather
        # than after the reframe work is already done.
        captions.get_style(self.settings.export.caption_style)
        self._finish_stage(stage)

    def _stage_export(
        self,
        clips: list[Clip],
        transcript: Transcript,
        crop_paths: dict[str, CropPath],
    ) -> None:
        stage = Stage.EXPORT
        self._check_cancelled()

        source_path = Path(self.source.path)
        destination_dir = paths.exports_dir() / self.job.id
        destination_dir.mkdir(parents=True, exist_ok=True)

        for index, clip in enumerate(clips):
            self._check_cancelled()
            edit = store.get_clip_edit(clip.id)
            style = captions.get_style(
                edit.caption_style if edit else self.settings.export.caption_style
            )
            ratio = edit.ratio if edit else self.settings.export.ratio
            crop_path = crop_paths.get(clip.id) or self._fallback_crop_path(clip, ratio)
            words = (
                [Word(**word) for word in edit.edited_words]
                if edit is not None and edit.edited_words is not None
                else transcript.slice(clip.start_word, clip.end_word)
            )
            export_id = new_id()
            destination = (
                destination_dir
                / clip.id
                / export_id
                / export.output_filename(clip.title or f"clip-{clip.rank}", ratio)
            )

            request = export.ExportRequest(
                source=source_path,
                destination=destination,
                start_s=clip.start_s,
                end_s=clip.end_s,
                crop_path=crop_path,
                words=words,
                style=style,
                ratio=ratio,
                words_are_edited=bool(edit is not None and edit.edited_words is not None),
                has_video=self.source.has_video,
                layout=(
                    export.SplitLayout.model_validate(edit.layout) if edit and edit.layout else None
                ),
            )
            fingerprint = export.request_fingerprint(request, self.settings.export)
            reusable = next(
                (
                    record
                    for record in store.list_exports(clip.id)
                    if export.is_completed_export(Path(record.path), fingerprint)
                ),
                None,
            )
            if reusable:
                store.update_clip(clip.id, status="exported")
                self._emit(stage, (index + 1) / len(clips), f"Reusing export {index + 1}")
                continue

            def clip_progress(fraction: float, i: int = index) -> None:
                self._emit(stage, (i + fraction) / len(clips), f"Exporting clip {i + 1}")

            export.export_clip(
                request,
                work_dir=self.workspace.captions_dir,
                settings=self.settings.export,
                on_progress=clip_progress,
                cancelled=self._is_cancelled,
            )

            store.create_export(
                Export(
                    id=export_id,
                    clip_id=clip.id,
                    path=str(destination),
                    ratio=ratio,
                    style=style.key,
                    size_bytes=destination.stat().st_size,
                )
            )
            store.update_clip(clip.id, status="exported")

        self._finish_stage(stage)

    def _fallback_crop_path(self, clip: Clip, ratio: str) -> CropPath:
        """Centre crop for sources with no reframe data (audio-only, or a failure)."""
        from .reframe.croppath import centre_crop

        width, height = export.ratio_dimensions(ratio)
        info = ffmpeg.probe(Path(self.source.path))
        return centre_crop(
            info.width or width,
            info.height or height,
            clip.end_s - clip.start_s,
            aspect_w=9 if ratio == "9:16" else (1 if ratio == "1:1" else 16),
            aspect_h=16 if ratio == "9:16" else (1 if ratio == "1:1" else 9),
        )


async def run_job(
    job_id: str,
    *,
    settings: Settings | None = None,
    on_progress: ProgressHandler | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> list[Clip]:
    """Load a job and run it to completion."""
    job = store.get_job(job_id)
    if job is None:
        raise PipelineError(f"Job {job_id} not found.", stage=Stage.PREPARE)

    source = store.get_source(job.source_id)
    if source is None:
        raise PipelineError(f"Source {job.source_id} not found.", stage=Stage.PREPARE)

    runner = PipelineRunner(
        job, source, settings=settings, on_progress=on_progress, is_cancelled=is_cancelled
    )
    # The pipeline is mostly blocking work (ffmpeg, Whisper, MediaPipe) with one
    # async stage. Running it in a worker thread keeps the web server's event
    # loop responsive while a job is going.
    return await asyncio.get_running_loop().run_in_executor(None, _run_sync, runner)


def _run_sync(runner: PipelineRunner) -> list[Clip]:
    return asyncio.run(runner.run())
