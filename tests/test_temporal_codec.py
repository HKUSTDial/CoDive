"""Tests & Quantitative Benchmarks for CoDive v0.5 Video-Codec CUA Architecture:
1. `TemporalFrameCodec`: I-Frame (`0x11`) + P-Frame Dirty-Macroblock (`0x14`) encoding, decoding, and >75% bandwidth reduction.
2. `VisualDeltaFocuser`: Foveated background compression + `[Δ P-FRAME VISUAL DIFF]` ROI zoom without coordinate shift.
3. `SpeculativeResidualExecutor`: Predictive multi-action chains + <4ms P-frame residual braking on surprise popups or dead clicks.
"""

from __future__ import annotations

import io
from typing import Any

import httpx
import numpy as np
import pytest
from PIL import Image, ImageDraw

from codive.temporal_codec import (
    SDP_FRAME_SCREEN_DELTA,
    SDP_FRAME_SCREEN_JPEG,
    SpeculativeResidualExecutor,
    TemporalFrameCodec,
    VisualDeltaFocuser,
)
from nano_skydive.actor import DesktopActor, SafetyGuard
from nano_skydive.brain import OpenAICompatBrain, ToolDispatcher
from nano_skydive.grounder import VisualGrounder
from nano_skydive.protocol import AgentState, Config, MonitorRect, OverlayEvent
from nano_skydive.screen import CoordinateMapper, ScreenStreamer


def _make_rich_desktop_pil(w: int = 1280, h: int = 800) -> Image.Image:
    """Synthesize a texture-rich desktop workspace (grid, cards, table rows) realistic for JPEG entropy testing."""
    rng = np.random.default_rng(42)
    base = rng.integers(18, 48, size=(h, w, 3), dtype=np.uint8)
    img = Image.fromarray(base, mode="RGB")
    draw = ImageDraw.Draw(img)
    for row in range(18):
        y = 80 + row * 36
        draw.rectangle((60, y, 1220, y + 28), outline=(75, 95, 130), width=1)
        for col in range(6):
            x = 80 + col * 185
            draw.text((x, y + 7), f"Cell-{row:02d}-{col} $294.{row}", fill=(210, 220, 235))
    return img


def test_temporal_frame_codec_ip_frame_roundtrip_and_bandwidth_savings() -> None:
    codec = TemporalFrameCodec(gop_size=16, jpeg_quality=82)
    base = _make_rich_desktop_pil(1280, 800)

    # Frame 0 -> I-Frame (0x11)
    pkt0 = codec.encode(base)
    assert pkt0 is not None and pkt0.is_keyframe is True and pkt0.frame_type == SDP_FRAME_SCREEN_JPEG
    decoded = TemporalFrameCodec.decode_to_pil(None, pkt0.frame_type, pkt0.width, pkt0.height, pkt0.payload)
    assert decoded is not None and decoded.size == (1280, 800)

    # Frame 1 (identical) -> skipped (0 bytes!)
    assert codec.encode(base) is None
    assert codec.skipped_frames == 1

    # Frames 2..9 -> localized edits & popup menu updates -> P-Frames (0x14)!
    cur = base.copy()
    for step in range(1, 9):
        cur = cur.copy()
        d = ImageDraw.Draw(cur)
        # Update a localized 220x90 dropdown/input box
        d.rectangle((420, 180, 640, 270), fill=(14, 116, 144), outline=(100, 210, 255), width=2)
        d.text((436, 212), f"Typing query step {step}...", fill=(255, 255, 255))
        pkt = codec.encode(cur)
        assert pkt is not None
        assert pkt.is_keyframe is False
        assert pkt.frame_type == SDP_FRAME_SCREEN_DELTA
        assert pkt.dirty_area_ratio < 0.20
        decoded = TemporalFrameCodec.decode_to_pil(decoded, pkt.frame_type, pkt.width, pkt.height, pkt.payload)
        assert decoded is not None

    # Verify decoded canvas matches a fresh full-frame JPEG I-frame almost identically (<1.0 pixel difference!)
    ref_buf = io.BytesIO()
    cur.save(ref_buf, format="JPEG", quality=82)
    cur_iframe_pil = Image.open(io.BytesIO(ref_buf.getvalue())).convert("RGB")
    drift_vs_iframe = float(
        np.mean(np.abs(np.asarray(decoded, dtype=np.float32) - np.asarray(cur_iframe_pil, dtype=np.float32)))
    )
    assert drift_vs_iframe < 1.0, f"Decoded P-frame drift vs fresh I-frame too high: {drift_vs_iframe:.3f}"
    assert codec.i_frames == 1 and codec.p_frames == 8
    assert codec.bandwidth_saved_pct >= 75.0, f"Expected >=75% bandwidth saved, got {codec.bandwidth_saved_pct}%"


def test_visual_delta_focuser_foveated_compression_and_delta_zoom_preserve_resolution() -> None:
    focuser = VisualDeltaFocuser()
    f0 = _make_rich_desktop_pil(1280, 800)
    b0 = io.BytesIO()
    f0.save(b0, format="JPEG", quality=85)
    pkg0 = focuser.process_step_frame(b0.getvalue(), step_index=0, quality=85)
    assert pkg0.delta_zoom_jpeg is None

    # Step 1: A compact 200x110 dropdown menu pops up at x=640..840 (norm 500..656), y=160..270 (norm 200..337)
    f1 = f0.copy()
    d1 = ImageDraw.Draw(f1)
    d1.rectangle((640, 160, 840, 270), fill=(25, 35, 58), outline=(56, 189, 248), width=3)
    d1.text((660, 200), "Export as Bar Chart", fill=(255, 255, 255))
    b1 = io.BytesIO()
    f1.save(b1, format="JPEG", quality=85)

    pkg1 = focuser.process_step_frame(b1.getvalue(), step_index=1, quality=85)
    out_im = Image.open(io.BytesIO(pkg1.primary_jpeg))
    # Crucial invariant: 0px coordinate distortion — primary image keeps exact 1280x800 dimensions!
    assert out_im.size == (1280, 800)
    # Foveated smoothing on static 94% background cuts JPEG size significantly
    assert pkg1.bytes_after < pkg1.bytes_before
    # High-res P-frame delta closeup + prompt bounding-box hint generated
    assert pkg1.delta_zoom_jpeg is not None
    assert "[Δ P-FRAME VISUAL DIFF]" in pkg1.prompt_note
    assert pkg1.union_norm_box is not None
    nx1, ny1, nx2, ny2 = pkg1.union_norm_box
    assert 440 <= nx1 <= 530 and 630 <= nx2 <= 720
    assert 150 <= ny1 <= 230 and 310 <= ny2 <= 435


def test_speculative_residual_executor_allows_clean_chain_and_brakes_on_popup_or_dead_click() -> None:
    pre = np.zeros((40, 64, 3), dtype=np.float32)

    # 1) Clean local focus / typing edit (only 2 blocks changed) -> allow chain to continue at 0ms wait!
    post_local = pre.copy()
    post_local[8:14, 20:32, :] = 45.0
    v_ok = SpeculativeResidualExecutor.evaluate_residual(
        "click",
        {"x": 450, "y": 240, "target": "search input box"},
        {"tool": "type_text", "args": {"text": "CoDive"}},
        pre,
        post_local,
        {"status": "ok", "verified_change": True},
    )
    assert v_ok.allow_continue_chain is True

    # 2) Unexpected giant modal popup hijacks center screen after clicking input -> SLAM BRAKES!
    post_modal = pre.copy()
    post_modal[8:34, 12:52, :] = 180.0
    v_modal = SpeculativeResidualExecutor.evaluate_residual(
        "click",
        {"x": 450, "y": 240, "target": "search input box"},
        {"tool": "type_text", "args": {"text": "CoDive", "press_enter": True}},
        pre,
        post_modal,
        {"status": "ok", "verified_change": True},
    )
    assert v_modal.allow_continue_chain is False
    assert v_modal.anomaly_kind == "unexpected_popup_residual"

    # 3) Prerequisite menu button click produced ZERO visual change before submenu click -> SLAM BRAKES!
    v_dead = SpeculativeResidualExecutor.evaluate_residual(
        "click",
        {"x": 820, "y": 80, "target": "File Menu"},
        {"tool": "click", "args": {"x": 820, "y": 160, "target": "Export PDF Submenu"}},
        pre,
        pre.copy(),
        {"status": "ok", "verified_change": False},
    )
    assert v_dead.allow_continue_chain is False
    assert v_dead.anomaly_kind == "dead_prerequisite_click"


@pytest.mark.asyncio
async def test_sse_predictive_chain_aborts_speculative_tail_when_modal_residual_spikes() -> None:
    events: list[OverlayEvent] = []
    guard = SafetyGuard()
    guard.set_state(AgentState.WATCHING)
    executed_tools: list[str] = []

    actor = DesktopActor(
        mapper=CoordinateMapper(MonitorRect(0, 0, 1280, 800)),
        guard=guard,
        emit_overlay=events.append,
        dry_run=True,
    )
    orig_exec = actor.execute

    thumb_state = [np.zeros((40, 64, 3), dtype=np.float32)]

    def tracked_exec(name: str, args: dict[str, Any], epoch: Any = None) -> dict[str, Any]:
        executed_tools.append(name)
        res = orig_exec(name, args, epoch)
        # Simulate an unexpected giant login modal popping up across the center right after step 1!
        spiked = np.zeros((40, 64, 3), dtype=np.float32)
        spiked[6:35, 10:54, :] = 210.0
        thumb_state[0] = spiked
        return res

    actor.execute = tracked_exec  # type: ignore[method-assign]
    streamer = ScreenStreamer()
    streamer.quick_thumb = lambda: thumb_state[0].copy()  # type: ignore[method-assign]

    cfg = Config(provider="openai_compat", openai_api_key="sk-test", dry_run=True, speculative_actions=True)
    disp = ToolDispatcher(actor=actor, grounder=VisualGrounder(cfg, streamer), emit_overlay=events.append)
    brain = OpenAICompatBrain(cfg, streamer, disp, guard, events.append)

    sse_body = (
        'data: {"choices":[{"delta":{"content":"SAY: Focusing search and submitting.\\n"}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"ACT: {\\"tool\\":\\"click\\",\\"x\\":400,\\"y\\":200,\\"target\\":\\"search input\\"}\\n"}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"ACT: {\\"tool\\":\\"type_text\\",\\"text\\":\\"secret\\",\\"press_enter\\":true}\\n"}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"DONE: Submitted search.\\n"}}]}\n\n'
        "data: [DONE]\n\n"
    )

    def mock_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=sse_body.encode("utf-8"), headers={"content-type": "text/event-stream"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(mock_handler)) as client:
        logs, _, saw_done = await brain._stream_sse_step(
            client, "https://mock.local/v1", {}, [{"role": "user", "content": "test"}], guard.current_epoch
        )

    # Step 1 (`click`) ran, saw the unexpected modal popup residual, and aborted `type_text` + suppressed `DONE:`!
    assert executed_tools == ["click"]
    assert saw_done is False
    assert logs[0]["result"]["residual_brake"] == "unexpected_popup_residual"
    assert logs[0]["result"]["speculative_dropped"] == ["type_text"]
