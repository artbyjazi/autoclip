"""OAuth routes for third-party publishing integrations."""

from fastapi import APIRouter, HTTPException, Request, Depends
from fastapi.responses import RedirectResponse

from ..db import store
from ..db.models import OAuthAccount, utcnow
import uuid

router = APIRouter()

# Placeholder implementations for OAuth flows
@router.get("/{provider}/login")
async def login(provider: str):
    if provider not in ["youtube", "tiktok"]:
        raise HTTPException(status_code=400, detail="Unsupported provider")
    
    # In a real app, this would build the provider's OAuth URL and redirect
    return RedirectResponse(url=f"/api/oauth/{provider}/callback?code=mock_auth_code")

@router.get("/{provider}/callback")
async def callback(provider: str, code: str):
    if provider not in ["youtube", "tiktok"]:
        raise HTTPException(status_code=400, detail="Unsupported provider")

    # Mock token exchange
    account = OAuthAccount(
        id=uuid.uuid4().hex[:16],
        provider=provider,
        access_token=f"mock_access_token_{code}",
        refresh_token="mock_refresh_token",
        username=f"{provider}_user"
    )
    store.upsert_oauth_account(account)
    
    return {"status": "success", "provider": provider, "username": account.username}

@router.delete("/{provider}")
async def disconnect(provider: str):
    store.delete_oauth_account(provider)
    return {"status": "disconnected"}

@router.get("/{provider}/status")
async def status(provider: str):
    account = store.get_oauth_account(provider)
    if not account:
        return {"connected": False}
    return {
        "connected": True,
        "username": account.username,
        "updated_at": account.updated_at
    }