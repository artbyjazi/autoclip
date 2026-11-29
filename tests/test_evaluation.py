"""Comparisons freeze prompts and never use hosted inference."""

from pathlib import Path
from types import SimpleNamespace

from autoclip.evaluation import compare, comparison_plan
from autoclip.pipeline.transcript import Transcript
from autoclip.providers import ClipCandidate, DetectionConfig


async def test_models_get_identical_window_objects_and_are_released():
    transcript = Transcript.load(Path(__file__).parent / "fixtures" / "jwst_editorial.json")
    config = DetectionConfig()
    windows, report = comparison_plan(transcript, config, 90, 176)
    seen = []
    released = []

    class Provider:
        def __init__(self, model):
            self.model = model

        async def detect_highlights(self, window, configuration):
            seen.append((self.model, window, configuration))
            return SimpleNamespace(
                clips=[
                    ClipCandidate(
                        start_word_index=90,
                        end_word_index=140,
                        hook="in order to see",
                        score=90,
                    )
                ]
            )

        async def release(self):
            released.append(self.model)

    await compare(transcript, ["qwen", "llama"], config, windows, report, factory=Provider)
    assert released == ["qwen", "llama"]
    assert seen[0][1] is seen[1][1]
    assert seen[0][2] is seen[1][2]
    assert report["results"][0]["clips"] == report["results"][1]["clips"]


async def test_failed_model_is_released_before_next_model():
    transcript = Transcript.load(Path(__file__).parent / "fixtures" / "jwst_editorial.json")
    config = DetectionConfig()
    windows, report = comparison_plan(transcript, config, 90, 176)
    events = []

    class Provider:
        def __init__(self, model):
            self.model = model

        async def detect_highlights(self, *args):
            events.append("run " + self.model)
            raise RuntimeError("local test failure")

        async def release(self):
            events.append("release " + self.model)

    await compare(transcript, ["qwen", "llama"], config, windows, report, factory=Provider)
    assert events == ["run qwen", "release qwen", "run llama", "release llama"]
    assert all(result["errors"] for result in report["results"])
