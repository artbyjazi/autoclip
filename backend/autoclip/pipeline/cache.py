"""Versioned, content-verified provenance for resumable stage artifacts."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from pathlib import Path


def file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fingerprint(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def source_key(source) -> str:
    return fingerprint(
        {
            "content": file_digest(Path(source.path)),
            "duration": source.duration_s,
            "video": source.has_video,
        }
    )


def crop_key(source_identity: str, transcript, config, start: float, end: float) -> str:
    return fingerprint(
        [
            "crop-v2",
            source_identity,
            asdict(transcript) if transcript else None,
            asdict(config),
            start,
            end,
        ]
    )


def matches(path: Path, inputs: str) -> bool:
    try:
        record = json.loads(path.with_name(path.name + ".cache.json").read_text(encoding="utf-8"))
        return record == {"version": 1, "inputs": inputs, "output": file_digest(path)}
    except (OSError, ValueError, TypeError):
        return False


def record(path: Path, inputs: str) -> None:
    marker = path.with_name(path.name + ".cache.json")
    temporary = marker.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps({"version": 1, "inputs": inputs, "output": file_digest(path)}),
        encoding="utf-8",
    )
    temporary.replace(marker)
