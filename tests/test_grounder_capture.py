"""Grounding must leave the session loop free to process interruptions."""

import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from nano_skydive.actor import SafetyGuard
from nano_skydive.brain import ToolDispatcher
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


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["openai_compat", "crop_zoom"])
@pytest.mark.parametrize("queued", [True, False])
async def test_voice_override_discards_stale_capture(
    monkeypatch: pytest.MonkeyPatch, mode: str, queued: bool
) -> None:
    # Live barge-in changes the epoch without cancelling the tool task.
    actor = Mock(guard=SafetyGuard())
    streamer = Mock()
    grounder = VisualGrounder(Config(provider="openai_compat", grounder=mode), streamer)
    query = AsyncMock(return_value=(500, 250))
    grounder._query_openai_compat = query
    dispatch = ToolDispatcher(actor, grounder, Mock())
    to_thread = asyncio.to_thread

    async def delayed_worker(fn, *args, **kwargs):
        if queued:
            actor.guard.interrupt("Voice barge-in")
        return await to_thread(fn, *args, **kwargs)

    def capture(*args, **kwargs):
        if not queued:
            actor.guard.interrupt("Voice barge-in")
        if mode == "crop_zoom":
            return b"crop", 200, 100, 600, 500
        return SimpleNamespace(jpeg_bytes=b"frame")

    monkeypatch.setattr(asyncio, "to_thread", delayed_worker)
    streamer.capture_high_res.side_effect = streamer.capture_crop_zoom.side_effect = capture
    result = await dispatch.dispatch("click", {"target": "search", "x": 400, "y": 300})
    query.assert_not_awaited()
    assert len(streamer.mock_calls) == (0 if queued else 1)
    actor.execute.assert_not_called()
    assert result["status"] == "interrupted"
