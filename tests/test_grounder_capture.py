"""Grounding must leave the session loop free to process interruptions."""

import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from nano_skydive.grounder import VisualGrounder
from nano_skydive.protocol import Config


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["openai_compat", "crop_zoom"])
@pytest.mark.parametrize("cancel", [False, True])
async def test_interruptible_grounding_capture(mode: str, cancel: bool) -> None:
    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    release = threading.Event()

    def capture(*args, **kwargs):
        loop.call_soon_threadsafe(started.set)
        if not release.wait(timeout=2):
            raise TimeoutError("The event loop did not run during capture")
        if mode == "crop_zoom":
            return b"crop", 200, 100, 600, 500
        return SimpleNamespace(jpeg_bytes=b"frame")

    streamer = Mock(capture_high_res=capture, capture_crop_zoom=capture)
    grounder = VisualGrounder(Config(provider="openai_compat", grounder=mode), streamer)
    query = AsyncMock(return_value=(500, 250))
    grounder._query_openai_compat = query
    task = asyncio.create_task(grounder.refine("search", 400, 300))
    try:
        await asyncio.wait_for(started.wait(), timeout=3)
        assert not task.done(), "The session loop was blocked until capture finished"
        if cancel:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            query.assert_not_awaited()
            return
    finally:
        release.set()

    result = await task
    assert result.status == "grounded"
    if mode == "crop_zoom":
        query.assert_awaited_once_with(b"crop", "search")
        assert (result.x, result.y) == (400, 200)
    else:
        query.assert_awaited_once_with(b"frame", "search")
        assert (result.x, result.y) == (500, 250)
