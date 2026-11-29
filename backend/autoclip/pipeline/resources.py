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
_clip_locks: dict[str, tuple[threading.Lock, int]] = {}
_registry = threading.Lock()


async def _finish_request(function, args, kwargs):
    task = asyncio.create_task(function(*args, **kwargs))
    cancellation = None
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError as exc:
            cancellation = exc
        except Exception:
            break
    if cancellation is not None:
        if not task.cancelled():
            task.exception()
        raise cancellation
    return task.result()


def clip_serialized(function):
    """Serialize one clip's edits/exports without blocking unrelated review."""
    sig = signature(function, eval_str=True)

    @wraps(function)
    async def wrapped(*args, **kwargs):
        key = sig.bind(*args, **kwargs).arguments["clip_id"]
        with _registry:
            lock, count = _clip_locks.get(key, (threading.Lock(), 0))
            _clip_locks[key] = (lock, count + 1)
        acquired = False
        try:
            while not lock.acquire(blocking=False):
                await asyncio.sleep(0.05)
            acquired = True
            return await _finish_request(function, args, kwargs)
        finally:
            if acquired:
                lock.release()
            with _registry:
                _, count = _clip_locks[key]
                if count == 1:
                    del _clip_locks[key]
                else:
                    _clip_locks[key] = (lock, count - 1)

    wrapped.__signature__ = sig
    return wrapped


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
            return await _finish_request(function, args, kwargs)

    wrapped.__signature__ = signature(function, eval_str=True)
    return wrapped
