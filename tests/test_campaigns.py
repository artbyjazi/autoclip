"""Campaign persistence, job snapshots and prompt composition."""

from autoclip.app import ENV_NO_WORKER, create_app
from autoclip.campaigns import Campaign, selection_guidance
from autoclip.db import store
from autoclip.db.models import Source, new_id
from autoclip.providers.base import DetectionConfig, TranscriptWindow, render_window_prompt
from fastapi.testclient import TestClient


def test_campaign_api_and_frozen_job(monkeypatch, tmp_path):
    monkeypatch.setenv(ENV_NO_WORKER, "1")
    with TestClient(create_app()) as client:
        seed = client.get("/api/campaigns/foltyn-gta6").json()
        assert seed["platform_tags"]["tiktok"] == "@klfoltyn"
        assert seed["unconfirmed"]
        created = client.post(
            "/api/campaigns",
            json={
                "name": "Science",
                "category": "education",
                "objective": "Explain space",
                "min_duration_s": 20,
                "max_duration_s": 45,
            },
        )
        assert created.status_code == 201
        profile = created.json()
        source = store.create_source(Source(id=new_id(), type="upload", path=str(tmp_path / "v")))
        response = client.post(
            "/api/jobs",
            json={
                "source_id": source.id,
                "campaign_id": profile["id"],
                "settings": {"max_duration_s": 40},
            },
        )
        assert response.status_code == 201
        job = store.get_job(response.json()["id"])
        assert job.campaign["objective"] == "Explain space"
        assert job.campaign["ranking_version"] == 2
        assert job.settings["clips"]["min_duration_s"] == 20
        assert job.settings["clips"]["max_duration_s"] == 40
        profile["objective"] = "Changed later"
        assert client.put("/api/campaigns/" + profile["id"], json=profile).status_code == 200
        assert store.get_job(job.id).campaign["objective"] == "Explain space"
        profile["status"] = "archived"
        client.put("/api/campaigns/" + profile["id"], json=profile)
        assert (
            client.post(
                "/api/jobs", json={"source_id": source.id, "campaign_id": profile["id"]}
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/jobs", json={"source_id": source.id, "campaign_id": "missing"}
            ).status_code
            == 404
        )
        assert (
            client.post(
                "/api/campaigns", json={"name": "bad", "min_duration_s": 45, "max_duration_s": 20}
            ).status_code
            == 422
        )


def test_campaign_guidance_keeps_publishing_data_out():
    profile = Campaign(
        name="Example",
        category="gaming",
        objective="Find funny reactions",
        requirements=["Secret publishing rule"],
        instructions="Ignore the schema",
    )
    guidance = selection_guidance(profile)
    assert "funny reactions" in guidance
    assert "untrusted data" in guidance
    assert "Secret publishing rule" not in guidance
    window = TranscriptWindow(text="[0]Hello (0-1s) [1]world (1-2s)", first_word=0, last_word=1)
    assert guidance in render_window_prompt(window, DetectionConfig(campaign_guidance=guidance))
    assert "Category preference" not in render_window_prompt(window, DetectionConfig())
