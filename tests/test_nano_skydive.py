"""Automated unit and integration tests for Nano-Skydive core subsystems."""

from __future__ import annotations

import asyncio
import time

import pytest

from nano_skydive.actor import DesktopActor, SafetyGuard
from nano_skydive.brain import DemoBrain, ToolDispatcher
from nano_skydive.grounder import VisualGrounder, parse_grounded_xy
from nano_skydive.main import load_config
from nano_skydive.protocol import TOOL_SCHEMAS, AgentState, Config, MonitorRect, OverlayEvent
from nano_skydive.screen import CoordinateMapper, ScreenStreamer


def test_coordinate_mapper_roundtrip_and_multimonitor() -> None:
    rect = MonitorRect(left=-1920, top=100, width=1920, height=1080)
    mapper = CoordinateMapper(rect)

    assert mapper.to_screen(0, 0) == (-1920, 100)
    assert mapper.to_screen(1000, 1000) == (-1, 1179)
    assert mapper.to_monitor_local(0, 0) == (0, 0)

    sx, sy = mapper.to_screen(375.0, 625.0)
    nx, ny = mapper.to_norm(sx, sy)
    assert abs(nx - 375.0) < 1.0
    assert abs(ny - 625.0) < 1.0

    # Out-of-bounds clamping
    assert mapper.to_screen(-50, 1500) == (-1920, 1179)


def test_parse_grounded_xy_formats() -> None:
    assert parse_grounded_xy('{"x": 842.5, "y": 115}') == (842.5, 115.0)
    assert parse_grounded_xy("Sure! Target is at ```json\n{\"x\": 512, \"y\": 48}\n```") == (512.0, 48.0)
    assert parse_grounded_xy("Coordinates: [250, 750]") == (250.0, 750.0)
    assert parse_grounded_xy('{"x": 1500, "y": 20}') is None
    assert parse_grounded_xy("cannot find element") is None


def test_safety_guard_takeover_and_double_esc() -> None:
    transitions: list[tuple[AgentState, str]] = []
    guard = SafetyGuard(
        takeover_threshold_px=40,
        on_state_change=lambda st, reason: transitions.append((st, reason)),
    )
    guard.set_state(AgentState.ACTING, "clicking")
    guard.mark_ai_cursor(500, 500, grace_sec=0.0)

    # Small jitter within threshold does not trigger human takeover
    guard._on_mouse_move(520, 515)
    assert guard.state == AgentState.ACTING

    # Physical mouse tug beyond 40px immediately pauses AI
    guard._on_mouse_move(600, 600)
    assert guard.state == AgentState.PAUSED
    allowed, _ = guard.can_act()
    assert not allowed

    # Double-Esc within 450ms triggers irreversible STOPPED state
    from pynput import keyboard

    guard._on_key_press(keyboard.Key.esc)
    time.sleep(0.05)
    guard._on_key_press(keyboard.Key.esc)
    assert guard.state == AgentState.STOPPED
    guard.set_state(AgentState.WATCHING)  # Cannot auto-resume from STOPPED without reset
    assert guard.state == AgentState.STOPPED


def test_desktop_actor_dry_run_and_sensitive_gate() -> None:
    events: list[OverlayEvent] = []
    mapper = CoordinateMapper(MonitorRect(0, 0, 2000, 1000))
    guard = SafetyGuard()
    guard.set_state(AgentState.WATCHING)

    actor = DesktopActor(
        mapper=mapper,
        guard=guard,
        emit_overlay=events.append,
        dry_run=True,
        confirm_sensitive=True,
        confirm_callback=lambda _: False,
    )

    # Tutor highlight & pointer
    res_box = actor.execute("highlight_box", {"x1": 100, "y1": 200, "x2": 300, "y2": 400, "label": "Menu"})
    assert res_box["status"] == "ok"
    assert any(e.kind == "box" and e.payload["label"] == "Menu" for e in events)

    res_ptr = actor.execute("point_at", {"x": 500, "y": 500, "label": "Submit"})
    assert res_ptr["status"] == "ok"
    assert any(e.kind == "pointer" for e in events)

    # Normal dry-run click
    res_click = actor.execute("click", {"x": 500, "y": 500, "target": "Center button"})
    assert res_click["status"] == "ok"
    assert res_click["dry_run"] is True
    assert any(e.kind == "ripple" for e in events)

    # Dangerous hotkey (Alt+F4) is automatically intercepted by sensitive gate
    res_danger = actor.execute("hotkey", {"keys": ["alt", "f4"]})
    assert res_danger["status"] == "confirmation_required"
    assert guard.state == AgentState.PAUSED


@pytest.mark.asyncio
async def test_tool_dispatcher_with_custom_grounder() -> None:
    events: list[OverlayEvent] = []
    mapper = CoordinateMapper(MonitorRect(0, 0, 1920, 1080))
    guard = SafetyGuard()
    guard.set_state(AgentState.WATCHING)
    actor = DesktopActor(mapper=mapper, guard=guard, emit_overlay=events.append, dry_run=True)

    cfg = Config(grounder="openai_compat", dry_run=True)
    streamer = ScreenStreamer()
    grounder = VisualGrounder(cfg, streamer)

    async def fake_refine(target: str, fx: float, fy: float) -> tuple[float, float]:
        assert target == "Settings gear"
        return 920.0, 80.0

    grounder.refine = fake_refine  # type: ignore[method-assign]
    dispatcher = ToolDispatcher(actor=actor, grounder=grounder, emit_overlay=events.append)

    res = await dispatcher.dispatch("click", {"x": 850, "y": 100, "target": "Settings gear"})
    assert res["status"] == "ok"
    expected_sx, expected_sy = mapper.to_screen(920.0, 80.0)
    assert res["screen_xy"] == [expected_sx, expected_sy]


def test_live_screen_capture_and_deduplication() -> None:
    streamer = ScreenStreamer(diff_threshold=999.0, heartbeat_sec=60.0)
    f1 = streamer.capture_stream_frame(force=False)
    assert f1 is not None
    assert len(f1.jpeg_bytes) > 1000
    assert f1.width <= 1280 and f1.height <= 1280

    # With huge diff_threshold=999, immediate second non-forced frame is deduplicated
    f2 = streamer.capture_stream_frame(force=False)
    assert f2 is None

    # Forced capture always returns fresh frame
    f3 = streamer.capture_stream_frame(force=True)
    assert f3 is not None


@pytest.mark.asyncio
async def test_demo_brain_end_to_end_headless() -> None:
    cfg, _ = load_config(["--demo-once", "--no-overlay"])
    streamer = ScreenStreamer()
    mapper = CoordinateMapper(streamer.monitor_rect)
    events: list[OverlayEvent] = []
    guard = SafetyGuard()
    actor = DesktopActor(mapper=mapper, guard=guard, emit_overlay=events.append, dry_run=True)
    grounder = VisualGrounder(cfg, streamer)
    dispatcher = ToolDispatcher(actor=actor, grounder=grounder, emit_overlay=events.append)

    brain = DemoBrain(cfg, streamer, dispatcher, guard, events.append, auto_exit_sec=0.1)
    stop_ev = asyncio.Event()
    await asyncio.wait_for(brain.run(stop_ev), timeout=15.0)
    assert stop_ev.is_set()
    kinds = {e.kind for e in events}
    assert {"box", "pointer", "ripple", "clear"}.issubset(kinds)


def test_tool_schemas_well_formed() -> None:
    names = [s["name"] for s in TOOL_SCHEMAS]
    assert len(names) == 9
    assert {"click", "type_text", "hotkey", "scroll", "drag", "point_at", "highlight_box", "clear_annotations", "wait"} == set(names)


def test_pyqt6_overlay_rendering_cycle() -> None:
    import sys
    from PyQt6.QtGui import QImage, QPainter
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

    # Force a real offscreen paint cycle to verify all QPainter primitives succeed
    canvas = QImage(1280, 720, QImage.Format.Format_ARGB32_Premultiplied)
    canvas.fill(0)
    overlay.render(canvas)
    overlay.push(OverlayEvent("clear", {}))
    overlay._tick()
    overlay.close()
    assert app is not None

