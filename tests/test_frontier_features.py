"""Tests for CoDive v0.4 Frontier CUA Upgrades:
1. Mixture-of-Grounding (MoG): ~2ms Structural Control Snap, `<label>`->`<input>` redirect, and Uncertainty-Gated 1:1 Square UI-Zoomer.
2. Spotlight Region Lens (`F8` / `/region`): physical privacy cropping + strict in-box coordinate remapping.
3. Action Time-Machine (`/undo` / `undo_last_action` / voice undo) + Independent Semantic Risk Guardrail.
4. Ambient Selection & Clipboard Context Bridge (`grab_context` + live CDP clean page & table extraction).
"""

from __future__ import annotations

import io
from typing import Any
from unittest.mock import AsyncMock

import pytest
from PIL import Image, ImageDraw

from codive.frontier import (
    ActionTimeMachine,
    ContextBridge,
    RegionLens,
    SemanticRiskGuard,
    StructuralGrounder,
    UIControlNode,
    detect_ambient_context_intent,
    is_undo_utterance,
)
from nano_skydive.actor import DesktopActor, SafetyGuard
from nano_skydive.background import BackgroundWorkspace, WorkspaceRoutedActor, WorkspaceRoutedStreamer, find_local_chromium_binary
from nano_skydive.brain import ToolDispatcher, _handle_runtime_command
from nano_skydive.grounder import VisualGrounder
from nano_skydive.protocol import AgentState, Config, MonitorRect, OverlayEvent, ScreenFrame
from nano_skydive.screen import CoordinateMapper, ScreenStreamer, crop_square_zoom_pil


def test_mog_structural_snap_and_label_to_input_redirect_and_uncertainty_gate() -> None:
    controls = [
        UIControlNode("button", "button", "Σ AutoSum Totals", cx=95.0, cy=88.0, x1=40.0, y1=72.0, x2=150.0, y2=104.0),
        UIControlNode("button", "button", "Export PDF | 导出 PDF", cx=720.0, cy=88.0, x1=675.0, y1=72.0, x2=765.0, y2=104.0),
        # Input whose <label> was above at y=210, while editable <input> box is at y=255
        UIControlNode("input", "textbox", "客户名称 | 请输入客户名称", cx=320.0, cy=255.0, x1=200.0, y1=238.0, x2=440.0, y2=272.0, is_editable=True),
        # Crowded tiny icon cluster around (910, 42)
        UIControlNode("button", "button", "", cx=902.0, cy=42.0, x1=894.0, y1=34.0, x2=910.0, y2=50.0),
        UIControlNode("button", "button", "", cx=922.0, cy=42.0, x1=914.0, y1=34.0, x2=930.0, y2=50.0),
        UIControlNode("button", "button", "", cx=942.0, cy=42.0, x1=934.0, y1=34.0, x2=950.0, y2=50.0),
    ]

    # 1) Model aims 45 units off "导出 PDF" button -> snaps in <1ms with 0 VLM zoom calls needed!
    r_btn = StructuralGrounder.resolve("click", 640.0, 112.0, "导出 PDF 按钮", controls)
    assert r_btn.status == "structural_snap"
    assert (r_btn.x, r_btn.y) == (720.0, 88.0)
    assert r_btn.needs_vlm_zoom is False

    # 2) Model aims at static label above input (315, 205) on `type_text` -> redirects straight into editable <input> center!
    r_inp = StructuralGrounder.resolve("type_text", 315.0, 205.0, "客户名称输入框", controls)
    assert r_inp.status == "structural_snap"
    assert (r_inp.x, r_inp.y) == (320.0, 255.0)
    assert r_inp.needs_vlm_zoom is False

    # 3) Model aims into unlabeled 3-icon crowded cluster -> flags high uncertainty (`needs_vlm_zoom=True`)!
    r_crowd = StructuralGrounder.resolve("click", 918.0, 44.0, "settings gear icon", controls)
    assert r_crowd.status == "uncertain"
    assert r_crowd.crowd_count == 3
    assert r_crowd.needs_vlm_zoom is True
    assert r_crowd.recommended_half_span <= 140.0


def test_strict_1to1_square_crop_zoom_eliminates_aspect_distortion() -> None:
    # Create a 1920x1080 widescreen test image with a bright marker at normalized (750, 250) -> (1440, 270 px)
    img = Image.new("RGB", (1920, 1080), (18, 22, 32))
    draw = ImageDraw.Draw(img)
    draw.rectangle((1430, 260, 1450, 280), fill=(48, 209, 88))

    jpg, x0, y0, x1, y1 = crop_square_zoom_pil(img, 750.0, 250.0, half_span=180.0)
    crop_im = Image.open(io.BytesIO(jpg))
    # Verify strict 1:1 square aspect ratio in pixels!
    assert abs(crop_im.width - crop_im.height) <= 1
    assert crop_im.width >= 640
    # Verify center back-projection maps (500, 500) in crop back to ~(750, 250) on 1920x1080 screen
    gx = x0 + 0.5 * (x1 - x0)
    gy = y0 + 0.5 * (y1 - y0)
    assert abs(gx - 750.0) < 1.0 and abs(gy - 250.0) < 1.0


@pytest.mark.asyncio
async def test_auto_mog_skips_vlm_on_confident_snap_and_zooms_only_on_uncertainty() -> None:
    events: list[OverlayEvent] = []
    guard = SafetyGuard()
    guard.set_state(AgentState.WATCHING)
    actor = DesktopActor(mapper=CoordinateMapper(MonitorRect(0, 0, 1280, 800)), guard=guard, emit_overlay=events.append, dry_run=True)
    controls = [
        UIControlNode("button", "button", "PivotTable | 透视表", cx=420.0, cy=92.0, x1=380.0, y1=76.0, x2=460.0, y2=108.0),
        UIControlNode("button", "button", "", cx=900.0, cy=40.0, x1=890.0, y1=32.0, x2=910.0, y2=48.0),
        UIControlNode("button", "button", "", cx=920.0, cy=40.0, x1=912.0, y1=32.0, x2=928.0, y2=48.0),
    ]
    actor.query_interactive_controls = lambda: controls  # type: ignore[method-assign]

    streamer = ScreenStreamer()
    streamer.capture_crop_zoom = lambda cx, cy, half_span=180.0, quality=92: (b"sq_jpg", 800.0, 0.0, 1000.0, 200.0)  # type: ignore[method-assign]
    cfg = Config(provider="openai_compat", openai_api_key="sk-test", grounder="auto", dry_run=True)
    grounder = VisualGrounder(cfg, streamer)
    # Force grounder active even in dry_run unit test so we can verify VLM call gating!
    grounder.dry_run = False
    vlm_zoom_mock = AsyncMock(return_value=(600.0, 200.0))
    grounder._query_openai_compat = vlm_zoom_mock  # type: ignore[method-assign]

    disp = ToolDispatcher(actor=actor, grounder=grounder, emit_overlay=events.append, mog_enabled=True)

    # Click 1: Confident structural snap -> 0 VLM zoom calls!
    res1 = await disp.dispatch("click", {"x": 360, "y": 100, "target": "透视表按钮"})
    assert res1["status"] == "ok"
    assert res1["mog"] == "structural_snap"
    assert (res1["norm_args"]["x"], res1["norm_args"]["y"]) == (420.0, 92.0)
    vlm_zoom_mock.assert_not_awaited()

    # Click 2: Ambiguous crowded icons -> automatically triggers 1:1 Square UI-Zoomer!
    res2 = await disp.dispatch("click", {"x": 910, "y": 40, "target": "tiny gear icon"})
    assert res2["status"] == "ok"
    assert res2["grounding"] == "grounded"
    vlm_zoom_mock.assert_awaited_once()
    assert (res2["norm_args"]["x"], res2["norm_args"]["y"]) == (920.0, 40.0)


def test_spotlight_region_lens_privacy_crop_and_strict_coordinate_clamping() -> None:
    # Build a 1000x800 frame where left half is bright RED (private chat) and bottom-right box [500..900, 400..800] is BLUE
    full = Image.new("RGB", (1000, 800), (240, 20, 20))
    draw = ImageDraw.Draw(full)
    draw.rectangle((500, 320, 900, 640), fill=(20, 120, 240))
    buf = io.BytesIO()
    full.save(buf, format="JPEG", quality=95)
    frame = ScreenFrame(buf.getvalue(), 1000, 800, MonitorRect(0, 0, 1000, 800), 1.0, 50.0)

    lens = RegionLens()
    lens.set_region(500, 400, 900, 800, label="报表区")
    assert lens.active is True

    cropped_frame = lens.crop_frame(frame)
    c_img = Image.open(io.BytesIO(cropped_frame.jpeg_bytes)).convert("RGB")
    # Every sampled pixel inside [500..900, 400..800] (which is y=320..640px) is pure BLUE — zero RED private pixels leaked!
    r, g, b = c_img.getpixel((c_img.width // 2, c_img.height // 2))
    assert b > 180 and r < 60

    # Coordinate (500, 500) inside cropped image maps to center of [500..900, 400..800] -> (700, 600)
    remapped = lens.remap_tool_args_to_global("click", {"x": 500, "y": 500, "target": "cell"})
    assert (remapped["x"], remapped["y"]) == (700.0, 600.0)

    # Out-of-bounds coordinates are strictly clamped inside user's region!
    clamped = lens.remap_tool_args_to_global("click", {"x": -100, "y": 1500})
    assert (clamped["x"], clamped["y"]) == (500.0, 800.0)


@pytest.mark.asyncio
async def test_semantic_risk_guardrail_catches_unflagged_payment_and_destructive_actions() -> None:
    # Even when LLM omits `sensitive=True`, irreversible payment/delete targets are caught locally
    assert SemanticRiskGuard.assess("click", {"x": 500, "y": 500, "target": "立即支付 ¥1999"}).is_high_risk is True
    assert SemanticRiskGuard.assess("click", {"x": 500, "y": 500, "target": "永久删除全部文件"}).is_high_risk is True
    assert SemanticRiskGuard.assess("type_text", {"text": "rm -rf /var/data"}).is_high_risk is True
    # Safe dismiss or normal web search is never false-flagged
    assert SemanticRiskGuard.assess("click", {"x": 500, "y": 500, "target": "取消支付并关闭"}).is_high_risk is False
    assert SemanticRiskGuard.assess("open_url", {"url": "https://www.bing.com/search?q=rm+-rf+meaning"}).is_high_risk is False

    # Verify DesktopActor holds an unflagged DOM button whose matched MoG label is "确认付款"
    events: list[OverlayEvent] = []
    guard = SafetyGuard()
    guard.set_state(AgentState.WATCHING)
    actor = DesktopActor(
        mapper=CoordinateMapper(MonitorRect(0, 0, 1280, 800)),
        guard=guard,
        emit_overlay=events.append,
        dry_run=True,
        confirm_sensitive=True,
        confirm_callback=lambda _: False,
    )
    actor.query_interactive_controls = lambda: [  # type: ignore[method-assign]
        UIControlNode("button", "button", "确认付款 ¥299", cx=800.0, cy=700.0, x1=750.0, y1=680.0, x2=850.0, y2=720.0)
    ]
    disp = ToolDispatcher(actor=actor, grounder=VisualGrounder(Config(dry_run=True), ScreenStreamer()), emit_overlay=events.append)
    # Model only said target="蓝色按钮" without sensitive=True, but MoG saw the real DOM button says "确认付款 ¥299"!
    res = await disp.dispatch("click", {"x": 795, "y": 702, "target": "右下角蓝色按钮"})
    assert res["status"] == "confirmation_required"
    assert res["risk_intercepted"] == "payment"
    assert guard.state == AgentState.PAUSED


@pytest.mark.asyncio
@pytest.mark.skipif(find_local_chromium_binary() is None, reason="Local Chrome/Edge required for live CDP Time-Machine & ContextBridge test")
async def test_live_cdp_mog_time_machine_rewind_and_clean_page_context_bridge() -> None:
    """End-to-end live headless Chromium verification of MoG DOM snap, Time-Machine DOM undo, and ContextBridge table extraction."""
    events: list[OverlayEvent] = []
    guard = SafetyGuard()
    guard.set_state(AgentState.WATCHING)
    fg_mapper = CoordinateMapper(MonitorRect(0, 0, 1280, 800))
    fg_actor = DesktopActor(mapper=fg_mapper, guard=guard, emit_overlay=events.append, dry_run=False, confirm_sensitive=False)
    bg_ws = BackgroundWorkspace(guard=guard, emit_overlay=events.append, dry_run=False)
    routed_actor = WorkspaceRoutedActor(fg_actor=fg_actor, bg_workspace=bg_ws, background_mode=True)
    routed_streamer = WorkspaceRoutedStreamer(ScreenStreamer(), bg_ws, lambda: routed_actor.effective_background_active)
    disp = ToolDispatcher(
        actor=routed_actor,  # type: ignore[arg-type]
        grounder=VisualGrounder(Config(grounder="none"), routed_streamer),  # type: ignore[arg-type]
        emit_overlay=events.append,
        mog_enabled=True,
    )

    try:
        # Open built-in Slides Studio in Background Workspace
        r_open = await disp.dispatch("launch_app", {"app": "powerpoint"})
        assert r_open["status"] == "ok"

        # 1) Deliberately aim 40 units ABOVE the title input box (`y=110` instead of inside `#stitle`), relying on MoG Structural Snap!
        r_type1 = await disp.dispatch(
            "type_text",
            {"x": 520, "y": 115, "target": "幻灯片标题输入框", "text": "CoDive 2026 架构汇报", "clear_first": True},
        )
        assert r_type1["status"] == "ok"
        assert r_type1.get("mog") in ("structural_snap", "structural_verified")

        # 2) ContextBridge `grab_context(source='page')` reads exact slide field text without OCR!
        ctx1 = await disp.dispatch("grab_context", {"source": "page"})
        assert ctx1["status"] == "ok"
        assert "CoDive 2026 架构汇报" in ctx1["content"]

        # 3) Oops! Agent overwrites the title with wrong text -> user triggers Time-Machine `/undo` ("撤回刚才那步")!
        await disp.dispatch(
            "type_text",
            {"x": 520, "y": 165, "target": "幻灯片标题输入框", "text": "误删后的错误标题", "clear_first": True},
        )
        ctx_bad = await disp.dispatch("grab_context", {"source": "page"})
        assert "误删后的错误标题" in ctx_bad["content"]

        assert is_undo_utterance("撤回刚才那步") is True
        handled = _handle_runtime_command(
            "撤回刚才那步",
            routed_actor,  # type: ignore[arg-type]
            guard,
            events.append,
            region_lens=disp.region_lens,
            time_machine=disp.time_machine,
        )
        assert handled is True

        # Verify DOM input value snapped right back to "CoDive 2026 架构汇报"!
        ctx_restored = await disp.dispatch("grab_context", {"source": "page"})
        assert "CoDive 2026 架构汇报" in ctx_restored["content"]
        assert "误删后的错误标题" not in ctx_restored["content"]
    finally:
        bg_ws.close()


def test_ambient_context_intent_and_undo_utterance_detection() -> None:
    assert detect_ambient_context_intent("把我现在选中的这段会议纪要提炼成两页 PPT") == "selection"
    assert detect_ambient_context_intent("把剪贴板里的报错信息粘到记事本里") == "clipboard"
    assert detect_ambient_context_intent("帮我打开浏览器搜索天气") is None
    assert is_undo_utterance("撤回") is True
    assert is_undo_utterance("撤销上一步！") is True
    assert is_undo_utterance("/undo 2") is True


def test_pyqt6_region_selector_and_capsule_undo_buttons() -> None:
    import sys
    from PyQt6.QtWidgets import QApplication
    from nano_skydive.overlay import SkydiveCommandBar, SkydiveOverlay
    from nano_skydive.protocol import CollabMode

    app = QApplication.instance() or QApplication(sys.argv[:1])
    submitted: list[str] = []
    ov = SkydiveOverlay(MonitorRect(0, 0, 1280, 800), exclude_from_capture=False)
    bar = SkydiveCommandBar(
        monitor_geo=ov.geometry(),
        initial_mode=CollabMode.AUTO,
        on_submit_command=submitted.append,
        on_toggle_mic=lambda _: None,
        on_toggle_tts=lambda _: None,
        on_toggle_pause=lambda: None,
        on_quit=lambda: None,
        exclude_from_capture=False,
    )
    ov.attach_command_bar(bar)
    try:
        bar._click_undo()
        assert "/undo" in submitted

        bar._click_region()
        assert "/region pick" in submitted

        ov.push(OverlayEvent("region_badge", {"active": True, "x1": 200, "y1": 200, "x2": 800, "y2": 700}))
        ov._tick()
        app.processEvents()
        assert bar._region_active is True
        assert ov._active_region_norm == (200.0, 200.0, 800.0, 700.0)

        bar._click_region()
        assert "/region clear" in submitted
    finally:
        ov.close()


def test_package_version_exports_and_cli_version_flag(capsys: pytest.CaptureFixture[str]) -> None:
    import codive
    from nano_skydive.main import build_parser

    assert codive.__version__ == "0.5.0"
    assert codive.__org__ == "HKUSTDial"
    assert "HKUSTDial/CoDive" in codive.__repo_url__
    assert hasattr(codive, "TemporalFrameCodec")
    assert hasattr(codive, "StructuralGrounder")

    with pytest.raises(SystemExit) as exc:
        build_parser().parse_args(["--version"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "codive 0.5.0 (HKUSTDial)" in out


