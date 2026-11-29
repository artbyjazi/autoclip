"""Provider contract handling.

The retry-with-feedback loop and the tolerant JSON extraction are what keep
small local models usable, so both are tested against the specific malformed
shapes models actually emit.
"""

from __future__ import annotations

import pytest
from autoclip.providers import ClipCandidates, DetectionConfig, TranscriptWindow
from autoclip.providers.base import (
    LLMProvider,
    ProviderError,
    ProviderStatus,
    extract_json_object,
)


def test_candidate_response_requires_clips_field():
    with pytest.raises(ValueError):
        ClipCandidates.model_validate({})
    assert ClipCandidates.model_validate({"clips": []}).clips == []


VALID = '{"clips":[{"start_word_index":10,"end_word_index":50,"title":"T","score":80}]}'


async def test_anthropic_health_check_only_retrieves_model_metadata(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from autoclip.providers.anthropic_provider import AnthropicProvider

    retrieve = AsyncMock()
    generate = AsyncMock(side_effect=AssertionError("Health checks must not generate"))

    class Client:
        models = SimpleNamespace(retrieve=retrieve)
        messages = SimpleNamespace(create=generate)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

    provider = AnthropicProvider(model="test-model", api_key="test-key")
    monkeypatch.setattr(provider, "_client", Client)
    status = await provider.health_check()
    assert status.available
    assert "generation not tested" in status.detail
    retrieve.assert_awaited_once_with("test-model")
    generate.assert_not_called()


class ScriptedProvider(LLMProvider):
    """A provider that returns queued responses, for testing the shared loop."""

    name = "scripted"
    requires_key = False

    def __init__(self, responses: list[str]) -> None:
        super().__init__("test-model")
        self.responses = list(responses)
        self.prompts: list[str] = []

    async def _complete(self, system: str, user: str, config: DetectionConfig) -> str:
        self.prompts.append(user)
        return self.responses.pop(0) if self.responses else "{}"

    async def health_check(self) -> ProviderStatus:
        return ProviderStatus(name=self.name, available=True)


@pytest.fixture
def window() -> TranscriptWindow:
    return TranscriptWindow(text="[0]hello [1]world", first_word=0, last_word=100)


class TestJsonExtraction:
    def test_plain_object(self) -> None:
        assert extract_json_object('{"clips":[]}') == {"clips": []}

    def test_markdown_fenced(self) -> None:
        raw = '```json\n{"clips":[{"start_word_index":1,"end_word_index":2}]}\n```'

        assert len(extract_json_object(raw)["clips"]) == 1

    def test_unlabelled_fence(self) -> None:
        assert extract_json_object('```\n{"clips":[]}\n```') == {"clips": []}

    def test_leading_prose_is_ignored(self) -> None:
        raw = 'Here are the clips I found:\n{"clips":[]}'

        assert extract_json_object(raw) == {"clips": []}

    def test_trailing_prose_is_ignored(self) -> None:
        raw = '{"clips":[]}\n\nLet me know if you want more.'

        assert extract_json_object(raw) == {"clips": []}

    def test_bare_array_is_wrapped(self) -> None:
        # Some models skip the wrapper object entirely.
        raw = '[{"start_word_index":1,"end_word_index":2}]'

        assert len(extract_json_object(raw)["clips"]) == 1

    def test_braces_inside_strings_do_not_confuse_matching(self) -> None:
        raw = '{"clips":[{"start_word_index":1,"end_word_index":2,"title":"a } brace"}]}'

        assert extract_json_object(raw)["clips"][0]["title"] == "a } brace"

    def test_escaped_quotes_inside_strings(self) -> None:
        raw = '{"clips":[{"start_word_index":1,"end_word_index":2,"title":"say \\"hi\\""}]}'

        assert extract_json_object(raw)["clips"][0]["title"] == 'say "hi"'

    def test_no_json_raises(self) -> None:
        with pytest.raises(ValueError):
            extract_json_object("I could not find any clips in this transcript.")


class TestCandidateCoercion:
    def test_fractional_score_is_scaled_to_percent(self) -> None:
        result = ClipCandidates.model_validate(
            {"clips": [{"start_word_index": 1, "end_word_index": 2, "score": 0.87}]}
        )

        assert result.clips[0].score == 87

    def test_float_score_is_rounded(self) -> None:
        result = ClipCandidates.model_validate(
            {"clips": [{"start_word_index": 1, "end_word_index": 2, "score": 82.6}]}
        )

        assert result.clips[0].score == 83

    def test_out_of_range_score_is_clamped(self) -> None:
        result = ClipCandidates.model_validate(
            {"clips": [{"start_word_index": 1, "end_word_index": 2, "score": 250}]}
        )

        assert result.clips[0].score == 100

    def test_null_text_fields_become_empty_strings(self) -> None:
        result = ClipCandidates.model_validate(
            {"clips": [{"start_word_index": 1, "end_word_index": 2, "title": None}]}
        )

        assert result.clips[0].title == ""

    def test_missing_score_defaults_to_the_middle(self) -> None:
        result = ClipCandidates.model_validate(
            {"clips": [{"start_word_index": 1, "end_word_index": 2}]}
        )

        assert result.clips[0].score == 50

    def test_negative_index_is_rejected(self) -> None:
        from pydantic import ValidationError

        with pytest.raises(ValidationError):
            ClipCandidates.model_validate(
                {"clips": [{"start_word_index": -1, "end_word_index": 2}]}
            )


class TestDetectionLoop:
    async def test_missing_clips_triggers_repair(self, window: TranscriptWindow) -> None:
        provider = ScriptedProvider(["{}", '{"clips":[]}'])
        result = await provider.detect_highlights(window, DetectionConfig())
        assert result.clips == []
        assert len(provider.prompts) == 2

    async def test_valid_response_needs_no_retry(self, window: TranscriptWindow) -> None:
        provider = ScriptedProvider([VALID])

        result = await provider.detect_highlights(window, DetectionConfig())

        assert len(result.clips) == 1
        assert len(provider.prompts) == 1

    async def test_malformed_response_triggers_one_retry(self, window: TranscriptWindow) -> None:
        provider = ScriptedProvider(["this is not json at all", VALID])

        result = await provider.detect_highlights(window, DetectionConfig())

        assert len(result.clips) == 1
        assert len(provider.prompts) == 2

    async def test_retry_prompt_carries_the_validation_error(
        self, window: TranscriptWindow
    ) -> None:
        provider = ScriptedProvider(["nonsense", VALID])

        await provider.detect_highlights(window, DetectionConfig())

        assert "did not match the required schema" in provider.prompts[1]

    async def test_two_failures_raise_a_provider_error(self, window: TranscriptWindow) -> None:
        provider = ScriptedProvider(["nope", "still nope"])

        with pytest.raises(ProviderError, match="malformed clip data twice"):
            await provider.detect_highlights(window, DetectionConfig())

    async def test_out_of_window_indices_get_repair_feedback(self) -> None:
        window = TranscriptWindow(text="x", first_word=100, last_word=200)
        provider = ScriptedProvider(
            [
                '{"clips":[{"start_word_index":0,"end_word_index":9999}]}',
                '{"clips":[{"start_word_index":110,"end_word_index":180}]}',
            ]
        )

        result = await provider.detect_highlights(window, DetectionConfig())

        assert result.clips[0].start_word_index == 110
        assert result.clips[0].end_word_index == 180
        assert "outside transcript window" in provider.prompts[1]

    async def test_zero_length_candidates_are_dropped(self, window: TranscriptWindow) -> None:
        provider = ScriptedProvider(
            [
                '{"clips":[{"start_word_index":50,"end_word_index":50},'
                '{"start_word_index":60,"end_word_index":40}]}'
            ]
        )

        result = await provider.detect_highlights(window, DetectionConfig())

        assert result.clips == []

    async def test_empty_clip_list_is_a_valid_answer(self, window: TranscriptWindow) -> None:
        # "Nothing here is worth clipping" is a correct response, not a failure.
        provider = ScriptedProvider(['{"clips":[]}'])

        result = await provider.detect_highlights(window, DetectionConfig())

        assert result.clips == []
        assert len(provider.prompts) == 1


class TestRegistry:
    def test_quota_and_parameter_failures_are_not_misclassified(self):
        from autoclip.providers.openai_provider import _is_unsupported_parameter, _translate

        assert "no remaining quota" in str(
            _translate(RuntimeError("429 insufficient_quota"), "openai", "test")
        )
        assert not _is_unsupported_parameter(RuntimeError("unsupported temperature"))
        assert _is_unsupported_parameter(RuntimeError("unsupported response_format"))

    @pytest.mark.parametrize("model", ["gpt-6.2-sol", "gpt-6.2-astra", "gpt-4o"])
    async def test_openai_sampling_compatibility(self, model, monkeypatch) -> None:
        from types import SimpleNamespace

        from autoclip.providers import OpenAIProvider

        requests = []

        async def create(**kwargs):
            requests.append(kwargs)
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content='{"clips":[]}'))]
            )

        provider = OpenAIProvider(model, api_key="test")
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        monkeypatch.setattr(provider, "_client", lambda: client)
        await provider._complete("system", "user", DetectionConfig())
        assert ("temperature" in requests[0]) == (model == "gpt-4o")

    def test_all_four_providers_are_registered(self) -> None:
        from autoclip.providers import PROVIDERS

        assert set(PROVIDERS) == {"anthropic", "openai", "gemini", "ollama"}

    def test_ollama_needs_no_key(self) -> None:
        from autoclip.providers import OllamaProvider

        assert OllamaProvider.requires_key is False

    def test_unknown_provider_raises(self) -> None:
        from autoclip.providers import build_provider

        with pytest.raises(ProviderError, match="Unknown provider"):
            build_provider("not-a-provider")

    def test_openai_provider_accepts_a_custom_base_url(self) -> None:
        from autoclip.providers import OpenAIProvider

        provider = OpenAIProvider("llama-3.1", base_url="https://openrouter.ai/api/v1")

        assert provider.base_url == "https://openrouter.ai/api/v1"

    async def test_ollama_uses_a_bounded_context_per_request(self, monkeypatch) -> None:
        from autoclip.providers import OllamaProvider
        from autoclip.providers import ollama_provider as module

        requests: list[tuple[str, dict]] = []

        class Response:
            def raise_for_status(self) -> None:
                pass

            def json(self) -> dict:
                return {"response": '{"clips":[]}'}

        class Client:
            def __init__(self, **_kwargs) -> None:
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_args) -> None:
                pass

            async def post(self, url: str, *, json: dict):
                requests.append((url, json))
                return Response()

        monkeypatch.setattr(module.httpx, "AsyncClient", Client)
        provider = OllamaProvider("qwen3:4b-instruct")

        response = await provider._complete("system", "user", DetectionConfig(temperature=0.2))

        assert response == '{"clips":[]}'
        assert requests[0][0] == "http://localhost:11434/api/generate"
        assert requests[0][1]["options"] == {"temperature": 0.2, "num_ctx": 6144}
        assert requests[0][1]["format"] == "json"
        await provider._complete("system", "user", DetectionConfig(schema_output=True))
        assert "clips" in requests[1][1]["format"]["required"]

    async def test_ollama_release_unloads_the_selected_model(self, monkeypatch) -> None:
        from autoclip.providers import OllamaProvider
        from autoclip.providers import ollama_provider as module

        requests: list[tuple[str, dict]] = []

        class Response:
            def raise_for_status(self) -> None:
                pass

        class Client:
            def __init__(self, **_kwargs) -> None:
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_args) -> None:
                pass

            async def post(self, url: str, *, json: dict):
                requests.append((url, json))
                return Response()

        monkeypatch.setattr(module.httpx, "AsyncClient", Client)
        provider = OllamaProvider("qwen3:4b-instruct")

        await provider.release()

        assert requests == [
            (
                "http://localhost:11434/api/generate",
                {"model": "qwen3:4b-instruct", "keep_alive": 0},
            )
        ]
