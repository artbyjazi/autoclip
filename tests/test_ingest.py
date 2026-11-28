"""Actionable YouTube extraction errors."""

from autoclip.config import IngestSettings
from autoclip.pipeline.ingest import _translate_ytdlp_error


def test_missing_formats_explains_runtime_and_cookie_session() -> None:
    error = _translate_ytdlp_error(
        RuntimeError("\x1b[0;31mERROR:\x1b[0m Requested format is not available"),
        IngestSettings(cookies_from_browser="firefox"),
    )
    assert "Node.js" in error.hint
    assert "cookies" in error.hint
    assert "\x1b" not in str(error)
