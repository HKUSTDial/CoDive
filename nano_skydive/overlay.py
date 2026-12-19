"""Click-through transparent desktop HUD overlay (breathing aura, ripples, tutor boxes/arrows)."""

from __future__ import annotations

import ctypes
import math
import queue
import sys
import time
from dataclasses import dataclass
from typing import Optional

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import (
    QColor,
    QFont,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
)
from PyQt6.QtWidgets import QWidget

from .protocol import AgentState, MonitorRect, OverlayEvent

STATE_COLORS: dict[AgentState, tuple[int, int, int]] = {
    AgentState.IDLE: (120, 130, 145),
    AgentState.WATCHING: (56, 189, 248),   # Sky cyan
    AgentState.ACTING: (99, 102, 241),     # Electric indigo
    AgentState.GUIDING: (16, 185, 129),    # Emerald tutor green
    AgentState.PAUSED: (245, 158, 11),     # Amber human takeover
    AgentState.STOPPED: (239, 68, 68),     # Red emergency stop
}


@dataclass
class _Ripple:
    x: float
    y: float
    label: str
    born: float
    ttl: float = 0.85


@dataclass
class _Pointer:
    x: float
    y: float
    label: str
    born: float
    ttl: float = 8.0


@dataclass
class _HighlightBox:
    x: float
    y: float
    w: float
    h: float
    label: str
    born: float
    ttl: float = 10.0


class NullOverlay:
    """Headless no-op overlay for CLI `--no-overlay` mode and automated unit tests."""

    def push(self, event: OverlayEvent) -> None:
        pass

    def close(self) -> None:
        pass


class SkydiveOverlay(QWidget):
    """Frameless, always-on-top, OS click-through HUD rendered over the target monitor."""

    def __init__(self, monitor: MonitorRect, exclude_from_capture: bool = True) -> None:
        super().__init__(None)
        self._monitor = monitor
        self._exclude_from_capture = exclude_from_capture
        self._queue: queue.Queue[OverlayEvent] = queue.Queue()
        self._state = AgentState.WATCHING
        self._status_detail = "Ready"
        self._toast_text = ""
        self._toast_until = 0.0
        self._ripples: list[_Ripple] = []
        self._pointers: list[_Pointer] = []
        self._boxes: list[_HighlightBox] = []
        self._t0 = time.monotonic()

        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        self._sync_geometry()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(33)  # ~30 FPS low-overhead smooth animation

    def _sync_geometry(self) -> None:
        screens = QGuiApplication.screens()
        for scr in screens:
            g = scr.geometry()
            dpr = scr.devicePixelRatio()
            if abs(g.x() * dpr - self._monitor.left) < 32 and abs(g.y() * dpr - self._monitor.top) < 32:
                self.setGeometry(g)
                return
        if screens:
            self.setGeometry(screens[0].geometry())
        else:
            self.setGeometry(self._monitor.left, self._monitor.top, self._monitor.width, self._monitor.height)

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        self._apply_win32_passthrough()

    def _apply_win32_passthrough(self) -> None:
        if sys.platform != "win32":
            return
        try:
            hwnd = int(self.winId())
            user32 = ctypes.windll.user32
            gwl_exstyle = -20
            ws_ex_flags = 0x00080000 | 0x00000020 | 0x00000080 | 0x08000000
            get_long = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
            set_long = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
            cur = get_long(hwnd, gwl_exstyle)
            set_long(hwnd, gwl_exstyle, cur | ws_ex_flags)
            if self._exclude_from_capture:
                # WDA_EXCLUDEFROMCAPTURE = 0x00000011 prevents AI screenshots seeing our own HUD
                user32.SetWindowDisplayAffinity(hwnd, 0x00000011)
        except Exception:
            pass

    def push(self, event: OverlayEvent) -> None:
        self._queue.put_nowait(event)

    def _to_logical(self, px: float, py: float) -> tuple[float, float]:
        dpr = max(1.0, float(self.devicePixelRatioF()))
        return px / dpr, py / dpr

    def _tick(self) -> None:
        now = time.monotonic()
        while True:
            try:
                ev = self._queue.get_nowait()
            except queue.Empty:
                break
            self._handle_event(ev, now)

        self._ripples = [r for r in self._ripples if (now - r.born) < r.ttl]
        self._pointers = [p for p in self._pointers if (now - p.born) < p.ttl]
        self._boxes = [b for b in self._boxes if (now - b.born) < b.ttl]
        self.update()

    def _handle_event(self, ev: OverlayEvent, now: float) -> None:
        p = ev.payload
        if ev.kind == "state":
            st = p.get("state")
            if isinstance(st, AgentState):
                self._state = st
            elif isinstance(st, str) and st in AgentState.__members__:
                self._state = AgentState[st]
            self._status_detail = str(p.get("reason", "")) or self._state.value
        elif ev.kind == "ripple":
            lx, ly = self._to_logical(float(p["x"]), float(p["y"]))
            self._ripples.append(_Ripple(lx, ly, str(p.get("label", "")), now))
        elif ev.kind == "pointer":
            lx, ly = self._to_logical(float(p["x"]), float(p["y"]))
            self._pointers = [_Pointer(lx, ly, str(p.get("label", "")), now)]
        elif ev.kind == "box":
            lx, ly = self._to_logical(float(p["x"]), float(p["y"]))
            lw, lh = self._to_logical(float(p["w"]), float(p["h"]))
            self._boxes = [_HighlightBox(lx, ly, lw, lh, str(p.get("label", "")), now)]
        elif ev.kind == "clear":
            self._pointers.clear()
            self._boxes.clear()
        elif ev.kind == "toast":
            self._toast_text = str(p.get("text", ""))
            self._toast_until = now + float(p.get("duration", 3.2))

    def paintEvent(self, event) -> None:  # type: ignore[override]
        now = time.monotonic()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        r, g, b = STATE_COLORS.get(self._state, (56, 189, 248))

        # 1. Breathing Skydive perimeter aura
        pulse = 0.55 + 0.45 * math.sin((now - self._t0) * 3.0)
        if self._state != AgentState.IDLE:
            for i, thickness in enumerate((10.0, 5.0, 2.0)):
                alpha = int((24 + i * 38) * pulse)
                pen = QPen(QColor(r, g, b, min(220, alpha)), thickness)
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                half = thickness / 2.0
                painter.drawRoundedRect(QRectF(half, half, w - thickness, h - thickness), 12.0, 12.0)

        # 2. Top floating status pill
        self._draw_status_pill(painter, w, now, (r, g, b))

        # 3. Tutor highlight boxes
        for box in self._boxes:
            self._draw_highlight_box(painter, box, now)

        # 4. Tutor animated pointers
        for ptr in self._pointers:
            self._draw_pointer(painter, ptr, now)

        # 5. Click ripples
        for rip in self._ripples:
            self._draw_ripple(painter, rip, now, (r, g, b))
        painter.end()

    def _draw_status_pill(self, painter: QPainter, w: float, now: float, rgb: tuple[int, int, int]) -> None:
        toast = f"  ·  {self._toast_text}" if now < self._toast_until and self._toast_text else ""
        detail = f" ({self._status_detail})" if self._status_detail and self._status_detail != self._state.value else ""
        label = f"Nano-Skydive · {self._state.value}{detail}{toast}   [Esc×2 Stop | F9 Pause]"

        font = QFont("Segoe UI", 10, QFont.Weight.DemiBold)
        painter.setFont(font)
        fm = painter.fontMetrics()
        tw = fm.horizontalAdvance(label) + 42
        pill_rect = QRectF((w - tw) / 2.0, 14.0, tw, 32.0)

        painter.setPen(QPen(QColor(rgb[0], rgb[1], rgb[2], 170), 1.5))
        painter.setBrush(QColor(15, 23, 42, 210))
        painter.drawRoundedRect(pill_rect, 16.0, 16.0)

        # Status dot
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(rgb[0], rgb[1], rgb[2], 245))
        painter.drawEllipse(QPointF(pill_rect.left() + 16.0, pill_rect.center().y()), 5.0, 5.0)

        painter.setPen(QColor(241, 245, 249, 240))
        text_rect = QRectF(pill_rect.left() + 28.0, pill_rect.top(), pill_rect.width() - 36.0, pill_rect.height())
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)

    def _draw_ripple(self, painter: QPainter, rip: _Ripple, now: float, rgb: tuple[int, int, int]) -> None:
        prog = max(0.0, min(1.0, (now - rip.born) / rip.ttl))
        alpha = int(235 * (1.0 - prog))
        radius = 8.0 + 44.0 * prog
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(rgb[0], rgb[1], rgb[2], alpha), 2.8))
        painter.drawEllipse(QPointF(rip.x, rip.y), radius, radius)
        painter.setPen(QPen(QColor(255, 255, 255, int(alpha * 0.8)), 1.5))
        painter.drawEllipse(QPointF(rip.x, rip.y), radius * 0.45, radius * 0.45)

    def _draw_highlight_box(self, painter: QPainter, box: _HighlightBox, now: float) -> None:
        pulse = 0.7 + 0.3 * math.sin(now * 5.0)
        rect = QRectF(box.x, box.y, box.w, box.h)
        painter.setBrush(QColor(16, 185, 129, int(28 * pulse)))
        painter.setPen(QPen(QColor(16, 185, 129, int(235 * pulse)), 2.6))
        painter.drawRoundedRect(rect, 8.0, 8.0)
        if box.label:
            self._draw_caption(painter, box.x, max(54.0, box.y - 34.0), box.label, QColor(16, 185, 129))

    def _draw_pointer(self, painter: QPainter, ptr: _Pointer, now: float) -> None:
        bounce = 7.0 * abs(math.sin(now * 4.5))
        pulse_r = 12.0 + 5.0 * math.sin(now * 5.0)
        color = QColor(16, 185, 129, 235)

        # Target reticle
        painter.setBrush(QColor(16, 185, 129, 45))
        painter.setPen(QPen(color, 2.4))
        painter.drawEllipse(QPointF(ptr.x, ptr.y), pulse_r, pulse_r)
        painter.setBrush(color)
        painter.drawEllipse(QPointF(ptr.x, ptr.y), 3.5, 3.5)

        # Angled pointer arrow coming from upper-right (or upper-left near right edge)
        dx = -1.0 if ptr.x > self.width() * 0.75 else 1.0
        tip = QPointF(ptr.x + dx * (16.0 + bounce), ptr.y - (16.0 + bounce))
        tail = QPointF(tip.x() + dx * 38.0, tip.y() - 38.0)
        painter.setPen(QPen(color, 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(tail, tip)

        head = QPolygonF(
            [
                tip,
                QPointF(tip.x() + dx * 13.0, tip.y() - 3.0),
                QPointF(tip.x() + dx * 3.0, tip.y() - 13.0),
            ]
        )
        painter.setBrush(color)
        painter.drawPolygon(head)

        if ptr.label:
            cx = tail.x() + (8.0 if dx > 0 else -180.0)
            self._draw_caption(painter, max(12.0, cx), max(54.0, tail.y() - 16.0), ptr.label, QColor(16, 185, 129))

    def _draw_caption(self, painter: QPainter, x: float, y: float, text: str, accent: QColor) -> None:
        font = QFont("Segoe UI", 10, QFont.Weight.Bold)
        painter.setFont(font)
        fm = painter.fontMetrics()
        tw = min(420, fm.horizontalAdvance(text) + 26)
        x = max(10.0, min(float(self.width()) - tw - 10.0, x))
        rect = QRectF(x, y, tw, 28.0)
        grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
        grad.setColorAt(0.0, QColor(15, 23, 42, 230))
        grad.setColorAt(1.0, QColor(30, 41, 59, 230))
        path = QPainterPath()
        path.addRoundedRect(rect, 8.0, 8.0)
        painter.fillPath(path, grad)
        painter.setPen(QPen(accent, 1.6))
        painter.drawRoundedRect(rect, 8.0, 8.0)
        painter.setPen(QColor(248, 250, 252))
        painter.drawText(
            QRectF(rect.left() + 12.0, rect.top(), rect.width() - 20.0, rect.height()),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            fm.elidedText(text, Qt.TextElideMode.ElideRight, int(rect.width() - 20)),
        )
