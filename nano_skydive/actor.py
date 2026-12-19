"""Desktop action executor with human mouse-takeover detection and double-Esc emergency stop."""

from __future__ import annotations

import ctypes
import math
import sys
import threading
import time
from typing import Any, Callable, Optional

from pynput import keyboard, mouse

from .protocol import AgentState, OverlayEvent
from .screen import CoordinateMapper

DANGEROUS_HOTKEYS = {("alt", "f4"), ("ctrl", "alt", "delete"), ("ctrl", "shift", "delete"), ("cmd", "q"), ("cmd", "option", "esc")}

KEY_ALIASES: dict[str, keyboard.Key] = {
    "ctrl": keyboard.Key.ctrl, "control": keyboard.Key.ctrl, "alt": keyboard.Key.alt, "option": keyboard.Key.alt,
    "shift": keyboard.Key.shift, "win": keyboard.Key.cmd, "cmd": keyboard.Key.cmd, "command": keyboard.Key.cmd,
    "super": keyboard.Key.cmd, "enter": keyboard.Key.enter, "return": keyboard.Key.enter, "esc": keyboard.Key.esc,
    "escape": keyboard.Key.esc, "tab": keyboard.Key.tab, "space": keyboard.Key.space, "backspace": keyboard.Key.backspace,
    "delete": keyboard.Key.delete, "del": keyboard.Key.delete, "up": keyboard.Key.up, "down": keyboard.Key.down,
    "left": keyboard.Key.left, "right": keyboard.Key.right, "home": keyboard.Key.home, "end": keyboard.Key.end,
    "pageup": keyboard.Key.page_up, "pagedown": keyboard.Key.page_down,
}
for _i in range(1, 13):
    _k = getattr(keyboard.Key, f"f{_i}", None)
    if _k is not None:
        KEY_ALIASES[f"f{_i}"] = _k


def _win32_send_unicode(text: str) -> bool:
    """Bypass active IME (e.g. Chinese Pinyin) on Windows via direct UTF-16 KEYEVENTF_UNICODE."""
    if sys.platform != "win32" or not text:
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

        events: list[tuple[int, int]] = []
        for ch in text:
            b = ch.encode("utf-16-le")
            units = [int.from_bytes(b[i : i + 2], "little") for i in range(0, len(b), 2)]
            for u in units:
                events.append((u, 0x0004))
            for u in reversed(units):
                events.append((u, 0x0004 | 0x0002))
        arr = (INPUT * len(events))()
        for idx, (code, flags) in enumerate(events):
            arr[idx].type = 1
            arr[idx].u.ki = KEYBDINPUT(0, code, flags, 0, 0)
        sent = ctypes.windll.user32.SendInput(len(arr), ctypes.byref(arr), ctypes.sizeof(INPUT))
        return sent == len(arr)
    except Exception:
        return False


class SafetyGuard:
    """Monitors physical mouse movement, double-Esc kill switch, and F9 pause/resume."""

    def __init__(
        self,
        takeover_threshold_px: int = 45,
        on_state_change: Optional[Callable[[AgentState, str], None]] = None,
    ) -> None:
        self.takeover_threshold_px = takeover_threshold_px
        self.on_state_change = on_state_change
        self._lock = threading.Lock()
        self._state = AgentState.IDLE
        self._expected_pos: Optional[tuple[int, int]] = None
        self._ai_grace_until: float = 0.0
        self._last_esc_ts: float = 0.0
        self._mouse_listener: Optional[mouse.Listener] = None
        self._key_listener: Optional[keyboard.Listener] = None

    @property
    def state(self) -> AgentState:
        with self._lock:
            return self._state

    def set_state(self, new_state: AgentState, reason: str = "") -> None:
        with self._lock:
            if self._state == AgentState.STOPPED and new_state != AgentState.IDLE:
                return
            changed = self._state != new_state
            self._state = new_state
            if new_state in (AgentState.WATCHING, AgentState.IDLE):
                self._expected_pos = None
        if changed and self.on_state_change:
            self.on_state_change(new_state, reason)

    def mark_ai_cursor(self, x: int, y: int, grace_sec: float = 0.25) -> None:
        with self._lock:
            self._expected_pos = (x, y)
            self._ai_grace_until = max(self._ai_grace_until, time.monotonic() + grace_sec)

    def can_act(self) -> tuple[bool, str]:
        st = self.state
        if st == AgentState.STOPPED:
            return False, "STOPPED by user double-Esc emergency kill switch."
        if st == AgentState.PAUSED:
            return False, "PAUSED due to human takeover. Wait for user to resume (F9)."
        return True, "ok"

    def start_listeners(self) -> None:
        if self._mouse_listener is not None:
            return
        try:
            self._mouse_listener = mouse.Listener(on_move=self._on_mouse_move)
            self._key_listener = keyboard.Listener(on_press=self._on_key_press)
            self._mouse_listener.daemon = True
            self._key_listener.daemon = True
            self._mouse_listener.start()
            self._key_listener.start()
        except Exception:
            # Headless / CI environments without display hooks degrade gracefully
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
        trigger_pause = False
        with self._lock:
            if self._state != AgentState.ACTING or now < self._ai_grace_until:
                return
            if self._expected_pos is not None:
                dist = math.hypot(x - self._expected_pos[0], y - self._expected_pos[1])
                if dist > self.takeover_threshold_px:
                    self._state = AgentState.PAUSED
                    trigger_pause = True
        if trigger_pause and self.on_state_change:
            self.on_state_change(AgentState.PAUSED, "Human moved mouse — AI yielded control (F9 to resume)")

    def _on_key_press(self, key: Any) -> None:
        now = time.monotonic()
        if key == keyboard.Key.esc:
            if (now - self._last_esc_ts) <= 0.45:
                with self._lock:
                    self._state = AgentState.STOPPED
                if self.on_state_change:
                    self.on_state_change(AgentState.STOPPED, "Emergency Stop (Double-Esc)")
            self._last_esc_ts = now
        elif key == keyboard.Key.f9:
            cur = self.state
            if cur == AgentState.PAUSED:
                self.set_state(AgentState.WATCHING, "Resumed via F9")
            elif cur in (AgentState.WATCHING, AgentState.ACTING, AgentState.GUIDING):
                self.set_state(AgentState.PAUSED, "Paused via F9 (press F9 to resume)")


class DesktopActor:
    """Executes normalized tool calls on the OS desktop or visually in dry-run / tutor mode."""

    def __init__(
        self,
        mapper: CoordinateMapper,
        guard: SafetyGuard,
        emit_overlay: Callable[[OverlayEvent], None],
        dry_run: bool = False,
        confirm_sensitive: bool = True,
        confirm_callback: Optional[Callable[[str], bool]] = None,
    ) -> None:
        self.mapper = mapper
        self.guard = guard
        self.emit_overlay = emit_overlay
        self.dry_run = dry_run
        self.confirm_sensitive = confirm_sensitive
        self.confirm_callback = confirm_callback
        self._mouse = mouse.Controller()
        self._kb = keyboard.Controller()

    def execute(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        # Guidance & wait tools remain safe even without touching input devices
        if name in ("point_at", "highlight_box", "clear_annotations"):
            if self.guard.state == AgentState.STOPPED:
                return {"status": "stopped", "reason": "Session stopped"}
            return self._exec_guidance(name, args)

        allowed, reason = self.guard.can_act()
        if not allowed:
            return {"status": "blocked", "reason": reason}

        if self._is_sensitive(name, args) and self.confirm_sensitive:
            summary = f"{name}({args})"
            approved = self.confirm_callback(summary) if self.confirm_callback else False
            if not approved:
                self.guard.set_state(AgentState.PAUSED, f"Blocked sensitive action: {name}")
                self.emit_overlay(OverlayEvent("toast", {"text": f"Safety hold: confirm {name}"}))
                return {
                    "status": "confirmation_required",
                    "reason": f"Sensitive action '{name}' held for human approval.",
                }

        self.guard.set_state(AgentState.ACTING, f"{name}")
        try:
            result = self._dispatch_input(name, args)
            if self.guard.state == AgentState.ACTING:
                self.guard.set_state(AgentState.WATCHING)
            return result
        except Exception as exc:
            if self.guard.state == AgentState.ACTING:
                self.guard.set_state(AgentState.WATCHING)
            return {"status": "error", "error": str(exc)}

    def _is_sensitive(self, name: str, args: dict[str, Any]) -> bool:
        if bool(args.get("sensitive", False)):
            return True
        if name == "hotkey":
            combo = tuple(str(k).lower().strip() for k in args.get("keys", []))
            if combo in DANGEROUS_HOTKEYS:
                return True
        return False

    def _exec_guidance(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "clear_annotations":
            self.emit_overlay(OverlayEvent("clear", {}))
            if self.guard.state == AgentState.GUIDING:
                self.guard.set_state(AgentState.WATCHING)
            return {"status": "ok", "action": "clear_annotations"}

        self.guard.set_state(AgentState.GUIDING, str(args.get("label", "Guiding")))
        if name == "point_at":
            lx, ly = self.mapper.to_monitor_local(args["x"], args["y"])
            label = str(args.get("label", "Click here"))
            self.emit_overlay(OverlayEvent("pointer", {"x": lx, "y": ly, "label": label}))
            return {"status": "ok", "action": "point_at", "x": args["x"], "y": args["y"], "label": label}

        x1, y1 = self.mapper.to_monitor_local(args["x1"], args["y1"])
        x2, y2 = self.mapper.to_monitor_local(args["x2"], args["y2"])
        left, right = min(x1, x2), max(x1, x2)
        top, bottom = min(y1, y2), max(y1, y2)
        label = str(args.get("label", "Look here"))
        self.emit_overlay(
            OverlayEvent(
                "box",
                {"x": left, "y": top, "w": max(16, right - left), "h": max(16, bottom - top), "label": label},
            )
        )
        return {"status": "ok", "action": "highlight_box", "label": label}

    def _move_cursor(self, norm_x: float, norm_y: float) -> tuple[int, int, int, int]:
        sx, sy = self.mapper.to_screen(norm_x, norm_y)
        lx, ly = sx - self.mapper.monitor.left, sy - self.mapper.monitor.top
        if not self.dry_run:
            self.guard.mark_ai_cursor(sx, sy, grace_sec=0.3)
            self._mouse.position = (sx, sy)
            time.sleep(0.02)
        return sx, sy, lx, ly

    def _dispatch_input(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "click":
            sx, sy, lx, ly = self._move_cursor(args["x"], args["y"])
            btn_name = str(args.get("button", "left")).lower()
            clicks = max(1, min(3, int(args.get("clicks", 1))))
            btn = {"left": mouse.Button.left, "right": mouse.Button.right, "middle": mouse.Button.middle}.get(
                btn_name, mouse.Button.left
            )
            tag = args.get("target") or f"{btn_name}×{clicks}"
            self.emit_overlay(OverlayEvent("ripple", {"x": lx, "y": ly, "label": str(tag)}))
            if not self.dry_run:
                self.guard.mark_ai_cursor(sx, sy, grace_sec=0.3)
                self._mouse.click(btn, clicks)
            return {"status": "ok", "dry_run": self.dry_run, "screen_xy": [sx, sy], "clicks": clicks}

        if name == "type_text":
            if "x" in args and "y" in args and args["x"] is not None and args["y"] is not None:
                sx, sy, lx, ly = self._move_cursor(args["x"], args["y"])
                self.emit_overlay(OverlayEvent("ripple", {"x": lx, "y": ly, "label": "focus & type"}))
                if not self.dry_run:
                    self._mouse.click(mouse.Button.left, 1)
                    time.sleep(0.08)
            text = str(args.get("text", ""))
            press_enter = bool(args.get("press_enter", False))
            preview = text if len(text) <= 24 else text[:21] + "..."
            self.emit_overlay(OverlayEvent("toast", {"text": f"Type: {preview}"}))
            if not self.dry_run:
                if not _win32_send_unicode(text):
                    self._kb.type(text)
                if press_enter:
                    time.sleep(0.02)
                    self._kb.tap(keyboard.Key.enter)
            return {"status": "ok", "dry_run": self.dry_run, "typed_chars": len(text)}

        if name == "hotkey":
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
                    self._kb.tap(resolved[-1])
                finally:
                    for rk in reversed(held):
                        self._kb.release(rk)
            return {"status": "ok", "dry_run": self.dry_run, "keys": raw_keys}

        if name == "scroll":
            dx = int(args.get("dx", 0))
            dy = int(args.get("dy", -5))
            if "x" in args and "y" in args and args["x"] is not None and args["y"] is not None:
                _, _, lx, ly = self._move_cursor(args["x"], args["y"])
                self.emit_overlay(OverlayEvent("ripple", {"x": lx, "y": ly, "label": f"scroll {dy}"}))
            if not self.dry_run:
                self._mouse.scroll(dx, dy)
            return {"status": "ok", "dry_run": self.dry_run, "dx": dx, "dy": dy}

        if name == "drag":
            sx1, sy1, lx1, ly1 = self._move_cursor(args["x1"], args["y1"])
            sx2, sy2 = self.mapper.to_screen(args["x2"], args["y2"])
            lx2, ly2 = sx2 - self.mapper.monitor.left, sy2 - self.mapper.monitor.top
            dur = max(100, min(3000, int(args.get("duration_ms", 350)))) / 1000.0
            self.emit_overlay(OverlayEvent("ripple", {"x": lx1, "y": ly1, "label": "drag start"}))
            if not self.dry_run:
                steps = max(8, int(dur * 60))
                self.guard.mark_ai_cursor(sx1, sy1, grace_sec=dur + 0.3)
                self._mouse.press(mouse.Button.left)
                try:
                    for i in range(1, steps + 1):
                        t = i / steps
                        cx = round(sx1 + (sx2 - sx1) * t)
                        cy = round(sy1 + (sy2 - sy1) * t)
                        self.guard.mark_ai_cursor(cx, cy, grace_sec=0.25)
                        self._mouse.position = (cx, cy)
                        time.sleep(dur / steps)
                finally:
                    self._mouse.release(mouse.Button.left)
            self.emit_overlay(OverlayEvent("ripple", {"x": lx2, "y": ly2, "label": "drag end"}))
            return {"status": "ok", "dry_run": self.dry_run, "from": [sx1, sy1], "to": [sx2, sy2]}

        if name == "wait":
            ms = max(50, min(5000, int(args.get("ms", 1000))))
            time.sleep(ms / 1000.0)
            return {"status": "ok", "waited_ms": ms}

        return {"status": "error", "error": f"Unknown tool: {name}"}
