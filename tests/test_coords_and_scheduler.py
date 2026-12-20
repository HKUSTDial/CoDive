"""Tests for Multi-Model Coordinate Harness, OS window_control, Utterance Scheduler, and Animated Single-Dialog Bar."""

from __future__ import annotations

import asyncio
import sys

import pytest

from nano_skydive.actor import DesktopActor, SafetyGuard
from nano_skydive.background import BackgroundWorkspace, WorkspaceRoutedActor
from nano_skydive.brain import classify_followup_intent
from nano_skydive.coords import CoordinateHarness, infer_coord_profile, recommended_max_frame_dim
from nano_skydive.main import load_config
from nano_skydive.protocol import CollabMode, MonitorRect


def test_multi_model_coordinate_harness_eliminates_harness_tax() -> None:
    # 1. Model family profile auto-detection
    assert infer_coord_profile("qwen2.5-vl-72b", "openai_compat") == "norm_1000"
    assert infer_coord_profile("qwen3.8-omni", "openai_compat") == "norm_1000"
    assert infer_coord_profile("gpt-6.1-terra", "openai_compat") == "image_px"
    assert infer_coord_profile("deepseek-flash", "openai_compat") == "image_px"
    assert infer_coord_profile("claude-3-7-sonnet-20250219", "openai_compat") == "claude_px"
    assert infer_coord_profile("kimi-vl-a3b", "openai_compat") == "norm_1"
    assert recommended_max_frame_dim("claude_px") == 1280
    assert recommended_max_frame_dim("image_px") == 1920

    # 2. GPT / 6.1-Terra / DeepSeek 1080p image pixel space -> WeChat top-right minimize button (1880, 18 on 1920x1080)
    terra_h = CoordinateHarness(profile="image_px")
    terra_h.update_sent_image_size("pc", 1920, 1080)
    norm_args = terra_h.normalize_tool_args("click", {"x": 1880, "y": 18, "target": "微信最小化"}, device="pc")
    assert 978.0 <= norm_args["x"] <= 980.0
    assert 16.0 <= norm_args["y"] <= 17.5

    # 3. Claude 720p (1280x720) pixel space -> center (640, 360) -> (500, 500)
    claude_h = CoordinateHarness(profile="claude_px")
    claude_h.update_sent_image_size("pc", 1280, 720)
    c_args = claude_h.normalize_tool_args("click", {"x": 640, "y": 360}, device="pc")
    assert c_args["x"] == 500.0 and c_args["y"] == 500.0

    # 4. Kimi / ShowUI 0..1 float space
    kimi_h = CoordinateHarness(profile="norm_1")
    k_args = kimi_h.normalize_tool_args("click", {"x": 0.96, "y": 0.025}, device="pc")
    assert k_args["x"] == 960.0 and k_args["y"] == 25.0

    # 5. Gemini reversed [y, x] point / box_2d [ymin, xmin, ymax, xmax]
    gem_h = CoordinateHarness(profile="norm_1000")
    g_pt = gem_h.normalize_tool_args("click", {"point": [150, 880]}, device="pc")
    assert g_pt["x"] == 880.0 and g_pt["y"] == 150.0
    g_box = gem_h.normalize_tool_args("highlight_box", {"box_2d": [100, 200, 300, 600]}, device="pc")
    assert (g_box["x1"], g_box["y1"], g_box["x2"], g_box["y2"]) == (200.0, 100.0, 600.0, 300.0)


def test_window_control_and_expanded_action_space() -> None:
    from nano_skydive.screen import CoordinateMapper

    guard = SafetyGuard()
    fg = DesktopActor(CoordinateMapper(MonitorRect(0, 0, 1920, 1080)), guard, lambda _e: None, dry_run=True)
    bg = BackgroundWorkspace(guard, lambda _e: None, dry_run=True)
    routed = WorkspaceRoutedActor(fg, bg, background_mode=True)

    # Even in Background Mode, `window_control` executes directly on OS window manager with 0 mouse movement
    r_win = routed.execute("window_control", {"action": "minimize", "title": "微信"})
    assert r_win["status"] == "ok" and r_win["action"] == "minimize" and r_win["title"] == "微信"

    r_move = routed.execute("mouse_move", {"x": 500, "y": 880, "target": "video timeline"})
    assert r_move["status"] == "ok" and r_move["hovered"] is True

    r_paste = routed.execute("paste_text", {"text": "快速粘贴大段中文与代码", "press_enter": True})
    assert r_paste["status"] == "ok"
    bg.close()


def test_utterance_intent_arbiter_and_default_mesh_off() -> None:
    # Default startup keeps Multi-Device OFF and independent
    cfg, _ = load_config(["--provider", "mock"])
    assert cfg.mesh_enabled is False
    assert cfg.background_mode is True

    cfg_mesh, _ = load_config(["--provider", "mock", "--mesh"])
    assert cfg_mesh.mesh_enabled is True

    # Streaming utterance intent classification
    assert classify_followup_intent("停一下", was_running=True) == "abort"
    assert classify_followup_intent("hold on", was_running=True) == "abort"
    assert classify_followup_intent("然后点开第一个视频看看评论", was_running=True) == "append"
    assert classify_followup_intent("顺便点个赞", was_running=True) == "append"
    assert classify_followup_intent("不对，别搜天气了，改搜GTA6", was_running=True) == "redirect"
    assert classify_followup_intent("打开浏览器搜天气", was_running=False) == "new"


def test_single_dialog_animated_apple_bar_and_zero_shadow_effect_overlap() -> None:
    from PyQt6.QtCore import QRect
    from PyQt6.QtWidgets import QApplication
    from nano_skydive.overlay import SkydiveCommandBar

    app = QApplication.instance() or QApplication(sys.argv[:1])
    assert app is not None
    bar = SkydiveCommandBar(
        monitor_geo=QRect(0, 0, 1920, 1080),
        initial_mode=CollabMode.AUTO,
        on_submit_command=lambda _c: None,
        on_toggle_mic=lambda _m: None,
        on_toggle_tts=lambda _t: None,
        on_toggle_pause=lambda: None,
        on_quit=lambda: None,
        on_toggle_mesh=None,  # Default: mesh independent & disabled -> mesh_btn hidden
        exclude_from_capture=False,
    )
    # Resting state: compact single-dialog pill (~430px), secondary drawer hidden, zero QGraphicsDropShadowEffect
    assert bar.width() == bar._w_compact
    assert not bar.drawer.isVisible()
    assert bar.graphicsEffect() is None
    assert not bar.mesh_btn.isVisible()

    # Clicking `⋯` opens drawer and animates target width toward `_w_drawer`
    bar._toggle_drawer()
    assert bar._drawer_open is True
    assert int(bar._width_anim.endValue()) == bar._w_drawer
    bar._toggle_drawer()
    assert bar._drawer_open is False
    bar.close()
