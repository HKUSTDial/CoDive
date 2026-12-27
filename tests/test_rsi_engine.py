"""Comprehensive unit & integration tests for the 4-Layer RSI (Recursive Self-Improvement) Engine."""

from __future__ import annotations

import asyncio
import io
import math
import sys
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageDraw

from nano_skydive.actor import DesktopActor, SafetyGuard
from nano_skydive.background import BackgroundWorkspace, WorkspaceRoutedActor, WorkspaceRoutedStreamer
from nano_skydive.brain import ToolDispatcher
from nano_skydive.grounder import VisualGrounder
from nano_skydive.protocol import CollabMode, Config, MonitorRect, OverlayEvent
from nano_skydive.rsi import (
    BackgroundSelfPlayEvolver,
    RSIEngine,
    TrajectorySkillCompiler,
    compute_patch_dhash,
)
from nano_skydive.screen import CoordinateMapper, ScreenStreamer


def _render_ui_frame_jpeg(btn_norm_x: float, btn_norm_y: float, w: int = 1280, h: int = 800) -> bytes:
    """Render a synthetic dark desktop frame with a distinctive textured button at `(btn_norm_x, btn_norm_y)`."""
    img = Image.new("RGB", (w, h), (15, 23, 42))
    draw = ImageDraw.Draw(img)
    cx = int(round((btn_norm_x / 1000.0) * w))
    cy = int(round((btn_norm_y / 1000.0) * h))
    # Distinctive two-tone button + icon cross + border so 64-bit dHash is crisp and unique
    draw.rectangle((cx - 32, cy - 16, cx + 32, cy + 16), fill=(16, 185, 129), outline=(255, 255, 255), width=2)
    draw.rectangle((cx - 28, cy - 12, cx - 6, cy + 12), fill=(6, 78, 59))
    draw.ellipse((cx + 4, cy - 8, cx + 20, cy + 8), fill=(254, 240, 138))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def test_l1_spatial_bias_and_affordance_dhash_relocation(tmp_path: Path) -> None:
    store = tmp_path / "rsi_l1.json"
    rsi = RSIEngine(storage_path=store, enabled=True)

    # 1. Learn consistent model offset (+30, -20) from two missed -> hit self-corrections
    rsi.record_spatial_correction("deepseek-flash", "bilibili.com", miss_xy=(400.0, 500.0), hit_xy=(430.0, 480.0))
    rsi.record_spatial_correction("deepseek-flash", "bilibili.com", miss_xy=(600.0, 300.0), hit_xy=(632.0, 282.0))

    refined, meta = rsi.refine_coordinates(
        "deepseek-flash",
        "bilibili.com",
        "click",
        {"x": 200.0, "y": 400.0, "target": "未知新按钮"},
    )
    assert meta.get("rsi_calibration") == "spatial_bias"
    assert abs(refined["x"] - 230.0) <= 6.0
    assert abs(refined["y"] - 380.0) <= 6.0

    # 2. Record visual AffordanceAnchor at (500, 350), then shift UI button to (542, 376) and verify dHash relocation!
    frame1 = _render_ui_frame_jpeg(500.0, 350.0)
    dhash1 = compute_patch_dhash(frame1, 500.0, 350.0)
    assert len(dhash1) == 16
    rsi.record_affordance_hit("bilibili.com", "一键点赞按钮", 500.0, 350.0, frame_jpeg=frame1)

    frame_shifted = _render_ui_frame_jpeg(542.0, 376.0)
    relocated, meta_vis = rsi.refine_coordinates(
        "deepseek-flash",
        "bilibili.com",
        "click",
        {"x": 495.0, "y": 345.0, "target": "一键点赞按钮"},
        frame_jpeg=frame_shifted,
    )
    assert meta_vis.get("rsi_calibration") == "affordance_visual_dhash"
    assert math.hypot(relocated["x"] - 542.0, relocated["y"] - 376.0) <= 12.0

    # 3. Verify stale affordance demotion after repeated misses
    for _ in range(4):
        rsi.record_affordance_miss("bilibili.com", "一键点赞按钮")
    _, meta_after_rot = rsi.refine_coordinates(
        "deepseek-flash",
        "bilibili.com",
        "click",
        {"x": 495.0, "y": 345.0, "target": "一键点赞按钮"},
    )
    assert meta_after_rot.get("rsi_calibration") != "affordance_anchor"


@pytest.mark.asyncio
async def test_l2_trajectory_skill_compiler_parameterization_and_self_healing(tmp_path: Path) -> None:
    store = tmp_path / "rsi_l2.json"
    rsi = RSIEngine(storage_path=store, enabled=True)

    # Noisy 5-step trajectory:
    # - 1 dead-end missed click (`verified_change=False`) -> pruned!
    # - 1 fragile titlebar click ("最小化微信") -> upgraded to `window_control(action='minimize', title='微信')`!
    # - 1 focus click + 1 long `type_text` containing user query "大模型评测" -> merged into atomic `paste_text` + `{query}` slot!
    # - 1 submit click -> preserved!
    raw_goal = "最小化微信，然后在检索框输入 大模型评测这个超长主题词组进行深度对比分析 并点击提交按钮"
    long_topic = "大模型评测这个超长主题词组进行深度对比分析"
    noisy_history: list[dict[str, Any]] = [
        {"tool": "click", "args": {"x": 910, "y": 18, "target": "最小化微信"}, "result": {"status": "ok", "verified_change": False}},
        {"tool": "click", "args": {"x": 925, "y": 16, "target": "最小化微信"}, "result": {"status": "ok", "verified_change": True}},
        {"tool": "click", "args": {"x": 420, "y": 260, "target": "检索输入框"}, "result": {"status": "ok", "verified_change": True}},
        {"tool": "type_text", "args": {"text": long_topic, "press_enter": False}, "result": {"status": "ok", "verified_change": True}},
        {"tool": "click", "args": {"x": 620, "y": 260, "target": "提交按钮"}, "result": {"status": "ok", "verified_change": True}},
    ]

    obs = rsi.observe_episode(
        raw_goal=raw_goal,
        model_name="deepseek-flash",
        app_domain="research.local",
        action_history=noisy_history,
        succeeded=True,
        elapsed_ms=9400.0,
    )
    sk = obs["compiled_skill"]
    assert sk is not None
    assert sk.raw_steps_before == 5
    # 5 noisy steps pruned & merged down to 3 clean steps: window_control -> paste_text({query}) -> click(提交)
    assert [s.tool for s in sk.steps] == ["window_control", "paste_text", "click"]
    assert sk.steps[0].args["action"] == "minimize"
    assert "query" in sk.parameters
    assert sk.steps[1].args["text"] == "{query}"

    # Reload from disk and verify persistence + dynamic tool schema
    rsi_reloaded = RSIEngine(storage_path=store, enabled=True)
    schemas = rsi_reloaded.dynamic_tool_schemas("research.local", "最小化微信，然后在检索框输入 具身智能 并点击提交按钮")
    assert any(s["name"] == sk.skill_id for s in schemas)

    # Execute compiled skill with a brand-new slot argument!
    executed_calls: list[tuple[str, dict[str, Any]]] = []
    guard = SafetyGuard()

    async def fake_dispatch(t: str, a: dict[str, Any], _ep: Any) -> dict[str, Any]:
        executed_calls.append((t, a))
        return {"status": "ok", "verified_change": True}

    res_ok = await rsi_reloaded.execute_skill(
        sk.skill_id,
        params={"query": "具身智能最新进展"},
        dispatch_step_fn=fake_dispatch,
        guard=guard,
    )
    assert res_ok["status"] == "ok"
    assert res_ok["steps_executed"] == 3
    assert executed_calls[1][0] == "paste_text"
    assert executed_calls[1][1]["text"] == "具身智能最新进展"

    # Simulate UI redesign breaking step 2 (`verified_change=False`) -> must trigger self-healing visual fallback!
    async def broken_ui_dispatch(t: str, _a: dict[str, Any], _ep: Any) -> dict[str, Any]:
        if t == "paste_text":
            return {"status": "ok", "verified_change": False}
        return {"status": "ok", "verified_change": True}

    res_fb = await rsi_reloaded.execute_skill(
        sk.skill_id,
        params={"query": "测试改版回退"},
        dispatch_step_fn=broken_ui_dispatch,
        guard=guard,
    )
    assert res_fb["status"] == "skill_partial_fallback"
    assert res_fb["failed_at_step"] == 2
    assert res_fb["failed_tool"] == "paste_text"


def test_l3_policy_gene_barge_in_stagnation_and_gated_pruning(tmp_path: Path) -> None:
    store = tmp_path / "rsi_l3.json"
    rsi = RSIEngine(storage_path=store, enabled=True)

    # 1. Human barge-in + partner mouse click simultaneously teaches L3 PolicyGene AND L1 SpatialBias!
    gene1 = rsi.record_human_barge_in(
        app_domain="bilibili.com",
        prev_goal="给这个视频点赞",
        human_correction="先按Esc快捷键关掉登录弹窗再点",
        interrupted_action={"tool": "click", "args": {"x": 310.0, "y": 640.0, "target": "点赞按钮"}},
        partner_clicks=[(338.0, 622.0)],
        model_name="deepseek-flash",
    )
    assert gene1 is not None
    assert gene1.preferred_tool == "hotkey"

    # Domain-scoped retrieval: appears on bilibili.com, does NOT pollute unrelated excel.local!
    add_bili, _, gids_bili = rsi.build_prompt_addendum("bilibili.com", "帮我给视频点赞")
    add_other, _, gids_other = rsi.build_prompt_addendum("excel.local", "计算季度销售额总和")
    assert gene1.gene_id in gids_bili
    assert "Esc" in add_bili
    assert gene1.gene_id not in gids_other
    assert add_other == ""

    # 2. Gated Pruning: if a policy gene repeatedly leads to failed/interrupted episodes, auto-retire it!
    for _ in range(5):
        rsi.observe_episode(
            raw_goal="给视频点赞",
            model_name="deepseek-flash",
            app_domain="bilibili.com",
            action_history=[
                {"tool": "click", "args": {"x": 100, "y": 100}, "result": {"status": "ok", "verified_change": False}},
                {"tool": "click", "args": {"x": 102, "y": 102}, "result": {"status": "ok", "verified_change": False}},
            ],
            succeeded=False,
            elapsed_ms=2000.0,
            active_gene_ids=[gene1.gene_id],
            had_human_barge_in=True,
        )
    assert rsi.policies[gene1.gene_id].status == "retired"
    _, _, gids_after = rsi.build_prompt_addendum("bilibili.com", "帮我给视频点赞")
    assert gene1.gene_id not in gids_after


@pytest.mark.asyncio
async def test_l4_background_self_play_evolver_3_epoch_curve(tmp_path: Path) -> None:
    store = tmp_path / "rsi_l4.json"
    rsi = RSIEngine(storage_path=store, enabled=True)
    guard = SafetyGuard()
    events: list[OverlayEvent] = []
    fg_mapper = CoordinateMapper(MonitorRect(0, 0, 1280, 800))
    fg_actor = DesktopActor(mapper=fg_mapper, guard=guard, emit_overlay=events.append, dry_run=True)
    bg = BackgroundWorkspace(guard=guard, emit_overlay=events.append, dry_run=True)
    actor = WorkspaceRoutedActor(fg_actor=fg_actor, bg_workspace=bg, background_mode=True)
    fg_streamer = ScreenStreamer(monitor_index=1)
    streamer = WorkspaceRoutedStreamer(fg_streamer=fg_streamer, bg_workspace=bg, use_bg_fn=lambda: True)
    cfg = Config(provider="mock", dry_run=True)
    grounder = VisualGrounder(cfg, streamer)
    dispatcher = ToolDispatcher(actor=actor, grounder=grounder, emit_overlay=events.append, rsi_engine=rsi, model_name="deepseek-flash")

    try:
        evolver = BackgroundSelfPlayEvolver(rsi=rsi, bg_workspace=bg, dispatcher=dispatcher, guard=guard)
        report = await evolver.run_curriculum(rounds=3, model_name="deepseek-flash")
        assert len(report) == 3
        assert all(r["verified_ok"] for r in report)
        # Strict monotonic improvement: Epoch 1 (cold) -> Epoch 2 (calibrated+policy) -> Epoch 3 (1-call compiled skill!)
        assert report[0]["llm_turns"] > report[1]["llm_turns"] > report[2]["llm_turns"] == 1
        assert report[2]["tool_calls"] == 1
        assert report[2]["used_skill_id"].startswith("skill_")
    finally:
        bg.close()


def test_command_bar_rsi_badge_ui() -> None:
    from PyQt6.QtCore import QRect
    from PyQt6.QtWidgets import QApplication
    from nano_skydive.overlay import SkydiveCommandBar

    _app = QApplication.instance() or QApplication(sys.argv[:1])
    toggled: list[bool] = []
    bar = SkydiveCommandBar(
        monitor_geo=QRect(0, 0, 1920, 1080),
        initial_mode=CollabMode.AUTO,
        on_submit_command=lambda _: None,
        on_toggle_mic=lambda _: None,
        on_toggle_tts=lambda _: None,
        on_toggle_pause=lambda: None,
        on_quit=lambda: None,
        on_toggle_rsi=toggled.append,
        rsi_active=True,
        rsi_skills_count=0,
        exclude_from_capture=False,
    )
    assert bar.rsi_btn.text() == "✦ 进化"
    bar.update_rsi_badge({"enabled": True, "skills_count": 4, "policies_count": 2, "affordances_count": 7})
    assert bar.rsi_btn.text() == "✦ 进化·4"
    bar._click_rsi()
    assert toggled == [False]
    assert bar.rsi_btn.text() == "进化"
    bar.close()


def test_codive_package_and_env_compat(monkeypatch: pytest.MonkeyPatch) -> None:
    import codive
    import nano_skydive

    assert codive.__version__ == nano_skydive.__version__
    assert tuple(int(x) for x in codive.__version__.split(".")[:2]) >= (0, 5)
    monkeypatch.setenv("CODIVE_PROVIDER", "openai_compat")
    monkeypatch.setenv("CODIVE_OPENAI_MODEL", "deepseek-flash")
    cfg = codive.Config()
    assert cfg.provider == "openai_compat"
    assert cfg.openai_model == "deepseek-flash"
