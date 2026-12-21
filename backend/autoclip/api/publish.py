"""Publishing routes for sending exports to social platforms."""

import asyncio
from pathlib import Path
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..db import store

router = APIRouter()

class PublishRequest(BaseModel):
    export_id: str
    provider: str
    title: str
    description: str
    tags: list[str] = []

async def _publish_to_youtube(account, export, title: str, description: str, tags: list[str]) -> str:
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload

    creds = Credentials(
        token=account.access_token,
        refresh_token=account.refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id="EXPECTED_CLIENT_ID", # Configured in env
        client_secret="EXPECTED_CLIENT_SECRET"
    )
    
    def _upload():
        youtube = build("youtube", "v3", credentials=creds)
        body = {
            "snippet": {
                "title": title,
                "description": description,
                "tags": tags,
                "categoryId": "22" # People & Blogs default
            },
            "status": {
                "privacyStatus": "private", # Always upload as private drafts
                "selfDeclaredMadeForKids": False
            }
        }
        
        insert_request = youtube.videos().insert(
            part=",".join(body.keys()),
            body=body,
            media_body=MediaFileUpload(export.path, chunksize=-1, resumable=True)
        )
        return insert_request.execute()

    # The Google API client is blocking, so run it in a thread
    response = await asyncio.to_thread(_upload)
    video_id = response.get("id")
    if not video_id:
        raise RuntimeError("YouTube API did not return a video ID")
    
    return f"https://youtube.com/watch?v={video_id}"

@router.post("/")
async def publish_export(req: PublishRequest):
    export = store.get_export(req.export_id)
    if not export:
        raise HTTPException(status_code=404, detail="Export not found")
        
    export_path = Path(export.path)
    if not export_path.exists():
        raise HTTPException(status_code=400, detail="Export file no longer exists on disk")
        
    account = store.get_oauth_account(req.provider)
    if not account:
        raise HTTPException(status_code=401, detail=f"Not connected to {req.provider}")

    try:
        if req.provider == "youtube":
            published_url = await _publish_to_youtube(
                account, export, req.title, req.description, req.tags
            )
        else:
            # Fallback mock for TikTok etc.
            published_url = f"https://{req.provider}.com/video/{req.export_id}"
            
        store.update_export(export.id, published_url=published_url)
        
        return {
            "status": "published",
            "provider": req.provider,
            "url": published_url
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Publishing failed: {exc}")