"""Decoupled full-duplex real-time brains with streaming ACT: execution and epoch cancellation."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import math
import queue
import re
import sys
import time
from typing import Any, Callable, Optional

import httpx
import numpy as np
from PIL import Image, ImageDraw
import websockets
try:
    from google import genai
    from google.genai import types
except Exception:  # pragma: no cover - optional in slim standalone DeepSeek .exe builds
    genai = None  # type: ignore[assignment]
    types = None  # type: ignore[assignment]

from .actor import DesktopActor, SafetyGuard
from .audio import AudioDuplex, synthesize_tts_mp3
from .coords import CoordinateHarness, infer_coord_profile
from .frontier import (
    ActionTimeMachine,
    ContextBridge,
    RegionLens,
    SemanticRiskGuard,
    StructuralGrounder,
    detect_ambient_context_intent,
    is_undo_utterance,
    wrap_untrusted_context_block,
)
from .grounder import VisualGrounder
from .imitate import DemoStep, LearnerStepWatcher, TrajectoryRecorder, build_imitation_prompt
from .onboarding import format_friendly_api_error, has_usable_api_key
from .protocol import (
    TOOL_SCHEMAS,
    AgentState,
    CollabMode,
    Config,
    OverlayEvent,
    build_system_prompt,
    compose_epilogue_runtime_hints,
)
from .rsi import RSIEngine, compute_patch_dhash, detect_active_app_context
from .screen import ScreenStreamer
from .temporal_codec import SpeculativeResidualExecutor, VisualDeltaFocuser


class ActionStreamParser:
    """Incremental line-streaming parser that emits SAY/ACT directives before generation finishes."""

    def __init__(self) -> None:
        self._buf = ""

    def feed(self, chunk: str) -> list[tuple[str, dict[str, Any]]]:
        if not chunk:
            return []
        self._buf += chunk
        events: list[tuple[str, dict[str, Any]]] = []
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            ev = self._parse_line(line)
            if ev is not None:
                events.append(ev)
        return events

    def flush(self) -> list[tuple[str, dict[str, Any]]]:
        rem, self._buf = self._buf, ""
        ev = self._parse_line(rem)
        return [ev] if ev is not None else []

    @staticmethod
    def _parse_line(raw: str) -> Optional[tuple[str, dict[str, Any]]]:
        s = raw.strip()
        if not s or s.startswith("```"):
            return None
        s = re.sub(r"^(?:[-*•]+|\d+[.)])\s*", "", s).strip()
        up = s.upper()
        if up.startswith("SAY:"):
            return ("say", {"text": s[4:].strip()})
        if up.startswith("DONE:"):
            return ("done", {"text": s[5:].strip()})
        payload_str = s[4:].strip() if up.startswith("ACT:") else (s if s.startswith("{") and s.endswith("}") else "")
        if not payload_str and "{" in s and "}" in s and up.startswith("ACT"):
            payload_str = s[s.find("{") : s.rfind("}") + 1]
        if not payload_str:
            return None
        try:
            obj = json.loads(payload_str)
            if not isinstance(obj, dict):
                return None
            tool = obj.get("tool") or obj.get("name")
            if not tool:
                return None
            args = obj.get("args") if isinstance(obj.get("args"), dict) else {k: v for k, v in obj.items() if k not in ("tool", "name")}
            return ("act", {"tool": str(tool), "args": args})
        except Exception:
            return None


class ToolDispatcher:
    """Bridges tool/streamed actions -> CoordinateHarness -> RegionLens -> RSI -> MoG + UI-Zoomer -> TimeMachine -> Actor."""

    def __init__(
        self,
        actor: DesktopActor,
        grounder: VisualGrounder,
        emit_overlay: Callable[[OverlayEvent], None],
        coord_profile: str = "norm_1000",
        rsi_engine: Optional[RSIEngine] = None,
        model_name: str = "default",
        mog_enabled: bool = True,
        region_lens: Optional[RegionLens] = None,
        time_machine: Optional[ActionTimeMachine] = None,
    ) -> None:
        self.actor, self.grounder, self.emit_overlay = actor, grounder, emit_overlay
        self.coord_harness = CoordinateHarness(profile=coord_profile)
        self.rsi_engine = rsi_engine
        self.model_name = model_name
        self.mog_enabled = bool(mog_enabled)
        self.region_lens = region_lens if region_lens is not None else RegionLens()
        self.time_machine = time_machine if time_machine is not None else ActionTimeMachine()
        self._latest_frame_jpeg: Optional[bytes] = None
        self._last_action_missed: bool = False

    def _grab_fresh_jpeg(self) -> Optional[bytes]:
        try:
            fr = self.grounder.streamer.capture_stream_frame(True)
            if fr and fr.jpeg_bytes:
                self._latest_frame_jpeg = fr.jpeg_bytes
                return fr.jpeg_bytes
        except Exception:
            pass
        return self._latest_frame_jpeg

    async def dispatch(
        self,
        name: str,
        raw_args: Optional[dict[str, Any]],
        epoch: Optional[int] = None,
        _from_skill: bool = False,
        _already_norm1000: bool = False,
        _skip_grounding: bool = False,
    ) -> dict[str, Any]:
        act_epoch = self.actor.guard.current_epoch if epoch is None else epoch
        aborted, why = self.actor.guard.should_abort(act_epoch)
        if aborted:
            return {"status": "interrupted", "reason": why}

        def should_abort() -> bool:
            return self.actor.guard.should_abort(act_epoch)[0]

        if name == "grab_context":
            rargs_ctx = dict(raw_args or {})
            return await asyncio.to_thread(
                ContextBridge.grab,
                self.actor,
                str(rargs_ctx.get("source") or "auto"),
                int(rargs_ctx.get("max_chars") or 4000),
            )

        if name == "undo_last_action":
            rargs_undo = dict(raw_args or {})
            steps_n = int(rargs_undo.get("steps") or 1)
            ures = await asyncio.to_thread(self.time_machine.rewind_last, self.actor, steps_n)
            if ures.get("status") == "ok":
                joined_s = ", ".join(ures.get("rewound_steps") or [])
                self.emit_overlay(OverlayEvent("toast", {"text": f"↶ 已时光回退: {joined_s[:36]}", "duration": 3.0}))
            else:
                self.emit_overlay(OverlayEvent("toast", {"text": str(ures.get("reason", "无可撤回步骤"))}))
            return ures

        # Layer-2 RSI Fast-Skill execution (`run_skill` or dynamic `skill_*` schema)
        if (
            not _from_skill
            and self.rsi_engine is not None
            and self.rsi_engine.enabled
            and (name == "run_skill" or (name.startswith("skill_") and self.rsi_engine.get_skill(name) is not None))
        ):
            rargs = dict(raw_args or {})
            sid = str(rargs.get("skill_id") or name).strip()
            sparams = rargs.get("params") if name == "run_skill" else rargs
            sk = self.rsi_engine.get_skill(sid)
            if sk is not None:
                self.emit_overlay(OverlayEvent("toast", {"text": f"⚡ 执行已习得技能: {sk.name[:24]}"}))
            return await self.rsi_engine.execute_skill(
                skill_id=sid,
                params=sparams if isinstance(sparams, dict) else {},
                dispatch_step_fn=lambda t, a, ep: self.dispatch(t, a, ep, _from_skill=True, _already_norm1000=True),
                guard=self.actor.guard,
                epoch=act_epoch,
                capture_jpeg_fn=self._grab_fresh_jpeg,
            )

        args = (
            dict(raw_args or {})
            if (_from_skill or _already_norm1000)
            else self.coord_harness.normalize_tool_args(name, dict(raw_args or {}), device="pc")
        )
        # Spotlight Region Lens: remap region-local [0..1000] coords into global screen [0..1000] clamped inside box
        bg_now = bool(getattr(self.actor, "effective_background_active", False))
        if not _from_skill and not _already_norm1000 and not bg_now and self.region_lens.active:
            args = self.region_lens.remap_tool_args_to_global(name, args)

        rsi_meta: dict[str, Any] = {}
        rsi_locked_anchor = False
        if not _from_skill and self.rsi_engine is not None and self.rsi_engine.enabled:
            app_dom, _ = detect_active_app_context(self.actor)
            args, rsi_meta = self.rsi_engine.refine_coordinates(
                model_name=self.model_name,
                app_domain=app_dom,
                tool_name=name,
                args=args,
                frame_jpeg=self._latest_frame_jpeg,
            )
            rsi_locked_anchor = rsi_meta.get("rsi_calibration") in ("affordance_visual_dhash", "affordance_anchor")

        # Stage-1 Mixture-of-Grounding (MoG): ~2ms zero-token Structural Control Snap + Uncertainty Gate
        mog_meta: dict[str, Any] = {}
        mog_locked = False
        mog_needs_zoom = True
        mog_half_span = 180.0
        matched_ctl_label = ""
        if (
            not _from_skill
            and not _skip_grounding
            and not rsi_locked_anchor
            and self.mog_enabled
            and name in ("click", "long_press", "type_text", "paste_text")
            and args.get("x") is not None
            and args.get("y") is not None
        ):
            q_fn = getattr(self.actor, "query_interactive_controls", None)
            controls_raw = await asyncio.to_thread(q_fn) if callable(q_fn) else None
            if isinstance(controls_raw, list) and controls_raw:
                mog_res = StructuralGrounder.resolve(
                    tool_name=name,
                    raw_x=float(args["x"]),
                    raw_y=float(args["y"]),
                    target=str(args.get("target") or ""),
                    controls=controls_raw,
                    previous_missed=self._last_action_missed,
                )
                matched_ctl_label = mog_res.matched_label
                mog_needs_zoom = mog_res.needs_vlm_zoom
                mog_half_span = mog_res.recommended_half_span
                if mog_res.status == "structural_snap":
                    args["x"], args["y"] = mog_res.x, mog_res.y
                    mog_locked = True
                    mog_meta["mog"] = "structural_snap"
                    if matched_ctl_label:
                        mog_meta["matched_control"] = matched_ctl_label[:48]
                elif mog_res.status == "structural_verified":
                    mog_locked = True
                    mog_meta["mog"] = "structural_verified"
                    if matched_ctl_label:
                        mog_meta["matched_control"] = matched_ctl_label[:48]
            elif self.grounder.mode == "auto":
                # In auto mode without DOM controls, trigger VLM zoom only on previous miss or fine-icon target
                mog_res = StructuralGrounder.resolve(
                    tool_name=name,
                    raw_x=float(args["x"]),
                    raw_y=float(args["y"]),
                    target=str(args.get("target") or ""),
                    controls=[],
                    previous_missed=self._last_action_missed,
                )
                mog_needs_zoom = mog_res.needs_vlm_zoom
                mog_half_span = mog_res.recommended_half_span

        # Stage-2 VisualGrounder (explicit modes always run; `auto` runs ONLY when MoG flags uncertainty!)
        run_vlm_grounder = (not _skip_grounding) and self.grounder.enabled and (
            self.grounder.mode != "auto" or (not mog_locked and mog_needs_zoom)
        )
        grounding_meta: dict[str, Any] = {}
        if (
            not rsi_locked_anchor
            and run_vlm_grounder
            and name in ("click", "long_press", "type_text")
            and args.get("target")
            and args.get("x") is not None
            and args.get("y") is not None
        ):
            gres = await self.grounder.refine(
                str(args["target"]),
                float(args["x"]),
                float(args["y"]),
                should_abort=should_abort,
                half_span=mog_half_span if self.grounder.mode == "auto" else 180.0,
            )
            if should_abort():
                return {"status": "interrupted", "reason": "Interrupted during grounding"}
            grounding_meta["grounding"] = gres.status
            if gres.status == "grounded":
                args["x"], args["y"] = gres.x, gres.y
                self.emit_overlay(OverlayEvent("toast", {"text": f"Grounded: {args['target']} -> ({gres.x:.0f}, {gres.y:.0f})"}))
            elif gres.status == "fallback":
                grounding_meta["grounding_reason"] = gres.reason
                self.emit_overlay(OverlayEvent("toast", {"text": f"Grounder fallback ({gres.reason})"}))
            elif gres.status == "failed":
                self.emit_overlay(OverlayEvent("toast", {"text": f"Grounder failed: {gres.reason}"}))
                return {"status": "grounding_failed", "grounding": "failed", "reason": gres.reason}
        elif run_vlm_grounder and name == "drag":
            x1 = args.get("x1", args.get("from_x", args.get("start_x")))
            y1 = args.get("y1", args.get("from_y", args.get("start_y")))
            x2 = args.get("x2", args.get("to_x", args.get("end_x")))
            y2 = args.get("y2", args.get("to_y", args.get("end_y")))
            if args.get("target") and x1 is not None and y1 is not None:
                g1 = await self.grounder.refine(str(args["target"]), float(x1), float(y1), should_abort=should_abort)
                if should_abort():
                    return {"status": "interrupted", "reason": "Interrupted during grounding"}
                if g1.status == "grounded":
                    args["x1"], args["y1"] = g1.x, g1.y
                    grounding_meta["grounding"] = "grounded"
            if args.get("to_target") and x2 is not None and y2 is not None:
                g2 = await self.grounder.refine(str(args["to_target"]), float(x2), float(y2), should_abort=should_abort)
                if should_abort():
                    return {"status": "interrupted", "reason": "Interrupted during grounding"}
                if g2.status == "grounded":
                    args["x2"], args["y2"] = g2.x, g2.y
                    grounding_meta["grounding"] = "grounded"

        # Independent Semantic Risk Guardrail on matched DOM/Win32 control label
        if matched_ctl_label and not args.get("sensitive"):
            risk = SemanticRiskGuard.assess(name, args, matched_control_label=matched_ctl_label)
            if risk.is_high_risk:
                args["sensitive"] = True
                mog_meta["risk_intercepted"] = risk.category

        # Capture pre-action Time-Machine state checkpoint before executing mutation
        if not _from_skill:
            await asyncio.to_thread(
                self.time_machine.capture_before_action, name, args, self.actor, self._latest_frame_jpeg
            )

        res = await asyncio.to_thread(self.actor.execute, name, args, act_epoch)
        if isinstance(res, dict):
            self._last_action_missed = res.get("verified_change") is False
            res["norm_args"] = dict(args)
            res.update(mog_meta)
            res.update(grounding_meta)
            res.update(rsi_meta)
        return res


async def _stdin_line_reader(queue: asyncio.Queue[str], stop_event: asyncio.Event) -> None:
    """Reads interactive terminal lines; parks cleanly on stop_event in non-TTY / daemon launches (P1-4)."""
    if not sys.stdin or not sys.stdin.isatty():
        await stop_event.wait()
        return
    loop = asyncio.get_running_loop()
    while not stop_event.is_set():
        line = await loop.run_in_executor(None, sys.stdin.readline)
        if not line:
            await stop_event.wait()
            return
        text = line.strip()
        if text:
            await queue.put(text)


async def _ui_queue_reader(
    async_q: asyncio.Queue[str], ui_q: Optional[queue.Queue[str]], stop_event: asyncio.Event
) -> None:
    """Pumps commands from the floating desktop Spotlight bar / VoiceListener into asyncio."""
    if ui_q is None:
        await stop_event.wait()
        return
    while not stop_event.is_set():
        try:
            cmd = ui_q.get_nowait()
            if cmd.strip():
                await async_q.put(cmd.strip())
        except queue.Empty:
            await asyncio.sleep(0.05)


async def _speak_text_async(
    text: str, enabled: bool, epoch: int, guard: SafetyGuard, emit_overlay: Callable[[OverlayEvent], None]
) -> None:
    if not enabled or not text.strip() or guard.should_abort(epoch)[0]:
        return
    mp3 = await synthesize_tts_mp3(text)
    if mp3 and not guard.should_abort(epoch)[0]:
        emit_overlay(OverlayEvent("speak_file", {"path": mp3}))


def _annotate_missed_point_jpeg(jpeg_bytes: bytes, norm_x: float, norm_y: float) -> bytes:
    """Draw a bright red ✕ crosshair at a stagnating/no-effect coordinate so the VLM self-corrects immediately."""
    try:
        img = Image.open(io.BytesIO(jpeg_bytes)).convert("RGB")
        w, h = img.size
        px = round((max(0.0, min(1000.0, norm_x)) / 1000.0) * (w - 1))
        py = round((max(0.0, min(1000.0, norm_y)) / 1000.0) * (h - 1))
        draw = ImageDraw.Draw(img)
        r = 16
        draw.ellipse((px - r, py - r, px + r, py + r), outline=(239, 68, 68), width=4)
        draw.line((px - r - 4, py - r - 4, px + r + 4, py + r + 4), fill=(239, 68, 68), width=4)
        draw.line((px - r - 4, py + r + 4, px + r + 4, py - r - 4), fill=(239, 68, 68), width=4)
        draw.text((min(w - 120, max(6, px + 18)), max(6, py - 10)), f"MISSED({norm_x:.0f},{norm_y:.0f})", fill=(239, 68, 68))
        out = io.BytesIO()
        img.save(out, format="JPEG", quality=84)
        return out.getvalue()
    except Exception:
        return jpeg_bytes


def _stamp_device_badge_jpeg(jpeg_bytes: bytes, label: str, rgb: tuple[int, int, int]) -> bytes:
    """Stamp a tiny corner device badge IN-PLACE without altering image dimensions or 0..1000 coordinates."""
    if not jpeg_bytes:
        return jpeg_bytes
    try:
        img = Image.open(io.BytesIO(jpeg_bytes)).convert("RGB")
        draw = ImageDraw.Draw(img)
        bw = min(img.width - 8, max(108, len(label) * 8 + 18))
        draw.rectangle((4, 4, 4 + bw, 24), fill=(15, 23, 42), outline=rgb, width=2)
        draw.text((11, 8), label, fill=rgb)
        out = io.BytesIO()
        img.save(out, format="JPEG", quality=85)
        return out.getvalue()
    except Exception:
        return jpeg_bytes


def _extract_primary_xy(action_entry: dict[str, Any]) -> Optional[tuple[float, float]]:
    a = action_entry.get("args") or {}
    if a.get("x") is not None and a.get("y") is not None:
        return float(a["x"]), float(a["y"])
    if a.get("x1") is not None and a.get("y1") is not None:
        return float(a["x1"]), float(a["y1"])
    return None


_COLLAB_PHRASES = (
    "一步步", "一步一步", "分步", "和我一起", "一起挑", "每步问我",
    "我自己点", "我自己选", "step by step", "work with me",
)
_TEACH_PHRASES = (
    "手把手教我", "教我怎么", "别替我点", "实时指引", "只指路", "指给我看",
    "在哪点", "点哪里", "怎么操作", "teach me how",
)


_PURE_STOP_PHRASES = {
    "停", "停下", "停止", "停一下", "等等", "等一下", "别动", "别点了", "算了", "取消",
    "stop", "wait", "hold on", "cancel", "abort", "pause",
}
_BACKCHANNEL_PHRASES = {
    "嗯", "嗯嗯", "嗯哼", "哦", "噢", "好", "好的", "好嘞", "行", "可以", "对", "对的", "是的", "没错", "明白", "知道了", "收到",
    "uh-huh", "uh huh", "mm-hmm", "mmhmm", "mhm", "yeah", "yep", "yup", "ok", "okay", "got it", "right", "i see", "sure",
}
_OVERRIDE_TOKENS = (
    "别", "不要", "不对", "不是", "改成", "换成", "改搜", "换一", "重新", "错了", "停", "等等", "取消", "算了",
    "stop", "wait", "hold on", "cancel", "instead", "change to", "switch to", "no,", "not that", "wrong",
)
_APPEND_PREFIXES = (
    "然后", "接着", "顺便", "再", "还有", "另外", "同时", "并且", "之后",
    "then ", "and ", "also ", "after that", "next ",
)


def is_backchannel_utterance(text: str) -> bool:
    """Return True if utterance is a short conversational acknowledgment ('嗯', '好的', 'uh-huh') rather than a command."""
    low = re.sub(r"[\s。.!！?？,，~～…]+", " ", (text or "").strip().lower()).strip()
    return low in _BACKCHANNEL_PHRASES


def classify_followup_intent(text: str, was_running: bool) -> str:
    """Classify incoming user utterance while a task is active: 'abort' | 'backchannel' | 'append' | 'redirect' | 'new'."""
    clean = text.strip()
    low = clean.lower().rstrip("。.!！?？,，")
    if low in _PURE_STOP_PHRASES:
        return "abort"
    if not was_running:
        return "new"
    if is_backchannel_utterance(clean):
        return "backchannel"
    if any(tok in low for tok in _OVERRIDE_TOKENS):
        return "redirect"
    if any(low.startswith(p) for p in _APPEND_PREFIXES) or len(clean) <= 36:
        return "append"
    return "redirect"


class ContinuousPerceptionBuffer:
    """Rolling ~5 FPS background video buffer providing <1ms latest-frame access & fast settle detection."""

    def __init__(self, streamer: ScreenStreamer, fps: float = 5.0) -> None:
        self.streamer = streamer
        self.interval = 1.0 / max(1.0, float(fps))
        self._latest_frame: Optional[ Any ] = None
        self._latest_ts: float = 0.0
        self._last_diff: float = 100.0
        self._task: Optional[asyncio.Task[None]] = None

    def start(self, stop_event: asyncio.Event) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop(stop_event), name="skydive-rolling-video")

    def stop(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
        self._task = None

    async def _loop(self, stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            try:
                f = await asyncio.to_thread(self.streamer.capture_stream_frame, True)
                if f is not None:
                    self._latest_frame = f
                    self._latest_ts = time.monotonic()
                    self._last_diff = f.diff_score
            except asyncio.CancelledError:
                return
            except Exception:
                pass
            await asyncio.sleep(self.interval)

    async def grab_fresh(self, max_age_sec: float = 0.22) -> Any:
        if self._latest_frame is not None and (time.monotonic() - self._latest_ts) <= max_age_sec:
            return self._latest_frame
        f = await asyncio.to_thread(self.streamer.capture_stream_frame, True)
        if f is not None:
            self._latest_frame = f
            self._latest_ts = time.monotonic()
        return f


def infer_effective_collab_mode(task_text: str, configured_mode: CollabMode) -> CollabMode:
    """In AUTO mode, automatically promote '一步步来/和我一起' to COLLAB and '手把手教我' to TEACH."""
    if configured_mode != CollabMode.AUTO:
        return configured_mode
    low = task_text.lower()
    if any(p in low for p in _COLLAB_PHRASES):
        return CollabMode.COLLAB
    if any(p in low for p in _TEACH_PHRASES):
        return CollabMode.TEACH
    return CollabMode.AUTO


def _handle_runtime_command(
    text: str,
    actor: DesktopActor,
    guard: SafetyGuard,
    emit_overlay: Callable[[OverlayEvent], None],
    mesh_hub: Optional[Any] = None,
    rsi_engine: Optional[RSIEngine] = None,
    region_lens: Optional[RegionLens] = None,
    time_machine: Optional[ActionTimeMachine] = None,
) -> bool:
    """Handle live slash commands (/mode, /rsi, /region, /undo, /pause, /resume) without restarting."""
    low = text.strip().lower()
    if low == "/region" or low == "/region pick":
        if region_lens is not None and region_lens.active:
            region_lens.clear()
            emit_overlay(OverlayEvent("region_badge", {"active": False}))
            emit_overlay(OverlayEvent("toast", {"text": "⌖ 已解除框选聚焦，恢复全屏视野"}))
        else:
            emit_overlay(OverlayEvent("start_region_pick", {}))
        return True
    if low in ("/region clear", "/region off", "/unfocus"):
        if region_lens is not None:
            region_lens.clear()
            emit_overlay(OverlayEvent("region_badge", {"active": False}))
            emit_overlay(OverlayEvent("toast", {"text": "⌖ 已解除框选聚焦，恢复全屏视野"}))
        return True
    if low.startswith("/region "):
        parts = text.strip().split()
        if region_lens is not None and len(parts) >= 5:
            try:
                rb = region_lens.set_region(
                    float(parts[1]),
                    float(parts[2]),
                    float(parts[3]),
                    float(parts[4]),
                    label=" ".join(parts[5:]),
                )
                # Spotlight region operates on foreground desktop region unless user stays in bg
                if hasattr(actor, "set_background_mode") and getattr(actor, "background_mode", False):
                    actor.set_background_mode(False, source="region")
                emit_overlay(
                    OverlayEvent(
                        "region_badge",
                        {"active": True, "x1": rb.x1, "y1": rb.y1, "x2": rb.x2, "y2": rb.y2, "label": rb.label},
                    )
                )
                emit_overlay(
                    OverlayEvent(
                        "toast",
                        {"text": f"⌖ 已锁定框选区域 ({rb.x1:.0f},{rb.y1:.0f})–({rb.x2:.0f},{rb.y2:.0f}) · 框外隐私已隔离", "duration": 3.5},
                    )
                )
                return True
            except ValueError:
                pass
    if is_undo_utterance(low) and time_machine is not None:
        guard.interrupt("Time-Machine undo requested")
        parts_u = low.split()
        steps_u = int(parts_u[1]) if (len(parts_u) >= 2 and parts_u[1].isdigit()) else 1
        ures = time_machine.rewind_last(actor, steps=steps_u)
        if ures.get("status") == "ok":
            joined_s = ", ".join(ures.get("rewound_steps") or [])
            emit_overlay(OverlayEvent("toast", {"text": f"↶ 已撤回: {joined_s[:38]}", "duration": 3.2}))
        else:
            emit_overlay(OverlayEvent("toast", {"text": str(ures.get("reason", "当前没有可撤回的操作"))}))
        return True
    if low in ("/rsi", "/skills"):
        if rsi_engine is not None:
            st = rsi_engine.stats_summary()
            msg = (
                f"✦ RSI 进化库 ({'开启' if st['enabled'] else '关闭'}): "
                f"{st['skills_count']} 项技能 · {st['policies_count']} 条策略 · {st['affordances_count']} 个热区"
            )
            emit_overlay(OverlayEvent("toast", {"text": msg, "duration": 3.8}))
            emit_overlay(OverlayEvent("rsi_badge", st))
            print(f"[RSI] {msg}")
        return True
    if low in ("/rsi on", "/rsi off"):
        if rsi_engine is not None:
            rsi_engine.enabled = low == "/rsi on"
            st = rsi_engine.stats_summary()
            emit_overlay(OverlayEvent("rsi_badge", st))
            emit_overlay(OverlayEvent("toast", {"text": "✦ 已开启 RSI 自进化" if rsi_engine.enabled else "已暂停 RSI 自进化"}))
        return True
    if low.startswith("/mode "):
        m_str = low.split(None, 1)[1].strip()
        if m_str in ("auto", "act", "teach", "collab", "imitate"):
            new_mode = CollabMode(m_str)
            if mesh_hub is not None:
                mesh_hub.sync_collab_mode(new_mode, source="pc")
            else:
                actor.collab_mode = new_mode
                emit_overlay(OverlayEvent("toast", {"text": f"Mode -> {m_str.upper()}"}))
            print(f"[Mode] Switched collaboration mode to {m_str.upper()}")
            return True
    if low in ("/bg", "/bg on", "/background"):
        if hasattr(actor, "set_background_mode"):
            actor.set_background_mode(True, source="cmd")
        return True
    if low in ("/bg off", "/foreground"):
        if hasattr(actor, "set_background_mode"):
            actor.set_background_mode(False, source="cmd")
        return True
    if low == "/popup":
        emit_overlay(OverlayEvent("toggle_bg_popup", {}))
        return True
    if low == "/pause":
        guard.pause("Paused via command")
        return True
    if low == "/resume":
        guard.resume("Resumed via command")
        return True
    return False


def build_openai_realtime_session_update(config: Config) -> dict[str, Any]:
    """Construct GA `gpt-realtime` session.update payload (with legacy fallback for `*-preview` models)."""
    instructions = build_system_prompt(config.collab_mode, streaming_protocol=False)
    tools = [{"type": "function", **s} for s in TOOL_SCHEMAS]
    is_legacy = "preview" in config.openai_model.lower()
    if is_legacy:
        return {
            "type": "session.update",
            "session": {
                "modalities": ["text", "audio"] if config.voice_enabled else ["text"],
                "instructions": instructions,
                "input_audio_format": "pcm16",
                "output_audio_format": "pcm16",
                "turn_detection": {"type": "server_vad"},
                "tools": tools,
            },
        }
    return {
        "type": "session.update",
        "session": {
            "type": "realtime",
            "output_modalities": ["audio"] if config.voice_enabled else ["text"],
            "instructions": instructions,
            "audio": {
                "input": {
                    "format": {"type": "audio/pcm", "rate": 24000},
                    "turn_detection": {"type": "server_vad"},
                },
                "output": {
                    "format": {"type": "audio/pcm", "rate": 24000},
                    "voice": config.openai_voice,
                },
            },
            "tools": tools,
        },
    }


class GeminiLiveBrain:
    """Bidirectional Gemini Live Audio+Video brain, plus streaming text-mode fallback for `--text-only`."""

    def __init__(self, config: Config, streamer: ScreenStreamer, dispatcher: ToolDispatcher, guard: SafetyGuard, emit_overlay: Callable[[OverlayEvent], None], ui_queue: Optional[queue.Queue[str]] = None, mesh_hub: Optional[Any] = None) -> None:
        self.config, self.streamer, self.dispatcher, self.guard, self.emit_overlay, self.ui_queue = config, streamer, dispatcher, guard, emit_overlay, ui_queue
        self.mesh_hub = mesh_hub
        self.last_trace: list[dict[str, Any]] = []
        self.audio = AudioDuplex(input_rate=16000, output_rate=24000, enabled=config.voice_enabled)
        self._bg_tasks: set[asyncio.Task[Any]] = set()

    async def run(self, stop_event: asyncio.Event) -> None:
        if not self.config.gemini_api_key:
            raise RuntimeError("GEMINI_API_KEY is missing. Set it in .env or run with --demo.")

        if self.mesh_hub is not None:
            await self.mesh_hub.start()

        # Native-audio Live models reject TEXT-only modality; use streaming Gemini VLM for --text-only (P0-4)
        if not self.config.voice_enabled and "native-audio" in self.config.gemini_model:
            try:
                await self._run_text_streaming(stop_event)
            finally:
                if self.mesh_hub is not None:
                    await self.mesh_hub.stop()
            return

        client = genai.Client(api_key=self.config.gemini_api_key, http_options={"api_version": "v1beta"})
        live_cfg: dict[str, Any] = {
            "response_modalities": ["AUDIO"] if self.config.voice_enabled else ["TEXT"],
            "system_instruction": build_system_prompt(self.config.collab_mode, streaming_protocol=False),
            "tools": [{"function_declarations": TOOL_SCHEMAS}],
        }
        if self.config.voice_enabled:
            live_cfg["output_audio_transcription"] = {}

        self.audio.start(asyncio.get_running_loop())
        text_q: asyncio.Queue[str] = asyncio.Queue()
        try:
            async with client.aio.live.connect(model=self.config.gemini_model, config=live_cfg) as session:
                self.guard.set_state(AgentState.WATCHING, "Gemini Live connected")
                print(f"[CoDive] Connected to Gemini Live ({self.config.gemini_model}).")
                tasks = [
                    asyncio.create_task(self._mic_loop(session, stop_event)),
                    asyncio.create_task(self._screen_loop(session, stop_event)),
                    asyncio.create_task(self._text_loop(session, text_q, stop_event)),
                    asyncio.create_task(_stdin_line_reader(text_q, stop_event)),
                    asyncio.create_task(_ui_queue_reader(text_q, self.ui_queue, stop_event)),
                    asyncio.create_task(self._recv_loop(session, stop_event)),
                ]
                done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                stop_event.set()
                for t in pending | self._bg_tasks:
                    t.cancel()
                for t in done:
                    if not t.cancelled() and t.exception():
                        raise t.exception()  # type: ignore[misc]
        finally:
            self.audio.stop()
            if self.mesh_hub is not None:
                await self.mesh_hub.stop()

    async def _run_text_streaming(self, stop_event: asyncio.Event) -> None:
        client = genai.Client(api_key=self.config.gemini_api_key)
        self.guard.set_state(AgentState.WATCHING, f"Gemini Text Stream ({self.config.gemini_text_model})")
        if self.config.initial_task:
            await self._exec_gemini_stream_turn(client, self.config.initial_task, stop_event)
            stop_event.set()
            return
        text_q: asyncio.Queue[str] = asyncio.Queue()
        reader = asyncio.create_task(_stdin_line_reader(text_q, stop_event))
        ui_reader = asyncio.create_task(_ui_queue_reader(text_q, self.ui_queue, stop_event))
        active_turn: Optional[asyncio.Task[None]] = None
        try:
            while not stop_event.is_set() and self.guard.state != AgentState.STOPPED:
                text = await text_q.get()
                if text.lower() in ("/quit", "/exit"):
                    stop_event.set()
                    break
                if _handle_runtime_command(text, self.dispatcher.actor, self.guard, self.emit_overlay):
                    continue
                if self.guard.state == AgentState.PAUSED:
                    self.guard.resume("Resumed by new user instruction")
                self.guard.interrupt("New user instruction")
                if active_turn and not active_turn.done():
                    active_turn.cancel()
                active_turn = asyncio.create_task(self._exec_gemini_stream_turn(client, text, stop_event))
        finally:
            reader.cancel()
            ui_reader.cancel()

    async def _exec_gemini_stream_turn(self, client: genai.Client, task: str, stop_event: asyncio.Event) -> None:
        epoch = self.guard.current_epoch
        sys_prompt = build_system_prompt(self.dispatcher.actor.collab_mode, streaming_protocol=True)
        for step in range(6):
            if stop_event.is_set() or self.guard.should_abort(epoch)[0]:
                return
            frame = await asyncio.to_thread(self.streamer.capture_stream_frame, True)
            parts: list[Any] = []
            if frame:
                parts.append(types.Part.from_bytes(data=frame.jpeg_bytes, mime_type="image/jpeg"))
            parts.append(task if step == 0 else "Screen updated after actions. Emit next SAY/ACT lines, or SAY final summary with no ACT if complete.")
            parser = ActionStreamParser()
            ran_actions = 0
            stream = await client.aio.models.generate_content_stream(
                model=self.config.gemini_text_model,
                contents=parts,
                config=types.GenerateContentConfig(system_instruction=sys_prompt, temperature=0.1),
            )
            async for chunk in stream:
                if self.guard.should_abort(epoch)[0]:
                    return
                for kind, payload in parser.feed(chunk.text or ""):
                    if kind == "say":
                        print(f"[AI] {payload['text']}")
                        self.emit_overlay(OverlayEvent("toast", {"text": payload["text"][:60]}))
                    elif kind == "act":
                        ran_actions += 1
                        await self.dispatcher.dispatch(payload["tool"], payload["args"], epoch)
            for kind, payload in parser.flush():
                if kind == "act":
                    ran_actions += 1
                    await self.dispatcher.dispatch(payload["tool"], payload["args"], epoch)
            if ran_actions == 0:
                return

    async def _mic_loop(self, session: Any, stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            chunk = await self.audio.mic_queue.get()
            if self.guard.state == AgentState.STOPPED:
                break
            await session.send_realtime_input(audio=types.Blob(data=chunk, mime_type="audio/pcm;rate=16000"))

    async def _screen_loop(self, session: Any, stop_event: asyncio.Event) -> None:
        interval = 1.0 / max(0.2, self.config.fps)
        while not stop_event.is_set():
            if self.guard.state not in (AgentState.PAUSED, AgentState.STOPPED):
                frame = await asyncio.to_thread(self.streamer.capture_stream_frame, False)
                if frame is not None:
                    await session.send_realtime_input(video=types.Blob(data=frame.jpeg_bytes, mime_type="image/jpeg"))
            await asyncio.sleep(interval)

    async def _text_loop(self, session: Any, text_q: asyncio.Queue[str], stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            text = await text_q.get()
            if text.lower() in ("/quit", "/exit"):
                stop_event.set()
                return
            if _handle_runtime_command(text, self.dispatcher.actor, self.guard, self.emit_overlay):
                continue
            if self.guard.state == AgentState.PAUSED:
                self.guard.resume("Resumed by new user instruction")
            self.guard.interrupt("User text override")
            self.audio.clear_playback()
            frame = await asyncio.to_thread(self.streamer.capture_stream_frame, True)
            if frame is not None:
                await session.send_realtime_input(video=types.Blob(data=frame.jpeg_bytes, mime_type="image/jpeg"))
            await session.send_client_content(turns={"role": "user", "parts": [{"text": text}]}, turn_complete=True)

    async def _execute_tool_batch(self, session: Any, fcalls: list[Any], epoch: int) -> None:
        responses: list[types.FunctionResponse] = []
        for fc in fcalls:
            print(f"\n[Action] {fc.name}({fc.args})")
            res = await self.dispatcher.dispatch(fc.name, fc.args, epoch)
            responses.append(types.FunctionResponse(id=fc.id, name=fc.name, response={"result": res}))
        await session.send_tool_response(function_responses=responses)
        if not self.guard.should_abort(epoch)[0]:
            fresh = await asyncio.to_thread(self.streamer.capture_stream_frame, True)
            if fresh is not None:
                await session.send_realtime_input(video=types.Blob(data=fresh.jpeg_bytes, mime_type="image/jpeg"))

    async def _recv_loop(self, session: Any, stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            async for msg in session.receive():
                if stop_event.is_set() or self.guard.state == AgentState.STOPPED:
                    stop_event.set()
                    return
                sc = getattr(msg, "server_content", None)
                if sc is not None:
                    if getattr(sc, "interrupted", False):
                        # Full-duplex barge-in: cancel in-flight actions AND flush speaker audio!
                        self.guard.interrupt("Voice barge-in")
                        self.audio.clear_playback()
                    ot = getattr(sc, "output_transcription", None)
                    if ot and getattr(ot, "text", None):
                        print(ot.text, end="", flush=True)
                    mt = getattr(sc, "model_turn", None)
                    if mt and getattr(mt, "parts", None):
                        for part in mt.parts:
                            if getattr(part, "text", None) and not ot:
                                print(part.text, end="", flush=True)
                    if getattr(sc, "turn_complete", False):
                        print()
                if getattr(msg, "data", None):
                    self.audio.enqueue_playback(msg.data)
                tc = getattr(msg, "tool_call", None)
                if tc and getattr(tc, "function_calls", None):
                    # Decoupled execution (P1-3): never block _recv_loop while OS tools execute!
                    ep = self.guard.current_epoch
                    task = asyncio.create_task(self._execute_tool_batch(session, list(tc.function_calls), ep))
                    self._bg_tasks.add(task)
                    task.add_done_callback(self._bg_tasks.discard)


class OpenAIRealtimeBrain:
    """GA `gpt-realtime` bidirectional voice + vision WebSocket brain with non-blocking tool execution."""

    def __init__(self, config: Config, streamer: ScreenStreamer, dispatcher: ToolDispatcher, guard: SafetyGuard, emit_overlay: Callable[[OverlayEvent], None], ui_queue: Optional[queue.Queue[str]] = None, mesh_hub: Optional[Any] = None) -> None:
        self.config, self.streamer, self.dispatcher, self.guard, self.emit_overlay, self.ui_queue = config, streamer, dispatcher, guard, emit_overlay, ui_queue
        self.mesh_hub = mesh_hub
        self.last_trace: list[dict[str, Any]] = []
        self.audio = AudioDuplex(input_rate=24000, output_rate=24000, enabled=config.voice_enabled)
        self._bg_tasks: set[asyncio.Task[Any]] = set()

    async def run(self, stop_event: asyncio.Event) -> None:
        if not self.config.openai_api_key:
            raise RuntimeError("OPENAI_API_KEY is missing. Set it in .env or run with --demo.")

        if self.mesh_hub is not None:
            await self.mesh_hub.start()

        url = f"wss://api.openai.com/v1/realtime?model={self.config.openai_model}"
        headers = {"Authorization": f"Bearer {self.config.openai_api_key}"}
        if "preview" in self.config.openai_model.lower():
            headers["OpenAI-Beta"] = "realtime=v1"

        self.audio.start(asyncio.get_running_loop())
        text_q: asyncio.Queue[str] = asyncio.Queue()
        try:
            async with websockets.connect(url, additional_headers=headers, max_size=16 * 1024 * 1024) as ws:
                await ws.send(json.dumps(build_openai_realtime_session_update(self.config)))
                self.guard.set_state(AgentState.WATCHING, f"OpenAI Realtime ({self.config.openai_model})")
                print(f"[CoDive] Connected to OpenAI Realtime ({self.config.openai_model}).")
                tasks = [
                    asyncio.create_task(self._mic_loop(ws, stop_event)),
                    asyncio.create_task(self._screen_loop(ws, stop_event)),
                    asyncio.create_task(self._text_loop(ws, text_q, stop_event)),
                    asyncio.create_task(_stdin_line_reader(text_q, stop_event)),
                    asyncio.create_task(_ui_queue_reader(text_q, self.ui_queue, stop_event)),
                    asyncio.create_task(self._recv_loop(ws, stop_event)),
                ]
                done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                stop_event.set()
                for t in pending | self._bg_tasks:
                    t.cancel()
                for t in done:
                    if not t.cancelled() and t.exception():
                        raise t.exception()  # type: ignore[misc]
        finally:
            self.audio.stop()
            if self.mesh_hub is not None:
                await self.mesh_hub.stop()

    async def _send_frame(self, ws: Any, frame_bytes: bytes) -> None:
        b64 = base64.b64encode(frame_bytes).decode("ascii")
        await ws.send(json.dumps({
            "type": "conversation.item.create",
            "item": {"type": "message", "role": "user", "content": [{"type": "input_image", "image_url": f"data:image/jpeg;base64,{b64}"}]},
        }))

    async def _mic_loop(self, ws: Any, stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            chunk = await self.audio.mic_queue.get()
            if self.guard.state == AgentState.STOPPED:
                break
            await ws.send(json.dumps({"type": "input_audio_buffer.append", "audio": base64.b64encode(chunk).decode("ascii")}))

    async def _screen_loop(self, ws: Any, stop_event: asyncio.Event) -> None:
        interval = max(1.5, 1.0 / max(0.2, self.config.fps))
        while not stop_event.is_set():
            if self.guard.state not in (AgentState.PAUSED, AgentState.STOPPED):
                frame = await asyncio.to_thread(self.streamer.capture_stream_frame, False)
                if frame is not None:
                    await self._send_frame(ws, frame.jpeg_bytes)
            await asyncio.sleep(interval)

    async def _text_loop(self, ws: Any, text_q: asyncio.Queue[str], stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            text = await text_q.get()
            if text.lower() in ("/quit", "/exit"):
                stop_event.set()
                return
            if _handle_runtime_command(text, self.dispatcher.actor, self.guard, self.emit_overlay):
                continue
            if self.guard.state == AgentState.PAUSED:
                self.guard.resume("Resumed by new user instruction")
            self.guard.interrupt("User text override")
            self.audio.clear_playback()
            await ws.send(json.dumps({"type": "response.cancel"}))
            frame = await asyncio.to_thread(self.streamer.capture_stream_frame, True)
            if frame is not None:
                await self._send_frame(ws, frame.jpeg_bytes)
            await ws.send(json.dumps({
                "type": "conversation.item.create",
                "item": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]},
            }))
            await ws.send(json.dumps({"type": "response.create"}))

    async def _run_tool_call(self, ws: Any, fn_name: str, call_id: str, fn_args: dict[str, Any], epoch: int) -> None:
        print(f"\n[Action] {fn_name}({fn_args})")
        res = await self.dispatcher.dispatch(fn_name, fn_args, epoch)
        await ws.send(json.dumps({
            "type": "conversation.item.create",
            "item": {"type": "function_call_output", "call_id": call_id, "output": json.dumps(res)},
        }))
        if not self.guard.should_abort(epoch)[0]:
            fresh = await asyncio.to_thread(self.streamer.capture_stream_frame, True)
            if fresh is not None:
                await self._send_frame(ws, fresh.jpeg_bytes)
            await ws.send(json.dumps({"type": "response.create"}))

    async def _recv_loop(self, ws: Any, stop_event: asyncio.Event) -> None:
        async for raw in ws:
            if stop_event.is_set() or self.guard.state == AgentState.STOPPED:
                stop_event.set()
                return
            ev = json.loads(raw)
            etype = ev.get("type", "")
            if etype == "input_audio_buffer.speech_started":
                # Instant barge-in: abort running OS actions, flush speaker audio, cancel old model response!
                self.guard.interrupt("Voice barge-in")
                self.audio.clear_playback()
                await ws.send(json.dumps({"type": "response.cancel"}))
            elif etype in ("response.output_audio.delta", "response.audio.delta"):
                delta = ev.get("delta", "")
                if delta and not self.guard.should_abort()[0]:
                    self.audio.enqueue_playback(base64.b64decode(delta))
            elif etype in ("response.output_audio_transcript.delta", "response.audio_transcript.delta", "response.output_text.delta", "response.text.delta"):
                print(ev.get("delta", ""), end="", flush=True)
            elif etype in ("response.output_audio_transcript.done", "response.audio_transcript.done", "response.output_text.done", "response.text.done"):
                print()
            elif etype == "response.function_call_arguments.done":
                try:
                    fn_args = json.loads(ev.get("arguments") or "{}")
                except json.JSONDecodeError:
                    fn_args = {}
                ep = self.guard.current_epoch
                task = asyncio.create_task(self._run_tool_call(ws, ev.get("name", ""), ev.get("call_id", ""), fn_args, ep))
                self._bg_tasks.add(task)
                task.add_done_callback(self._bg_tasks.discard)


class OpenAICompatBrain:
    """SSE line-streaming `ACT:` + Interactive Teach Coach + Trajectory Imitation + Intervention Memory."""

    def __init__(
        self,
        config: Config,
        streamer: ScreenStreamer,
        dispatcher: ToolDispatcher,
        guard: SafetyGuard,
        emit_overlay: Callable[[OverlayEvent], None],
        ui_queue: Optional[queue.Queue[str]] = None,
        recorder: Optional[TrajectoryRecorder] = None,
        learner_timeout_sec: float = 18.0,
        learner_trigger_fn: Optional[Callable[[], Optional[tuple[float, float]]]] = None,
        mesh_hub: Optional[Any] = None,
    ) -> None:
        self.config, self.streamer, self.dispatcher, self.guard, self.emit_overlay, self.ui_queue = (
            config, streamer, dispatcher, guard, emit_overlay, ui_queue
        )
        self.recorder = recorder
        self.learner_timeout_sec = learner_timeout_sec
        self.learner_trigger_fn = learner_trigger_fn
        self.mesh_hub = mesh_hub
        self.last_trace: list[dict[str, Any]] = []
        self._unfinished_goal: str = ""
        self._completed_steps: list[str] = []
        self._collab_session_active: bool = False
        self._followup_queue: list[str] = []
        self._current_episode_actions: list[dict[str, Any]] = []
        self._task_lock = asyncio.Lock()
        self.perception = ContinuousPerceptionBuffer(streamer, fps=5.0)
        self.rsi_engine: Optional[RSIEngine] = getattr(dispatcher, "rsi_engine", None)
        self._text_only_fallback: bool = False
        resolved_profile = infer_coord_profile(config.openai_model, config.provider, config.coord_space)
        if hasattr(self.dispatcher, "coord_harness"):
            self.dispatcher.coord_harness.profile = resolved_profile

    def _current_endpoint_and_headers(self) -> tuple[str, dict[str, str]]:
        """Read latest base_url & API key dynamically so GUI key updates work immediately without restart."""
        base_url = self.config.openai_base_url.rstrip("/")
        headers = {"Content-Type": "application/json"}
        if self.config.openai_api_key:
            headers["Authorization"] = f"Bearer {self.config.openai_api_key}"
        return base_url, headers

    async def _build_structural_screen_text_fallback(self) -> str:
        """Build a 0-screenshot normalized (0..1000) UI control tree + clean page text for text-only endpoints (e.g. deepseek-chat)."""
        lines = [
            "[STRUCTURAL UI SNAPSHOT — Text-mode coordinate tree (normalized 0..1000 screen grid, top-left=(0,0))]:"
        ]
        actor_obj = getattr(self.dispatcher, "actor", None)
        q_fn = getattr(actor_obj, "query_interactive_controls", None)
        controls = await asyncio.to_thread(q_fn) if callable(q_fn) else []
        if isinstance(controls, list) and controls:
            lines.append(f"Interactive UI Controls ({min(80, len(controls))} items — pass center (x, y) to click/type_text):")
            for idx, c in enumerate(controls[:80], 1):
                ed = " [editable]" if getattr(c, "is_editable", False) else ""
                lbl = str(getattr(c, "label", "") or getattr(c, "tag", "control"))[:72]
                role = str(getattr(c, "role", "") or getattr(c, "tag", "el"))
                lines.append(f"  [{idx}] {role}{ed} {lbl!r} -> center=({c.cx:.0f}, {c.cy:.0f})")
        else:
            lines.append("  (No active DOM/Win32 controls opened yet — use `open_url` to search/open web pages or `launch_app` / `window_control`!)")
        if actor_obj is not None and getattr(actor_obj, "effective_background_active", False):
            p_info = await asyncio.to_thread(ContextBridge.grab, actor_obj, "page", 1800)
            p_txt = str(p_info.get("content") or "").strip()
            if p_txt:
                lines.append(f"Visible Page Text:\n{p_txt[:1800]}")
        return "\n".join(lines)

    def _collect_partner_clicks_norm(self) -> list[Any]:
        out: list[Any] = []
        actor_obj = self.dispatcher.actor
        if getattr(actor_obj, "effective_background_active", False) and hasattr(actor_obj, "bg_workspace"):
            for bx, by in actor_obj.bg_workspace.drain_popup_clicks():
                out.append((bx, by))
        else:
            raw = self.guard.drain_human_clicks()
            ignore = self.recorder.ignore_rect_fn() if (self.recorder and self.recorder.ignore_rect_fn) else None
            mapper = actor_obj.mapper
            for sx, sy in raw:
                if ignore and ignore[0] <= sx <= ignore[2] and ignore[1] <= sy <= ignore[3]:
                    continue
                out.append(mapper.to_norm(sx, sy))
        if self.mesh_hub is not None:
            rem = self.mesh_hub.drain_remote_partner_clicks()
            for rx, ry in rem.get("pc", []):
                out.append((rx, ry))
            for rx, ry in rem.get("phone", []):
                out.append({"device": "phone", "xy": (rx, ry)})
        return out[-8:]

    def compose_redirected_goal(
        self, new_instruction: str, was_in_flight: bool, partner_clicks: Optional[list[Any]] = None
    ) -> str:
        """Merge a mid-task human intervention/redirect (plus user's own mouse clicks!) with ongoing mission."""
        clean_new = new_instruction.strip()
        if not (was_in_flight or self._unfinished_goal):
            return clean_new
        prev_goal = self._unfinished_goal or clean_new
        done_so_far = ", ".join(self._completed_steps[-10:]) if self._completed_steps else "none yet"
        clicks_line = (
            f"Human partner clicked on screen during handoff at normalized (0..1000) coords: {partner_clicks}\n"
            if partner_clicks
            else ""
        )
        return (
            f"[MID-TASK HUMAN INTERVENTION / CO-PILOT TURN]\n"
            f"Original overarching mission: {prev_goal}\n"
            f"Actions already completed so far: [{done_so_far}]\n"
            f"{clicks_line}"
            f"LATEST HUMAN INSTRUCTION (HIGHEST PRIORITY): {clean_new}\n"
            "Adapt immediately to the human's latest instruction and the current live screen state, "
            "while still preserving any remaining parts of the mission that were not cancelled."
        )

    @staticmethod
    async def _cancel_and_await(task: Optional[asyncio.Task[Any]]) -> None:
        """Strictly serialize cancellation so old task actions & finally-blocks NEVER interleave with a new turn."""
        if task is None or task.done():
            return
        task.cancel()
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=1.5)
        except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
            pass

    async def run(self, stop_event: asyncio.Event) -> None:
        base_url, headers = self._current_endpoint_and_headers()
        if self.mesh_hub is not None:
            await self.mesh_hub.start()
        self.perception.start(stop_event)
        self.guard.set_state(AgentState.WATCHING, f"Ready ({self.config.openai_model})")

        if self.config.initial_task:
            try:
                await self.run_task(self.config.initial_task, base_url, headers, stop_event)
            finally:
                self.perception.stop()
                if self.mesh_hub is not None:
                    await self.mesh_hub.stop()
                stop_event.set()
            return

        print(f"[CoDive] Ready ({self.config.openai_model}). Use floating desktop bar, 🎙️ mic, or terminal:")
        text_q: asyncio.Queue[str] = asyncio.Queue()
        reader = asyncio.create_task(_stdin_line_reader(text_q, stop_event))
        ui_reader = asyncio.create_task(_ui_queue_reader(text_q, self.ui_queue, stop_event))
        active_task: Optional[asyncio.Task[None]] = None
        try:
            while not stop_event.is_set() and self.guard.state != AgentState.STOPPED:
                task_str = await text_q.get()
                base_url, headers = self._current_endpoint_and_headers()
                low = task_str.strip().lower()
                if low in ("/quit", "/exit"):
                    stop_event.set()
                    break
                if low in ("/apikey", "/key", "/settings"):
                    self.emit_overlay(OverlayEvent("open_apikey_dialog", {}))
                    continue
                if low == "/stop":
                    self._followup_queue.clear()
                    self.guard.interrupt("User clicked Stop button")
                    await self._cancel_and_await(active_task)
                    self.guard.set_state(AgentState.WATCHING, "已停止当前操作")
                    self.emit_overlay(OverlayEvent("toast", {"text": "⏹ 已停止当前操作"}))
                    continue
                if low == "/clear_context":
                    self._unfinished_goal = ""
                    self._completed_steps.clear()
                    self._followup_queue.clear()
                    self._collab_session_active = False
                    self.emit_overlay(OverlayEvent("collab_resumed", {}))
                    continue
                if low in ("/continue", "继续", "下一步", "接着做", "continue", "next"):
                    if not self._unfinished_goal:
                        self.emit_overlay(OverlayEvent("toast", {"text": "当前没有待继续的协作步骤"}))
                        continue
                    if self.guard.state == AgentState.PAUSED:
                        self.guard.resume("Resumed via Collab continue")
                    self.guard.interrupt("Collab continue next stage")
                    await self._cancel_and_await(active_task)
                    p_clicks = self._collect_partner_clicks_norm()
                    self.emit_overlay(OverlayEvent("collab_resumed", {}))
                    cont_prompt = self.compose_redirected_goal(
                        "用户点击了【继续下一步】：请观察当前最新画面（以及用户刚才自己点击的位置），仅推进【下一小步】操作，完成后再次交棒给用户（若全部目标已达成则输出 DONE:）。",
                        was_in_flight=True,
                        partner_clicks=p_clicks,
                    )
                    active_task = asyncio.create_task(
                        self.run_task(cont_prompt, base_url, headers, stop_event, force_collab_stage=self._collab_session_active)
                    )
                    continue
                if low == "/record":
                    if self.recorder is not None:
                        self.recorder.start_recording()
                        self.emit_overlay(OverlayEvent("coach", {
                            "title": "示范录制中",
                            "text": "请直接点击操作，完成后点下方【● 接力】",
                            "accent": "magenta",
                            "duration": 60.0,
                        }))
                        print("[Imitate] Started recording user demonstration trajectory...")
                    continue
                if low == "/imitate" or low.startswith("/imitate "):
                    hint = task_str.strip()[8:].strip()
                    if self.guard.state == AgentState.PAUSED:
                        self.guard.resume("Resumed for trajectory imitation")
                    self.guard.interrupt("Start trajectory imitation")
                    await self._cancel_and_await(active_task)
                    steps = self.recorder.stop_recording() if (self.recorder and self.recorder.recording) else (self.recorder.get_steps() if self.recorder else [])
                    if not steps:
                        self.emit_overlay(OverlayEvent("toast", {"text": "未录到操作轨迹，请先点【示范】操作几步"}))
                        continue
                    traj_jpg = self.recorder.render_annotated_trajectory_jpeg(steps) if self.recorder else None
                    active_task = asyncio.create_task(self.run_imitation(steps, traj_jpg, hint, base_url, headers, stop_event))
                    continue

                if _handle_runtime_command(
                    task_str,
                    self.dispatcher.actor,
                    self.guard,
                    self.emit_overlay,
                    mesh_hub=self.mesh_hub,
                    rsi_engine=self.rsi_engine,
                    region_lens=getattr(self.dispatcher, "region_lens", None),
                    time_machine=getattr(self.dispatcher, "time_machine", None),
                ):
                    if is_undo_utterance(task_str):
                        await self._cancel_and_await(active_task)
                    if task_str.strip().lower().startswith("/mode ") and self.dispatcher.actor.collab_mode != CollabMode.COLLAB:
                        self._collab_session_active = False
                        self.emit_overlay(OverlayEvent("collab_resumed", {}))
                    continue

                was_running = bool(active_task and not active_task.done())
                intent = classify_followup_intent(task_str, was_running=was_running)
                interrupted_act = self._current_episode_actions[-1] if (was_running and self._current_episode_actions) else None

                if intent == "abort":
                    self._followup_queue.clear()
                    self.guard.interrupt("User requested stop")
                    await self._cancel_and_await(active_task)
                    self.guard.set_state(AgentState.WATCHING, "已停止当前动作")
                    self.emit_overlay(OverlayEvent("toast", {"text": "已立即停止当前任务"}))
                    continue

                if intent == "backchannel" and was_running:
                    # Absorb conversational acknowledgments ('嗯', '好的', 'uh-huh') without interrupting active work
                    continue

                if intent == "append" and was_running:
                    self._followup_queue.append(task_str.strip())
                    self.emit_overlay(OverlayEvent("toast", {"text": f"已追加连续指令: {task_str.strip()[:28]}"}))
                    continue

                if self.guard.state == AgentState.PAUSED:
                    self.guard.resume("Resumed by new user instruction")
                self.guard.interrupt("New user instruction")
                await self._cancel_and_await(active_task)
                self._followup_queue.clear()
                p_clicks = self._collect_partner_clicks_norm() if (self._collab_session_active or self._unfinished_goal) else []
                if was_running and self.rsi_engine is not None and self.rsi_engine.enabled:
                    app_dom, _ = detect_active_app_context(self.dispatcher.actor)
                    gene = self.rsi_engine.record_human_barge_in(
                        app_domain=app_dom,
                        prev_goal=self._unfinished_goal,
                        human_correction=task_str,
                        interrupted_action=interrupted_act,
                        partner_clicks=p_clicks,
                        model_name=self.config.openai_model,
                    )
                    if gene is not None:
                        self.emit_overlay(OverlayEvent("rsi_badge", {**self.rsi_engine.stats_summary(), "learned_label": "✦ 已记住纠偏规则"}))
                self.emit_overlay(OverlayEvent("collab_resumed", {}))
                inferred = infer_effective_collab_mode(task_str, self.dispatcher.actor.collab_mode)
                use_collab_stage = (inferred == CollabMode.COLLAB) or (
                    self._collab_session_active and self.dispatcher.actor.collab_mode in (CollabMode.COLLAB, CollabMode.AUTO)
                )
                merged_goal = self.compose_redirected_goal(task_str, was_in_flight=was_running, partner_clicks=p_clicks)
                active_task = asyncio.create_task(
                    self.run_task(
                        merged_goal,
                        base_url,
                        headers,
                        stop_event,
                        raw_goal=task_str,
                        force_collab_stage=use_collab_stage,
                    )
                )
        finally:
            self.perception.stop()
            await self._cancel_and_await(active_task)
            reader.cancel()
            ui_reader.cancel()
            if self.mesh_hub is not None:
                await self.mesh_hub.stop()

    async def _wait_for_human_mouse_idle(
        self, task_epoch: int, pre_window_sec: float = 0.0
    ) -> tuple[bool, bool]:
        """Yield cursor permission while human moves/clicks/scrolls; in Background Mode only Pop-Up interaction yields!"""
        rem_fn = getattr(self.dispatcher.actor, "human_active_remaining", self.guard.human_active_remaining)
        if pre_window_sec > 0.0:
            t_pre = time.monotonic() + pre_window_sec
            while time.monotonic() < t_pre:
                if self.guard.should_abort_task(task_epoch)[0]:
                    return False, False
                if rem_fn() > 0.0:
                    break
                await asyncio.sleep(0.08)

        human_intervened = False
        last_ui_ts = 0.0
        while True:
            if self.guard.should_abort_task(task_epoch)[0]:
                return False, human_intervened
            rem = rem_fn()
            if rem <= 0.0:
                break
            human_intervened = True
            now = time.monotonic()
            if (now - last_ui_ts) >= 0.25:
                last_ui_ts = now
                msg = f"🤝 你正在操作工作台 · 停手 {rem:.1f}s 后自动继续"
                self.guard.set_state(AgentState.GUIDING, msg)
                self.emit_overlay(OverlayEvent("state", {"state": AgentState.GUIDING, "reason": msg}))
            await asyncio.sleep(min(0.10, max(0.04, rem)))

        if human_intervened:
            self.guard.set_state(AgentState.WATCHING, "停手 2s · AI 自动继续")
            self.emit_overlay(OverlayEvent("toast", {"text": "🤝 已检测到你停手，AI 自动根据最新画面继续…", "duration": 2.2}))
        return True, human_intervened

    async def _wait_for_ui_settle(
        self, epoch: int, min_sec: float = 0.14, max_sec: float = 0.65, target_device: str = "pc"
    ) -> None:
        """Fast adaptive UI settle: event-driven CDP MutationObserver/fetch-quiet in Background Sandbox, or thumbnail diff."""
        if self.guard.should_abort(epoch)[0]:
            return
        active_streamer = (
            self.mesh_hub.get_streamer(target_device)
            if (self.mesh_hub is not None and target_device == "phone")
            else self.streamer
        )
        if target_device != "phone":
            dom_settle_fn = getattr(active_streamer, "wait_for_dom_settle", None)
            if callable(dom_settle_fn):
                q_ms = max(35, min(180, int(round(min_sec * 400))))
                m_ms = max(q_ms + 40, min(1500, int(round(max_sec * 800))))
                dom_res = await asyncio.to_thread(dom_settle_fn, q_ms, m_ms)
                if isinstance(dom_res, dict):
                    return

        t0 = time.monotonic()
        await asyncio.sleep(min_sec)
        if self.guard.should_abort(epoch)[0]:
            return
        try:
            prev = await asyncio.to_thread(active_streamer.quick_thumb)
        except Exception:
            return
        while (time.monotonic() - t0) < max_sec:
            if self.guard.should_abort(epoch)[0]:
                return
            await asyncio.sleep(0.11)
            try:
                cur = await asyncio.to_thread(active_streamer.quick_thumb)
                if float(np.mean(np.abs(cur - prev))) < 1.2:
                    return
                prev = cur
            except Exception:
                return

    async def run_imitation(
        self,
        steps: list[DemoStep],
        trajectory_jpeg: Optional[bytes],
        user_hint: str,
        base_url: str,
        headers: dict[str, str],
        stop_event: asyncio.Event,
    ) -> None:
        """Infer pattern from user's demonstrated trajectory and autonomously execute remaining items."""
        prev_mode = self.dispatcher.actor.collab_mode
        if prev_mode == CollabMode.TEACH:
            self.dispatcher.actor.collab_mode = CollabMode.IMITATE
        prompt = build_imitation_prompt(steps, user_hint)
        try:
            await self.run_task(prompt, base_url, headers, stop_event, demo_map_jpeg=trajectory_jpeg)
        finally:
            self.dispatcher.actor.collab_mode = prev_mode

    async def run_task(
        self,
        task: str,
        base_url: str,
        headers: dict[str, str],
        stop_event: asyncio.Event,
        raw_goal: Optional[str] = None,
        demo_map_jpeg: Optional[bytes] = None,
        force_collab_stage: bool = False,
    ) -> None:
        async with self._task_lock:
            await self._run_task_locked(
                task=task,
                base_url=base_url,
                headers=headers,
                stop_event=stop_event,
                raw_goal=raw_goal,
                demo_map_jpeg=demo_map_jpeg,
                force_collab_stage=force_collab_stage,
            )

    async def _run_task_locked(
        self,
        task: str,
        base_url: str,
        headers: dict[str, str],
        stop_event: asyncio.Event,
        raw_goal: Optional[str] = None,
        demo_map_jpeg: Optional[bytes] = None,
        force_collab_stage: bool = False,
    ) -> None:
        task_epoch = self.guard.current_task_epoch
        self.last_trace = []
        cfg_base, dyn_headers = self._current_endpoint_and_headers()
        base_url = (base_url or cfg_base).rstrip("/")
        if headers:
            merged_hdr = dict(headers)
            if "Authorization" not in merged_hdr and "Authorization" in dyn_headers:
                merged_hdr["Authorization"] = dyn_headers["Authorization"]
            headers = merged_hdr
        else:
            headers = dyn_headers

        # Foolproof consumer guard: if user submitted a task before entering an API key (and not running mock/local),
        # gently pop open the 1-time DeepSeek API key card instead of failing with a raw HTTP 401!
        if (
            not has_usable_api_key(self.config)
            and "127.0.0.1" not in base_url
            and "localhost" not in base_url
        ):
            self.emit_overlay(
                OverlayEvent(
                    "open_apikey_dialog",
                    {
                        "reason": "只需填入一次 DeepSeek 密钥即可开始帮你操作",
                        "pending_task": raw_goal or task,
                    },
                )
            )
            self.emit_overlay(OverlayEvent("toast", {"text": "🔑 请先粘贴一次 DeepSeek API 密钥即可开始使用", "duration": 4.5}))
            return
        if not self._unfinished_goal:
            self._unfinished_goal = raw_goal or task
        elif raw_goal:
            self._unfinished_goal = f"{self._unfinished_goal} -> Override: {raw_goal}"

        saved_actor_mode = self.dispatcher.actor.collab_mode
        effective_mode = (
            CollabMode.COLLAB
            if force_collab_stage
            else infer_effective_collab_mode(raw_goal or task, saved_actor_mode)
        )
        if demo_map_jpeg is not None and saved_actor_mode != CollabMode.TEACH:
            effective_mode = CollabMode.IMITATE
        if effective_mode != saved_actor_mode:
            self.dispatcher.actor.collab_mode = effective_mode

        use_stream_act = self.config.stream_actions
        is_teach_mode = effective_mode == CollabMode.TEACH
        is_collab_mode = effective_mode == CollabMode.COLLAB
        self._collab_session_active = is_collab_mode
        # Ambient Selection / Clipboard Bridge: zero-turn lossless data attachment when user says "选中的..." or "剪贴板..."
        ambient_src = detect_ambient_context_intent(raw_goal or task)
        if ambient_src is not None:
            grabbed = await asyncio.to_thread(ContextBridge.grab, self.dispatcher.actor, ambient_src, 5000)
            g_txt = str(grabbed.get("content") or "").strip()
            if g_txt:
                inj_flags = grabbed.get("injection_flags") or []
                task = f"{task}\n\n{wrap_untrusted_context_block(ambient_src, g_txt, inj_flags)}"

        has_phone_init = bool(self.mesh_hub is not None and self.mesh_hub.has_device("phone"))
        bg_active_init = bool(getattr(self.dispatcher.actor, "effective_background_active", False))
        r_lens = getattr(self.dispatcher, "region_lens", None)
        frozen_sys_sig = (effective_mode, use_stream_act, has_phone_init, bg_active_init)
        messages: list[dict[str, Any]] = [
            {
                "role": "system",
                "content": build_system_prompt(
                    effective_mode,
                    streaming_protocol=use_stream_act,
                    multi_device=has_phone_init,
                    background_mode=bg_active_init,
                ),
            }
        ]
        tools = [{"type": "function", "function": s} for s in TOOL_SCHEMAS]
        delta_focuser = VisualDeltaFocuser()
        last_action_logs: list[dict[str, Any]] = []
        last_learner_obs: Optional[dict[str, Any]] = None
        prev_xy_sig: Optional[tuple[str, str, float, float]] = None
        idle_streak = 0
        episode_t0 = time.monotonic()
        self._current_episode_actions = []
        active_gene_ids: list[str] = []
        had_human_intervention = False
        episode_finalized = False

        def _finalize_rsi_episode(succeeded: bool) -> None:
            nonlocal episode_finalized
            if episode_finalized or is_teach_mode or self.rsi_engine is None or not self.rsi_engine.enabled:
                return
            if not self._current_episode_actions:
                return
            episode_finalized = True
            app_dom, _ = detect_active_app_context(self.dispatcher.actor)
            obs = self.rsi_engine.observe_episode(
                raw_goal=raw_goal or task,
                model_name=self.config.openai_model,
                app_domain=app_dom,
                action_history=list(self._current_episode_actions),
                succeeded=succeeded,
                elapsed_ms=(time.monotonic() - episode_t0) * 1000.0,
                active_gene_ids=active_gene_ids,
                had_human_barge_in=had_human_intervention,
            )
            sk = obs.get("compiled_skill")
            if sk is not None or obs.get("genes_added") or obs.get("calibrations_added"):
                st = self.rsi_engine.stats_summary()
                lbl = (
                    f"✦ 已习得技能: {sk.name[:18]} ({sk.raw_steps_before}步→1步)"
                    if sk is not None
                    else "✦ 已自动校准操作策略"
                )
                self.emit_overlay(OverlayEvent("rsi_badge", {**st, "learned_label": lbl}))
                if sk is not None and sk.uses == 1:
                    self.emit_overlay(OverlayEvent("toast", {"text": lbl, "duration": 3.6}))

        async with httpx.AsyncClient(timeout=60.0) as client:
            try:
                for step in range(max(1, self.config.max_steps)):
                    if stop_event.is_set() or self.guard.should_abort_task(task_epoch)[0]:
                        return
                    ok_idle, human_intervened = await self._wait_for_human_mouse_idle(task_epoch)
                    if not ok_idle or stop_event.is_set() or self.guard.should_abort_task(task_epoch)[0]:
                        return
                    epoch = self.guard.current_epoch
                    partner_clicks = self._collect_partner_clicks_norm() if step > 0 else []
                    was_yielded = any(
                        al.get("result", {}).get("status") == "yielded_to_human" for al in last_action_logs
                    )
                    human_note = ""
                    if human_intervened or partner_clicks or was_yielded:
                        had_human_intervention = True
                        if partner_clicks and self._current_episode_actions and self.rsi_engine is not None and self.rsi_engine.enabled:
                            prev_act = self._current_episode_actions[-1]
                            if (prev_act.get("result") or {}).get("verified_change") is False:
                                pxy = _extract_primary_xy(prev_act)
                                pc0 = partner_clicks[0]
                                if pxy and isinstance(pc0, (list, tuple)) and len(pc0) == 2:
                                    adom, _ = detect_active_app_context(self.dispatcher.actor)
                                    self.rsi_engine.record_spatial_correction(
                                        model_name=self.config.openai_model,
                                        app_domain=adom,
                                        miss_xy=pxy,
                                        hit_xy=(float(pc0[0]), float(pc0[1])),
                                        target_label=str(prev_act.get("target") or ""),
                                        weight=2.0,
                                    )
                        c_info = f" and clicked/tapped at normalized coords {partner_clicks}" if partner_clicks else ""
                        human_note = (
                            f"\n🤝 LIVE HUMAN INTERVENTION: The human partner briefly operated the mouse{c_info}, "
                            f"then paused for {self.guard.human_yield_sec:.1f}s so you can continue. "
                            "Inspect the fresh screenshot carefully, respect whatever item/state they selected, and continue the remaining work!"
                        )
                    has_phone = bool(self.mesh_hub is not None and self.mesh_hub.has_device("phone"))
                    bg_active_now = bool(getattr(self.dispatcher.actor, "effective_background_active", False))

                    # Fold any streaming additive follow-up clauses spoken/typed while previous action ran!
                    if self._followup_queue:
                        appended = "；".join(self._followup_queue)
                        self._followup_queue.clear()
                        task = f"{task}\n[LIVE APPENDED USER FOLLOW-UP]: {appended}"
                        self._unfinished_goal = f"{self._unfinished_goal} + {appended}"

                    for m in messages:
                        if m.get("role") == "user" and isinstance(m.get("content"), list):
                            m["content"] = [
                                c for c in m["content"]
                                if c.get("type") != "image_url"
                                and not str(c.get("text", "")).startswith(("[LIVE SCREEN ", "[Δ HIGH-RES "))
                            ]
                    frame = await (self.perception.grab_fresh(0.18) if step == 0 else asyncio.to_thread(self.streamer.capture_stream_frame, True))
                    if frame is not None and r_lens is not None and r_lens.active and not bg_active_now:
                        frame = await asyncio.to_thread(r_lens.crop_frame, frame, self.config.max_frame_dim)
                    c_harness = getattr(self.dispatcher, "coord_harness", None)
                    if frame is not None and c_harness is not None:
                        c_harness.update_sent_image_size("pc", frame.width, frame.height)
                    raw_jpg = frame.jpeg_bytes if frame else b""
                    if hasattr(self.dispatcher, "_latest_frame_jpeg"):
                        self.dispatcher._latest_frame_jpeg = raw_jpg
                    raw_phone_jpg = b""
                    if has_phone and self.mesh_hub is not None:
                        p_frame = await asyncio.to_thread(self.mesh_hub.get_streamer("phone").capture_stream_frame, True)
                        if p_frame is not None and c_harness is not None:
                            c_harness.update_sent_image_size("phone", p_frame.width, p_frame.height)
                        raw_phone_jpg = p_frame.jpeg_bytes if p_frame else b""

                    rsi_addendum = ""
                    if not is_teach_mode and self.rsi_engine is not None and self.rsi_engine.enabled:
                        app_dom_now, _ = detect_active_app_context(self.dispatcher.actor)
                        rsi_addendum, _, step_gids = self.rsi_engine.build_prompt_addendum(app_dom_now, raw_goal or task)
                        for gid in step_gids:
                            if gid not in active_gene_ids:
                                active_gene_ids.append(gid)
                        dyn_schemas = self.rsi_engine.dynamic_tool_schemas(app_dom_now, raw_goal or task)
                        tools = [{"type": "function", "function": s} for s in (TOOL_SCHEMAS + dyn_schemas)]

                    # Keep `messages[0]` strictly frozen for Prefix KV-Cache / RadixAttention hit stability unless topology flips
                    cur_sys_sig = (effective_mode, use_stream_act, has_phone, bg_active_now)
                    if cur_sys_sig != frozen_sys_sig:
                        frozen_sys_sig = cur_sys_sig
                        messages[0]["content"] = build_system_prompt(
                            effective_mode,
                            streaming_protocol=use_stream_act,
                            multi_device=has_phone,
                            background_mode=bg_active_now,
                        )
                    epilogue_hints = compose_epilogue_runtime_hints(
                        coord_hint=c_harness.prompt_hint(has_phone=has_phone) if c_harness is not None else "",
                        rsi_hint=rsi_addendum,
                        region_hint=r_lens.prompt_hint() if (r_lens is not None and r_lens.active and not bg_active_now) else "",
                    )

                    stagnation_note = ""
                    if last_action_logs:
                        last_a = last_action_logs[-1]
                        last_dev = str((last_a.get("result") or {}).get("device") or (last_a.get("args") or {}).get("device") or "pc")
                        lxy = _extract_primary_xy(last_a)
                        no_change = last_a.get("result", {}).get("verified_change") is False
                        repeated_xy = bool(
                            lxy and prev_xy_sig and prev_xy_sig[0] == last_dev and prev_xy_sig[1] == last_a["tool"]
                            and math.hypot(lxy[0] - prev_xy_sig[2], lxy[1] - prev_xy_sig[3]) < 24.0
                        )
                        if lxy and (no_change or repeated_xy):
                            if last_dev == "phone" and raw_phone_jpg:
                                raw_phone_jpg = _annotate_missed_point_jpeg(raw_phone_jpg, lxy[0], lxy[1])
                            elif raw_jpg:
                                raw_jpg = _annotate_missed_point_jpeg(raw_jpg, lxy[0], lxy[1])
                            stagnation_note = (
                                f"\n⚠️ STAGNATION ALERT: Your previous `{last_a['tool']}` on device={last_dev!r} at ({lxy[0]:.0f}, {lxy[1]:.0f}) "
                                "had NO visual effect or repeated a failed coordinate (marked with a RED ✕ on that device's screenshot)! "
                                "Do NOT repeat that same coordinate — look where the target element actually is relative to the RED ✕ and adjust!"
                            )
                        if lxy:
                            prev_xy_sig = (last_dev, last_a["tool"], lxy[0], lxy[1])

                    if has_phone:
                        raw_jpg = _stamp_device_badge_jpeg(raw_jpg, 'DEVICE="pc"', (56, 189, 248))
                        raw_phone_jpg = _stamp_device_badge_jpeg(raw_phone_jpg, 'DEVICE="phone"', (16, 185, 129))

                    delta_note = ""
                    delta_zoom_b64 = ""
                    send_pc_jpg = raw_jpg
                    if self.config.delta_focus and raw_jpg and not is_teach_mode:
                        df_pkg = await asyncio.to_thread(
                            delta_focuser.process_step_frame, raw_jpg, step, self.config.jpeg_quality
                        )
                        send_pc_jpg = df_pkg.primary_jpeg
                        if step > 0 and df_pkg.prompt_note:
                            delta_note = df_pkg.prompt_note
                        if step > 0 and not has_phone and df_pkg.delta_zoom_jpeg:
                            delta_zoom_b64 = base64.b64encode(df_pkg.delta_zoom_jpeg).decode("ascii")

                    b64 = base64.b64encode(send_pc_jpg).decode("ascii") if send_pc_jpg else ""
                    b64_phone = base64.b64encode(raw_phone_jpg).decode("ascii") if raw_phone_jpg else ""
                    if step == 0:
                        prompt = task
                    elif is_teach_mode and last_learner_obs is not None:
                        obs_s = json.dumps(last_learner_obs, ensure_ascii=False)
                        prompt = (
                            f"Tutorial goal: {task}\n"
                            f"Learner interaction observation after your last guidance step: {obs_s}\n"
                            "Inspect the updated screenshot: if the newcomer completed the step correctly, praise briefly and guide the NEXT single step "
                            "with SAY: + highlight_box/point_at. If they misclicked or opened the wrong menu, gently point them to the right control. "
                            "If they have visibly finished the entire tutorial goal, call clear_annotations and emit DONE: <celebration summary>."
                        )
                    elif last_action_logs:
                        fb = json.dumps(last_action_logs, ensure_ascii=False)
                        prompt = (
                            f"Original user goal: {task}\n"
                            f"Previous step execution results: {fb}{stagnation_note}{delta_note}{human_note}\n"
                            "Inspect the updated screenshot(s) carefully. If a click missed or the target window/app just opened, "
                            "emit the next ACT: steps needed to finish the goal. Emit DONE: <summary> ONLY when the entire goal is visibly accomplished."
                        )
                    else:
                        prompt = (
                            f"Original user goal: {task}{delta_note}{human_note}\n"
                            "No action or DONE: was emitted on the last turn. Inspect the screen now: "
                            "if the entire goal is visibly finished, reply with DONE: <summary>; otherwise emit the next ACT: line."
                        )

                    if self.mesh_hub is not None:
                        vault_ctx = self.mesh_hub.vault.format_for_prompt()
                        if vault_ctx:
                            prompt = f"{prompt}\n\n{vault_ctx}"
                    if epilogue_hints:
                        prompt = f"{prompt}\n\n{epilogue_hints}"

                    user_parts: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
                    if self._text_only_fallback:
                        struct_snap = await self._build_structural_screen_text_fallback()
                        user_parts.append({"type": "text", "text": struct_snap})
                    elif step == 0 and demo_map_jpeg:
                        b64_demo = base64.b64encode(demo_map_jpeg).decode("ascii")
                        user_parts.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64_demo}"}})
                    if not self._text_only_fallback:
                        if has_phone and b64_phone:
                            user_parts.append({"type": "text", "text": '[LIVE SCREEN 1 — device="pc" (Desktop PC, normalized 0..1000)]:'})
                            user_parts.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}})
                            user_parts.append({"type": "text", "text": '[LIVE SCREEN 2 — device="phone" (Android Phone, normalized 0..1000)]:'})
                            user_parts.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64_phone}"}})
                        else:
                            user_parts.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}})
                            if delta_zoom_b64:
                                user_parts.append({"type": "text", "text": "[Δ HIGH-RES CHANGED P-FRAME PATCH (newly updated UI region closeup)]:"})
                                user_parts.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{delta_zoom_b64}"}})
                    messages.append({"role": "user", "content": user_parts})

                    if use_stream_act:
                        action_logs, full_txt, saw_done = await self._stream_sse_step(
                            client, base_url, headers, messages, epoch, step_num=step + 1, teach_coach=is_teach_mode
                        )
                        messages.append({"role": "assistant", "content": full_txt})
                        last_action_logs = action_logs
                        for al in action_logs:
                            al_enriched = dict(al)
                            norm_a = (al.get("result") or {}).get("norm_args")
                            if isinstance(norm_a, dict):
                                al_enriched["args"] = dict(norm_a)
                            al_enriched["pre_frame_jpeg"] = raw_jpg
                            al_xy = _extract_primary_xy(al_enriched)
                            if al_xy and raw_jpg:
                                al_enriched["patch_dhash"] = compute_patch_dhash(raw_jpg, al_xy[0], al_xy[1])
                            self._current_episode_actions.append(al_enriched)
                            if al.get("result", {}).get("status") == "ok":
                                self._completed_steps.append(f"{al['tool']}({al.get('target', '')})")
                        if saw_done:
                            _finalize_rsi_episode(succeeded=True)
                            self._unfinished_goal = ""
                            self._completed_steps.clear()
                            self._collab_session_active = False
                            self.emit_overlay(OverlayEvent("collab_resumed", {}))
                            if is_teach_mode:
                                self.emit_overlay(OverlayEvent("clear", {}))
                            elif getattr(self.dispatcher.actor, "effective_background_active", False):
                                done_line = next(
                                    (t.get("text", "") for t in reversed(self.last_trace) if t.get("kind") in ("done", "say") and t.get("text")),
                                    "后台任务已完成",
                                )
                                self.emit_overlay(OverlayEvent("bg_task_done", {"summary": str(done_line)}))
                            return
                        saw_explicit_checkpoint = any(al["tool"] == "checkpoint_user" for al in action_logs)
                        if saw_explicit_checkpoint:
                            cp_lbl = next(
                                (str(al.get("args", {}).get("label", "")) for al in reversed(action_logs) if al["tool"] == "checkpoint_user"),
                                "请完成此关键确认后点击继续。",
                            )
                            self.guard.set_state(AgentState.GUIDING, "等待人工关键确认")
                            self.emit_overlay(OverlayEvent("collab_handoff", {
                                "title": "🤝 关键节点请确认",
                                "text": cp_lbl,
                            }))
                            return
                        if is_teach_mode and action_logs:
                            # Wait interactively for the newcomer to perform the guided step!
                            last_learner_obs = await asyncio.to_thread(
                                LearnerStepWatcher.wait_for_learner_action,
                                self.streamer,
                                self.guard,
                                epoch,
                                self.learner_timeout_sec,
                                self.learner_trigger_fn,
                            )
                            if last_learner_obs.get("event") == "interrupted":
                                return
                            idle_streak = 0
                        elif not action_logs:
                            waiting_kw = ("稍等", "等待", "加载", "正在打开", "loading", "wait")
                            if step == 0 and not any(k in full_txt.lower() for k in waiting_kw):
                                self._unfinished_goal = ""
                                self._completed_steps.clear()
                                return
                            idle_streak += 1
                            if idle_streak >= 2:
                                return
                            await asyncio.sleep(0.9)
                        else:
                            idle_streak = 0
                            settle_dev = getattr(self.dispatcher, "last_target_device", "pc")
                            await self._wait_for_ui_settle(epoch, target_device=settle_dev)
                            if is_collab_mode:
                                # Proactive zero-confirm pacing: give human a comfortable window to touch mouse;
                                # if they move mouse, yields 2s automatically; if not, continues seamlessly!
                                ok_c, _ = await self._wait_for_human_mouse_idle(task_epoch, pre_window_sec=0.65)
                                if not ok_c:
                                    return
                    else:
                        resp = await client.post(
                            f"{base_url}/chat/completions",
                            headers=headers,
                            json={"model": self.config.openai_model, "messages": messages, "tools": tools, "temperature": 0.1},
                        )
                        resp.raise_for_status()
                        msg = resp.json()["choices"][0]["message"]
                        messages.append(msg)
                        if msg.get("content"):
                            txt = str(msg["content"]).strip()
                            print(f"[AI] {txt}")
                            self.emit_overlay(OverlayEvent("toast", {"text": txt[:64]}))
                            asyncio.create_task(_speak_text_async(txt[:240], self.config.voice_enabled, epoch, self.guard, self.emit_overlay))
                        tcalls = msg.get("tool_calls") or []
                        if not tcalls:
                            _finalize_rsi_episode(succeeded=bool(self._current_episode_actions))
                            return
                        for tc in tcalls:
                            if self.guard.should_abort(epoch)[0]:
                                return
                            fn = tc["function"]["name"]
                            fargs = json.loads(tc["function"].get("arguments") or "{}")
                            res = await self.dispatcher.dispatch(fn, fargs, epoch)
                            canon_args = res.get("norm_args") if isinstance(res.get("norm_args"), dict) else fargs
                            enr = {"tool": fn, "args": dict(canon_args), "target": fargs.get("target", ""), "result": res, "pre_frame_jpeg": raw_jpg}
                            xy_tc = _extract_primary_xy(enr)
                            if xy_tc and raw_jpg:
                                enr["patch_dhash"] = compute_patch_dhash(raw_jpg, xy_tc[0], xy_tc[1])
                            self._current_episode_actions.append(enr)
                            messages.append({"role": "tool", "tool_call_id": tc["id"], "content": json.dumps(res)})
                        await self._wait_for_ui_settle(epoch)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                friendly_msg, reopen_key = format_friendly_api_error(exc)
                print(f"[CoDive] {friendly_msg} ({exc})", file=sys.stderr)
                self.emit_overlay(OverlayEvent("toast", {"text": friendly_msg, "duration": 5.5}))
                if reopen_key:
                    self.emit_overlay(
                        OverlayEvent(
                            "open_apikey_dialog",
                            {"reason": friendly_msg, "pending_task": raw_goal or ""},
                        )
                    )
            finally:
                if self.guard.state in (AgentState.ACTING, AgentState.GUIDING) and not self._collab_session_active:
                    self.guard.set_state(AgentState.WATCHING, "就绪")
                _finalize_rsi_episode(succeeded=False)
                if self.dispatcher.actor.collab_mode != saved_actor_mode:
                    self.dispatcher.actor.collab_mode = saved_actor_mode

    async def _stream_sse_step(
        self,
        client: httpx.AsyncClient,
        base_url: str,
        headers: dict[str, str],
        messages: list[dict[str, Any]],
        epoch: int,
        step_num: int = 1,
        teach_coach: bool = False,
    ) -> tuple[list[dict[str, Any]], str, bool]:
        """Streams SSE tokens while dispatching ACT: directives strictly in FIFO order via an async queue."""
        payload: dict[str, Any] = {"model": self.config.openai_model, "messages": messages, "temperature": 0.1, "stream": True}
        if "deepseek" in self.config.openai_model.lower():
            payload["thinking"] = {"type": "disabled"}

        for attempt in range(2):
            parser = ActionStreamParser()
            pending_acts: list[dict[str, Any]] = []
            act_ready = asyncio.Event()
            stream_eof = False
            residual_brake_triggered = False
            action_logs: list[dict[str, Any]] = []
            full_text: list[str] = []
            said_any = False
            saw_done = False
            use_speculative_gate = bool(self.config.speculative_actions and not teach_coach)

            async def _safe_quick_thumb() -> Optional[np.ndarray]:
                if not use_speculative_gate:
                    return None
                q_fn = getattr(self.streamer, "quick_thumb", None)
                if not callable(q_fn):
                    return None
                try:
                    th = await asyncio.to_thread(q_fn)
                    return th if isinstance(th, np.ndarray) else None
                except Exception:
                    return None

            async def fifo_executor() -> None:
                nonlocal residual_brake_triggered, saw_done
                cursor = 0
                prev_select_all = False
                while True:
                    while cursor >= len(pending_acts):
                        if stream_eof or residual_brake_triggered:
                            return
                        act_ready.clear()
                        if cursor < len(pending_acts) or stream_eof or residual_brake_triggered:
                            break
                        await act_ready.wait()
                    if residual_brake_triggered or cursor >= len(pending_acts):
                        return
                    item = pending_acts[cursor]
                    cursor += 1
                    if self.guard.should_abort(epoch)[0]:
                        continue
                    if cursor > 1:
                        await asyncio.sleep(0.14)
                    t_name = item["tool"]
                    t_args = dict(item["args"])
                    # Strip optional predictive `expect` hint before passing raw args to underlying OS/CDP actor
                    expect_hint = t_args.pop("expect", None)
                    if t_name == "type_text" and prev_select_all:
                        t_args["clear_first"] = True
                    ks = [str(k).lower().strip() for k in (t_args.get("keys") or [])]
                    prev_select_all = t_name == "hotkey" and (ks in (["ctrl", "a"], ["cmd", "a"], ["backspace"], ["delete"]))

                    pre_thumb = await _safe_quick_thumb()
                    res = await self.dispatcher.dispatch(t_name, t_args, epoch)

                    # Peek ahead for speculative chained actions (give SSE 25ms if still streaming)
                    if use_speculative_gate and cursor >= len(pending_acts) and not stream_eof:
                        await asyncio.sleep(0.025)
                    next_item = pending_acts[cursor] if cursor < len(pending_acts) else None

                    if use_speculative_gate and next_item is not None and isinstance(res, dict):
                        post_thumb = await _safe_quick_thumb()
                        eval_args = {**t_args, **({"expect": expect_hint} if expect_hint else {})}
                        verdict = SpeculativeResidualExecutor.evaluate_residual(
                            tool_name=t_name,
                            args=eval_args,
                            next_item=next_item,
                            pre_thumb=pre_thumb,
                            post_thumb=post_thumb,
                            exec_result=res,
                        )
                        if not verdict.allow_continue_chain:
                            residual_brake_triggered = True
                            saw_done = False  # Never mark episode DONE when speculative tail was aborted!
                            dropped = [str(x.get("tool")) for x in pending_acts[cursor:]]
                            res["residual_brake"] = verdict.anomaly_kind
                            res["residual_reason"] = verdict.reason
                            res["speculative_dropped"] = dropped
                            self.emit_overlay(
                                OverlayEvent("toast", {"text": f"⚡ 画面残差变化，已刹车重判 (跳过 {len(dropped)} 步预测动作)"})
                            )

                    entry = {"tool": t_name, "args": t_args, "target": t_args.get("target") or t_args.get("url") or t_args.get("app", ""), "result": res}
                    action_logs.append({"tool": entry["tool"], "args": entry["args"], "target": entry["target"], "result": res})
                    self.last_trace.append({"kind": "act", "ts": time.monotonic(), **entry})
                    if residual_brake_triggered or t_name == "checkpoint_user" or (isinstance(res, dict) and res.get("status") == "yielded_to_human"):
                        residual_brake_triggered = True
                        return

            worker = asyncio.create_task(fifo_executor())

            def handle_parsed(kind: str, ev: dict[str, Any]) -> None:
                nonlocal said_any, saw_done
                if residual_brake_triggered:
                    return
                if kind == "say":
                    said_any = True
                    self.last_trace.append({"kind": "say", "ts": time.monotonic(), "text": ev["text"]})
                    print(f"[AI] {ev['text']}")
                    self.emit_overlay(OverlayEvent("toast", {"text": ev["text"][:64]}))
                    if self.mesh_hub is not None:
                        self.mesh_hub.record_feed("say", "🤖 Dive", ev["text"])
                    if teach_coach:
                        self.emit_overlay(OverlayEvent("coach", {
                            "title": f"🎓 新人实时教学指引 · Step {step_num}",
                            "text": ev["text"],
                            "duration": 22.0,
                        }))
                    asyncio.create_task(_speak_text_async(ev["text"], self.config.voice_enabled, epoch, self.guard, self.emit_overlay))
                elif kind == "done":
                    saw_done = True
                    self.last_trace.append({"kind": "done", "ts": time.monotonic(), "text": ev["text"]})
                    if self.mesh_hub is not None and ev["text"]:
                        self.mesh_hub.record_feed("done", "✓ 完成", ev["text"])
                    if ev["text"] and not said_any:
                        said_any = True
                        print(f"[DONE] {ev['text']}")
                        self.emit_overlay(OverlayEvent("toast", {"text": f"✓ {ev['text'][:60]}"}))
                        asyncio.create_task(_speak_text_async(ev["text"], self.config.voice_enabled, epoch, self.guard, self.emit_overlay))
                    elif ev["text"]:
                        print(f"[DONE] {ev['text']}")
                        self.emit_overlay(OverlayEvent("toast", {"text": f"✓ {ev['text'][:60]}"}))
                elif kind == "act":
                    print(f"[StreamAction] {ev['tool']}({ev['args']})")
                    pending_acts.append(ev)
                    act_ready.set()

            try:
                async with client.stream("POST", f"{base_url}/chat/completions", headers=headers, json=payload) as resp:
                    if getattr(resp, "status_code", 200) in (400, 404, 422) and attempt == 0 and not self._text_only_fallback:
                        err_body = (await resp.aread()).decode("utf-8", "ignore").lower()
                        # Seamless fallback if user's DeepSeek key only has text-only `deepseek-chat` (rejecting image_url or model name)!
                        if any(k in err_body for k in ("model", "image", "multimodal", "vision", "thinking", "content")):
                            if "deepseek" in base_url.lower() and ("model" in err_body or self.config.openai_model == "deepseek-flash"):
                                self.config.openai_model = "deepseek-chat"
                                payload["model"] = "deepseek-chat"
                            payload.pop("thinking", None)
                            self._text_only_fallback = True
                            if hasattr(self.dispatcher, "coord_harness"):
                                self.dispatcher.coord_harness.profile = "norm_1000"
                            if hasattr(self.dispatcher, "grounder"):
                                self.dispatcher.grounder.mode = "none"
                            struct_snap = await self._build_structural_screen_text_fallback()
                            for m in payload["messages"]:
                                if isinstance(m.get("content"), list):
                                    txt_only = [c for c in m["content"] if c.get("type") != "image_url"]
                                    if m is payload["messages"][-1]:
                                        txt_only.append({"type": "text", "text": struct_snap})
                                    m["content"] = txt_only
                            continue
                    resp.raise_for_status()
                    async for line in resp.aiter_lines():
                        if self.guard.should_abort(epoch)[0] or residual_brake_triggered:
                            break
                        if not line.startswith("data:"):
                            continue
                        data_s = line[5:].strip()
                        if data_s == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data_s)
                            delta = chunk["choices"][0].get("delta", {}).get("content") or ""
                        except Exception:
                            continue
                        if not delta:
                            continue
                        full_text.append(delta)
                        for kind, ev in parser.feed(delta):
                            handle_parsed(kind, ev)

                if not residual_brake_triggered:
                    for kind, ev in parser.flush():
                        handle_parsed(kind, ev)
                break
            except (httpx.TransportError, httpx.TimeoutException):
                if attempt == 0 and not action_logs and not self.guard.should_abort(epoch)[0]:
                    await asyncio.sleep(0.6)
                    continue
                raise
            finally:
                stream_eof = True
                act_ready.set()
                try:
                    await worker
                except Exception:
                    pass

        joined = "".join(full_text)
        if not said_any and not action_logs and joined.strip():
            plain = joined.strip()
            print(f"[AI] {plain}")
            self.emit_overlay(OverlayEvent("toast", {"text": plain[:64]}))
            asyncio.create_task(_speak_text_async(plain[:240], self.config.voice_enabled, epoch, self.guard, self.emit_overlay))

        return action_logs, joined, saw_done


class DemoBrain:
    """Safe dry-run visual showcase & interactive REPL (Act / Teach / Work-with-me / Listen)."""

    def __init__(self, config: Config, streamer: ScreenStreamer, dispatcher: ToolDispatcher, guard: SafetyGuard, emit_overlay: Callable[[OverlayEvent], None], auto_exit_sec: Optional[float] = None, ui_queue: Optional[queue.Queue[str]] = None, mesh_hub: Optional[Any] = None) -> None:
        self.config, self.streamer, self.dispatcher, self.guard, self.emit_overlay, self.auto_exit_sec, self.ui_queue = config, streamer, dispatcher, guard, emit_overlay, auto_exit_sec, ui_queue
        self.mesh_hub = mesh_hub

    async def run(self, stop_event: asyncio.Event) -> None:
        if self.mesh_hub is not None:
            await self.mesh_hub.start()
        try:
            await self._run_body(stop_event)
        finally:
            if self.mesh_hub is not None:
                await self.mesh_hub.stop()

    async def _run_body(self, stop_event: asyncio.Event) -> None:
        self.guard.set_state(AgentState.WATCHING, "Demo Showcase (Safe Dry-Run)")
        frame = await asyncio.to_thread(self.streamer.capture_stream_frame, True)
        if frame:
            print(f"[Demo] Captured live screen {frame.width}x{frame.height} ({len(frame.jpeg_bytes) // 1024} KB JPEG)")

        steps: list[tuple[float, str, dict[str, Any]]] = [
            (0.6, "highlight_box", {"x1": 220, "y1": 200, "x2": 780, "y2": 760, "label": "Teach Me: Highlight target region"}),
            (1.6, "point_at", {"x": 500, "y": 480, "label": "Teach Me: Bouncing guidance arrow"}),
            (1.6, "click", {"x": 500, "y": 480, "target": "Act For Me: Dry-run ripple"}),
            (1.5, "checkpoint_user", {"x": 880, "y": 120, "label": "Work With Me: Confirm settings"}),
            (1.5, "clear_annotations", {}),
        ]
        for delay, tool_name, tool_args in steps:
            if stop_event.is_set() or self.guard.state == AgentState.STOPPED:
                break
            await asyncio.sleep(delay)
            print(f"[Demo] -> {tool_name}({tool_args})")
            await self.dispatcher.dispatch(tool_name, tool_args)

        if self.auto_exit_sec is not None:
            await asyncio.sleep(max(0.2, self.auto_exit_sec))
            stop_event.set()
            return

        print("[Demo] REPL ready: /point x y lbl | /box x1 y1 x2 y2 lbl | /click x y | /mode teach|act|collab | /quit")
        text_q: asyncio.Queue[str] = asyncio.Queue()
        reader = asyncio.create_task(_stdin_line_reader(text_q, stop_event))
        ui_reader = asyncio.create_task(_ui_queue_reader(text_q, self.ui_queue, stop_event))
        try:
            while not stop_event.is_set() and self.guard.state != AgentState.STOPPED:
                try:
                    cmd = await asyncio.wait_for(text_q.get(), timeout=0.5)
                except asyncio.TimeoutError:
                    continue
                if _handle_runtime_command(cmd, self.dispatcher.actor, self.guard, self.emit_overlay):
                    continue
                if not await self._handle_repl_cmd(cmd):
                    stop_event.set()
                    break
        finally:
            reader.cancel()
            ui_reader.cancel()

    async def _handle_repl_cmd(self, cmd: str) -> bool:
        parts = cmd.strip().split()
        if not parts:
            return True
        op = parts[0].lower()
        if op in ("/quit", "/exit", "quit", "exit"):
            return False
        if op == "/point" and len(parts) >= 3:
            await self.dispatcher.dispatch("point_at", {"x": float(parts[1]), "y": float(parts[2]), "label": " ".join(parts[3:]) or "Click here"})
        elif op == "/box" and len(parts) >= 5:
            await self.dispatcher.dispatch("highlight_box", {"x1": float(parts[1]), "y1": float(parts[2]), "x2": float(parts[3]), "y2": float(parts[4]), "label": " ".join(parts[5:]) or "Focus region"})
        elif op == "/click" and len(parts) >= 3:
            await self.dispatcher.dispatch("click", {"x": float(parts[1]), "y": float(parts[2]), "target": "REPL click"})
        elif op == "/clear":
            await self.dispatcher.dispatch("clear_annotations", {})
        else:
            self.emit_overlay(OverlayEvent("toast", {"text": cmd}))
        return True
