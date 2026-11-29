"""Campaign profile API."""

import asyncio

from fastapi import APIRouter, HTTPException

from ..campaigns import PRESETS, Campaign, selection_guidance
from ..db import store
from ..db.models import new_id
from ..providers.base import load_prompt

router = APIRouter(prefix="/api/campaigns", tags=["campaigns"])


@router.get("/presets")
async def presets() -> dict[str, str]:
    return PRESETS


@router.post("/preview")
async def preview_draft(profile: Campaign) -> dict[str, str]:
    return {"core": load_prompt("highlight_v2"), "selection_guidance": selection_guidance(profile)}


@router.get("")
async def list_campaigns() -> list[dict]:
    return await asyncio.to_thread(store.list_campaigns)


@router.post("", status_code=201)
async def create_campaign(profile: Campaign) -> dict:
    return await asyncio.to_thread(store.put_campaign, new_id(), profile.model_dump())


@router.get("/{campaign_id}")
async def get_campaign(campaign_id: str) -> dict:
    campaign = await asyncio.to_thread(store.get_campaign, campaign_id)
    if campaign is None:
        raise HTTPException(status_code=404, detail="Campaign not found.")
    return campaign


@router.put("/{campaign_id}")
async def update_campaign(campaign_id: str, profile: Campaign) -> dict:
    await get_campaign(campaign_id)
    return await asyncio.to_thread(store.put_campaign, campaign_id, profile.model_dump())


@router.get("/{campaign_id}/preview")
async def preview_campaign(campaign_id: str) -> dict[str, str]:
    profile = Campaign.model_validate(await get_campaign(campaign_id))
    return {"selection_guidance": selection_guidance(profile)}
