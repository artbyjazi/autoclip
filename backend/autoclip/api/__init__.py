"""REST API routers."""

from __future__ import annotations

from fastapi import APIRouter

from . import clips, jobs, settings, sources, oauth, publish

__all__ = ["api_router"]

api_router = APIRouter()
api_router.include_router(sources.router)
api_router.include_router(jobs.router)
api_router.include_router(clips.router)
api_router.include_router(settings.router)
api_router.include_router(oauth.router, prefix="/oauth", tags=["oauth"])
api_router.include_router(publish.router, prefix="/publish", tags=["publish"])
