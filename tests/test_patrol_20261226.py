"""Tests for 2026-12-26 Patrol Upgrades: Prefix KV-Cache Immutability & Event-Driven CDP DOM Settle."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import time
import urllib.parse
from typing import Any

import httpx
import pytest
from PIL import Image

from nano_skydive.actor import DesktopActor, SafetyGuard
from nano_skydive.background import BackgroundWorkspace, WorkspaceRoutedStreamer, find_local_chromium_binary
from nano_skydive.brain import OpenAICompatBrain, ToolDispatcher
from nano_skydive.frontier import RegionLens, build_cdp_await_dom_settle_js
from nano_skydive.grounder import VisualGrounder
from nano_skydive.protocol import CollabMode, Config, MonitorRect, ScreenFrame, compose_epilogue_runtime_hints
from nano_skydive.rsi import RSIEngine
from nano_skydive.screen import CoordinateMapper, ScreenStreamer


def _make_jpeg(w: int, h: int, color: tuple[int, int, int]) -> bytes:
    img = Image.new("RGB", (w, h), color)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=75)
    return buf.getvalue()


@pytest.mark.asyncio
async def test_prefix_kv_cache_immutability_across_multi_step_turns(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    guard = SafetyGuard()
    cfg = Config(
        provider="openai_compat",
        openai_model="deepseek-flash",  # uses `image_px` volatile dimension hints!
        stream_actions=True,
        dry_run=True,
        max_steps=4,
    )
    mon = MonitorRect(0, 0, 1280, 800)
    streamer = ScreenStreamer()
    frames = [
        ScreenFrame(_make_jpeg(1280, 800, (20, 30, 40)), 1280, 800, mon, time.monotonic(), 50.0),
        ScreenFrame(_make_jpeg(960, 600, (40, 60, 80)), 960, 600, mon, time.monotonic(), 35.0),
        ScreenFrame(_make_jpeg(800, 500, (80, 90, 100)), 800, 500, mon, time.monotonic(), 25.0),
    ]
    call_idx = {"frame": 0, "sse": 0}

    def fake_capture(force: bool = False) -> ScreenFrame:
        idx = min(call_idx["frame"], len(frames) - 1)
        call_idx["frame"] += 1
        return frames[idx]

    monkeypatch.setattr(streamer, "capture_stream_frame", fake_capture)
    monkeypatch.setattr(streamer, "quick_thumb", lambda: Image.new("RGB", (64, 40), (0, 0, 0)))

    rsi = RSIEngine(storage_path=tmp_path / "rsi_kv.json", enabled=True)
    rsi.record_human_barge_in(
        app_domain="excel.local",
        prev_goal="整理表格数据",
        human_correction="先按Esc快捷键关掉弹窗再编辑表格",
        interrupted_action={"tool": "click", "args": {"x": 300.0, "y": 400.0, "target": "单元格"}},
        partner_clicks=[],
        model_name="deepseek-flash",
    )
    actor = DesktopActor(CoordinateMapper(mon), guard, lambda _e: None, dry_run=True)
    grounder = VisualGrounder(cfg, streamer)
    region_lens = RegionLens()
    dispatcher = ToolDispatcher(
        actor=actor,
        grounder=grounder,
        emit_overlay=lambda _e: None,
        coord_profile="image_px",
        rsi_engine=rsi,
        model_name="deepseek-flash",
        region_lens=region_lens,
    )
    brain = OpenAICompatBrain(cfg, streamer, dispatcher, guard, lambda _e: None)

    # Simulate app domain changing between Step 0 ("chrome.local") and Step 1 ("excel.local") + RegionLens activating
    domains = iter(["chrome.local", "excel.local", "excel.local", "excel.local"])
    monkeypatch.setattr("nano_skydive.brain.detect_active_app_context", lambda _a: (next(domains, "excel.local"), "Window"))

    captured_payloads: list[list[dict[str, Any]]] = []
    sse_replies = [
        'SAY: 第一步点击表格\nACT: {"tool": "wait", "args": {"ms": 10}}\n',
        'SAY: 第二步继续处理\nACT: {"tool": "wait", "args": {"ms": 10}}\n',
        "DONE: 全部完成\n",
    ]

    async def fake_stream_sse(client, base_url, headers, messages, epoch, step_num=1, teach_coach=False):
        # Deep-snapshot messages exactly as serialized to the LLM API on each turn
        captured_payloads.append(json.loads(json.dumps(messages)))
        if step_num == 1:
            region_lens.set_region(100, 100, 850, 750, label="表格区")
        reply = sse_replies[min(call_idx["sse"], len(sse_replies) - 1)]
        call_idx["sse"] += 1
        saw_done = reply.startswith("DONE:")
        logs = [] if saw_done else [{"tool": "wait", "args": {"ms": 10}, "target": "", "result": {"status": "ok"}}]
        return logs, reply, saw_done

    monkeypatch.setattr(brain, "_stream_sse_step", fake_stream_sse)
    monkeypatch.setattr(brain, "_wait_for_ui_settle", lambda *_a, **_kw: asyncio.sleep(0))

    await brain.run_task("整理表格数据", "http://127.0.0.1:9999/v1", {}, asyncio.Event())

    assert len(captured_payloads) == 3
    m1, m2, m3 = captured_payloads

    # 1. System prompt (index 0) MUST remain 100% byte-identical even as image dimensions, RegionLens & RSI domain change!
    assert m1[0]["content"] == m2[0]["content"] == m3[0]["content"]
    assert "[RUNTIME HARNESS & MEMORY CONTEXT]" not in m1[0]["content"]

    # 2. Prefix turns [sys, u0_stripped, a0] in Step 2 MUST match Step 3's [:3] byte-for-byte (100% Prefix KV-Cache hit!)
    assert m2[:3] == m3[:3]

    # 3. Dynamic coordinate dimensions (cropped 960x600 -> 720x390), RegionLens scope, and RSI policy gene MUST live in tail user turn
    tail_text_step2 = m2[-1]["content"][0]["text"]
    assert "[RUNTIME HARNESS & MEMORY CONTEXT]" in tail_text_step2
    assert "720x390" in tail_text_step2
    assert "SPOTLIGHT REGION LENS ACTIVE (表格区)" in tail_text_step2
    assert "Esc" in tail_text_step2  # domain-scoped RSI policy gene injected on step 2


@pytest.mark.asyncio
async def test_event_driven_cdp_dom_settle_fast_path_and_fallback() -> None:
    js = build_cdp_await_dom_settle_js(quiet_ms=60, max_ms=480)
    assert "MutationObserver" in js and "__codiveInflight" in js and "requestAnimationFrame" in js

    epilogue = compose_epilogue_runtime_hints(coord_hint="GRID: 1280x800", rsi_hint="GENE: Esc", region_hint="")
    assert "GRID: 1280x800" in epilogue and "GENE: Esc" in epilogue

    guard = SafetyGuard()
    cfg = Config(provider="openai_compat", dry_run=True)

    class FastDOMStreamer:
        def __init__(self) -> None:
            self.dom_calls = 0
            self.thumb_calls = 0

        def wait_for_dom_settle(self, quiet_ms: int = 55, max_ms: int = 520) -> dict[str, Any]:
            self.dom_calls += 1
            return {"settled": True, "elapsed_ms": 12.0, "mutations": 3, "inflight": 0}

        def quick_thumb(self):
            self.thumb_calls += 1
            raise AssertionError("quick_thumb polling should be bypassed when CDP DOM settle succeeds!")

    fast_streamer = FastDOMStreamer()
    brain = OpenAICompatBrain(cfg, fast_streamer, None, guard, lambda _e: None)  # type: ignore[arg-type]
    t0 = time.monotonic()
    await brain._wait_for_ui_settle(guard.current_epoch, min_sec=0.14, max_sec=0.65, target_device="pc")
    elapsed = time.monotonic() - t0
    assert fast_streamer.dom_calls == 1
    assert fast_streamer.thumb_calls == 0
    assert elapsed < 0.10  # Zero 140ms fixed sleep when CDP event-driven settle resolves immediately!


def test_live_chromium_cdp_dom_settle_on_async_mutation() -> None:
    if not find_local_chromium_binary():
        pytest.skip("No local Chromium/Edge binary installed")

    guard = SafetyGuard()
    ws = BackgroundWorkspace(guard, lambda _e: None, dry_run=False)
    try:
        html = (
            "<!doctype html><html><body><div id='box'>init</div>"
            "<script>setTimeout(()=>{document.getElementById('box').innerText='mutated';}, 45);</script>"
            "</body></html>"
        )
        data_url = "data:text/html;charset=utf-8," + urllib.parse.quote(html)
        ws.execute("open_url", {"url": data_url})
        res = ws.wait_for_dom_settle(quiet_ms=65, max_ms=700)
        assert isinstance(res, dict)
        assert res["settled"] is True
        assert res["inflight"] == 0
        page = ws.extract_clean_page_text(max_chars=500)
        assert "mutated" in page.get("content", "")
    finally:
        ws.close()
