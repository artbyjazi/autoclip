"""Export stage — crop path plus captions plus audio normalisation to an MP4.

The whole render is a single ffmpeg pass. Per-shot crop segments are trimmed out
of the source, cropped independently, scaled to a common output size, and
concatenated in the filtergraph — which is what allows a wide two-shot and a
tight single to sit in one clip without a mid-stream frame-size change.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from ..config import ExportSettings
from ..system import report
from . import captions as captions_module
from . import ffmpeg
from .cache import file_digest as _source_digest
from .captions import CaptionStyle
from .layout import SplitLayout
from .reframe.croppath import CropPath, segment_crop_filter
from .resources import resources
from .transcript import Word

log = logging.getLogger(__name__)

#: Output dimensions per aspect ratio. 1080-wide is the platform sweet spot:
#: high enough to avoid re-encode mush, low enough to upload quickly.
RATIOS: dict[str, tuple[int, int]] = {
    "9:16": (1080, 1920),
    "1:1": (1080, 1080),
    "16:9": (1920, 1080),
}

#: Loudness targets. -14 LUFS integrated with -1.5 dBTP is what every major
#: platform normalises toward, so hitting it ourselves avoids their processing.
LOUDNESS_TRUE_PEAK = -1.5
LOUDNESS_RANGE = 11.0

AUDIO_BITRATE = "192k"
AUDIO_SAMPLE_RATE = 48_000


class ExportError(RuntimeError):
    """Rendering a clip failed."""


@dataclass
class ExportRequest:
    source: Path
    destination: Path
    start_s: float
    end_s: float
    crop_path: CropPath
    words: list[Word]
    style: CaptionStyle
    ratio: str = "9:16"
    burn_captions: bool = True
    words_are_edited: bool = False
    has_video: bool = True
    layout: SplitLayout | None = None

    @property
    def duration_s(self) -> float:
        return self.end_s - self.start_s


def ratio_dimensions(ratio: str) -> tuple[int, int]:
    if ratio not in RATIOS:
        raise ExportError(f"Unknown ratio {ratio!r}. Available: {', '.join(RATIOS)}")
    return RATIOS[ratio]


def slugify_title(title: str, *, max_length: int = 50) -> str:
    """Filename-safe slug for a clip title."""
    slug = re.sub(r"[^\w\s-]", "", title, flags=re.UNICODE).strip().lower()
    slug = re.sub(r"[\s_-]+", "-", slug).strip("-")
    return slug[:max_length] or "clip"


def output_filename(title: str, ratio: str) -> str:
    return f"{slugify_title(title)}_{ratio.replace(':', 'x')}.mp4"


# --------------------------------------------------------------------------
# Filtergraph construction
# --------------------------------------------------------------------------


def build_video_filtergraph(
    request: ExportRequest,
    *,
    subtitle_name: str | None,
    fonts_name: str = "fonts",
) -> str:
    """Build the ``-filter_complex`` video chain for one clip."""
    out_w, out_h = ratio_dimensions(request.ratio)
    if request.layout is not None:
        if not request.has_video or request.ratio != "9:16":
            raise ExportError("Split layout requires a video source and 9:16 output.")
        top_h = round(out_h * request.layout.top_fraction / 2) * 2
        bottom_h = out_h - top_h
        parts = ["[0:v]split=2[face_source][game_source]"]
        for label, region, height in (
            ("face", request.layout.facecam, top_h),
            ("game", request.layout.gameplay, bottom_h),
        ):
            parts.append(
                f"[{label}_source]crop="
                f"trunc(iw*{region.width:.8f}/2)*2:trunc(ih*{region.height:.8f}/2)*2:"
                f"trunc(iw*{region.x:.8f}/2)*2:trunc(ih*{region.y:.8f}/2)*2,"
                f"scale={out_w}:{height}:force_original_aspect_ratio=decrease:"
                f"force_divisible_by=2:flags=lanczos,"
                f"pad={out_w}:{height}:(ow-iw)/2:(oh-ih)/2:color=0x18181b,"
                f"setsar=1[{label}]"
            )
        parts.append("[face][game]vstack=inputs=2,format=yuv420p[stacked]")
        if request.burn_captions and subtitle_name is not None:
            parts.append(f"[stacked]ass=filename={subtitle_name}:fontsdir={fonts_name}[vout]")
        else:
            parts.append("[stacked]null[vout]")
        return ";".join(parts)
    if not request.has_video:
        chain = "setsar=1,format=yuv420p"
        if request.burn_captions and subtitle_name is not None:
            chain += f",ass=filename={subtitle_name}:fontsdir={fonts_name}"
        return f"[1:v]{chain}[vout]"
    segments = request.crop_path.segments
    if not segments:
        raise ExportError("The crop path has no segments.")

    parts: list[str] = []
    labels: list[str] = []

    for index, segment in enumerate(segments):
        label = f"v{index}"
        labels.append(f"[{label}]")

        if len(segments) == 1:
            # No trim needed; the input is already seeked to the clip.
            source_label = "[0:v]"
            prefix = ""
        else:
            source_label = f"[s{index}]"
            prefix = (
                f"[0:v]trim=start={segment.start_s:.4f}:end={segment.end_s:.4f},"
                f"setpts=PTS-STARTPTS{source_label}"
            )
            parts.append(prefix)

        if segment.fit:
            parts.extend(_fit_chain(source_label, index, out_w, out_h))
            continue

        chain = [segment_crop_filter(segment)]
        if segment.zoom > 0:
            chain.append(_zoom_filter(segment.zoom, out_w, out_h))
        chain.append(f"scale={out_w}:{out_h}:flags=lanczos")
        chain.append("setsar=1,format=yuv420p")

        parts.append(f"{source_label}{','.join(chain)}[{label}]")

    if len(segments) == 1:
        current = "[v0]"
    else:
        parts.append(f"{''.join(labels)}concat=n={len(segments)}:v=1:a=0[vcat]")
        current = "[vcat]"

    if request.burn_captions and subtitle_name is not None:
        # Bare relative names — ffmpeg runs with its cwd set to the render
        # workspace, so there is nothing here that needs escaping.
        parts.append(f"{current}ass=filename={subtitle_name}:fontsdir={fonts_name}[vout]")
    else:
        parts.append(f"{current}null[vout]")

    return ";".join(parts)


def _fit_chain(source_label: str, index: int, out_w: int, out_h: int) -> list[str]:
    """Fit the whole frame into the output over a blurred copy of itself.

    Used when the subjects are spread wider than any crop can hold. Plain black
    bars would be honest but look cheap on a phone; a blurred fill is what
    viewers are used to seeing and keeps the frame full-bleed.
    """
    return [
        f"{source_label}split=2[fitbg{index}][fitfg{index}]",
        (
            f"[fitbg{index}]scale={out_w}:{out_h}:force_original_aspect_ratio=increase,"
            f"crop={out_w}:{out_h},boxblur=24:2[bg{index}]"
        ),
        (
            f"[fitfg{index}]scale={out_w}:{out_h}:force_original_aspect_ratio=decrease:"
            f"flags=lanczos[fg{index}]"
        ),
        (f"[bg{index}][fg{index}]overlay=(W-w)/2:(H-h)/2,setsar=1,format=yuv420p[v{index}]"),
    ]


def _zoom_filter(zoom: float, out_w: int, out_h: int) -> str:
    """A slow push-in over the segment.

    Uses ``zoompan``, which is the only filter that can change apparent scale
    while holding a fixed output size. Off by default — at very small
    increments it can step visibly, and a locked frame beats a stuttering one.
    """
    end_zoom = 1.0 + zoom
    return f"zoompan=z='min(zoom+{zoom / 240:.6f},{end_zoom:.4f})':d=1:s={out_w}x{out_h}:fps=30"


def build_audio_filtergraph(settings: ExportSettings) -> str:
    return f"loudnorm=I={settings.loudness_lufs}:TP={LOUDNESS_TRUE_PEAK}:LRA={LOUDNESS_RANGE}"


def encoder_args(settings: ExportSettings) -> list[str]:
    """Pick the video encoder and its quality settings.

    NVENC is materially faster where available. Its quality knob is ``-cq``
    rather than ``-crf``, and the two scales are close enough that reusing the
    configured value keeps output consistent between machines.
    """
    target = f"{settings.video_bitrate_mbps:g}M"
    ceiling = f"{settings.video_max_bitrate_mbps:g}M"
    buffer_size = f"{settings.video_max_bitrate_mbps * 2:g}M"

    if settings.prefer_hardware_encoder and report().ffmpeg.nvenc_works:
        return [
            "-c:v",
            "h264_nvenc",
            "-preset",
            "p5",
            "-rc",
            "vbr",
            "-cq",
            str(settings.crf),
            "-b:v",
            target,
            "-maxrate",
            ceiling,
            "-bufsize",
            buffer_size,
            "-profile:v",
            "high",
        ]
    return [
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        str(settings.crf),
        "-maxrate",
        ceiling,
        "-bufsize",
        buffer_size,
        "-profile:v",
        "high",
    ]


# --------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------


def export_clip(
    request: ExportRequest,
    *,
    work_dir: Path,
    settings: ExportSettings | None = None,
    on_progress: Callable[[float], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> Path:
    with resources(cancelled or (lambda: False)):
        return _export_clip(
            request,
            work_dir=work_dir,
            settings=settings,
            on_progress=on_progress,
            cancelled=cancelled,
        )


def request_fingerprint(request: ExportRequest, settings: ExportSettings) -> str:
    """Identify every input affecting the rendered output, excluding its name."""
    source = request.source.resolve()
    stat = source.stat() if source.exists() else None
    payload = {
        "version": 2,
        "source": str(source),
        "source_size": stat.st_size if stat else None,
        "source_mtime": stat.st_mtime_ns if stat else None,
        "source_sha256": _source_digest(source) if stat else None,
        "start": request.start_s,
        "end": request.end_s,
        "crop": request.crop_path.to_dict(),
        "words": [asdict(word) for word in request.words],
        "style": asdict(request.style),
        "ratio": request.ratio,
        "burn_captions": request.burn_captions,
        "words_are_edited": request.words_are_edited,
        "has_video": request.has_video,
        "settings": settings.model_dump(),
    }
    if request.layout is not None:
        payload["layout"] = request.layout.model_dump(mode="json")
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def is_completed_export(path: Path, fingerprint: str) -> bool:
    try:
        marker = json.loads(path.with_suffix(".complete.json").read_text(encoding="utf-8"))
        return (
            marker["fingerprint"] == fingerprint
            and path.stat().st_size == marker["size_bytes"] > 0
            and (not marker["write_srt"] or path.with_suffix(".srt").is_file())
        )
    except (OSError, KeyError, ValueError, TypeError):
        return False


def _export_clip(
    request: ExportRequest,
    *,
    work_dir: Path,
    settings: ExportSettings | None = None,
    on_progress: Callable[[float], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> Path:
    """Render one clip to an MP4 and return the output path.

    Preconditions:
        request.source exists; request.crop_path segments span the clip duration
        in clip-relative seconds.
    """
    settings = settings or ExportSettings()
    out_w, out_h = ratio_dimensions(request.ratio)

    # Each clip renders in its own workspace so concurrent exports can't collide
    # on the shared `captions.ass` name that the relative-path scheme requires.
    identity = hashlib.sha256(str(request.destination.resolve()).encode()).hexdigest()[:16]
    workspace = work_dir / identity
    workspace.mkdir(parents=True, exist_ok=True)

    subtitle_name: str | None = None
    fonts_name = "fonts"
    render_cwd: Path | None = None

    if request.burn_captions and request.words:
        ass_path = captions_module.write_ass(
            workspace / "captions.ass",
            request.words,
            request.style,
            width=out_w,
            height=out_h,
            time_offset_s=request.start_s,
            cleanup=not request.words_are_edited,
        )
        render_cwd, subtitle_name, fonts_name = ffmpeg.relative_filter_workspace(
            ass_path, captions_module.FONT_DIR
        )

    filtergraph = build_video_filtergraph(
        request, subtitle_name=subtitle_name, fonts_name=fonts_name
    )

    request.destination.parent.mkdir(parents=True, exist_ok=True)
    temporary_output = request.destination.with_suffix(".partial.mp4")

    # Input and output paths are ordinary argv arguments, so they stay absolute
    # and need no escaping regardless of the working directory.
    args = [
        # Seeking before -i decodes from the nearest keyframe and is far faster
        # than an output-side seek; modern ffmpeg keeps it frame-accurate.
        "-ss",
        f"{request.start_s:.4f}",
        "-t",
        f"{request.duration_s:.4f}",
        "-i",
        str(request.source),
    ]
    if not request.has_video:
        # A finite background gives audio-only inputs a real video stream.
        args += [
            "-f",
            "lavfi",
            "-i",
            f"color=c=0x18181b:s={out_w}x{out_h}:r={settings.output_fps:g}:d={request.duration_s:.4f}",
        ]
    args += [
        "-filter_complex",
        filtergraph,
        "-map",
        "[vout]",
        "-map",
        "0:a?",
        "-af",
        build_audio_filtergraph(settings),
        "-r",
        f"{settings.output_fps:g}",
        *encoder_args(settings),
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        AUDIO_BITRATE,
        "-ar",
        str(AUDIO_SAMPLE_RATE),
        "-movflags",
        "+faststart",
        str(temporary_output),
    ]

    try:
        ffmpeg.run(
            args,
            total_duration_s=request.duration_s,
            on_progress=on_progress,
            cancelled=cancelled,
            cwd=render_cwd,
        )
    except ffmpeg.FFmpegError as exc:
        raise ExportError(f"Could not render {request.destination.name}.\n{exc}") from exc

    if not temporary_output.exists() or temporary_output.stat().st_size == 0:
        raise ExportError(f"ffmpeg reported success but {request.destination.name} is empty.")

    if settings.write_srt and request.words:
        captions_module.write_srt(
            request.destination.with_suffix(".srt"),
            request.words,
            time_offset_s=request.start_s,
            cleanup=not request.words_are_edited,
        )

    temporary_output.replace(request.destination)
    marker = request.destination.with_suffix(".complete.json")
    temporary_marker = marker.with_suffix(".json.tmp")
    temporary_marker.write_text(
        json.dumps(
            {
                "fingerprint": request_fingerprint(request, settings),
                "size_bytes": request.destination.stat().st_size,
                "write_srt": bool(settings.write_srt and request.words),
            }
        ),
        encoding="utf-8",
    )
    temporary_marker.replace(marker)

    log.info(
        "Exported %s (%.1fs, %s)",
        request.destination.name,
        request.duration_s,
        request.ratio,
    )
    return request.destination
