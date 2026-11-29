"""Updating extraction dependencies must use the selected project interpreter."""

import sys
from types import SimpleNamespace

import pytest
from autoclip.cli import update_ytdlp


@pytest.mark.parametrize("uv", ["uv.exe", None])
def test_update_preserves_local_solver_and_targets_project_python(monkeypatch, uv):
    commands = []
    monkeypatch.setattr("shutil.which", lambda name: uv)
    monkeypatch.setattr(
        "subprocess.run",
        lambda command, **kwargs: (
            commands.append(command) or SimpleNamespace(returncode=0, stderr="")
        ),
    )
    update_ytdlp()
    assert commands[0][-1] == "yt-dlp[default]"
    if uv:
        assert commands[0][:5] == [uv, "pip", "install", "--python", sys.executable]
    else:
        assert commands[0][:3] == [sys.executable, "-m", "pip"]
