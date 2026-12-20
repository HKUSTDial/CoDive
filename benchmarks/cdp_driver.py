"""Real-Pixel Chrome CDP Driver for Nano-Skydive Benchmarks (works both awake and under Windows Lock Screen).

Connects unmodified `OpenAICompatBrain` + `ToolDispatcher` + `VisualGrounder(crop_zoom)` to a real
`1600x1000` Google Chrome instance via Chrome DevTools Protocol WebSocket (`Page.captureScreenshot` &
`Input.dispatchMouseEvent` / `Input.dispatchKeyEvent`). Zero DOM/selector access is exposed to the agent.
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import math
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any, Callable, Optional

import httpx
import numpy as np
import websockets
from PIL import Image

from nano_skydive.actor import SafetyGuard, _win32_lookup_app_path
from nano_skydive.protocol import CollabMode, MonitorRect, OverlayEvent
from nano_skydive.screen import CoordinateMapper, ScreenStreamer


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


_VK_MAP: dict[str, tuple[str, str, int]] = {
    "enter": ("Enter", "Enter", 13),
    "return": ("Enter", "Enter", 13),
    "esc": ("Escape", "Escape", 27),
    "escape": ("Escape", "Escape", 27),
    "tab": ("Tab", "Tab", 9),
    "space": (" ", "Space", 32),
    "backspace": ("Backspace", "Backspace", 8),
    "delete": ("Delete", "Delete", 46),
    "del": ("Delete", "Delete", 46),
    "up": ("ArrowUp", "ArrowUp", 38),
    "arrowup": ("ArrowUp", "ArrowUp", 38),
    "arrow_up": ("ArrowUp", "ArrowUp", 38),
    "down": ("ArrowDown", "ArrowDown", 40),
    "arrowdown": ("ArrowDown", "ArrowDown", 40),
    "arrow_down": ("ArrowDown", "ArrowDown", 40),
    "left": ("ArrowLeft", "ArrowLeft", 37),
    "arrowleft": ("ArrowLeft", "ArrowLeft", 37),
    "arrow_left": ("ArrowLeft", "ArrowLeft", 37),
    "right": ("ArrowRight", "ArrowRight", 39),
    "arrowright": ("ArrowRight", "ArrowRight", 39),
    "arrow_right": ("ArrowRight", "ArrowRight", 39),
}


def _key_spec(k: str) -> tuple[str, str, int]:
    low = k.lower().strip()
    if low in _VK_MAP:
        return _VK_MAP[low]
    if len(low) == 1 and "a" <= low <= "z":
        up = low.upper()
        return (low, f"Key{up}", ord(up))
    if len(low) == 1 and "0" <= low <= "9":
        return (low, f"Digit{low}", ord(low))
    return (k, k, 0)


class CDPBrowserSession:
    """Manages a dedicated `1600x1000` real Chrome instance and thread-safe synchronous CDP RPCs."""

    def __init__(self, width: int = 1600, height: int = 1000, headless: bool = True) -> None:
        self.width = width
        self.height = height
        self.headless = headless
        self.port = _pick_free_port()
        self.prof_dir = Path(tempfile.mkdtemp(prefix="skydive_cdp_"))
        self.proc: Optional[subprocess.Popen[Any]] = None
        self._loop = asyncio.new_event_loop()
        self._ws: Any = None
        self._msg_id = 0
        self._pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._recv_task: Optional[asyncio.Task[None]] = None
        self._thread = threading.Thread(target=self._run_loop, name="cdp-ws-loop", daemon=True)
        self._ready = threading.Event()

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._ready.set()
        self._loop.run_forever()

    def start(self, initial_url: str = "about:blank") -> None:
        self._thread.start()
        self._ready.wait(timeout=5.0)
        chrome_exe = (
            _win32_lookup_app_path("chrome.exe")
            or _win32_lookup_app_path("msedge.exe")
            or r"C:\Program Files\Google\Chrome\Application\chrome.exe"
        )
        cmd = [
            chrome_exe,
            f"--remote-debugging-port={self.port}",
            f"--user-data-dir={self.prof_dir}",
            f"--window-size={self.width},{self.height}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-popup-blocking",
            "--mute-audio",
            "--lang=zh-CN",
        ]
        if self.headless:
            cmd.append("--headless=new")
        cmd.append(initial_url)
        self.proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)

        # Discover page WebSocket debugger URL
        ws_url = ""
        deadline = time.monotonic() + 12.0
        while time.monotonic() < deadline:
            try:
                r = httpx.get(f"http://127.0.0.1:{self.port}/json/list", timeout=1.5)
                pages = [p for p in r.json() if p.get("type") == "page" and p.get("webSocketDebuggerUrl")]
                if pages:
                    ws_url = pages[0]["webSocketDebuggerUrl"]
                    break
            except Exception:
                pass
            time.sleep(0.2)
        if not ws_url:
            raise RuntimeError("Failed to connect to Chrome CDP endpoint")

        self._call_coro(self._connect_ws(ws_url))
        self.cmd("Page.enable")
        self.cmd(
            "Emulation.setDeviceMetricsOverride",
            {"width": self.width, "height": self.height, "deviceScaleFactor": 1, "mobile": False},
        )
        time.sleep(0.4)

    async def _connect_ws(self, ws_url: str) -> None:
        self._ws = await websockets.connect(ws_url, max_size=32 * 1024 * 1024)
        self._recv_task = asyncio.create_task(self._reader())

    async def _reader(self) -> None:
        try:
            async for raw in self._ws:
                msg = json.loads(raw)
                # Auto-switch if target opens a new tab (e.g. Bilibili clicking video card opens target=_blank!)
                if msg.get("method") == "Target.targetCreated":
                    info = msg.get("params", {}).get("targetInfo", {})
                    if info.get("type") == "page" and info.get("url", "").startswith("http"):
                        asyncio.create_task(self._follow_popup_url(info["url"]))
                mid = msg.get("id")
                if mid is not None and mid in self._pending:
                    fut = self._pending.pop(mid)
                    if not fut.done():
                        fut.set_result(msg)
        except Exception:
            pass

    async def _follow_popup_url(self, url: str) -> None:
        await self._send_cmd("Page.navigate", {"url": url})

    async def _send_cmd(self, method: str, params: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        self._msg_id += 1
        mid = self._msg_id
        fut: asyncio.Future[dict[str, Any]] = self._loop.create_future()
        self._pending[mid] = fut
        await self._ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        resp = await asyncio.wait_for(fut, timeout=15.0)
        return resp.get("result", {})

    def _call_coro(self, coro: Any, timeout: float = 18.0) -> Any:
        fut = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return fut.result(timeout=timeout)

    def cmd(self, method: str, params: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        return self._call_coro(self._send_cmd(method, params))

    def enable_single_tab_navigation(self) -> None:
        """Rewrite target='_blank' links to same-tab navigation so popup video cards render in main viewport."""
        js = """
        window.open = function(url) { if (url) window.location.href = url; return window; };
        document.addEventListener('click', function(e) {
            const a = e.target && e.target.closest ? e.target.closest('a[target="_blank"]') : null;
            if (a) a.removeAttribute('target');
        }, true);
        """
        self.cmd("Page.addScriptToEvaluateOnNewDocument", {"source": js})
        self.eval_js(js)

    def navigate(self, url: str, wait_sec: float = 1.2) -> None:
        self.cmd("Page.navigate", {"url": url})
        time.sleep(wait_sec)
        self.eval_js(
            "window.open = function(u){ if(u) location.href=u; return window; };"
            "document.querySelectorAll('a[target=\"_blank\"]').forEach(a=>a.removeAttribute('target'));"
        )

    def get_title(self) -> str:
        return str(self.eval_js("document.title") or "")

    def get_url(self) -> str:
        return str(self.eval_js("location.href") or "")

    def eval_js(self, expr: str) -> Any:
        try:
            res = self.cmd("Runtime.evaluate", {"expression": expr, "returnByValue": True})
            return res.get("result", {}).get("value")
        except Exception:
            return None

    def capture_pil(self) -> Image.Image:
        res = self.cmd("Page.captureScreenshot", {"format": "jpeg", "quality": 88})
        raw = base64.b64decode(res["data"])
        return Image.open(io.BytesIO(raw)).convert("RGB")

    def close(self) -> None:
        async def _graceful_close() -> None:
            if self._recv_task is not None and not self._recv_task.done():
                self._recv_task.cancel()
            for fut in list(self._pending.values()):
                if not fut.done():
                    fut.cancel()
            self._pending.clear()
            if self._ws is not None:
                try:
                    await self._ws.close()
                except Exception:
                    pass
            cur = asyncio.current_task()
            for task in asyncio.all_tasks():
                if task is not cur and not task.done():
                    task.cancel()

        try:
            self._call_coro(_graceful_close(), timeout=3.0)
        except Exception:
            pass
        try:
            self._loop.call_soon_threadsafe(self._loop.stop)
        except Exception:
            pass
        if self.proc is not None:
            try:
                subprocess.run(["taskkill", "/PID", str(self.proc.pid), "/T", "/F"], capture_output=True, timeout=5.0)
            except Exception:
                pass
        time.sleep(0.20)
        shutil.rmtree(self.prof_dir, ignore_errors=True)


class CDPScreenStreamer(ScreenStreamer):
    """Feeds real `1600x1000` Chrome CDP frames directly into Nano-Skydive's Brain & Crop-Zoom Grounder."""

    def __init__(self, cdp: CDPBrowserSession, max_dim: int = 1600, jpeg_quality: int = 84) -> None:
        self.cdp = cdp
        super().__init__(monitor_index=1, max_dim=max_dim, jpeg_quality=jpeg_quality)

    def probe_monitor(self) -> MonitorRect:
        if hasattr(self, "cdp"):
            self._cached_monitor = MonitorRect(0, 0, self.cdp.width, self.cdp.height)
        else:
            self._cached_monitor = MonitorRect(0, 0, 1600, 1000)
        return self._cached_monitor

    def _grab_pil(self) -> tuple[Image.Image, MonitorRect]:
        rect = MonitorRect(0, 0, self.cdp.width, self.cdp.height)
        self._cached_monitor = rect
        return self.cdp.capture_pil(), rect


class CDPDesktopActor:
    """Dispatches Nano-Skydive's 15 normalized [0..1000] tools onto real Chrome pixels via CDP Input."""

    def __init__(
        self,
        cdp: CDPBrowserSession,
        mapper: CoordinateMapper,
        guard: SafetyGuard,
        emit_overlay: Callable[[OverlayEvent], None],
        collab_mode: CollabMode = CollabMode.ACT,
        thumb_fn: Optional[Callable[[], np.ndarray]] = None,
        on_launch_app: Optional[Callable[[str], tuple[bool, str]]] = None,
    ) -> None:
        self.cdp = cdp
        self.mapper = mapper
        self.guard = guard
        self.emit_overlay = emit_overlay
        self.collab_mode = collab_mode
        self.thumb_fn = thumb_fn
        self.on_launch_app = on_launch_app
        self._last_xy: tuple[int, int] = (800, 500)

    @staticmethod
    def _mod_bits(mods: list[str]) -> int:
        bits = 0
        for m in mods:
            ml = m.lower().strip()
            if ml in ("alt", "option"):
                bits |= 1
            elif ml in ("ctrl", "control"):
                bits |= 2
            elif ml in ("cmd", "win", "meta", "command"):
                bits |= 4
            elif ml == "shift":
                bits |= 8
        return bits

    def execute(self, name: str, args: dict[str, Any], epoch: Optional[int] = None) -> dict[str, Any]:
        act_epoch = self.guard.current_epoch if epoch is None else epoch
        aborted, why = self.guard.should_abort(act_epoch)
        if aborted:
            return {"status": "interrupted", "reason": why}

        if name in ("point_at", "highlight_box", "clear_annotations", "checkpoint_user"):
            return self._exec_guidance(name, args)

        if self.collab_mode == CollabMode.TEACH and name in (
            "click", "long_press", "type_text", "drag", "draw_path", "hotkey", "hold_key", "open_url", "launch_app"
        ):
            tx = args.get("x", args.get("x1", 500))
            ty = args.get("y", args.get("y1", 500))
            lbl = str(args.get("target") or f"Teach: {name}")
            self._exec_guidance("point_at", {"x": tx, "y": ty, "label": lbl})
            return {"status": "guided_only", "mode": "teach", "label": lbl}

        before_thumb = self.thumb_fn() if (self.thumb_fn and name != "wait") else None
        res = self._dispatch(name, args, act_epoch)
        if before_thumb is not None and self.thumb_fn and res.get("status") == "ok":
            time.sleep(0.08)
            after_thumb = self.thumb_fn()
            diff = round(float(np.mean(np.abs(after_thumb - before_thumb))), 2)
            res["pixel_diff"] = diff
            res["verified_change"] = diff >= 0.20
            if not res["verified_change"]:
                res["warning"] = "Screen did not visually change after action; verify target coordinates or focus."
        return res

    def _exec_guidance(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "clear_annotations":
            self.emit_overlay(OverlayEvent("clear", {}))
            return {"status": "ok", "action": "clear_annotations"}
        if name in ("point_at", "checkpoint_user"):
            lx, ly = self.mapper.to_monitor_local(args["x"], args["y"])
            lbl = str(args.get("label", "Click here"))
            self.emit_overlay(OverlayEvent("pointer", {"x": lx, "y": ly, "label": lbl}))
            return {"status": "ok", "action": name, "x": args["x"], "y": args["y"], "label": lbl}
        x1, y1 = self.mapper.to_monitor_local(args["x1"], args["y1"])
        x2, y2 = self.mapper.to_monitor_local(args["x2"], args["y2"])
        l, r, t, b = min(x1, x2), max(x1, x2), min(y1, y2), max(y1, y2)
        lbl = str(args.get("label", "Look here"))
        self.emit_overlay(OverlayEvent("box", {"x": l, "y": t, "w": max(16, r - l), "h": max(16, b - t), "label": lbl}))
        return {"status": "ok", "action": "highlight_box", "label": lbl}

    def _click_px(self, px: int, py: int, clicks: int = 1, button: str = "left", mod_bits: int = 0) -> None:
        self._last_xy = (px, py)
        cdp_btn = {"left": "left", "right": "right", "middle": "middle"}.get(button, "left")
        btn_flag = {"left": 1, "right": 2, "middle": 4}.get(cdp_btn, 1)
        self.cdp.cmd("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": px, "y": py, "modifiers": mod_bits})
        time.sleep(0.03)
        for c in range(1, clicks + 1):
            self.cdp.cmd(
                "Input.dispatchMouseEvent",
                {"type": "mousePressed", "x": px, "y": py, "button": cdp_btn, "buttons": btn_flag, "clickCount": c, "modifiers": mod_bits},
            )
            self.cdp.cmd(
                "Input.dispatchMouseEvent",
                {"type": "mouseReleased", "x": px, "y": py, "button": cdp_btn, "buttons": 0, "clickCount": c, "modifiers": mod_bits},
            )
            if c < clicks:
                time.sleep(0.035)

    def _dispatch(self, name: str, args: dict[str, Any], epoch: int) -> dict[str, Any]:
        if name == "click":
            px, py = self.mapper.to_screen(args["x"], args["y"])
            clicks = max(1, min(5, int(args.get("clicks", 1))))
            btn = str(args.get("button", "left")).lower()
            mods = self._mod_bits([str(m) for m in (args.get("modifiers") or [])])
            self._click_px(px, py, clicks=clicks, button=btn, mod_bits=mods)
            return {"status": "ok", "screen_xy": [px, py], "clicks": clicks}

        if name == "long_press":
            px, py = self.mapper.to_screen(args["x"], args["y"])
            self._last_xy = (px, py)
            dur_ms = max(200, min(10000, int(args.get("duration_ms", args.get("ms", 3100)))))
            btn = str(args.get("button", "left")).lower()
            cdp_btn = {"left": "left", "right": "right", "middle": "middle"}.get(btn, "left")
            self.cdp.cmd("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": px, "y": py})
            time.sleep(0.04)
            self.cdp.cmd("Input.dispatchMouseEvent", {"type": "mousePressed", "x": px, "y": py, "button": cdp_btn, "buttons": 1, "clickCount": 1})
            try:
                deadline = time.monotonic() + dur_ms / 1000.0
                while time.monotonic() < deadline:
                    if self.guard.should_abort(epoch)[0]:
                        return {"status": "interrupted", "reason": "Aborted mid long_press"}
                    time.sleep(min(0.04, max(0.0, deadline - time.monotonic())))
            finally:
                self.cdp.cmd("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": px, "y": py, "button": cdp_btn, "buttons": 0, "clickCount": 1})
            return {"status": "ok", "screen_xy": [px, py], "held_ms": dur_ms}

        if name == "drag":
            x1 = args.get("x1", args.get("from_x", args.get("start_x")))
            y1 = args.get("y1", args.get("from_y", args.get("start_y")))
            x2 = args.get("x2", args.get("to_x", args.get("end_x")))
            y2 = args.get("y2", args.get("to_y", args.get("end_y")))
            if None in (x1, y1, x2, y2):
                return {"status": "error", "error": "drag requires x1, y1, x2, y2"}
            sx1, sy1 = self.mapper.to_screen(float(x1), float(y1))
            sx2, sy2 = self.mapper.to_screen(float(x2), float(y2))
            dur = max(120, min(3000, int(args.get("duration_ms", 400)))) / 1000.0
            steps = max(12, int(dur * 45))
            self.cdp.cmd("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": sx1, "y": sy1})
            time.sleep(0.06)
            self.cdp.cmd("Input.dispatchMouseEvent", {"type": "mousePressed", "x": sx1, "y": sy1, "button": "left", "buttons": 1, "clickCount": 1})
            try:
                for i in range(1, steps + 1):
                    if self.guard.should_abort(epoch)[0]:
                        return {"status": "interrupted"}
                    t = i / steps
                    cx, cy = round(sx1 + (sx2 - sx1) * t), round(sy1 + (sy2 - sy1) * t)
                    self.cdp.cmd("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": cx, "y": cy, "button": "left", "buttons": 1})
                    time.sleep(dur / steps)
            finally:
                self.cdp.cmd("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": sx2, "y": sy2, "button": "left", "buttons": 0, "clickCount": 1})
            self._last_xy = (sx2, sy2)
            return {"status": "ok", "from": [sx1, sy1], "to": [sx2, sy2]}

        if name == "draw_path":
            raw_pts = args.get("points") or []
            pts: list[tuple[float, float]] = []
            for pt in raw_pts:
                if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                    pts.append((float(pt[0]), float(pt[1])))
                elif isinstance(pt, dict) and "x" in pt and "y" in pt:
                    pts.append((float(pt["x"]), float(pt["y"])))
            if len(pts) < 2:
                return {"status": "error", "error": "draw_path requires >= 2 points"}
            if bool(args.get("closed", False)) and pts[0] != pts[-1]:
                pts.append(pts[0])
            spts = [self.mapper.to_screen(nx, ny) for nx, ny in pts]
            self.cdp.cmd("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": spts[0][0], "y": spts[0][1]})
            time.sleep(0.03)
            self.cdp.cmd("Input.dispatchMouseEvent", {"type": "mousePressed", "x": spts[0][0], "y": spts[0][1], "button": "left", "buttons": 1, "clickCount": 1})
            try:
                for i in range(len(spts) - 1):
                    ax, ay = spts[i]
                    bx, by = spts[i + 1]
                    sub = max(6, int(math.hypot(bx - ax, by - ay) / 18))
                    for s in range(1, sub + 1):
                        if self.guard.should_abort(epoch)[0]:
                            return {"status": "interrupted"}
                        t = s / sub
                        cx, cy = round(ax + (bx - ax) * t), round(ay + (by - ay) * t)
                        self.cdp.cmd("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": cx, "y": cy, "button": "left", "buttons": 1})
                        time.sleep(0.006)
            finally:
                self.cdp.cmd("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": spts[-1][0], "y": spts[-1][1], "button": "left", "buttons": 0, "clickCount": 1})
            return {"status": "ok", "vertices": len(pts)}

        if name == "scroll":
            dx, dy = int(args.get("dx", 0)), int(args.get("dy", -6))
            if args.get("x") is not None and args.get("y") is not None:
                px, py = self.mapper.to_screen(args["x"], args["y"])
                self._last_xy = (px, py)
            else:
                px, py = self._last_xy
            self.cdp.cmd("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": px, "y": py})
            self.cdp.cmd("Input.dispatchMouseEvent", {"type": "mouseWheel", "x": px, "y": py, "deltaX": dx * 100, "deltaY": -dy * 115})
            time.sleep(0.25)
            return {"status": "ok", "dx": dx, "dy": dy}

        if name == "type_text":
            if args.get("x") is not None and args.get("y") is not None:
                px, py = self.mapper.to_screen(args["x"], args["y"])
                self._click_px(px, py, clicks=1)
                time.sleep(0.08)
            if bool(args.get("clear_first", False)):
                self.cdp.eval_js("document.execCommand && document.execCommand('selectAll');")
                self._tap_key("backspace")
                time.sleep(0.03)
            raw_txt = str(args.get("text", "")).replace("\r\n", "\n").replace("\r", "\n")
            if raw_txt:
                self.cdp.cmd("Input.insertText", {"text": raw_txt})
            if bool(args.get("press_enter", False)):
                time.sleep(0.06)
                self._tap_key("enter")
            return {"status": "ok", "typed_chars": len(raw_txt)}

        if name == "hotkey":
            keys = [str(k).lower().strip() for k in (args.get("keys") or []) if str(k).strip()]
            if not keys:
                return {"status": "error", "error": "Empty keys"}
            mods = [k for k in keys[:-1] if k in ("ctrl", "control", "alt", "option", "shift", "cmd", "win", "meta")]
            mbits = self._mod_bits(mods)
            last = keys[-1]
            # Handle common editing shortcuts cleanly in Chromium headless too
            if mbits == 2 and last == "a":
                self.cdp.eval_js("document.execCommand && document.execCommand('selectAll');")
            self._tap_key(last, mod_bits=mbits)
            return {"status": "ok", "keys": keys}

        if name == "hold_key":
            raw_k = args.get("keys") or ([args["key"]] if args.get("key") else [])
            keys = [str(k).lower().strip() for k in raw_k if str(k).strip()]
            if not keys:
                return {"status": "error", "error": "hold_key requires keys"}
            dur_ms = max(60, min(6000, int(args.get("duration_ms", args.get("ms", 500)))))
            specs = [_key_spec(k) for k in keys]
            for k_val, code_val, vk in specs:
                self.cdp.cmd("Input.dispatchKeyEvent", {"type": "keyDown", "key": k_val, "code": code_val, "windowsVirtualKeyCode": vk})
            try:
                deadline = time.monotonic() + dur_ms / 1000.0
                while time.monotonic() < deadline:
                    if self.guard.should_abort(epoch)[0]:
                        return {"status": "interrupted"}
                    time.sleep(min(0.04, max(0.0, deadline - time.monotonic())))
            finally:
                for k_val, code_val, vk in reversed(specs):
                    self.cdp.cmd("Input.dispatchKeyEvent", {"type": "keyUp", "key": k_val, "code": code_val, "windowsVirtualKeyCode": vk})
            return {"status": "ok", "keys": keys, "held_ms": dur_ms}

        if name == "wait":
            ms = max(50, min(5000, int(args.get("ms", 800))))
            time.sleep(ms / 1000.0)
            return {"status": "ok", "waited_ms": ms}

        if name == "open_url":
            raw = str(args.get("url", "")).strip()
            if not raw:
                return {"status": "error", "error": "Empty url"}
            if raw.startswith(("http://", "https://", "file://")):
                final = raw
            elif "." in raw and " " not in raw:
                final = f"https://{raw}"
            else:
                final = f"https://www.bing.com/search?q={urllib.parse.quote_plus(raw)}"
            self.cdp.navigate(final, wait_sec=1.5)
            return {"status": "ok", "url": final}

        if name == "launch_app":
            app_name = str(args.get("app", "")).strip()
            if self.on_launch_app is not None:
                ok, info = self.on_launch_app(app_name)
                return {"status": "ok", "app": app_name, "launched": info} if ok else {"status": "error", "error": info}
            return {"status": "error", "error": f"launch_app handler not bound for {app_name}"}

        if name == "mobile_nav":
            btn = str(args.get("button", "home")).lower().strip()
            self.cdp.eval_js(f"window.dispatchEvent(new CustomEvent('android_nav', {{detail: {json.dumps(btn)}}}));")
            if btn == "back":
                self.cdp.eval_js("if (window.__onAndroidBack) window.__onAndroidBack();")
            elif btn == "home":
                self.cdp.eval_js("if (window.__onAndroidHome) window.__onAndroidHome();")
            return {"status": "ok", "button": btn}

        return {"status": "error", "error": f"Unknown tool: {name}"}

    def _tap_key(self, k: str, mod_bits: int = 0) -> None:
        k_val, code_val, vk = _key_spec(k)
        self.cdp.cmd("Input.dispatchKeyEvent", {"type": "keyDown", "key": k_val, "code": code_val, "windowsVirtualKeyCode": vk, "modifiers": mod_bits})
        time.sleep(0.015)
        self.cdp.cmd("Input.dispatchKeyEvent", {"type": "keyUp", "key": k_val, "code": code_val, "windowsVirtualKeyCode": vk, "modifiers": mod_bits})
