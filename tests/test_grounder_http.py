"""HTTP grounding uses one pool per session, including after a failed request."""

from unittest.mock import Mock

import httpx
import pytest

from nano_skydive.grounder import VisualGrounder
from nano_skydive.protocol import Config


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["openai_compat", "crop_zoom"])
async def test_grounder_reuses_client_and_closes_pool(monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    streamer = Mock()
    streamer.capture_high_res.return_value.jpeg_bytes = b"frame"
    streamer.capture_crop_zoom.return_value = (b"crop", 0, 0, 1000, 1000)
    requests: list[httpx.Request] = []
    clients: list[httpx.AsyncClient] = []
    new_client = httpx.AsyncClient

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if len(requests) == 2:
            raise httpx.ReadTimeout("timed out", request=request)
        return httpx.Response(200, json={"choices": [{"message": {"content": "[100, 250]"}}]})

    def make_client(**kwargs) -> httpx.AsyncClient:
        client = new_client(transport=httpx.MockTransport(respond), **kwargs)
        clients.append(client)
        return client

    monkeypatch.setattr(httpx, "AsyncClient", make_client)
    grounder = VisualGrounder(Config(provider="openai_compat", grounder=mode), streamer)
    assert (await grounder.refine("", 0, 0)).status == "skipped"
    assert not clients
    results = [await grounder.refine("search", 10, 20) for _ in range(3)]
    assert [r.status for r in results] == ["grounded", "fallback", "grounded"]
    assert [(r.x, r.y) for r in results] == [(100, 250), (10, 20), (100, 250)]
    assert len(requests) == 3
    assert len(clients) == 1
    assert not clients[0].is_closed
    await grounder.aclose()
    await grounder.aclose()
    assert clients[0].is_closed
