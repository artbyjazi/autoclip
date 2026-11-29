"""Clip review, editing, preview media, and export."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import asdict
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from .. import paths
from ..config import load as load_settings
from ..db import store
from ..db.models import Export, new_id
from ..pipeline import cache
from ..pipeline import captions as captions_module
from ..pipeline import export as export_module
from ..pipeline.layout import SplitLayout
from ..pipeline.reframe import ReframeConfig, build_crop_path
from ..pipeline.reframe.croppath import CropPath, centre_crop
from ..pipeline.resources import clip_serialized, serialized
from ..pipeline.runner import JobWorkspace
from ..pipeline.transcript import Transcript, Word
from .schemas import (
    CaptionPatchIn,
    CaptionStyleOut,
    ClipOut,
    ClipPatchIn,
    ExportOut,
    ExportRequestIn,
    LayoutPatchIn,
    WordOut,
)

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["clips"])


def _clip_out(clip) -> ClipOut:
    edit = store.get_clip_edit(clip.id)
    exports = store.list_exports(clip.id)
    result = ClipOut.of(clip, edit=edit, exports=exports)
    if edit is None:
        job = store.get_job(clip.job_id)
        defaults = job.settings.get("export", {}) if job else {}
        result.ratio = defaults.get("ratio", "9:16")
        result.caption_style = defaults.get("caption_style", "bold_pop")
    return result


async def list_clips_for_job(job_id: str) -> list[ClipOut]:
    job = await asyncio.to_thread(store.get_job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    clips = await asyncio.to_thread(store.list_clips, job_id)
    return [await asyncio.to_thread(_clip_out, clip) for clip in clips]


@router.get("/clips/{clip_id}", response_model=ClipOut)
async def get_clip(clip_id: str) -> ClipOut:
    clip = await asyncio.to_thread(store.get_clip, clip_id)
    if clip is None:
        raise HTTPException(status_code=404, detail="Clip not found.")
    return await asyncio.to_thread(_clip_out, clip)


@router.get("/clips/{clip_id}/words", response_model=list[WordOut])
async def clip_words(clip_id: str) -> list[WordOut]:
    """Words for a clip — the caption editor's source of truth.

    Returns the user's edited words when they exist, falling back to the
    transcript's originals.
    """
    clip = await asyncio.to_thread(store.get_clip, clip_id)
    if clip is None:
        raise HTTPException(status_code=404, detail="Clip not found.")

    edit = await asyncio.to_thread(store.get_clip_edit, clip_id)
    if edit is not None and edit.edited_words is not None:
        return [WordOut(**word) for word in edit.edited_words]

    transcript = await asyncio.to_thread(_load_transcript, clip.job_id)
    words = transcript.slice(clip.start_word, clip.end_word)
    return [WordOut(text=w.text, start=w.start, end=w.end, speaker=w.speaker) for w in words]


@router.get("/clips/{clip_id}/caption-plan")
@clip_serialized
async def caption_plan(clip_id: str) -> dict:
    clip = await asyncio.to_thread(store.get_clip, clip_id)
    if clip is None:
        raise HTTPException(status_code=404, detail="Clip not found.")
    metadata = await asyncio.to_thread(_clip_out, clip)
    style = captions_module.get_style(metadata.caption_style)
    words = [Word(**word.model_dump()) for word in await clip_words(clip_id)]
    edit = await asyncio.to_thread(store.get_clip_edit, clip_id)
    width, height = export_module.ratio_dimensions(metadata.ratio)
    groups = captions_module.display_groups(
        words,
        style,
        width=width,
        height=height,
        cleanup=not (edit is not None and edit.edited_words is not None),
    )
    return {"groups": [[asdict(word) for word in group.words] for group in groups]}


@router.get("/clips/{clip_id}/crop-path")
async def clip_crop_path(clip_id: str) -> dict:
    """The computed crop path for a clip, so the preview can match the export.

    Without this the review player can only centre-crop, which on a tracked shot
    shows different framing from the file that gets rendered — sometimes with
    the speaker half out of frame. Reviewing framing against the wrong framing
    is worse than not previewing it at all.
    """
    clip = await asyncio.to_thread(store.get_clip, clip_id)
    if clip is None:
        raise HTTPException(status_code=404, detail="Clip not found.")

    cached = JobWorkspace(clip.job_id).crop_path(clip.id)
    if not cached.exists():
        # Audio-only sources and pre-reframe jobs legitimately have none; the
        # client falls back to a centre crop.
        raise HTTPException(status_code=404, detail="No crop path for this clip yet.")

    job = await asyncio.to_thread(store.get_job, clip.job_id)
    source = await asyncio.to_thread(store.get_source, job.source_id)
    edit = await asyncio.to_thread(store.get_clip_edit, clip_id)
    ratio = edit.ratio if edit else job.settings.get("export", {}).get("ratio", "9:16")
    key = await asyncio.to_thread(_crop_key, JobWorkspace(clip.job_id), clip, source, ratio)
    try:
        path = await asyncio.to_thread(CropPath.load, cached)
        if path.matches(clip.start_s, clip.end_s, ratio) and await asyncio.to_thread(
            cache.matches, cached, key
        ):
            return path.to_dict()
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return await _refresh_crop_path(clip_id)


@clip_serialized
@serialized
async def _refresh_crop_path(clip_id: str) -> dict:
    clip = await asyncio.to_thread(store.get_clip, clip_id)
    job = await asyncio.to_thread(store.get_job, clip.job_id)
    source = await asyncio.to_thread(store.get_source, job.source_id)
    edit = await asyncio.to_thread(store.get_clip_edit, clip_id)
    ratio = edit.ratio if edit else job.settings.get("export", {}).get("ratio", "9:16")
    return (
        await asyncio.to_thread(_crop_path_for, JobWorkspace(clip.job_id), clip, source, ratio)
    ).to_dict()


@router.patch("/clips/{clip_id}", response_model=ClipOut)
@clip_serialized
async def patch_clip(clip_id: str, payload: ClipPatchIn) -> ClipOut:
    """Trim, retitle, or keep/discard a clip.

    A trim re-derives the word range from the new times, so captions stay in
    step with the boundaries without the client having to compute indices.
    """
    clip = await asyncio.to_thread(store.get_clip, clip_id)
    if clip is None:
        raise HTTPException(status_code=404, detail="Clip not found.")
    await _ensure_editable(clip)

    start_s = payload.start_s if payload.start_s is not None else clip.start_s
    end_s = payload.end_s if payload.end_s is not None else clip.end_s
    if end_s <= start_s:
        raise HTTPException(status_code=400, detail="End must come after start.")

    trimmed = payload.start_s is not None or payload.end_s is not None
    start_word = end_word = None
    edited_words = store.UNSET

    if trimmed:
        job = await asyncio.to_thread(store.get_job, clip.job_id)
        source = await asyncio.to_thread(store.get_source, job.source_id)
        if source is None or end_s > source.duration_s:
            raise HTTPException(status_code=400, detail="Trim exceeds the source duration.")
        transcript = await asyncio.to_thread(_load_transcript, clip.job_id)
        first, last = transcript.indices_in_range(start_s, end_s)
        if first == last:
            raise HTTPException(status_code=400, detail="Trim contains no transcript words.")
        start_word, end_word = first, max(first, last - 1)
        edit = await asyncio.to_thread(store.get_clip_edit, clip_id)
        if edit is not None and edit.edited_words is not None:
            # Preserve edits/removals inside the old range; add source words
            # only when the trim expands beyond that range.
            edited_words = [
                word
                for word in edit.edited_words
                if word["end"] > start_s and word["start"] < end_s
            ]
            edited_words.extend(
                {"text": word.text, "start": word.start, "end": word.end, "speaker": word.speaker}
                for index, word in enumerate(transcript.words[first:last], start=first)
                if index < clip.start_word or index > clip.end_word
            )
            edited_words.sort(key=lambda word: word["start"])

    await asyncio.to_thread(
        store.update_clip,
        clip_id,
        start_s=start_s if trimmed else None,
        end_s=end_s if trimmed else None,
        start_word=start_word,
        end_word=end_word,
        title=payload.title,
        status=payload.status or ("candidate" if trimmed and clip.status == "exported" else None),
        user_trimmed=True if trimmed else None,
        edited_words=edited_words,
        visual_review_status="pending" if trimmed else payload.visual_review_status,
    )

    updated = await asyncio.to_thread(store.get_clip, clip_id)
    return await asyncio.to_thread(_clip_out, updated)


@router.patch("/clips/{clip_id}/captions", response_model=ClipOut)
@clip_serialized
async def patch_captions(clip_id: str, payload: CaptionPatchIn) -> ClipOut:
    """Store word-level caption edits and style choices for a clip."""
    clip = await asyncio.to_thread(store.get_clip, clip_id)
    if clip is None:
        raise HTTPException(status_code=404, detail="Clip not found.")
    await _ensure_editable(clip)

    if payload.caption_style is not None:
        try:
            captions_module.get_style(payload.caption_style)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    existing = await asyncio.to_thread(store.get_clip_edit, clip_id)
    if existing and existing.layout and payload.ratio and payload.ratio != "9:16":
        raise HTTPException(status_code=400, detail="Disable split layout before changing ratio.")
    defaults = await asyncio.to_thread(_clip_out, clip)
    from ..db.models import ClipEdit

    edit = ClipEdit(
        clip_id=clip_id,
        edited_words=(
            [w.model_dump() for w in payload.words]
            if payload.words is not None
            else (existing.edited_words if existing else None)
        ),
        caption_style=payload.caption_style or defaults.caption_style,
        ratio=payload.ratio or defaults.ratio,
        layout=existing.layout if existing else None,
    )
    await asyncio.to_thread(store.upsert_clip_edit, edit)
    if clip.visual_review_required:
        await asyncio.to_thread(store.update_clip, clip_id, visual_review_status="pending")
        clip.visual_review_status = "pending"
    if clip.status == "exported":
        await asyncio.to_thread(store.update_clip, clip_id, status="candidate")
        clip.status = "candidate"

    return await asyncio.to_thread(_clip_out, clip)


@router.put("/clips/{clip_id}/layout", response_model=ClipOut)
@clip_serialized
async def put_layout(clip_id: str, payload: LayoutPatchIn) -> ClipOut:
    from ..db.models import ClipEdit

    clip = await asyncio.to_thread(store.get_clip, clip_id)
    if clip is None:
        raise HTTPException(status_code=404, detail="Clip not found.")
    await _ensure_editable(clip)
    job = await asyncio.to_thread(store.get_job, clip.job_id)
    source = await asyncio.to_thread(store.get_source, job.source_id)
    if payload.layout is not None and (source is None or not source.has_video):
        raise HTTPException(status_code=400, detail="Split layout requires a video source.")
    existing = await asyncio.to_thread(store.get_clip_edit, clip_id)
    defaults = await asyncio.to_thread(_clip_out, clip)
    edit = ClipEdit(
        clip_id=clip_id,
        edited_words=existing.edited_words if existing else None,
        caption_style=defaults.caption_style,
        ratio="9:16" if payload.layout else defaults.ratio,
        layout=payload.layout.model_dump() if payload.layout else None,
    )
    await asyncio.to_thread(store.upsert_clip_edit, edit)
    if clip.visual_review_required:
        await asyncio.to_thread(store.update_clip, clip_id, visual_review_status="pending")
        clip.visual_review_status = "pending"
    if clip.status == "exported":
        await asyncio.to_thread(store.update_clip, clip_id, status="candidate")
        clip.status = "candidate"
    return await asyncio.to_thread(_clip_out, clip)


@router.post("/clips/{clip_id}/export", response_model=ExportOut, status_code=201)
@clip_serialized
@serialized
async def export_clip(clip_id: str, payload: ExportRequestIn) -> ExportOut:
    """Render one clip and return its download link."""
    clip = await asyncio.to_thread(store.get_clip, clip_id)
    if clip is None:
        raise HTTPException(status_code=404, detail="Clip not found.")

    job = await asyncio.to_thread(store.get_job, clip.job_id)
    source = await asyncio.to_thread(store.get_source, job.source_id) if job else None
    if job is None or source is None:
        raise HTTPException(status_code=404, detail="The clip's source is missing.")

    try:
        style = captions_module.get_style(payload.style)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    words = [
        Word(text=w.text, start=w.start, end=w.end, speaker=w.speaker)
        for w in await clip_words(clip_id)
    ]

    settings = load_settings()
    settings.export.write_srt = payload.write_srt
    edit = await asyncio.to_thread(store.get_clip_edit, clip_id)
    if edit and edit.layout and payload.ratio != "9:16":
        raise HTTPException(status_code=400, detail="Split layout requires 9:16 output.")

    workspace = JobWorkspace(clip.job_id)
    if edit and edit.layout:
        # Split rendering uses the two saved source regions, not a face-tracking path.
        crop_path = centre_crop(source.width or 1920, source.height or 1080, clip.duration_s)
    else:
        crop_path = await asyncio.to_thread(_crop_path_for, workspace, clip, source, payload.ratio)

    export_id = new_id()
    destination = (
        paths.exports_dir()
        / clip.job_id
        / clip.id
        / export_id
        / export_module.output_filename(clip.title or f"clip-{clip.rank}", payload.ratio)
    )

    request = export_module.ExportRequest(
        source=Path(source.path),
        destination=destination,
        start_s=clip.start_s,
        end_s=clip.end_s,
        crop_path=crop_path,
        words=words,
        style=style,
        ratio=payload.ratio,
        words_are_edited=bool(edit is not None and edit.edited_words is not None),
        has_video=source.has_video,
        layout=SplitLayout.model_validate(edit.layout) if edit and edit.layout else None,
    )

    try:
        await asyncio.to_thread(
            export_module.export_clip,
            request,
            work_dir=workspace.captions_dir,
            settings=settings.export,
        )
    except export_module.ExportError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    record = Export(
        id=export_id,
        clip_id=clip_id,
        path=str(destination),
        ratio=payload.ratio,
        style=style.key,
        size_bytes=destination.stat().st_size,
    )
    await asyncio.to_thread(store.create_export, record)
    await asyncio.to_thread(store.update_clip, clip_id, status="exported")

    return ExportOut.of(record)


@router.get("/exports/{export_id}/download")
async def download_export(export_id: str) -> FileResponse:
    record = await asyncio.to_thread(store.get_export, export_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Export not found.")

    path = Path(record.path)
    if not path.exists():
        raise HTTPException(status_code=410, detail="The exported file has been moved or deleted.")

    return FileResponse(path, media_type="video/mp4", filename=path.name)


@router.get("/jobs/{job_id}/media")
async def job_media(job_id: str) -> FileResponse:
    """Serve the source video, so the review player can scrub the original.

    Range requests are handled by FileResponse, which is what makes seeking in
    the preview player usable on a long source.
    """
    job = await asyncio.to_thread(store.get_job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")

    source = await asyncio.to_thread(store.get_source, job.source_id)
    if source is None or not Path(source.path).exists():
        raise HTTPException(status_code=404, detail="Source media not found.")

    return FileResponse(Path(source.path))


@router.get("/caption-styles", response_model=list[CaptionStyleOut])
async def caption_styles() -> list[CaptionStyleOut]:
    """Style presets, with enough detail for the UI to approximate them in CSS."""
    return [
        CaptionStyleOut(
            key=style.key,
            label=style.label,
            description=style.description,
            preview={
                "font": style.font,
                "primary": style.primary,
                "accent": style.accent,
                "outline": style.outline,
                "outlineWidth": style.outline_width,
                "allCaps": style.all_caps,
                "sizeRatio": style.size_ratio,
                "marginRatio": style.margin_v_ratio,
                "boxed": style.boxed,
                "animation": style.animation,
                "maxWords": style.max_words,
            },
        )
        for style in captions_module.PRESETS.values()
    ]


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def _load_transcript(job_id: str) -> Transcript:
    workspace = JobWorkspace(job_id)
    if not workspace.transcript.exists():
        raise HTTPException(status_code=404, detail="This job has no transcript yet.")
    return Transcript.load(workspace.transcript)


async def _ensure_editable(clip) -> None:
    job = await asyncio.to_thread(store.get_job, clip.job_id)
    if job and job.status in ("running", "queued"):
        raise HTTPException(
            status_code=409, detail="Wait for this clip's job to finish before editing."
        )


def _crop_key(workspace: JobWorkspace, clip, source, ratio: str) -> str:
    if source is None or not Path(source.path).is_file():
        raise HTTPException(status_code=404, detail="Source media not found.")
    aspect = {"9:16": (9, 16), "1:1": (1, 1), "16:9": (16, 9)}[ratio]
    transcript = Transcript.load(workspace.transcript) if workspace.transcript.exists() else None
    return cache.crop_key(
        cache.source_key(source),
        transcript,
        ReframeConfig(aspect_w=aspect[0], aspect_h=aspect[1]),
        clip.start_s,
        clip.end_s,
    )


def _crop_path_for(workspace: JobWorkspace, clip, source, ratio: str) -> CropPath:
    """Reuse the job's cached crop path, falling back to a centre crop.

    A re-export at a different ratio can't reuse a path computed for the
    original one, so the geometry is recomputed rather than stretched.
    """
    cached = workspace.crop_path(clip.id)
    key = _crop_key(workspace, clip, source, ratio)
    if cached.exists():
        try:
            path = CropPath.load(cached)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            path = None
        if path and path.matches(clip.start_s, clip.end_s, ratio) and cache.matches(cached, key):
            return path
        # Legacy paths and mismatched content are recomputed.

    aspect = {"9:16": (9, 16), "1:1": (1, 1), "16:9": (16, 9)}[ratio]
    if source.has_video and workspace.transcript.exists():
        path = build_crop_path(
            Path(source.path),
            start_s=clip.start_s,
            end_s=clip.end_s,
            transcript=Transcript.load(workspace.transcript),
            config=ReframeConfig(aspect_w=aspect[0], aspect_h=aspect[1]),
        )
    else:
        width, height = export_module.ratio_dimensions(ratio)
        path = centre_crop(
            source.width or width,
            source.height or height,
            clip.end_s - clip.start_s,
            aspect_w=aspect[0],
            aspect_h=aspect[1],
        )
    path.source_start_s = clip.start_s
    path.source_end_s = clip.end_s
    path.ratio = ratio
    path.save(cached)
    cache.record(cached, key)
    return path
