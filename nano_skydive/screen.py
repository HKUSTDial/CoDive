"""DPI-aware screen capture, frame-diff deduplication, and 0..1000 coordinate mapping."""

from __future__ import annotations

import ctypes
import io
import sys
import threading
import time
from typing import Any, Optional

import mss
import numpy as np
from PIL import Image, ImageDraw, ImageGrab

from .protocol import MonitorRect, ScreenFrame

NORM_SCALE = 1000.0
_MSS_CLS = getattr(mss, "MSS", mss.mss)


def enable_dpi_awareness() -> None:
    """Align physical pixels across mss, OS mouse events, and Qt on high-DPI displays."""
    if sys.platform != "win32":
        return
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


class CoordinateMapper:
    """Maps normalized [0, 1000] model coordinates <-> physical desktop pixel coordinates."""

    def __init__(self, monitor: MonitorRect) -> None:
        self.monitor = monitor

    def update_monitor(self, monitor: MonitorRect) -> None:
        self.monitor = monitor

    def to_screen(self, norm_x: float, norm_y: float) -> tuple[int, int]:
        nx = max(0.0, min(NORM_SCALE, float(norm_x)))
        ny = max(0.0, min(NORM_SCALE, float(norm_y)))
        w = max(1, self.monitor.width - 1)
        h = max(1, self.monitor.height - 1)
        px = self.monitor.left + round((nx / NORM_SCALE) * w)
        py = self.monitor.top + round((ny / NORM_SCALE) * h)
        return px, py

    def to_monitor_local(self, norm_x: float, norm_y: float) -> tuple[int, int]:
        px, py = self.to_screen(norm_x, norm_y)
        return px - self.monitor.left, py - self.monitor.top

    def to_norm(self, screen_x: int, screen_y: int) -> tuple[float, float]:
        w = max(1, self.monitor.width - 1)
        h = max(1, self.monitor.height - 1)
        nx = ((screen_x - self.monitor.left) / w) * NORM_SCALE
        ny = ((screen_y - self.monitor.top) / h) * NORM_SCALE
        return (
            round(max(0.0, min(NORM_SCALE, nx)), 2),
            round(max(0.0, min(NORM_SCALE, ny)), 2),
        )


class ScreenStreamer:
    """Captures low-overhead JPEG frames with frame-difference filtering and high-res snapshots."""

    def __init__(
        self,
        monitor_index: int = 1,
        max_dim: int = 1280,
        jpeg_quality: int = 72,
        diff_threshold: float = 2.5,
        heartbeat_sec: float = 5.0,
    ) -> None:
        self.monitor_index = monitor_index
        self.max_dim = max_dim
        self.jpeg_quality = jpeg_quality
        self.diff_threshold = diff_threshold
        self.heartbeat_sec = heartbeat_sec
        self._prev_thumb: Optional[np.ndarray] = None
        self._last_emit_ts: float = 0.0
        self._last_valid_pil: Optional[Image.Image] = None
        self.display_locked: bool = False
        self._tls = threading.local()
        self._cached_monitor: MonitorRect = self.probe_monitor()

    def _get_sct(self) -> Any:
        sct = getattr(self._tls, "sct", None)
        if sct is None:
            sct = _MSS_CLS()
            self._tls.sct = sct
        return sct

    def _reset_sct(self) -> None:
        sct = getattr(self._tls, "sct", None)
        if sct is not None:
            try:
                sct.close()
            except Exception:
                pass
        self._tls.sct = None

    def probe_monitor(self) -> MonitorRect:
        sct = self._get_sct()
        monitors = sct.monitors
        idx = self.monitor_index if 0 <= self.monitor_index < len(monitors) else 1
        if idx >= len(monitors):
            idx = 0
        m = monitors[idx]
        self._cached_monitor = MonitorRect(int(m["left"]), int(m["top"]), int(m["width"]), int(m["height"]))
        return self._cached_monitor

    @property
    def monitor_rect(self) -> MonitorRect:
        return self._cached_monitor

    def _grab_pil(self) -> tuple[Image.Image, MonitorRect]:
        sct = self._get_sct()
        monitors = sct.monitors
        idx = self.monitor_index if 0 <= self.monitor_index < len(monitors) else 1
        if idx >= len(monitors):
            idx = 0
        m = monitors[idx]
        rect = MonitorRect(int(m["left"]), int(m["top"]), int(m["width"]), int(m["height"]))
        self._cached_monitor = rect
        try:
            raw = sct.grab(m)
            img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
            self._last_valid_pil = img
            self.display_locked = False
            return img, rect
        except Exception:
            # Purge stale thread-local GDI HDC (recovers automatically after UAC / display unlock)
            self._reset_sct()
            try:
                fresh_sct = self._get_sct()
                raw = fresh_sct.grab(m)
                img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
                self._last_valid_pil = img
                self.display_locked = False
                return img, rect
            except Exception:
                pass
            try:
                bbox = (rect.left, rect.top, rect.left + rect.width, rect.top + rect.height)
                img = ImageGrab.grab(bbox=bbox, all_screens=True).convert("RGB")
                self._last_valid_pil = img
                self.display_locked = False
                return img, rect
            except Exception:
                self.display_locked = True
                if self._last_valid_pil is not None:
                    return self._last_valid_pil.copy(), rect
                fallback = Image.new("RGB", (max(320, rect.width), max(240, rect.height)), (15, 23, 42))
                draw = ImageDraw.Draw(fallback)
                draw.text((40, 40), "Windows Display Locked / Secure Desktop (GDI Paused)", fill=(148, 163, 184))
                return fallback, rect

    def capture_stream_frame(self, force: bool = False) -> Optional[ScreenFrame]:
        """Grab a resized JPEG frame; returns None if screen hasn't meaningfully changed."""
        now = time.monotonic()
        img, rect = self._grab_pil()

        thumb = np.asarray(img.resize((64, 36), Image.Resampling.BILINEAR), dtype=np.float32)
        if self._prev_thumb is None:
            diff_score = 100.0
        else:
            diff_score = float(np.mean(np.abs(thumb - self._prev_thumb)))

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
        """Fast 64x36 float32 thumbnail (~8ms) for pre/post action execution verification."""
        img, _ = self._grab_pil()
        return np.asarray(img.resize((64, 36), Image.Resampling.BILINEAR), dtype=np.float32)

    def capture_high_res(self, max_dim: int = 2048, quality: int = 88) -> ScreenFrame:
        """Grab a sharp high-resolution frame on demand for System-2 coordinate grounding."""
        img, rect = self._grab_pil()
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
        """Grab a strict 1:1 pixel-square native-res zoomed ROI patch around normalized (center_x, center_y)."""
        img, _ = self._grab_pil()
        return crop_square_zoom_pil(img, center_x, center_y, half_span=half_span, quality=quality)


def crop_square_zoom_pil(
    img: Image.Image, center_x: float, center_y: float, half_span: float = 180.0, quality: int = 92
) -> tuple[bytes, float, float, float, float]:
    """Extract an aspect-distortion-free 1:1 square pixel crop (2026 UI-Zoomer geometry) and its [0..1000] bounds."""
    w, h = max(16, img.width), max(16, img.height)
    span = max(80.0, min(560.0, float(half_span) * 2.0))
    cx = max(0.0, min(NORM_SCALE, float(center_x)))
    cy = max(0.0, min(NORM_SCALE, float(center_y)))

    side_px = max(24, min(w, h, round(min(w, h) * (span / NORM_SCALE))))
    cpx = round((cx / NORM_SCALE) * w)
    cpy = round((cy / NORM_SCALE) * h)

    px0 = max(0, min(w - side_px, cpx - side_px // 2))
    py0 = max(0, min(h - side_px, cpy - side_px // 2))
    px1 = min(w, px0 + side_px)
    py1 = min(h, py0 + side_px)

    x0 = round((px0 / float(w)) * NORM_SCALE, 2)
    y0 = round((py0 / float(h)) * NORM_SCALE, 2)
    x1 = round((px1 / float(w)) * NORM_SCALE, 2)
    y1 = round((py1 / float(h)) * NORM_SCALE, 2)

    patch = img.crop((px0, py0, px1, py1))
    if patch.width < 640:
        up = 640.0 / float(max(1, patch.width))
        patch = patch.resize((round(patch.width * up), round(patch.height * up)), Image.Resampling.LANCZOS)

    buf = io.BytesIO()
    patch.save(buf, format="JPEG", quality=quality)
    return buf.getvalue(), x0, y0, x1, y1
