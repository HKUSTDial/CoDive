"""CLI & Console-Free Desktop GUI entrypoint (HUD + Floating Spotlight Command & Voice Bar)."""

from __future__ import annotations

import argparse
import asyncio
import os
import queue
import signal
import sys
import threading
from typing import Any, Optional

from dotenv import load_dotenv

from .actor import DesktopActor, SafetyGuard
from .audio import VoiceListener
from .background import BackgroundWorkspace, WorkspaceRoutedActor, WorkspaceRoutedStreamer
from .brain import DemoBrain, GeminiLiveBrain, OpenAICompatBrain, OpenAIRealtimeBrain, ToolDispatcher
from .coords import VALID_COORD_PROFILES, infer_coord_profile, recommended_max_frame_dim
from .edge_jev import EdgeJevBrain
from .grounder import VisualGrounder
from .imitate import TrajectoryRecorder
from .mesh import MultiDeviceDispatcher, SkydiveMeshHub
from .mobile_adb import connect_wireless_adb
from .onboarding import apply_consumer_defaults_and_saved_key, has_usable_api_key
from .overlay import (
    NullOverlay,
    SkydiveApiKeyDialog,
    SkydiveBackgroundPopup,
    SkydiveCommandBar,
    SkydiveConfirmDialog,
    SkydiveMeshPanel,
    SkydiveOverlay,
)
from .protocol import AgentState, CollabMode, Config, OverlayEvent
from .rsi import BackgroundSelfPlayEvolver, RSIEngine
from .screen import CoordinateMapper, ScreenStreamer, enable_dpi_awareness


def _ensure_stdio_for_pythonw() -> None:
    """Prevent print(..., flush=True) errors when launched console-free via pythonw.exe on Windows."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")


def build_parser() -> argparse.ArgumentParser:
    from . import __org__, __version__

    p = argparse.ArgumentParser(
        prog="codive",
        description="CoDive — A Full-Duplex Computer Agent That Works With You (HKUST(GZ) DIAL Lab).",
    )
    p.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"codive {__version__} ({__org__})",
    )
    p.add_argument("--provider", choices=["gemini", "openai", "openai_compat", "edge_jev", "mock"], help="System-1 model provider (`edge_jev` = 100%% offline low-power System-1 engine).")
    p.add_argument("--mode", choices=["auto", "act", "teach", "collab", "imitate"], help="Collaboration mode (Act / Teach / Collab / Imitate).")
    p.add_argument("--base-url", help="Base URL for openai_compat provider.")
    p.add_argument("--model", help="Override model name for the selected provider.")
    p.add_argument("--task", help="Execute an initial instruction immediately and exit.")
    p.add_argument("--mic", action="store_true", help="Start hands-free microphone voice listening immediately.")
    p.add_argument("--setup-key", action="store_true", help="Open the 1-step DeepSeek API key setup card on startup.")
    p.add_argument("--pro-ui", action="store_true", help="Show all developer pills (RSI, Region, Foreground/Background, Imitate) in drawer.")
    p.add_argument("--no-bar", action="store_true", help="Hide the bottom floating Spotlight command & voice dock.")
    p.add_argument("--demo", action="store_true", help="Run zero-API-key visual HUD & Tutor showcase (safe dry-run).")
    p.add_argument("--demo-once", action="store_true", help="Run visual demo tour once and exit automatically.")
    p.add_argument("--dry-run", action="store_true", help="Visualize clicks/actions on HUD without OS input injection.")
    p.add_argument("--text-only", action="store_true", help="Mute AI voice output and disable mic audio.")
    p.add_argument("--no-overlay", action="store_true", help="Run headless without desktop HUD or floating bar.")
    p.add_argument("--capture-overlay", action="store_true", help="Make HUD & floating bar visible to OBS / screen recorders.")
    p.add_argument("--grounder", choices=["auto", "none", "crop_zoom", "openai_compat", "gemini"], help="System-2 high-res grounder (default: auto = MoG Structural Snap + UI-Zoomer).")
    p.add_argument("--no-mog", action="store_true", help="Disable zero-latency Mixture-of-Grounding (CDP DOM / Win32 structural control snap).")
    p.add_argument(
        "--region",
        nargs=4,
        type=float,
        metavar=("X1", "Y1", "X2", "Y2"),
        help="Scope vision & clicks to normalized [0..1000] Spotlight region (privacy shield + high-res zoom).",
    )
    p.add_argument("--grounder-strict", action="store_true", help="Abort click instead of falling back if grounder fails.")
    p.add_argument("--grounder-url", help="Base URL for openai_compat grounder (e.g. Ollama / vLLM / UI-TARS).")
    p.add_argument("--grounder-model", help="Model name for System-2 visual grounder.")
    p.add_argument("--no-verify", action="store_true", help="Disable post-action screen-diff execution verification.")
    p.add_argument("--no-stream-actions", action="store_true", help="Use standard tool_calls instead of streaming ACT: lines.")
    p.add_argument("--no-delta-focus", action="store_true", help="Disable P-frame foveated visual delta compression & changed-region zoom.")
    p.add_argument("--no-speculative", action="store_true", help="Disable P-frame residual-gated predictive multi-action execution.")
    p.add_argument("--monitor", type=int, help="Target monitor index (1 = primary monitor).")
    p.add_argument("--fps", type=float, help="Screen streaming frame rate (default: 1.0 FPS).")
    p.add_argument("--no-confirm", action="store_true", help="Skip confirmation hold on sensitive actions.")
    p.add_argument("--mesh", action="store_true", help="Enable SDP/1.0 Multi-Device Synergy Hub (Android Phone <-> PC).")
    p.add_argument("--no-mesh", action="store_true", help="Disable SDP/1.0 Multi-Device Synergy Hub.")
    p.add_argument("--mesh-port", type=int, help="TCP port for SDP/1.0 HTTP + WebSocket Hub (default: 8765).")
    p.add_argument("--mesh-token", help="Pairing token for SDP/1.0 Mobile Cockpit (auto-generated if omitted).")
    p.add_argument("--adb-connect", help="Connect to an Android phone over Wireless ADB (e.g. 192.168.0.108:5555).")
    p.add_argument("--adb-pair", nargs=2, metavar=("IP_PORT", "CODE"), help="Pair Android 11+ Wireless Debugging (ip:pair_port 6_digit_code).")
    p.add_argument("--no-adb", action="store_true", help="Disable automatic USB/Wireless ADB Android discovery.")
    p.add_argument("--yield-sec", type=float, help="Seconds to return mouse permission to human on movement before auto-resuming (default: 2.0).")
    p.add_argument("--no-phantom-cursor", action="store_true", help="Disable instant cursor snap-back after AI clicks.")
    p.add_argument("--background", action="store_true", help="Run PC tasks in zero-interference Background Workspace (default).")
    p.add_argument("--foreground", action="store_true", help="Operate directly on foreground Windows desktop instead of Background Workspace.")
    p.add_argument("--no-auto-popup", action="store_true", help="Do not automatically pop up Background Workspace preview on completion.")
    p.add_argument(
        "--coord-space",
        choices=list(VALID_COORD_PROFILES),
        help="Coordinate harness space: auto (default), norm_1000 (Qwen), image_px (GPT/Terra/DeepSeek), claude_px (720p/WXGA), norm_1 (Kimi), vp_1080p, vp_720p, gemini_yx.",
    )
    p.add_argument("--no-rsi", action="store_true", help="Disable Recursive Self-Improvement (RSI) online calibration, skill compilation, and policy learning.")
    p.add_argument("--rsi-path", help="Custom JSON storage path for RSI memory store (default: ~/.nano_skydive/rsi/memory_v1.json).")
    p.add_argument(
        "--evolve",
        nargs="?",
        const=3,
        type=int,
        metavar="ROUNDS",
        help="Run zero-interference RSI Self-Play Evolution curriculum inside Background Workspace (default: 3 epochs) and exit.",
    )
    p.add_argument(
        "--jev-backend",
        choices=["auto", "onnx", "http", "llm_logit", "lite"],
        help="Offline EdgeJev System-1 backend (auto = ONNX INT8 if available else Lite INT8 NumPy).",
    )
    p.add_argument("--jev-model-path", help="Path to custom INT8/FP32 ONNX System-1 decision model (e.g. Laya / EdgeJev .onnx).")
    p.add_argument("--jev-url", help="Local yzfly/edgejev HTTP microservice URL (e.g. http://127.0.0.1:8787).")
    p.add_argument("--jev-threshold", type=float, help="Calibrated confidence gate tau_conf for Tier-2 escalation (default: 0.40).")
    p.add_argument("--jev-l2-url", help="Optional local Tier-2 micro-VLM/LLM OpenAI-compatible URL (e.g. Ollama http://127.0.0.1:11434/v1).")
    p.add_argument("--jev-l2-model", help="Optional local Tier-2 micro-VLM/LLM model name (e.g. qwen2.5vl:3b or ui-tars:2b).")
    return p


def load_config(argv: Optional[list[str]] = None) -> tuple[Config, argparse.Namespace]:
    load_dotenv()
    args = build_parser().parse_args(argv)
    cfg = Config()

    if args.provider:
        cfg.provider = args.provider
    if args.mode:
        cfg.collab_mode = CollabMode(args.mode)
    if args.demo or args.demo_once:
        cfg.demo_mode = True
        cfg.provider = "mock"
    if args.base_url:
        cfg.openai_base_url = args.base_url
    if args.model:
        if cfg.provider == "gemini":
            cfg.gemini_model = args.model
            cfg.gemini_text_model = args.model
        else:
            cfg.openai_model = args.model
    if args.task:
        cfg.initial_task = args.task
    if args.dry_run:
        cfg.dry_run = True
    if args.text_only:
        cfg.voice_enabled = False
    if args.no_overlay:
        cfg.overlay_enabled = False
    if args.grounder:
        cfg.grounder = args.grounder
    if getattr(args, "no_mog", False):
        cfg.mog_enabled = False
    if args.grounder_strict:
        cfg.grounder_strict = True
    if args.grounder_url:
        cfg.grounder_base_url = args.grounder_url
    if args.grounder_model:
        cfg.grounder_model = args.grounder_model
    if args.no_verify:
        cfg.verify_execution = False
    if args.no_stream_actions:
        cfg.stream_actions = False
    if getattr(args, "no_delta_focus", False):
        cfg.delta_focus = False
    if getattr(args, "no_speculative", False):
        cfg.speculative_actions = False
    if args.monitor is not None:
        cfg.monitor_index = args.monitor
    if args.fps is not None:
        cfg.fps = args.fps
    if args.no_confirm:
        cfg.confirm_sensitive = False
    if args.mesh or args.adb_connect:
        cfg.mesh_enabled = True
    if args.no_mesh:
        cfg.mesh_enabled = False
    if args.mesh_port is not None:
        cfg.mesh_port = args.mesh_port
    if args.mesh_token is not None:
        cfg.mesh_token = args.mesh_token
    if args.adb_connect:
        cfg.adb_connect = args.adb_connect
    if args.no_adb:
        cfg.adb_enabled = False
    if args.yield_sec is not None:
        cfg.human_yield_sec = max(0.3, float(args.yield_sec))
    if args.no_phantom_cursor:
        cfg.phantom_cursor = False
    if args.background:
        cfg.background_mode = True
    if args.foreground:
        cfg.background_mode = False
    if args.no_auto_popup:
        cfg.auto_popup_on_done = False
    if args.coord_space:
        cfg.coord_space = args.coord_space
    if args.no_rsi:
        cfg.rsi_enabled = False
    if args.rsi_path:
        cfg.rsi_path = args.rsi_path
    if args.evolve:
        cfg.evolve_rounds = max(1, int(args.evolve))
        cfg.background_mode = True
        cfg.overlay_enabled = False
    if getattr(args, "jev_backend", None):
        cfg.jev_backend = args.jev_backend
    if getattr(args, "jev_model_path", None):
        cfg.jev_model_path = args.jev_model_path
    if getattr(args, "jev_url", None):
        cfg.jev_url = args.jev_url
    if getattr(args, "jev_threshold", None) is not None:
        cfg.jev_confidence_threshold = float(args.jev_threshold)
    if getattr(args, "jev_l2_url", None):
        cfg.jev_l2_url = args.jev_l2_url
    if getattr(args, "jev_l2_model", None):
        cfg.jev_l2_model = args.jev_l2_model
    if cfg.provider.lower().strip() == "edge_jev" and not args.grounder:
        # Pure offline EdgeJev already grounds directly on DOM/Win32/WinRT-OCR nodes — never call cloud VLM grounder!
        cfg.grounder = "none"

    apply_consumer_defaults_and_saved_key(
        cfg,
        explicit_provider=bool(args.provider or args.demo or args.demo_once),
        explicit_base_url=bool(args.base_url),
        explicit_model=bool(args.model),
    )
    cfg.__post_init__()
    active_model = cfg.gemini_model if cfg.provider == "gemini" else cfg.openai_model
    resolved_coord = infer_coord_profile(active_model, cfg.provider, cfg.coord_space)
    cfg.max_frame_dim = recommended_max_frame_dim(resolved_coord, cfg.max_frame_dim)
    return cfg, args


def _terminal_confirm(summary: str) -> bool:
    if not sys.stdin or not sys.stdin.isatty():
        return False
    try:
        return input(f"\n[Safety Gate] Approve sensitive action {summary}? [y/N]: ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def main(argv: Optional[list[str]] = None) -> int:
    _ensure_stdio_for_pythonw()
    enable_dpi_awareness()
    cfg, args = load_config(argv)

    fg_streamer = ScreenStreamer(
        monitor_index=cfg.monitor_index,
        max_dim=cfg.max_frame_dim,
        jpeg_quality=cfg.jpeg_quality,
        diff_threshold=cfg.frame_diff_threshold,
        heartbeat_sec=cfg.heartbeat_frame_sec,
    )
    fg_mapper = CoordinateMapper(fg_streamer.monitor_rect)
    ui_cmd_queue: queue.Queue[str] = queue.Queue()

    app = None
    if cfg.overlay_enabled:
        from pathlib import Path
        from PyQt6.QtGui import QIcon
        from PyQt6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication(sys.argv[:1])
        app.setApplicationName("CoDive")
        app.setOrganizationName("HKUSTDial")
        base_res = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
        ico_p = base_res / "assets" / "codive.ico"
        if ico_p.is_file():
            app.setWindowIcon(QIcon(str(ico_p)))
        exclude_capture = not (args.capture_overlay or cfg.demo_mode)
        overlay: Any = SkydiveOverlay(fg_streamer.monitor_rect, exclude_from_capture=exclude_capture)
        overlay._bg_mode_active = cfg.background_mode
        overlay.show()
    else:
        overlay = NullOverlay()

    emit_sink: list[Callable[[OverlayEvent], None]] = [overlay.push]

    def emit_overlay(ev: OverlayEvent) -> None:
        emit_sink[0](ev)

    def on_state_change(state: AgentState, reason: str) -> None:
        emit_overlay(OverlayEvent("state", {"state": state, "reason": reason}))
        if state in (AgentState.PAUSED, AgentState.STOPPED):
            emit_overlay(OverlayEvent("stop_speech", {}))
        if reason:
            print(f"[State -> {state.value}] {reason}")

    def on_interrupt(reason: str) -> None:
        emit_overlay(OverlayEvent("stop_speech", {}))
        emit_overlay(OverlayEvent("toast", {"text": f"Interrupted: {reason}"}))

    guard = SafetyGuard(
        takeover_threshold_px=cfg.takeover_threshold_px,
        human_yield_sec=cfg.human_yield_sec,
        on_state_change=on_state_change,
        on_interrupt=on_interrupt,
    )
    guard.on_collab_continue = lambda: ui_cmd_queue.put("/continue")
    guard.on_toggle_popup = lambda: emit_overlay(OverlayEvent("toggle_bg_popup", {}))
    guard.on_toggle_region = lambda: ui_cmd_queue.put("/region")
    guard.start_listeners()

    def _confirm_sensitive_action(summary: str) -> bool:
        if app is not None and cfg.overlay_enabled:
            if threading.current_thread() is threading.main_thread():
                return SkydiveConfirmDialog.ask(
                    monitor_geo=overlay.geometry(),
                    summary=summary,
                    exclude_from_capture=not (args.capture_overlay or cfg.demo_mode),
                )
            done_ev = threading.Event()
            res_box = [False]
            emit_overlay(OverlayEvent("confirm_action", {"summary": summary, "event": done_ev, "result": res_box}))
            done_ev.wait(timeout=60.0)
            return bool(res_box[0])
        return _terminal_confirm(summary)

    fg_actor = DesktopActor(
        mapper=fg_mapper,
        guard=guard,
        emit_overlay=emit_overlay,
        dry_run=cfg.dry_run,
        collab_mode=cfg.collab_mode,
        confirm_sensitive=cfg.confirm_sensitive,
        confirm_callback=_confirm_sensitive_action,
        verify_execution=cfg.verify_execution,
        thumb_fn=fg_streamer.quick_thumb,
        phantom_cursor=cfg.phantom_cursor,
    )
    bg_workspace = BackgroundWorkspace(
        guard=guard,
        emit_overlay=emit_overlay,
        dry_run=cfg.dry_run,
    )
    actor: Any = WorkspaceRoutedActor(
        fg_actor=fg_actor,
        bg_workspace=bg_workspace,
        background_mode=cfg.background_mode,
    )
    streamer: Any = WorkspaceRoutedStreamer(
        fg_streamer=fg_streamer,
        bg_workspace=bg_workspace,
        use_bg_fn=lambda: actor.effective_background_active,
    )
    if cfg.background_mode and not cfg.dry_run:
        bg_workspace.start_warmup()
    grounder = VisualGrounder(cfg, streamer)
    active_model_name = (
        f"edge_jev:{cfg.jev_backend}"
        if cfg.provider == "edge_jev"
        else (cfg.gemini_model if cfg.provider == "gemini" else cfg.openai_model)
    )
    rsi_engine = RSIEngine(
        storage_path=cfg.rsi_path if cfg.rsi_path else None,
        enabled=cfg.rsi_enabled,
    )

    mesh_hub: Optional[SkydiveMeshHub] = None
    if cfg.mesh_enabled or getattr(args, "adb_pair", None):
        from .mesh import detect_lan_ipv4
        from .mobile_adb import pair_wireless_adb

        lan_ip = detect_lan_ipv4()
        if getattr(args, "adb_pair", None):
            p_hp, p_code = args.adb_pair
            pres = pair_wireless_adb(p_hp, p_code, local_ip=lan_ip, mesh_port=cfg.mesh_port)
            print(f"[ADB Pair] {p_hp} -> {pres.get('message')}")
        if cfg.adb_connect:
            ok, msg = connect_wireless_adb(cfg.adb_connect, local_ip=lan_ip, mesh_port=cfg.mesh_port)
            print(f"[ADB Connect] {cfg.adb_connect} -> {msg} (ok={ok})")
        mesh_hub = SkydiveMeshHub(
            config=cfg,
            pc_streamer=streamer,
            pc_actor=actor,
            guard=guard,
            ui_cmd_queue=ui_cmd_queue,
            emit_overlay=overlay.push,
            host=cfg.mesh_host,
            port=cfg.mesh_port,
            token=cfg.mesh_token or None,
            stream_fps=cfg.mesh_fps,
            auto_adb=cfg.adb_enabled,
        )
        emit_sink[0] = mesh_hub.emit_overlay
        mesh_hub.on_hub_state_listeners.append(
            lambda snap: overlay.push(
                OverlayEvent(
                    "mesh_badge",
                    {
                        "count": snap.get("connected_clients", 0),
                        "phone_online": any(d.get("id") == "phone" and d.get("online") for d in snap.get("devices", [])),
                    },
                )
            )
        )
        dispatcher: ToolDispatcher = MultiDeviceDispatcher(
            actor=actor,
            grounder=grounder,
            emit_overlay=emit_overlay,
            hub=mesh_hub,
            coord_profile=infer_coord_profile(
                active_model_name,
                cfg.provider,
                cfg.coord_space,
            ),
            rsi_engine=rsi_engine,
            model_name=active_model_name,
            mog_enabled=cfg.mog_enabled,
        )
    else:
        dispatcher = ToolDispatcher(
            actor=actor,
            grounder=grounder,
            emit_overlay=emit_overlay,
            coord_profile=infer_coord_profile(
                active_model_name,
                cfg.provider,
                cfg.coord_space,
            ),
            rsi_engine=rsi_engine,
            model_name=active_model_name,
            mog_enabled=cfg.mog_enabled,
        )
    if getattr(args, "region", None):
        rx1, ry1, rx2, ry2 = args.region
        rb = dispatcher.region_lens.set_region(rx1, ry1, rx2, ry2, label="CLI")
        emit_overlay(
            OverlayEvent("region_badge", {"active": True, "x1": rb.x1, "y1": rb.y1, "x2": rb.x2, "y2": rb.y2})
        )

    if cfg.evolve_rounds > 0:
        try:
            evolver = BackgroundSelfPlayEvolver(
                rsi=rsi_engine,
                bg_workspace=bg_workspace,
                dispatcher=dispatcher,
                guard=guard,
            )
            report = asyncio.run(evolver.run_curriculum(rounds=cfg.evolve_rounds, model_name=active_model_name))
            print("\n=== CoDive 4-Layer RSI Self-Play Evolution Report ===")
            for row in report:
                sk_note = f" [skill={row['used_skill_id']}]" if row["used_skill_id"] else (
                    f" [compiled->{row['compiled_skill_id']}]" if row["compiled_skill_id"] else ""
                )
                print(
                    f"  Epoch {row['epoch']}: turns={row['llm_turns']} | calls={row['tool_calls']} | "
                    f"misses={row['missed_clicks']} | latency={row['elapsed_ms']:.0f}ms | "
                    f"verified={row['verified_ok']}{sk_note}"
                )
            st = rsi_engine.stats_summary()
            print(
                f"=== RSI Store: {st['skills_count']} skills | {st['policies_count']} policies | "
                f"{st['affordances_count']} affordances | {st['calibrations_count']} calibrations ===\n"
            )
            return 0 if all(r["verified_ok"] for r in report) else 1
        finally:
            guard.stop_listeners()
            bg_workspace.close()
            overlay.close()

    provider = cfg.provider.lower().strip()
    uses_vad_listener = provider in ("openai_compat", "edge_jev", "mock") or not cfg.voice_enabled
    auto_mic = args.mic or (os.getenv("CODIVE_MIC") or os.getenv("NANO_SKYDIVE_MIC") or "false").lower() in ("1", "true", "yes")
    voice_listener: Optional[VoiceListener] = None

    if app is not None and not args.no_bar and not args.demo_once and not cfg.initial_task:
        def toggle_pause() -> None:
            if guard.state == AgentState.PAUSED:
                guard.resume("Resumed from floating bar")
            else:
                guard.pause("Paused from floating bar")

        def toggle_tts(enabled: bool) -> None:
            cfg.voice_enabled = enabled

        if uses_vad_listener:
            voice_listener = VoiceListener(
                on_transcript=lambda txt: ui_cmd_queue.put(txt),
                on_barge_in=lambda: emit_overlay(OverlayEvent("stop_speech", {})),
                on_status=lambda txt, spk: emit_overlay(OverlayEvent("voice_status", {"text": txt, "speaking": spk})),
                is_tts_playing=lambda: bool(overlay.command_bar and overlay.command_bar.is_speaking()),
            )

        mesh_panel: Optional[SkydiveMeshPanel] = None
        toggle_mesh_cb: Optional[Callable[[], None]] = None
        if mesh_hub is not None:
            mesh_panel = SkydiveMeshPanel(
                hub=mesh_hub,
                monitor_geo=overlay.geometry(),
                exclude_from_capture=not (args.capture_overlay or cfg.demo_mode),
            )
            overlay.attach_mesh_panel(mesh_panel)
            toggle_mesh_cb = lambda: mesh_panel.hide() if (mesh_panel and mesh_panel.isVisible()) else (mesh_panel.show() if mesh_panel else None)

        bg_popup = SkydiveBackgroundPopup(
            bg_workspace=bg_workspace,
            monitor_geo=overlay.geometry(),
            auto_popup_on_done=cfg.auto_popup_on_done,
            exclude_from_capture=not (args.capture_overlay or cfg.demo_mode),
        )
        overlay.attach_bg_popup(bg_popup)

        def _apply_live_apikey(new_key: str, new_base: str, new_model: str, resume_task: str) -> None:
            cfg.provider = "openai_compat"
            cfg.openai_api_key = new_key
            cfg.openai_base_url = new_base
            cfg.openai_model = new_model
            if hasattr(dispatcher, "coord_harness"):
                dispatcher.coord_harness.profile = infer_coord_profile(new_model, "openai_compat", cfg.coord_space)
            emit_overlay(
                OverlayEvent(
                    "toast",
                    {"text": "✦ DeepSeek 密钥已保存！直接打字或点『语音』告诉我你想做什么吧", "duration": 4.2},
                )
            )
            if resume_task.strip():
                ui_cmd_queue.put(resume_task.strip())

        overlay.attach_apikey_handler(
            get_current_key_fn=lambda: cfg.openai_api_key,
            on_saved_fn=_apply_live_apikey,
        )

        # First-launch 1-step DeepSeek onboarding card when no API key is configured yet!
        if (getattr(args, "setup_key", False) or not has_usable_api_key(cfg)) and not cfg.demo_mode:
            first_dlg = SkydiveApiKeyDialog(
                monitor_geo=overlay.geometry(),
                initial_key=cfg.openai_api_key,
                allow_demo_fallback=True,
                on_saved=_apply_live_apikey,
                exclude_from_capture=not (args.capture_overlay or cfg.demo_mode),
            )
            first_dlg.exec()
            if first_dlg.demo_requested:
                cfg.demo_mode = True
                cfg.provider = "mock"
                cfg.dry_run = True
                fg_actor.dry_run = True
                bg_workspace.dry_run = True
            provider = cfg.provider.lower().strip()
            uses_vad_listener = provider in ("openai_compat", "edge_jev", "mock") or not cfg.voice_enabled
            if uses_vad_listener and voice_listener is None:
                voice_listener = VoiceListener(
                    on_transcript=lambda txt: ui_cmd_queue.put(txt),
                    on_barge_in=lambda: emit_overlay(OverlayEvent("stop_speech", {})),
                    on_status=lambda txt, spk: emit_overlay(OverlayEvent("voice_status", {"text": txt, "speaking": spk})),
                    is_tts_playing=lambda: bool(overlay.command_bar and overlay.command_bar.is_speaking()),
                )

        def toggle_rsi(enabled: bool) -> None:
            rsi_engine.enabled = enabled
            st = rsi_engine.stats_summary()
            emit_overlay(OverlayEvent("rsi_badge", st))

        bar = SkydiveCommandBar(
            monitor_geo=overlay.geometry(),
            initial_mode=cfg.collab_mode,
            on_submit_command=lambda cmd: mesh_hub.submit_command(cmd, source="pc") if mesh_hub else ui_cmd_queue.put(cmd),
            on_toggle_mic=lambda on: voice_listener.set_enabled(on) if voice_listener else None,
            on_toggle_tts=toggle_tts,
            on_toggle_pause=toggle_pause,
            on_quit=lambda: guard.emergency_stop("Closed from floating bar"),
            on_toggle_mesh=toggle_mesh_cb,
            on_toggle_bg_mode=lambda en: actor.set_background_mode(en, source="pc"),
            on_toggle_popup=bg_popup.toggle_popup,
            on_toggle_rsi=toggle_rsi,
            on_open_apikey=lambda: overlay.open_apikey_dialog(),
            rsi_active=rsi_engine.enabled,
            rsi_skills_count=rsi_engine.stats_summary()["skills_count"],
            background_mode=cfg.background_mode,
            exclude_from_capture=not (args.capture_overlay or cfg.demo_mode),
            mic_active=auto_mic if uses_vad_listener else cfg.voice_enabled,
            tts_active=cfg.voice_enabled,
            simple_ui=not getattr(args, "pro_ui", False),
        )
        overlay.attach_command_bar(bar)
        bar.show()
        # Keep Multi-Device Continuity panel tucked away until explicitly opened or `--adb-connect`/`--adb-pair` passed
        if mesh_panel is not None and (cfg.adb_connect or getattr(args, "adb_pair", None)):
            mesh_panel.show()
        if voice_listener and auto_mic:
            voice_listener.start()

    recorder = TrajectoryRecorder(
        streamer=fg_streamer,
        mapper=fg_mapper,
        ignore_rect_fn=lambda: overlay.command_bar.physical_rect() if getattr(overlay, "command_bar", None) else None,
        on_proactive_offer=lambda summary, _steps: emit_overlay(OverlayEvent("proactive_offer", {"summary": summary})),
        controls_provider=fg_actor.query_interactive_controls,
    )
    if app is not None and not args.demo_once and not cfg.initial_task:
        recorder.start_passive_watch()

    has_ui_input = (app is not None and not args.no_bar) or (sys.stdin is not None and sys.stdin.isatty()) or (mesh_hub is not None)
    auto_exit = 0.6 if (args.demo_once or (cfg.demo_mode and not has_ui_input)) else None
    if provider == "mock" or cfg.demo_mode:
        brain: Any = DemoBrain(cfg, streamer, dispatcher, guard, emit_overlay, auto_exit_sec=auto_exit, ui_queue=ui_cmd_queue, mesh_hub=mesh_hub)
    elif provider == "edge_jev":
        brain = EdgeJevBrain(cfg, streamer, dispatcher, guard, emit_overlay, ui_queue=ui_cmd_queue, recorder=recorder, mesh_hub=mesh_hub)
    elif provider == "openai_compat":
        brain = OpenAICompatBrain(cfg, streamer, dispatcher, guard, emit_overlay, ui_queue=ui_cmd_queue, recorder=recorder, mesh_hub=mesh_hub)
    elif provider == "openai":
        brain = OpenAIRealtimeBrain(cfg, streamer, dispatcher, guard, emit_overlay, ui_queue=ui_cmd_queue, mesh_hub=mesh_hub)
    else:
        brain = GeminiLiveBrain(cfg, streamer, dispatcher, guard, emit_overlay, ui_queue=ui_cmd_queue, mesh_hub=mesh_hub)

    exit_code = 0
    worker_done = threading.Event()
    worker_err: list[BaseException] = []

    def run_async_worker() -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        stop_ev = asyncio.Event()
        try:
            loop.run_until_complete(brain.run(stop_ev))
        except KeyboardInterrupt:
            pass
        except BaseException as exc:
            worker_err.append(exc)
        finally:
            try:
                # Let in-flight tool calls finish cancellation before closing their pool.
                pending = asyncio.all_tasks(loop)
                for task in pending:
                    task.cancel()
                if pending:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                loop.run_until_complete(grounder.aclose())
                loop.run_until_complete(loop.shutdown_asyncgens())
            except Exception:
                pass
            loop.close()
            worker_done.set()

    signal.signal(signal.SIGINT, lambda *_: guard.emergency_stop("Ctrl+C"))

    try:
        if app is not None:
            from PyQt6.QtCore import QTimer

            thread = threading.Thread(target=run_async_worker, name="skydive-brain", daemon=True)
            thread.start()
            watchdog = QTimer()
            watchdog.timeout.connect(lambda: app.quit() if (worker_done.is_set() or guard.state == AgentState.STOPPED) else None)
            watchdog.start(100)
            app.exec()
            thread.join(timeout=2.0)
        else:
            run_async_worker()
    finally:
        recorder.close()
        if voice_listener is not None:
            voice_listener.stop()
        guard.stop_listeners()
        bg_workspace.close()
        overlay.close()

    if worker_err:
        print(f"[CoDive Error] {worker_err[0]}", file=sys.stderr)
        exit_code = 1
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
