"""REST API contract tests.

Exercised through the real app with its lifespan running, so the database
migration, event broker binding, and job queue startup are all covered too.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator

import pytest
from autoclip import app as app_module
from autoclip import config
from autoclip.app import create_app
from autoclip.db import store
from autoclip.db.models import Clip, Job, Source, new_id
from fastapi.testclient import TestClient


@pytest.fixture
def client(autoclip_home, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    # The background worker is off here so queued jobs stay queued: these tests
    # are about the HTTP contract, and a worker racing to pick jobs up would
    # make every status assertion flaky. The worker has its own tests.
    monkeypatch.setenv(app_module.ENV_NO_WORKER, "1")
    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture
def source(tmp_path) -> Source:
    media = tmp_path / "video.mp4"
    media.write_bytes(b"test-source")
    return store.create_source(
        Source(
            id=new_id(),
            type="upload",
            path=str(media),
            title="Test source",
            duration_s=600.0,
            width=1920,
            height=1080,
            fps=30.0,
        )
    )


class TestHealthAndSystem:
    def test_spa_cannot_serve_files_outside_static_root(self, tmp_path, monkeypatch):
        directory = tmp_path / "static"
        directory.mkdir()
        (directory / "assets").mkdir()
        (directory / "index.html").write_text("app", encoding="utf-8")
        (tmp_path / "private.txt").write_text("must not be served", encoding="utf-8")
        monkeypatch.setattr(app_module, "static_dir", lambda: directory)
        monkeypatch.setenv(app_module.ENV_NO_WORKER, "1")
        with TestClient(create_app()) as test_client:
            response = test_client.get("/%2e%2e%5cprivate.txt")
            assert "must not be served" not in response.text
            assert response.status_code in (200, 404)
            if sys.platform == "win32":
                assert response.status_code == 404

    def test_health(self, client: TestClient) -> None:
        response = client.get("/api/health")

        assert response.status_code == 200
        assert response.json()["status"] == "ok"

    def test_system_reports_this_machine(self, client: TestClient) -> None:
        body = client.get("/api/system").json()

        # Compared against the running interpreter, not a hardcoded version:
        # the project supports 3.11 and 3.12, and pinning the assertion to one
        # of them made the test contradict the CI matrix it runs under.
        running = f"{sys.version_info.major}.{sys.version_info.minor}"
        assert body["python_version"].startswith(running)
        assert (3, 11) <= sys.version_info[:2] < (3, 13)

        assert body["accel"] in ("cuda", "mps", "cpu")
        assert isinstance(body["nvenc_works"], bool)

    def test_unknown_api_route_is_404_not_the_spa(self, client: TestClient) -> None:
        # The SPA catch-all must never swallow a mistyped API path — that turns
        # a clear 404 into an HTML page the client can't parse.
        assert client.get("/api/does-not-exist").status_code == 404


class TestCaptionStyles:
    def test_lists_all_four(self, client: TestClient) -> None:
        styles = client.get("/api/caption-styles").json()

        assert {s["key"] for s in styles} == {
            "bold_pop",
            "karaoke_fill",
            "clean_lower",
            "boxed",
        }

    def test_includes_preview_metadata(self, client: TestClient) -> None:
        styles = client.get("/api/caption-styles").json()
        preview = next(s for s in styles if s["key"] == "bold_pop")["preview"]

        assert preview["accent"]
        assert preview["allCaps"] is True
        assert preview["maxWords"] > 0


class TestSettings:
    def test_get_returns_defaults(self, client: TestClient) -> None:
        body = client.get("/api/settings").json()

        assert body["active_provider"] == "anthropic"
        assert body["whisper"]["model"] == "small"

    def test_partial_update_leaves_other_sections_alone(self, client: TestClient) -> None:
        client.put("/api/settings", json={"whisper": {"model": "large-v3"}})

        body = client.get("/api/settings").json()
        assert body["whisper"]["model"] == "large-v3"
        assert body["clips"]["max_clips"] == 10

    def test_provider_switch(self, client: TestClient) -> None:
        response = client.put("/api/settings", json={"active_provider": "ollama"})

        assert response.status_code == 200
        assert response.json()["active_provider"] == "ollama"

    def test_unknown_provider_is_rejected(self, client: TestClient) -> None:
        response = client.put("/api/settings", json={"active_provider": "skynet"})

        assert response.status_code == 400

    def test_inverted_clip_lengths_are_rejected(self, client: TestClient) -> None:
        response = client.put(
            "/api/settings", json={"clips": {"min_duration_s": 90, "max_duration_s": 20}}
        )

        assert response.status_code == 400

    def test_secrets_are_never_returned(self, client: TestClient, fake_keyring) -> None:
        client.put("/api/settings/secrets", json={"key": "anthropic", "value": "sk-secret-value"})

        body = client.get("/api/settings").json()

        assert "sk-secret-value" not in str(body)
        assert body["keys_present"]["anthropic"] is True

    def test_empty_secret_is_rejected(self, client: TestClient, fake_keyring) -> None:
        response = client.put("/api/settings/secrets", json={"key": "anthropic", "value": "   "})

        assert response.status_code == 400

    def test_unknown_secret_key_is_rejected(self, client: TestClient) -> None:
        response = client.put("/api/settings/secrets", json={"key": "aws", "value": "x"})

        assert response.status_code == 400

    def test_secret_can_be_deleted(self, client: TestClient, fake_keyring) -> None:
        client.put("/api/settings/secrets", json={"key": "openai", "value": "sk-x"})
        client.delete("/api/settings/secrets/openai")

        assert client.get("/api/settings").json()["keys_present"]["openai"] is False


class TestSources:
    def test_empty_initially(self, client: TestClient) -> None:
        assert client.get("/api/sources").json() == []

    def test_lists_a_created_source(self, client: TestClient, source: Source) -> None:
        body = client.get("/api/sources").json()

        assert len(body) == 1
        assert body[0]["title"] == "Test source"

    def test_never_exposes_the_filesystem_path(self, client: TestClient, source: Source) -> None:
        body = client.get(f"/api/sources/{source.id}").json()

        assert "path" not in body
        assert "C:/media" not in str(body)

    def test_missing_source_is_404(self, client: TestClient) -> None:
        assert client.get("/api/sources/nope").status_code == 404

    def test_non_youtube_url_is_rejected(self, client: TestClient) -> None:
        response = client.post("/api/sources/youtube", json={"url": "https://vimeo.com/12345"})

        assert response.status_code == 400

    def test_unsupported_upload_type_is_rejected(self, client: TestClient) -> None:
        response = client.post(
            "/api/sources/upload",
            files={"file": ("notes.txt", b"hello", "text/plain")},
        )

        assert response.status_code == 415
        assert "supported" in response.json()["detail"]["message"]


class TestJobs:
    def test_create_and_fetch(self, client: TestClient, source: Source) -> None:
        created = client.post("/api/jobs", json={"source_id": source.id})

        assert created.status_code == 201
        job_id = created.json()["id"]

        fetched = client.get(f"/api/jobs/{job_id}").json()
        assert fetched["status"] == "queued"
        assert fetched["source"]["title"] == "Test source"
        assert fetched["elapsed_s"] is None
        assert fetched["stage_timings"] == {}

    def test_fetch_exposes_total_and_stage_timings(
        self, client: TestClient, source: Source
    ) -> None:
        job = store.create_job(
            Job(
                id=new_id(),
                source_id=source.id,
                status="done",
                started_at="2026-11-29T10:00:00+00:00",
                finished_at="2026-11-29T10:02:03+00:00",
                stage_timings={"prepare": 3.25, "highlights": 100.5},
            )
        )

        fetched = client.get(f"/api/jobs/{job.id}").json()

        assert fetched["elapsed_s"] == 123
        assert fetched["stage_timings"] == {"prepare": 3.25, "highlights": 100.5}

    def test_overrides_are_applied(self, client: TestClient, source: Source) -> None:
        response = client.post(
            "/api/jobs",
            json={
                "source_id": source.id,
                "settings": {"provider": "ollama", "max_clips": 3},
            },
        )

        assert response.json()["provider"] == "ollama"

    def test_missing_source_is_404(self, client: TestClient) -> None:
        response = client.post("/api/jobs", json={"source_id": "nope"})

        assert response.status_code == 404

    def test_inverted_durations_are_rejected(self, client: TestClient, source: Source) -> None:
        response = client.post(
            "/api/jobs",
            json={
                "source_id": source.id,
                "settings": {"min_duration_s": 90, "max_duration_s": 20},
            },
        )

        assert response.status_code == 400

    def test_cancel_a_queued_job(self, client: TestClient, source: Source) -> None:
        job_id = client.post("/api/jobs", json={"source_id": source.id}).json()["id"]

        response = client.post(f"/api/jobs/{job_id}/cancel")

        assert response.status_code == 200
        assert client.get(f"/api/jobs/{job_id}").json()["status"] == "cancelled"

    def test_cancelling_a_finished_job_conflicts(self, client: TestClient, source: Source) -> None:
        job = store.create_job(Job(id=new_id(), source_id=source.id, status="done"))

        assert client.post(f"/api/jobs/{job.id}/cancel").status_code == 409

    def test_retry_requeues_a_failed_job(self, client: TestClient, source: Source) -> None:
        job = store.create_job(Job(id=new_id(), source_id=source.id, status="failed", error="boom"))

        response = client.post(f"/api/jobs/{job.id}/retry")

        assert response.status_code == 200
        assert response.json()["status"] == "queued"
        assert response.json()["error"] is None

    def test_retrying_a_running_job_conflicts(self, client: TestClient, source: Source) -> None:
        job = store.create_job(Job(id=new_id(), source_id=source.id, status="running"))

        assert client.post(f"/api/jobs/{job.id}/retry").status_code == 409

    def test_missing_job_is_404(self, client: TestClient) -> None:
        assert client.get("/api/jobs/nope").status_code == 404
        assert client.post("/api/jobs/nope/cancel").status_code == 404
        assert client.post("/api/jobs/nope/retry").status_code == 404


class TestClips:
    def test_split_layout_is_validated_persisted_and_preserved(self, client, job_with_clips):
        clip = store.list_clips(job_with_clips.id)[0]
        url = f"/api/clips/{clip.id}"
        layout = {
            "mode": "split",
            "facecam": {"x": 0, "y": 0, "width": 0.25, "height": 0.3},
            "gameplay": {"x": 0, "y": 0, "width": 1, "height": 1},
            "top_fraction": 0.4,
        }
        result = client.put(url + "/layout", json={"layout": layout})
        assert result.status_code == 200
        assert result.json()["ratio"] == "9:16"
        assert client.get(url).json()["layout"] == layout
        result = client.patch(url + "/captions", json={"caption_style": "clean_lower"})
        assert result.json()["layout"] == layout
        assert client.patch(url + "/captions", json={"ratio": "1:1"}).status_code == 400
        invalid = {**layout, "facecam": {"x": 0.9, "y": 0, "width": 0.3, "height": 0.3}}
        assert client.put(url + "/layout", json={"layout": invalid}).status_code == 422
        assert client.get(url).json()["layout"] == layout
        assert client.put(url + "/layout", json={"layout": None}).json()["layout"] is None

    def test_split_export_uses_saved_regions_without_face_tracking(
        self, client, job_with_clips, monkeypatch
    ):
        from autoclip.api import clips as module
        from autoclip.pipeline.runner import JobWorkspace
        from autoclip.pipeline.transcript import Transcript, Word

        clip = store.list_clips(job_with_clips.id)[0]
        Transcript(words=[Word("Hello", 60, 61)] * 200).save(JobWorkspace(clip.job_id).transcript)
        layout = {
            "mode": "split",
            "facecam": {"x": 0, "y": 0, "width": 0.25, "height": 0.3},
            "gameplay": {"x": 0, "y": 0, "width": 1, "height": 1},
            "top_fraction": 0.4,
        }
        assert (
            client.put(f"/api/clips/{clip.id}/layout", json={"layout": layout}).status_code == 200
        )
        monkeypatch.setattr(
            module, "_crop_path_for", lambda *args: pytest.fail("split layout must not track faces")
        )
        rendered = []

        def render(request, **kwargs):
            rendered.append(request.layout.model_dump())
            request.destination.parent.mkdir(parents=True, exist_ok=True)
            request.destination.write_bytes(b"rendered")

        monkeypatch.setattr(module.export_module, "export_clip", render)
        response = client.post(f"/api/clips/{clip.id}/export", json={"ratio": "9:16"})
        assert response.status_code == 201
        assert rendered == [layout]

    def test_reexports_have_distinct_paths_and_preserve_old_files(
        self, client, job_with_clips, monkeypatch
    ):
        from pathlib import Path

        from autoclip.api import clips as module
        from autoclip.pipeline.reframe.croppath import centre_crop
        from autoclip.pipeline.runner import JobWorkspace
        from autoclip.pipeline.transcript import Transcript, Word

        clip = store.list_clips(job_with_clips.id)[0]
        Transcript(words=[Word("Hello", 60, 61)] * 200).save(JobWorkspace(clip.job_id).transcript)
        monkeypatch.setattr(module, "_crop_path_for", lambda *args: centre_crop(1920, 1080, 40))

        def render(request, **kwargs):
            request.destination.parent.mkdir(parents=True, exist_ok=True)
            request.destination.write_bytes(request.style.key.encode())

        monkeypatch.setattr(module.export_module, "export_clip", render)
        first = client.post(f"/api/clips/{clip.id}/export", json={"style": "bold_pop"})
        second = client.post(f"/api/clips/{clip.id}/export", json={"style": "clean_lower"})
        assert first.status_code == second.status_code == 201
        records = [store.get_export(response.json()["id"]) for response in (first, second)]
        assert records[0].path != records[1].path
        assert Path(records[0].path).read_bytes() == b"bold_pop"
        assert Path(records[1].path).read_bytes() == b"clean_lower"

    def test_trim_preserves_caption_edits_and_reconciles_the_range(
        self, client, job_with_clips, monkeypatch
    ):
        from autoclip.api import clips as module
        from autoclip.db.models import ClipEdit
        from autoclip.pipeline.reframe.croppath import centre_crop
        from autoclip.pipeline.runner import JobWorkspace
        from autoclip.pipeline.transcript import Transcript, Word

        clip = store.list_clips(job_with_clips.id)[0]
        words = [Word(text=f"word{i}", start=i, end=i + 0.8) for i in range(600)]
        Transcript(words=words).save(JobWorkspace(clip.job_id).transcript)
        store.update_clip(clip.id, start_word=60, end_word=99)
        store.upsert_clip_edit(
            ClipEdit(
                clip_id=clip.id,
                edited_words=[{"text": "Corrected", "start": 65, "end": 65.8}],
                caption_style="karaoke_fill",
            )
        )
        stale = centre_crop(1920, 1080, 40)
        stale.source_start_s, stale.source_end_s, stale.ratio = 60, 100, "9:16"
        stale.save(JobWorkspace(clip.job_id).crop_path(clip.id))
        calls = []

        def reframe(*args, **kwargs):
            calls.append(kwargs)
            return centre_crop(1920, 1080, kwargs["end_s"] - kwargs["start_s"])

        monkeypatch.setattr(module, "build_crop_path", reframe)
        response = client.patch(f"/api/clips/{clip.id}", json={"start_s": 64, "end_s": 105})
        assert response.status_code == 200
        edited = client.get(f"/api/clips/{clip.id}/words").json()
        assert edited[0]["text"] == "Corrected"
        assert [word["text"] for word in edited[1:]] == [f"word{i}" for i in range(100, 105)]
        assert response.json()["caption_style"] == "karaoke_fill"
        crop = client.get(f"/api/clips/{clip.id}/crop-path").json()
        assert crop["source_start_s"] == 64
        assert crop["source_end_s"] == 105
        assert len(calls) == 1

    def test_trim_outside_source_is_rejected(self, client, job_with_clips):
        clip = store.list_clips(job_with_clips.id)[0]
        response = client.patch(f"/api/clips/{clip.id}", json={"end_s": 601})
        assert response.status_code == 400

    @pytest.fixture
    def job_with_clips(self, source: Source) -> Job:
        job = store.create_job(Job(id=new_id(), source_id=source.id, status="done"))
        store.replace_clips(
            job.id,
            [
                Clip(
                    id=new_id(),
                    job_id=job.id,
                    rank=rank,
                    start_s=rank * 60.0,
                    end_s=rank * 60.0 + 40.0,
                    start_word=rank * 100,
                    end_word=rank * 100 + 80,
                    title=f"Clip {rank}",
                    score=90 - rank,
                )
                for rank in (1, 2, 3)
            ],
        )
        return job

    def test_list_clips_for_a_job(self, client: TestClient, job_with_clips: Job) -> None:
        clips = client.get(f"/api/jobs/{job_with_clips.id}/clips").json()

        assert len(clips) == 3
        assert [c["rank"] for c in clips] == [1, 2, 3]
        assert clips[0]["duration_s"] == pytest.approx(40.0)

    def test_patch_title_and_status(self, client: TestClient, job_with_clips: Job) -> None:
        clip_id = client.get(f"/api/jobs/{job_with_clips.id}/clips").json()[0]["id"]

        response = client.patch(
            f"/api/clips/{clip_id}", json={"title": "Renamed", "status": "kept"}
        )

        assert response.status_code == 200
        assert response.json()["title"] == "Renamed"
        assert response.json()["status"] == "kept"

    def test_inverted_trim_is_rejected(self, client: TestClient, job_with_clips: Job) -> None:
        clip_id = client.get(f"/api/jobs/{job_with_clips.id}/clips").json()[0]["id"]

        response = client.patch(f"/api/clips/{clip_id}", json={"start_s": 90.0, "end_s": 30.0})

        assert response.status_code == 400

    def test_caption_style_is_persisted(self, client: TestClient, job_with_clips: Job) -> None:
        clip_id = client.get(f"/api/jobs/{job_with_clips.id}/clips").json()[0]["id"]

        response = client.patch(
            f"/api/clips/{clip_id}/captions", json={"caption_style": "karaoke_fill"}
        )

        assert response.status_code == 200
        assert response.json()["caption_style"] == "karaoke_fill"

    def test_unknown_caption_style_is_rejected(
        self, client: TestClient, job_with_clips: Job
    ) -> None:
        clip_id = client.get(f"/api/jobs/{job_with_clips.id}/clips").json()[0]["id"]

        response = client.patch(
            f"/api/clips/{clip_id}/captions", json={"caption_style": "explosion"}
        )

        assert response.status_code == 400

    def test_missing_clip_is_404(self, client: TestClient) -> None:
        assert client.get("/api/clips/nope").status_code == 404
        assert client.patch("/api/clips/nope", json={"title": "x"}).status_code == 404
        assert client.get("/api/clips/nope/crop-path").status_code == 404

    def test_crop_path_is_404_before_reframe(self, client: TestClient, job_with_clips: Job) -> None:
        # The review player treats this as "fall back to a centre crop", which
        # is what the renderer does for these clips too.
        clip_id = client.get(f"/api/jobs/{job_with_clips.id}/clips").json()[0]["id"]

        assert client.get(f"/api/clips/{clip_id}/crop-path").status_code == 404

    def test_crop_path_is_served_when_present(
        self, client: TestClient, job_with_clips: Job, autoclip_home
    ) -> None:
        from autoclip.pipeline.reframe.croppath import centre_crop
        from autoclip.pipeline.runner import JobWorkspace

        clip = client.get(f"/api/jobs/{job_with_clips.id}/clips").json()[0]
        path = centre_crop(1920, 1080, clip["duration_s"])
        path.save(JobWorkspace(job_with_clips.id).crop_path(clip["id"]))

        body = client.get(f"/api/clips/{clip['id']}/crop-path").json()

        assert body["source_width"] == 1920
        assert body["source_height"] == 1080
        assert len(body["segments"]) == 1
        # The client needs these to position the video; a missing field means a
        # silently centre-cropped preview that disagrees with the export.
        segment = body["segments"][0]
        assert {"start_s", "end_s", "width", "height", "keyframes", "fit"} <= segment.keys()

    def test_words_need_a_transcript(self, client: TestClient, job_with_clips: Job) -> None:
        # The job has clips but no transcript on disk, which is exactly the
        # state a partially-restored workspace would be in.
        clip_id = client.get(f"/api/jobs/{job_with_clips.id}/clips").json()[0]["id"]

        assert client.get(f"/api/clips/{clip_id}/words").status_code == 404


class TestProviderStatus:
    def test_invalid_provider_update_does_not_corrupt_saved_settings(self, client):
        before = client.get("/api/settings").json()
        response = client.put(
            "/api/settings",
            json={
                "whisper": {"model": "large-v3"},
                "providers": {"openai": {"model": None}},
            },
        )
        assert response.status_code == 400
        after = client.get("/api/settings")
        assert after.status_code == 200
        assert after.json()["whisper"] == before["whisper"]
        assert after.json()["providers"] == before["providers"]

    @pytest.mark.parametrize(
        "clips",
        [
            {"min_duration_s": -10, "max_duration_s": -5},
            {"max_clips": 0},
            {"max_clips": -1},
        ],
    )
    def test_invalid_clip_settings_are_rejected(self, client, clips):
        assert client.put("/api/settings", json={"clips": clips}).status_code == 400

    def test_reports_every_provider(self, client: TestClient, fake_keyring) -> None:
        statuses = client.get("/api/providers/status").json()

        assert {s["name"] for s in statuses} == {
            "anthropic",
            "openai",
            "gemini",
            "ollama",
        }

    def test_missing_key_is_reported_as_unavailable(self, client: TestClient, fake_keyring) -> None:
        statuses = {s["name"]: s for s in client.get("/api/providers/status").json()}

        assert statuses["anthropic"]["has_key"] is False
        assert statuses["anthropic"]["available"] is False

    def test_ollama_never_requires_a_key(self, client: TestClient) -> None:
        statuses = {s["name"]: s for s in client.get("/api/providers/status").json()}

        assert statuses["ollama"]["requires_key"] is False


class TestEventStream:
    def test_finished_job_streams_a_snapshot_and_closes(
        self, client: TestClient, source: Source
    ) -> None:
        job = store.create_job(Job(id=new_id(), source_id=source.id, status="done", progress=1.0))

        with client.stream("GET", f"/api/jobs/{job.id}/events") as response:
            assert response.status_code == 200
            body = "".join(response.iter_text())

        # A client opening the stream after completion must still learn the
        # final state rather than hanging on an empty connection.
        assert "snapshot" in body
        assert "done" in body

    def test_missing_job_is_404(self, client: TestClient) -> None:
        assert client.get("/api/jobs/nope/events").status_code == 404


class TestSecretsNeverLeak:
    def test_settings_response_has_no_secret_values(self, client: TestClient, fake_keyring) -> None:
        for key in ("anthropic", "openai", "gemini"):
            client.put("/api/settings/secrets", json={"key": key, "value": f"sk-{key}-DEADBEEF"})

        payload = str(client.get("/api/settings").json())

        assert "DEADBEEF" not in payload

    def test_config_file_has_no_secrets_when_keyring_works(
        self, client: TestClient, fake_keyring, autoclip_home
    ) -> None:
        client.put("/api/settings/secrets", json={"key": "anthropic", "value": "sk-DEADBEEF"})
        client.put("/api/settings", json={"whisper": {"model": "medium"}})

        from autoclip import paths

        assert "DEADBEEF" not in paths.config_path().read_text(encoding="utf-8")
        assert config.get_secret("anthropic") == "sk-DEADBEEF"
