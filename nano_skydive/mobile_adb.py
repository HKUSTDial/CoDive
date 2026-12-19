"""Android USB & Wireless ADB High-Speed Node (Streamer + Normalized 0..1000 Touch/CJK Actor).

Allows Nano-Skydive (`Dive`) and the human partner to inspect and operate a physical Android phone
with full `VisualGrounder(crop_zoom)` precision, CJK clipboard input, natural gestures, and 0% coordinate drift.
"""

from __future__ import annotations

import base64
import io
import math
import os
import shlex
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

import numpy as np
from PIL import Image, ImageDraw

from .actor import SafetyGuard
from .protocol import AgentState, CollabMode, MonitorRect, OverlayEvent, ScreenFrame
from .screen import NORM_SCALE, CoordinateMapper

_CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0

ANDROID_APP_PACKAGES: dict[str, str] = {
    "wechat": "com.tencent.mm",
    "weixin": "com.tencent.mm",
    "微信": "com.tencent.mm",
    "qq": "com.tencent.mobileqq",
    "bilibili": "tv.danmaku.bili",
    "b站": "tv.danmaku.bili",
    "哔哩哔哩": "tv.danmaku.bili",
    "douyin": "com.ss.android.ugc.aweme",
    "抖音": "com.ss.android.ugc.aweme",
    "tiktok": "com.zhiliaoapp.musically",
    "xiaohongshu": "com.xingin.xhs",
    "xhs": "com.xingin.xhs",
    "小红书": "com.xingin.xhs",
    "taobao": "com.taobao.taobao",
    "淘宝": "com.taobao.taobao",
    "alipay": "com.eg.android.AlipayGphone",
    "支付宝": "com.eg.android.AlipayGphone",
    "dingtalk": "com.alibaba.android.rimet",
    "钉钉": "com.alibaba.android.rimet",
    "feishu": "com.ss.android.lark",
    "lark": "com.ss.android.lark",
    "飞书": "com.ss.android.lark",
    "weibo": "com.sina.weibo",
    "微博": "com.sina.weibo",
    "zhihu": "com.zhihu.android",
    "知乎": "com.zhihu.android",
    "meituan": "com.sankuai.meituan",
    "美团": "com.sankuai.meituan",
    "gaode": "com.autonavi.minimap",
    "高德地图": "com.autonavi.minimap",
    "chrome": "com.android.chrome",
    "谷歌浏览器": "com.android.chrome",
    "settings": "com.android.settings",
    "设置": "com.android.settings",
    "系统设置": "com.android.settings",
    "camera": "com.android.camera",
    "相机": "com.android.camera",
    "gallery": "com.android.gallery3d",
    "相册": "com.android.gallery3d",
    "calculator": "com.android.calculator2",
    "calc": "com.android.calculator2",
    "计算器": "com.android.calculator2",
    "calendar": "com.android.calendar",
    "日历": "com.android.calendar",
    "clock": "com.android.deskclock",
    "闹钟": "com.android.deskclock",
}

ANDROID_KEYEVENTS: dict[str, int] = {
    "home": 3,
    "back": 4,
    "call": 5,
    "endcall": 6,
    "up": 19,
    "arrowup": 19,
    "down": 20,
    "arrowdown": 20,
    "left": 21,
    "arrowleft": 21,
    "right": 22,
    "arrowright": 22,
    "center": 23,
    "volume_up": 24,
    "volumeup": 24,
    "volume_down": 25,
    "volumedown": 25,
    "power": 26,
    "camera": 27,
    "tab": 61,
    "space": 62,
    "enter": 66,
    "return": 66,
    "backspace": 67,
    "del": 67,
    "delete": 112,
    "esc": 111,
    "escape": 111,
    "menu": 82,
    "recents": 187,
    "recent": 187,
    "app_switch": 187,
    "wake": 224,
    "wakeup": 224,
    "sleep": 223,
    "cut": 277,
    "copy": 278,
    "paste": 279,
}


@dataclass(frozen=True)
class ADBDeviceInfo:
    serial: str
    state: str
    model: str = "Android"
    product: str = ""


def find_adb_binary() -> Optional[str]:
    """Locate `adb` executable across PATH and standard Android SDK locations."""
    env_adb = os.getenv("NANO_SKYDIVE_ADB_PATH", "").strip()
    if env_adb and os.path.isfile(env_adb):
        return env_adb
    which_adb = shutil.which("adb")
    if which_adb:
        return which_adb
    candidates: list[Path] = []
    if sys.platform == "win32":
        local_app = os.getenv("LOCALAPPDATA", "")
        if local_app:
            candidates.append(Path(local_app) / "Android" / "Sdk" / "platform-tools" / "adb.exe")
        user_prof = os.getenv("USERPROFILE", "")
        if user_prof:
            candidates.append(Path(user_prof) / "AppData" / "Local" / "Android" / "Sdk" / "platform-tools" / "adb.exe")
    else:
        home = Path.home()
        candidates.extend([
            home / "Library" / "Android" / "sdk" / "platform-tools" / "adb",
            home / "Android" / "Sdk" / "platform-tools" / "adb",
        ])
    for cand in candidates:
        if cand.is_file():
            return str(cand)
    return None


def parse_adb_devices_output(stdout: str) -> list[ADBDeviceInfo]:
    """Parse `adb devices -l` output into online `ADBDeviceInfo` records."""
    devices: list[ADBDeviceInfo] = []
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("List of devices") or line.startswith("*"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        serial, state = parts[0], parts[1]
        if state != "device":
            continue
        meta: dict[str, str] = {}
        for tok in parts[2:]:
            if ":" in tok:
                k, v = tok.split(":", 1)
                meta[k] = v
        devices.append(
            ADBDeviceInfo(
                serial=serial,
                state=state,
                model=meta.get("model", "Android").replace("_", " "),
                product=meta.get("product", ""),
            )
        )
    return devices


def list_adb_devices(adb_bin: Optional[str] = None) -> list[ADBDeviceInfo]:
    adb = adb_bin or find_adb_binary()
    if not adb:
        return []
    try:
        proc = subprocess.run(
            [adb, "devices", "-l"],
            capture_output=True,
            text=True,
            timeout=4.0,
            creationflags=_CREATE_NO_WINDOW,
        )
        return parse_adb_devices_output(proc.stdout or "")
    except Exception:
        return []


def connect_wireless_adb(host_port: str, adb_bin: Optional[str] = None) -> tuple[bool, str]:
    """Connect to an Android phone over Wi-Fi (`adb connect <ip>:<port>`)."""
    adb = adb_bin or find_adb_binary()
    if not adb:
        return False, "ADB binary not found on PC."
    target = host_port.strip()
    if not target:
        return False, "Empty host:port"
    if ":" not in target:
        target = f"{target}:5555"
    try:
        proc = subprocess.run(
            [adb, "connect", target],
            capture_output=True,
            text=True,
            timeout=6.0,
            creationflags=_CREATE_NO_WINDOW,
        )
        out = ((proc.stdout or "") + " " + (proc.stderr or "")).strip()
        ok = "connected to" in out.lower() or "already connected" in out.lower()
        return ok, out or ("Connected" if ok else "Connection failed")
    except Exception as exc:
        return False, f"Wireless ADB connect error: {exc}"


def format_adb_ascii_text(text: str) -> str:
    """Escape printable ASCII string for `adb shell input text`."""
    out: list[str] = []
    for ch in text:
        if ch == " ":
            out.append("%s")
        elif ch in ('"', "'", "\\", "(", ")", "<", ">", "|", ";", "&", "*", "$", "`", "!", "?"):
            out.append("\\" + ch)
        else:
            out.append(ch)
    return "".join(out)


class ADBAndroidStreamer:
    """`ScreenStreamer`-compatible Android frame grabber supporting `crop_zoom` System-2 grounding."""

    def __init__(
        self,
        serial: str,
        adb_bin: Optional[str] = None,
        max_dim: int = 1280,
        jpeg_quality: int = 78,
        diff_threshold: float = 2.0,
        heartbeat_sec: float = 4.0,
        runner: Optional[Callable[[list[str], float], bytes]] = None,
    ) -> None:
        self.serial = serial
        self.adb_bin = adb_bin or find_adb_binary() or "adb"
        self.max_dim = max_dim
        self.jpeg_quality = jpeg_quality
        self.diff_threshold = diff_threshold
        self.heartbeat_sec = heartbeat_sec
        self._runner = runner
        self._lock = threading.Lock()
        self._prev_thumb: Optional[np.ndarray] = None
        self._last_emit_ts: float = 0.0
        self._cached_pil: Optional[Image.Image] = None
        self._cached_ts: float = 0.0
        self._cached_monitor = MonitorRect(0, 0, 1080, 2400)

    @property
    def monitor_rect(self) -> MonitorRect:
        return self._cached_monitor

    def _exec_bytes(self, args: list[str], timeout: float = 4.5) -> bytes:
        cmd = [self.adb_bin, "-s", self.serial, *args]
        if self._runner is not None:
            return self._runner(cmd, timeout)
        proc = subprocess.run(
            cmd,
            capture_output=True,
            timeout=timeout,
            creationflags=_CREATE_NO_WINDOW,
        )
        if proc.returncode != 0:
            raise RuntimeError((proc.stderr or b"").decode("utf-8", errors="ignore").strip() or "adb screencap failed")
        return proc.stdout

    def _grab_pil(self, max_cache_age: float = 0.08) -> tuple[Image.Image, MonitorRect]:
        now = time.monotonic()
        with self._lock:
            if self._cached_pil is not None and (now - self._cached_ts) <= max_cache_age:
                return self._cached_pil.copy(), self._cached_monitor
        try:
            png_bytes = self._exec_bytes(["exec-out", "screencap", "-p"], timeout=4.5)
            img = Image.open(io.BytesIO(png_bytes)).convert("RGB")
            rect = MonitorRect(0, 0, img.width, img.height)
            with self._lock:
                self._cached_pil = img
                self._cached_ts = time.monotonic()
                self._cached_monitor = rect
            return img.copy(), rect
        except Exception:
            with self._lock:
                if self._cached_pil is not None:
                    return self._cached_pil.copy(), self._cached_monitor
                rect = self._cached_monitor
            fallback = Image.new("RGB", (rect.width, rect.height), (15, 23, 42))
            draw = ImageDraw.Draw(fallback)
            draw.text((40, 80), f"Android ({self.serial}) Screen Offline / Locked", fill=(148, 163, 184))
            return fallback, rect

    def capture_stream_frame(self, force: bool = False) -> Optional[ScreenFrame]:
        now = time.monotonic()
        img, rect = self._grab_pil(max_cache_age=0.0 if force else 0.07)
        thumb = np.asarray(img.resize((36, 64), Image.Resampling.BILINEAR), dtype=np.float32)
        diff_score = 100.0 if self._prev_thumb is None else float(np.mean(np.abs(thumb - self._prev_thumb)))
        heartbeat_due = (now - self._last_emit_ts) >= self.heartbeat_sec
        if not force and not heartbeat_due and diff_score < self.diff_threshold:
            return None
        self._prev_thumb = thumb
        self._last_emit_ts = now

        w, h = img.size
        scale = min(1.0, self.max_dim / float(max(w, h)))
        if scale < 1.0:
            w, h = max(1, round(w * scale)), max(1, round(h * scale))
            img = img.resize((w, h), Image.Resampling.BILINEAR)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=self.jpeg_quality, optimize=False)
        return ScreenFrame(
            jpeg_bytes=buf.getvalue(),
            width=w,
            height=h,
            monitor=rect,
            timestamp=now,
            diff_score=round(diff_score, 2),
        )

    def quick_thumb(self) -> np.ndarray:
        img, _ = self._grab_pil(max_cache_age=0.02)
        return np.asarray(img.resize((36, 64), Image.Resampling.BILINEAR), dtype=np.float32)

    def capture_high_res(self, max_dim: int = 1920, quality: int = 88) -> ScreenFrame:
        img, rect = self._grab_pil(max_cache_age=0.04)
        w, h = img.size
        scale = min(1.0, max_dim / float(max(w, h)))
        if scale < 1.0:
            w, h = max(1, round(w * scale)), max(1, round(h * scale))
            img = img.resize((w, h), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality)
        return ScreenFrame(
            jpeg_bytes=buf.getvalue(),
            width=w,
            height=h,
            monitor=rect,
            timestamp=time.monotonic(),
            diff_score=100.0,
        )

    def capture_crop_zoom(
        self, center_x: float, center_y: float, half_span: float = 180.0, quality: int = 92
    ) -> tuple[bytes, float, float, float, float]:
        img, _ = self._grab_pil(max_cache_age=0.06)
        w, h = img.size
        span = max(80.0, min(500.0, half_span * 2.0))
        cx = max(0.0, min(NORM_SCALE, float(center_x)))
        cy = max(0.0, min(NORM_SCALE, float(center_y)))
        x0 = max(0.0, min(NORM_SCALE - span, cx - span / 2.0))
        y0 = max(0.0, min(NORM_SCALE - span, cy - span / 2.0))
        x1 = min(NORM_SCALE, x0 + span)
        y1 = min(NORM_SCALE, y0 + span)

        px0, py0 = round((x0 / NORM_SCALE) * w), round((y0 / NORM_SCALE) * h)
        px1, py1 = max(px0 + 16, round((x1 / NORM_SCALE) * w)), max(py0 + 16, round((y1 / NORM_SCALE) * h))
        patch = img.crop((px0, py0, px1, py1))
        if patch.width < 560:
            up = 560.0 / float(max(1, patch.width))
            patch = patch.resize((round(patch.width * up), round(patch.height * up)), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        patch.save(buf, format="JPEG", quality=quality)
        return buf.getvalue(), x0, y0, x1, y1


class ADBAndroidActor:
    """Executes normalized 0..1000 touch, swipe, CJK text, app launch, and nav tools on Android via ADB."""

    def __init__(
        self,
        serial: str,
        streamer: ADBAndroidStreamer,
        guard: SafetyGuard,
        emit_overlay: Callable[[OverlayEvent], None],
        adb_bin: Optional[str] = None,
        dry_run: bool = False,
        verify_execution: bool = True,
        shell_runner: Optional[Callable[[str, float], tuple[int, str]]] = None,
    ) -> None:
        self.serial = serial
        self.streamer = streamer
        self.guard = guard
        self.emit_overlay = emit_overlay
        self.adb_bin = adb_bin or streamer.adb_bin
        self.dry_run = dry_run
        self.verify_execution = verify_execution
        self._shell_runner = shell_runner
        self.mapper = CoordinateMapper(streamer.monitor_rect)
        self.collab_mode = CollabMode.AUTO

    def _sync_mapper(self) -> None:
        self.mapper.update_monitor(self.streamer.monitor_rect)

    def _shell(self, shell_cmd: str, timeout: float = 5.0) -> tuple[int, str]:
        if self._shell_runner is not None:
            return self._shell_runner(shell_cmd, timeout)
        proc = subprocess.run(
            [self.adb_bin, "-s", self.serial, "shell", shell_cmd],
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=_CREATE_NO_WINDOW,
        )
        out = ((proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")).strip()
        return proc.returncode, out

    def set_clipboard(self, text: str) -> bool:
        code, _ = self._shell(f"cmd clipboard set-text {shlex.quote(text)}")
        return code == 0

    def get_clipboard(self) -> str:
        code, out = self._shell("cmd clipboard get-text")
        return out.strip() if code == 0 else ""

    def execute(self, name: str, args: dict[str, Any], epoch: Optional[int] = None) -> dict[str, Any]:
        act_epoch = self.guard.current_epoch if epoch is None else epoch
        self._sync_mapper()

        if name in ("point_at", "highlight_box", "clear_annotations", "checkpoint_user"):
            if self.guard.state == AgentState.STOPPED:
                return {"status": "stopped", "device": "phone"}
            self.emit_overlay(OverlayEvent("phone_guidance", {"tool": name, "args": dict(args)}))
            return {"status": "ok", "device": "phone", "action": name}

        aborted, reason = self.guard.should_abort(act_epoch)
        if aborted:
            return {"status": "blocked", "device": "phone", "reason": reason}

        if self.collab_mode == CollabMode.TEACH and name in (
            "click", "long_press", "type_text", "drag", "draw_path", "hotkey", "mobile_nav", "open_url", "launch_app"
        ):
            lbl = str(args.get("target") or f"Teach (Phone): {name}")
            self.emit_overlay(OverlayEvent("phone_guidance", {"tool": "point_at", "args": {"x": args.get("x", 500), "y": args.get("y", 500), "label": lbl}}))
            return {"status": "guided_only", "device": "phone", "mode": "teach", "label": lbl}

        before_thumb = None
        if self.verify_execution and not self.dry_run and name != "wait":
            try:
                before_thumb = self.streamer.quick_thumb()
            except Exception:
                before_thumb = None

        self.guard.set_state(AgentState.ACTING, f"📱 {name}")
        try:
            res = self._dispatch(name, args, act_epoch)
            res["device"] = "phone"
            if self.guard.state == AgentState.ACTING:
                self.guard.set_state(AgentState.WATCHING)
            if before_thumb is not None and res.get("status") == "ok":
                time.sleep(0.14)
                try:
                    after_thumb = self.streamer.quick_thumb()
                    diff = round(float(np.mean(np.abs(after_thumb - before_thumb))), 2)
                    res["pixel_diff"] = diff
                    res["verified_change"] = diff >= 0.30
                except Exception:
                    pass
            return res
        except Exception as exc:
            if self.guard.state == AgentState.ACTING:
                self.guard.set_state(AgentState.WATCHING)
            return {"status": "error", "device": "phone", "error": str(exc)}

    def _dispatch(self, name: str, args: dict[str, Any], epoch: int) -> dict[str, Any]:
        if name == "click":
            px, py = self.mapper.to_screen(args["x"], args["y"])
            clicks = max(1, min(3, int(args.get("clicks", 1))))
            self.emit_overlay(OverlayEvent("phone_ripple", {"x": float(args["x"]), "y": float(args["y"]), "label": str(args.get("target", "tap"))}))
            if not self.dry_run:
                if clicks == 1:
                    self._shell(f"input tap {px} {py}")
                else:
                    taps = " && sleep 0.05 && ".join(f"input tap {px} {py}" for _ in range(clicks))
                    self._shell(taps)
            return {"status": "ok", "dry_run": self.dry_run, "screen_xy": [px, py], "clicks": clicks}

        if name == "long_press":
            px, py = self.mapper.to_screen(args["x"], args["y"])
            dur_ms = max(250, min(8000, int(args.get("duration_ms", 1200))))
            self.emit_overlay(OverlayEvent("phone_ripple", {"x": float(args["x"]), "y": float(args["y"]), "label": f"hold {dur_ms}ms"}))
            if not self.dry_run:
                self._shell(f"input swipe {px} {py} {px} {py} {dur_ms}", timeout=max(5.0, dur_ms / 1000.0 + 3.0))
            return {"status": "ok", "dry_run": self.dry_run, "screen_xy": [px, py], "held_ms": dur_ms}

        if name == "drag":
            x1 = args.get("x1", args.get("from_x", args.get("start_x")))
            y1 = args.get("y1", args.get("from_y", args.get("start_y")))
            x2 = args.get("x2", args.get("to_x", args.get("end_x")))
            y2 = args.get("y2", args.get("to_y", args.get("end_y")))
            if None in (x1, y1, x2, y2):
                return {"status": "error", "error": "drag requires x1, y1, x2, y2"}
            px1, py1 = self.mapper.to_screen(float(x1), float(y1))
            px2, py2 = self.mapper.to_screen(float(x2), float(y2))
            dur_ms = max(120, min(4000, int(args.get("duration_ms", 340))))
            self.emit_overlay(OverlayEvent("phone_ripple", {"x": float(x2), "y": float(y2), "label": "swipe"}))
            if not self.dry_run:
                self._shell(f"input swipe {px1} {py1} {px2} {py2} {dur_ms}", timeout=max(5.0, dur_ms / 1000.0 + 2.5))
            return {"status": "ok", "dry_run": self.dry_run, "from": [px1, py1], "to": [px2, py2]}

        if name == "draw_path":
            raw_pts = args.get("points") or []
            pts: list[tuple[int, int]] = []
            for pt in raw_pts:
                if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                    pts.append(self.mapper.to_screen(float(pt[0]), float(pt[1])))
                elif isinstance(pt, dict) and "x" in pt and "y" in pt:
                    pts.append(self.mapper.to_screen(float(pt["x"]), float(pt["y"])))
            if len(pts) < 2:
                return {"status": "error", "error": "draw_path requires at least 2 points"}
            if bool(args.get("closed", False)) and pts[0] != pts[-1]:
                pts.append(pts[0])
            dur_ms = max(180, min(5000, int(args.get("duration_ms", len(pts) * 150))))
            if not self.dry_run:
                cmds = [f"input motionevent DOWN {pts[0][0]} {pts[0][1]}"]
                for i in range(len(pts) - 1):
                    ax, ay = pts[i]
                    bx, by = pts[i + 1]
                    steps = max(2, min(8, int(math.hypot(bx - ax, by - ay) // 45) + 1))
                    for s in range(1, steps + 1):
                        mx, my = round(ax + (bx - ax) * (s / steps)), round(ay + (by - ay) * (s / steps))
                        cmds.append(f"input motionevent MOVE {mx} {my}")
                cmds.append(f"input motionevent UP {pts[-1][0]} {pts[-1][1]}")
                rc, _ = self._shell(" && ".join(cmds), timeout=8.0)
                if rc != 0:
                    seg_dur = max(80, dur_ms // max(1, len(pts) - 1))
                    for i in range(len(pts) - 1):
                        self._shell(f"input swipe {pts[i][0]} {pts[i][1]} {pts[i + 1][0]} {pts[i + 1][1]} {seg_dur}")
            return {"status": "ok", "dry_run": self.dry_run, "vertices": len(pts)}

        if name == "scroll":
            nx = float(args.get("x", 500.0))
            ny = float(args.get("y", 550.0))
            dy = int(args.get("dy", -5))
            dx = int(args.get("dx", 0))
            span_y = min(320.0, max(140.0, abs(dy) * 42.0))
            if dy != 0:
                # Negative dy = scroll down page -> finger swipes UP from lower y to higher y
                y_start = min(920.0, ny + span_y * 0.5) if dy < 0 else max(120.0, ny - span_y * 0.5)
                y_end = max(120.0, ny - span_y * 0.5) if dy < 0 else min(920.0, ny + span_y * 0.5)
                x_start, x_end = nx, nx
            else:
                span_x = min(340.0, max(160.0, abs(dx) * 45.0))
                x_start = min(900.0, nx + span_x * 0.5) if dx < 0 else max(100.0, nx - span_x * 0.5)
                x_end = max(100.0, nx - span_x * 0.5) if dx < 0 else min(900.0, nx + span_x * 0.5)
                y_start, y_end = ny, ny
            px1, py1 = self.mapper.to_screen(x_start, y_start)
            px2, py2 = self.mapper.to_screen(x_end, y_end)
            if not self.dry_run:
                self._shell(f"input swipe {px1} {py1} {px2} {py2} 260")
            return {"status": "ok", "dry_run": self.dry_run, "swipe": [[px1, py1], [px2, py2]]}

        if name == "type_text":
            if args.get("x") is not None and args.get("y") is not None:
                px, py = self.mapper.to_screen(float(args["x"]), float(args["y"]))
                self.emit_overlay(OverlayEvent("phone_ripple", {"x": float(args["x"]), "y": float(args["y"]), "label": "focus & type"}))
                if not self.dry_run:
                    self._shell(f"input tap {px} {py}")
                    time.sleep(0.14)
            text = str(args.get("text", ""))
            clear_first = bool(args.get("clear_first", False))
            press_enter = bool(args.get("press_enter", False))
            if not self.dry_run:
                if clear_first:
                    rc, _ = self._shell("input keycombination 113 29 && input keyevent 67")
                    if rc != 0:
                        self._shell("input keyevent 123 && " + " && ".join(["input keyevent 67"] * 18))
                is_pure_ascii = all(32 <= ord(c) <= 126 for c in text)
                if text:
                    if is_pure_ascii:
                        self._shell(f"input text {format_adb_ascii_text(text)}")
                    else:
                        # Unicode / Chinese CJK input via Android Clipboard Paste + ADBKeyboard fallback
                        rc, _ = self._shell(f"cmd clipboard set-text {shlex.quote(text)} && input keyevent 279")
                        if rc != 0:
                            b64 = base64.b64encode(text.encode("utf-8")).decode("ascii")
                            self._shell(f"am broadcast -a ADB_INPUT_B64 --es msg {shlex.quote(b64)}")
                if press_enter:
                    self._shell("input keyevent 66")
            return {"status": "ok", "dry_run": self.dry_run, "typed_chars": len(text)}

        if name in ("mobile_nav", "hotkey", "hold_key"):
            if name == "mobile_nav":
                btn = str(args.get("button", "home")).lower().strip()
            else:
                keys = [str(k).lower().strip() for k in (args.get("keys") or []) if str(k).strip()]
                btn = "+".join(keys) if len(keys) > 1 else (keys[0] if keys else "enter")
            if not self.dry_run:
                if btn in ("notifications", "notification", "通知栏"):
                    self._shell("cmd statusbar expand-notifications")
                elif btn in ("ctrl+v", "cmd+v"):
                    self._shell("input keyevent 279")
                elif btn in ("ctrl+c", "cmd+c"):
                    self._shell("input keyevent 278")
                elif btn in ("ctrl+a", "cmd+a"):
                    self._shell("input keycombination 113 29")
                else:
                    kc = ANDROID_KEYEVENTS.get(btn, ANDROID_KEYEVENTS.get(btn.split("+")[-1], 66))
                    self._shell(f"input keyevent {kc}")
            return {"status": "ok", "dry_run": self.dry_run, "button": btn}

        if name == "open_url":
            raw = str(args.get("url", "")).strip()
            if not raw:
                return {"status": "error", "error": "Empty url"}
            if raw.startswith(("http://", "https://")):
                url = raw
            elif "." in raw and " " not in raw and not any("\u4e00" <= c <= "\u9fff" for c in raw):
                url = f"https://{raw}"
            else:
                url = f"https://www.bing.com/search?q={urllib.parse.quote_plus(raw)}"
            if not self.dry_run:
                self._shell(f"am start -a android.intent.action.VIEW -d {shlex.quote(url)}")
                time.sleep(0.5)
            return {"status": "ok", "dry_run": self.dry_run, "url": url}

        if name == "launch_app":
            raw_app = str(args.get("app", "")).strip()
            key = raw_app.lower()
            if not raw_app:
                return {"status": "error", "error": "Empty app"}
            if key in ("browser", "web", "浏览器"):
                if not self.dry_run:
                    self._shell("am start -a android.intent.action.VIEW -d https://www.bing.com")
                return {"status": "ok", "dry_run": self.dry_run, "app": raw_app, "launched": "browser"}
            pkg = ANDROID_APP_PACKAGES.get(key, raw_app if "." in raw_app else "")
            if not pkg:
                return {"status": "error", "error": f"Unknown Android app alias {raw_app!r}; pass package name or tap icon on phone."}
            if not self.dry_run:
                rc, out = self._shell(f"monkey -p {shlex.quote(pkg)} -c android.intent.category.LAUNCHER 1")
                if rc != 0 or "no activities found" in out.lower():
                    return {"status": "error", "error": f"Package {pkg} not installed on Android phone."}
                time.sleep(0.6)
            return {"status": "ok", "dry_run": self.dry_run, "app": raw_app, "package": pkg}

        if name == "wait":
            ms = max(50, min(5000, int(args.get("ms", 800))))
            deadline = time.monotonic() + ms / 1000.0
            while time.monotonic() < deadline:
                aborted, why = self.guard.should_abort(epoch)
                if aborted:
                    return {"status": "interrupted", "reason": why}
                time.sleep(min(0.03, max(0.0, deadline - time.monotonic())))
            return {"status": "ok", "waited_ms": ms}

        return {"status": "error", "error": f"Unsupported Android tool: {name}"}
