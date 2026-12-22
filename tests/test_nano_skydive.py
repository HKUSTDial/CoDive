"""Comprehensive unit & adversarial regression tests covering all P0, P1, and P2 guarantees."""

from __future__ import annotations

import asyncio
import json
import math
import sys
import threading
import time
from typing import Any

import httpx
import numpy as np
import pytest
from pynput import keyboard

from nano_skydive.actor import DesktopActor, SafetyGuard, _type_char_cross_platform
from nano_skydive.brain import (
    ActionStreamParser,
    DemoBrain,
    GeminiLiveBrain,
    OpenAIRealtimeBrain,
    ToolDispatcher,
    _handle_runtime_command,
    _stdin_line_reader,
    build_openai_realtime_session_update,
)
from nano_skydive.grounder import GroundingResult, VisualGrounder, parse_grounded_xy
from nano_skydive.main import load_config
from nano_skydive.protocol import TOOL_SCHEMAS, AgentState, CollabMode, Config, MonitorRect, OverlayEvent
from nano_skydive.screen import CoordinateMapper, ScreenStreamer


def test_coordinate_mapper_roundtrip_and_multimonitor() -> None:
    mapper = CoordinateMapper(MonitorRect(left=-1920, top=100, width=1920, height=1080))
    assert mapper.to_screen(0, 0) == (-1920, 100)
    assert mapper.to_screen(1000, 1000) == (-1, 1179)
    assert mapper.to_monitor_local(0, 0) == (0, 0)
    sx, sy = mapper.to_screen(375.0, 625.0)
    nx, ny = mapper.to_norm(sx, sy)
    assert abs(nx - 375.0) < 1.0 and abs(ny - 625.0) < 1.0
    assert mapper.to_screen(-50, 1500) == (-1920, 1179)


def test_parse_grounded_xy_formats() -> None:
    assert parse_grounded_xy('{"found": true, "x": 842.5, "y": 115}') == (842.5, 115.0)
    assert parse_grounded_xy('{"found": false}') is None
    assert parse_grounded_xy("```json\n{\"x\": 512, \"y\": 48}\n```") == (512.0, 48.0)
    assert parse_grounded_xy("Coordinates: [250, 750]") == (250.0, 750.0)
    assert parse_grounded_xy('{"x": 1500, "y": 20}') is None


def test_p0_1_mid_drag_emergency_stop_halts_immediately() -> None:
    """P0-1: Double-Esc mid-drag MUST abort immediately (<100px moved, not 400px+) and release button."""
    positions: list[tuple[int, int]] = []
    released: list[bool] = []

    class FakeMouse:
        def __init__(self) -> None:
            self._pos = (0, 0)

        @property
        def position(self) -> tuple[int, int]:
            return self._pos

        @position.setter
        def position(self, xy: tuple[int, int]) -> None:
            self._pos = xy
            positions.append(xy)

        def press(self, btn: Any) -> None:
            pass

        def release(self, btn: Any) -> None:
            released.append(True)

    mapper = CoordinateMapper(MonitorRect(0, 0, 2000, 1000))
    guard = SafetyGuard()
    guard.set_state(AgentState.WATCHING)
    actor = DesktopActor(mapper=mapper, guard=guard, emit_overlay=lambda _: None, dry_run=False)
    actor._mouse = FakeMouse()  # type: ignore[assignment]

    out: list[dict[str, Any]] = []
    t = threading.Thread(target=lambda: out.append(actor.execute("drag", {"x1": 50, "y1": 50, "x2": 950, "y2": 950, "duration_ms": 1200})))
    t0 = time.monotonic()
    t.start()
    time.sleep(0.06)
    guard._on_key_press(keyboard.Key.esc)
    time.sleep(0.02)
    guard._on_key_press(keyboard.Key.esc)
    t.join(timeout=0.5)
    elapsed = time.monotonic() - t0

    assert guard.state == AgentState.STOPPED
    assert elapsed < 0.35, f"Drag took too long to abort: {elapsed:.2f}s"
    assert out and out[0]["status"] == "interrupted"
    assert released == [True], "Mouse button must be released in finally block"
    if len(positions) >= 2:
        moved_px = math.hypot(positions[-1][0] - positions[0][0], positions[-1][1] - positions[0][1])
        assert moved_px < 220, f"Cursor moved {moved_px:.1f}px after drag started (expected immediate halt)"


def test_p0_1_mid_wait_aborts_on_interrupt() -> None:
    mapper = CoordinateMapper(MonitorRect(0, 0, 1920, 1080))
    guard = SafetyGuard()
    guard.set_state(AgentState.WATCHING)
    actor = DesktopActor(mapper=mapper, guard=guard, emit_overlay=lambda _: None, dry_run=True)

    res_holder: list[dict[str, Any]] = []
    th = threading.Thread(target=lambda: res_holder.append(actor.execute("wait", {"ms": 3000})))
    t0 = time.monotonic()
    th.start()
    time.sleep(0.05)
    guard.interrupt("User modified voice command")
    th.join(timeout=0.5)
    assert (time.monotonic() - t0) < 0.30
    assert res_holder[0]["status"] == "interrupted"


def test_p0_2_f9_pause_cannot_be_unlocked_by_guidance_tools() -> None:
    """P0-2: Calling point_at, highlight_box, or clear_annotations MUST NOT unlock F9 PAUSED state."""
    events: list[OverlayEvent] = []
    mapper = CoordinateMapper(MonitorRect(0, 0, 1920, 1080))
    guard = SafetyGuard()
    guard.set_state(AgentState.WATCHING)
    actor = DesktopActor(mapper=mapper, guard=guard, emit_overlay=events.append, dry_run=True)

    # User presses F9 to pause
    guard._on_key_press(keyboard.Key.f9)
    assert guard.state == AgentState.PAUSED

    # Model calls guidance tools while paused
    actor.execute("point_at", {"x": 300, "y": 300, "label": "Look"})
    assert guard.state == AgentState.PAUSED
    actor.execute("highlight_box", {"x1": 100, "y1": 100, "x2": 400, "y2": 400, "label": "Box"})
    assert guard.state == AgentState.PAUSED
    actor.execute("clear_annotations", {})
    assert guard.state == AgentState.PAUSED

    # Model attempts a click afterwards — MUST still be blocked!
    blocked_res = actor.execute("click", {"x": 300, "y": 300})
    assert blocked_res["status"] == "blocked"
    assert guard.state == AgentState.PAUSED

    # Only explicit human F9 press unlocks PAUSED
    guard._on_key_press(keyboard.Key.f9)
    assert guard.state == AgentState.WATCHING
    ok_res = actor.execute("click", {"x": 300, "y": 300})
    assert ok_res["status"] == "ok"


def test_p0_3_mock_provider_always_enforces_dry_run() -> None:
    """P0-3: `--provider mock` without `--demo` or `--dry-run` MUST still enforce dry_run=True."""
    cfg_cli, _ = load_config(["--provider", "mock"])
    assert cfg_cli.dry_run is True
    cfg_direct = Config(provider="mock", dry_run=False)
    assert cfg_direct.dry_run is True


def test_p0_4_openai_realtime_ga_schema_and_gemini_text_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """P0-4: OpenAI defaults to GA `gpt-realtime` nested schema; Gemini `--text-only` avoids audio-only Live trap."""
    monkeypatch.delenv("NANO_SKYDIVE_OPENAI_MODEL", raising=False)
    monkeypatch.delenv("NANO_SKYDIVE_GEMINI_MODEL", raising=False)
    monkeypatch.delenv("NANO_SKYDIVE_GEMINI_TEXT_MODEL", raising=False)
    cfg = Config()
    assert cfg.openai_model == "gpt-realtime"
    ga_payload = build_openai_realtime_session_update(cfg)
    sess = ga_payload["session"]
    assert sess["type"] == "realtime"
    assert sess["output_modalities"] == ["audio"]
    assert sess["audio"]["input"]["turn_detection"]["type"] == "server_vad"

    cfg_text, _ = load_config(["--provider", "gemini", "--text-only"])
    assert cfg_text.voice_enabled is False
    assert "native-audio" in cfg_text.gemini_model
    assert cfg_text.gemini_text_model == "gemini-2.5-flash"


def test_p1_1_cjk_chinese_input_10x_stress_no_dropped_or_corrupted_chars() -> None:
    """P1-1: 10x consecutive CJK '数据智能体' typing stress test verifying X11 sync & character fidelity."""
    target_phrase = "数据智能体"
    for _ in range(10):
        sync_calls: list[str] = []
        delivered: list[str] = []

        class FakeXDisplay:
            def sync(self) -> None:
                sync_calls.append("sync")

        class FakeX11Keyboard:
            def __init__(self) -> None:
                self._display = FakeXDisplay()
                self._active_sym = ""

            def press(self, ch: str) -> None:
                self._active_sym = ch

            def release(self, ch: str) -> None:
                assert self._active_sym == ch
                delivered.append(self._active_sym)

        fake_kb = FakeX11Keyboard()
        orig_plat = sys.platform
        try:
            # Exercise the Linux X11/Xvfb codepath directly on any OS
            sys.platform = "linux"
            for ch in target_phrase:
                _type_char_cross_platform(fake_kb, ch)  # type: ignore[arg-type]
        finally:
            sys.platform = orig_plat

        assert "".join(delivered) == "数据智能体"
        assert len(sync_calls) == len(target_phrase) * 3


@pytest.mark.asyncio
async def test_p1_2_grounder_timeout_and_failure_never_claim_grounded() -> None:
    """P1-2: Grounder timeout/failure MUST distinguish fallback vs failed and NEVER emit 'Grounded:'."""
    events: list[OverlayEvent] = []
    mapper = CoordinateMapper(MonitorRect(0, 0, 1920, 1080))
    guard = SafetyGuard()
    guard.set_state(AgentState.WATCHING)
    actor = DesktopActor(mapper=mapper, guard=guard, emit_overlay=events.append, dry_run=True)
    streamer = ScreenStreamer()

    # Case 1: Timeout -> fallback (non-strict)
    cfg_fb = Config(grounder="openai_compat", grounder_strict=False, dry_run=True)
    grounder_fb = VisualGrounder(cfg_fb, streamer)

    async def timeout_query(jpeg_bytes: bytes, target: str):
        raise httpx.ReadTimeout("timed out")

    grounder_fb._query_openai_compat = timeout_query  # type: ignore[method-assign]
    disp_fb = ToolDispatcher(actor=actor, grounder=grounder_fb, emit_overlay=events.append)
    res_fb = await disp_fb.dispatch("click", {"x": 400, "y": 500, "target": "Submit"})
    assert res_fb["status"] == "ok"
    assert res_fb["grounding"] == "fallback"
    toasts = [e.payload.get("text", "") for e in events if e.kind == "toast"]
    assert any("fallback" in t.lower() for t in toasts)
    assert not any(t.startswith("Grounded:") for t in toasts)

    # Case 2: Strict mode -> aborts click cleanly with status='grounding_failed'
    events.clear()
    cfg_strict = Config(grounder="openai_compat", grounder_strict=True, dry_run=True)
    grounder_st = VisualGrounder(cfg_strict, streamer)
    grounder_st._query_openai_compat = timeout_query  # type: ignore[method-assign]
    disp_st = ToolDispatcher(actor=actor, grounder=grounder_st, emit_overlay=events.append)
    res_st = await disp_st.dispatch("click", {"x": 400, "y": 500, "target": "Submit"})
    assert res_st["status"] == "grounding_failed"
    assert not any(e.kind == "ripple" for e in events)


@pytest.mark.asyncio
async def test_p1_3_full_duplex_barge_in_during_350ms_tool_call() -> None:
    """P1-3: User barge-in 30ms into a 350ms tool call MUST be processed in <100ms (not blocked 350ms!)."""
    streamer = ScreenStreamer()
    mapper = CoordinateMapper(streamer.monitor_rect)
    guard = SafetyGuard()
    guard.set_state(AgentState.WATCHING)
    actor = DesktopActor(mapper=mapper, guard=guard, emit_overlay=lambda _: None, dry_run=True)
    cfg = Config(provider="openai", openai_api_key="sk-test", voice_enabled=False, dry_run=True)
    dispatcher = ToolDispatcher(actor=actor, grounder=VisualGrounder(cfg, streamer), emit_overlay=lambda _: None)
    brain = OpenAIRealtimeBrain(cfg, streamer, dispatcher, guard, lambda _: None)

    sent_events: list[dict[str, Any]] = []
    barge_in_processed_at: list[float] = []
    stop_ev = asyncio.Event()

    class FakeWS:
        def __init__(self) -> None:
            self._q: asyncio.Queue[str] = asyncio.Queue()

        async def send(self, data: str) -> None:
            obj = json.loads(data)
            sent_events.append(obj)
            if obj.get("type") == "response.cancel":
                barge_in_processed_at.append(time.monotonic())

        def __aiter__(self):
            return self

        async def __anext__(self) -> str:
            item = await self._q.get()
            if item == "EOF":
                stop_ev.set()
                raise StopAsyncIteration
            return item

    ws = FakeWS()
    recv_task = asyncio.create_task(brain._recv_loop(ws, stop_ev))

    t0 = time.monotonic()
    # Trigger a 400ms wait tool call
    await ws._q.put(json.dumps({
        "type": "response.function_call_arguments.done",
        "name": "wait",
        "call_id": "call_1",
        "arguments": json.dumps({"ms": 400}),
    }))
    await asyncio.sleep(0.03)
    # User barges in 30ms later while the 400ms tool is still running!
    t_barge = time.monotonic()
    await ws._q.put(json.dumps({"type": "input_audio_buffer.speech_started"}))
    await asyncio.sleep(0.05)
    await ws._q.put("EOF")
    await asyncio.wait_for(recv_task, timeout=1.0)
    if brain._bg_tasks:
        await asyncio.gather(*brain._bg_tasks, return_exceptions=True)

    assert barge_in_processed_at, "response.cancel was not sent on speech_started"
    barge_latency_ms = (barge_in_processed_at[0] - t_barge) * 1000.0
    assert barge_latency_ms < 90.0, f"Barge-in was blocked ({barge_latency_ms:.1f}ms) instead of decoupled!"
    assert (time.monotonic() - t0) < 0.25, "In-flight 400ms wait tool should have aborted immediately on barge-in"


@pytest.mark.asyncio
async def test_p1_4_non_interactive_stdin_does_not_exit_early(monkeypatch: pytest.MonkeyPatch) -> None:
    """P1-4: Non-TTY stdin must park until stop_event is set instead of causing FIRST_COMPLETED exit."""
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    q: asyncio.Queue[str] = asyncio.Queue()
    stop_ev = asyncio.Event()
    reader = asyncio.create_task(_stdin_line_reader(q, stop_ev))
    await asyncio.sleep(0.08)
    assert not reader.done(), "_stdin_line_reader exited prematurely in non-TTY mode!"
    stop_ev.set()
    await asyncio.wait_for(reader, timeout=0.5)


def test_streaming_action_parser_executes_before_stream_completes() -> None:
    """Streaming ACT: parser emits action #1 immediately upon newline while action #2 is still arriving."""
    parser = ActionStreamParser()
    stream_text = (
        'SAY: Opening PivotTable menu.\n'
        'ACT: {"tool": "highlight_box", "x1": 100, "y1": 50, "x2": 200, "y2": 90, "label": "Insert"}\n'
        'ACT: {"tool": "click", "x": 150, "y": 70, "target": "Insert tab"}'
    )
    emitted: list[tuple[str, dict[str, Any]]] = []
    first_act_at_offset: int | None = None
    for idx in range(0, len(stream_text), 5):
        evs = parser.feed(stream_text[idx : idx + 5])
        for kind, payload in evs:
            emitted.append((kind, payload))
            if kind == "act" and first_act_at_offset is None:
                first_act_at_offset = idx

    assert first_act_at_offset is not None and first_act_at_offset < len(stream_text) - 35
    emitted.extend(parser.flush())
    assert [k for k, _ in emitted] == ["say", "act", "act"]
    assert emitted[1][1]["tool"] == "highlight_box"
    assert emitted[2][1]["tool"] == "click"


@pytest.mark.asyncio
async def test_listen_to_me_epoch_cancels_queued_stale_actions() -> None:
    mapper = CoordinateMapper(MonitorRect(0, 0, 1920, 1080))
    guard = SafetyGuard()
    guard.set_state(AgentState.WATCHING)
    actor = DesktopActor(mapper=mapper, guard=guard, emit_overlay=lambda _: None, dry_run=True)
    dispatcher = ToolDispatcher(actor=actor, grounder=VisualGrounder(Config(dry_run=True), ScreenStreamer()), emit_overlay=lambda _: None)

    old_epoch = guard.current_epoch
    new_epoch = guard.interrupt("User said: wait, use Bar Chart instead!")
    stale_res = await dispatcher.dispatch("click", {"x": 200, "y": 200}, epoch=old_epoch)
    fresh_res = await dispatcher.dispatch("click", {"x": 600, "y": 400}, epoch=new_epoch)
    assert stale_res["status"] == "interrupted"
    assert fresh_res["status"] == "ok"


def test_four_collaboration_modes_teach_and_collab() -> None:
    events: list[OverlayEvent] = []
    mapper = CoordinateMapper(MonitorRect(0, 0, 1920, 1080))
    guard = SafetyGuard()
    guard.set_state(AgentState.WATCHING)
    actor = DesktopActor(mapper=mapper, guard=guard, emit_overlay=events.append, dry_run=True, collab_mode=CollabMode.TEACH)

    # In TEACH mode, click converts safely into a visual pointer (no click ripple)
    res_teach = actor.execute("click", {"x": 500, "y": 300, "target": "PivotTable button"})
    assert res_teach["status"] == "guided_only"
    assert any(e.kind == "pointer" for e in events)
    assert not any(e.kind == "ripple" for e in events)

    # Switch live to COLLAB mode and test checkpoint_user
    assert _handle_runtime_command("/mode collab", actor, guard, events.append) is True
    assert actor.collab_mode == CollabMode.COLLAB
    res_cp = actor.execute("checkpoint_user", {"x": 700, "y": 500, "label": "Select export folder"})
    assert res_cp["status"] == "ok" and "Your turn:" in res_cp["label"]


def test_p2_2_execution_verification_detects_unchanged_vs_changed_screen() -> None:
    mapper = CoordinateMapper(MonitorRect(0, 0, 1000, 1000))
    guard = SafetyGuard()
    guard.set_state(AgentState.WATCHING)

    frames = [np.zeros((36, 64, 3), dtype=np.float32), np.zeros((36, 64, 3), dtype=np.float32)]
    actor = DesktopActor(
        mapper=mapper,
        guard=guard,
        emit_overlay=lambda _: None,
        dry_run=False,
        verify_execution=True,
        thumb_fn=lambda: frames.pop(0),
    )
    # Stub mouse so test doesn't touch real cursor
    actor._mouse = type("M", (), {"position": (0, 0), "click": lambda *_: None})()  # type: ignore[assignment]
    res_static = actor.execute("click", {"x": 100, "y": 100})
    assert res_static["verified_change"] is False
    assert "warning" in res_static

    frames = [np.zeros((36, 64, 3), dtype=np.float32), np.full((36, 64, 3), 25.0, dtype=np.float32)]
    res_changed = actor.execute("click", {"x": 100, "y": 100})
    assert res_changed["verified_change"] is True
    assert "warning" not in res_changed


def test_live_screen_capture_and_deduplication() -> None:
    streamer = ScreenStreamer(diff_threshold=999.0, heartbeat_sec=60.0)
    f1 = streamer.capture_stream_frame(force=False)
    assert f1 is not None and len(f1.jpeg_bytes) > 1000
    assert streamer.capture_stream_frame(force=False) is None
    assert streamer.capture_stream_frame(force=True) is not None


@pytest.mark.asyncio
async def test_demo_brain_end_to_end_headless() -> None:
    cfg, _ = load_config(["--demo-once", "--no-overlay"])
    assert cfg.dry_run is True
    streamer = ScreenStreamer()
    events: list[OverlayEvent] = []
    guard = SafetyGuard()
    actor = DesktopActor(mapper=CoordinateMapper(streamer.monitor_rect), guard=guard, emit_overlay=events.append, dry_run=True)
    dispatcher = ToolDispatcher(actor=actor, grounder=VisualGrounder(cfg, streamer), emit_overlay=events.append)
    brain = DemoBrain(cfg, streamer, dispatcher, guard, events.append, auto_exit_sec=0.1)
    stop_ev = asyncio.Event()
    await asyncio.wait_for(brain.run(stop_ev), timeout=15.0)
    assert stop_ev.is_set()
    assert {"box", "pointer", "ripple", "clear"}.issubset({e.kind for e in events})


def test_tool_schemas_well_formed() -> None:
    names = {s["name"] for s in TOOL_SCHEMAS}
    assert len(names) == 23
    assert {
        "click", "mouse_move", "long_press", "type_text", "paste_text", "hotkey", "hold_key", "scroll", "drag", "draw_path",
        "point_at", "highlight_box", "checkpoint_user", "clear_annotations",
        "wait", "open_url", "launch_app", "window_control", "mobile_nav", "share_context", "run_skill",
        "grab_context", "undo_last_action",
    } == names


def test_pyqt6_overlay_rendering_cycle() -> None:
    from PyQt6.QtGui import QImage
    from PyQt6.QtWidgets import QApplication
    from nano_skydive.overlay import SkydiveOverlay

    app = QApplication.instance() or QApplication(sys.argv[:1])
    overlay = SkydiveOverlay(MonitorRect(0, 0, 1280, 720), exclude_from_capture=False)
    overlay.push(OverlayEvent("state", {"state": AgentState.GUIDING, "reason": "Tutor test"}))
    overlay.push(OverlayEvent("box", {"x": 100, "y": 100, "w": 300, "h": 200, "label": "Region"}))
    overlay.push(OverlayEvent("pointer", {"x": 640, "y": 360, "label": "Click here"}))
    overlay.push(OverlayEvent("ripple", {"x": 640, "y": 360, "label": "left×1"}))
    overlay.push(OverlayEvent("toast", {"text": "Hello Skydive"}))
    overlay._tick()
    canvas = QImage(1280, 720, QImage.Format.Format_ARGB32_Premultiplied)
    canvas.fill(0)
    overlay.render(canvas)
    overlay.close()
    assert app is not None


def test_floating_spotlight_command_bar_interactions() -> None:
    from PyQt6.QtCore import QRect
    from PyQt6.QtWidgets import QApplication
    from nano_skydive.overlay import SkydiveCommandBar

    app = QApplication.instance() or QApplication(sys.argv[:1])
    submitted: list[str] = []
    mic_states: list[bool] = []
    tts_states: list[bool] = []
    paused_clicks: list[bool] = []
    quit_clicks: list[bool] = []

    bar = SkydiveCommandBar(
        monitor_geo=QRect(0, 0, 1920, 1080),
        initial_mode=CollabMode.AUTO,
        on_submit_command=submitted.append,
        on_toggle_mic=mic_states.append,
        on_toggle_tts=tts_states.append,
        on_toggle_pause=lambda: paused_clicks.append(True),
        on_quit=lambda: quit_clicks.append(True),
        exclude_from_capture=False,
        mic_active=False,
        tts_active=True,
    )

    # Submit text command
    bar.input.setText("教我怎么开启深色模式")
    bar._submit_input()
    assert bar.input.text() == ""
    assert submitted == ["教我怎么开启深色模式"]

    # Mode pill switch
    bar._select_mode(CollabMode.TEACH)
    assert submitted[-1] == "/mode teach"

    # Mic & TTS toggles
    bar._click_mic()
    assert mic_states == [True]
    bar._click_tts()
    assert tts_states == [False]

    # State sync for PAUSED
    bar.update_agent_state(AgentState.PAUSED)
    assert bar.pause_btn.text() == "▶"
    bar.update_agent_state(AgentState.WATCHING)
    assert bar.pause_btn.text() == "⏸"

    bar.pause_btn.click()
    bar.quit_btn.click()
    assert paused_clicks == [True]
    assert quit_clicks == [True]
    bar.close()
    assert app is not None


@pytest.mark.asyncio
async def test_ui_queue_reader_pumps_floating_bar_and_voice_commands() -> None:
    import queue as sync_queue
    from nano_skydive.brain import _ui_queue_reader

    ui_q: sync_queue.Queue[str] = sync_queue.Queue()
    async_q: asyncio.Queue[str] = asyncio.Queue()
    stop_ev = asyncio.Event()

    task = asyncio.create_task(_ui_queue_reader(async_q, ui_q, stop_ev))
    ui_q.put("  打开浏览器搜索 DeepSeek  ")
    got = await asyncio.wait_for(async_q.get(), timeout=0.5)
    assert got == "打开浏览器搜索 DeepSeek"
    stop_ev.set()
    await asyncio.wait_for(task, timeout=0.5)


@pytest.mark.asyncio
async def test_crop_zoom_grounder_maps_local_roi_to_exact_global_coords() -> None:
    streamer = ScreenStreamer()
    # Stub capture_crop_zoom -> patch covering x=[130..490], y=[640..1000]
    streamer.capture_crop_zoom = lambda cx, cy, half_span=180.0, quality=92: (b"fake_jpg", 130.0, 640.0, 490.0, 1000.0)  # type: ignore[method-assign]
    cfg = Config(provider="openai_compat", openai_api_key="sk-dummy", grounder="crop_zoom", dry_run=True)
    grounder = VisualGrounder(cfg, streamer)
    assert grounder.enabled is True

    async def fake_query(jpg: bytes, target: str):
        return (415.0, 940.0)

    grounder._query_openai_compat = fake_query  # type: ignore[method-assign]
    res = await grounder.refine("Chrome 浏览器图标", 310.0, 980.0)
    assert res.status == "grounded"
    assert abs(res.x - 279.4) < 0.2
    assert abs(res.y - 978.4) < 0.2


def test_open_url_and_launch_app_dry_run_and_teach_mode() -> None:
    events: list[OverlayEvent] = []
    mapper = CoordinateMapper(MonitorRect(0, 0, 1920, 1080))
    guard = SafetyGuard()
    guard.set_state(AgentState.WATCHING)
    actor = DesktopActor(mapper=mapper, guard=guard, emit_overlay=events.append, dry_run=True)

    r_search = actor.execute("open_url", {"url": "gta6 发售日期"})
    assert r_search["status"] == "ok"
    assert "bing.com/search?q=gta6" in r_search["url"]

    r_domain = actor.execute("open_url", {"url": "github.com/IatomicreactorI/nano-skydive"})
    assert r_domain["url"] == "https://github.com/IatomicreactorI/nano-skydive"

    r_app = actor.execute("launch_app", {"app": "chrome"})
    assert r_app["status"] == "ok" and r_app["dry_run"] is True

    # Teach mode blocks OS launch and guides visually instead
    actor.collab_mode = CollabMode.TEACH
    r_teach = actor.execute("open_url", {"url": "https://example.com"})
    assert r_teach["status"] == "guided_only"


def test_action_stream_parser_done_and_bullet_resilience() -> None:
    parser = ActionStreamParser()
    evs = parser.feed(
        "- SAY: 正在打开浏览器搜索 GTA 6。\n"
        '1. ACT: {"tool": "open_url", "url": "gta6"}\n'
        "DONE: 已打开浏览器并展示 GTA 6 搜索结果。\n"
    )
    assert [k for k, _ in evs] == ["say", "act", "done"]
    assert evs[1][1]["tool"] == "open_url"
    assert "GTA 6" in evs[2][1]["text"]


@pytest.mark.asyncio
async def test_fifo_action_ordering_no_parallel_collision() -> None:
    """Multiple ACT: lines streamed in one turn MUST execute strictly sequentially in FIFO order, never concurrently."""
    from nano_skydive.brain import OpenAICompatBrain

    order_log: list[str] = []

    class OrderedDummyDispatcher:
        def __init__(self, guard: SafetyGuard) -> None:
            self.guard = guard

        async def dispatch(self, name: str, args: dict[str, Any], epoch: int) -> dict[str, Any]:
            order_log.append(f"start:{name}")
            await asyncio.sleep(0.06)
            order_log.append(f"end:{name}")
            return {"status": "ok"}

    guard = SafetyGuard()
    guard.set_state(AgentState.WATCHING)
    cfg = Config(provider="openai_compat", openai_api_key="sk-dummy", voice_enabled=False, dry_run=True)
    brain = OpenAICompatBrain(cfg, ScreenStreamer(), OrderedDummyDispatcher(guard), guard, lambda _: None)  # type: ignore[arg-type]

    sse_lines = [
        'data: {"choices":[{"delta":{"content":"SAY: Searching GTA6.\\nACT: {\\"tool\\": \\"hotkey\\", \\"keys\\": [\\"ctrl\\", \\"l\\"]}\\n"}}]}',
        'data: {"choices":[{"delta":{"content":"ACT: {\\"tool\\": \\"type_text\\", \\"text\\": \\"gta6\\", \\"press_enter\\": true}\\nDONE: Finished\\n"}}]}',
        "data: [DONE]",
    ]

    class FakeStreamResp:
        def raise_for_status(self) -> None:
            pass

        async def aiter_lines(self):
            for ln in sse_lines:
                yield ln

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    class FakeClient:
        def stream(self, *a, **kw):
            return FakeStreamResp()

    logs, _, saw_done = await brain._stream_sse_step(FakeClient(), "http://test", {}, [], guard.current_epoch)  # type: ignore[arg-type]
    assert saw_done is True
    assert len(logs) == 2
    assert order_log == ["start:hotkey", "end:hotkey", "start:type_text", "end:type_text"]


def test_no_hardcoded_api_keys_in_tracked_files() -> None:
    """Security regression guard: ensure zero real API keys (`sk-...`, `AIza...`) exist in any git-tracked file."""
    import re
    import subprocess
    from pathlib import Path

    repo_root = Path(__file__).resolve().parents[1]
    tracked = subprocess.check_output(["git", "-C", str(repo_root), "ls-files"], text=True, encoding="utf-8").splitlines()
    secret_re = re.compile(r"\b(sk-[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{25,})\b")
    for rel in tracked:
        assert rel != ".env", ".env must NEVER be tracked by git!"
        p = repo_root / rel
        if not p.is_file() or p.suffix.lower() in (".mp4", ".gif", ".png", ".jpg", ".jpeg", ".webp"):
            continue
        content = p.read_text(encoding="utf-8", errors="ignore")
        leaks = secret_re.findall(content)
        assert not leaks, f"Potential API key leaked in tracked file {rel}: {leaks}"


def test_long_press_and_hold_key_mid_action_interrupt_releases_cleanly() -> None:
    released_mouse: list[bool] = []
    released_keys: list[Any] = []

    class FakeMouseHold:
        position = (0, 0)

        def press(self, btn: Any) -> None:
            pass

        def release(self, btn: Any) -> None:
            released_mouse.append(True)

    class FakeKBHold:
        def press(self, k: Any) -> None:
            pass

        def release(self, k: Any) -> None:
            released_keys.append(k)

    mapper = CoordinateMapper(MonitorRect(0, 0, 1920, 1080))
    guard = SafetyGuard()
    guard.set_state(AgentState.WATCHING)
    actor = DesktopActor(mapper=mapper, guard=guard, emit_overlay=lambda _: None, dry_run=False)
    actor._mouse = FakeMouseHold()  # type: ignore[assignment]
    actor._kb = FakeKBHold()  # type: ignore[assignment]

    # 1) 3.2s Bilibili triple-like long_press interrupted after 60ms MUST release button immediately!
    out_lp: list[dict[str, Any]] = []
    th1 = threading.Thread(target=lambda: out_lp.append(actor.execute("long_press", {"x": 200, "y": 800, "duration_ms": 3200})))
    t0 = time.monotonic()
    th1.start()
    time.sleep(0.06)
    guard.interrupt("User interrupted mid long_press")
    th1.join(timeout=0.5)
    assert (time.monotonic() - t0) < 0.30
    assert out_lp[0]["status"] == "interrupted"
    assert released_mouse == [True]

    # 2) 2.5s game hold_key interrupted after 60ms MUST release held keys immediately!
    out_hk: list[dict[str, Any]] = []
    th2 = threading.Thread(target=lambda: out_hk.append(actor.execute("hold_key", {"keys": ["d"], "duration_ms": 2500})))
    t1 = time.monotonic()
    th2.start()
    time.sleep(0.06)
    guard.interrupt("User interrupted mid hold_key")
    th2.join(timeout=0.5)
    assert (time.monotonic() - t1) < 0.30
    assert out_hk[0]["status"] == "interrupted"
    assert released_keys == ["d"]


def test_draw_path_closed_polygon_and_teach_mode_safety() -> None:
    visited: list[tuple[int, int]] = []
    released: list[bool] = []

    class FakeCanvasMouse:
        def __init__(self) -> None:
            self._p = (0, 0)

        @property
        def position(self) -> tuple[int, int]:
            return self._p

        @position.setter
        def position(self, xy: tuple[int, int]) -> None:
            self._p = xy
            visited.append(xy)

        def press(self, btn: Any) -> None:
            pass

        def release(self, btn: Any) -> None:
            released.append(True)

    mapper = CoordinateMapper(MonitorRect(0, 0, 1000, 1000))
    guard = SafetyGuard()
    guard.set_state(AgentState.WATCHING)
    actor = DesktopActor(mapper=mapper, guard=guard, emit_overlay=lambda _: None, dry_run=False)
    actor._mouse = FakeCanvasMouse()  # type: ignore[assignment]

    res = actor.execute("draw_path", {"points": [[100, 100], [300, 100], [200, 300]], "closed": True, "duration_ms": 140})
    assert res["status"] == "ok" and res["vertices"] == 4
    assert released == [True]
    # Closed polygon returns to first vertex (100, 100)
    assert abs(visited[-1][0] - visited[0][0]) <= 2 and abs(visited[-1][1] - visited[0][1]) <= 2

    # In TEACH mode, draw_path converts safely to visual pointer (zero mouse stroke!)
    actor.collab_mode = CollabMode.TEACH
    res_teach = actor.execute("draw_path", {"points": [[100, 100], [400, 400]]})
    assert res_teach["status"] == "guided_only"


def test_proactive_pattern_detector_and_trajectory_map_renderer() -> None:
    from PIL import Image
    from nano_skydive.imitate import DemoStep, ProactivePatternDetector, TrajectoryRecorder, build_imitation_prompt

    alerts: list[str] = []
    det = ProactivePatternDetector(on_pattern_detected=lambda desc, _s: alerts.append(desc))
    # Simulate user repeating a 2-column batch workflow across Row 1 and Row 2
    for st in (
        DemoStep(1, "click", x=640, y=220),
        DemoStep(2, "click", x=780, y=220),
        DemoStep(3, "click", x=642, y=310),
        DemoStep(4, "click", x=782, y=310),
    ):
        det.feed(st)
    assert len(alerts) == 1 and "2 步操作循环" in alerts[0]

    streamer = ScreenStreamer()
    rec = TrajectoryRecorder(streamer, CoordinateMapper(MonitorRect(0, 0, 1600, 1000)))
    demo_steps = [DemoStep(1, "click", x=250, y=300), DemoStep(2, "drag", x=300, y=400, x2=600, y2=400)]
    rec.inject_synthetic_steps(demo_steps, base_image=Image.new("RGB", (800, 500), (20, 30, 50)))
    jpg = rec.render_annotated_trajectory_jpeg()
    assert jpg is not None and len(jpg) > 1000
    prompt = build_imitation_prompt(demo_steps, user_hint="")
    assert "no verbal description" in prompt and "#1 click" in prompt
    rec.close()


def test_mid_task_human_intervention_context_merge() -> None:
    from nano_skydive.brain import OpenAICompatBrain

    guard = SafetyGuard()
    cfg = Config(provider="openai_compat", dry_run=True)
    brain = OpenAICompatBrain(cfg, ScreenStreamer(), None, guard, lambda _: None)  # type: ignore[arg-type]
    brain._unfinished_goal = "去B站搜天气视频并写2页PPT"
    brain._completed_steps = ["open_url(bilibili)", "long_press(点赞)"]

    merged = brain.compose_redirected_goal("等等，PPT改成3页，加上教学模式介绍", was_in_flight=True)
    assert "去B站搜天气视频并写2页PPT" in merged
    assert "long_press(点赞)" in merged
    assert "PPT改成3页" in merged


def test_command_bar_imitate_and_proactive_offer_flow() -> None:
    from PyQt6.QtCore import QRect
    from PyQt6.QtWidgets import QApplication
    from nano_skydive.overlay import SkydiveCommandBar

    app = QApplication.instance() or QApplication(sys.argv[:1])
    cmds: list[str] = []
    bar = SkydiveCommandBar(
        monitor_geo=QRect(0, 0, 1920, 1080),
        initial_mode=CollabMode.AUTO,
        on_submit_command=cmds.append,
        on_toggle_mic=lambda _: None,
        on_toggle_tts=lambda _: None,
        on_toggle_pause=lambda: None,
        on_quit=lambda: None,
        exclude_from_capture=False,
    )
    # Click 1: start recording trajectory
    bar.imitate_btn.click()
    assert cmds[-1] == "/record"
    assert "AI接力" in bar.imitate_btn.text()

    # Click 2: finish recording & trigger AI imitation
    bar.imitate_btn.click()
    assert cmds[-1] == "/imitate"
    assert "示范" in bar.imitate_btn.text()

    # Proactive pattern offer lights up button -> 1 click dispatches /imitate
    bar.notify_proactive_pattern("检测到重复 2 步循环")
    assert "主动接力" in bar.imitate_btn.text()
    bar.imitate_btn.click()
    assert cmds[-1] == "/imitate"
    bar.close()
    assert app is not None


def test_collab_pre_action_yields_when_human_mouse_moving() -> None:
    """In COLLAB mode, if the human is actively moving the mouse, AI MUST NOT touch mouse.position!"""
    moved_positions: list[tuple[int, int]] = []

    class FakeMouse:
        @property
        def position(self) -> tuple[int, int]:
            return (800, 600)

        @position.setter
        def position(self, xy: tuple[int, int]) -> None:
            moved_positions.append(xy)

        def click(self, btn: Any, cnt: int = 1) -> None:
            pass

    mapper = CoordinateMapper(MonitorRect(0, 0, 1920, 1080))
    guard = SafetyGuard()
    guard.set_state(AgentState.WATCHING)
    actor = DesktopActor(mapper=mapper, guard=guard, emit_overlay=lambda _: None, dry_run=False, collab_mode=CollabMode.COLLAB)
    actor._mouse = FakeMouse()  # type: ignore[assignment]

    # Simulate human gliding mouse continuously right before & during courtesy check
    stop_glide = threading.Event()

    def _human_glide() -> None:
        x = 500.0
        while not stop_glide.is_set():
            x += 18.0
            guard._on_mouse_move(x, 400.0)
            time.sleep(0.05)

    glider = threading.Thread(target=_human_glide, daemon=True)
    glider.start()
    time.sleep(0.12)
    try:
        res = actor.execute("click", {"x": 200, "y": 200, "target": "Some button"})
    finally:
        stop_glide.set()
        glider.join(timeout=0.5)

    assert res["status"] == "yielded_to_human"
    assert moved_positions == [], "AI must NEVER move cursor when human is actively moving mouse in Collab mode!"
    assert guard.state != AgentState.PAUSED, "Collab courtesy yield must NOT deadlock in F9 PAUSED!"


def test_collab_restores_human_cursor_position_after_ai_click() -> None:
    """When human mouse is idle in COLLAB mode, AI performs quick click and immediately parks cursor back."""
    history: list[tuple[int, int]] = []

    class FakeMouse:
        def __init__(self) -> None:
            self._pos = (920, 640)

        @property
        def position(self) -> tuple[int, int]:
            return self._pos

        @position.setter
        def position(self, xy: tuple[int, int]) -> None:
            self._pos = xy
            history.append(xy)

        def click(self, btn: Any, cnt: int = 1) -> None:
            pass

    mapper = CoordinateMapper(MonitorRect(0, 0, 1000, 1000))
    guard = SafetyGuard()
    guard.set_state(AgentState.WATCHING)
    actor = DesktopActor(mapper=mapper, guard=guard, emit_overlay=lambda _: None, dry_run=False, collab_mode=CollabMode.COLLAB)
    actor._mouse = FakeMouse()  # type: ignore[assignment]

    res = actor.execute("click", {"x": 300, "y": 150, "target": "Search button"})
    assert res["status"] == "ok"
    assert len(history) >= 2
    # Final cursor position MUST be restored back to human's original (920, 640)!
    assert actor._mouse.position == (920, 640)


def test_collab_gentle_60px_mid_drag_yield_without_pause_deadlock() -> None:
    """Nudging mouse >60px mid-drag in COLLAB mode aborts immediately without locking F9 PAUSED."""
    released: list[bool] = []

    class FakeMouse:
        position = (100, 100)

        def press(self, btn: Any) -> None:
            pass

        def release(self, btn: Any) -> None:
            released.append(True)

    mapper = CoordinateMapper(MonitorRect(0, 0, 1920, 1080))
    guard = SafetyGuard()
    guard.set_state(AgentState.WATCHING)
    actor = DesktopActor(mapper=mapper, guard=guard, emit_overlay=lambda _: None, dry_run=False, collab_mode=CollabMode.COLLAB)
    actor._mouse = FakeMouse()  # type: ignore[assignment]

    out: list[dict[str, Any]] = []
    th = threading.Thread(target=lambda: out.append(actor.execute("drag", {"x1": 100, "y1": 100, "x2": 900, "y2": 900, "duration_ms": 1500})))
    th.start()
    time.sleep(0.06)
    # Simulate human tugging mouse >60px after AI grace window
    with guard._lock:
        guard._ai_grace_until = 0.0
        exp = guard._expected_pos or (200, 200)
    guard._on_mouse_move(exp[0] + 85.0, exp[1])
    th.join(timeout=0.5)

    assert out and out[0]["status"] == "interrupted"
    assert released == [True]
    assert guard.state == AgentState.GUIDING  # Gentle yield, NOT locked in PAUSED!


@pytest.mark.asyncio
async def test_proactive_human_mouse_2s_auto_yield_and_auto_resume() -> None:
    """Verify default AUTO & COLLAB automatically yield when human moves/clicks mouse and auto-resume after idle window without manual confirm!"""
    from nano_skydive.brain import OpenAICompatBrain, infer_effective_collab_mode

    assert infer_effective_collab_mode("帮我搜个小鲸鱼的表情包，我想一步步来", CollabMode.AUTO) == CollabMode.COLLAB

    events: list[OverlayEvent] = []
    mapper = CoordinateMapper(MonitorRect(0, 0, 1000, 1000))
    guard = SafetyGuard(human_yield_sec=0.35)
    guard.set_state(AgentState.WATCHING)
    actor = DesktopActor(mapper=mapper, guard=guard, emit_overlay=events.append, dry_run=True, collab_mode=CollabMode.AUTO)
    cfg = Config(provider="openai_compat", openai_api_key="sk-dummy", voice_enabled=False, dry_run=True, human_yield_sec=0.35)
    disp = ToolDispatcher(actor=actor, grounder=VisualGrounder(cfg, ScreenStreamer()), emit_overlay=events.append)
    brain = OpenAICompatBrain(cfg, ScreenStreamer(), disp, guard, events.append)

    step_prompts: list[str] = []
    call_count = [0]

    async def fake_sse_step(client, base_url, headers, messages, epoch, step_num=1, teach_coach=False):
        call_count[0] += 1
        user_msg = messages[-1]["content"][0]["text"]
        step_prompts.append(user_msg)
        if call_count[0] == 1:
            await disp.dispatch("open_url", {"url": "https://cn.bing.com/images/search?q=小鲸鱼+表情包"}, epoch)
            # Simulate human moving mouse & clicking their favorite whale sticker at (620, 440) right after Stage 1!
            with guard._lock:
                guard._ai_grace_until = 0.0
                guard._last_raw_pos = (500.0, 400.0)
            guard._on_mouse_move(620.0, 440.0)
            guard._on_mouse_click(620.0, 440.0, None, pressed=False)
            return ([{"tool": "open_url", "args": {}, "target": "bing", "result": {"status": "ok"}}], "SAY: 已打开搜索页", False)
        # Stage 2 auto-resumes WITHOUT needing /continue after human stops moving for 0.35s!
        return ([], "DONE: 已根据你刚点击的小鲸鱼完成下载！", True)

    brain._stream_sse_step = fake_sse_step  # type: ignore[method-assign]
    t0 = time.monotonic()
    stop_ev = asyncio.Event()
    await brain.run_task("帮我搜个小鲸鱼的表情包，我想一步步来", "http://test", {}, stop_ev)
    elapsed = time.monotonic() - t0

    # Auto-resumed to Stage 2 after human stopped moving (no manual /continue click required!)
    assert call_count[0] == 2
    assert elapsed >= 0.32, "Must wait for the human mouse yield lease before auto-resuming!"
    assert not any(e.kind == "collab_handoff" for e in events), "Must NOT block on manual collab_handoff!"
    assert "LIVE HUMAN INTERVENTION" in step_prompts[1] and "620" in step_prompts[1]


def test_phantom_cursor_restores_before_typing_in_default_auto_mode() -> None:
    """In default AUTO mode, type_text(x, y) clicks to focus and snaps cursor back BEFORE typing characters."""
    events_log: list[str] = []

    class FakeMouse:
        def __init__(self) -> None:
            self._pos = (910, 650)

        @property
        def position(self) -> tuple[int, int]:
            return self._pos

        @position.setter
        def position(self, xy: tuple[int, int]) -> None:
            self._pos = xy
            events_log.append(f"move:{xy[0]},{xy[1]}")

        def click(self, btn: Any, cnt: int = 1) -> None:
            events_log.append("click")

    mapper = CoordinateMapper(MonitorRect(0, 0, 1000, 1000))
    guard = SafetyGuard()
    guard.set_state(AgentState.WATCHING)
    actor = DesktopActor(
        mapper=mapper, guard=guard, emit_overlay=lambda _: None, dry_run=False, collab_mode=CollabMode.AUTO, phantom_cursor=True
    )
    actor._mouse = FakeMouse()  # type: ignore[assignment]

    orig_plat = sys.platform
    try:
        sys.platform = "win32"
        res = actor.execute("type_text", {"x": 300, "y": 200, "text": "OK"})
    finally:
        sys.platform = orig_plat

    assert res["status"] == "ok"
    assert actor._mouse.position == (910, 650)
    # Cursor moved to target, clicked, and immediately snapped back to (910, 650)!
    assert events_log[:3] == ["move:300,200", "click", "move:910,650"]




