"""CUDA runtime registration and deferred transcription failures."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest


def test_windows_dll_directory_handle_is_kept_alive(monkeypatch, tmp_path: Path) -> None:
    from autoclip import cuda

    handle = object()
    monkeypatch.setattr(cuda.sys, "platform", "win32")
    monkeypatch.setattr(cuda, "library_directories", lambda: [tmp_path])
    monkeypatch.setattr(cuda.os, "add_dll_directory", lambda _path: handle, raising=False)
    cuda.ensure_cuda_libraries.cache_clear()
    cuda._DLL_DIRECTORY_HANDLES.clear()

    try:
        assert cuda.ensure_cuda_libraries() == [tmp_path]
        assert handle in cuda._DLL_DIRECTORY_HANDLES
    finally:
        cuda.ensure_cuda_libraries.cache_clear()
        cuda._DLL_DIRECTORY_HANDLES.clear()


def test_deferred_cuda_error_is_translated(monkeypatch, tmp_path: Path) -> None:
    from autoclip.config import WhisperSettings
    from autoclip.pipeline import transcribe as module

    class FakeModel:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        def transcribe(self, *_args, **_kwargs):
            def segments():
                raise RuntimeError("Library cublas64_12.dll is not found or cannot be loaded")
                yield  # pragma: no cover

            return segments(), SimpleNamespace(duration=1.0, language="en")

    fake_gpu = SimpleNamespace(
        name="NVIDIA GPU", ctranslate2_cuda=True, cuda_error=""
    )
    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=FakeModel))
    monkeypatch.setattr(module, "resolve_compute", lambda _settings: ("cuda", "float16"))
    monkeypatch.setattr(module, "report", lambda: SimpleNamespace(gpu=fake_gpu))

    with pytest.raises(module.TranscriptionError, match="missing CUDA runtime library"):
        module.transcribe(tmp_path / "audio.wav", WhisperSettings())
