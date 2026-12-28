"""Interruptible desktop actor with independent pause latch, epoch cancellation, CJK sync, and verification."""

from __future__ import annotations

import ctypes
import math
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from typing import Any, Callable, Optional

import numpy as np
from pynput import keyboard, mouse

from .protocol import AgentState, CollabMode, OverlayEvent
from .screen import CoordinateMapper

DANGEROUS_HOTKEYS = {("alt", "f4"), ("ctrl", "alt", "delete"), ("ctrl", "shift", "delete"), ("cmd", "q"), ("cmd", "option", "esc")}

KEY_ALIASES: dict[str, keyboard.Key] = {
    "ctrl": keyboard.Key.ctrl, "control": keyboard.Key.ctrl, "alt": keyboard.Key.alt, "option": keyboard.Key.alt,
    "shift": keyboard.Key.shift, "win": keyboard.Key.cmd, "cmd": keyboard.Key.cmd, "command": keyboard.Key.cmd,
    "super": keyboard.Key.cmd, "enter": keyboard.Key.enter, "return": keyboard.Key.enter, "esc": keyboard.Key.esc,
    "escape": keyboard.Key.esc, "tab": keyboard.Key.tab, "space": keyboard.Key.space, "backspace": keyboard.Key.backspace,
    "delete": keyboard.Key.delete, "del": keyboard.Key.delete, "up": keyboard.Key.up, "down": keyboard.Key.down,
    "left": keyboard.Key.left, "right": keyboard.Key.right, "home": keyboard.Key.home, "end": keyboard.Key.end,
    "arrowup": keyboard.Key.up, "arrowdown": keyboard.Key.down, "arrowleft": keyboard.Key.left, "arrowright": keyboard.Key.right,
    "arrow_up": keyboard.Key.up, "arrow_down": keyboard.Key.down, "arrow_left": keyboard.Key.left, "arrow_right": keyboard.Key.right,
    "pageup": keyboard.Key.page_up, "pagedown": keyboard.Key.page_down,
}
for _i in range(1, 13):
    _k = getattr(keyboard.Key, f"f{_i}", None)
    if _k is not None:
        KEY_ALIASES[f"f{_i}"] = _k


def _win32_send_unicode_char(ch: str) -> bool:
    """Send a single Unicode character (including CJK & UTF-16 surrogate Emoji) bypassing Windows IME."""
    if sys.platform != "win32" or not ch:
        return False
    try:
        class MOUSEINPUT(ctypes.Structure):
            _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long), ("mouseData", ctypes.c_ulong),
                        ("dwFlags", ctypes.c_ulong), ("time", ctypes.c_ulong), ("dwExtraInfo", ctypes.c_size_t)]

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort), ("dwFlags", ctypes.c_ulong),
                        ("time", ctypes.c_ulong), ("dwExtraInfo", ctypes.c_size_t)]

        class INPUT_UNION(ctypes.Union):
            _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]

        class INPUT(ctypes.Structure):
            _fields_ = [("type", ctypes.c_ulong), ("u", INPUT_UNION)]

        utf16 = ch.encode("utf-16-le")
        for i in range(0, len(utf16), 2):
            code = int.from_bytes(utf16[i : i + 2], "little")
            pair = (INPUT * 2)()
            pair[0].type = pair[1].type = 1
            pair[0].u.ki = KEYBDINPUT(0, code, 0x0004, 0, 0)
            pair[1].u.ki = KEYBDINPUT(0, code, 0x0004 | 0x0002, 0, 0)
            if ctypes.windll.user32.SendInput(2, ctypes.byref(pair), ctypes.sizeof(INPUT)) != 2:
                return False
        return True
    except Exception:
        return False


def _type_char_cross_platform(kb: keyboard.Controller, ch: str) -> None:
    """Type one character reliably across Windows (IME-proof), macOS, and Linux X11/Xvfb (keymap-synced)."""
    if ch == "\n":
        kb.tap(keyboard.Key.enter)
        time.sleep(0.025)
        return
    if ch == "\t":
        kb.tap(keyboard.Key.tab)
        time.sleep(0.02)
        return
    if sys.platform == "win32" and _win32_send_unicode_char(ch):
        return
    disp = getattr(kb, "_display", None)
    is_non_ascii = ord(ch) > 127
    if disp is not None and is_non_ascii:
        try:
            disp.sync()
        except Exception:
            pass
    kb.press(ch)
    if disp is not None and is_non_ascii:
        try:
            disp.sync()
        except Exception:
            pass
        time.sleep(0.012)
    kb.release(ch)
    if disp is not None and is_non_ascii:
        try:
            disp.sync()
        except Exception:
            pass
        time.sleep(0.022)


class SafetyGuard:
    """Manages independent human-pause latch, double-Esc kill switch, and epoch action cancellation."""

    def __init__(
        self,
        takeover_threshold_px: int = 140,
        human_yield_sec: float = 2.0,
        on_state_change: Optional[Callable[[AgentState, str], None]] = None,
        on_interrupt: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.takeover_threshold_px = takeover_threshold_px
        self.human_yield_sec = max(0.3, float(human_yield_sec))
        self.on_state_change = on_state_change
        self.on_interrupt = on_interrupt
        self._lock = threading.Lock()
        self._activity = AgentState.IDLE
        self._paused = False
        self._stopped = False
        self._epoch = 0
        self._task_epoch = 0
        self._expected_pos: Optional[tuple[int, int]] = None
        self._tug_hits: int = 0
        self._ai_grace_until: float = 0.0
        self._last_esc_ts: float = 0.0
        self.gentle_yield_on_move: bool = True
        self.on_collab_continue: Optional[Callable[[], None]] = None
        self.on_toggle_popup: Optional[Callable[[], None]] = None
        self.on_toggle_region: Optional[Callable[[], None]] = None
        self._last_raw_pos: Optional[tuple[float, float]] = None
        self._last_human_move_ts: float = 0.0
        self._last_human_click_ts: float = 0.0
        self._last_human_scroll_ts: float = 0.0
        self._last_yield_ts: float = 0.0
        self._recent_human_clicks: list[tuple[int, int]] = []
        self._mouse_listener: Optional[mouse.Listener] = None
        self._key_listener: Optional[keyboard.Listener] = None

    @property
    def state(self) -> AgentState:
        with self._lock:
            if self._stopped:
                return AgentState.STOPPED
            if self._paused:
                return AgentState.PAUSED
            return self._activity

    @property
    def current_epoch(self) -> int:
        with self._lock:
            return self._epoch

    @property
    def current_task_epoch(self) -> int:
        with self._lock:
            return self._task_epoch

    def interrupt(self, reason: str = "User interrupted") -> int:
        """Cancel all in-flight and queued actions from the previous instruction epoch."""
        with self._lock:
            self._epoch += 1
            self._task_epoch += 1
            ep = self._epoch
            if self._activity == AgentState.ACTING:
                self._activity = AgentState.WATCHING
            self._expected_pos = None
        if self.on_interrupt:
            self.on_interrupt(reason)
        return ep

    def pause(self, reason: str = "Paused by user") -> None:
        """Engage independent human-pause lock; model tools CANNOT unlock this."""
        emit = False
        with self._lock:
            if self._stopped:
                return
            self._epoch += 1
            self._task_epoch += 1
            if not self._paused:
                self._paused = True
                emit = True
            self._expected_pos = None
        if self.on_interrupt:
            self.on_interrupt(reason)
        if emit and self.on_state_change:
            self.on_state_change(AgentState.PAUSED, reason)

    def resume(self, reason: str = "Resumed by user") -> None:
        """Explicitly release human-pause lock (only triggered by human F9 / resume command)."""
        emit = False
        with self._lock:
            if self._stopped:
                return
            if self._paused:
                self._paused = False
                self._activity = AgentState.WATCHING
                emit = True
        if emit and self.on_state_change:
            self.on_state_change(AgentState.WATCHING, reason)

    def emergency_stop(self, reason: str = "Emergency Stop (Double-Esc)") -> None:
        emit = False
        with self._lock:
            self._epoch += 1
            self._task_epoch += 1
            if not self._stopped:
                self._stopped = True
                emit = True
            self._expected_pos = None
        if self.on_interrupt:
            self.on_interrupt(reason)
        if emit and self.on_state_change:
            self.on_state_change(AgentState.STOPPED, reason)

    def reset(self) -> None:
        with self._lock:
            self._stopped = False
            self._paused = False
            self._activity = AgentState.IDLE
            self._epoch += 1
            self._task_epoch += 1
            self._expected_pos = None
            self._last_human_move_ts = 0.0
            self._last_human_click_ts = 0.0
            self._last_human_scroll_ts = 0.0
            self._last_yield_ts = 0.0

    def set_state(self, new_state: AgentState, reason: str = "") -> None:
        """Update activity state without ever unlocking human PAUSED or STOPPED latches."""
        if new_state == AgentState.STOPPED:
            self.emergency_stop(reason or "Stopped")
            return
        if new_state == AgentState.PAUSED:
            self.pause(reason or "Paused")
            return
        emit_state: Optional[AgentState] = None
        with self._lock:
            if self._stopped or self._paused:
                # Preserve PAUSED / STOPPED latch! Guidance tools cannot clear human pause.
                return
            if self._activity != new_state:
                self._activity = new_state
                emit_state = new_state
            if new_state in (AgentState.WATCHING, AgentState.IDLE):
                self._expected_pos = None
        if emit_state is not None and self.on_state_change:
            self.on_state_change(emit_state, reason)

    def mark_ai_cursor(self, x: int, y: int, grace_sec: float = 0.25) -> None:
        with self._lock:
            self._expected_pos = (x, y)
            self._last_raw_pos = (float(x), float(y))
            self._tug_hits = 0
            self._ai_grace_until = max(self._ai_grace_until, time.monotonic() + grace_sec)

    def clear_ai_cursor(self) -> None:
        with self._lock:
            self._expected_pos = None
            self._tug_hits = 0

    def human_active_recently(self, window_sec: Optional[float] = None) -> bool:
        """Return True if the human physically moved, clicked, or scrolled the mouse within `window_sec`."""
        win = self.human_yield_sec if window_sec is None else float(window_sec)
        with self._lock:
            last_ts = max(
                self._last_human_move_ts,
                self._last_human_click_ts,
                self._last_human_scroll_ts,
                self._last_yield_ts,
            )
        return last_ts > 0.0 and (time.monotonic() - last_ts) < win

    def human_active_remaining(self, quiet_sec: Optional[float] = None) -> float:
        """Seconds remaining before the human's 2s mouse-control lease expires (0.0 when idle)."""
        win = self.human_yield_sec if quiet_sec is None else float(quiet_sec)
        with self._lock:
            last_ts = max(
                self._last_human_move_ts,
                self._last_human_click_ts,
                self._last_human_scroll_ts,
                self._last_yield_ts,
            )
        if last_ts <= 0.0:
            return 0.0
        return max(0.0, win - (time.monotonic() - last_ts))

    def record_remote_human_activity(self) -> None:
        """Extend the 2s human-yield lease when the user touches/scrolls via the Android Mobile Cockpit."""
        with self._lock:
            self._last_human_click_ts = time.monotonic()

    def drain_human_clicks(self) -> list[tuple[int, int]]:
        with self._lock:
            clicks = list(self._recent_human_clicks)
            self._recent_human_clicks.clear()
            return clicks

    def yield_to_human(self, reason: str = "检测到你操作鼠标 — 停手 2s 后自动继续") -> int:
        """Temporary courtesy yield: abort active AI cursor action immediately WITHOUT killing task or locking F9."""
        emit = False
        with self._lock:
            if self._stopped:
                return self._epoch
            self._epoch += 1
            ep = self._epoch
            self._last_yield_ts = time.monotonic()
            self._expected_pos = None
            self._tug_hits = 0
            if not self._paused and self._activity != AgentState.GUIDING:
                self._activity = AgentState.GUIDING
                emit = True
        if emit and self.on_state_change:
            self.on_state_change(AgentState.GUIDING, reason)
        return ep

    def can_act(self) -> tuple[bool, str]:
        st = self.state
        if st == AgentState.STOPPED:
            return False, "STOPPED by user double-Esc emergency kill switch."
        if st == AgentState.PAUSED:
            return False, "PAUSED due to human control lock. Press F9 to resume."
        return True, "ok"

    def should_abort(self, action_epoch: Optional[int] = None) -> tuple[bool, str]:
        with self._lock:
            if self._stopped:
                return True, "STOPPED by emergency kill switch."
            if self._paused:
                return True, "PAUSED due to human control lock."
            if action_epoch is not None and action_epoch != self._epoch:
                return True, "INTERRUPTED by newer user instruction."
        return False, ""

    def should_abort_task(self, task_epoch: Optional[int] = None) -> tuple[bool, str]:
        """Check whether the overarching task was stopped, F9-paused, or overridden by a new user instruction."""
        with self._lock:
            if self._stopped:
                return True, "STOPPED by emergency kill switch."
            if self._paused:
                return True, "PAUSED due to human control lock."
            if task_epoch is not None and task_epoch != self._task_epoch:
                return True, "INTERRUPTED by newer user instruction."
        return False, ""

    def start_listeners(self) -> None:
        if self._mouse_listener is not None:
            return
        try:
            self._mouse_listener = mouse.Listener(
                on_move=self._on_mouse_move,
                on_click=self._on_mouse_click,
                on_scroll=self._on_mouse_scroll,
            )
            self._key_listener = keyboard.Listener(on_press=self._on_key_press)
            self._mouse_listener.daemon = True
            self._key_listener.daemon = True
            self._mouse_listener.start()
            self._key_listener.start()
        except Exception:
            self._mouse_listener = None
            self._key_listener = None

    def stop_listeners(self) -> None:
        for listener in (self._mouse_listener, self._key_listener):
            if listener is not None:
                try:
                    listener.stop()
                except Exception:
                    pass
        self._mouse_listener = None
        self._key_listener = None

    def _on_mouse_move(self, x: float, y: float) -> None:
        now = time.monotonic()
        tugged = False
        gentle = False
        with self._lock:
            if now >= self._ai_grace_until:
                if self._last_raw_pos is not None and math.hypot(x - self._last_raw_pos[0], y - self._last_raw_pos[1]) >= 8.0:
                    self._last_human_move_ts = now
                self._last_raw_pos = (x, y)
            if self._stopped or self._paused or self._activity != AgentState.ACTING or now < self._ai_grace_until:
                return
            if self._expected_pos is not None:
                thresh = 60.0 if self.gentle_yield_on_move else float(self.takeover_threshold_px)
                needed = 1 if self.gentle_yield_on_move else 2
                if math.hypot(x - self._expected_pos[0], y - self._expected_pos[1]) > thresh:
                    self._tug_hits += 1
                    if self._tug_hits >= needed:
                        self._tug_hits = 0
                        tugged = True
                        gentle = self.gentle_yield_on_move
                else:
                    self._tug_hits = 0
        if tugged:
            if gentle:
                self.yield_to_human("检测到你移动鼠标 — 已立即让出鼠标控制权")
            else:
                self.pause("Human moved mouse — AI yielded control (F9 to resume)")

    def _on_mouse_click(self, x: float, y: float, _button: Any, pressed: bool) -> None:
        now = time.monotonic()
        if pressed:
            return
        with self._lock:
            if now < self._ai_grace_until:
                return
            self._last_human_click_ts = now
            self._recent_human_clicks.append((int(round(x)), int(round(y))))
            if len(self._recent_human_clicks) > 12:
                self._recent_human_clicks = self._recent_human_clicks[-12:]

    def _on_mouse_scroll(self, _x: float, _y: float, _dx: float, _dy: float) -> None:
        now = time.monotonic()
        with self._lock:
            if now < self._ai_grace_until:
                return
            self._last_human_scroll_ts = now

    def _on_key_press(self, key: Any) -> None:
        now = time.monotonic()
        if key == keyboard.Key.esc:
            if (now - self._last_esc_ts) <= 0.45:
                self.emergency_stop("Emergency Stop (Double-Esc)")
            self._last_esc_ts = now
        elif key == keyboard.Key.f9:
            if self.state == AgentState.PAUSED:
                self.resume("Resumed via F9")
            elif self.state != AgentState.STOPPED:
                self.pause("Paused via F9 (press F9 to resume)")
        elif key == getattr(keyboard.Key, "f8", None):
            if self.on_toggle_region is not None:
                self.on_toggle_region()
            elif self.on_collab_continue is not None:
                self.on_collab_continue()
        elif key == getattr(keyboard.Key, "f10", None) and self.on_toggle_popup is not None:
            self.on_toggle_popup()


class DesktopActor:
    """Executes normalized tool calls with mid-action cancellation, Teach/Collab modes, and verification."""

    def __init__(
        self,
        mapper: CoordinateMapper,
        guard: SafetyGuard,
        emit_overlay: Callable[[OverlayEvent], None],
        dry_run: bool = False,
        collab_mode: CollabMode = CollabMode.AUTO,
        confirm_sensitive: bool = True,
        confirm_callback: Optional[Callable[[str], bool]] = None,
        verify_execution: bool = False,
        thumb_fn: Optional[Callable[[], np.ndarray]] = None,
        phantom_cursor: bool = True,
    ) -> None:
        self.mapper = mapper
        self.guard = guard
        self.emit_overlay = emit_overlay
        self.dry_run = dry_run
        self._collab_mode = collab_mode
        self.phantom_cursor = phantom_cursor
        self.confirm_sensitive = confirm_sensitive
        self.confirm_callback = confirm_callback
        self.verify_execution = verify_execution
        self.thumb_fn = thumb_fn
        self._mouse = mouse.Controller()
        self._kb = keyboard.Controller()

    @property
    def collab_mode(self) -> CollabMode:
        return self._collab_mode

    @collab_mode.setter
    def collab_mode(self, mode: CollabMode) -> None:
        self._collab_mode = mode

    def query_interactive_controls(self) -> list[Any]:
        """Extract foreground Win32 interactive child controls when operating live on physical Windows desktop."""
        if self.dry_run:
            return []
        from .frontier import query_win32_foreground_controls

        nodes = query_win32_foreground_controls(self.mapper.monitor)
        if not self.dry_run and sys.platform == "win32":
            labeled = [n for n in nodes if n.label.strip()]
            if len(labeled) < 3:
                from .frontier import query_winrt_ocr_foreground_controls

                ocr_nodes = query_winrt_ocr_foreground_controls(self.mapper.monitor)
                if ocr_nodes:
                    nodes = list(nodes) + ocr_nodes
        return nodes

    def execute(self, name: str, args: dict[str, Any], epoch: Optional[int] = None) -> dict[str, Any]:
        act_epoch = self.guard.current_epoch if epoch is None else epoch

        # Pure visual guidance tools (still cannot unlock PAUSED or execute when STOPPED)
        if name in ("point_at", "highlight_box", "clear_annotations", "checkpoint_user"):
            if self.guard.state == AgentState.STOPPED:
                return {"status": "stopped", "reason": "Session stopped"}
            if act_epoch != self.guard.current_epoch:
                return {"status": "interrupted", "reason": "Stale instruction epoch"}
            return self._exec_guidance(name, args)

        aborted, reason = self.guard.should_abort(act_epoch)
        if aborted:
            return {"status": "blocked", "reason": reason}

        # Teach Me mode converts physical input into safe visual guidance pointers (zero OS takeover!)
        if self.collab_mode == CollabMode.TEACH and name in (
            "click", "mouse_move", "long_press", "type_text", "paste_text", "drag", "draw_path", "hotkey", "hold_key", "open_url", "launch_app", "window_control"
        ):
            if name in ("open_url", "launch_app", "hotkey", "hold_key", "window_control"):
                detail = args.get("url") or args.get("app") or args.get("title") or args.get("action") or "+".join(str(k) for k in args.get("keys", []))
                lbl = f"Teach Mode: {name} ({detail})"
                self.emit_overlay(OverlayEvent("toast", {"text": lbl, "duration": 4.0}))
                return {"status": "guided_only", "mode": "teach", "label": lbl}
            pts = args.get("points")
            first_pt = pts[0] if (isinstance(pts, list) and pts and isinstance(pts[0], (list, tuple)) and len(pts[0]) >= 2) else None
            tx = args.get("x", args.get("x1", first_pt[0] if first_pt else 500))
            ty = args.get("y", args.get("y1", first_pt[1] if first_pt else 500))
            lbl = args.get("target") or f"Teach Mode: {name} here"
            self._exec_guidance("point_at", {"x": tx, "y": ty, "label": str(lbl)})
            return {"status": "guided_only", "mode": "teach", "label": str(lbl)}

        if self._is_sensitive(name, args) and self.confirm_sensitive:
            approved = self.confirm_callback(f"{name}({args})") if self.confirm_callback else False
            if not approved:
                self.guard.pause(f"Blocked sensitive action: {name}")
                self.emit_overlay(OverlayEvent("toast", {"text": f"Safety hold: confirm {name}"}))
                return {"status": "confirmation_required", "reason": f"Sensitive action '{name}' held for approval."}

        touches_mouse = name in ("click", "mouse_move", "long_press", "drag", "draw_path") or (
            name in ("scroll", "type_text", "paste_text") and args.get("x") is not None and args.get("y") is not None
        )
        saved_human_pos: Optional[tuple[int, int]] = None
        if not self.dry_run and touches_mouse:
            # Proactive courtesy check across ALL modes (Auto / Act / Collab / Imitate):
            # Never yank the mouse while the human's hand is moving, clicking, or scrolling!
            if self.guard.human_active_recently(0.65):
                time.sleep(0.20)
                if self.guard.human_active_recently(0.40):
                    self.guard.yield_to_human(f"检测到你正在操作鼠标 — 归还权限 {self.guard.human_yield_sec:.0f}s")
                    return {
                        "status": "yielded_to_human",
                        "yielded": True,
                        "reason": "Human is actively using mouse; yielded cursor control.",
                    }
            if (self.phantom_cursor and name in ("click", "type_text", "scroll")) or self._collab_mode == CollabMode.COLLAB:
                try:
                    pos = self._mouse.position
                    saved_human_pos = (int(pos[0]), int(pos[1]))
                except Exception:
                    saved_human_pos = None

        before_thumb = self._safe_thumb() if (self.verify_execution and not self.dry_run and name != "wait") else None
        self.guard.set_state(AgentState.ACTING, name)
        try:
            result = self._dispatch_input(name, args, act_epoch, saved_human_pos=saved_human_pos)
            if (
                saved_human_pos is not None
                and not result.get("_cursor_restored")
                and result.get("status") == "ok"
                and not self.guard.human_active_recently(0.20)
            ):
                try:
                    self.guard.mark_ai_cursor(saved_human_pos[0], saved_human_pos[1], grace_sec=0.22)
                    self._mouse.position = saved_human_pos
                    self.guard.clear_ai_cursor()
                except Exception:
                    pass
            result.pop("_cursor_restored", None)
            if self.guard.state == AgentState.ACTING:
                self.guard.set_state(AgentState.WATCHING)
            if before_thumb is not None and result.get("status") == "ok":
                time.sleep(0.08)
                after_thumb = self._safe_thumb()
                if after_thumb is not None:
                    diff = round(float(np.mean(np.abs(after_thumb - before_thumb))), 2)
                    result["pixel_diff"] = diff
                    result["verified_change"] = diff >= 0.30
                    if not result["verified_change"]:
                        result["warning"] = "Screen did not visually change after action; verify target or focus."
            return result
        except Exception as exc:
            if self.guard.state == AgentState.ACTING:
                self.guard.set_state(AgentState.WATCHING)
            return {"status": "error", "error": str(exc)}

    def _safe_thumb(self) -> Optional[np.ndarray]:
        if self.thumb_fn is None:
            return None
        try:
            return self.thumb_fn()
        except Exception:
            return None

    def _is_sensitive(self, name: str, args: dict[str, Any], matched_label: str = "") -> bool:
        if bool(args.get("sensitive", False)):
            return True
        if name == "hotkey":
            return tuple(str(k).lower().strip() for k in args.get("keys", [])) in DANGEROUS_HOTKEYS
        from .frontier import SemanticRiskGuard

        return SemanticRiskGuard.assess(name, args, matched_control_label=matched_label).is_high_risk

    def _exec_guidance(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "clear_annotations":
            self.emit_overlay(OverlayEvent("clear", {}))
            if self.guard.state == AgentState.GUIDING:
                self.guard.set_state(AgentState.WATCHING)
            return {"status": "ok", "action": "clear_annotations"}

        self.guard.set_state(AgentState.GUIDING, str(args.get("label", "Guiding")))
        if name in ("point_at", "checkpoint_user"):
            lx, ly = self.mapper.to_monitor_local(args["x"], args["y"])
            prefix = "Your turn: " if name == "checkpoint_user" else ""
            label = prefix + str(args.get("label", "Click here"))
            self.emit_overlay(OverlayEvent("pointer", {"x": lx, "y": ly, "label": label}))
            if name == "checkpoint_user":
                self.emit_overlay(OverlayEvent("toast", {"text": label, "duration": 5.0}))
            return {"status": "ok", "action": name, "x": args["x"], "y": args["y"], "label": label}

        x1, y1 = self.mapper.to_monitor_local(args["x1"], args["y1"])
        x2, y2 = self.mapper.to_monitor_local(args["x2"], args["y2"])
        left, right, top, bottom = min(x1, x2), max(x1, x2), min(y1, y2), max(y1, y2)
        label = str(args.get("label", "Look here"))
        self.emit_overlay(OverlayEvent("box", {"x": left, "y": top, "w": max(16, right - left), "h": max(16, bottom - top), "label": label}))
        return {"status": "ok", "action": "highlight_box", "label": label}

    def _move_cursor(self, norm_x: float, norm_y: float) -> tuple[int, int, int, int]:
        sx, sy = self.mapper.to_screen(norm_x, norm_y)
        lx, ly = sx - self.mapper.monitor.left, sy - self.mapper.monitor.top
        if not self.dry_run:
            self.guard.mark_ai_cursor(sx, sy, grace_sec=0.25)
            self._mouse.position = (sx, sy)
            time.sleep(0.014 if self.phantom_cursor else 0.040)
        return sx, sy, lx, ly

    def _dispatch_input(
        self,
        name: str,
        args: dict[str, Any],
        epoch: int,
        saved_human_pos: Optional[tuple[int, int]] = None,
    ) -> dict[str, Any]:
        if name == "click":
            sx, sy, lx, ly = self._move_cursor(args["x"], args["y"])
            btn_name = str(args.get("button", "left")).lower()
            clicks = max(1, min(5, int(args.get("clicks", 1))))
            mods_raw = [str(m).lower().strip() for m in (args.get("modifiers") or []) if str(m).strip()]
            btn = {"left": mouse.Button.left, "right": mouse.Button.right, "middle": mouse.Button.middle}.get(btn_name, mouse.Button.left)
            self.emit_overlay(OverlayEvent("ripple", {"x": lx, "y": ly, "label": str(args.get("target") or f"{btn_name}×{clicks}")}))
            if not self.dry_run:
                held_mods: list[Any] = []
                try:
                    for mk in mods_raw:
                        rk = KEY_ALIASES.get(mk, mk[0] if len(mk) == 1 else mk)
                        self._kb.press(rk)
                        held_mods.append(rk)
                    if held_mods:
                        time.sleep(0.015)
                    self.guard.mark_ai_cursor(sx, sy, grace_sec=0.35)
                    self._mouse.click(btn, clicks)
                finally:
                    for rk in reversed(held_mods):
                        self._kb.release(rk)
                    self.guard.clear_ai_cursor()
            return {"status": "ok", "dry_run": self.dry_run, "screen_xy": [sx, sy], "clicks": clicks}

        if name == "long_press":
            sx, sy, lx, ly = self._move_cursor(args["x"], args["y"])
            btn_name = str(args.get("button", "left")).lower()
            dur_ms = max(200, min(10000, int(args.get("duration_ms", args.get("ms", 3100)))))
            btn = {"left": mouse.Button.left, "right": mouse.Button.right, "middle": mouse.Button.middle}.get(btn_name, mouse.Button.left)
            lbl = str(args.get("target") or f"hold {dur_ms}ms")
            self.emit_overlay(OverlayEvent("ripple", {"x": lx, "y": ly, "label": f"长按 {dur_ms / 1000:.1f}s"}))
            self.emit_overlay(OverlayEvent("toast", {"text": f"Long-press ({dur_ms}ms): {lbl[:32]}", "duration": max(2.0, dur_ms / 1000.0)}))
            if not self.dry_run:
                self.guard.mark_ai_cursor(sx, sy, grace_sec=0.35)
                self._mouse.press(btn)
                try:
                    deadline = time.monotonic() + dur_ms / 1000.0
                    while time.monotonic() < deadline:
                        aborted, why = self.guard.should_abort(epoch)
                        if aborted:
                            return {"status": "interrupted", "reason": why}
                        self.guard.mark_ai_cursor(sx, sy, grace_sec=0.30)
                        time.sleep(min(0.02, max(0.0, deadline - time.monotonic())))
                finally:
                    self._mouse.release(btn)
                    self.guard.clear_ai_cursor()
            return {"status": "ok", "dry_run": self.dry_run, "screen_xy": [sx, sy], "held_ms": dur_ms}

        if name == "type_text":
            restored_early = False
            if args.get("x") is not None and args.get("y") is not None:
                _, _, lx, ly = self._move_cursor(args["x"], args["y"])
                self.emit_overlay(OverlayEvent("ripple", {"x": lx, "y": ly, "label": "focus & type"}))
                if not self.dry_run:
                    self._mouse.click(mouse.Button.left, 1)
                    time.sleep(0.025)
                    # Phantom cursor: snap physical cursor back to user's hand BEFORE typing keystrokes!
                    if saved_human_pos is not None and not self.guard.human_active_recently(0.15):
                        try:
                            self.guard.mark_ai_cursor(saved_human_pos[0], saved_human_pos[1], grace_sec=0.22)
                            self._mouse.position = saved_human_pos
                            restored_early = True
                        except Exception:
                            pass
                    self.guard.clear_ai_cursor()
                    time.sleep(0.05)
            else:
                self.guard.clear_ai_cursor()
            if bool(args.get("clear_first", False)) and not self.dry_run:
                mod_k = keyboard.Key.cmd if sys.platform == "darwin" else keyboard.Key.ctrl
                self._kb.press(mod_k)
                time.sleep(0.015)
                self._kb.tap("a")
                time.sleep(0.015)
                self._kb.release(mod_k)
                time.sleep(0.02)
                self._kb.tap(keyboard.Key.backspace)
                time.sleep(0.03)
            text = str(args.get("text", "")).replace("\r\n", "\n").replace("\r", "\n")
            press_enter = bool(args.get("press_enter", False))
            self.emit_overlay(OverlayEvent("toast", {"text": f"Type: {text[:24]}"}))
            typed = 0
            if not self.dry_run:
                for ch in text:
                    aborted, why = self.guard.should_abort(epoch)
                    if aborted:
                        return {"status": "interrupted", "reason": why, "typed_chars": typed}
                    _type_char_cross_platform(self._kb, ch)
                    typed += 1
                    time.sleep(0.010)
                if press_enter:
                    time.sleep(0.08)
                    self._kb.tap(keyboard.Key.enter)
            else:
                typed = len(text)
            return {"status": "ok", "dry_run": self.dry_run, "typed_chars": typed, "_cursor_restored": restored_early}

        if name == "hotkey":
            self.guard.clear_ai_cursor()
            raw_keys = [str(k).lower().strip() for k in args.get("keys", []) if str(k).strip()]
            if not raw_keys:
                return {"status": "error", "error": "Empty keys list"}
            self.emit_overlay(OverlayEvent("toast", {"text": "Hotkey: " + "+".join(raw_keys)}))
            if not self.dry_run:
                resolved = [KEY_ALIASES.get(k, k[0] if len(k) == 1 else k) for k in raw_keys]
                held: list[Any] = []
                try:
                    for rk in resolved[:-1]:
                        self._kb.press(rk)
                        held.append(rk)
                        time.sleep(0.015)
                    self._kb.tap(resolved[-1])
                    time.sleep(0.015)
                finally:
                    for rk in reversed(held):
                        self._kb.release(rk)
            return {"status": "ok", "dry_run": self.dry_run, "keys": raw_keys}

        if name == "hold_key":
            self.guard.clear_ai_cursor()
            raw_k = args.get("keys") or ([args["key"]] if args.get("key") else [])
            raw_keys = [str(k).lower().strip() for k in raw_k if str(k).strip()]
            if not raw_keys:
                return {"status": "error", "error": "hold_key requires keys"}
            dur_ms = max(40, min(6000, int(args.get("duration_ms", args.get("ms", 450)))))
            self.emit_overlay(OverlayEvent("toast", {"text": f"Hold {'+'.join(raw_keys)} ({dur_ms}ms)"}))
            if not self.dry_run:
                resolved = [KEY_ALIASES.get(k, k[0] if len(k) == 1 else k) for k in raw_keys]
                held: list[Any] = []
                try:
                    for rk in resolved:
                        self._kb.press(rk)
                        held.append(rk)
                    deadline = time.monotonic() + dur_ms / 1000.0
                    while time.monotonic() < deadline:
                        aborted, why = self.guard.should_abort(epoch)
                        if aborted:
                            return {"status": "interrupted", "reason": why}
                        # Re-assert key press every 60ms so HTML5/Windows keydown games see continuous hold
                        for rk in held:
                            self._kb.press(rk)
                        time.sleep(min(0.025, max(0.0, deadline - time.monotonic())))
                finally:
                    for rk in reversed(held):
                        self._kb.release(rk)
            return {"status": "ok", "dry_run": self.dry_run, "keys": raw_keys, "held_ms": dur_ms}

        if name == "scroll":
            dx, dy = int(args.get("dx", 0)), int(args.get("dy", -5))
            if args.get("x") is not None and args.get("y") is not None:
                _, _, lx, ly = self._move_cursor(args["x"], args["y"])
                self.emit_overlay(OverlayEvent("ripple", {"x": lx, "y": ly, "label": f"scroll {dy}"}))
            self.guard.clear_ai_cursor()
            if not self.dry_run:
                if dy != 0 and dx == 0:
                    step_y = -1 if dy < 0 else 1
                    for _ in range(min(24, abs(dy))):
                        if self.guard.should_abort(epoch)[0]:
                            break
                        self._mouse.scroll(0, step_y)
                        time.sleep(0.018)
                else:
                    self._mouse.scroll(dx, dy)
            return {"status": "ok", "dry_run": self.dry_run, "dx": dx, "dy": dy}

        if name == "drag":
            x1 = args.get("x1", args.get("from_x", args.get("start_x")))
            y1 = args.get("y1", args.get("from_y", args.get("start_y")))
            x2 = args.get("x2", args.get("to_x", args.get("end_x")))
            y2 = args.get("y2", args.get("to_y", args.get("end_y")))
            if None in (x1, y1, x2, y2):
                return {"status": "error", "error": "drag requires x1, y1, x2, y2"}
            sx1, sy1, lx1, ly1 = self._move_cursor(float(x1), float(y1))
            sx2, sy2 = self.mapper.to_screen(float(x2), float(y2))
            lx2, ly2 = sx2 - self.mapper.monitor.left, sy2 - self.mapper.monitor.top
            dur = max(100, min(3000, int(args.get("duration_ms", 350)))) / 1000.0
            self.emit_overlay(OverlayEvent("ripple", {"x": lx1, "y": ly1, "label": "drag start"}))
            steps = max(8, int(dur * 60))
            completed = 0
            if not self.dry_run:
                self.guard.mark_ai_cursor(sx1, sy1, grace_sec=0.35)
                self._mouse.press(mouse.Button.left)
                try:
                    for i in range(1, steps + 1):
                        aborted, why = self.guard.should_abort(epoch)
                        if aborted:
                            return {"status": "interrupted", "reason": why, "completed_steps": completed, "total_steps": steps}
                        t = i / steps
                        cx, cy = round(sx1 + (sx2 - sx1) * t), round(sy1 + (sy2 - sy1) * t)
                        self.guard.mark_ai_cursor(cx, cy, grace_sec=0.25)
                        self._mouse.position = (cx, cy)
                        completed = i
                        time.sleep(dur / steps)
                finally:
                    self._mouse.release(mouse.Button.left)
                    self.guard.clear_ai_cursor()
            self.emit_overlay(OverlayEvent("ripple", {"x": lx2, "y": ly2, "label": "drag end"}))
            return {"status": "ok", "dry_run": self.dry_run, "from": [sx1, sy1], "to": [sx2, sy2]}

        if name == "draw_path":
            raw_pts = args.get("points") or []
            parsed_pts: list[tuple[float, float]] = []
            for pt in raw_pts:
                if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                    parsed_pts.append((float(pt[0]), float(pt[1])))
                elif isinstance(pt, dict) and "x" in pt and "y" in pt:
                    parsed_pts.append((float(pt["x"]), float(pt["y"])))
            if len(parsed_pts) < 2:
                return {"status": "error", "error": "draw_path requires at least 2 [x, y] points"}
            if bool(args.get("closed", False)) and parsed_pts[0] != parsed_pts[-1]:
                parsed_pts.append(parsed_pts[0])

            screen_pts = [self.mapper.to_screen(nx, ny) for nx, ny in parsed_pts]
            sx0, sy0, lx0, ly0 = self._move_cursor(parsed_pts[0][0], parsed_pts[0][1])
            total_dur = max(120, min(6000, int(args.get("duration_ms", max(350, len(screen_pts) * 140))))) / 1000.0
            seg_lengths = [
                max(1.0, math.hypot(screen_pts[i + 1][0] - screen_pts[i][0], screen_pts[i + 1][1] - screen_pts[i][1]))
                for i in range(len(screen_pts) - 1)
            ]
            total_len = sum(seg_lengths)
            self.emit_overlay(OverlayEvent("ripple", {"x": lx0, "y": ly0, "label": f"path ({len(parsed_pts)} pts)"}))

            if not self.dry_run:
                self.guard.mark_ai_cursor(sx0, sy0, grace_sec=0.35)
                self._mouse.press(mouse.Button.left)
                try:
                    for seg_idx, seg_len in enumerate(seg_lengths):
                        ax, ay = screen_pts[seg_idx]
                        bx, by = screen_pts[seg_idx + 1]
                        seg_dur = total_dur * (seg_len / total_len)
                        sub_steps = max(5, int(seg_dur * 75))
                        for s in range(1, sub_steps + 1):
                            aborted, why = self.guard.should_abort(epoch)
                            if aborted:
                                return {"status": "interrupted", "reason": why, "completed_segments": seg_idx}
                            t = s / sub_steps
                            cx, cy = round(ax + (bx - ax) * t), round(ay + (by - ay) * t)
                            self.guard.mark_ai_cursor(cx, cy, grace_sec=0.25)
                            self._mouse.position = (cx, cy)
                            time.sleep(max(0.004, seg_dur / sub_steps))
                finally:
                    self._mouse.release(mouse.Button.left)
                    self.guard.clear_ai_cursor()

            sxe, sye = screen_pts[-1]
            self.emit_overlay(OverlayEvent("ripple", {"x": sxe - self.mapper.monitor.left, "y": sye - self.mapper.monitor.top, "label": "path end"}))
            return {"status": "ok", "dry_run": self.dry_run, "vertices": len(parsed_pts)}

        if name == "wait":
            self.guard.clear_ai_cursor()
            ms = max(50, min(5000, int(args.get("ms", 1000))))
            return self._interruptible_sleep_ms(ms, epoch)

        if name == "open_url":
            self.guard.clear_ai_cursor()
            raw = str(args.get("url", "")).strip()
            if not raw:
                return {"status": "error", "error": "Empty url"}
            if raw.startswith(("http://", "https://")):
                final_url = raw
            elif "." in raw and " " not in raw and not any("\u4e00" <= c <= "\u9fff" for c in raw):
                final_url = f"https://{raw}"
            else:
                final_url = f"https://www.bing.com/search?q={urllib.parse.quote_plus(raw)}"
            self.emit_overlay(OverlayEvent("toast", {"text": f"Open URL: {final_url[:42]}"}))
            if not self.dry_run:
                webbrowser.open(final_url, new=2)
                _win32_focus_window_matching(None, ("chrome", "edge", "firefox", "哔哩哔哩", "bilibili"), wait_sec=1.2)
                wait_res = self._interruptible_sleep_ms(700, epoch)
                if wait_res["status"] != "ok":
                    return wait_res
            return {"status": "ok", "dry_run": self.dry_run, "url": final_url}

        if name == "mouse_move":
            sx, sy, lx, ly = self._move_cursor(args["x"], args["y"])
            self.guard.clear_ai_cursor()
            return {"status": "ok", "dry_run": self.dry_run, "screen_xy": [sx, sy], "hovered": True}

        if name == "paste_text":
            if args.get("x") is not None and args.get("y") is not None:
                _, _, lx, ly = self._move_cursor(args["x"], args["y"])
                self.emit_overlay(OverlayEvent("ripple", {"x": lx, "y": ly, "label": "focus & paste"}))
                if not self.dry_run:
                    self._mouse.click(mouse.Button.left, 1)
                    time.sleep(0.03)
                    self.guard.clear_ai_cursor()
            text = str(args.get("text", ""))
            if not self.dry_run:
                if bool(args.get("clear_first", False)):
                    mod_k = keyboard.Key.cmd if sys.platform == "darwin" else keyboard.Key.ctrl
                    self._kb.press(mod_k); self._kb.tap("a"); self._kb.release(mod_k)
                    time.sleep(0.02)
                    self._kb.tap(keyboard.Key.backspace)
                    time.sleep(0.02)
                if text:
                    if _win32_set_clipboard_unicode(text):
                        mod_k = keyboard.Key.cmd if sys.platform == "darwin" else keyboard.Key.ctrl
                        self._kb.press(mod_k); time.sleep(0.015); self._kb.tap("v"); time.sleep(0.015); self._kb.release(mod_k)
                    else:
                        for ch in text:
                            _type_char_cross_platform(self._kb, ch)
                if bool(args.get("press_enter", False)):
                    time.sleep(0.05)
                    self._kb.tap(keyboard.Key.enter)
            return {"status": "ok", "dry_run": self.dry_run, "pasted_chars": len(text)}

        if name == "window_control":
            self.guard.clear_ai_cursor()
            action = str(args.get("action", "focus")).lower().strip()
            title_q = str(args.get("title", "")).strip()
            if self.dry_run:
                return {"status": "ok", "dry_run": True, "action": action, "title": title_q}
            ok_w, msg_w = _win32_control_window(action, title_q, self.mapper.monitor)
            if not ok_w:
                return {"status": "error", "action": action, "title": title_q, "error": msg_w}
            return {"status": "ok", "dry_run": False, "action": action, "matched_window": msg_w}

        if name == "launch_app":
            self.guard.clear_ai_cursor()
            app_raw = str(args.get("app", "")).strip()
            if not app_raw:
                return {"status": "error", "error": "Empty app name"}
            self.emit_overlay(OverlayEvent("toast", {"text": f"Launch: {app_raw}"}))
            if self.dry_run:
                return {"status": "ok", "dry_run": True, "app": app_raw}
            ok, detail = _launch_safe_app(app_raw)
            if not ok:
                return {"status": "error", "error": detail}
            wait_res = self._interruptible_sleep_ms(850, epoch)
            if wait_res["status"] != "ok":
                return wait_res
            return {"status": "ok", "dry_run": False, "app": app_raw, "launched": detail}

        return {"status": "error", "error": f"Unknown tool: {name}"}

    def _interruptible_sleep_ms(self, ms: int, epoch: int) -> dict[str, Any]:
        deadline = time.monotonic() + ms / 1000.0
        while time.monotonic() < deadline:
            aborted, why = self.guard.should_abort(epoch)
            if aborted:
                return {"status": "interrupted", "reason": why}
            time.sleep(min(0.02, max(0.0, deadline - time.monotonic())))
        return {"status": "ok", "waited_ms": ms}


def _win32_set_clipboard_unicode(text: str) -> bool:
    if sys.platform != "win32":
        return False
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    user32.SetClipboardData.restype = ctypes.c_void_p
    if not user32.OpenClipboard(0):
        return False
    try:
        user32.EmptyClipboard()
        raw = (text + "\0").encode("utf-16-le")
        h_mem = kernel32.GlobalAlloc(0x0002, len(raw))
        if not h_mem:
            return False
        ptr = kernel32.GlobalLock(h_mem)
        if not ptr:
            return False
        ctypes.memmove(ptr, raw, len(raw))
        kernel32.GlobalUnlock(h_mem)
        return bool(user32.SetClipboardData(13, h_mem))  # CF_UNICODETEXT = 13
    finally:
        user32.CloseClipboard()


_WINDOW_APP_ALIASES: dict[str, tuple[str, ...]] = {
    "微信": ("微信", "wechat", "weixin"),
    "wechat": ("微信", "wechat", "weixin"),
    "weixin": ("微信", "wechat", "weixin"),
    "企业微信": ("企业微信", "wxwork", "wecom"),
    "wecom": ("企业微信", "wxwork", "wecom"),
    "qq": ("qq", "tim"),
    "飞书": ("飞书", "feishu", "lark"),
    "feishu": ("飞书", "feishu", "lark"),
    "lark": ("飞书", "feishu", "lark"),
    "钉钉": ("钉钉", "dingtalk"),
    "dingtalk": ("钉钉", "dingtalk"),
    "浏览器": ("chrome", "edge", "firefox", "brave"),
    "chrome": ("chrome",),
    "edge": ("edge", "msedge"),
    "vscode": ("visual studio code", "code.exe"),
    "code": ("visual studio code", "code.exe"),
    "记事本": ("记事本", "notepad"),
    "notepad": ("记事本", "notepad"),
    "计算器": ("计算器", "calculator", "calc"),
    "calc": ("计算器", "calculator", "calc"),
    "calculator": ("计算器", "calculator", "calc"),
    "画图": ("画图", "paint", "mspaint"),
    "paint": ("画图", "paint", "mspaint"),
    "ppt": ("powerpoint", "演示文稿", "powerpnt", "wpp"),
    "powerpoint": ("powerpoint", "演示文稿", "powerpnt", "wpp"),
    "excel": ("excel", "工作簿", "et.exe"),
    "word": ("word", "文档", "winword", "wps.exe"),
    "文件管理器": ("文件资源管理器", "资源管理器", "explorer"),
    "资源管理器": ("文件资源管理器", "资源管理器", "explorer"),
    "explorer": ("文件资源管理器", "explorer"),
    "设置": ("设置", "settings", "systemsettings"),
    "settings": ("设置", "settings", "systemsettings"),
}

_HELPER_WINDOW_CLASSES = (
    "ime",
    "msctfime",
    "trayiconmessagewindow",
    "systemmessagewindow",
    "powermessagewindow",
    "tooltips_class32",
    "dummy",
)


def _win32_control_window(action: str, title_query: str, monitor: Any = None) -> tuple[bool, str]:
    """Execute OS-native window operations (minimize/maximize/restore/focus/close/snap/show_desktop) in ~2ms."""
    if sys.platform != "win32":
        return False, "Native window_control currently requires Windows Win32."
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32

    act = action.lower().strip()
    if act == "show_desktop":
        # VK_LWIN (0x5B) + 'D' (0x44)
        user32.keybd_event(0x5B, 0, 0, 0)
        user32.keybd_event(0x44, 0, 0, 0)
        user32.keybd_event(0x44, 0, 2, 0)
        user32.keybd_event(0x5B, 0, 2, 0)
        return True, "desktop"

    q = title_query.lower().strip()
    if not q or q in ("active", "current", "当前", "当前窗口", "foreground"):
        hwnd = int(user32.GetForegroundWindow())
        if not hwnd:
            return False, "No active foreground window found."
        matched_label = "foreground_window"
    else:
        kws = _WINDOW_APP_ALIASES.get(q, (q,))
        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        scored_candidates: list[tuple[int, int, str]] = []

        class _WRECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

        def _cb(h: int, _lp: int) -> bool:
            is_vis = bool(user32.IsWindowVisible(h))
            is_ico = bool(user32.IsIconic(h))
            if not is_vis and act not in ("restore", "focus"):
                return True
            cbuf = ctypes.create_unicode_buffer(128)
            user32.GetClassNameW(h, cbuf, 128)
            cls_low = cbuf.value.strip().lower()
            if any(hc in cls_low for hc in _HELPER_WINDOW_CLASSES):
                return True
            ln = user32.GetWindowTextLengthW(h)
            title_val = ""
            if ln > 0:
                buf = ctypes.create_unicode_buffer(ln + 1)
                user32.GetWindowTextW(h, buf, ln + 1)
                title_val = buf.value.strip()
            rc = _WRECT()
            user32.GetWindowRect(h, ctypes.byref(rc))
            w_px, h_px = rc.right - rc.left, rc.bottom - rc.top
            if not is_ico and (w_px < 40 or h_px < 25):
                return True
            proc_name = ""
            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
            if pid.value:
                h_proc = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
                if h_proc:
                    try:
                        pbuf = ctypes.create_unicode_buffer(512)
                        plen = ctypes.c_ulong(512)
                        if kernel32.QueryFullProcessImageNameW(h_proc, 0, pbuf, ctypes.byref(plen)):
                            proc_name = os.path.basename(pbuf.value).lower()
                    finally:
                        kernel32.CloseHandle(h_proc)
            t_low = title_val.lower()
            hay = f"{t_low} {proc_name}"
            if (title_val or proc_name) and any(k in hay for k in kws):
                # Rank real main UI windows (with matching title + visible/iconic state + large area) above hidden tray helpers
                rank = (
                    (1000 if (t_low and any(k in t_low for k in kws)) else 0)
                    + (400 if is_vis else 0)
                    + (200 if is_ico else 0)
                    + (150 if ("qwindow" in cls_low or "mainwnd" in cls_low) else 0)
                    + min(300, max(0, (w_px * h_px) // 5000))
                )
                if not is_vis and not title_val:
                    return True
                scored_candidates.append((rank, int(h), title_val or proc_name))
            return True

        user32.EnumWindows(WNDENUMPROC(_cb), 0)
        if not scored_candidates:
            return False, f"No open window matching {title_query!r} found."
        scored_candidates.sort(key=lambda item: item[0], reverse=True)
        _, hwnd, matched_label = scored_candidates[0]

    if act == "minimize":
        user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE
    elif act == "maximize":
        user32.ShowWindow(hwnd, 3)  # SW_MAXIMIZE
    elif act == "restore":
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    elif act == "focus":
        if user32.IsIconic(hwnd) or not user32.IsWindowVisible(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE un-minimizes AND unhides main window
        user32.keybd_event(0x12, 0, 0, 0)
        user32.SetForegroundWindow(hwnd)
        user32.keybd_event(0x12, 0, 2, 0)
    elif act == "close":
        user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
    elif act in ("snap_left", "snap_right"):
        user32.ShowWindow(hwnd, 9)
        ml = getattr(monitor, "left", 0)
        mt = getattr(monitor, "top", 0)
        mw = getattr(monitor, "width", 1920)
        mh = getattr(monitor, "height", 1080)
        x = ml if act == "snap_left" else ml + mw // 2
        user32.SetWindowPos(hwnd, 0, x, mt, mw // 2, mh - 48, 0x0040)
    else:
        return False, f"Unsupported window_control action: {action!r}"
    return True, matched_label


def _win32_lookup_app_path(exe_name: str) -> Optional[str]:
    if sys.platform != "win32":
        return None
    try:
        import winreg

        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(hive, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}") as k:
                    val, _ = winreg.QueryValueEx(k, "")
                    if val and os.path.isfile(str(val)):
                        return str(val)
            except OSError:
                continue
    except Exception:
        pass
    return None


def _win32_focus_window_matching(pid: Optional[int], title_keywords: tuple[str, ...], wait_sec: float = 3.2) -> None:
    """Wait briefly for a newly launched window (e.g. PowerPoint or Chrome) and bring it to foreground."""
    if sys.platform != "win32":
        return
    user32 = ctypes.windll.user32
    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    deadline = time.monotonic() + wait_sec

    while time.monotonic() < deadline:
        matched_hwnd: list[int] = []

        def _cb(hwnd: int, _lparam: int) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.lower()
            wpid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
            if (pid and wpid.value == pid) or any(kw in title for kw in title_keywords):
                matched_hwnd.append(hwnd)
                return False
            return True

        user32.EnumWindows(WNDENUMPROC(_cb), 0)
        if matched_hwnd:
            hwnd = matched_hwnd[0]
            try:
                if user32.IsIconic(hwnd):
                    user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                elif not user32.IsWindowVisible(hwnd):
                    user32.ShowWindow(hwnd, 5)  # SW_SHOW without forcing awkward 2K fullscreen on chat/calc apps
                # Press & release Alt virtual key (0x12) so Windows allows background SetForegroundWindow
                user32.keybd_event(0x12, 0, 0, 0)
                user32.SetForegroundWindow(hwnd)
                user32.keybd_event(0x12, 0, 2, 0)
            except Exception:
                pass
            return
        time.sleep(0.18)


def _discover_windows_installed_app(query: str) -> Optional[str]:
    """Locate any installed Windows desktop app via Uninstall Registry or Start Menu `.lnk` shortcuts."""
    if sys.platform != "win32" or not query:
        return None
    q_low = query.lower().strip()
    kws = _WINDOW_APP_ALIASES.get(q_low, (q_low,))

    # 1. Search Windows Uninstall Registry (`DisplayName` -> `DisplayIcon` / `InstallLocation`)
    try:
        import winreg

        uninstall_roots = (
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        )
        for hive, subkey in uninstall_roots:
            try:
                with winreg.OpenKey(hive, subkey) as root_k:
                    count = winreg.QueryInfoKey(root_k)[0]
                    for i in range(count):
                        try:
                            sk_name = winreg.EnumKey(root_k, i)
                            with winreg.OpenKey(root_k, sk_name) as item_k:
                                dname = ""
                                try:
                                    dname = str(winreg.QueryValueEx(item_k, "DisplayName")[0] or "").lower()
                                except OSError:
                                    pass
                                hay = f"{sk_name.lower()} {dname}"
                                if not any(k in hay for k in kws):
                                    continue
                                try:
                                    icon_v = str(winreg.QueryValueEx(item_k, "DisplayIcon")[0] or "").strip().strip('"')
                                    icon_exe = icon_v.split(",")[0].strip().strip('"')
                                    if icon_exe.lower().endswith(".exe") and "uninst" not in icon_exe.lower() and os.path.isfile(icon_exe):
                                        return icon_exe
                                except OSError:
                                    pass
                                try:
                                    inst_dir = str(winreg.QueryValueEx(item_k, "InstallLocation")[0] or "").strip().strip('"')
                                    if inst_dir and os.path.isdir(inst_dir):
                                        for fn in os.listdir(inst_dir):
                                            if fn.lower().endswith(".exe") and "uninst" not in fn.lower() and "bugreport" not in fn.lower():
                                                full_p = os.path.join(inst_dir, fn)
                                                if any(k in fn.lower() for k in kws) or any(k in dname for k in kws):
                                                    return full_p
                                except OSError:
                                    pass
                        except OSError:
                            continue
            except OSError:
                continue
    except Exception:
        pass

    # 2. Search Windows Start Menu `.lnk` shortcuts (strictly skipping uninstallers!)
    start_dirs = [
        os.path.join(os.getenv("ProgramData", r"C:\ProgramData"), r"Microsoft\Windows\Start Menu\Programs"),
        os.path.join(os.getenv("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs"),
    ]
    for sdir in start_dirs:
        if not sdir or not os.path.isdir(sdir):
            continue
        for root, _dirs, files in os.walk(sdir):
            for fn in files:
                fn_low = fn.lower()
                if not fn_low.endswith(".lnk"):
                    continue
                if "卸载" in fn_low or "uninstall" in fn_low:
                    continue
                stem = fn_low[:-4]
                if any(k == stem or k in stem for k in kws):
                    return os.path.join(root, fn)
    return None


def _launch_safe_app(app_raw: str) -> tuple[bool, str]:
    """Safely wake or launch desktop apps (WeChat, QQ, Feishu, Office, Browsers, Start Menu apps) without shell injection."""
    key = app_raw.lower().strip()
    if key in ("browser", "web", "浏览器", "默认浏览器"):
        webbrowser.open("https://www.bing.com", new=2)
        _win32_focus_window_matching(None, ("chrome", "edge", "firefox", "bing"), wait_sec=1.8)
        return True, "default_browser"

    # Fast-path 0: If the target desktop app (e.g. WeChat 4.2 `Weixin.exe`) is ALREADY open or minimized, restore & focus it!
    if sys.platform == "win32" and key in _WINDOW_APP_ALIASES and key not in ("notepad", "记事本"):
        ok_focus, matched_win = _win32_control_window("focus", key)
        if ok_focus:
            time.sleep(0.20)
            return True, f"focused_existing:{matched_win}"

    # Registry App Paths + standard paths for Office & desktop apps
    reg_map: dict[str, tuple[str, list[str], tuple[str, ...]]] = {
        "ppt": ("powerpnt.exe", ["/B"], ("powerpoint", "演示文稿", "wps")),
        "powerpoint": ("powerpnt.exe", ["/B"], ("powerpoint", "演示文稿", "wps")),
        "powerpnt": ("powerpnt.exe", ["/B"], ("powerpoint", "演示文稿", "wps")),
        "幻灯片": ("powerpnt.exe", ["/B"], ("powerpoint", "演示文稿", "wps")),
        "microsoft powerpoint": ("powerpnt.exe", ["/B"], ("powerpoint", "演示文稿")),
        "excel": ("excel.exe", [], ("excel", "工作簿")),
        "表格": ("excel.exe", [], ("excel", "工作簿")),
        "word": ("winword.exe", [], ("word", "文档")),
        "winword": ("winword.exe", [], ("word", "文档")),
        "chrome": ("chrome.exe", [], ("chrome",)),
        "谷歌浏览器": ("chrome.exe", [], ("chrome",)),
        "google chrome": ("chrome.exe", [], ("chrome",)),
        "edge": ("msedge.exe", [], ("edge",)),
        "msedge": ("msedge.exe", [], ("edge",)),
        "wechat": ("Weixin.exe", [], ("微信", "wechat", "weixin")),
        "weixin": ("Weixin.exe", [], ("微信", "wechat", "weixin")),
        "微信": ("Weixin.exe", [], ("微信", "wechat", "weixin")),
    }

    if key in reg_map:
        exe_name, extra_args, title_kws = reg_map[key]
        reg_exe = _win32_lookup_app_path(exe_name)
        if reg_exe:
            proc = subprocess.Popen([reg_exe, *extra_args], close_fds=True)
            _win32_focus_window_matching(proc.pid, title_kws, wait_sec=3.5)
            return True, reg_exe

    local_app = os.getenv("LOCALAPPDATA", "")
    win_aliases: dict[str, list[str]] = {
        "wechat": [
            r"C:\Program Files\Tencent\Weixin\Weixin.exe",
            r"C:\Program Files\Tencent\WeChat\WeChat.exe",
            r"C:\Program Files (x86)\Tencent\WeChat\WeChat.exe",
        ],
        "weixin": [
            r"C:\Program Files\Tencent\Weixin\Weixin.exe",
            r"C:\Program Files\Tencent\WeChat\WeChat.exe",
            r"C:\Program Files (x86)\Tencent\WeChat\WeChat.exe",
        ],
        "微信": [
            r"C:\Program Files\Tencent\Weixin\Weixin.exe",
            r"C:\Program Files\Tencent\WeChat\WeChat.exe",
            r"C:\Program Files (x86)\Tencent\WeChat\WeChat.exe",
        ],
        "企业微信": [
            r"C:\Program Files (x86)\WXWork\WXWork.exe",
            r"C:\Program Files\WXWork\WXWork.exe",
        ],
        "wecom": [r"C:\Program Files (x86)\WXWork\WXWork.exe", r"C:\Program Files\WXWork\WXWork.exe"],
        "qq": [
            r"C:\Program Files\Tencent\QQNT\QQ.exe",
            r"C:\Program Files (x86)\Tencent\QQ\Bin\QQScLauncher.exe",
        ],
        "飞书": [os.path.join(local_app, r"Feishu\Feishu.exe")] if local_app else [],
        "feishu": [os.path.join(local_app, r"Feishu\Feishu.exe")] if local_app else [],
        "钉钉": [r"C:\Program Files (x86)\DingDing\DingtalkLauncher.exe"],
        "dingtalk": [r"C:\Program Files (x86)\DingDing\DingtalkLauncher.exe"],
        "ppt": [r"C:\Program Files\Microsoft Office\root\Office16\POWERPNT.EXE", "wpp.exe"],
        "powerpoint": [r"C:\Program Files\Microsoft Office\root\Office16\POWERPNT.EXE", "wpp.exe"],
        "chrome": ["chrome", r"C:\Program Files\Google\Chrome\Application\chrome.exe", r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"],
        "谷歌浏览器": ["chrome", r"C:\Program Files\Google\Chrome\Application\chrome.exe"],
        "google chrome": ["chrome", r"C:\Program Files\Google\Chrome\Application\chrome.exe"],
        "edge": ["msedge", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"],
        "msedge": ["msedge", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"],
        "notepad": ["notepad.exe"],
        "记事本": ["notepad.exe"],
        "calc": ["calc.exe"],
        "calculator": ["calc.exe"],
        "计算器": ["calc.exe"],
        "explorer": ["explorer.exe"],
        "文件管理器": ["explorer.exe"],
        "资源管理器": ["explorer.exe"],
        "code": ["code", "code.cmd"],
        "vscode": ["code", "code.cmd"],
        "mspaint": ["mspaint.exe"],
        "画图": ["mspaint.exe"],
        "cmd": ["cmd.exe"],
        "powershell": ["powershell.exe"],
        "终端": ["wt.exe", "powershell.exe"],
        "terminal": ["wt.exe", "powershell.exe"],
    }
    if sys.platform == "win32" and key in ("settings", "设置", "系统设置"):
        os.startfile("ms-settings:")  # type: ignore[attr-defined]
        return True, "ms-settings:"

    focus_kws = _WINDOW_APP_ALIASES.get(key, (key, "微信", "powerpoint", "chrome", "edge", "记事本", "notepad"))
    candidates = win_aliases.get(key, [key])
    for cand in candidates:
        resolved = shutil.which(cand) or (cand if os.path.isfile(cand) else None)
        if resolved:
            extra = ["/B"] if resolved.lower().endswith("powerpnt.exe") else []
            proc = subprocess.Popen([resolved, *extra], close_fds=True)
            time.sleep(0.35)
            _win32_control_window("focus", key)
            _win32_focus_window_matching(proc.pid, focus_kws, wait_sec=2.2)
            return True, resolved

    # Dynamic Uninstall Registry + Start Menu `.lnk` discovery for any installed Windows software
    discovered = _discover_windows_installed_app(app_raw)
    if discovered:
        if discovered.lower().endswith(".lnk"):
            os.startfile(discovered)  # type: ignore[attr-defined]
            time.sleep(0.5)
            _win32_control_window("focus", key)
            return True, discovered
        proc = subprocess.Popen([discovered], close_fds=True)
        time.sleep(0.35)
        _win32_control_window("focus", key)
        _win32_focus_window_matching(proc.pid, focus_kws, wait_sec=2.2)
        return True, discovered

    if sys.platform == "win32" and key.isalnum():
        try:
            os.startfile(key)  # type: ignore[attr-defined]
            return True, key
        except Exception:
            pass
    return False, f"App {app_raw!r} not found in safe launcher paths; use UI click or Win search."
