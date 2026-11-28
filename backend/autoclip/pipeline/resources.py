"""One process-wide resource gate for pipelines, renders and dependent edits."""

from __future__ import annotations

import asyncio
import threading
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from functools import wraps
from inspect import signature


class PipelineCancelled(RuntimeError):
    """Cooperative cancellation shared by pipeline stages."""


_gate = threading.Lock()
_owned = ContextVar("autoclip_resource_owned", default=False)


@asynccontextmanager
async def async_resources(cancelled=lambda: False):
    if _owned.get():
        yield
        return
    while not _gate.acquire(blocking=False):
        if cancelled():
            raise PipelineCancelled("Job cancelled while waiting for resources.")
        await asyncio.sleep(0.1)
    token = _owned.set(True)
    try:
        if cancelled():
            raise PipelineCancelled("Job cancelled.")
        yield
    finally:
        _owned.reset(token)
        _gate.release()


@contextmanager
def resources(cancelled=lambda: False):
    if _owned.get():
        yield
        return
    while not _gate.acquire(timeout=0.1):
        if cancelled():
            raise PipelineCancelled("Render cancelled while waiting for resources.")
    token = _owned.set(True)
    try:
        if cancelled():
            raise PipelineCancelled("Render cancelled.")
        yield
    finally:
        _owned.reset(token)
        _gate.release()


def serialized(function):
    """Serialize API mutations before reading their dependent snapshots."""

    @wraps(function)
    async def wrapped(*args, **kwargs):
        async with async_resources():
            task = asyncio.create_task(function(*args, **kwargs))
            try:
                return await asyncio.shield(task)
            except asyncio.CancelledError:
                # A disconnected HTTP client must not release the gate while
                # its to_thread renderer still owns GPU resources.
                try:
                    await task
                finally:
                    raise

    wrapped.__signature__ = signature(function, eval_str=True)
    return wrapped
