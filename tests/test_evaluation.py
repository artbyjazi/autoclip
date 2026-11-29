"""Comparisons freeze prompts and never use hosted inference."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from autoclip.campaigns import Campaign
from autoclip.evaluation import compare, compare_variants, comparison_plan, prompt_variants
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


async def test_prompt_variants_keep_windows_and_settings_fixed():
    transcript = Transcript.load(Path(__file__).parent / "fixtures" / "jwst_editorial.json")
    campaign = Campaign.model_validate_json(
        (Path(__file__).parent / "fixtures" / "jwst_campaign.json").read_text(encoding="utf-8")
    )
    config = DetectionConfig(min_duration_s=15, max_duration_s=35, max_clips=3)
    variants = prompt_variants(config, "education", campaign)
    assert list(variants) == ["generic", "category", "campaign"]
    assert variants["generic"].campaign_guidance == ""
    assert "misconceptions" in variants["category"].campaign_guidance
    assert "infrared observations" in variants["campaign"].campaign_guidance
    assert all(v.min_duration_s == 15 and v.max_duration_s == 35 for v in variants.values())
    windows, _ = comparison_plan(transcript, config, 90, 176)
    report = {
        "variants": {
            name: comparison_plan(transcript, v, 90, 176)[1] for name, v in variants.items()
        }
    }
    seen = []

    class Provider:
        def __init__(self, model):
            self.model = model

        async def detect_highlights(self, window, configuration):
            seen.append((window, configuration.campaign_guidance))
            return SimpleNamespace(clips=[])

        async def release(self):
            pass

    await compare_variants(transcript, ["test"], variants, windows, report, factory=Provider)
    assert all(window is windows[0] for window, _ in seen)
    assert [guidance for _, guidance in seen] == [v.campaign_guidance for v in variants.values()]
    assert all(
        v["results"][0]["successful_windows_after_retry"] == 1 for v in report["variants"].values()
    )
    assert all(
        v["results"][0]["human_review"]["campaign_relevance"] is None
        for v in report["variants"].values()
    )


def test_mismatched_campaign_category_is_rejected():
    with pytest.raises(ValueError, match="must match"):
        prompt_variants(DetectionConfig(), "education", Campaign(name="Game", category="gaming"))
