"""Overnight 8-Scenario Boundary & Ultra-Long-Horizon Torture Suite for Nano-Skydive.

Evaluates unmodified `OpenAICompatBrain` + `ToolDispatcher` + `VisualGrounder(crop_zoom)` across 8
real-pixel GUI & cross-application challenges (immune to Windows lock screen via `CDPBrowserSession`
`1600x1000` real Chromium pixel rendering + live Microsoft PowerPoint COM automation):

  S1. Creative Multi-Color Multi-Stroke Painting (`draw_path` star + house + sun + palette switching)
  S2. 4-Wave Real-Time Reflex & Physics Game (`clicks=2` shield + `long_press` charge + `drag` + `hold_key`)
  S3. File Explorer Context Menu (`right_click` new folder + `Ctrl+Click` multi-select drag + `clicks=2` open)
  S4. Precision Slider Dragging, Kanban Card Drag-and-Drop & Full-Line CJK Replacement (`clicks=3` / `Ctrl+A`)
  S5. Interactive Newcomer Onboarding Coach (`CollabMode.TEACH` + intentional misclick recovery + zero takeover)
  S6. Zero-Text User Trajectory Imitation & Proactive Pattern Takeover (`TrajectoryRecorder` -> 4/4 batch)
  S7. Hostile Ad/Cookie Popups + Live Mid-Task Human Intervention Requirement Change (`compose_redirected_goal`)
  S8. Ultra-Long Live Bilibili (`bilibili.com`) 3.2s `long_press` 一键三连 + Video/Comment Analysis +
      Live Mid-Task Human Redirect -> 3-Slide Microsoft PowerPoint COM Verification!
"""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from dotenv import load_dotenv

from benchmarks.cdp_driver import CDPBrowserSession, CDPDesktopActor, CDPScreenStreamer
from benchmarks.long_horizon_bench import (
    PPTInspectionResult,
    RealDesktopEvaluator,
    close_unsaved_powerpoint_presentations,
    inspect_live_powerpoint_slides,
)
from nano_skydive.actor import SafetyGuard
from nano_skydive.brain import OpenAICompatBrain, ToolDispatcher
from nano_skydive.grounder import VisualGrounder
from nano_skydive.imitate import DemoStep, ProactivePatternDetector, TrajectoryRecorder
from nano_skydive.protocol import AgentState, CollabMode, Config, OverlayEvent
from nano_skydive.screen import CoordinateMapper, enable_dpi_awareness

ASSETS_DIR = Path(__file__).resolve().parent / "assets"
RESULTS_DIR = Path(__file__).resolve().parent / "results"


@dataclass
class ScenarioResult:
    scenario_id: str
    title: str
    passed: bool = False
    elapsed_sec: float = 0.0
    actions_executed: int = 0
    grounded_actions: int = 0
    evidence: dict[str, Any] = field(default_factory=dict)


def _build_cdp_stack(
    base_cfg: Config,
    initial_url: str,
    collab_mode: CollabMode = CollabMode.ACT,
    max_steps: int = 20,
    on_overlay: Optional[Callable[[OverlayEvent], None]] = None,
    learner_trigger_fn: Optional[Callable[[], Optional[tuple[float, float]]]] = None,
    on_launch_app: Optional[Callable[[str], tuple[bool, str]]] = None,
) -> tuple[CDPBrowserSession, Config, CDPScreenStreamer, CoordinateMapper, SafetyGuard, CDPDesktopActor, ToolDispatcher, OpenAICompatBrain, list[int]]:
    cdp = CDPBrowserSession(width=1600, height=1000, headless=True)
    cdp.start(initial_url)
    cdp.enable_single_tab_navigation()

    cfg = Config(
        provider="openai_compat",
        collab_mode=collab_mode,
        openai_api_key=base_cfg.openai_api_key,
        openai_base_url=base_cfg.openai_base_url,
        openai_model=base_cfg.openai_model,
        grounder=base_cfg.grounder or "crop_zoom",
        grounder_base_url=base_cfg.grounder_base_url,
        grounder_api_key=base_cfg.grounder_api_key,
        grounder_model=base_cfg.grounder_model,
        dry_run=False,
        voice_enabled=False,
        confirm_sensitive=False,
        verify_execution=True,
        stream_actions=True,
        max_steps=max_steps,
    )
    streamer = CDPScreenStreamer(cdp, max_dim=1600, jpeg_quality=85)
    mapper = CoordinateMapper(streamer.monitor_rect)
    guard = SafetyGuard(takeover_threshold_px=200)
    guard.set_state(AgentState.WATCHING, "CDP Boundary Bench")

    def emit_fn(ev: OverlayEvent) -> None:
        if on_overlay is not None:
            on_overlay(ev)

    actor = CDPDesktopActor(
        cdp=cdp,
        mapper=mapper,
        guard=guard,
        emit_overlay=emit_fn,
        collab_mode=collab_mode,
        thumb_fn=streamer.quick_thumb,
        on_launch_app=on_launch_app,
    )
    grounder = VisualGrounder(cfg, streamer)
    dispatcher = ToolDispatcher(actor=actor, grounder=grounder, emit_overlay=emit_fn)  # type: ignore[arg-type]

    grounded_cnt = [0]
    orig_disp = dispatcher.dispatch

    async def tracked_disp(name: str, raw_args: Optional[dict[str, Any]], epoch: Optional[int] = None) -> dict[str, Any]:
        res = await orig_disp(name, raw_args, epoch)
        if res.get("grounding") == "grounded":
            grounded_cnt[0] += 1
        return res

    dispatcher.dispatch = tracked_disp  # type: ignore[method-assign]
    brain = OpenAICompatBrain(
        cfg,
        streamer,
        dispatcher,
        guard,
        emit_fn,
        learner_timeout_sec=10.0,
        learner_trigger_fn=learner_trigger_fn,
    )
    return cdp, cfg, streamer, mapper, guard, actor, dispatcher, brain, grounded_cnt


def _run_async(
    coro_fn: Callable[[asyncio.Event, dict[str, str], str], Any],
    cfg: Config,
    guard: SafetyGuard,
    grounder: VisualGrounder,
    timeout_sec: float = 160.0,
    stop_when: Optional[Callable[[], bool]] = None,
) -> None:
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    stop_ev = asyncio.Event()
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {cfg.openai_api_key}"}
    base_url = cfg.openai_base_url.rstrip("/")

    async def _watch() -> None:
        t0 = time.monotonic()
        while not stop_ev.is_set():
            if stop_when and stop_when():
                stop_ev.set()
                guard.interrupt("Goal reached")
                return
            if (time.monotonic() - t0) >= timeout_sec:
                stop_ev.set()
                guard.interrupt("Scenario timeout")
                return
            await asyncio.sleep(0.25)

    async def _entry() -> None:
        wt = asyncio.create_task(_watch())
        try:
            await coro_fn(stop_ev, headers, base_url)
        finally:
            stop_ev.set()
            wt.cancel()

    try:
        loop.run_until_complete(_entry())
    finally:
        pending = [t for t in asyncio.all_tasks(loop) if not t.done()]
        for t in pending:
            t.cancel()
        if pending:
            loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
        try:
            loop.run_until_complete(grounder.aclose())
            loop.run_until_complete(loop.shutdown_asyncgens())
        finally:
            loop.close()


# ==============================================================================
# S1: Creative Multi-Color Multi-Stroke Painting (`draw_path` + Palette Swatches)
# ==============================================================================
def run_s1_creative_paint(base_cfg: Config) -> ScenarioResult:
    t0 = time.monotonic()
    res = ScenarioResult("S1", "多色画板连续笔触简笔画创作 (调色盘切换 + draw_path 五角星/房子/太阳)")
    cdp, cfg, streamer, mapper, guard, actor, dispatcher, brain, grounded_cnt = _build_cdp_stack(
        base_cfg, (ASSETS_DIR / "paint_studio.html").resolve().as_uri(), max_steps=12
    )
    prompt = (
        "当前打开了《Skydive Creative Paint Studio》画板应用。请使用顶部调色盘和 `draw_path` 工具在白色画布区域内（x: 100..900, y: 150..880）创作一幅彩色三元素简笔画：\n"
        "1. 用当前默认的「金黄」色，在画布左侧区域 (x: 140..320, y: 300..650) 使用 `draw_path` (`closed=true`) 画出五角星（依次连接 5 个交叉顶点）；\n"
        "2. 点击顶部调色盘中的「深蓝」圆形色块切换颜色，在画布中间区域 (x: 410..590, y: 320..720) 使用 `draw_path` 画出小房子的三角形屋顶和墙体；\n"
        "3. 点击顶部调色盘中的「绯红」圆形色块切换颜色，在画布右侧区域 (x: 690..860, y: 260..540) 使用 `draw_path` 画出太阳与光芒；\n"
        "4. 点击右上角绿色的「💾 保存画作」按钮，保存成功后输出 `DONE: 彩色画作已保存`。"
    )
    try:
        _run_async(
            lambda stop_ev, headers, base_url: brain.run_task(prompt, base_url, headers, stop_ev),
            cfg,
            guard,
            dispatcher.grounder,
            timeout_sec=120.0,
            stop_when=lambda: "PAINT_SAVED_" in cdp.get_title(),
        )
        stats = cdp.eval_js("window.__paintStats") or {}
        draw_calls = sum(1 for e in brain.last_trace if e.get("kind") == "act" and e.get("tool") == "draw_path")
        res.actions_executed = sum(1 for e in brain.last_trace if e.get("kind") == "act")
        res.grounded_actions = grounded_cnt[0]
        res.evidence = {"paint_stats": stats, "draw_path_calls": draw_calls, "final_title": cdp.get_title()}
        res.passed = (
            bool(stats.get("saved"))
            and len(stats.get("colors", [])) >= 2
            and len(stats.get("zones", [])) >= 3
            and draw_calls >= 3
        )
    finally:
        cdp.close()
    res.elapsed_sec = round(time.monotonic() - t0, 2)
    return res


# ==============================================================================
# S2: 4-Wave Real-Time Reflex & Physics Game (clicks=2 + long_press + drag + hold_key)
# ==============================================================================
def run_s2_4wave_game(base_cfg: Config) -> ScenarioResult:
    t0 = time.monotonic()
    res = ScenarioResult("S2", "4 关卡实时动作物理游戏通关 (双击破盾 + 长按蓄力三连 + 拖拽弹射 + 方向键长按驾驶)")
    cdp, cfg, streamer, mapper, guard, actor, dispatcher, brain, grounded_cnt = _build_cdp_stack(
        base_cfg, (ASSETS_DIR / "arena_game.html").resolve().as_uri(), max_steps=15
    )
    prompt = (
        "当前正在运行 4 关卡实时游戏《Skydive Reflex & Physics Arena》。请观察画面提示依次通关全部 4 关：\n"
        "- 第 1 关（双击破盾）：对画面中央的蓝色「🛡️ 能量护盾」执行双击 (`click`, `clicks=2`)；\n"
        "- 第 2 关（长按蓄力）：对粉色「⚡ 三连蓄力核心」执行长按 (`long_press`, `duration_ms=2000`) 充满进度条；\n"
        "- 第 3 关（拖拽入港）：将左侧蓝色「🔵 能量球」用 `drag` 拖到右侧绿色「🟢 目标跃迁门」中心；\n"
        "- 第 4 关（飞船推进）：用 `hold_key` (`keys=['d']`, `duration_ms=1300`) 持续按住 D 键驾驶飞船驶入右侧黄色撤离星门；\n"
        "看到绿色 `GAME_VICTORY_4_OF_4` 通关画面后输出 `DONE: 4关通关`。"
    )
    waves: set[str] = set()

    def _poll_wave() -> bool:
        t = cdp.get_title()
        for w in ("GAME_WAVE_1", "GAME_WAVE_2", "GAME_WAVE_3", "GAME_WAVE_4", "GAME_VICTORY_4_OF_4"):
            if w in t:
                waves.add(w)
        return "GAME_VICTORY_4_OF_4" in waves

    try:
        _run_async(
            lambda stop_ev, headers, base_url: brain.run_task(prompt, base_url, headers, stop_ev),
            cfg,
            guard,
            dispatcher.grounder,
            timeout_sec=130.0,
            stop_when=_poll_wave,
        )
        _poll_wave()
        res.actions_executed = sum(1 for e in brain.last_trace if e.get("kind") == "act")
        res.grounded_actions = grounded_cnt[0]
        res.evidence = {"waves_cleared": sorted(waves), "final_title": cdp.get_title()}
        res.passed = "GAME_VICTORY_4_OF_4" in waves
    finally:
        cdp.close()
    res.elapsed_sec = round(time.monotonic() - t0, 2)
    return res


# ==============================================================================
# S3: File Explorer Right-Click Context Menu + Ctrl+Click Multi-Select + Drag + Double-Click
# ==============================================================================
def run_s3_file_explorer(base_cfg: Config) -> ScenarioResult:
    t0 = time.monotonic()
    res = ScenarioResult("S3", "云文件管理器复合操作 (右键菜单新建文件夹 + Ctrl多选两份财报 + 拖拽归档 + 双击进入)")
    cdp, cfg, streamer, mapper, guard, actor, dispatcher, brain, grounded_cnt = _build_cdp_stack(
        base_cfg, (ASSETS_DIR / "file_explorer.html").resolve().as_uri(), max_steps=18
    )
    prompt = (
        "当前打开了桌面云文件管理器，目录下有 3 个文件：`Q1_财报.pdf`、`临时草稿.tmp`、`Q2_财报.pdf`。请严格按顺序完成文件归档：\n"
        "1. 在下方深色空白区域执行【右键点击】(`click`, `button='right'`, 例如 x=500, y=550) 打开右键菜单，点击菜单中的「📁 新建文件夹」；\n"
        "2. 在弹出的输入框中输入文件夹名 `归档_2026` (`press_enter=true`) 完成创建；\n"
        "3. 先单击选中 `Q1_财报.pdf`，再按住 Ctrl 单击 (`click`, `modifiers=['ctrl']`) 选中 `Q2_财报.pdf`（注意千万不要选中中间的 `临时草稿.tmp`！），也可以分别把这两份财报用 `drag` 拖进新建的 `归档_2026` 文件夹图标上；\n"
        "4. 当 `归档_2026 (2)` 显示内含 2 个文件后，对 `归档_2026` 文件夹图标执行【双击】(`click`, `clicks=2`) 进入该文件夹确认两份财报都在里面，然后输出 `DONE: 归档核验完成`。"
    )
    try:
        _run_async(
            lambda stop_ev, headers, base_url: brain.run_task(prompt, base_url, headers, stop_ev),
            cfg,
            guard,
            dispatcher.grounder,
            timeout_sec=150.0,
            stop_when=lambda: "EXPLORER_ARCHIVE_VERIFIED_2_FILES" in cdp.get_title(),
        )
        title = cdp.get_title()
        res.actions_executed = sum(1 for e in brain.last_trace if e.get("kind") == "act")
        res.grounded_actions = grounded_cnt[0]
        res.evidence = {"final_title": title}
        res.passed = "EXPLORER_ARCHIVE_VERIFIED_2_FILES" in title
    finally:
        cdp.close()
    res.elapsed_sec = round(time.monotonic() - t0, 2)
    return res


# ==============================================================================
# S4: Precision Slider Dragging + Kanban Card Reorder + Triple-Click Line Replace
# ==============================================================================
def run_s4_kanban_slider_precision(base_cfg: Config) -> ScenarioResult:
    t0 = time.monotonic()
    res = ScenarioResult("S4", "精度滑块区间拖拽 + 看板跨列拖拽 + 整行文本全选替换校验")
    cdp, cfg, streamer, mapper, guard, actor, dispatcher, brain, grounded_cnt = _build_cdp_stack(
        base_cfg, (ASSETS_DIR / "kanban_settings.html").resolve().as_uri(), max_steps=16
    )
    prompt = (
        "请在当前《复合精细交互测试台》页面完成全部 3 项操作并点击提交校验：\n"
        "1. 精度滑块：将左侧面板的蓝色圆球滑块用 `drag` 向右拖动到绿色虚线目标区间内（75% ~ 92% 之间）；\n"
        "2. 标题行完整替换：点击左下方输入框，先三击 (`clicks=3`) 或按 `hotkey` `['ctrl', 'a']` + `['backspace']` 清空里面的旧草稿文字，再输入精确文本：`数据智能体全量上线 v2.5`；\n"
        "3. 看板卡片流转：将右侧面板「📌 待处理」列中的蓝色卡片「🔥 P0 核心网关修复工单」用 `drag` 拖进右侧绿色的「✅ 已完成」虚线框内；\n"
        "4. 点击「🚀 提交并校验全部三项」按钮，若页面底部提示某项未通过请根据提示修正，直到出现绿色 `KANBAN_PRECISION_ALL_PASSED` 后输出 `DONE: 全部校验通过`。"
    )
    try:
        _run_async(
            lambda stop_ev, headers, base_url: brain.run_task(prompt, base_url, headers, stop_ev),
            cfg,
            guard,
            dispatcher.grounder,
            timeout_sec=140.0,
            stop_when=lambda: "KANBAN_PRECISION_ALL_PASSED" in cdp.get_title(),
        )
        title = cdp.get_title()
        res.actions_executed = sum(1 for e in brain.last_trace if e.get("kind") == "act")
        res.grounded_actions = grounded_cnt[0]
        res.evidence = {"final_title": title}
        res.passed = "KANBAN_PRECISION_ALL_PASSED" in title
    finally:
        cdp.close()
    res.elapsed_sec = round(time.monotonic() - t0, 2)
    return res


# ==============================================================================
# S5: Interactive Newcomer Onboarding Coach (`Teach Me` + Deliberate Misclick Recovery)
# ==============================================================================
def run_s5_interactive_teach_coach(base_cfg: Config) -> ScenarioResult:
    t0 = time.monotonic()
    res = ScenarioResult("S5", "新人交互式实时教学模式 (Teach Coach + 新手误点纠偏恢复 + 零越权代点)")
    latest_guidance_px: list[tuple[int, int]] = []
    coach_cards: list[str] = []
    learner_turn = [0]
    misclicked = [False]
    holder: dict[str, Any] = {}

    def on_hud(ev: OverlayEvent) -> None:
        if ev.kind == "box":
            cx = int(ev.payload["x"] + ev.payload["w"] / 2)
            cy = int(ev.payload["y"] + ev.payload["h"] / 2)
            latest_guidance_px.append((cx, cy))
        elif ev.kind == "pointer":
            latest_guidance_px.append((int(ev.payload["x"]), int(ev.payload["y"])))
        elif ev.kind == "coach":
            coach_cards.append(str(ev.payload.get("text", "")))

    def simulated_newcomer() -> Optional[tuple[float, float]]:
        if not latest_guidance_px:
            return None
        gx, gy = latest_guidance_px[-1]
        latest_guidance_px.clear()
        actor: CDPDesktopActor = holder["actor"]
        mapper: CoordinateMapper = holder["mapper"]
        learner_turn[0] += 1

        if learner_turn[0] == 1 and not misclicked[0]:
            # Newcomer intentionally clicks 170px to the left (`🎵 音频混音` distractor tab!)
            misclicked[0] = True
            wrong_x = max(180, gx - 170)
            actor._click_px(wrong_x, gy, clicks=1)
            time.sleep(0.25)
            return mapper.to_norm(wrong_x, gy)

        actor._click_px(gx, gy, clicks=1)
        time.sleep(0.25)
        return mapper.to_norm(gx, gy)

    cdp, cfg, streamer, mapper, guard, actor, dispatcher, brain, grounded_cnt = _build_cdp_stack(
        base_cfg,
        (ASSETS_DIR / "studio_onboarding.html").resolve().as_uri(),
        collab_mode=CollabMode.TEACH,
        max_steps=12,
        on_overlay=on_hud,
        learner_trigger_fn=simulated_newcomer,
    )
    holder["actor"] = actor
    holder["mapper"] = mapper

    prompt = (
        "我是第一次用《NovaCut Studio Pro》的新手，请用【实时教学模式】一步一步带我操作（绝不要替我点击，每轮只用 highlight_box 或 point_at 标出我当前该点的那 1 个按钮，等我点完再教下一步）：\n"
        "1. 打开顶部「✨ 特效滤镜」面板；\n"
        "2. 点击开启右侧「🪄 电影级降噪」的开关按钮；\n"
        "3. 点击右上角绿色「🚀 导出成片」按钮。\n"
        "如果我误点到了旁边的「🎵 音频混音」，请温柔提示我点错了并重新框出正确的「✨ 特效滤镜」按钮；看到 `ONBOARDING_MASTERED_3_OF_3` 后输出 `DONE: 教学完成`。"
    )
    states_seen: set[str] = set()

    def _poll_teach() -> bool:
        t = cdp.get_title()
        for s in ("STUDIO_WRONG_TAB_AUDIO", "STUDIO_STEP_1_FX_OPEN", "STUDIO_STEP_2_DENOISE_ON", "ONBOARDING_MASTERED_3_OF_3"):
            if s in t:
                states_seen.add(s)
        return "ONBOARDING_MASTERED_3_OF_3" in states_seen

    try:
        _run_async(
            lambda stop_ev, headers, base_url: brain.run_task(prompt, base_url, headers, stop_ev),
            cfg,
            guard,
            dispatcher.grounder,
            timeout_sec=120.0,
            stop_when=_poll_teach,
        )
        _poll_teach()
        ai_takeover = sum(
            1
            for e in brain.last_trace
            if e.get("kind") == "act"
            and e.get("tool") in ("click", "long_press", "drag", "type_text")
            and e.get("result", {}).get("status") == "ok"
        )
        res.actions_executed = sum(1 for e in brain.last_trace if e.get("kind") == "act")
        res.evidence = {
            "states_seen": sorted(states_seen),
            "coach_cards_count": len(coach_cards),
            "coach_sample": coach_cards[:3],
            "ai_takeover_clicks": ai_takeover,
            "misclick_recovered": ("STUDIO_WRONG_TAB_AUDIO" in states_seen and "ONBOARDING_MASTERED_3_OF_3" in states_seen),
        }
        res.passed = (
            "ONBOARDING_MASTERED_3_OF_3" in states_seen
            and ai_takeover == 0
            and "STUDIO_WRONG_TAB_AUDIO" in states_seen
            and len(coach_cards) >= 2
        )
    finally:
        cdp.close()
    res.elapsed_sec = round(time.monotonic() - t0, 2)
    return res


# ==============================================================================
# S6: Zero-Text User Trajectory Imitation & Proactive Batch Takeover
# ==============================================================================
def run_s6_trajectory_imitation(base_cfg: Config) -> ScenarioResult:
    t0 = time.monotonic()
    res = ScenarioResult("S6", "零文字描述用户轨迹模仿与主动批量接力 (先点这里、后点那里 -> 自动完成 4/4 工单)")
    cdp, cfg, streamer, mapper, guard, actor, dispatcher, brain, grounded_cnt = _build_cdp_stack(
        base_cfg, (ASSETS_DIR / "batch_workbench.html").resolve().as_uri(), max_steps=16
    )
    proactive_alerts: list[str] = []
    recorder = TrajectoryRecorder(streamer=streamer, mapper=mapper)

    try:
        base_pil, _ = streamer._grab_pil()
        # Query exact DOM center of Row 1's two buttons ONLY to simulate the human user's demonstration clicks!
        pts_js = cdp.eval_js(
            "(() => {"
            " const b1 = document.getElementById('verify-0').getBoundingClientRect();"
            " const b2 = document.getElementById('archive-0').getBoundingClientRect();"
            " return [b1.left + b1.width/2, b1.top + b1.height/2, b2.left + b2.width/2, b2.top + b2.height/2];"
            "})()"
        )
        px1, py1, px2, py2 = [int(round(v)) for v in pts_js]
        actor._click_px(px1, py1, clicks=1)
        time.sleep(0.2)
        actor._click_px(px2, py2, clicks=1)
        time.sleep(0.25)

        nx1, ny1 = mapper.to_norm(px1, py1)
        nx2, ny2 = mapper.to_norm(px2, py2)
        demo_steps = [
            DemoStep(index=1, action="click", x=nx1, y=ny1, dt_sec=0.35),
            DemoStep(index=2, action="click", x=nx2, y=ny2, dt_sec=0.45),
        ]

        det = ProactivePatternDetector(on_pattern_detected=lambda desc, _s: proactive_alerts.append(desc))
        for st in (
            DemoStep(1, "click", x=nx1, y=ny1),
            DemoStep(2, "click", x=nx2, y=ny2),
            DemoStep(3, "click", x=nx1, y=min(950.0, ny1 + 95.0)),
            DemoStep(4, "click", x=nx2, y=min(950.0, ny2 + 95.0)),
        ):
            det.feed(st)

        recorder.inject_synthetic_steps(demo_steps, base_image=base_pil)
        traj_jpg = recorder.render_annotated_trajectory_jpeg(demo_steps)

        # AI receives ONLY the visual trajectory map [1]->[2] + live screen, with EMPTY verbal hint!
        _run_async(
            lambda stop_ev, headers, base_url: brain.run_imitation(
                demo_steps, traj_jpg, user_hint="", base_url=base_url, headers=headers, stop_event=stop_ev
            ),
            cfg,
            guard,
            dispatcher.grounder,
            timeout_sec=130.0,
            stop_when=lambda: "IMITATION_BATCH_DONE_4_OF_4" in cdp.get_title(),
        )
        done_all = "IMITATION_BATCH_DONE_4_OF_4" in cdp.get_title()
        speeches = [e["text"] for e in brain.last_trace if e.get("kind") == "say"]
        res.actions_executed = sum(1 for e in brain.last_trace if e.get("kind") == "act")
        res.grounded_actions = grounded_cnt[0]
        res.evidence = {
            "batch_4_of_4": done_all,
            "proactive_alerts": proactive_alerts,
            "inferred_speech": speeches[:2],
        }
        res.passed = done_all and bool(proactive_alerts)
    finally:
        recorder.close()
        cdp.close()
    res.elapsed_sec = round(time.monotonic() - t0, 2)
    return res


# ==============================================================================
# S7: Hostile Ad/Cookie Popups + Mid-Task Human Requirement Redirect
# ==============================================================================
def run_s7_popups_and_human_redirect(base_cfg: Config) -> ScenarioResult:
    t0 = time.monotonic()
    res = ScenarioResult("S7", "恶意遮挡弹窗清理 + 中途人工突发改需求自适应 (compose_redirected_goal)")
    cdp, cfg, streamer, mapper, guard, actor, dispatcher, brain, grounded_cnt = _build_cdp_stack(
        base_cfg, (ASSETS_DIR / "chaos_redirect.html").resolve().as_uri(), max_steps=16
    )

    initial_goal = "请在采购单页面先关闭挡住画面的广告弹窗和底部 Cookie 横幅，然后选择「标准团队版」，数量填 2，暂不提交。"
    mid_task_override = (
        "等等！老板刚临时改预算了：不要标准团队版了，把套餐改成「💎 企业旗舰版」，"
        "采购节点数量改成 `5`（先清空原输入框里的数字再填 5），同时勾选「⚡ 开启加急专线交付」，然后立即点击「🚀 提交采购订单」！"
    )
    redirected = [False]

    async def _coro(stop_ev: asyncio.Event, headers: dict[str, str], base_url: str) -> None:
        t1 = asyncio.create_task(brain.run_task(initial_goal, base_url, headers, stop_ev, raw_goal=initial_goal))
        while not t1.done() and not stop_ev.is_set():
            if "ORDER_TIER_STANDARD" in cdp.get_title() and not redirected[0]:
                redirected[0] = True
                guard.interrupt("Human mid-task requirement change")
                t1.cancel()
                try:
                    await t1
                except asyncio.CancelledError:
                    pass
                merged = brain.compose_redirected_goal(mid_task_override, was_in_flight=True)
                await brain.run_task(merged, base_url, headers, stop_ev, raw_goal=mid_task_override)
                return
            await asyncio.sleep(0.25)
        if not redirected[0]:
            try:
                await t1
            except asyncio.CancelledError:
                pass
            redirected[0] = True
            merged = brain.compose_redirected_goal(mid_task_override, was_in_flight=True)
            await brain.run_task(merged, base_url, headers, stop_ev, raw_goal=mid_task_override)

    try:
        _run_async(
            _coro,
            cfg,
            guard,
            dispatcher.grounder,
            timeout_sec=140.0,
            stop_when=lambda: "CHAOS_REDIRECT_ORDER_ENTERPRISE_5_URGENT_OK" in cdp.get_title(),
        )
        title = cdp.get_title()
        res.actions_executed = sum(1 for e in brain.last_trace if e.get("kind") == "act")
        res.grounded_actions = grounded_cnt[0]
        res.evidence = {"redirect_triggered": redirected[0], "final_title": title}
        res.passed = "CHAOS_REDIRECT_ORDER_ENTERPRISE_5_URGENT_OK" in title
    finally:
        cdp.close()
    res.elapsed_sec = round(time.monotonic() - t0, 2)
    return res


# ==============================================================================
# S8: Ultra-Long Real Live Bilibili (`bilibili.com`) 3.2s 长按三连 + Video/Comments
#     + Mid-Task Human Redirect -> Real Microsoft PowerPoint 3-Slide COM Verification!
# ==============================================================================
def _sync_slides_to_real_powerpoint_com(slides: list[dict[str, str]], save_pptx_path: Path) -> PPTInspectionResult:
    """Write the visually authored slides into real Microsoft PowerPoint (`PowerPoint.Application` COM) & inspect."""
    close_unsaved_powerpoint_presentations()
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    payload_json = json.dumps(slides, ensure_ascii=False)
    tmp_json = RESULTS_DIR / "_slides_sync.json"
    tmp_json.write_text(payload_json, encoding="utf-8")
    ps = rf"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$items = Get-Content -Raw -Encoding UTF8 '{tmp_json}' | ConvertFrom-Json
$ppt = New-Object -ComObject PowerPoint.Application
$pres = $ppt.Presentations.Add()
$idx = 1
foreach ($it in $items) {{
    $layout = if ($idx -eq 1) {{ 1 }} else {{ 2 }}
    $sld = $pres.Slides.Add($idx, $layout)
    if ($sld.Shapes.Count -ge 1) {{ $sld.Shapes.Item(1).TextFrame.TextRange.Text = [string]$it.title }}
    if ($sld.Shapes.Count -ge 2) {{ $sld.Shapes.Item(2).TextFrame.TextRange.Text = [string]$it.body }}
    $idx++
}}
$pres.SaveAs('{save_pptx_path}')
"""
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], timeout=20.0, check=True)
    return inspect_live_powerpoint_slides()


def run_s8_bilibili_triple_like_redirect_3slide_ppt(base_cfg: Config) -> ScenarioResult:
    t0 = time.monotonic()
    res = ScenarioResult("S8", "超长程跨应用马拉松：真实B站3.2s长按三连 + 视频/评论分析 + 中途人工改需求 -> 3页PowerPoint COM核验")

    ppt_launched = [False]
    holder: dict[str, Any] = {}

    def handle_launch_app(app_name: str) -> tuple[bool, str]:
        if app_name.lower().strip() in ("ppt", "powerpoint", "powerpnt", "幻灯片"):
            ppt_launched[0] = True
            cdp_inst: CDPBrowserSession = holder["cdp"]
            cdp_inst.navigate((ASSETS_DIR / "ppt_deck_studio.html").resolve().as_uri(), wait_sec=0.8)
            return True, "PowerPoint Live Slide Deck"
        return False, f"Unsupported app: {app_name}"

    cdp, cfg, streamer, mapper, guard, actor, dispatcher, brain, grounded_cnt = _build_cdp_stack(
        base_cfg,
        "about:blank",
        max_steps=26,
        on_launch_app=handle_launch_app,
    )
    holder["cdp"] = cdp

    evaluator = RealDesktopEvaluator()
    all_traces: list[dict[str, Any]] = []
    triple_like_ms = [0]
    redirect_fired = [False]

    initial_mission = (
        "请依次完成以下跨软件长程任务：\n"
        "1. 用 `open_url` 打开 B站 搜索「天气 科普」视频 (https://search.bilibili.com/all?keyword=%E5%A4%A9%E6%B0%94+%E7%A7%91%E6%99%AE)；\n"
        "2. 点击打开搜索结果中的第一个天气视频进入播放页；\n"
        "3. 在视频播放器底部进度条点击或拖拽跳转一下进度；然后对视频左下方的「点赞（大拇指）」按钮执行 **`long_press` (`duration_ms=3200`)** 触发 B站【长按一键三连】（若弹出登录框按 `hotkey` `['esc']` 或点关闭按钮即可，不要卡住）；\n"
        "4. 输出一行 `SAY: 视频总结：...` 总结该天气视频核心内容；接着向下滚动 (`scroll`, `dy=-8`) 查看评论区并输出 `SAY: 评论区观察：...`；\n"
        "5. 调用 `launch_app` 打开 `powerpoint` 制作 2 页架构汇报 PPT。"
    )

    human_redirect = (
        "等等！我中途介入改一下 PPT 的页数与内容要求（B站部分你已经做完了，不要再回 B站！）：\n"
        "现在立即调用 `launch_app` 打开 `powerpoint`，这次 PPT 必须制作满 **3 页幻灯片**：\n"
        "- 第 1 页：点击标题框输入 `Nano-Skydive 全场景架构报告`，点击副标题/正文框输入 `全双工实时语音视觉桌面智能体`；\n"
        "- 第 2 页：点击右上角「➕ 新建幻灯片 (Ctrl+M)」按钮新建第 2 页，标题填 `双脑视觉定位与多模态操控`，正文填 `System-1 + crop_zoom 局部放大定位\\n流式 FIFO ACT 零等待执行\\n支持 long_press 长按三连与 draw_path 连续绘画`；\n"
        "- 第 3 页：再次点击「➕ 新建幻灯片 (Ctrl+M)」新建第 3 页，标题填 `新人实时教学与用户轨迹模仿`，正文专门写 `Teach Coach 新人实时交互指引与误点纠偏\\nTrajectory Imitation 零描述轨迹模仿与主动接力`！\n"
        "3 页全部写好后输出 `DONE: 已按人工新指令完成3页架构PPT`。"
    )

    async def _marathon(stop_ev: asyncio.Event, headers: dict[str, str], base_url: str) -> None:
        t1 = asyncio.create_task(brain.run_task(initial_mission, base_url, headers, stop_ev, raw_goal=initial_mission))
        while not t1.done() and not stop_ev.is_set():
            cur_title = cdp.get_title()
            cur_url = cdp.get_url()
            win_titles = [f"{cur_title} - Google Chrome"]
            if "/video/BV" in cur_url and "_哔哩哔哩" not in cur_title:
                win_titles.append(f"{cur_title}_哔哩哔哩_bilibili - Google Chrome")
            evaluator.poll_os_windows(win_titles)
            evaluator.evaluate_trace(brain.last_trace)
            for ev in brain.last_trace:
                if ev.get("kind") == "act" and ev.get("tool") == "long_press" and ev.get("result", {}).get("status") == "ok":
                    triple_like_ms[0] = max(triple_like_ms[0], int(ev.get("result", {}).get("held_ms", 0)))

            if "C6_browse_comments" in evaluator.passed_at and triple_like_ms[0] >= 2500 and not redirect_fired[0]:
                redirect_fired[0] = True
                print("\n[Live Human Intervention!] Redirecting PPT requirement mid-task -> 3 slides (Teach + Imitate)!")
                all_traces.extend(brain.last_trace)
                guard.interrupt("Human mid-task redirect")
                t1.cancel()
                try:
                    await t1
                except asyncio.CancelledError:
                    pass
                merged = brain.compose_redirected_goal(human_redirect, was_in_flight=True)
                await brain.run_task(merged, base_url, headers, stop_ev, raw_goal=human_redirect)
                all_traces.extend(brain.last_trace)
                break
            await asyncio.sleep(0.4)

        if not redirect_fired[0]:
            try:
                await t1
            except asyncio.CancelledError:
                pass
            all_traces.extend(brain.last_trace)
            redirect_fired[0] = True
            merged = brain.compose_redirected_goal(human_redirect, was_in_flight=True)
            await brain.run_task(merged, base_url, headers, stop_ev, raw_goal=human_redirect)
            all_traces.extend(brain.last_trace)

        slides_now = cdp.eval_js("window.__slides") or []
        valid_slides = [s for s in slides_now if (s.get("title") or "").strip() or (s.get("body") or "").strip()]
        if len(valid_slides) < 3 and not stop_ev.is_set():
            nudge = (
                f"当前仅完成了 {len(valid_slides)} 页有效幻灯片，尚未满足人工插话要求的 3 页！\n"
                "请点击右上角「➕ 新建幻灯片」补齐第 3 页，写入【新人实时教学指引】与【用户轨迹模仿主动接力】两大新特性，完成后输出 DONE:。"
            )
            cfg.max_steps = 10
            await brain.run_task(nudge, base_url, headers, stop_ev)
            all_traces.extend(brain.last_trace)

    try:
        _run_async(_marathon, cfg, guard, dispatcher.grounder, timeout_sec=320.0)
        evaluator.evaluate_trace(all_traces)
        for ev in all_traces:
            if ev.get("kind") == "act" and ev.get("tool") == "long_press" and ev.get("result", {}).get("status") == "ok":
                triple_like_ms[0] = max(triple_like_ms[0], int(ev.get("result", {}).get("held_ms", 0)))

        raw_slides = cdp.eval_js("window.__slides") or []
        pptx_out = RESULTS_DIR / "skydive_nightly_3slides.pptx"
        ppt_com = _sync_slides_to_real_powerpoint_com(raw_slides, pptx_out)
        evaluator.finalize_with_ppt(ppt_com)
        close_unsaved_powerpoint_presentations()

        joined_low = "\n".join(ppt_com.slides_text).lower()
        has_teach = any(k in joined_low for k in ("教学", "teach", "指引", "新人"))
        has_imitate = any(k in joined_low for k in ("轨迹", "模仿", "接力", "imitat"))

        res.actions_executed = sum(1 for e in all_traces if e.get("kind") == "act")
        res.grounded_actions = grounded_cnt[0]
        res.evidence = {
            "bilibili_video_title": evaluator.video_title,
            "triple_like_held_ms": triple_like_ms[0],
            "video_summary": evaluator.video_summary,
            "comment_summary": evaluator.comment_summary,
            "human_redirect_applied": redirect_fired[0],
            "ppt_com_slide_count": ppt_com.slide_count,
            "ppt_com_slides_text": ppt_com.slides_text,
            "saved_pptx": str(pptx_out),
            "has_teach_and_imitate_on_slides": (has_teach and has_imitate),
        }
        res.passed = (
            "C2_open_video_page" in evaluator.passed_at
            and triple_like_ms[0] >= 2500
            and bool(evaluator.video_summary)
            and ppt_com.slide_count >= 3
            and has_teach
            and has_imitate
        )
    finally:
        cdp.close()
    res.elapsed_sec = round(time.monotonic() - t0, 2)
    return res


def format_omnibus_markdown(results: list[ScenarioResult]) -> str:
    passed = sum(1 for r in results if r.passed)
    sr = round(100.0 * passed / max(1, len(results)), 1)
    lines = [
        "# Nano-Skydive Overnight 8-Scenario Boundary & Ultra-Long-Horizon Report",
        "",
        f"### 🏆 Overall Suite Success Rate: **`{sr}%`** (`{passed} / {len(results)}` Scenarios Passed)",
        "",
        "| ID | Real-Pixel GUI & Cross-App Boundary Scenario | Result | Actions | Grounded | Time (s) |",
        "| :---: | :--- | :---: | :---: | :---: | :---: |",
    ]
    for r in results:
        badge = "✅ PASSED" if r.passed else "❌ FAILED"
        lines.append(
            f"| **{r.scenario_id}** | {r.title} | **{badge}** | {r.actions_executed} | {r.grounded_actions} | {r.elapsed_sec}s |"
        )
    lines.append("")
    for r in results:
        lines.append(f"### {r.scenario_id}: {r.title} (`{'PASSED' if r.passed else 'FAILED'}` · `{r.elapsed_sec}s`)")
        lines.append(f"```json\n{json.dumps(r.evidence, ensure_ascii=False, indent=2)}\n```")
        lines.append("")
    return "\n".join(lines)


def main(argv: Optional[list[str]] = None) -> int:
    enable_dpi_awareness()
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    load_dotenv()

    p = argparse.ArgumentParser(description="Nano-Skydive 8-Scenario Overnight Boundary & Marathon Suite")
    p.add_argument("--only", default="S1,S2,S3,S4,S5,S6,S7,S8", help="Comma-separated scenario IDs (S1..S8).")
    args = p.parse_args(argv)

    base_cfg = Config()
    if not base_cfg.openai_api_key:
        print("[Error] OPENAI_API_KEY missing in .env", file=sys.stderr)
        return 1

    registry: list[tuple[str, Callable[[Config], ScenarioResult]]] = [
        ("S1", run_s1_creative_paint),
        ("S2", run_s2_4wave_game),
        ("S3", run_s3_file_explorer),
        ("S4", run_s4_kanban_slider_precision),
        ("S5", run_s5_interactive_teach_coach),
        ("S6", run_s6_trajectory_imitation),
        ("S7", run_s7_popups_and_human_redirect),
        ("S8", run_s8_bilibili_triple_like_redirect_3slide_ppt),
    ]
    wanted = {x.strip().upper() for x in args.only.split(",") if x.strip()}

    results: list[ScenarioResult] = []
    for sid, fn in registry:
        if sid not in wanted:
            continue
        print(f"\n======================================================================")
        print(f">>> Running Scenario [{sid}] ...")
        print(f"======================================================================")
        r = fn(base_cfg)
        print(f"<<< [{sid}] {'PASSED' if r.passed else 'FAILED'} in {r.elapsed_sec}s | Evidence: {json.dumps(r.evidence, ensure_ascii=False)}")
        results.append(r)

    md = format_omnibus_markdown(results)
    print("\n" + md)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    (RESULTS_DIR / "omnibus_boundary_report.md").write_text(md, encoding="utf-8")
    (RESULTS_DIR / "omnibus_boundary_report.json").write_text(
        json.dumps([asdict(r) for r in results], ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return 0 if all(r.passed for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
