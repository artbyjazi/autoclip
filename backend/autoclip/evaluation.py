"""Repeatable local model comparison on a frozen transcript (no retranscription).

uv run python -m autoclip.evaluation --transcript tests/fixtures/jwst_editorial.json
Add --run to perform local inference. No hosted provider is used.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import time
from dataclasses import asdict, replace
from pathlib import Path

import httpx

from .campaigns import PRESETS, Campaign, selection_guidance
from .pipeline import highlights
from .pipeline.resources import async_resources
from .pipeline.transcript import Transcript
from .providers import DetectionConfig, OllamaProvider
from .providers.base import load_prompt, render_window_prompt


def comparison_plan(transcript: Transcript, config: DetectionConfig, first=None, last=None):
    if first is not None or last is not None:
        first = first if first is not None else 0
        last = last if last is not None else len(transcript.words) - 1
        if not 0 <= first < last < len(transcript.words) or last - first + 1 > 120:
            raise ValueError("Select a valid excerpt of 2-120 words.")
        windows = [highlights._make_window(transcript, first, last)]
    else:
        windows = highlights.build_windows(transcript, window_s=120, overlap_s=20, max_words=120)
    prompt = load_prompt(config.prompt_version)
    report = {
        "transcript_sha256": hashlib.sha256(
            json.dumps(transcript.to_dict(), sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest(),
        "config": asdict(config),
        "system_prompt": prompt,
        "system_prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
        "windows": [
            {
                "first_word": window.first_word,
                "last_word": window.last_word,
                "user_prompt": render_window_prompt(window, config),
            }
            for window in windows
        ],
        "results": [],
    }
    return windows, report


async def compare(transcript, models, config, windows, report, factory=OllamaProvider):
    """Use identical prompts/settings sequentially; always release each model."""
    async with async_resources():
        for model in models:
            provider = factory(model)
            started = time.perf_counter()
            candidates = []
            errors = []
            runtime = {}
            try:
                for window in windows:
                    try:
                        result = await provider.detect_highlights(window, config)
                        candidates.extend(result.clips)
                    except Exception as exc:
                        errors.append({"first_word": window.first_word, "error": str(exc)})
                if isinstance(provider, OllamaProvider):
                    try:
                        async with httpx.AsyncClient(timeout=5) as client:
                            status = (await client.get(f"{provider.url}/api/ps")).json()
                        runtime = {"loaded_models": status.get("models", [])}
                    except Exception as exc:
                        runtime = {"measurement_error": str(exc)}
            finally:
                await provider.release()
            decisions = []
            clips = highlights.build_clips(
                transcript, candidates, config, job_id="comparison", decisions=decisions
            )
            report["results"].append(
                {
                    "model": model,
                    "runtime": runtime,
                    "elapsed_s": round(time.perf_counter() - started, 3),
                    "errors": errors,
                    "window_count": len(windows),
                    "successful_windows_after_retry": len(windows) - len(errors),
                    "raw_candidate_count": len(candidates),
                    "accepted_clip_count": len(clips),
                    "duplicate_candidate_count": sum(
                        decision["status"] == "duplicate_proposal" for decision in decisions
                    ),
                    "token_usage": None,
                    "human_review": {
                        "timestamp_accuracy": None,
                        "campaign_relevance": None,
                        "hook_quality": None,
                        "standalone_coherence": None,
                    },
                    "decisions": decisions,
                    "clips": [
                        {
                            "start_s": clip.start_s,
                            "end_s": clip.end_s,
                            "start_word": clip.start_word,
                            "end_word": clip.end_word,
                            "title": clip.title,
                            "hook": clip.hook,
                            "score": clip.score,
                            "reason": clip.reason,
                        }
                        for clip in clips
                    ],
                }
            )
    return report


def prompt_variants(config: DetectionConfig, category: str, campaign: Campaign | None):
    """Freeze a fair prompt comparison without changing post-processing settings."""
    if category not in PRESETS:
        raise ValueError(f"Unknown category: {category}")
    if campaign is not None and campaign.category != category:
        raise ValueError("Campaign category must match the selected category.")
    config = replace(config, schema_output=True)
    variants = {
        "generic": replace(config, campaign_guidance=""),
        "category": replace(
            config,
            campaign_guidance=selection_guidance(Campaign(name="Benchmark", category=category)),
        ),
    }
    if campaign is not None:
        variants["campaign"] = replace(config, campaign_guidance=selection_guidance(campaign))
    return variants


async def compare_variants(transcript, models, variants, windows, report, factory=OllamaProvider):
    """Run the same windows sequentially for each prompt and model."""
    for name, config in variants.items():
        variant_report = report["variants"][name]
        await compare(transcript, models, config, windows, variant_report, factory=factory)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--transcript", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path("comparison-results/report.json"))
    parser.add_argument("--model", action="append")
    parser.add_argument("--first-word", type=int)
    parser.add_argument("--last-word", type=int)
    parser.add_argument("--min-duration", type=float, default=15)
    parser.add_argument("--max-duration", type=float, default=35)
    parser.add_argument("--max-clips", type=int, default=3)
    parser.add_argument(
        "--category", choices=sorted(PRESETS), help="Compare generic and category prompts"
    )
    parser.add_argument(
        "--campaign-json", type=Path, help="Add a campaign profile to the comparison"
    )
    parser.add_argument(
        "--run", action="store_true", help="Perform local inference; default is plan only"
    )
    args = parser.parse_args()
    if args.campaign_json and not args.category:
        parser.error("--campaign-json requires --category.")
    if not 0 < args.min_duration < args.max_duration:
        parser.error("Duration range must be positive and increasing.")
    if not 1 <= args.max_clips <= 50:
        parser.error("Max clips must be between 1 and 50.")
    transcript = Transcript.load(args.transcript)
    config = DetectionConfig(
        min_duration_s=args.min_duration, max_duration_s=args.max_duration, max_clips=args.max_clips
    )
    windows, report = comparison_plan(transcript, config, args.first_word, args.last_word)
    variants = None
    if args.category:
        try:
            campaign = (
                Campaign.model_validate_json(args.campaign_json.read_text(encoding="utf-8"))
                if args.campaign_json
                else None
            )
            variants = prompt_variants(config, args.category, campaign)
        except (ValueError, OSError) as exc:
            parser.error(str(exc))
        report["category"] = args.category
        report["variants"] = {
            name: comparison_plan(transcript, variant, args.first_word, args.last_word)[1]
            for name, variant in variants.items()
        }
    models = args.model or ["qwen3:4b-instruct", "llama3.1:8b"]
    report["models"] = models
    report["mode"] = "local_inference" if args.run else "plan_only"
    if args.run:
        # Do not compete with an active server on the same small GPU. A
        # cross-process lock is not claimed by the in-process resource gate.
        try:
            health = httpx.get("http://localhost:8000/api/health", timeout=2).json()
        except httpx.ConnectError:
            health = {}
        if health.get("running_job") or health.get("queued"):
            parser.error("Wait for application jobs to finish before comparison.")
        tags = httpx.get("http://localhost:11434/api/tags", timeout=5).json()
        report["installed_models"] = [
            model for model in tags.get("models", []) if model.get("name") in models
        ]
        if variants is None:
            asyncio.run(compare(transcript, models, config, windows, report))
        else:
            asyncio.run(compare_variants(transcript, models, variants, windows, report))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.output.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(args.output)
    print(f"Saved {report['mode']} comparison to {args.output}")


if __name__ == "__main__":
    main()
