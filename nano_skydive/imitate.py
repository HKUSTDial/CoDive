"""Trajectory Imitation ("Watch Me & Take Over"), Proactive Pattern Detection, and Interactive Learner Watcher."""

from __future__ import annotations

import collections
import io
import math
import re
import threading
import time
from dataclasses import asdict, dataclass
from typing import Any, Callable, Optional

import numpy as np
from PIL import Image, ImageDraw
from pynput import keyboard, mouse

from .frontier import StructuralGrounder
from .protocol import AgentState
from .screen import CoordinateMapper, ScreenStreamer


def normalize_control_signature(role: str, desc: str) -> str:
    """Normalize row/index digits in a UI control label so repeated actions across cards/rows share one signature."""
    r = re.sub(r"\s+", " ", (role or "").strip().lower())
    d = (desc or "").strip().lower()
    if "|" in d:
        # Keep the primary human-facing segment before noisy DOM id suffixes when multiple parts exist
        parts = [p.strip() for p in d.split("|") if p.strip()]
        if parts:
            d = parts[0]
    d = re.sub(r"\d+", "#", d)
    d = re.sub(r"\s+", " ", d).strip()[:48]
    if not d and not r:
        return ""
    return f"{r}:{d}" if (r and d) else (d or r)


@dataclass
class DemoStep:
    index: int
    action: str  # click | double_click | right_click | drag | scroll | type_text | hotkey
    x: float = 0.0
    y: float = 0.0
    x2: float = 0.0
    y2: float = 0.0
    dy: int = 0
    text: str = ""
    keys: tuple[str, ...] = ()
    dt_sec: float = 0.0
    target_role: str = ""
    target_desc: str = ""

    def _semantic_badge(self) -> str:
        role = self.target_role.strip()
        desc = self.target_desc.strip()
        if role and desc:
            return f" [{role}: {desc[:56]}]"
        if desc:
            return f" [{desc[:56]}]"
        if role:
            return f" [{role}]"
        return ""

    def to_summary(self) -> str:
        badge = self._semantic_badge()
        if self.action in ("click", "double_click", "right_click"):
            return f"#{self.index} {self.action}{badge} at ({self.x:.0f}, {self.y:.0f})"
        if self.action == "drag":
            return f"#{self.index} drag{badge} ({self.x:.0f}, {self.y:.0f}) -> ({self.x2:.0f}, {self.y2:.0f})"
        if self.action == "scroll":
            return f"#{self.index} scroll dy={self.dy} at ({self.x:.0f}, {self.y:.0f})"
        if self.action == "type_text":
            return f"#{self.index} type_text {self.text!r}"
        if self.action == "hotkey":
            return f"#{self.index} hotkey {'+'.join(self.keys)}"
        return f"#{self.index} {self.action}"


class ProactivePatternDetector:
    """Detects repetitive cyclic GUI workflows from passive observation and triggers proactive AI takeover offers."""

    def __init__(self, on_pattern_detected: Optional[Callable[[str, list[DemoStep]], None]] = None) -> None:
        self.on_pattern_detected = on_pattern_detected
        self._history: collections.deque[DemoStep] = collections.deque(maxlen=24)
        self._last_alert_ts: float = 0.0

    def clear(self) -> None:
        self._history.clear()

    @staticmethod
    def _signature(step: DemoStep) -> str:
        """Structural action token invariant to 2D grid progression, window shifts, and vertical row scrolling."""
        if step.action in ("click", "double_click", "right_click"):
            if step.target_desc or step.target_role:
                sem = normalize_control_signature(step.target_role, step.target_desc)
                if sem:
                    return f"{step.action}:sem:{sem}"
            # Fallback when no semantic control tree is available: quantize X column to 80-unit bands
            qx = int(round(step.x / 80.0))
            return f"{step.action}:col{qx}"
        if step.action == "drag":
            dx = int(round((step.x2 - step.x) / 100.0))
            dy = int(round((step.y2 - step.y) / 100.0))
            return f"drag:{dx},{dy}"
        if step.action == "scroll":
            return "scroll:down" if step.dy < 0 else "scroll:up"
        if step.action == "hotkey":
            return "hotkey:" + "+".join(step.keys)
        if step.action == "type_text":
            return "type_text"
        return step.action

    def feed(self, step: DemoStep) -> Optional[str]:
        self._history.append(step)
        steps = list(self._history)
        sigs = [self._signature(s) for s in steps]
        now = time.monotonic()
        if (now - self._last_alert_ts) < 12.0:
            return None

        # Detect cyclic sequence of length L in [2..5] repeated twice at tail: sigs[-2L:-L] == sigs[-L:]
        for cycle_len in range(2, 6):
            if len(sigs) >= 2 * cycle_len:
                first_half = sigs[-2 * cycle_len : -cycle_len]
                second_half = sigs[-cycle_len:]
                if first_half == second_half and len(set(second_half)) >= 2:
                    self._last_alert_ts = now
                    sample_steps = steps[-2 * cycle_len :]
                    desc = f"检测到重复 {cycle_len} 步操作循环 ({' → '.join(s.action for s in steps[-cycle_len:])})"
                    if self.on_pattern_detected:
                        self.on_pattern_detected(desc, sample_steps)
                    return desc
        return None


class TrajectoryRecorder:
    """Records human demonstration trajectories ('先点这里，后点那里...') and renders numbered visual maps."""

    def __init__(
        self,
        streamer: ScreenStreamer,
        mapper: CoordinateMapper,
        ignore_rect_fn: Optional[Callable[[], Optional[tuple[int, int, int, int]]]] = None,
        on_proactive_offer: Optional[Callable[[str, list[DemoStep]], None]] = None,
        controls_provider: Optional[Callable[[], list[Any]]] = None,
    ) -> None:
        self.streamer = streamer
        self.mapper = mapper
        self.ignore_rect_fn = ignore_rect_fn
        self.controls_provider = controls_provider
        self.recording = False
        self.passive_watch = False
        self._lock = threading.Lock()
        self._steps: list[DemoStep] = []
        self._start_pil: Optional[Image.Image] = None
        self._last_ts: float = 0.0
        self._press_xy: Optional[tuple[int, int, float, Any, str, str]] = None
        self._cached_controls: list[Any] = []
        self._cached_controls_ts: float = 0.0
        self._text_buf: list[str] = []
        self._held_mods: set[str] = set()
        self._mouse_listener: Optional[mouse.Listener] = None
        self._key_listener: Optional[keyboard.Listener] = None
        self.detector = ProactivePatternDetector(on_pattern_detected=self._handle_proactive)
        self._on_proactive_offer = on_proactive_offer
        self._proactive_seed_steps: list[DemoStep] = []

    def _handle_proactive(self, summary: str, steps: list[DemoStep]) -> None:
        with self._lock:
            self._proactive_seed_steps = list(steps)
        if self._on_proactive_offer:
            self._on_proactive_offer(summary, steps)

    def start_recording(self) -> None:
        with self._lock:
            self._steps.clear()
            self._text_buf.clear()
            self._last_ts = time.monotonic()
            self.recording = True
        try:
            pil_img, _ = self.streamer._grab_pil()
            with self._lock:
                self._start_pil = pil_img
        except Exception:
            pass
        self._ensure_listeners()

    def start_passive_watch(self) -> None:
        self.passive_watch = True
        self._ensure_listeners()

    def stop_recording(self) -> list[DemoStep]:
        with self._lock:
            self._flush_text_locked(press_enter=False)
            self.recording = False
            return list(self._steps)

    def close(self) -> None:
        self.recording = False
        self.passive_watch = False
        for lst in (self._mouse_listener, self._key_listener):
            if lst is not None:
                try:
                    lst.stop()
                except Exception:
                    pass
        self._mouse_listener = self._key_listener = None

    def inject_synthetic_steps(self, steps: list[DemoStep], base_image: Optional[Image.Image] = None) -> None:
        """Allow deterministic tests or proactive detector seeds to populate trajectory buffer."""
        with self._lock:
            self._steps = list(steps)
            if base_image is not None:
                self._start_pil = base_image

    def get_steps(self) -> list[DemoStep]:
        with self._lock:
            if self._steps:
                return list(self._steps)
            return list(self._proactive_seed_steps)

    def _ensure_listeners(self) -> None:
        if self._mouse_listener is not None:
            return
        try:
            self._mouse_listener = mouse.Listener(on_click=self._on_click, on_scroll=self._on_scroll)
            self._key_listener = keyboard.Listener(on_press=self._on_key_press, on_release=self._on_key_release)
            self._mouse_listener.daemon = True
            self._key_listener.daemon = True
            self._mouse_listener.start()
            self._key_listener.start()
        except Exception:
            self._mouse_listener = self._key_listener = None

    def _is_ignored(self, sx: int, sy: int) -> bool:
        if self.ignore_rect_fn is None:
            return False
        rect = self.ignore_rect_fn()
        if rect is None:
            return False
        l, t, r, b = rect
        return l <= sx <= r and t <= sy <= b

    def _flush_text_locked(self, press_enter: bool = False) -> None:
        if not self._text_buf:
            return
        txt = "".join(self._text_buf)
        self._text_buf.clear()
        if press_enter:
            txt += "\n"
        now = time.monotonic()
        step = DemoStep(
            index=len(self._steps) + 1,
            action="type_text",
            text=txt,
            dt_sec=round(max(0.0, now - self._last_ts), 2),
        )
        self._last_ts = now
        if self.recording:
            self._steps.append(step)
        if self.passive_watch:
            self.detector.feed(step)

    def _record_step_locked(self, step: DemoStep) -> None:
        if self.recording:
            step.index = len(self._steps) + 1
            self._steps.append(step)
        if self.passive_watch:
            self.detector.feed(step)

    def _resolve_pre_action_control(self, nx: float, ny: float) -> tuple[str, str]:
        """Hit-test the live UI control under `(nx, ny)` on mouse-down BEFORE the click mutates or closes the UI."""
        if self.controls_provider is None:
            return "", ""
        now = time.monotonic()
        try:
            if (now - self._cached_controls_ts) > 0.25 or not self._cached_controls:
                raw = self.controls_provider()
                self._cached_controls = list(raw) if isinstance(raw, list) else []
                self._cached_controls_ts = now
            node = StructuralGrounder.hit_test_control(nx, ny, self._cached_controls)
            if node is not None:
                return str(node.role or node.tag or "").strip(), str(node.label or "").strip()
        except Exception:
            pass
        return "", ""

    def _on_click(self, x: float, y: float, button: Any, pressed: bool) -> None:
        if not (self.recording or self.passive_watch):
            return
        sx, sy = int(round(x)), int(round(y))
        if self._is_ignored(sx, sy):
            return
        now = time.monotonic()
        if pressed:
            nx_pre, ny_pre = self.mapper.to_norm(sx, sy)
            pre_role, pre_desc = self._resolve_pre_action_control(nx_pre, ny_pre)
            self._press_xy = (sx, sy, now, button, pre_role, pre_desc)
            return
        if self._press_xy is None:
            return
        px, py, p_ts, p_btn, pre_role, pre_desc = self._press_xy
        self._press_xy = None
        self._cached_controls_ts = 0.0  # Invalidate cached control tree after click mutates UI
        nx1, ny1 = self.mapper.to_norm(px, py)
        nx2, ny2 = self.mapper.to_norm(sx, sy)
        dist = math.hypot(sx - px, sy - py)

        with self._lock:
            self._flush_text_locked(press_enter=False)
            dt = round(max(0.0, now - self._last_ts), 2)
            self._last_ts = now
            if dist >= 32 and p_btn == mouse.Button.left:
                self._record_step_locked(
                    DemoStep(
                        index=1,
                        action="drag",
                        x=nx1,
                        y=ny1,
                        x2=nx2,
                        y2=ny2,
                        dt_sec=dt,
                        target_role=pre_role,
                        target_desc=pre_desc,
                    )
                )
                return

            act = "right_click" if p_btn == mouse.Button.right else "click"
            # Coalesce rapid double-click (<420ms & <18px)
            if (
                act == "click"
                and self.recording
                and self._steps
                and self._steps[-1].action == "click"
                and dt <= 0.42
                and math.hypot(nx2 - self._steps[-1].x, ny2 - self._steps[-1].y) <= 12.0
            ):
                self._steps[-1].action = "double_click"
                return

            self._record_step_locked(
                DemoStep(
                    index=1,
                    action=act,
                    x=nx2,
                    y=ny2,
                    dt_sec=dt,
                    target_role=pre_role,
                    target_desc=pre_desc,
                )
            )

    def _on_scroll(self, x: float, y: float, _dx: int, dy: int) -> None:
        if not (self.recording or self.passive_watch) or dy == 0:
            return
        sx, sy = int(round(x)), int(round(y))
        if self._is_ignored(sx, sy):
            return
        nx, ny = self.mapper.to_norm(sx, sy)
        now = time.monotonic()
        with self._lock:
            self._flush_text_locked(press_enter=False)
            dt = round(max(0.0, now - self._last_ts), 2)
            self._last_ts = now
            if self.recording and self._steps and self._steps[-1].action == "scroll" and dt <= 0.38:
                self._steps[-1].dy += int(dy)
                return
            self._record_step_locked(DemoStep(index=1, action="scroll", x=nx, y=ny, dy=int(dy), dt_sec=dt))

    def _on_key_press(self, key: Any) -> None:
        if not (self.recording or self.passive_watch):
            return
        mod_map = {
            keyboard.Key.ctrl: "ctrl", keyboard.Key.ctrl_l: "ctrl", keyboard.Key.ctrl_r: "ctrl",
            keyboard.Key.alt: "alt", keyboard.Key.alt_l: "alt", keyboard.Key.alt_r: "alt",
            keyboard.Key.shift: "shift", keyboard.Key.shift_l: "shift", keyboard.Key.shift_r: "shift",
        }
        if key in mod_map:
            self._held_mods.add(mod_map[key])
            return

        with self._lock:
            if key == keyboard.Key.enter:
                self._flush_text_locked(press_enter=True)
                return
            if key == keyboard.Key.backspace and self._text_buf:
                self._text_buf.pop()
                return
            ch = getattr(key, "char", None)
            if ch and not ("ctrl" in self._held_mods or "alt" in self._held_mods):
                if ch.isprintable():
                    self._text_buf.append(ch)
                return
            if ch and ("ctrl" in self._held_mods or "alt" in self._held_mods):
                self._flush_text_locked()
                now = time.monotonic()
                ks = tuple(sorted(self._held_mods)) + (ch.lower(),)
                self._record_step_locked(DemoStep(index=1, action="hotkey", keys=ks, dt_sec=round(now - self._last_ts, 2)))
                self._last_ts = now

    def _on_key_release(self, key: Any) -> None:
        for k_obj, name in (
            (keyboard.Key.ctrl, "ctrl"), (keyboard.Key.ctrl_l, "ctrl"), (keyboard.Key.ctrl_r, "ctrl"),
            (keyboard.Key.alt, "alt"), (keyboard.Key.alt_l, "alt"), (keyboard.Key.alt_r, "alt"),
            (keyboard.Key.shift, "shift"), (keyboard.Key.shift_l, "shift"), (keyboard.Key.shift_r, "shift"),
        ):
            if key == k_obj:
                self._held_mods.discard(name)

    def render_annotated_trajectory_jpeg(self, steps: Optional[list[DemoStep]] = None, max_dim: int = 1600) -> Optional[bytes]:
        """Draw numbered magenta/gold trajectory nodes [1]->[2]->[3] onto the demonstration keyframe."""
        use_steps = steps if steps is not None else self.get_steps()
        if not use_steps:
            return None
        with self._lock:
            base = self._start_pil.copy() if self._start_pil is not None else None
        if base is None:
            try:
                base, _ = self.streamer._grab_pil()
            except Exception:
                return None

        w, h = base.size
        scale = min(1.0, max_dim / float(max(w, h)))
        if scale < 1.0:
            w, h = max(1, round(w * scale)), max(1, round(h * scale))
            base = base.resize((w, h), Image.Resampling.BILINEAR)

        canvas = base.convert("RGBA")
        layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(layer)

        xy_nodes: list[tuple[int, int, DemoStep]] = []
        for st in use_steps:
            if st.action in ("click", "double_click", "right_click", "drag", "scroll"):
                px = round((st.x / 1000.0) * (w - 1))
                py = round((st.y / 1000.0) * (h - 1))
                xy_nodes.append((px, py, st))
                if st.action == "drag":
                    px2 = round((st.x2 / 1000.0) * (w - 1))
                    py2 = round((st.y2 / 1000.0) * (h - 1))
                    draw.line([(px, py), (px2, py2)], fill=(250, 204, 21, 220), width=4)

        for i in range(len(xy_nodes) - 1):
            ax, ay, _ = xy_nodes[i]
            bx, by, _ = xy_nodes[i + 1]
            draw.line([(ax, ay), (bx, by)], fill=(236, 72, 153, 175), width=3)

        for px, py, st in xy_nodes:
            r = 16
            draw.ellipse((px - r, py - r, px + r, py + r), fill=(219, 39, 119, 235), outline=(255, 255, 255, 255), width=3)
            num_s = str(st.index)
            tx = px - (4 * len(num_s))
            draw.text((tx, py - 6), num_s, fill=(255, 255, 255, 255))

        merged = Image.alpha_composite(canvas, layer).convert("RGB")
        buf = io.BytesIO()
        merged.save(buf, format="JPEG", quality=84)
        return buf.getvalue()


def build_imitation_prompt(steps: list[DemoStep], user_hint: str = "") -> str:
    """Build the VLM prompt instructing Nano-Skydive to infer & generalize a demonstrated trajectory."""
    trace_lines = "\n".join(f"  - {s.to_summary()}" for s in steps)
    hint_line = f"User's additional hint: {user_hint}\n" if user_hint.strip() else "The user gave no verbal description — infer their intent directly from the trajectory!\n"
    return (
        "TRAJECTORY IMITATION & PROACTIVE AUTOMATION TASK:\n"
        "The first attached image shows the user's demonstrated操作轨迹 with numbered magenta markers [1] -> [2] -> [3]...\n"
        "The second attached image shows the CURRENT live desktop state right after the user's demonstration.\n"
        f"{hint_line}"
        f"Recorded user trajectory steps ({len(steps)} steps):\n{trace_lines}\n\n"
        "YOUR JOB:\n"
        "1. First emit `SAY: 我看懂你的操作规律了：...` briefly explaining the exact pattern/intent you inferred from their clicks.\n"
        "2. Inspect the CURRENT screen to find all remaining unprocessed items / rows / elements or next logical steps in this sequence "
        "(do NOT redundantly re-click items already completed during the user's demo unless repeating a toggle/cycle is intended).\n"
        "3. Autonomously emit `ACT:` directives across steps to complete ALL remaining items following the user's demonstrated workflow.\n"
        "4. Emit `DONE: <summary>` once every remaining item in the sequence is visibly finished."
    )


class LearnerStepWatcher:
    """Watches for a human newcomer's physical click/keystroke + screen update during Interactive Teach Mode."""

    @staticmethod
    def wait_for_learner_action(
        streamer: ScreenStreamer,
        guard: Any,
        epoch: int,
        timeout_sec: float = 18.0,
        external_trigger: Optional[Callable[[], Optional[tuple[float, float]]]] = None,
    ) -> dict[str, Any]:
        """Block worker thread (interruptibly) until user clicks/types and UI changes, or timeout."""
        t0 = time.monotonic()
        try:
            base_thumb = streamer.quick_thumb()
        except Exception:
            base_thumb = None

        clicked_norm: list[tuple[float, float]] = []
        mapper = CoordinateMapper(streamer.monitor_rect)

        def _on_click(x: float, y: float, _btn: Any, pressed: bool) -> None:
            if not pressed:
                clicked_norm.append(mapper.to_norm(int(round(x)), int(round(y))))

        listener: Optional[mouse.Listener] = None
        if external_trigger is None:
            try:
                listener = mouse.Listener(on_click=_on_click)
                listener.daemon = True
                listener.start()
            except Exception:
                listener = None

        try:
            while (time.monotonic() - t0) < timeout_sec:
                if guard.state == AgentState.STOPPED or guard.current_epoch != epoch:
                    return {"event": "interrupted"}
                if external_trigger is not None:
                    ext_xy = external_trigger()
                    if ext_xy is not None:
                        time.sleep(0.15)
                        return {"event": "learner_acted", "click_xy": list(ext_xy)}

                if clicked_norm:
                    time.sleep(0.32)  # Allow menu/dialog opened by newcomer's click to render
                    diff = 0.0
                    if base_thumb is not None:
                        try:
                            cur = streamer.quick_thumb()
                            diff = round(float(np.mean(np.abs(cur - base_thumb))), 2)
                        except Exception:
                            pass
                    return {"event": "learner_acted", "click_xy": list(clicked_norm[-1]), "pixel_diff": diff}

                if base_thumb is not None and (time.monotonic() - t0) >= 0.45:
                    try:
                        cur = streamer.quick_thumb()
                        diff = float(np.mean(np.abs(cur - base_thumb)))
                        if diff >= 1.2:
                            time.sleep(0.25)
                            return {"event": "screen_changed", "pixel_diff": round(diff, 2)}
                    except Exception:
                        pass
                time.sleep(0.08)
            return {"event": "timeout"}
        finally:
            if listener is not None:
                try:
                    listener.stop()
                except Exception:
                    pass
