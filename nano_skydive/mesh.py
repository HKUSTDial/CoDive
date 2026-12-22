"""Skydive Duplex Protocol (`SDP/1.0`) High-Speed Multi-Device Mesh Hub & Cross-Device Router.

Unifies Windows/macOS/Linux PC Desktop and Android Phone under a single private low-latency binary + JSON
duplex protocol on one port (HTTP PWA Cockpit + `SDP/1.0` WebSocket):
  - Binary Fast-Path (`0x11` SCREEN_JPEG, `0x12` AUDIO_PCM16, `0x13` TOUCH_FAST): zero Base64 overhead
  - Lockstep State Sync: command from Phone or PC, synced modes (Auto/Act/Teach/Collab/Imitate),
    synced Collab `⏭ 继续` handoff, synced F9 Pause & Double-Esc Emergency Stop
  - Bidirectional Human Control: touch-operate PC from Android Phone & mouse-operate Phone from PC
  - Bidirectional AI Control (`MultiDeviceDispatcher`): per-device `VisualGrounder(crop_zoom)` routing
  - `SharedContextVault`: real-time shared clipboard, extracted facts, links, and cross-device memory
"""

from __future__ import annotations

import asyncio
import ctypes
import io
import json
import os
import queue
import secrets
import socket
import struct
import sys
import threading
import time
import urllib.parse
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

import numpy as np
import websockets
from PIL import Image, ImageDraw
from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.datastructures import Headers
from websockets.http11 import Request, Response

from .actor import DesktopActor, SafetyGuard
from .grounder import VisualGrounder
from .mobile_adb import (
    ADBAndroidActor,
    ADBAndroidStreamer,
    WirelessADBQRPairer,
    check_adb_inject_permission,
    connect_wireless_adb,
    diagnose_wireless_environment,
    enable_usb_to_wireless_adb,
    find_adb_binary,
    list_adb_devices,
    list_lan_neighbor_ips,
    pair_wireless_adb,
    purge_stale_adb_transports,
)
from .mobile_cockpit_html import build_pwa_manifest_json, render_mobile_cockpit_html
from .protocol import AgentState, CollabMode, Config, MonitorRect, OverlayEvent, ScreenFrame
from .qr_mini import encode_qr_svg
from .screen import NORM_SCALE, ScreenStreamer
from .temporal_codec import SDP_FRAME_SCREEN_DELTA, TemporalFrameCodec

SDP_VERSION = "SDP/1.0"
SDP_MAGIC = b"SD"
SDP_FRAME_SCREEN_JPEG = 0x11
SDP_FRAME_AUDIO_PCM16 = 0x12
SDP_FRAME_TOUCH_FAST = 0x13
_SDP_HEADER = struct.Struct(">2sBBHHI")  # magic(2), type(1), dev_len(1), arg1(2), arg2(2), seq(4) = 12 bytes


@dataclass(frozen=True)
class SDPBinaryFrame:
    frame_type: int
    device_id: str
    arg1: int
    arg2: int
    seq: int
    payload: bytes


def pack_sdp_binary(
    frame_type: int,
    device_id: str,
    arg1: int,
    arg2: int,
    seq: int,
    payload: bytes,
) -> bytes:
    """Pack a zero-Base64 `SDP/1.0` binary frame (<0.1ms)."""
    dev_b = (device_id or "pc").encode("utf-8")[:64]
    hdr = _SDP_HEADER.pack(
        SDP_MAGIC,
        int(frame_type) & 0xFF,
        len(dev_b),
        max(0, min(65535, int(arg1))),
        max(0, min(65535, int(arg2))),
        int(seq) & 0xFFFFFFFF,
    )
    return hdr + dev_b + payload


def unpack_sdp_binary(raw: bytes) -> Optional[SDPBinaryFrame]:
    """Unpack an `SDP/1.0` binary frame; returns None safely if truncated or invalid."""
    if not isinstance(raw, (bytes, bytearray, memoryview)) or len(raw) < _SDP_HEADER.size:
        return None
    buf = bytes(raw)
    magic, ftype, dev_len, arg1, arg2, seq = _SDP_HEADER.unpack_from(buf, 0)
    if magic != SDP_MAGIC or len(buf) < _SDP_HEADER.size + dev_len:
        return None
    try:
        dev_id = buf[_SDP_HEADER.size : _SDP_HEADER.size + dev_len].decode("utf-8")
    except UnicodeDecodeError:
        return None
    payload = buf[_SDP_HEADER.size + dev_len :]
    return SDPBinaryFrame(ftype, dev_id, arg1, arg2, seq, payload)


def score_lan_ipv4(ip: str) -> int:
    """Score candidate IPv4 address for Wi-Fi LAN reachability; rejects Clash TUN `198.18.*` & loopback."""
    parts = ip.strip().split(".")
    if len(parts) != 4:
        return -1
    try:
        a, b, _c, _d = (int(p) for p in parts)
    except ValueError:
        return -1
    if any(x < 0 or x > 255 for x in (a, b, _c, _d)):
        return -1
    if a in (0, 127):
        return -1
    if a == 169 and b == 254:
        return -1
    # Reject Clash / FakeIP / Benchmark virtual TUN adapters (198.18.0.0/15)
    if a == 198 and b in (18, 19):
        return -1
    # Reject Carrier-Grade NAT / Tailscale 100.64.0.0/10 below real Wi-Fi LAN
    if a == 192 and b == 168:
        return 100
    if a == 10:
        return 90
    if a == 172 and 16 <= b <= 31:
        # Windows WSL / Hyper-V commonly uses 172.17-31.x.x; rank below 192.168.* and 10.*
        return 75
    if a == 100 and 64 <= b <= 127:
        return 50
    return 40


def detect_lan_ipv4(extra_candidates: Optional[list[str]] = None) -> str:
    """Resolve the best physical Wi-Fi / Ethernet LAN IPv4 address reachable by an Android phone."""
    found: set[str] = set(extra_candidates or [])
    if extra_candidates is None:
        try:
            for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
                addr = info[4][0]
                if isinstance(addr, str):
                    found.add(addr)
        except Exception:
            pass
        for probe_target in (("192.168.1.1", 80), ("10.0.0.1", 80), ("223.5.5.5", 80)):
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                    s.connect(probe_target)
                    found.add(s.getsockname()[0])
            except Exception:
                pass
    scored = [(score_lan_ipv4(ip), ip) for ip in found]
    valid = [(sc, ip) for sc, ip in scored if sc > 0]
    if not valid:
        return "127.0.0.1"
    valid.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return valid[0][1]


def normalize_device_id(raw: Optional[str], default: str = "pc") -> str:
    val = (raw or "").strip().lower()
    if not val:
        return default
    if val in ("phone", "android", "mobile", "手机", "安卓", "安卓手机"):
        return "phone"
    if val in ("pc", "desktop", "computer", "windows", "mac", "电脑", "桌面"):
        return "pc"
    return val


def set_system_clipboard_text(text: str) -> bool:
    """Copy Unicode text to Windows PC clipboard safely without external dependencies."""
    if not text:
        return False
    if sys.platform == "win32":
        try:
            CF_UNICODETEXT = 13
            GMEM_MOVEABLE = 0x0002
            kernel32 = ctypes.windll.kernel32
            user32 = ctypes.windll.user32
            kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
            kernel32.GlobalAlloc.restype = ctypes.c_void_p
            kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
            kernel32.GlobalLock.restype = ctypes.c_void_p
            kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
            user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
            user32.SetClipboardData.restype = ctypes.c_void_p

            raw = (text + "\0").encode("utf-16-le")
            if not user32.OpenClipboard(0):
                return False
            try:
                user32.EmptyClipboard()
                h_mem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(raw))
                if not h_mem:
                    return False
                ptr = kernel32.GlobalLock(h_mem)
                if not ptr:
                    return False
                ctypes.memmove(ptr, raw, len(raw))
                kernel32.GlobalUnlock(h_mem)
                user32.SetClipboardData(CF_UNICODETEXT, h_mem)
                return True
            finally:
                user32.CloseClipboard()
        except Exception:
            return False
    return False


@dataclass
class VaultItem:
    key: str
    value: str
    source: str = "dive"
    updated_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "value": self.value,
            "source": self.source,
            "updated_at": round(self.updated_at, 2),
        }


class SharedContextVault:
    """Thread-safe bidirectional information bus shared between `Dive`, Android Phone, and PC."""

    def __init__(self, max_items: int = 32, on_change: Optional[Callable[[], None]] = None) -> None:
        self.max_items = max_items
        self.on_change = on_change
        self._lock = threading.RLock()
        self._items: list[VaultItem] = []

    def put(self, key: str, value: str, source: str = "dive") -> VaultItem:
        clean_k = (key or "shared_note").strip()[:64] or "shared_note"
        clean_v = str(value).strip()[:4000]
        item = VaultItem(key=clean_k, value=clean_v, source=source, updated_at=time.time())
        with self._lock:
            self._items = [it for it in self._items if it.key != clean_k]
            self._items.insert(0, item)
            if len(self._items) > self.max_items:
                self._items = self._items[: self.max_items]
        if self.on_change is not None:
            self.on_change()
        return item

    def get(self, key: str) -> Optional[str]:
        clean_k = key.strip()
        with self._lock:
            for it in self._items:
                if it.key == clean_k:
                    return it.value
        return None

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
        if self.on_change is not None:
            self.on_change()

    def snapshot(self) -> list[dict[str, Any]]:
        with self._lock:
            return [it.to_dict() for it in self._items]

    def format_for_prompt(self) -> str:
        with self._lock:
            if not self._items:
                return ""
            lines = ["[SHARED CROSS-DEVICE VAULT (Synced across Phone <-> PC)]"]
            for it in self._items[:12]:
                lines.append(f"- {it.key} (from {it.source}): {it.value}")
            return "\n".join(lines)


class RemoteSDPStreamer:
    """`ScreenStreamer`-compatible in-memory frame store backed by live `SDP/1.0` `0x11` binary frames."""

    def __init__(self, device_id: str = "phone", initial_width: int = 430, initial_height: int = 932) -> None:
        self.device_id = device_id
        self._lock = threading.Lock()
        self._latest_jpeg: bytes = b""
        self._latest_pil: Optional[Image.Image] = None
        self._latest_seq: int = 0
        self._latest_ts: float = 0.0
        self._last_emit_seq: int = -1
        self._monitor = MonitorRect(0, 0, initial_width, initial_height)

    @property
    def monitor_rect(self) -> MonitorRect:
        return self._monitor

    def ingest_jpeg(self, jpeg_bytes: bytes, width: int, height: int, seq: int) -> None:
        if not jpeg_bytes:
            return
        with self._lock:
            self._latest_jpeg = jpeg_bytes
            self._latest_pil = None  # Lazy decode only if crop_zoom or thumb is requested
            self._latest_seq = seq
            self._latest_ts = time.monotonic()
            if width > 0 and height > 0:
                self._monitor = MonitorRect(0, 0, int(width), int(height))

    def _get_pil(self) -> tuple[Image.Image, MonitorRect]:
        with self._lock:
            if self._latest_pil is not None:
                return self._latest_pil.copy(), self._monitor
            jpg = self._latest_jpeg
            rect = self._monitor
        if jpg:
            img = Image.open(io.BytesIO(jpg)).convert("RGB")
            rect = MonitorRect(0, 0, img.width, img.height)
            with self._lock:
                self._latest_pil = img
                self._monitor = rect
            return img.copy(), rect
        fallback = Image.new("RGB", (rect.width, rect.height), (15, 23, 42))
        draw = ImageDraw.Draw(fallback)
        draw.text((24, 48), f"Waiting for {self.device_id} SDP/1.0 stream...", fill=(148, 163, 184))
        return fallback, rect

    def capture_stream_frame(self, force: bool = False) -> Optional[ScreenFrame]:
        with self._lock:
            jpg = self._latest_jpeg
            seq = self._latest_seq
            rect = self._monitor
            if not jpg:
                return None
            if not force and seq == self._last_emit_seq:
                return None
            self._last_emit_seq = seq
        return ScreenFrame(
            jpeg_bytes=jpg,
            width=rect.width,
            height=rect.height,
            monitor=rect,
            timestamp=time.monotonic(),
            diff_score=100.0,
        )

    def quick_thumb(self) -> np.ndarray:
        img, _ = self._get_pil()
        return np.asarray(img.resize((36, 64), Image.Resampling.BILINEAR), dtype=np.float32)

    def capture_high_res(self, max_dim: int = 1920, quality: int = 88) -> ScreenFrame:
        img, rect = self._get_pil()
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
        img, _ = self._get_pil()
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


class RemoteSDPActor:
    """Dispatches normalized tool actions over `SDP/1.0` WebSocket RPC to a connected remote phone/device node."""

    def __init__(
        self,
        device_id: str,
        streamer: RemoteSDPStreamer,
        guard: SafetyGuard,
        send_rpc_fn: Callable[[str, dict[str, Any], float], "asyncio.Future[dict[str, Any]]"],
        loop: asyncio.AbstractEventLoop,
        verify_execution: bool = True,
    ) -> None:
        self.device_id = device_id
        self.streamer = streamer
        self.guard = guard
        self._send_rpc_fn = send_rpc_fn
        self._loop = loop
        self.verify_execution = verify_execution
        self.collab_mode = CollabMode.AUTO

    async def execute_async(self, name: str, args: dict[str, Any], epoch: Optional[int] = None) -> dict[str, Any]:
        act_epoch = self.guard.current_epoch if epoch is None else epoch
        aborted, reason = self.guard.should_abort(act_epoch)
        if aborted:
            return {"status": "blocked", "device": self.device_id, "reason": reason}

        if self.collab_mode == CollabMode.TEACH and name in (
            "click", "long_press", "type_text", "drag", "draw_path", "hotkey", "mobile_nav", "open_url", "launch_app"
        ):
            return {
                "status": "guided_only",
                "device": self.device_id,
                "mode": "teach",
                "label": str(args.get("target") or f"Teach ({self.device_id}): {name}"),
            }

        before_thumb = None
        if self.verify_execution and name not in ("wait", "point_at", "highlight_box", "clear_annotations", "checkpoint_user"):
            try:
                before_thumb = self.streamer.quick_thumb()
            except Exception:
                before_thumb = None

        self.guard.set_state(AgentState.ACTING, f"📱 {name}")
        try:
            timeout_s = max(8.0, float(args.get("duration_ms", 1000)) / 1000.0 + 6.0)
            res = await self._send_rpc_fn(name, args, timeout_s)
            res = dict(res or {"status": "ok"})
            res["device"] = self.device_id
            if self.guard.state == AgentState.ACTING:
                self.guard.set_state(AgentState.WATCHING)
            if before_thumb is not None and res.get("status") == "ok" and "verified_change" not in res:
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
            return {"status": "error", "device": self.device_id, "error": str(exc)}

    def execute(self, name: str, args: dict[str, Any], epoch: Optional[int] = None) -> dict[str, Any]:
        fut = asyncio.run_coroutine_threadsafe(self.execute_async(name, args, epoch), self._loop)
        return fut.result(timeout=15.0)


@dataclass
class _ConnectedClient:
    conn: ServerConnection
    role: str = "controller"  # controller | node | hybrid
    device_id: str = "android-cockpit"
    label: str = "Android Client"
    watch_device: str = "pc"
    authenticated: bool = False
    needs_pc_keyframe: bool = True
    needs_phone_keyframe: bool = True


@dataclass
class _PhoneEndpoint:
    kind: str  # "adb" | "sdp_node"
    label: str
    streamer: Any
    actor: Any
    grounder: VisualGrounder
    conn: Optional[ServerConnection] = None


class SkydiveMeshHub:
    """Single-port HTTP + `SDP/1.0` WebSocket Multi-Device Synergy Hub."""

    def __init__(
        self,
        config: Config,
        pc_streamer: ScreenStreamer,
        pc_actor: DesktopActor,
        guard: SafetyGuard,
        ui_cmd_queue: queue.Queue[str],
        emit_overlay: Callable[[OverlayEvent], None],
        host: str = "0.0.0.0",
        port: int = 8765,
        token: Optional[str] = None,
        stream_fps: float = 8.0,
        auto_adb: bool = True,
    ) -> None:
        self.config = config
        self.pc_streamer = pc_streamer
        self.pc_actor = pc_actor
        self.guard = guard
        self.ui_cmd_queue = ui_cmd_queue
        self._raw_emit_overlay = emit_overlay
        self.host = host
        self.port = port
        self.token = (token if token is not None else os.getenv("NANO_SKYDIVE_MESH_TOKEN", "")).strip() or secrets.token_hex(3)
        self.stream_fps = max(1.0, min(20.0, float(stream_fps)))
        self.auto_adb = auto_adb

        self.lan_ip = detect_lan_ipv4()
        self.vault = SharedContextVault(on_change=self._schedule_state_broadcast)
        self._clients: dict[ServerConnection, _ConnectedClient] = {}
        self._pending_rpcs: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._phone_endpoint: Optional[_PhoneEndpoint] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._server: Optional[Server] = None
        self._bg_tasks: list[asyncio.Task[Any]] = []
        self._input_queues: dict[str, asyncio.Queue[tuple[dict[str, Any], str, Optional[ServerConnection]]]] = {}
        self._seq_counter = 0

        # Lockstep synchronized state across all endpoints
        self._agent_state: AgentState = guard.state
        self._status_reason: str = "Ready"
        self._collab_waiting: bool = False
        self._collab_handoff_text: str = ""
        self._feed_seq: int = 0
        self._recent_feed: list[dict[str, Any]] = []
        self._remote_partner_clicks: dict[str, list[tuple[float, float]]] = {"pc": [], "phone": []}
        self._last_mobile_client_ip: str = ""
        self._phone_permission_warning: str = ""
        self.adb_qr_pairer: Optional[WirelessADBQRPairer] = None
        self.pc_codec = TemporalFrameCodec(gop_size=16)
        self.phone_codec = TemporalFrameCodec(gop_size=16)
        self.on_phone_frame_Listeners: list[Callable[[bytes, int, int], None]] = []
        self.on_hub_state_listeners: list[Callable[[dict[str, Any]], None]] = []

    @property
    def pairing_url(self) -> str:
        return f"http://{self.lan_ip}:{self.port}/?token={self.token}"

    @property
    def adb_qr_payload(self) -> str:
        if self.adb_qr_pairer is not None:
            return self.adb_qr_pairer.qr_payload
        return ""

    def pairing_qr_svg(self, module_px: int = 5) -> str:
        return encode_qr_svg(self.pairing_url, module_px=module_px)

    def has_device(self, device_id: str) -> bool:
        dev = normalize_device_id(device_id)
        if dev == "pc":
            return True
        if dev == "phone":
            return self._phone_endpoint is not None
        return False

    def get_phone_endpoint(self) -> Optional[_PhoneEndpoint]:
        return self._phone_endpoint

    def get_streamer(self, device_id: str) -> Any:
        dev = normalize_device_id(device_id)
        if dev == "phone" and self._phone_endpoint is not None:
            return self._phone_endpoint.streamer
        return self.pc_streamer

    def drain_remote_partner_clicks(self) -> dict[str, list[tuple[float, float]]]:
        out = {
            "pc": list(self._remote_partner_clicks["pc"]),
            "phone": list(self._remote_partner_clicks["phone"]),
        }
        self._remote_partner_clicks["pc"].clear()
        self._remote_partner_clicks["phone"].clear()
        return out

    def connected_controller_count(self) -> int:
        return sum(1 for c in self._clients.values() if c.authenticated) + (
            1 if (self._phone_endpoint and self._phone_endpoint.kind == "adb") else 0
        )

    def attach_adb_phone(self, serial: str, label: str = "Android ADB", adb_bin: Optional[str] = None) -> None:
        streamer = ADBAndroidStreamer(serial=serial, adb_bin=adb_bin, max_dim=self.config.max_frame_dim)
        actor = ADBAndroidActor(
            serial=serial,
            streamer=streamer,
            guard=self.guard,
            emit_overlay=self.emit_overlay,
            adb_bin=adb_bin,
            dry_run=self.config.dry_run,
            verify_execution=self.config.verify_execution,
        )
        actor.collab_mode = self.pc_actor.collab_mode
        grounder = VisualGrounder(self.config, streamer)  # type: ignore[arg-type]
        self._phone_endpoint = _PhoneEndpoint(
            kind="adb",
            label=f"{label} ({serial})",
            streamer=streamer,
            actor=actor,
            grounder=grounder,
        )
        self.record_feed("cmd", "📱 PHONE", f"已接入安卓设备: {label} ({serial})")

        def _probe_perm() -> None:
            ok_inj, inj_msg = check_adb_inject_permission(serial, adb_bin)
            self._phone_permission_warning = "" if ok_inj else inj_msg
            if not ok_inj:
                self.record_feed("cmd", "⚠️ 权限", inj_msg)
            self._schedule_state_broadcast()

        threading.Thread(target=_probe_perm, daemon=True).start()
        self._schedule_state_broadcast()

    def record_feed(self, kind: str, badge: str, text: str) -> None:
        if not text.strip():
            return
        self._feed_seq += 1
        self._recent_feed.append({
            "seq": self._feed_seq,
            "kind": kind,
            "badge": badge,
            "text": text.strip()[:220],
            "ts": round(time.time(), 2),
        })
        if len(self._recent_feed) > 24:
            self._recent_feed = self._recent_feed[-24:]
        self._schedule_state_broadcast()

    def build_state_snapshot(self) -> dict[str, Any]:
        pc_rect = self.pc_streamer.monitor_rect
        devices: list[dict[str, Any]] = [
            {
                "id": "pc",
                "label": "Windows PC Desktop",
                "kind": "local",
                "online": True,
                "width": pc_rect.width,
                "height": pc_rect.height,
            }
        ]
        if self._phone_endpoint is not None:
            ph_rect = self._phone_endpoint.streamer.monitor_rect
            devices.append({
                "id": "phone",
                "label": self._phone_endpoint.label,
                "kind": self._phone_endpoint.kind,
                "online": True,
                "width": ph_rect.width,
                "height": ph_rect.height,
            })
        else:
            devices.append({"id": "phone", "label": "Android Phone (Offline)", "kind": "none", "online": False})

        hint_ip = self._last_mobile_client_ip
        if not hint_ip:
            peers = list_lan_neighbor_ips(self.lan_ip)
            if peers:
                hint_ip = peers[0]

        return {
            "v": SDP_VERSION,
            "type": "STATE_SYNC",
            "pairing_url": self.pairing_url,
            "adb_qr_payload": self.adb_qr_payload,
            "detected_phone_ip": hint_ip,
            "phone_permission_warning": self._phone_permission_warning,
            "agent_state": self._agent_state.value,
            "codec_stats": {
                "pc_saved_pct": self.pc_codec.bandwidth_saved_pct,
                "pc_iframes": self.pc_codec.i_frames,
                "pc_pframes": self.pc_codec.p_frames,
                "phone_saved_pct": self.phone_codec.bandwidth_saved_pct,
            },
            "status_reason": self._status_reason,
            "collab_mode": self.pc_actor.collab_mode.value,
            "background_mode": bool(getattr(self.pc_actor, "background_mode", False)),
            "collab_waiting": self._collab_waiting,
            "collab_handoff_text": self._collab_handoff_text,
            "connected_clients": self.connected_controller_count(),
            "devices": devices,
            "vault": self.vault.snapshot(),
            "recent_feed": list(self._recent_feed[-16:]),
        }

    def emit_overlay(self, event: OverlayEvent) -> None:
        """Intercept local overlay events and mirror state/guidance/speech across all connected mobile endpoints."""
        self._raw_emit_overlay(event)
        p = event.payload
        if event.kind == "state":
            st = p.get("state")
            if isinstance(st, AgentState):
                self._agent_state = st
            elif isinstance(st, str) and st in AgentState.__members__:
                self._agent_state = AgentState[st]
            self._status_reason = str(p.get("reason", ""))
            self._schedule_state_broadcast()
        elif event.kind == "collab_handoff":
            self._collab_waiting = True
            self._collab_handoff_text = str(p.get("text", "本步已完成，现在归你操作。"))
            self._schedule_state_broadcast()
        elif event.kind == "collab_resumed":
            if self._collab_waiting:
                self._collab_waiting = False
                self._collab_handoff_text = ""
                self._schedule_state_broadcast()
        elif event.kind == "mode_sync":
            self._schedule_state_broadcast()
        elif event.kind in ("ripple", "pointer"):
            nx, ny = self.pc_actor.mapper.to_norm(
                int(p.get("x", 0)) + self.pc_actor.mapper.monitor.left,
                int(p.get("y", 0)) + self.pc_actor.mapper.monitor.top,
            )
            self._schedule_json_broadcast({"type": "HUD_EVENT", "device": "pc", "kind": event.kind, "x": nx, "y": ny})
        elif event.kind == "box":
            x1, y1 = self.pc_actor.mapper.to_norm(
                int(p.get("x", 0)) + self.pc_actor.mapper.monitor.left,
                int(p.get("y", 0)) + self.pc_actor.mapper.monitor.top,
            )
            x2, y2 = self.pc_actor.mapper.to_norm(
                int(p.get("x", 0) + p.get("w", 40)) + self.pc_actor.mapper.monitor.left,
                int(p.get("y", 0) + p.get("h", 40)) + self.pc_actor.mapper.monitor.top,
            )
            self._schedule_json_broadcast({"type": "HUD_EVENT", "device": "pc", "kind": "box", "x1": x1, "y1": y1, "x2": x2, "y2": y2})
        elif event.kind == "phone_ripple":
            self._schedule_json_broadcast({
                "type": "HUD_EVENT", "device": "phone", "kind": "ripple",
                "x": float(p.get("x", 500)), "y": float(p.get("y", 500)),
            })
        elif event.kind == "phone_guidance":
            g_tool = p.get("tool", "point_at")
            ga = p.get("args") or {}
            if g_tool == "highlight_box":
                self._schedule_json_broadcast({
                    "type": "HUD_EVENT", "device": "phone", "kind": "box",
                    "x1": ga.get("x1", 200), "y1": ga.get("y1", 200),
                    "x2": ga.get("x2", 800), "y2": ga.get("y2", 400),
                })
            elif g_tool == "clear_annotations":
                self._schedule_json_broadcast({"type": "HUD_EVENT", "device": "phone", "kind": "clear"})
            else:
                self._schedule_json_broadcast({
                    "type": "HUD_EVENT", "device": "phone", "kind": "pointer",
                    "x": ga.get("x", 500), "y": ga.get("y", 500),
                })
        elif event.kind == "phone_permission_error":
            self._phone_permission_warning = str(p.get("message", ""))
            self._schedule_state_broadcast()
        elif event.kind == "bg_mode_changed":
            self._schedule_state_broadcast()
        elif event.kind == "bg_cursor" and p.get("ripple"):
            self._schedule_json_broadcast({
                "type": "HUD_EVENT", "device": "pc", "kind": "ripple",
                "x": float(p.get("x", 500)), "y": float(p.get("y", 500)),
            })
        elif event.kind == "clear":
            self._schedule_json_broadcast({"type": "HUD_EVENT", "device": "pc", "kind": "clear"})

    async def start(self) -> None:
        if self._server is not None:
            return
        self._loop = asyncio.get_running_loop()
        try:
            self._server = await serve(
                self._ws_handler,
                self.host,
                self.port,
                compression=None,
                max_size=8 * 1024 * 1024,
                ping_interval=20,
                ping_timeout=20,
                process_request=self._process_http_request,
            )
        except OSError:
            # Automatic zero-crash fallback to a free ephemeral port if default 8765 is occupied
            self._server = await serve(
                self._ws_handler,
                self.host,
                0,
                compression=None,
                max_size=8 * 1024 * 1024,
                ping_interval=20,
                ping_timeout=20,
                process_request=self._process_http_request,
            )
        if self._server.sockets:
            self.port = int(self._server.sockets[0].getsockname()[1])
        if self.auto_adb:
            purge_stale_adb_transports({self.lan_ip}, self.port)
            self._try_discover_adb_once()
            self.adb_qr_pairer = WirelessADBQRPairer(
                local_ip=self.lan_ip,
                mesh_port=self.port,
                on_connected=lambda _serial, msg: (
                    self._try_discover_adb_once(),
                    self.record_feed("cmd", "📱 ADB", msg),
                    self._raw_emit_overlay(OverlayEvent("toast", {"text": msg[:56], "duration": 4.5})),
                ),
                on_status=lambda msg: self.record_feed("cmd", "📡 配对", msg),
            )
            self.adb_qr_pairer.start()
        self._input_queues = {
            "pc": asyncio.Queue(),
            "phone": asyncio.Queue(),
        }
        self._bg_tasks = [
            asyncio.create_task(self._frame_stream_loop(), name="sdp-frame-streamer"),
            asyncio.create_task(self._device_input_worker("pc"), name="sdp-input-pc"),
            asyncio.create_task(self._device_input_worker("phone"), name="sdp-input-phone"),
        ]
        if self.auto_adb:
            self._bg_tasks.append(asyncio.create_task(self._adb_hotplug_loop(), name="sdp-adb-watcher"))
        print(f"[SDP/1.0 Mesh] Android & Multi-Device Cockpit live at: {self.pairing_url}")

    async def stop(self) -> None:
        if self.adb_qr_pairer is not None:
            self.adb_qr_pairer.stop()
            self.adb_qr_pairer = None
        for t in self._bg_tasks:
            t.cancel()
        self._bg_tasks.clear()
        for fut in list(self._pending_rpcs.values()):
            if not fut.done():
                fut.cancel()
        self._pending_rpcs.clear()
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    def _try_discover_adb_once(self) -> None:
        if self._phone_endpoint is not None:
            return
        adb_bin = find_adb_binary()
        if not adb_bin:
            return
        devs = list_adb_devices(adb_bin)
        if devs:
            # Prefer explicit IP:port serial over verbose mDNS `_adb-tls-connect._tcp` duplicate
            devs_sorted = sorted(devs, key=lambda d: (0 if (":" in d.serial and "_adb" not in d.serial) else 1))
            d0 = devs_sorted[0]
            self.attach_adb_phone(serial=d0.serial, label=d0.model or "Android", adb_bin=adb_bin)

    async def _adb_hotplug_loop(self) -> None:
        adb_bin = find_adb_binary()
        if not adb_bin:
            return
        while True:
            await asyncio.sleep(4.5)
            try:
                devs = await asyncio.to_thread(list_adb_devices, adb_bin)
                if devs and self._phone_endpoint is None:
                    devs_sorted = sorted(devs, key=lambda d: (0 if (":" in d.serial and "_adb" not in d.serial) else 1))
                    d0 = devs_sorted[0]
                    self.attach_adb_phone(serial=d0.serial, label=d0.model or "Android", adb_bin=adb_bin)
                elif not devs and self._phone_endpoint is not None and self._phone_endpoint.kind == "adb":
                    self._phone_endpoint = None
                    self.record_feed("cmd", "📱 PHONE", "安卓 ADB 连接已断开")
                    self._schedule_state_broadcast()
            except asyncio.CancelledError:
                return
            except Exception:
                pass

    def _process_http_request(self, _conn: ServerConnection, request: Request) -> Optional[Response]:
        if request.headers.get("Upgrade", "").lower() == "websocket":
            return None
        parsed = urllib.parse.urlsplit(request.path)
        path = parsed.path or "/"
        qs = urllib.parse.parse_qs(parsed.query)
        req_tok = (qs.get("token") or [""])[0].strip()

        if path == "/health":
            body = json.dumps({"ok": True, "protocol": SDP_VERSION, "devices": self.build_state_snapshot()["devices"]}).encode("utf-8")
            return Response(200, "OK", Headers([("Content-Type", "application/json; charset=utf-8")]), body)

        if path == "/manifest.json":
            return Response(200, "OK", Headers([("Content-Type", "application/manifest+json; charset=utf-8")]), build_pwa_manifest_json())

        if path == "/qr.svg":
            svg = self.pairing_qr_svg(module_px=6).encode("utf-8")
            return Response(200, "OK", Headers([("Content-Type", "image/svg+xml; charset=utf-8")]), svg)

        if path in ("/", "/index.html"):
            if self.token and req_tok and req_tok != self.token:
                return Response(
                    401,
                    "Unauthorized",
                    Headers([("Content-Type", "text/plain; charset=utf-8")]),
                    b"Invalid SDP/1.0 pairing token.",
                )
            # Same-LAN direct browser visit (`http://<LAN_IP>:8765` with no ?token=): inject active token automatically!
            embed_tok = req_tok or self.token
            html_bytes = render_mobile_cockpit_html(default_token=embed_tok)
            return Response(
                200,
                "OK",
                Headers([
                    ("Content-Type", "text/html; charset=utf-8"),
                    ("Cache-Control", "no-store"),
                ]),
                html_bytes,
            )

        return Response(404, "Not Found", Headers([("Content-Type", "text/plain")]), b"Not Found")

    async def _ws_handler(self, conn: ServerConnection) -> None:
        req_path = conn.request.path if conn.request else ""
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(req_path).query)
        url_token = (qs.get("token") or [""])[0].strip()
        authed = bool(not self.token or (url_token and secrets.compare_digest(url_token, self.token)))
        client = _ConnectedClient(conn=conn, authenticated=authed)
        self._clients[conn] = client
        try:
            r_addr = getattr(conn, "remote_address", None)
            if isinstance(r_addr, tuple) and len(r_addr) >= 1:
                rip = str(r_addr[0])
                if rip and not rip.startswith("127.") and rip != self.lan_ip:
                    self._last_mobile_client_ip = rip
        except Exception:
            pass

        try:
            if authed:
                snap = self.build_state_snapshot()
                snap["type"] = "WELCOME"
                await conn.send(json.dumps(snap, ensure_ascii=False))
            async for raw in conn:
                if isinstance(raw, (bytes, bytearray)):
                    if not client.authenticated:
                        await conn.close(4401, "Unauthorized SDP token")
                        return
                    await self._handle_binary_message(client, bytes(raw))
                else:
                    ok = await self._handle_json_message(client, str(raw))
                    if not ok:
                        return
        except websockets.ConnectionClosed:
            pass
        finally:
            self._clients.pop(conn, None)
            if self._phone_endpoint is not None and self._phone_endpoint.conn is conn:
                self._phone_endpoint = None
                self.record_feed("cmd", "📱 PHONE", "远端安卓节点已断开")
            self._schedule_state_broadcast()

    async def _handle_binary_message(self, client: _ConnectedClient, raw: bytes) -> None:
        frame = unpack_sdp_binary(raw)
        if frame is None:
            return
        if frame.frame_type == SDP_FRAME_SCREEN_JPEG:
            dev_id = normalize_device_id(frame.device_id, default=client.device_id)
            if dev_id == "phone" and self._phone_endpoint is not None and isinstance(self._phone_endpoint.streamer, RemoteSDPStreamer):
                self._phone_endpoint.streamer.ingest_jpeg(frame.payload, frame.arg1, frame.arg2, frame.seq)
            for fn in list(self.on_phone_frame_Listeners):
                try:
                    fn(frame.payload, frame.arg1, frame.arg2)
                except Exception:
                    pass
            # Relay immediately to all authenticated viewers watching this device
            await self._relay_binary_to_watchers(dev_id, raw, exclude=client.conn)
        elif frame.frame_type == SDP_FRAME_TOUCH_FAST and len(frame.payload) >= 9:
            op_code, nx, ny, _a1, a2 = struct.unpack_from(">BHHhh", frame.payload, 0)
            target = normalize_device_id(frame.device_id, default="pc")
            op_map = {1: "click", 2: "double_click", 3: "right_click", 4: "long_press", 5: "scroll"}
            self._enqueue_remote_input(
                {"target": target, "op": op_map.get(op_code, "click"), "x": float(nx), "y": float(ny), "dy": int(a2)},
                source=client.device_id,
                conn=client.conn,
            )

    async def _handle_json_message(self, client: _ConnectedClient, raw_str: str) -> bool:
        try:
            msg = json.loads(raw_str)
        except Exception:
            return True
        if not isinstance(msg, dict):
            return True

        mtype = str(msg.get("type", "")).upper()
        if mtype == "HELLO":
            tok = str(msg.get("token", "")).strip()
            if self.token and not client.authenticated:
                if not (tok and secrets.compare_digest(tok, self.token)):
                    await client.conn.close(4401, "Unauthorized SDP token")
                    return False
                client.authenticated = True
            client.role = str(msg.get("role", "controller")).lower()
            client.device_id = normalize_device_id(str(msg.get("device_id", "android-cockpit")), default="android-cockpit")
            client.label = str(msg.get("label", client.device_id))[:48]
            client.watch_device = normalize_device_id(str(msg.get("watch_device", "pc")), default="pc")
            client.needs_pc_keyframe = True
            client.needs_phone_keyframe = True

            if client.role in ("node", "hybrid") and client.device_id == "phone" and self._loop is not None:
                w = int(msg.get("width", 430))
                h = int(msg.get("height", 932))
                r_streamer = RemoteSDPStreamer("phone", initial_width=w, initial_height=h)
                r_actor = RemoteSDPActor(
                    device_id="phone",
                    streamer=r_streamer,
                    guard=self.guard,
                    send_rpc_fn=lambda tool, args, tout, c=client.conn: self._send_node_rpc(c, tool, args, tout),
                    loop=self._loop,
                    verify_execution=self.config.verify_execution,
                )
                r_actor.collab_mode = self.pc_actor.collab_mode
                r_grounder = VisualGrounder(self.config, r_streamer)  # type: ignore[arg-type]
                self._phone_endpoint = _PhoneEndpoint(
                    kind="sdp_node",
                    label=client.label,
                    streamer=r_streamer,
                    actor=r_actor,
                    grounder=r_grounder,
                    conn=client.conn,
                )
                self.record_feed("cmd", "📱 PHONE", f"安卓节点已通过 SDP/1.0 接入 ({client.label})")

            snap = self.build_state_snapshot()
            snap["type"] = "WELCOME"
            await client.conn.send(json.dumps(snap, ensure_ascii=False))
            self._schedule_state_broadcast()
            return True

        if not client.authenticated:
            await client.conn.close(4401, "Unauthorized SDP token")
            return False

        if mtype == "PING":
            await client.conn.send(json.dumps({"type": "PONG", "ts": msg.get("ts", 0)}))
        elif mtype == "WATCH_DEVICE":
            client.watch_device = normalize_device_id(str(msg.get("device_id", "pc")), default="pc")
            client.needs_pc_keyframe = True
            client.needs_phone_keyframe = True
        elif mtype == "USER_CMD":
            text = str(msg.get("text", "")).strip()
            src = str(msg.get("source", "phone"))
            if text:
                self.submit_command(text, source=src)
        elif mtype == "MODE_SET":
            m_str = str(msg.get("mode", "")).lower().strip()
            if m_str in ("auto", "act", "teach", "collab", "imitate"):
                new_mode = CollabMode(m_str)
                self.sync_collab_mode(new_mode, source=str(msg.get("source", "phone")))
        elif mtype == "BG_MODE_SET":
            if hasattr(self.pc_actor, "set_background_mode"):
                self.pc_actor.set_background_mode(bool(msg.get("enabled", True)), source=str(msg.get("source", "phone")))
                self._schedule_state_broadcast()
        elif mtype == "COLLAB_CONTINUE":
            self.record_feed("cmd", "📱 继续", "协同继续下一步")
            self.ui_cmd_queue.put("/continue")
        elif mtype == "PAUSE_SET":
            want_pause = bool(msg.get("paused", True))
            if want_pause:
                self.guard.pause("Paused from Android Phone")
            else:
                self.guard.resume("Resumed from Android Phone")
            self._schedule_state_broadcast()
        elif mtype == "INTERRUPT":
            self.guard.interrupt(str(msg.get("reason", "Mobile barge-in")))
        elif mtype == "EMERGENCY_STOP":
            self.guard.emergency_stop("Emergency Stop from Android Phone")
            self._schedule_state_broadcast()
        elif mtype == "SHARED_PUT":
            key = str(msg.get("key", "shared_note"))
            val = str(msg.get("value", ""))
            src = str(msg.get("source", "phone"))
            if val:
                self.vault.put(key, val, source=src)
                if bool(msg.get("copy_clipboard", False)):
                    await asyncio.to_thread(set_system_clipboard_text, val)
                    if self._phone_endpoint and isinstance(self._phone_endpoint.actor, ADBAndroidActor):
                        await asyncio.to_thread(self._phone_endpoint.actor.set_clipboard, val)
                self._raw_emit_overlay(OverlayEvent("toast", {"text": f"📱 共享舱已同步: {key[:20]}"}))
                self.record_feed("cmd", "🔗 共享舱", f"{key}: {val[:72]}")
        elif mtype == "SHARED_CLEAR":
            self.vault.clear()
        elif mtype == "REMOTE_INPUT":
            self._enqueue_remote_input(msg, source=client.device_id, conn=client.conn)
        elif mtype == "ADB_PAIR":
            hp = str(msg.get("host_port", "")).strip()
            code = str(msg.get("code", "")).strip()
            res = await asyncio.to_thread(pair_wireless_adb, hp, code, self.lan_ip, self.port)
            if res.get("connected"):
                await asyncio.to_thread(self._try_discover_adb_once)
            await client.conn.send(json.dumps({"type": "ADB_RESULT", **res}, ensure_ascii=False))
        elif mtype == "ADB_CONNECT":
            hp = str(msg.get("host_port", "")).strip()
            ok, detail = await asyncio.to_thread(connect_wireless_adb, hp, None, self.lan_ip, self.port)
            if ok:
                await asyncio.to_thread(self._try_discover_adb_once)
            await client.conn.send(json.dumps({"type": "ADB_RESULT", "ok": ok, "message": detail}, ensure_ascii=False))
        elif mtype == "ADB_USB_TO_WIFI":
            ok, detail = await asyncio.to_thread(enable_usb_to_wireless_adb, None, self.lan_ip, self.port)
            if ok:
                await asyncio.to_thread(self._try_discover_adb_once)
            await client.conn.send(json.dumps({"type": "ADB_RESULT", "ok": ok, "message": detail}, ensure_ascii=False))
        elif mtype == "ADB_DIAGNOSE":
            target_ip = str(msg.get("target_ip", "")).strip() or self._last_mobile_client_ip
            diag = await asyncio.to_thread(diagnose_wireless_environment, self.lan_ip, self.port, target_ip)
            await client.conn.send(json.dumps({"type": "ADB_RESULT", "ok": True, "message": diag["summary"], "diag": diag}, ensure_ascii=False))
        elif mtype == "ACTION_RESULT":
            req_id = str(msg.get("req_id", ""))
            fut = self._pending_rpcs.pop(req_id, None)
            if fut is not None and not fut.done():
                fut.set_result(msg.get("result") or {"status": "ok"})
        return True

    def submit_command(self, text: str, source: str = "phone") -> None:
        clean = text.strip()
        if not clean:
            return
        badge = "📱 手机语音" if "voice" in source else ("📱 手机指令" if "phone" in source else "🖥️ 桌面指令")
        self.record_feed("cmd", badge, clean)
        if "phone" in source:
            self._raw_emit_overlay(OverlayEvent("toast", {"text": f"{badge}: {clean[:42]}", "duration": 3.8}))
        self.ui_cmd_queue.put(clean)

    def sync_collab_mode(self, mode: CollabMode, source: str = "phone") -> None:
        self.pc_actor.collab_mode = mode
        if self._phone_endpoint is not None:
            self._phone_endpoint.actor.collab_mode = mode
        self._raw_emit_overlay(OverlayEvent("mode_sync", {"mode": mode}))
        self._raw_emit_overlay(OverlayEvent("toast", {"text": f"模式已双端同步 -> {mode.value.upper()}"}))
        if mode != CollabMode.COLLAB and self._collab_waiting:
            self._collab_waiting = False
            self._raw_emit_overlay(OverlayEvent("collab_resumed", {}))
        self.record_feed("cmd", "⚙️ 模式", f"{source.upper()} 切换为 {mode.value.upper()}")
        self._schedule_state_broadcast()

    def _enqueue_remote_input(
        self, msg: dict[str, Any], source: str, conn: Optional[ServerConnection] = None
    ) -> None:
        target = normalize_device_id(str(msg.get("target", "pc")), default="pc")
        q_key = "phone" if target == "phone" else "pc"
        q = self._input_queues.get(q_key)
        if q is not None:
            q.put_nowait((dict(msg), source, conn))
        else:
            asyncio.create_task(self.execute_human_remote_input(msg, source=source))

    async def _device_input_worker(self, dev_key: str) -> None:
        q = self._input_queues[dev_key]
        while True:
            msg, source, conn = await q.get()
            try:
                res = await self.execute_human_remote_input(msg, source=source)
                req_id = msg.get("req_id")
                if req_id and conn is not None:
                    try:
                        await conn.send(json.dumps({"type": "INPUT_ACK", "req_id": req_id, "result": res}, ensure_ascii=False))
                    except Exception:
                        pass
            except asyncio.CancelledError:
                return
            except Exception:
                pass

    async def execute_human_remote_input(self, msg: dict[str, Any], source: str = "phone") -> dict[str, Any]:
        """Execute direct human cross-device touch/mouse/key operation (<10ms LAN dispatch)."""
        self.guard.record_remote_human_activity()
        target = normalize_device_id(str(msg.get("target", "pc")), default="pc")
        op = str(msg.get("op", "click")).lower().strip()
        tool_name = op
        args: dict[str, Any] = {}

        if op in ("click", "double_click", "right_click"):
            tool_name = "click"
            args = {
                "x": float(msg.get("x", 500)),
                "y": float(msg.get("y", 500)),
                "clicks": 2 if op == "double_click" else 1,
                "button": "right" if op == "right_click" else "left",
            }
            self._remote_partner_clicks.setdefault(target, []).append((args["x"], args["y"]))
            self._remote_partner_clicks[target] = self._remote_partner_clicks[target][-8:]
        elif op == "long_press":
            tool_name = "long_press"
            args = {
                "x": float(msg.get("x", 500)),
                "y": float(msg.get("y", 500)),
                "duration_ms": int(msg.get("duration_ms", 950)),
            }
        elif op == "drag":
            tool_name = "drag"
            args = {
                "x1": float(msg.get("x1", 500)),
                "y1": float(msg.get("y1", 500)),
                "x2": float(msg.get("x2", 500)),
                "y2": float(msg.get("y2", 300)),
                "duration_ms": int(msg.get("duration_ms", 280)),
            }
        elif op == "scroll":
            tool_name = "scroll"
            args = {
                "x": float(msg.get("x", 500)),
                "y": float(msg.get("y", 500)),
                "dy": int(msg.get("dy", -5)),
                "dx": int(msg.get("dx", 0)),
            }
        elif op == "type_text":
            tool_name = "type_text"
            args = {
                "text": str(msg.get("text", "")),
                "press_enter": bool(msg.get("press_enter", False)),
                "clear_first": bool(msg.get("clear_first", False)),
            }
            if msg.get("x") is not None and msg.get("y") is not None:
                args["x"], args["y"] = float(msg["x"]), float(msg["y"])
        elif op == "hotkey":
            tool_name = "hotkey"
            args = {"keys": list(msg.get("keys") or ["enter"])}
        elif op == "mobile_nav":
            tool_name = "mobile_nav"
            args = {"button": str(msg.get("button", "home"))}
        else:
            return {"status": "error", "error": f"Unknown remote op: {op}"}

        if target == "phone":
            if self._phone_endpoint is None:
                return {"status": "error", "error": "Phone node offline"}
            ph_actor = self._phone_endpoint.actor
            if isinstance(ph_actor, RemoteSDPActor) and self._phone_endpoint.conn is not None:
                return await self._send_node_rpc(self._phone_endpoint.conn, tool_name, args, 8.0, fast_human=True)
            if hasattr(ph_actor, "_dispatch"):
                res = await asyncio.to_thread(ph_actor._dispatch, tool_name, args, self.guard.current_epoch)
            else:
                res = await asyncio.to_thread(ph_actor.execute, tool_name, args, self.guard.current_epoch)
            if res.get("status") == "ok" and self._phone_permission_warning:
                self._phone_permission_warning = ""
                self._schedule_state_broadcast()
            return res

        # Direct human touch on PC: invoke _dispatch_input/_dispatch directly so human works even while AI is PAUSED/GUIDING!
        if hasattr(self.pc_actor, "_dispatch_input"):
            return await asyncio.to_thread(self.pc_actor._dispatch_input, tool_name, args, self.guard.current_epoch)
        if hasattr(self.pc_actor, "_dispatch"):
            return await asyncio.to_thread(self.pc_actor._dispatch, tool_name, args, self.guard.current_epoch)
        return await asyncio.to_thread(self.pc_actor.execute, tool_name, args, self.guard.current_epoch)

    def _send_node_rpc(
        self,
        conn: ServerConnection,
        tool: str,
        args: dict[str, Any],
        timeout: float,
        fast_human: bool = False,
    ) -> asyncio.Future[dict[str, Any]]:
        assert self._loop is not None
        req_id = uuid.uuid4().hex[:12]
        fut: asyncio.Future[dict[str, Any]] = self._loop.create_future()
        self._pending_rpcs[req_id] = fut

        async def _driver() -> None:
            try:
                await conn.send(
                    json.dumps(
                        {"v": SDP_VERSION, "type": "EXEC_ACTION", "req_id": req_id, "tool": tool, "args": args, "fast_human": fast_human},
                        ensure_ascii=False,
                    )
                )
                await asyncio.wait_for(asyncio.shield(fut), timeout=timeout)
            except asyncio.TimeoutError:
                self._pending_rpcs.pop(req_id, None)
                if not fut.done():
                    fut.set_result({"status": "error", "error": f"SDP node RPC timed out after {timeout:.1f}s"})
            except Exception as exc:
                self._pending_rpcs.pop(req_id, None)
                if not fut.done():
                    fut.set_result({"status": "error", "error": f"SDP node transport error: {exc}"})

        asyncio.create_task(_driver())
        return fut

    async def _frame_stream_loop(self) -> None:
        interval = 1.0 / self.stream_fps
        last_pc_keyframe = 0.0
        last_ph_keyframe = 0.0
        while True:
            await asyncio.sleep(interval)
            try:
                now = time.monotonic()
                pc_watchers = [
                    c for c in self._clients.values()
                    if c.authenticated and c.role in ("controller", "hybrid") and c.watch_device in ("pc", "both")
                ]
                if pc_watchers:
                    need_kf_pc = any(c.needs_pc_keyframe for c in pc_watchers)
                    poll_pc = need_kf_pc or (now - last_pc_keyframe >= 0.75)
                    frame = await asyncio.to_thread(self.pc_streamer.capture_stream_frame, poll_pc)
                    if frame is not None:
                        enc_pc = await asyncio.to_thread(self.pc_codec.encode, frame.jpeg_bytes, need_kf_pc)
                        if enc_pc is not None:
                            if enc_pc.is_keyframe:
                                last_pc_keyframe = now
                                for c in pc_watchers:
                                    c.needs_pc_keyframe = False
                            self._seq_counter += 1
                            pkt = pack_sdp_binary(
                                enc_pc.frame_type, "pc", enc_pc.width, enc_pc.height, self._seq_counter, enc_pc.payload
                            )
                            await self._relay_binary_to_watchers("pc", pkt)

                if self._phone_endpoint is not None:
                    ph_watchers = [
                        c for c in self._clients.values()
                        if c.authenticated and c.role in ("controller", "hybrid") and c.watch_device in ("phone", "both")
                    ]
                    has_local_ui = bool(self.on_phone_frame_Listeners) and self._phone_endpoint.kind == "adb"
                    if ph_watchers or has_local_ui:
                        need_kf_ph = any(c.needs_phone_keyframe for c in ph_watchers)
                        poll_ph = need_kf_ph or (now - last_ph_keyframe >= 0.75)
                        if self._phone_endpoint.kind == "sdp_node" and not poll_ph:
                            pframe = None
                        else:
                            pframe = await asyncio.to_thread(self._phone_endpoint.streamer.capture_stream_frame, poll_ph)
                        if pframe is not None:
                            if self._phone_endpoint.kind == "adb":
                                for fn in list(self.on_phone_frame_Listeners):
                                    try:
                                        fn(pframe.jpeg_bytes, pframe.width, pframe.height)
                                    except Exception:
                                        pass
                            if ph_watchers:
                                enc_ph = await asyncio.to_thread(self.phone_codec.encode, pframe.jpeg_bytes, need_kf_ph)
                                if enc_ph is not None:
                                    if enc_ph.is_keyframe:
                                        last_ph_keyframe = now
                                        for c in ph_watchers:
                                            c.needs_phone_keyframe = False
                                    self._seq_counter += 1
                                    pkt = pack_sdp_binary(
                                        enc_ph.frame_type, "phone", enc_ph.width, enc_ph.height, self._seq_counter, enc_ph.payload
                                    )
                                    await self._relay_binary_to_watchers("phone", pkt)
            except asyncio.CancelledError:
                return
            except Exception:
                pass

    async def _relay_binary_to_watchers(self, device_id: str, packet: bytes, exclude: Optional[ServerConnection] = None) -> None:
        targets = [
            c.conn for c in list(self._clients.values())
            if c.authenticated and c.conn is not exclude and c.role in ("controller", "hybrid") and c.watch_device in (device_id, "both")
        ]
        if not targets:
            return
        await asyncio.gather(*(t.send(packet) for t in targets), return_exceptions=True)

    def _schedule_state_broadcast(self) -> None:
        snap = self.build_state_snapshot()
        for fn in list(self.on_hub_state_listeners):
            try:
                fn(snap)
            except Exception:
                pass
        self._schedule_json_broadcast(snap)

    def _schedule_json_broadcast(self, payload: dict[str, Any]) -> None:
        if self._loop is None or self._loop.is_closed():
            return
        raw = json.dumps(payload, ensure_ascii=False)

        async def _send_all() -> None:
            targets = [c.conn for c in list(self._clients.values()) if c.authenticated]
            if targets:
                await asyncio.gather(*(t.send(raw) for t in targets), return_exceptions=True)

        self._loop.call_soon_threadsafe(lambda: asyncio.create_task(_send_all()))


class MultiDeviceDispatcher(ToolDispatcher if False else object):  # Resolved dynamically below to avoid circular import
    pass


def _build_multi_device_dispatcher_cls() -> Any:
    from .brain import ToolDispatcher as _BaseToolDispatcher

    class _MultiDeviceDispatcher(_BaseToolDispatcher):
        """Routes `device='pc' | 'phone'` actions with per-device `VisualGrounder(crop_zoom)` and `share_context`."""

        def __init__(
            self,
            actor: DesktopActor,
            grounder: VisualGrounder,
            emit_overlay: Callable[[OverlayEvent], None],
            hub: SkydiveMeshHub,
            coord_profile: str = "norm_1000",
            rsi_engine: Optional[Any] = None,
            model_name: str = "default",
            **kwargs: Any,
        ) -> None:
            super().__init__(
                actor=actor,
                grounder=grounder,
                emit_overlay=emit_overlay,
                coord_profile=coord_profile,
                rsi_engine=rsi_engine,
                model_name=model_name,
                **kwargs,
            )
            self.hub = hub
            self.last_target_device: str = "pc"

        async def dispatch(
            self,
            name: str,
            raw_args: Optional[dict[str, Any]],
            epoch: Optional[int] = None,
            _from_skill: bool = False,
            _already_norm1000: bool = False,
        ) -> dict[str, Any]:
            act_epoch = self.actor.guard.current_epoch if epoch is None else epoch
            aborted, why = self.actor.guard.should_abort(act_epoch)
            if aborted:
                return {"status": "interrupted", "reason": why}

            args = dict(raw_args or {})
            if name in ("grab_context", "undo_last_action"):
                if name == "grab_context":
                    from .frontier import ContextBridge

                    return await asyncio.to_thread(
                        ContextBridge.grab,
                        self.actor,
                        str(args.get("source") or "auto"),
                        int(args.get("max_chars") or 4000),
                        self.hub.vault,
                    )
                return await super().dispatch(name, raw_args, act_epoch, _from_skill=_from_skill, _already_norm1000=_already_norm1000)
            if name == "share_context":
                key = str(args.get("key") or "extracted_info").strip()
                val = str(args.get("value") or "").strip()
                if not val:
                    return {"status": "error", "error": "share_context requires non-empty value"}
                self.hub.vault.put(key, val, source="dive")
                if bool(args.get("copy_clipboard", False)):
                    await asyncio.to_thread(set_system_clipboard_text, val)
                self.emit_overlay(OverlayEvent("toast", {"text": f"🔗 双端共享信息: {key}"}))
                self.hub.record_feed("act", "🔗 SHARED", f"{key} = {val[:80]}")
                return {"status": "ok", "shared": {"key": key, "value": val}}

            default_dev = "phone" if name == "mobile_nav" else "pc"
            target_dev = normalize_device_id(str(args.pop("device", "") or default_dev), default=default_dev)
            self.last_target_device = target_dev
            summary_arg = str(args.get("target") or args.get("text") or args.get("url") or args.get("app") or args.get("button") or "")[:42]

            if target_dev == "pc":
                res = await super().dispatch(name, args, act_epoch, _from_skill=_from_skill, _already_norm1000=_already_norm1000)
                res["device"] = "pc"
                self.hub.record_feed("act", "🖥️ PC", f"{name}({summary_arg})")
                return res

            if target_dev == "phone":
                ep = self.hub.get_phone_endpoint()
                if ep is None:
                    return {
                        "status": "error",
                        "device": "phone",
                        "error": "Android phone screen node is offline. Connect USB/Wireless ADB or SDP phone node, or operate on device='pc'.",
                    }
                args = self.coord_harness.normalize_tool_args(name, args, device="phone")
                grounding_meta: dict[str, Any] = {}
                pg = ep.grounder
                if pg.enabled and name in ("click", "long_press", "type_text") and args.get("target") and args.get("x") is not None and args.get("y") is not None:
                    gres = await pg.refine(str(args["target"]), float(args["x"]), float(args["y"]))
                    grounding_meta["grounding"] = gres.status
                    if gres.status == "grounded":
                        args["x"], args["y"] = gres.x, gres.y
                    elif gres.status == "failed":
                        return {"status": "grounding_failed", "device": "phone", "grounding": "failed", "reason": gres.reason}
                elif pg.enabled and name == "drag":
                    x1 = args.get("x1", args.get("from_x", args.get("start_x")))
                    y1 = args.get("y1", args.get("from_y", args.get("start_y")))
                    x2 = args.get("x2", args.get("to_x", args.get("end_x")))
                    y2 = args.get("y2", args.get("to_y", args.get("end_y")))
                    if args.get("target") and x1 is not None and y1 is not None:
                        g1 = await pg.refine(str(args["target"]), float(x1), float(y1))
                        if g1.status == "grounded":
                            args["x1"], args["y1"] = g1.x, g1.y
                            grounding_meta["grounding"] = "grounded"
                    if args.get("to_target") and x2 is not None and y2 is not None:
                        g2 = await pg.refine(str(args["to_target"]), float(x2), float(y2))
                        if g2.status == "grounded":
                            args["x2"], args["y2"] = g2.x, g2.y
                            grounding_meta["grounding"] = "grounded"

                if hasattr(ep.actor, "execute_async"):
                    res = await ep.actor.execute_async(name, args, act_epoch)
                else:
                    res = await asyncio.to_thread(ep.actor.execute, name, args, act_epoch)
                res.update(grounding_meta)
                res["device"] = "phone"
                if name in ("click", "long_press", "type_text") and args.get("x") is not None and args.get("y") is not None:
                    self.hub.emit_overlay(OverlayEvent("phone_ripple", {"x": float(args["x"]), "y": float(args["y"])}))
                self.hub.record_feed("act", "📱 PHONE", f"{name}({summary_arg})")
                return res

            return {"status": "error", "error": f"Unknown target device {target_dev!r}"}

    return _MultiDeviceDispatcher


MultiDeviceDispatcher = _build_multi_device_dispatcher_cls()


class RemoteSDPNodeClient:
    """Connects an external device (e.g. Android Python/Termux agent or benchmark phone viewport) to `SkydiveMeshHub` over `SDP/1.0`."""

    def __init__(
        self,
        hub_ws_url: str,
        token: str,
        streamer: Any,
        actor: Any,
        device_id: str = "phone",
        label: str = "Android Phone",
        fps: float = 10.0,
    ) -> None:
        self.hub_ws_url = hub_ws_url
        self.token = token
        self.streamer = streamer
        self.actor = actor
        self.device_id = device_id
        self.label = label
        self.fps = max(1.0, min(20.0, fps))
        self._seq = 0
        self.connected_event = asyncio.Event()

    async def _push_frame(self, ws: Any, force: bool = False) -> None:
        frame = await asyncio.to_thread(self.streamer.capture_stream_frame, force)
        if frame is not None:
            self._seq += 1
            pkt = pack_sdp_binary(SDP_FRAME_SCREEN_JPEG, self.device_id, frame.width, frame.height, self._seq, frame.jpeg_bytes)
            await ws.send(pkt)

    async def run(self, stop_event: asyncio.Event) -> None:
        sep = "&" if "?" in self.hub_ws_url else "?"
        url = f"{self.hub_ws_url}{sep}token={urllib.parse.quote(self.token)}"
        while not stop_event.is_set():
            try:
                async with websockets.connect(url, compression=None, max_size=8 * 1024 * 1024) as ws:
                    rect = self.streamer.monitor_rect
                    await ws.send(json.dumps({
                        "v": SDP_VERSION,
                        "type": "HELLO",
                        "token": self.token,
                        "role": "node",
                        "device_id": self.device_id,
                        "label": self.label,
                        "width": rect.width,
                        "height": rect.height,
                    }))
                    await self._push_frame(ws, force=True)
                    self.connected_event.set()

                    async def _sender() -> None:
                        interval = 1.0 / self.fps
                        while not stop_event.is_set():
                            await asyncio.sleep(interval)
                            await self._push_frame(ws, force=False)

                    send_task = asyncio.create_task(_sender())
                    try:
                        async for raw in ws:
                            if stop_event.is_set():
                                break
                            if isinstance(raw, (bytes, bytearray)):
                                continue
                            msg = json.loads(str(raw))
                            mtype = msg.get("type")
                            if mtype in ("WELCOME", "STATE_SYNC") and msg.get("collab_mode") and hasattr(self.actor, "collab_mode"):
                                try:
                                    self.actor.collab_mode = CollabMode(str(msg["collab_mode"]))
                                except Exception:
                                    pass
                            elif mtype == "EXEC_ACTION":
                                req_id = msg.get("req_id", "")
                                tool = str(msg.get("tool", ""))
                                args = dict(msg.get("args") or {})
                                is_fast = bool(msg.get("fast_human", False))
                                if is_fast and hasattr(self.actor, "_dispatch"):
                                    ep = getattr(getattr(self.actor, "guard", None), "current_epoch", 0)
                                    res = await asyncio.to_thread(self.actor._dispatch, tool, args, ep)
                                elif is_fast and hasattr(self.actor, "_dispatch_input"):
                                    ep = getattr(getattr(self.actor, "guard", None), "current_epoch", 0)
                                    res = await asyncio.to_thread(self.actor._dispatch_input, tool, args, ep)
                                else:
                                    res = await asyncio.to_thread(self.actor.execute, tool, args)
                                    # Crucial FIFO invariant for AI steps: push fresh post-action binary frame BEFORE ACTION_RESULT!
                                    await self._push_frame(ws, force=True)
                                await ws.send(json.dumps({
                                    "v": SDP_VERSION,
                                    "type": "ACTION_RESULT",
                                    "req_id": req_id,
                                    "result": res,
                                }, ensure_ascii=False))
                    finally:
                        send_task.cancel()
            except asyncio.CancelledError:
                return
            except Exception:
                self.connected_event.clear()
                if stop_event.is_set():
                    return
                await asyncio.sleep(0.8)
