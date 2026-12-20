"""Live 3-Epoch RSI Learning Curve Benchmark (Real Headless Chromium CDP + Live VLM Brain).

Measures quantitative Recursive Self-Improvement across 3 consecutive runs of a multi-step
GUI task with distinct parameter values inside the zero-interference BackgroundWorkspace:
  - Epoch 1 (Cold Start): Raw multi-turn visual exploration & modal obstacle handling -> compiles L1/L2/L3 memory
  - Epoch 2 (Parameterized Generalization): Reuses compiled RSI skill & learned policy on a NEW topic
  - Epoch 3 (Layout-Shifted Self-Verification): Executes on a shifted UI (+32px) with dHash visual relocation
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv

from nano_skydive.actor import DesktopActor, SafetyGuard
from nano_skydive.background import BackgroundWorkspace, WorkspaceRoutedActor, WorkspaceRoutedStreamer
from nano_skydive.brain import OpenAICompatBrain, ToolDispatcher
from nano_skydive.coords import infer_coord_profile, recommended_max_frame_dim
from nano_skydive.grounder import VisualGrounder
from nano_skydive.protocol import CollabMode, Config, OverlayEvent
from nano_skydive.rsi import BackgroundSelfPlayEvolver, RSIEngine, build_rsi_gym_data_url
from nano_skydive.screen import CoordinateMapper, ScreenStreamer


async def run_live_vlm_3_epoch_benchmark(store_path: Path) -> list[dict]:
    load_dotenv()
    cfg = Config()
    cfg.voice_enabled = False
    cfg.overlay_enabled = False
    cfg.background_mode = True
    cfg.collab_mode = CollabMode.ACT
    cfg.max_steps = 12
    active_model = cfg.openai_model
    resolved_coord = infer_coord_profile(active_model, cfg.provider, cfg.coord_space)
    cfg.max_frame_dim = recommended_max_frame_dim(resolved_coord, cfg.max_frame_dim)

    events: list[OverlayEvent] = []
    guard = SafetyGuard()
    fg_streamer = ScreenStreamer(monitor_index=1, max_dim=cfg.max_frame_dim)
    fg_mapper = CoordinateMapper(fg_streamer.monitor_rect)
    fg_actor = DesktopActor(mapper=fg_mapper, guard=guard, emit_overlay=events.append, dry_run=False, verify_execution=True, thumb_fn=fg_streamer.quick_thumb)
    bg = BackgroundWorkspace(guard=guard, emit_overlay=events.append, dry_run=False)
    actor = WorkspaceRoutedActor(fg_actor=fg_actor, bg_workspace=bg, background_mode=True)
    streamer = WorkspaceRoutedStreamer(fg_streamer=fg_streamer, bg_workspace=bg, use_bg_fn=lambda: True)
    rsi = RSIEngine(storage_path=store_path, enabled=True)
    grounder = VisualGrounder(cfg, streamer)
    dispatcher = ToolDispatcher(
        actor=actor,
        grounder=grounder,
        emit_overlay=events.append,
        coord_profile=resolved_coord,
        rsi_engine=rsi,
        model_name=active_model,
    )
    brain = OpenAICompatBrain(cfg, streamer, dispatcher, guard, events.append)
    evolver = BackgroundSelfPlayEvolver(rsi=rsi, bg_workspace=bg, dispatcher=dispatcher, guard=guard)

    base_url = cfg.openai_base_url.rstrip("/")
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {cfg.openai_api_key}"}

    topics = ["多模态GUI智能体", "递归自我进化架构", "零干扰后台沙盒"]
    results: list[dict] = []

    try:
        stop_ev = asyncio.Event()
        # Warm up headless Chromium CDP before starting benchmark timer
        await asyncio.to_thread(bg.execute, "open_url", {"url": build_rsi_gym_data_url(shift_px=0)}, 0)
        await asyncio.to_thread(bg.capture_stream_frame, True)
        brain.perception.start(stop_ev)

        for idx, topic in enumerate(topics):
            shift_px = 32 if idx == 2 else 0
            gym_url = build_rsi_gym_data_url(shift_px=shift_px)
            await asyncio.to_thread(bg.execute, "open_url", {"url": gym_url}, 0)
            await asyncio.sleep(0.45)
            # Ensure rolling perception buffer holds the freshly navigated Gym frame
            fresh_fr = await asyncio.to_thread(streamer.capture_stream_frame, True)
            if fresh_fr is not None:
                brain.perception._latest = fresh_fr
                brain.perception._latest_ts = time.monotonic()

            goal = (
                f"当前在工单自动化演练台页面：如果画面上有登录提醒弹窗请先关闭它，"
                f"然后在检索/工单关键词输入框中输入“{topic}”，点击“确认提交工单”按钮，再点击“★ 标记重点”按钮，全部完成后输出 DONE。"
            )
            t0 = time.monotonic()
            await brain.run_task(goal, base_url, headers, stop_ev, raw_goal=goal)
            elapsed_ms = round((time.monotonic() - t0) * 1000.0, 1)
            dom = await asyncio.to_thread(evolver.read_gym_dom_state)

            act_events = [e for e in brain.last_trace if e.get("kind") == "act"]
            used_skill = any(e.get("tool") == "run_skill" or str(e.get("tool", "")).startswith("skill_") for e in act_events)
            ok = bool(dom.get("modalOpen") is False and topic in str(dom.get("submittedText", "")) and dom.get("starred") is True)
            results.append({
                "epoch": idx + 1,
                "topic": topic,
                "ui_shift_px": shift_px,
                "vlm_actions_emitted": len(act_events),
                "used_compiled_skill": used_skill,
                "elapsed_ms": elapsed_ms,
                "verified_dom_success": ok,
                "dom_state": dom,
                "rsi_stats": rsi.stats_summary(),
            })
            print(
                f"[Live VLM Epoch {idx + 1}] actions={len(act_events)} | used_skill={used_skill} | "
                f"elapsed={elapsed_ms:.0f}ms | verified_ok={ok} | dom={dom}"
            )
        brain.perception.stop()
    finally:
        bg.close()
    return results


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--live-vlm", action="store_true", help="Run with live configured VLM API key from .env")
    ap.add_argument("--out", default="", help="Optional JSON output report path")
    args = ap.parse_args()

    with tempfile.TemporaryDirectory() as td:
        store_path = Path(td) / "rsi_bench_memory.json"
        if args.live_vlm:
            rows = asyncio.run(run_live_vlm_3_epoch_benchmark(store_path))
        else:
            load_dotenv()
            cfg = Config(overlay_enabled=False, voice_enabled=False, background_mode=True)
            guard = SafetyGuard()
            bg = BackgroundWorkspace(guard=guard, emit_overlay=lambda _: None, dry_run=False)
            fg_s = ScreenStreamer(monitor_index=1)
            fg_a = DesktopActor(CoordinateMapper(fg_s.monitor_rect), guard, lambda _: None, dry_run=True)
            actor = WorkspaceRoutedActor(fg_a, bg, background_mode=True)
            streamer = WorkspaceRoutedStreamer(fg_s, bg, use_bg_fn=lambda: True)
            rsi = RSIEngine(storage_path=store_path, enabled=True)
            disp = ToolDispatcher(actor, VisualGrounder(cfg, streamer), lambda _: None, rsi_engine=rsi, model_name="rsi-gym")
            try:
                evolver = BackgroundSelfPlayEvolver(rsi, bg, disp, guard)
                rows = asyncio.run(evolver.run_curriculum(rounds=3, model_name="rsi-gym"))
            finally:
                bg.close()

        print("\n" + json.dumps(rows, ensure_ascii=False, indent=2))
        if args.out:
            Path(args.out).write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
