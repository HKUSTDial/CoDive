"""Apple-minimalist translucent HUD, Spotlight floating dock, Stage Pop-Up, and Continuity Phone Mirror."""

from __future__ import annotations

import ctypes
import math
import queue
import sys
import threading
import time
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from PyQt6.QtCore import QEasingCurve, QEvent, QPoint, QPointF, QRectF, Qt, QTimer, QUrl, QVariantAnimation
from PyQt6.QtGui import (
    QColor,
    QFont,
    QGuiApplication,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
)
from PyQt6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .onboarding import (
    DEEPSEEK_DEFAULT_BASE_URL,
    DEEPSEEK_DEFAULT_MODEL,
    DEEPSEEK_KEY_PORTAL_URL,
    clean_pasted_api_key,
    save_user_settings,
    verify_deepseek_api_key,
)
from .protocol import AgentState, CollabMode, MonitorRect, OverlayEvent
from .qr_mini import encode_qr_matrix

APPLE_FONT_CSS = "'SF Pro Display', 'SF Pro Text', 'Inter', 'PingFang SC', 'Segoe UI Variable', 'Microsoft YaHei UI', sans-serif"

# Cupertino Dark Mode System Accents
STATE_COLORS: dict[AgentState, tuple[int, int, int]] = {
    AgentState.IDLE: (142, 142, 147),      # Apple System Gray (#8E8E93)
    AgentState.WATCHING: (10, 132, 255),   # Apple System Blue (#0A84FF)
    AgentState.ACTING: (94, 92, 230),      # Apple System Indigo (#5E5CE6)
    AgentState.GUIDING: (48, 209, 88),     # Apple System Mint (#30D158)
    AgentState.PAUSED: (255, 159, 10),     # Apple System Amber (#FF9F0A)
    AgentState.STOPPED: (255, 69, 58),     # Apple System Red (#FF453A)
}


def _paint_glass_surface(
    widget: QWidget,
    radius: float = 22.0,
    pad: float = 8.0,
    bg_alpha: int = 234,
    rim_alpha: int = 38,
) -> None:
    """Paint a single-layer anti-aliased Apple obsidian glass surface with soft shadow & zero border overlap."""
    p = QPainter(widget)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    w, h = float(widget.width()), float(widget.height())
    base = QRectF(pad, pad - 1.0, max(10.0, w - pad * 2), max(10.0, h - pad * 2))

    # Feathered multi-ring ambient shadow (replaces QGraphicsDropShadowEffect to eliminate Windows DWM double-border!)
    p.setPen(Qt.PenStyle.NoPen)
    for spread, y_off, alpha in ((6.0, 4.0, 10), (4.0, 3.0, 16), (2.2, 2.0, 24), (1.0, 1.0, 32)):
        sr = base.adjusted(-spread, -spread + y_off, spread, spread + y_off)
        p.setBrush(QColor(0, 0, 0, alpha))
        p.drawRoundedRect(sr, radius + spread * 0.7, radius + spread * 0.7)

    # Obsidian frosted body + single 1.0px specular hairline
    p.setBrush(QColor(24, 24, 28, bg_alpha))
    p.setPen(QPen(QColor(255, 255, 255, rim_alpha), 1.0))
    p.drawRoundedRect(base, radius, radius)
    p.end()


def _traffic_dot(hex_color: str, tip: str, callback: Callable[[], None]) -> QPushButton:
    btn = QPushButton("")
    btn.setToolTip(tip)
    btn.setFixedSize(12, 12)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setStyleSheet(
        f"QPushButton {{ background: {hex_color}; border: 0.5px solid rgba(0,0,0,65); border-radius: 6px; }}"
        "QPushButton:hover { border: 1px solid rgba(255,255,255,190); }"
    )
    btn.clicked.connect(callback)
    return btn


@dataclass
class _Ripple:
    x: float
    y: float
    label: str
    born: float
    ttl: float = 0.80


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


class SkydiveCommandBar(QWidget):
    """Apple Spotlight minimalist single-dialog capsule with smooth 60fps elastic expand/collapse animation."""

    def __init__(
        self,
        monitor_geo,
        initial_mode: CollabMode,
        on_submit_command: Callable[[str], None],
        on_toggle_mic: Callable[[bool], None],
        on_toggle_tts: Callable[[bool], None],
        on_toggle_pause: Callable[[], None],
        on_quit: Callable[[], None],
        on_toggle_mesh: Optional[Callable[[], None]] = None,
        on_toggle_bg_mode: Optional[Callable[[bool], None]] = None,
        on_toggle_popup: Optional[Callable[[], None]] = None,
        on_toggle_rsi: Optional[Callable[[bool], None]] = None,
        on_open_apikey: Optional[Callable[[], None]] = None,
        rsi_active: bool = True,
        rsi_skills_count: int = 0,
        background_mode: bool = True,
        exclude_from_capture: bool = True,
        mic_active: bool = False,
        tts_active: bool = True,
        simple_ui: bool = True,
    ) -> None:
        super().__init__(None)
        self._exclude_from_capture = exclude_from_capture
        self._simple_ui = bool(simple_ui)
        self._monitor_geo = monitor_geo
        self._on_submit = on_submit_command
        self._on_toggle_mic = on_toggle_mic
        self._on_toggle_tts = on_toggle_tts
        self._on_toggle_pause = on_toggle_pause
        self._on_quit = on_quit
        self._on_toggle_mesh = on_toggle_mesh
        self._on_toggle_bg_mode = on_toggle_bg_mode
        self._on_toggle_popup = on_toggle_popup
        self._on_toggle_rsi = on_toggle_rsi
        self._on_open_apikey = on_open_apikey
        self._rsi_active = bool(rsi_active)
        self._rsi_skills_count = int(rsi_skills_count)
        self._rsi_policies_count = 0
        self._rsi_affordances_count = 0
        self._bg_mode = bool(background_mode)
        self._bg_busy = False
        self._mic_active = mic_active
        self._tts_active = tts_active
        self._active_mode = initial_mode
        self._recording_demo = False
        self._proactive_ready = False
        self._collab_waiting = False
        self._region_active = False
        self._drawer_open = False
        self._hovered = False
        self._drag_offset: Optional[QPoint] = None
        self._last_external_hwnd: int = 0
        self._agent_state: AgentState = AgentState.WATCHING
        self._player = None
        self._audio_out = None

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        self._w_compact = min(445, max(345, monitor_geo.width() - 80))
        self._w_focused = min(620, max(460, monitor_geo.width() - 60))
        drawer_target = (735 if on_toggle_mesh else 685) if self._simple_ui else (995 if on_toggle_mesh else 935)
        self._w_drawer = min(drawer_target, max(620, monitor_geo.width() - 40))
        self._bar_h = 60

        self._anchor_cx = monitor_geo.x() + monitor_geo.width() // 2
        self._anchor_y = monitor_geo.y() + monitor_geo.height() - 92
        self.setFixedSize(self._w_compact, self._bar_h)
        self.move(self._anchor_cx - self._w_compact // 2, self._anchor_y)

        self._width_anim = QVariantAnimation(self)
        self._width_anim.setDuration(230)
        self._width_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._width_anim.valueChanged.connect(self._apply_animated_width)

        self._collapse_timer = QTimer(self)
        self._collapse_timer.setSingleShot(True)
        self._collapse_timer.timeout.connect(self._sync_target_width)

        outer = QHBoxLayout(self)
        outer.setContentsMargins(20, 12, 18, 14)
        outer.setSpacing(7)

        # 1. Breathing Status Dot (drag handle)
        self.status_dot = QLabel("")
        self.status_dot.setFixedSize(8, 8)
        self.status_dot.setToolTip("按住可拖动")
        self.status_dot.setCursor(Qt.CursorShape.SizeAllCursor)
        self._set_dot_rgb(STATE_COLORS[AgentState.WATCHING])
        outer.addWidget(self.status_dot)

        # 2. Minimalist Circular Mic Icon
        self.mic_btn = QPushButton()
        self.mic_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mic_btn.setFixedHeight(26)
        self.mic_btn.clicked.connect(self._click_mic)
        outer.addWidget(self.mic_btn)

        # 3. Seamless Single-Dialog Spotlight Input (Unified Auto+Collab!)
        self._default_placeholder = "打字或点左侧语音，告诉我你想做什么…"
        self.input = QLineEdit()
        self.input.setPlaceholderText(self._default_placeholder)
        self.input.setFixedHeight(30)
        self.input.setStyleSheet(
            f"QLineEdit {{ background: transparent; color: #F5F5F7; border: none; "
            f"padding: 0 4px; font-size: 13.5px; font-family: {APPLE_FONT_CSS}; "
            "selection-background-color: #0A84FF; }"
        )
        self.input.returnPressed.connect(self._submit_input)
        self.input.installEventFilter(self)
        outer.addWidget(self.input, stretch=1)

        # Smart Morphing Send / Stop Primary Button (eliminates guessing Enter or Escx2 for novices!)
        self.action_btn = QPushButton("发送")
        self.action_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.action_btn.setFixedHeight(26)
        self.action_btn.setToolTip("发送指令")
        self.action_btn.clicked.connect(self._click_primary_action)
        outer.addWidget(self.action_btn)

        # Optional transient continue pill (only shown on explicit sensitive checkpoint)
        self.continue_btn = QPushButton("继续")
        self.continue_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.continue_btn.setFixedHeight(24)
        self.continue_btn.setStyleSheet(self._pill_css("rgba(10, 132, 255, 220)", "#FFFFFF", "rgba(255,255,255,40)"))
        self.continue_btn.clicked.connect(self._click_continue)
        self.continue_btn.hide()
        outer.addWidget(self.continue_btn)

        # 4. Collapsible Secondary Tray (hidden by default so bar stays a pure single dialog!)
        self.drawer = QWidget(self)
        self.drawer.setStyleSheet("background: transparent; border: none;")
        d_lay = QHBoxLayout(self.drawer)
        d_lay.setContentsMargins(0, 0, 0, 0)
        d_lay.setSpacing(5)

        self.popup_btn = QPushButton("视窗")
        self.popup_btn.setToolTip("打开 / 收起后台实时工作台小窗 (快捷键 F10)")
        self.popup_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.popup_btn.setFixedHeight(24)
        if self._on_toggle_popup is not None:
            self.popup_btn.clicked.connect(self._on_toggle_popup)
        else:
            self.popup_btn.clicked.connect(lambda: self._on_submit("/popup"))
        d_lay.addWidget(self.popup_btn)

        self.bg_mode_btn = QPushButton()
        self.bg_mode_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.bg_mode_btn.setFixedHeight(24)
        self.bg_mode_btn.clicked.connect(self._click_bg_mode)
        d_lay.addWidget(self.bg_mode_btn)

        # Single lightweight Teach toggle (Auto & Collab are unified by default!)
        self._mode_btns: dict[CollabMode, QPushButton] = {}
        self.teach_btn = QPushButton("教学")
        self.teach_btn.setToolTip("切换屏幕教学指引模式（只画框指路，不替你点击）")
        self.teach_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.teach_btn.setFixedHeight(24)
        self.teach_btn.clicked.connect(self._toggle_teach_mode)
        self._mode_btns[CollabMode.TEACH] = self.teach_btn
        d_lay.addWidget(self.teach_btn)

        self.imitate_btn = QPushButton("示范")
        self.imitate_btn.setToolTip("录制点击示范轨迹，由 AI 自动接力")
        self.imitate_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.imitate_btn.setFixedHeight(24)
        self.imitate_btn.clicked.connect(self._click_imitate)
        d_lay.addWidget(self.imitate_btn)

        self.rsi_btn = QPushButton("✦ 进化")
        self.rsi_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.rsi_btn.setFixedHeight(24)
        self.rsi_btn.clicked.connect(self._click_rsi)
        d_lay.addWidget(self.rsi_btn)

        self.region_btn = QPushButton("⌖ 框选")
        self.region_btn.setToolTip("屏幕框选聚焦 (F8)：圈出局部区域指哪办哪，框外隐私自动隔离")
        self.region_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.region_btn.setFixedHeight(24)
        self.region_btn.clicked.connect(self._click_region)
        d_lay.addWidget(self.region_btn)

        self.mesh_btn = QPushButton("多端")
        self.mesh_btn.setToolTip("打开设备协同面板 (Android ↔ PC)")
        self.mesh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mesh_btn.setFixedHeight(24)
        self.mesh_btn.setStyleSheet(self._pill_css("rgba(255, 255, 255, 13)", "#AEAEB2", "rgba(255, 255, 255, 18)"))
        if self._on_toggle_mesh is not None:
            self.mesh_btn.clicked.connect(self._on_toggle_mesh)
        else:
            self.mesh_btn.hide()
        d_lay.addWidget(self.mesh_btn)

        self.tts_btn = QPushButton()
        self.tts_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.tts_btn.setFixedSize(24, 24)
        self.tts_btn.setToolTip("切换语音播报")
        self.tts_btn.clicked.connect(self._click_tts)
        d_lay.addWidget(self.tts_btn)

        self.undo_btn = QPushButton("↶ 撤回" if self._simple_ui else "↶")
        self.undo_btn.setToolTip("撤回上一步操作")
        self.undo_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        if self._simple_ui:
            self.undo_btn.setFixedHeight(24)
            self.undo_btn.setStyleSheet(self._pill_css("rgba(255, 255, 255, 13)", "#D1D1D6", "rgba(255, 255, 255, 20)"))
        else:
            self.undo_btn.setFixedSize(24, 24)
            self.undo_btn.setStyleSheet(self._circle_btn_css("rgba(255, 255, 255, 14)", "#AEAEB2"))
        self.undo_btn.clicked.connect(self._click_undo)
        d_lay.addWidget(self.undo_btn)

        self.apikey_btn = QPushButton("🔑 密钥")
        self.apikey_btn.setToolTip("填写或更换 DeepSeek API 密钥")
        self.apikey_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.apikey_btn.setFixedHeight(24)
        self.apikey_btn.setStyleSheet(self._pill_css("rgba(255, 255, 255, 13)", "#D1D1D6", "rgba(255, 255, 255, 20)"))
        self.apikey_btn.clicked.connect(self._click_apikey)
        d_lay.addWidget(self.apikey_btn)

        self.pause_btn = QPushButton("⏸")
        self.pause_btn.setToolTip("暂停 / 恢复 (F9)")
        self.pause_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pause_btn.setFixedSize(24, 24)
        self.pause_btn.setStyleSheet(self._circle_btn_css("rgba(255, 255, 255, 14)", "#AEAEB2"))
        self.pause_btn.clicked.connect(self._on_toggle_pause)
        d_lay.addWidget(self.pause_btn)

        # In foolproof novice mode (`simple_ui=True`), hide geek/developer pills so only 4 clear actions show!
        if self._simple_ui:
            for adv_btn in (
                self.bg_mode_btn,
                self.imitate_btn,
                self.rsi_btn,
                self.region_btn,
                self.tts_btn,
                self.pause_btn,
            ):
                adv_btn.hide()

        self.drawer.hide()
        outer.addWidget(self.drawer)

        # 5. Subtle `⋯` Drawer Toggle + Quiet `×` Close
        self.more_btn = QPushButton("⋯")
        self.more_btn.setToolTip("展开 / 收起快捷工具 (F10 可直接打开后台视窗)")
        self.more_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.more_btn.setFixedSize(25, 25)
        self.more_btn.setStyleSheet(self._circle_btn_css("rgba(255, 255, 255, 12)", "#AEAEB2"))
        self.more_btn.clicked.connect(self._toggle_drawer)
        outer.addWidget(self.more_btn)

        self.quit_btn = QPushButton("×")
        self.quit_btn.setToolTip("退出 (Esc×2)")
        self.quit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.quit_btn.setFixedSize(25, 25)
        self.quit_btn.setStyleSheet(
            "QPushButton { background: transparent; color: #636366; border: none; "
            "border-radius: 12px; font-size: 15px; font-weight: 500; }"
            "QPushButton:hover { background: rgba(255, 69, 58, 210); color: #FFFFFF; }"
        )
        self.quit_btn.clicked.connect(self._on_quit)
        outer.addWidget(self.quit_btn)

        self._refresh_mic_ui()
        self._refresh_action_btn_ui()
        self._refresh_tts_ui()
        self._refresh_mode_ui()
        self._refresh_imitate_ui()
        self._refresh_bg_ui()
        self._refresh_rsi_ui()
        self._refresh_region_ui()
        self._init_media_player()

        self._fg_timer = QTimer(self)
        self._fg_timer.timeout.connect(self._track_foreground_hwnd)
        self._fg_timer.start(150)

    def paintEvent(self, event) -> None:  # type: ignore[override]
        _paint_glass_surface(self, radius=22.0, pad=8.0, bg_alpha=234, rim_alpha=38)

    def _apply_animated_width(self, val) -> None:
        w = int(val)
        self.setFixedWidth(w)
        if self._drag_offset is None:
            self.move(self._anchor_cx - w // 2, self.y())

    def _animate_to_width(self, target_w: int) -> None:
        cur_w = self.width()
        if abs(cur_w - target_w) <= 2:
            return
        self._width_anim.stop()
        self._width_anim.setStartValue(cur_w)
        self._width_anim.setEndValue(target_w)
        self._width_anim.start()

    def _sync_target_width(self) -> None:
        if self._drawer_open:
            self.drawer.show()
            self._animate_to_width(self._w_drawer)
        else:
            self.drawer.hide()
            want_wide = self._hovered or self.input.hasFocus() or bool(self.input.text().strip()) or self._recording_demo or self._proactive_ready
            self._animate_to_width(self._w_focused if want_wide else self._w_compact)

    def _toggle_drawer(self) -> None:
        self._drawer_open = not self._drawer_open
        self.more_btn.setStyleSheet(
            self._circle_btn_css(
                "rgba(245, 245, 247, 235)" if self._drawer_open else "rgba(255, 255, 255, 12)",
                "#111114" if self._drawer_open else "#AEAEB2",
            )
        )
        self._sync_target_width()

    def enterEvent(self, event) -> None:  # type: ignore[override]
        self._hovered = True
        self._collapse_timer.stop()
        self._sync_target_width()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # type: ignore[override]
        self._hovered = False
        self._collapse_timer.start(320)
        super().leaveEvent(event)

    def eventFilter(self, obj, event) -> bool:  # type: ignore[override]
        if obj is self.input:
            if event.type() == QEvent.Type.FocusIn:
                self._collapse_timer.stop()
                self._sync_target_width()
            elif event.type() == QEvent.Type.FocusOut:
                self._collapse_timer.start(260)
        return super().eventFilter(obj, event)

    def _init_media_player(self) -> None:
        try:
            from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer

            self._audio_out = QAudioOutput(self)
            self._audio_out.setVolume(0.95)
            self._player = QMediaPlayer(self)
            self._player.setAudioOutput(self._audio_out)
        except Exception:
            self._player = None

    def is_speaking(self) -> bool:
        if self._player is None:
            return False
        from PyQt6.QtMultimedia import QMediaPlayer

        return self._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState

    def play_speech_file(self, path_str: str) -> None:
        if not self._tts_active or self._player is None or not Path(path_str).exists():
            return
        self._player.stop()
        self._player.setSource(QUrl.fromLocalFile(path_str))
        self._player.play()

    def stop_speech(self) -> None:
        if self._player is not None:
            self._player.stop()

    @staticmethod
    def _pill_css(bg: str, fg: str, border: str = "rgba(255, 255, 255, 22)") -> str:
        return (
            f"QPushButton {{ background: {bg}; color: {fg}; border: 0.5px solid {border}; "
            f"border-radius: 12px; padding: 0 9px; font-size: 11px; font-weight: 600; font-family: {APPLE_FONT_CSS}; }}"
            "QPushButton:hover { border-color: rgba(255, 255, 255, 95); color: #FFFFFF; }"
        )

    @staticmethod
    def _circle_btn_css(bg: str, fg: str) -> str:
        return (
            f"QPushButton {{ background: {bg}; color: {fg}; border: none; "
            f"border-radius: 12px; font-size: 11.5px; font-weight: 600; font-family: {APPLE_FONT_CSS}; }}"
            "QPushButton:hover { background: rgba(255, 255, 255, 28); color: #FFFFFF; }"
        )

    def _set_dot_rgb(self, rgb: tuple[int, int, int]) -> None:
        self.status_dot.setStyleSheet(
            f"background: rgb({rgb[0]}, {rgb[1]}, {rgb[2]}); border-radius: 4px; border: none;"
        )

    def _refresh_mic_ui(self, listening_speech: bool = False) -> None:
        if self._mic_active:
            if listening_speech:
                self.mic_btn.setText("● 聆听")
                self.mic_btn.setStyleSheet(self._pill_css("rgba(255, 69, 58, 225)", "#FFFFFF", "rgba(255,255,255,55)"))
            else:
                self.mic_btn.setText("● 语音")
                self.mic_btn.setStyleSheet(self._pill_css("rgba(48, 209, 88, 42)", "#30D158", "rgba(48, 209, 88, 110)"))
        else:
            self.mic_btn.setText("语音")
            self.mic_btn.setStyleSheet(self._pill_css("rgba(255, 255, 255, 13)", "#D1D1D6", "rgba(255, 255, 255, 20)"))

    def _refresh_tts_ui(self) -> None:
        self.tts_btn.setText("♪" if self._tts_active else "×")
        fg = "#F5F5F7" if self._tts_active else "#636366"
        bg = "rgba(255, 255, 255, 16)" if self._tts_active else "rgba(255, 255, 255, 8)"
        self.tts_btn.setStyleSheet(self._circle_btn_css(bg, fg))

    def _refresh_mode_ui(self) -> None:
        is_teach = self._active_mode == CollabMode.TEACH
        if is_teach:
            self.teach_btn.setText("● 教学")
            self.teach_btn.setStyleSheet(self._pill_css("rgba(48, 209, 88, 42)", "#30D158", "rgba(48, 209, 88, 115)"))
        else:
            self.teach_btn.setText("教学")
            self.teach_btn.setStyleSheet(self._pill_css("rgba(255, 255, 255, 13)", "#AEAEB2", "rgba(255, 255, 255, 18)"))

    def _toggle_teach_mode(self) -> None:
        next_mode = CollabMode.AUTO if self._active_mode == CollabMode.TEACH else CollabMode.TEACH
        self._select_mode(next_mode)

    def _click_mic(self) -> None:
        self._mic_active = not self._mic_active
        self._refresh_mic_ui()
        self._on_toggle_mic(self._mic_active)

    def _click_tts(self) -> None:
        self._tts_active = not self._tts_active
        if not self._tts_active:
            self.stop_speech()
        self._refresh_tts_ui()
        self._on_toggle_tts(self._tts_active)

    def _select_mode(self, mode: CollabMode) -> None:
        self._active_mode = mode
        self._refresh_mode_ui()
        if mode != CollabMode.COLLAB and self._collab_waiting:
            self.set_collab_waiting(False)
        self._on_submit(f"/mode {mode.value}")

    def sync_mode_pill(self, mode: CollabMode) -> None:
        self._active_mode = mode
        self._refresh_mode_ui()

    def set_collab_waiting(self, waiting: bool) -> None:
        self._collab_waiting = waiting
        if waiting:
            self.continue_btn.show()
            self.input.setPlaceholderText("请确认当前步骤，或补充新指令…")
        else:
            self.continue_btn.hide()
            if not self._recording_demo and not self._proactive_ready:
                self.input.setPlaceholderText(self._default_placeholder)
        self._refresh_action_btn_ui()

    def _click_continue(self) -> None:
        self.set_collab_waiting(False)
        self.input.clearFocus()
        self._restore_external_focus()
        self.stop_speech()
        self._on_submit("/continue")

    def _refresh_imitate_ui(self) -> None:
        if self._recording_demo:
            self.imitate_btn.setText("● AI接力")
            self.imitate_btn.setStyleSheet(self._pill_css("rgba(94, 92, 230, 225)", "#FFFFFF", "rgba(255,255,255,50)"))
        elif self._proactive_ready:
            self.imitate_btn.setText("主动接力")
            self.imitate_btn.setStyleSheet(self._pill_css("rgba(94, 92, 230, 195)", "#FFFFFF", "rgba(255,255,255,50)"))
        else:
            self.imitate_btn.setText("示范")
            self.imitate_btn.setStyleSheet(self._pill_css("rgba(255, 255, 255, 13)", "#AEAEB2", "rgba(255, 255, 255, 18)"))

    def _click_imitate(self) -> None:
        if not self._recording_demo and not self._proactive_ready:
            self._recording_demo = True
            self._refresh_imitate_ui()
            self.input.setPlaceholderText("正在记录示范轨迹：操作完成后点【● 接力】…")
            self._restore_external_focus()
            self._on_submit("/record")
        else:
            hint = self.input.text().strip()
            self.input.clear()
            self.input.clearFocus()
            self._recording_demo = False
            self._proactive_ready = False
            self._refresh_imitate_ui()
            self.input.setPlaceholderText("输入指令，或开口说话…")
            self._restore_external_focus()
            self.stop_speech()
            self._on_submit(f"/imitate {hint}".strip())

    def notify_proactive_pattern(self, summary: str) -> None:
        if not self._recording_demo:
            self._proactive_ready = True
            self.imitate_btn.show()
            self._drawer_open = True
            self._refresh_imitate_ui()
            self._sync_target_width()
            self.input.setPlaceholderText(f"{summary} — 点右侧【主动接力】完成剩余操作")

    def physical_rect(self) -> tuple[int, int, int, int]:
        if sys.platform == "win32":
            class RECT(ctypes.Structure):
                _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

            rc = RECT()
            if ctypes.windll.user32.GetWindowRect(int(self.winId()), ctypes.byref(rc)):
                return int(rc.left), int(rc.top), int(rc.right), int(rc.bottom)
        dpr = max(1.0, float(self.devicePixelRatioF()))
        g = self.frameGeometry()
        return round(g.left() * dpr), round(g.top() * dpr), round(g.right() * dpr), round(g.bottom() * dpr)

    def _submit_input(self) -> None:
        text = self.input.text().strip()
        if not text:
            if self._collab_waiting:
                self._click_continue()
            return
        self.input.clear()
        self.input.clearFocus()
        self._restore_external_focus()
        self.stop_speech()
        if self._collab_waiting:
            self.set_collab_waiting(False)
        if self._recording_demo:
            self._recording_demo = False
            self._proactive_ready = False
            self._refresh_imitate_ui()
            self.input.setPlaceholderText("输入指令，或开口说话…")
            self._on_submit(f"/imitate {text}")
            return
        self._proactive_ready = False
        self._refresh_imitate_ui()
        self._on_submit(text)
        self._collapse_timer.start(220)

    def _refresh_action_btn_ui(self) -> None:
        if self._collab_waiting:
            self.action_btn.hide()
            return
        self.action_btn.show()
        if self._agent_state == AgentState.PAUSED:
            self.action_btn.setText("▶ 继续")
            self.action_btn.setToolTip("继续执行")
            self.action_btn.setStyleSheet(self._pill_css("rgba(255, 159, 10, 225)", "#111114", "rgba(255,255,255,45)"))
        elif self._agent_state in (AgentState.ACTING, AgentState.GUIDING):
            self.action_btn.setText("■ 停止")
            self.action_btn.setToolTip("立即停止当前 AI 操作")
            self.action_btn.setStyleSheet(self._pill_css("rgba(255, 69, 58, 225)", "#FFFFFF", "rgba(255,255,255,55)"))
        else:
            self.action_btn.setText("发送")
            self.action_btn.setToolTip("发送指令")
            self.action_btn.setStyleSheet(self._pill_css("rgba(10, 132, 255, 215)", "#FFFFFF", "rgba(255,255,255,40)"))

    def _click_primary_action(self) -> None:
        if self._agent_state == AgentState.PAUSED:
            self._on_toggle_pause()
            return
        if self._agent_state in (AgentState.ACTING, AgentState.GUIDING) and not self.input.text().strip():
            self._restore_external_focus()
            self.stop_speech()
            self._on_submit("/stop")
            return
        self._submit_input()

    def _click_apikey(self) -> None:
        if self._on_open_apikey is not None:
            self._on_open_apikey()
        else:
            self._on_submit("/apikey")

    def update_agent_state(self, state: AgentState) -> None:
        self._agent_state = state
        self._set_dot_rgb(STATE_COLORS.get(state, (10, 132, 255)))
        if state == AgentState.PAUSED:
            self.pause_btn.setText("▶")
            self.pause_btn.setStyleSheet(self._circle_btn_css("rgba(255, 159, 10, 215)", "#111114"))
        else:
            self.pause_btn.setText("⏸")
            self.pause_btn.setStyleSheet(self._circle_btn_css("rgba(255, 255, 255, 14)", "#AEAEB2"))
        self._refresh_action_btn_ui()

    def _refresh_bg_ui(self) -> None:
        view_lbl = "看画面" if self._simple_ui else "视窗"
        if self._bg_mode:
            self.bg_mode_btn.setText("后台")
            self.bg_mode_btn.setToolTip("当前：独立后台工作台（默认开启，不抢鼠标）— 点击切换至前台桌面")
            self.bg_mode_btn.setStyleSheet(
                self._pill_css("rgba(255, 255, 255, 24)", "#F5F5F7", "rgba(255, 255, 255, 42)")
            )
            if self._bg_busy:
                self.popup_btn.setText(f"● {view_lbl}")
                self.popup_btn.setStyleSheet(
                    self._pill_css("rgba(48, 209, 88, 38)", "#30D158", "rgba(48, 209, 88, 110)")
                )
            else:
                self.popup_btn.setText(view_lbl)
                self.popup_btn.setStyleSheet(
                    self._pill_css("rgba(255, 255, 255, 13)", "#D1D1D6", "rgba(255, 255, 255, 20)")
                )
        else:
            self.bg_mode_btn.setText("前台")
            self.bg_mode_btn.setToolTip("当前：前台桌面直控（动鼠标自动归还 2s 控制权）— 点击切回后台模式")
            self.bg_mode_btn.setStyleSheet(
                self._pill_css("rgba(10, 132, 255, 42)", "#64D2FF", "rgba(10, 132, 255, 115)")
            )
            self.popup_btn.setText(view_lbl)
            self.popup_btn.setStyleSheet(
                self._pill_css("rgba(255, 255, 255, 8)", "#636366", "rgba(255, 255, 255, 12)")
            )

    def _click_bg_mode(self) -> None:
        self._bg_mode = not self._bg_mode
        self._refresh_bg_ui()
        self._restore_external_focus()
        if self._on_toggle_bg_mode is not None:
            self._on_toggle_bg_mode(self._bg_mode)
        else:
            self._on_submit("/bg on" if self._bg_mode else "/bg off")

    def sync_bg_mode(self, enabled: bool) -> None:
        self._bg_mode = bool(enabled)
        self._refresh_bg_ui()

    def set_bg_busy(self, busy: bool) -> None:
        if self._bg_busy != busy:
            self._bg_busy = busy
            self._refresh_bg_ui()

    def update_mesh_badge(self, connected_count: int, phone_online: bool) -> None:
        if connected_count > 0 or phone_online:
            self.mesh_btn.setText(f"● 协同({max(1, connected_count)})")
            self.mesh_btn.setStyleSheet(
                self._pill_css("rgba(48, 209, 88, 36)", "#30D158", "rgba(48, 209, 88, 105)")
            )
        else:
            self.mesh_btn.setText("多端")
            self.mesh_btn.setStyleSheet(
                self._pill_css("rgba(255, 255, 255, 13)", "#AEAEB2", "rgba(255, 255, 255, 18)")
            )

    def _refresh_rsi_ui(self) -> None:
        if self._rsi_active:
            lbl = f"✦ 进化·{self._rsi_skills_count}" if self._rsi_skills_count > 0 else "✦ 进化"
            self.rsi_btn.setText(lbl)
            self.rsi_btn.setToolTip(
                f"RSI 递归自进化已开启（已习得 {self._rsi_skills_count} 项技能 · "
                f"{self._rsi_policies_count} 条策略 · {self._rsi_affordances_count} 个热区）— 点击可暂停"
            )
            self.rsi_btn.setStyleSheet(
                self._pill_css("rgba(191, 90, 242, 38)", "#DA8FFF", "rgba(191, 90, 242, 110)")
            )
        else:
            self.rsi_btn.setText("进化")
            self.rsi_btn.setToolTip("RSI 递归自进化已暂停 — 点击开启在线校准与技能蒸馏")
            self.rsi_btn.setStyleSheet(
                self._pill_css("rgba(255, 255, 255, 10)", "#636366", "rgba(255, 255, 255, 15)")
            )

    def _click_rsi(self) -> None:
        self._rsi_active = not self._rsi_active
        self._refresh_rsi_ui()
        self._restore_external_focus()
        if self._on_toggle_rsi is not None:
            self._on_toggle_rsi(self._rsi_active)
        else:
            self._on_submit("/rsi on" if self._rsi_active else "/rsi off")

    def update_rsi_badge(self, payload: dict) -> None:
        if "enabled" in payload:
            self._rsi_active = bool(payload["enabled"])
        if "skills_count" in payload:
            self._rsi_skills_count = int(payload["skills_count"])
        if "policies_count" in payload:
            self._rsi_policies_count = int(payload["policies_count"])
        if "affordances_count" in payload:
            self._rsi_affordances_count = int(payload["affordances_count"])
        self._refresh_rsi_ui()

    def _refresh_region_ui(self) -> None:
        if self._region_active:
            self.region_btn.setText("● 框选")
            self.region_btn.setStyleSheet(
                self._pill_css("rgba(10, 132, 255, 45)", "#64D2FF", "rgba(100, 210, 255, 130)")
            )
        else:
            self.region_btn.setText("⌖ 框选")
            self.region_btn.setStyleSheet(
                self._pill_css("rgba(255, 255, 255, 13)", "#AEAEB2", "rgba(255, 255, 255, 18)")
            )

    def _click_region(self) -> None:
        self._restore_external_focus()
        if self._region_active:
            self._on_submit("/region clear")
        else:
            self._on_submit("/region pick")

    def _click_undo(self) -> None:
        self._restore_external_focus()
        self.stop_speech()
        self._on_submit("/undo")

    def update_region_badge(self, active: bool) -> None:
        self._region_active = bool(active)
        self._refresh_region_ui()

    def show_voice_status(self, status_text: str, speaking_now: bool = False) -> None:
        self._refresh_mic_ui(listening_speech=speaking_now)
        if status_text:
            self.input.setPlaceholderText(status_text)

    def _track_foreground_hwnd(self) -> None:
        if sys.platform != "win32":
            return
        try:
            fg = int(ctypes.windll.user32.GetForegroundWindow())
            my_hwnd = int(self.winId())
            if fg and fg != my_hwnd:
                self._last_external_hwnd = fg
        except Exception:
            pass

    def _restore_external_focus(self) -> None:
        if sys.platform == "win32" and self._last_external_hwnd:
            try:
                ctypes.windll.user32.SetForegroundWindow(self._last_external_hwnd)
            except Exception:
                pass

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        if sys.platform == "win32" and self._exclude_from_capture:
            try:
                ctypes.windll.user32.SetWindowDisplayAffinity(int(self.winId()), 0x00000011)
            except Exception:
                pass

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event) -> None:  # type: ignore[override]
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            new_pos = event.globalPosition().toPoint() - self._drag_offset
            self.move(new_pos)
            self._anchor_cx = new_pos.x() + self.width() // 2
            self._anchor_y = new_pos.y()

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[override]
        self._drag_offset = None


class _BackgroundWorkspaceCanvas(QWidget):
    """Edge-to-edge 1280x800 live background viewport with Apple-style Virtual Pointer & Co-Control."""

    def __init__(self, on_human_action: Callable[[str, dict], None]) -> None:
        super().__init__(None)
        self._on_human_action = on_human_action
        self._qimg: Optional[QImage] = None
        self._draw_rect = QRectF(0, 0, 100, 100)
        self._ai_cursor: tuple[float, float] = (500.0, 500.0)
        self._ai_label: str = "Dive"
        self._ripples: list[_Ripple] = []
        self._pointers: list[_Pointer] = []
        self._boxes: list[_HighlightBox] = []
        self._down_norm: Optional[tuple[float, float]] = None
        self.setMinimumSize(520, 340)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_qimage(self, qimg: QImage) -> None:
        self._qimg = qimg
        self.update()

    def update_ai_cursor(self, nx: float, ny: float, label: str, ripple: bool = True) -> None:
        now = time.monotonic()
        self._ai_cursor = (nx, ny)
        self._ai_label = label or "CoDive"
        if ripple:
            self._ripples.append(_Ripple(nx, ny, label[:24], now))
            self._ripples = [r for r in self._ripples if (now - r.born) < r.ttl]
        self.update()

    def set_pointer(self, nx: float, ny: float, label: str) -> None:
        self._pointers = [_Pointer(nx, ny, label, time.monotonic())]
        self.update()

    def set_box(self, x1: float, y1: float, x2: float, y2: float, label: str) -> None:
        lx, rx = min(x1, x2), max(x1, x2)
        ty, by = min(y1, y2), max(y1, y2)
        self._boxes = [_HighlightBox(lx, ty, max(20.0, rx - lx), max(20.0, by - ty), label, time.monotonic())]
        self.update()

    def clear_annotations(self) -> None:
        self._pointers.clear()
        self._boxes.clear()
        self.update()

    def _norm_to_canvas(self, nx: float, ny: float) -> tuple[float, float]:
        r = self._draw_rect
        return (
            r.left() + (max(0.0, min(1000.0, nx)) / 1000.0) * max(1.0, r.width()),
            r.top() + (max(0.0, min(1000.0, ny)) / 1000.0) * max(1.0, r.height()),
        )

    def _pos_to_norm(self, pt: QPointF) -> Optional[tuple[float, float]]:
        r = self._draw_rect
        if r.width() < 10 or r.height() < 10:
            return None
        nx = ((pt.x() - r.left()) / r.width()) * 1000.0
        ny = ((pt.y() - r.top()) / r.height()) * 1000.0
        if nx < -15 or nx > 1015 or ny < -15 or ny > 1015:
            return None
        return round(max(0.0, min(1000.0, nx)), 1), round(max(0.0, min(1000.0, ny)), 1)

    def paintEvent(self, event) -> None:  # type: ignore[override]
        now = time.monotonic()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        w, h = float(self.width()), float(self.height())

        clip = QPainterPath()
        clip.addRoundedRect(QRectF(1, 1, w - 2, h - 2), 11.0, 11.0)
        p.fillPath(clip, QColor(12, 12, 15, 250))
        p.setPen(QPen(QColor(255, 255, 255, 24), 1.0))
        p.drawPath(clip)

        if self._qimg is None or self._qimg.isNull():
            p.setPen(QColor(142, 142, 147))
            p.setFont(QFont("Segoe UI", 10))
            p.drawText(QRectF(16, 16, w - 32, h - 32), Qt.AlignmentFlag.AlignCenter, "正在准备后台独立工作台…")
            p.end()
            return

        iw, ih = float(self._qimg.width()), float(self._qimg.height())
        pad = 3.0
        scale = min((w - pad * 2) / max(1.0, iw), (h - pad * 2) / max(1.0, ih))
        dw, dh = iw * scale, ih * scale
        dx, dy = (w - dw) / 2.0, (h - dh) / 2.0
        self._draw_rect = QRectF(dx, dy, dw, dh)

        p.save()
        img_clip = QPainterPath()
        img_clip.addRoundedRect(self._draw_rect, 9.0, 9.0)
        p.setClipPath(img_clip)
        p.drawImage(self._draw_rect, self._qimg)
        p.restore()

        # Subtle highlight boxes
        self._boxes = [b for b in self._boxes if (now - b.born) < b.ttl]
        for b in self._boxes:
            bx1, by1 = self._norm_to_canvas(b.x, b.y)
            bx2, by2 = self._norm_to_canvas(b.x + b.w, b.y + b.h)
            p.setPen(QPen(QColor(48, 209, 88, 225), 1.8))
            p.setBrush(QColor(48, 209, 88, 24))
            p.drawRoundedRect(QRectF(bx1, by1, max(12.0, bx2 - bx1), max(12.0, by2 - by1)), 8.0, 8.0)

        # Concentric hairline Apple touch ripples
        self._ripples = [r for r in self._ripples if (now - r.born) < r.ttl]
        for rip in self._ripples:
            prog = min(1.0, (now - rip.born) / rip.ttl)
            rx, ry = self._norm_to_canvas(rip.x, rip.y)
            rad = 6.0 + 26.0 * prog
            alpha = int(210 * (1.0 - prog))
            p.setPen(QPen(QColor(255, 255, 255, alpha), 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(rx, ry), rad, rad)

        # Sleek macOS-style White Pointer Arrow + Frosted Label Pill
        cx, cy = self._norm_to_canvas(self._ai_cursor[0], self._ai_cursor[1])
        arrow = QPolygonF([
            QPointF(cx, cy),
            QPointF(cx, cy + 17.5),
            QPointF(cx + 4.8, cy + 13.5),
            QPointF(cx + 8.5, cy + 20.5),
            QPointF(cx + 11.4, cy + 19.0),
            QPointF(cx + 7.6, cy + 12.2),
            QPointF(cx + 13.2, cy + 12.0),
        ])
        p.setPen(QPen(QColor(18, 18, 22, 225), 1.3))
        p.setBrush(QColor(255, 255, 255, 248))
        p.drawPolygon(arrow)

        tag = (self._ai_label or "CoDive")[:22]
        p.setFont(QFont("Segoe UI", 8, QFont.Weight.DemiBold))
        tw = p.fontMetrics().horizontalAdvance(tag) + 14
        tag_rect = QRectF(min(w - tw - 8, cx + 14), min(h - 24, cy + 13), tw, 19)
        p.setPen(QPen(QColor(255, 255, 255, 42), 0.8))
        p.setBrush(QColor(22, 22, 26, 224))
        p.drawRoundedRect(tag_rect, 9.5, 9.5)
        p.setPen(QColor(245, 245, 247))
        p.drawText(tag_rect, Qt.AlignmentFlag.AlignCenter, tag)
        p.end()

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton):
            self._down_norm = self._pos_to_norm(event.position())

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[override]
        if self._down_norm is None:
            return
        up = self._pos_to_norm(event.position()) or self._down_norm
        x1, y1 = self._down_norm
        x2, y2 = up
        self._down_norm = None
        btn = "right" if event.button() == Qt.MouseButton.RightButton else "left"
        if math.hypot(x2 - x1, y2 - y1) > 26.0:
            self._on_human_action("drag", {"x1": x1, "y1": y1, "x2": x2, "y2": y2, "duration_ms": 260})
        else:
            self._on_human_action("click", {"x": x2, "y": y2, "button": btn, "clicks": 1, "target": "视窗点选"})

    def mouseDoubleClickEvent(self, event) -> None:  # type: ignore[override]
        xy = self._pos_to_norm(event.position())
        if xy is not None:
            self._down_norm = None
            self._on_human_action("click", {"x": xy[0], "y": xy[1], "button": "left", "clicks": 2, "target": "视窗双击"})

    def wheelEvent(self, event) -> None:  # type: ignore[override]
        xy = self._pos_to_norm(event.position()) or (500.0, 500.0)
        dy = 4 if event.angleDelta().y() > 0 else -4
        self._on_human_action("scroll", {"x": xy[0], "y": xy[1], "dy": dy})


class SkydiveBackgroundPopup(QWidget):
    """macOS Safari / Stage Manager inspired floating PiP window for Dive's Background Workspace."""

    def __init__(
        self,
        bg_workspace,
        monitor_geo,
        auto_popup_on_done: bool = True,
        exclude_from_capture: bool = True,
    ) -> None:
        super().__init__(None)
        self.bg_workspace = bg_workspace
        self._monitor_geo = monitor_geo
        self._auto_popup = bool(auto_popup_on_done)
        self._exclude_from_capture = exclude_from_capture
        self._drag_offset: Optional[QPoint] = None
        self._frame_fetching = False
        self._latest_qimg_q: queue.Queue[QImage] = queue.Queue()

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        pw = min(840, max(640, int(monitor_geo.width() * 0.45)))
        ph = min(565, max(435, int(monitor_geo.height() * 0.50)))
        self.resize(pw, ph)
        self.move(
            monitor_geo.x() + monitor_geo.width() - pw - 20,
            max(monitor_geo.y() + 40, monitor_geo.y() + monitor_geo.height() - ph - 112),
        )

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 10, 10, 12)
        self.card = QWidget(self)
        self.card.setStyleSheet(
            f"QWidget {{ background: transparent; border: none; font-family: {APPLE_FONT_CSS}; }}"
            f"QLabel {{ color: #F5F5F7; font-family: {APPLE_FONT_CSS}; border: none; }}"
        )
        outer.addWidget(self.card)

        root = QVBoxLayout(self.card)
        root.setContentsMargins(12, 9, 12, 10)
        root.setSpacing(7)

        # macOS Safari-style Header Bar
        hdr = QHBoxLayout()
        hdr.setSpacing(7)

        # Authentic macOS Traffic Lights
        hdr.addWidget(_traffic_dot("#FF5F57", "收起后台视窗 (F10)", self.hide))
        hdr.addWidget(_traffic_dot("#FEBC2E", "切换完成时自动弹出", self._toggle_auto_popup))
        hdr.addWidget(_traffic_dot("#28C840", "在前台浏览器打开当前页面", self._pop_to_foreground))
        hdr.addSpacing(4)

        nav_css = (
            "QPushButton { background: rgba(255,255,255,12); color: #D1D1D6; border: none; "
            "border-radius: 7px; padding: 0 8px; font-size: 12px; font-weight: 500; }"
            "QPushButton:hover { background: rgba(255,255,255,26); color: #FFFFFF; }"
        )
        for glyph, tip, fn in [
            ("‹", "后退", lambda: threading.Thread(target=self.bg_workspace.navigate_back, daemon=True).start()),
            ("↻", "刷新", lambda: threading.Thread(target=self.bg_workspace.reload_page, daemon=True).start()),
        ]:
            nb = QPushButton(glyph)
            nb.setToolTip(tip)
            nb.setCursor(Qt.CursorShape.PointingHandCursor)
            nb.setFixedSize(26, 24)
            nb.setStyleSheet(nav_css)
            nb.clicked.connect(fn)
            hdr.addWidget(nb)

        # Centered Safari Address / Title Capsule
        self.title_lbl = QLabel("CoDive 后台工作台 · 独立虚拟光标")
        self.title_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_lbl.setFixedHeight(25)
        self.title_lbl.setStyleSheet(
            "background: rgba(255, 255, 255, 11); color: #E5E5EA; border: 0.5px solid rgba(255, 255, 255, 18); "
            "border-radius: 8px; padding: 0 12px; font-size: 11.5px; font-weight: 500;"
        )
        hdr.addWidget(self.title_lbl, stretch=1)

        self.auto_btn = QPushButton()
        self.auto_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.auto_btn.setFixedHeight(24)
        self.auto_btn.clicked.connect(self._toggle_auto_popup)
        hdr.addWidget(self.auto_btn)

        pop_fg_btn = QPushButton("前台 ↗")
        pop_fg_btn.setToolTip("在你的前台默认浏览器中打开此页面")
        pop_fg_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        pop_fg_btn.setFixedHeight(24)
        pop_fg_btn.setStyleSheet(nav_css)
        pop_fg_btn.clicked.connect(self._pop_to_foreground)
        hdr.addWidget(pop_fg_btn)
        root.addLayout(hdr)

        # Live Canvas
        self.canvas = _BackgroundWorkspaceCanvas(on_human_action=self._handle_canvas_human_action)
        root.addWidget(self.canvas, stretch=1)

        # Whisper-quiet bottom bar: subtle status left + minimalist omnibox right
        btm = QHBoxLayout()
        btm.setSpacing(7)
        self.banner_lbl = QLabel("后台独立执行中 · 可直接在此视窗点击或滚动协同")
        self.banner_lbl.setStyleSheet("font-size: 11px; color: #8E8E93; padding: 0 4px;")
        btm.addWidget(self.banner_lbl, stretch=1)

        self.quick_inp = QLineEdit()
        self.quick_inp.setPlaceholderText("输入网址或发送文字…")
        self.quick_inp.setFixedWidth(240)
        self.quick_inp.setFixedHeight(26)
        self.quick_inp.setStyleSheet(
            "QLineEdit { background: rgba(255, 255, 255, 11); color: #F5F5F7; border: 0.5px solid rgba(255, 255, 255, 20); "
            "border-radius: 8px; padding: 0 9px; font-size: 11.5px; }"
            "QLineEdit:focus { border: 1px solid #0A84FF; }"
        )
        self.quick_inp.returnPressed.connect(self._send_quick_text)
        btm.addWidget(self.quick_inp)

        for lbl, cb in (("前往", self._go_quick_url), ("发送", self._send_quick_text)):
            qb = QPushButton(lbl)
            qb.setCursor(Qt.CursorShape.PointingHandCursor)
            qb.setFixedHeight(26)
            qb.setStyleSheet(nav_css)
            qb.clicked.connect(cb)
            btm.addWidget(qb)
        root.addLayout(btm)

        self._refresh_auto_btn()
        self._poll_timer = QTimer(self)
        self._poll_timer.timeout.connect(self._tick_preview)
        self._poll_timer.start(95)

    def _refresh_auto_btn(self) -> None:
        if self._auto_popup:
            self.auto_btn.setText("自动弹出")
            self.auto_btn.setStyleSheet(
                "QPushButton { background: rgba(255, 255, 255, 20); color: #F5F5F7; border: 0.5px solid rgba(255,255,255,32); "
                "border-radius: 7px; padding: 0 8px; font-size: 11px; font-weight: 500; }"
            )
        else:
            self.auto_btn.setText("静默")
            self.auto_btn.setStyleSheet(
                "QPushButton { background: rgba(255, 255, 255, 8); color: #636366; border: none; "
                "border-radius: 7px; padding: 0 8px; font-size: 11px; font-weight: 500; }"
            )

    def _toggle_auto_popup(self) -> None:
        self._auto_popup = not self._auto_popup
        self._refresh_auto_btn()

    def toggle_popup(self) -> None:
        if self.isVisible():
            self.hide()
        else:
            self.pop_up_gentle("后台实时工作台", force=True)

    def pop_up_gentle(self, reason: str = "", force: bool = False) -> None:
        if not force and not self._auto_popup:
            return
        if reason:
            self.banner_lbl.setText(reason[:72])
        if not self.isVisible():
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            self.show()
            if sys.platform == "win32":
                try:
                    ctypes.windll.user32.ShowWindow(int(self.winId()), 4)  # SW_SHOWNOACTIVATE
                except Exception:
                    pass
        self._request_frame_async(force_fresh=True)

    def notify_task_done(self, summary: str) -> None:
        clean = summary.strip() or "后台任务已完成"
        self.banner_lbl.setText(f"已完成 · {clean[:68]}")
        if self._auto_popup:
            self.pop_up_gentle(f"已完成 · {clean[:64]}", force=True)

    def push_bg_event(self, kind: str, payload: dict) -> None:
        if kind == "bg_cursor":
            self.canvas.update_ai_cursor(
                float(payload.get("x", 500)),
                float(payload.get("y", 500)),
                str(payload.get("label", "Dive")),
                ripple=bool(payload.get("ripple", True)),
            )
            t = str(payload.get("title", "")).strip()
            u = str(payload.get("url", "")).strip()
            if t or u:
                self.title_lbl.setText(f"{t[:28] or 'CoDive 工作台'}  —  {u[:42]}")
        elif kind == "bg_pointer":
            self.canvas.set_pointer(float(payload.get("x", 500)), float(payload.get("y", 500)), str(payload.get("label", "")))
        elif kind == "bg_box":
            self.canvas.set_box(
                float(payload.get("x1", 300)),
                float(payload.get("y1", 300)),
                float(payload.get("x2", 700)),
                float(payload.get("y2", 700)),
                str(payload.get("label", "")),
            )
        elif kind == "bg_clear":
            self.canvas.clear_annotations()
        elif kind == "bg_status":
            t = str(payload.get("title", "")).strip()
            u = str(payload.get("url", "")).strip()
            act = str(payload.get("action", "")).strip()
            self.title_lbl.setText(f"{t[:28] or 'CoDive 工作台'}  —  {u[:42]}")
            if act:
                self.banner_lbl.setText(act[:72])

    def _tick_preview(self) -> None:
        while True:
            try:
                qimg = self._latest_qimg_q.get_nowait()
                self.canvas.set_qimage(qimg)
            except queue.Empty:
                break
        if self.isVisible() and not self._frame_fetching:
            self._request_frame_async(force_fresh=False)

    def _request_frame_async(self, force_fresh: bool = False) -> None:
        self._frame_fetching = True

        def _grab() -> None:
            try:
                pil_im = self.bg_workspace.capture_pil(force_fresh=force_fresh)
                raw = pil_im.tobytes("raw", "RGB")
                qimg = QImage(raw, pil_im.width, pil_im.height, pil_im.width * 3, QImage.Format.Format_RGB888).copy()
                self._latest_qimg_q.put(qimg)
            except Exception:
                pass
            finally:
                self._frame_fetching = False

        threading.Thread(target=_grab, name="skydive-bg-pip-grab", daemon=True).start()

    def _handle_canvas_human_action(self, tool_name: str, args: dict) -> None:
        self.bg_workspace.record_popup_human_activity()
        if tool_name == "click" and "x" in args and "y" in args:
            self.bg_workspace.record_popup_click(float(args["x"]), float(args["y"]))
        self.banner_lbl.setText("已接管视窗光标 · 停手 2 秒后 Dive 自动继续")

        def _exec() -> None:
            self.bg_workspace.execute(tool_name, args, verify_execution=False, from_human_popup=True)
            self._request_frame_async(force_fresh=True)

        threading.Thread(target=_exec, daemon=True).start()

    def _go_quick_url(self) -> None:
        val = self.quick_inp.text().strip()
        if not val:
            return
        self.quick_inp.clear()
        self.bg_workspace.record_popup_human_activity()
        threading.Thread(
            target=lambda: (
                self.bg_workspace.execute("open_url", {"url": val}, verify_execution=False, from_human_popup=True),
                self._request_frame_async(force_fresh=True),
            ),
            daemon=True,
        ).start()

    def _send_quick_text(self) -> None:
        val = self.quick_inp.text().strip()
        if not val:
            return
        self.quick_inp.clear()
        self.bg_workspace.record_popup_human_activity()
        threading.Thread(
            target=lambda: (
                self.bg_workspace.execute("type_text", {"text": val, "press_enter": True}, verify_execution=False, from_human_popup=True),
                self._request_frame_async(force_fresh=True),
            ),
            daemon=True,
        ).start()

    def _pop_to_foreground(self) -> None:
        ok, info = self.bg_workspace.pop_out_to_foreground()
        self.banner_lbl.setText(f"已在前台打开 · {info[:56]}" if ok else f"打开失败 · {info[:56]}")

    def paintEvent(self, event) -> None:  # type: ignore[override]
        _paint_glass_surface(self, radius=16.0, pad=8.0, bg_alpha=242, rim_alpha=38)

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        if sys.platform == "win32" and self._exclude_from_capture:
            try:
                ctypes.windll.user32.SetWindowDisplayAffinity(int(self.winId()), 0x00000011)
            except Exception:
                pass

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() < 46:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event) -> None:  # type: ignore[override]
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[override]
        self._drag_offset = None


class SkydiveOverlay(QWidget):
    """Click-through Apple Dynamic-Island status capsule & minimalist screen coach HUD."""

    def __init__(self, monitor: MonitorRect, exclude_from_capture: bool = True) -> None:
        super().__init__(None)
        self._monitor = monitor
        self._exclude_from_capture = exclude_from_capture
        self._queue: queue.Queue[OverlayEvent] = queue.Queue()
        self._state = AgentState.WATCHING
        self._status_detail = "Ready"
        self._toast_text = ""
        self._toast_until = 0.0
        self._coach_title = ""
        self._coach_text = ""
        self._coach_rgb = (48, 209, 88)
        self._coach_until = 0.0
        self._ripples: list[_Ripple] = []
        self._pointers: list[_Pointer] = []
        self._boxes: list[_HighlightBox] = []
        self._t0 = time.monotonic()
        self._bg_mode_active = True
        self._active_region_norm: Optional[tuple[float, float, float, float]] = None
        self._region_selector: Optional["_SkydiveRegionSelector"] = None
        self._apikey_dialog: Optional["SkydiveApiKeyDialog"] = None
        self._get_current_key_fn: Optional[Callable[[], str]] = None
        self._on_apikey_saved_fn: Optional[Callable[[str, str, str, str], None]] = None
        self.command_bar: Optional[SkydiveCommandBar] = None
        self.mesh_panel: Optional["SkydiveMeshPanel"] = None
        self.bg_popup: Optional[SkydiveBackgroundPopup] = None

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
        self._timer.start(33)

    def attach_command_bar(self, bar: SkydiveCommandBar) -> None:
        self.command_bar = bar

    def attach_mesh_panel(self, panel: "SkydiveMeshPanel") -> None:
        self.mesh_panel = panel

    def attach_bg_popup(self, popup: SkydiveBackgroundPopup) -> None:
        self.bg_popup = popup

    def attach_apikey_handler(
        self,
        get_current_key_fn: Callable[[], str],
        on_saved_fn: Callable[[str, str, str, str], None],
    ) -> None:
        self._get_current_key_fn = get_current_key_fn
        self._on_apikey_saved_fn = on_saved_fn

    def open_apikey_dialog(self, reason: str = "", pending_task: str = "") -> None:
        if self._apikey_dialog is not None and self._apikey_dialog.isVisible():
            self._apikey_dialog.set_pending_context(reason=reason, pending_task=pending_task)
            self._apikey_dialog.raise_()
            self._apikey_dialog.activateWindow()
            return
        cur_key = self._get_current_key_fn() if callable(self._get_current_key_fn) else ""

        def _saved(api_key: str, base_url: str, model: str, resume_task: str) -> None:
            if callable(self._on_apikey_saved_fn):
                self._on_apikey_saved_fn(api_key, base_url, model, resume_task)

        dlg = SkydiveApiKeyDialog(
            monitor_geo=self.geometry(),
            initial_key=cur_key,
            reason=reason,
            pending_task=pending_task,
            allow_demo_fallback=False,
            on_saved=_saved,
            exclude_from_capture=self._exclude_from_capture,
        )
        self._apikey_dialog = dlg
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def close(self) -> bool:  # type: ignore[override]
        if self._region_selector is not None:
            try:
                self._region_selector.close()
            except RuntimeError:
                pass
        if self._apikey_dialog is not None:
            try:
                self._apikey_dialog.close()
            except RuntimeError:
                pass
        if self.bg_popup is not None:
            try:
                self.bg_popup.close()
            except RuntimeError:
                pass
        if self.mesh_panel is not None:
            try:
                self.mesh_panel.close()
            except RuntimeError:
                pass
        if self.command_bar is not None:
            try:
                self.command_bar.stop_speech()
                self.command_bar.close()
            except RuntimeError:
                pass
        try:
            return super().close()
        except RuntimeError:
            return True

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
            ws_ex_flags = 0x00080000 | 0x00000020 | 0x00000080 | 0x08000000
            get_long = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
            set_long = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
            set_long(hwnd, -20, get_long(hwnd, -20) | ws_ex_flags)
            if self._exclude_from_capture:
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
            if self.command_bar is not None:
                self.command_bar.update_agent_state(self._state)
                self.command_bar.set_bg_busy(self._bg_mode_active and self._state == AgentState.ACTING)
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
            self._coach_until = 0.0
        elif ev.kind == "toast":
            self._toast_text = str(p.get("text", ""))
            self._toast_until = now + float(p.get("duration", 3.0))
        elif ev.kind == "coach":
            self._coach_title = str(p.get("title", "操作指引"))
            self._coach_text = str(p.get("text", ""))
            self._coach_rgb = (94, 92, 230) if p.get("accent") == "magenta" else (48, 209, 88)
            self._coach_until = now + float(p.get("duration", 16.0))
        elif ev.kind == "proactive_offer":
            summary = str(p.get("summary", "检测到重复操作规律"))
            self._coach_title = "智能接力建议"
            self._coach_text = f"{summary}\n点击底部【自动接力】即可自动完成剩余步骤"
            self._coach_rgb = (94, 92, 230)
            self._coach_until = now + 14.0
            if self.command_bar is not None:
                self.command_bar.notify_proactive_pattern(summary)
        elif ev.kind == "collab_handoff":
            msg = str(p.get("text", "请确认当前步骤。")).strip()
            self._coach_title = str(p.get("title", "协作确认"))
            self._coach_text = f"{msg}\n可直接点选操作，或点底部【继续】"
            self._coach_rgb = (10, 132, 255)
            self._coach_until = now + 45.0
            if self.command_bar is not None:
                self.command_bar.set_collab_waiting(True)
        elif ev.kind == "collab_resumed":
            self._coach_until = 0.0
            if self.command_bar is not None:
                self.command_bar.set_collab_waiting(False)
        elif ev.kind == "mode_sync" and self.command_bar is not None:
            m = p.get("mode")
            if isinstance(m, CollabMode):
                self.command_bar.sync_mode_pill(m)
        elif ev.kind == "speak_file" and self.command_bar is not None:
            self.command_bar.play_speech_file(str(p.get("path", "")))
        elif ev.kind == "stop_speech" and self.command_bar is not None:
            self.command_bar.stop_speech()
        elif ev.kind == "voice_status" and self.command_bar is not None:
            self.command_bar.show_voice_status(str(p.get("text", "")), bool(p.get("speaking", False)))
        elif ev.kind == "mesh_badge" and self.command_bar is not None:
            self.command_bar.update_mesh_badge(int(p.get("count", 0)), bool(p.get("phone_online", False)))
        elif ev.kind == "rsi_badge" and self.command_bar is not None:
            self.command_bar.update_rsi_badge(p)
        elif ev.kind == "region_badge":
            if bool(p.get("active", False)):
                self._active_region_norm = (
                    float(p.get("x1", 0.0)),
                    float(p.get("y1", 0.0)),
                    float(p.get("x2", 1000.0)),
                    float(p.get("y2", 1000.0)),
                )
            else:
                self._active_region_norm = None
            if self.command_bar is not None:
                self.command_bar.update_region_badge(bool(p.get("active", False)))
        elif ev.kind == "start_region_pick":
            self._launch_region_selector()
        elif ev.kind == "bg_mode_changed":
            enabled = bool(p.get("enabled", True))
            self._bg_mode_active = enabled
            if self.command_bar is not None:
                self.command_bar.sync_bg_mode(enabled)
        elif ev.kind in ("bg_cursor", "bg_pointer", "bg_box", "bg_clear", "bg_status"):
            if self.bg_popup is not None:
                self.bg_popup.push_bg_event(ev.kind, p)
        elif ev.kind == "bg_popup_request":
            if self.bg_popup is not None:
                self.bg_popup.pop_up_gentle(str(p.get("reason", "")), force=not bool(p.get("auto", False)))
        elif ev.kind == "bg_task_done":
            if self.command_bar is not None:
                self.command_bar.set_bg_busy(False)
            if self.bg_popup is not None:
                self.bg_popup.notify_task_done(str(p.get("summary", "后台操作已完成")))
        elif ev.kind == "toggle_bg_popup":
            if self.bg_popup is not None:
                self.bg_popup.toggle_popup()
        elif ev.kind == "open_apikey_dialog":
            self.open_apikey_dialog(
                reason=str(p.get("reason", "")),
                pending_task=str(p.get("pending_task", "")),
            )
        elif ev.kind == "confirm_action":
            summary = str(p.get("summary", "执行敏感操作"))
            res_box = p.get("result")
            done_ev = p.get("event")
            approved = False
            try:
                approved = SkydiveConfirmDialog.ask(
                    monitor_geo=self.geometry(),
                    summary=summary,
                    exclude_from_capture=self._exclude_from_capture,
                )
            finally:
                if isinstance(res_box, list) and res_box:
                    res_box[0] = bool(approved)
                if hasattr(done_ev, "set"):
                    done_ev.set()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        now = time.monotonic()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = float(self.width())
        r, g, b = STATE_COLORS.get(self._state, (10, 132, 255))

        # Zero screen-edge border & zero permanent top pill (eliminates all overlay border overlap!).
        # Dynamic-Island capsule appears ONLY transiently when a toast notification is active.
        if now < self._toast_until and self._toast_text:
            self._draw_dynamic_island(painter, w, now, (r, g, b))
        if now < self._coach_until and self._coach_text:
            self._draw_coach_card(painter, w)
        for box in self._boxes:
            self._draw_highlight_box(painter, box, now)
        if self._active_region_norm is not None:
            self._draw_region_lens_brackets(painter)
        for ptr in self._pointers:
            self._draw_pointer(painter, ptr, now)
        for rip in self._ripples:
            self._draw_ripple(painter, rip, now, (r, g, b))
        painter.end()

    def _draw_dynamic_island(self, painter: QPainter, w: float, now: float, rgb: tuple[int, int, int]) -> None:
        """iOS / macOS Dynamic-Island minimalist top status capsule."""
        space = "后台" if self._bg_mode_active else "前台"
        if now < self._toast_until and self._toast_text:
            body = self._toast_text[:52]
        elif self._status_detail and self._status_detail not in (self._state.value, "Ready"):
            clean_det = self._status_detail.replace("👻 ", "").replace("📱 ", "").replace("🤝 ", "")
            body = clean_det[:46]
        else:
            state_map = {
                AgentState.IDLE: "待命",
                AgentState.WATCHING: f"{space}就绪",
                AgentState.ACTING: f"{space}执行中",
                AgentState.GUIDING: "协作指引",
                AgentState.PAUSED: "已暂停",
                AgentState.STOPPED: "已停止",
            }
            body = state_map.get(self._state, "就绪")

        label = f"CoDive  ·  {body}"
        painter.setFont(QFont("Segoe UI", 9, QFont.Weight.DemiBold))
        fm = painter.fontMetrics()
        tw = max(142, fm.horizontalAdvance(label) + 38)
        pill_rect = QRectF((w - tw) / 2.0, 10.0, tw, 28.0)

        # Smoked obsidian pill + 1px specular white hairline
        painter.setPen(QPen(QColor(255, 255, 255, 34), 1.0))
        painter.setBrush(QColor(18, 18, 22, 228))
        painter.drawRoundedRect(pill_rect, 14.0, 14.0)

        # Breathing 4.5px status dot
        pulse = 0.72 + 0.28 * math.sin((now - self._t0) * 3.2)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(rgb[0], rgb[1], rgb[2], int(250 * pulse)))
        painter.drawEllipse(QPointF(pill_rect.left() + 14.0, pill_rect.center().y()), 4.2, 4.2)

        painter.setPen(QColor(245, 245, 247, 238))
        text_rect = QRectF(pill_rect.left() + 25.0, pill_rect.top(), pill_rect.width() - 33.0, pill_rect.height())
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)

    def _draw_coach_card(self, painter: QPainter, w: float) -> None:
        cw, ch = min(380.0, w - 40.0), 88.0
        card_rect = QRectF(w - cw - 20.0, 48.0, cw, ch)
        cr, cg, cb = self._coach_rgb

        painter.setPen(QPen(QColor(255, 255, 255, 38), 1.0))
        painter.setBrush(QColor(24, 24, 28, 236))
        painter.drawRoundedRect(card_rect, 15.0, 15.0)

        # Subtle left accent pill inside notification card
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(cr, cg, cb, 235))
        painter.drawRoundedRect(QRectF(card_rect.left() + 10.0, card_rect.top() + 14.0, 3.0, ch - 28.0), 1.5, 1.5)

        painter.setFont(QFont("Segoe UI", 9, QFont.Weight.DemiBold))
        painter.setPen(QColor(245, 245, 247, 250))
        painter.drawText(
            QRectF(card_rect.left() + 22.0, card_rect.top() + 10.0, cw - 34.0, 20.0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            self._coach_title,
        )

        painter.setFont(QFont("Segoe UI", 9, QFont.Weight.Normal))
        painter.setPen(QColor(174, 174, 178, 245))
        painter.drawText(
            QRectF(card_rect.left() + 22.0, card_rect.top() + 32.0, cw - 34.0, ch - 40.0),
            int(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap),
            self._coach_text,
        )

    def _draw_ripple(self, painter: QPainter, rip: _Ripple, now: float, rgb: tuple[int, int, int]) -> None:
        prog = max(0.0, min(1.0, (now - rip.born) / rip.ttl))
        alpha = int(215 * (1.0 - prog))
        radius = 7.0 + 36.0 * prog
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, alpha), 1.6))
        painter.drawEllipse(QPointF(rip.x, rip.y), radius, radius)
        painter.setPen(QPen(QColor(rgb[0], rgb[1], rgb[2], int(alpha * 0.75)), 1.2))
        painter.drawEllipse(QPointF(rip.x, rip.y), radius * 0.48, radius * 0.48)

    def _draw_highlight_box(self, painter: QPainter, box: _HighlightBox, now: float) -> None:
        pulse = 0.78 + 0.22 * math.sin(now * 4.5)
        rect = QRectF(box.x, box.y, box.w, box.h)
        painter.setBrush(QColor(48, 209, 88, int(20 * pulse)))
        painter.setPen(QPen(QColor(48, 209, 88, int(230 * pulse)), 2.0))
        painter.drawRoundedRect(rect, 10.0, 10.0)
        if box.label:
            self._draw_caption(painter, box.x, max(48.0, box.y - 32.0), box.label, QColor(48, 209, 88))

    def _draw_pointer(self, painter: QPainter, ptr: _Pointer, now: float) -> None:
        bounce = 5.0 * abs(math.sin(now * 4.2))
        pulse_r = 10.0 + 4.0 * math.sin(now * 4.8)
        color = QColor(48, 209, 88, 235)

        painter.setBrush(QColor(48, 209, 88, 32))
        painter.setPen(QPen(color, 1.8))
        painter.drawEllipse(QPointF(ptr.x, ptr.y), pulse_r, pulse_r)
        painter.setBrush(QColor(255, 255, 255, 245))
        painter.drawEllipse(QPointF(ptr.x, ptr.y), 3.0, 3.0)

        dx = -1.0 if ptr.x > self.width() * 0.75 else 1.0
        tip = QPointF(ptr.x + dx * (14.0 + bounce), ptr.y - (14.0 + bounce))
        tail = QPointF(tip.x() + dx * 32.0, tip.y() - 32.0)
        painter.setPen(QPen(color, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(tail, tip)

        if ptr.label:
            cx = tail.x() + (8.0 if dx > 0 else -180.0)
            self._draw_caption(painter, max(12.0, cx), max(48.0, tail.y() - 16.0), ptr.label, color)

    def _draw_caption(self, painter: QPainter, x: float, y: float, text: str, accent: QColor) -> None:
        painter.setFont(QFont("Segoe UI", 9, QFont.Weight.DemiBold))
        fm = painter.fontMetrics()
        tw = min(400, fm.horizontalAdvance(text) + 24)
        x = max(10.0, min(float(self.width()) - tw - 10.0, x))
        rect = QRectF(x, y, tw, 26.0)
        painter.setPen(QPen(QColor(255, 255, 255, 42), 1.0))
        painter.setBrush(QColor(22, 22, 26, 232))
        painter.drawRoundedRect(rect, 13.0, 13.0)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(accent)
        painter.drawEllipse(QPointF(rect.left() + 11.0, rect.center().y()), 3.2, 3.2)
        painter.setPen(QColor(245, 245, 247))
        painter.drawText(
            QRectF(rect.left() + 20.0, rect.top(), rect.width() - 28.0, rect.height()),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            fm.elidedText(text, Qt.TextElideMode.ElideRight, int(rect.width() - 28)),
        )

    def _launch_region_selector(self) -> None:
        if self._region_selector is not None:
            try:
                self._region_selector.close()
            except RuntimeError:
                pass
        if self._apikey_dialog is not None:
            try:
                self._apikey_dialog.close()
            except RuntimeError:
                pass

        def _on_picked(nx1: float, ny1: float, nx2: float, ny2: float) -> None:
            if self.command_bar is not None:
                self.command_bar._on_submit(f"/region {nx1:.1f} {ny1:.1f} {nx2:.1f} {ny2:.1f}")
                self.command_bar.activateWindow()
                self.command_bar.input.setFocus()

        self._region_selector = _SkydiveRegionSelector(
            target_geo=self.geometry(),
            on_picked=_on_picked,
            exclude_from_capture=self._exclude_from_capture,
        )
        self._region_selector.show()
        self._region_selector.activateWindow()

    def _draw_region_lens_brackets(self, painter: QPainter) -> None:
        if self._active_region_norm is None:
            return
        nx1, ny1, nx2, ny2 = self._active_region_norm
        w, h = float(self.width()), float(self.height())
        rx1, ry1 = (nx1 / 1000.0) * w, (ny1 / 1000.0) * h
        rx2, ry2 = (nx2 / 1000.0) * w, (ny2 / 1000.0) * h
        arm = min(18.0, max(8.0, min(rx2 - rx1, ry2 - ry1) * 0.18))
        pen = QPen(QColor(100, 210, 255, 210), 2.2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for cx, cy, dx, dy in (
            (rx1, ry1, arm, arm),
            (rx2, ry1, -arm, arm),
            (rx1, ry2, arm, -arm),
            (rx2, ry2, -arm, -arm),
        ):
            painter.drawLine(QPointF(cx, cy), QPointF(cx + dx, cy))
            painter.drawLine(QPointF(cx, cy), QPointF(cx, cy + dy))


class _QRWidget(QWidget):
    """Crisp rounded Apple-white vector QR card (ISO 4-module quiet zone)."""

    def __init__(self, payload: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFixedSize(108, 108)
        self._matrix: list[list[bool]] = []
        self.set_payload(payload)

    def set_payload(self, payload: str) -> None:
        try:
            self._matrix = encode_qr_matrix(payload) if payload else []
        except Exception:
            self._matrix = []
        self.update()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        card = QPainterPath()
        card.addRoundedRect(QRectF(0, 0, self.width(), self.height()), 12.0, 12.0)
        p.fillPath(card, QColor(255, 255, 255))
        if not self._matrix:
            p.end()
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        n = len(self._matrix)
        quiet = 4
        cell = self.width() / float(n + quiet * 2)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(17, 17, 20))
        for r, row in enumerate(self._matrix):
            for c, dark in enumerate(row):
                if dark:
                    p.drawRect(QRectF((c + quiet) * cell, (r + quiet) * cell, cell + 0.3, cell + 0.3))
        p.end()


class _PhoneMirrorCanvas(QWidget):
    """macOS Sequoia iPhone-Mirroring inspired phone viewport with mouse click, swipe, hold, and wheel."""

    def __init__(self, on_remote_input: Callable[[dict], None], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._on_remote = on_remote_input
        self._qimg: Optional[QImage] = None
        self._view_rect = QRectF(0, 0, 1, 1)
        self._press_pos: Optional[QPointF] = None
        self._press_norm: Optional[tuple[float, float]] = None
        self.setMinimumHeight(210)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_jpeg_frame(self, jpeg_bytes: bytes) -> None:
        img = QImage.fromData(jpeg_bytes, "JPEG")
        if not img.isNull():
            self._qimg = img
            self.update()

    def _to_norm(self, pt: QPointF) -> tuple[float, float]:
        vr = self._view_rect
        nx = max(0.0, min(1000.0, ((pt.x() - vr.x()) / max(1.0, vr.width())) * 1000.0))
        ny = max(0.0, min(1000.0, ((pt.y() - vr.y()) / max(1.0, vr.height())) * 1000.0))
        return round(nx, 1), round(ny, 1)

    def paintEvent(self, event) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        w, h = float(self.width()), float(self.height())

        shell = QPainterPath()
        shell.addRoundedRect(QRectF(1, 1, w - 2, h - 2), 16.0, 16.0)
        p.fillPath(shell, QColor(10, 10, 13, 250))
        p.setPen(QPen(QColor(255, 255, 255, 26), 1.0))
        p.drawPath(shell)

        if self._qimg is None:
            p.setPen(QColor(142, 142, 147))
            p.setFont(QFont("Segoe UI", 9))
            p.drawText(
                self.rect().adjusted(22, 22, -22, -22),
                int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap),
                "等待手机画面接入\n\n开启安卓【无线调试】配对连接，或用手机浏览器扫码遥控电脑",
            )
            p.end()
            return

        iw, ih = float(self._qimg.width()), float(self._qimg.height())
        pad = 6.0
        scale = min((w - pad * 2) / max(1.0, iw), (h - pad * 2) / max(1.0, ih))
        dw, dh = iw * scale, ih * scale
        self._view_rect = QRectF((w - dw) / 2.0, (h - dh) / 2.0, dw, dh)

        p.save()
        bezel = QPainterPath()
        bezel.addRoundedRect(self._view_rect, 13.0, 13.0)
        p.setClipPath(bezel)
        p.drawImage(self._view_rect, self._qimg)
        p.restore()

        p.setPen(QPen(QColor(255, 255, 255, 40), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(self._view_rect, 13.0, 13.0)
        p.end()

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if self._qimg is None:
            return
        pt = event.position()
        self._press_pos = pt
        self._press_norm = self._to_norm(pt)

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[override]
        if self._qimg is None or self._press_pos is None or self._press_norm is None:
            return
        end_pt = event.position()
        end_norm = self._to_norm(end_pt)
        moved = math.hypot(end_pt.x() - self._press_pos.x(), end_pt.y() - self._press_pos.y()) > 10.0
        if event.button() == Qt.MouseButton.RightButton:
            self._on_remote({"target": "phone", "op": "long_press", "x": end_norm[0], "y": end_norm[1], "duration_ms": 1100})
        elif moved:
            self._on_remote({
                "target": "phone", "op": "drag",
                "x1": self._press_norm[0], "y1": self._press_norm[1],
                "x2": end_norm[0], "y2": end_norm[1], "duration_ms": 280,
            })
        else:
            self._on_remote({"target": "phone", "op": "click", "x": end_norm[0], "y": end_norm[1]})
        self._press_pos = None
        self._press_norm = None

    def wheelEvent(self, event) -> None:  # type: ignore[override]
        if self._qimg is None:
            return
        nx, ny = self._to_norm(event.position())
        dy = 5 if event.angleDelta().y() > 0 else -5
        self._on_remote({"target": "phone", "op": "scroll", "x": nx, "y": ny, "dy": dy})


class SkydiveMeshPanel(QWidget):
    """Apple Continuity / Phone Mirroring window with auto-collapsing progressive setup."""

    def __init__(self, hub, monitor_geo, exclude_from_capture: bool = True) -> None:
        super().__init__(None)
        self.hub = hub
        self._exclude_from_capture = exclude_from_capture
        self._ui_q: queue.Queue[tuple[str, object]] = queue.Queue()
        self._drag_offset: Optional[QPoint] = None
        self._qr_mode = "web"  # "web" | "adb"
        self._setup_manually_toggled = False

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedSize(404, 696)
        self.move(monitor_geo.x() + monitor_geo.width() - 420, max(20, monitor_geo.y() + monitor_geo.height() - 804))

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 10, 10, 12)
        card = QWidget(self)
        card.setStyleSheet(
            f"QWidget {{ background: transparent; border: none; font-family: {APPLE_FONT_CSS}; }}"
            f"QLabel {{ font-family: {APPLE_FONT_CSS}; border: none; }}"
        )
        outer.addWidget(card)

        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 11, 14, 12)
        lay.setSpacing(8)

        # Minimalist Continuity Header
        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        hdr.addWidget(_traffic_dot("#FF5F57", "关闭多端面板", self.hide))
        self.header_title = QLabel("设备协同")
        self.header_title.setStyleSheet("color: #F5F5F7; font-size: 13px; font-weight: 600; background: transparent;")
        hdr.addWidget(self.header_title)
        hdr.addStretch()

        self.setup_toggle_btn = QPushButton("连接设置")
        self.setup_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setup_toggle_btn.setFixedHeight(24)
        self.setup_toggle_btn.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,14); color: #D1D1D6; border: none; "
            "border-radius: 12px; padding: 0 10px; font-size: 11px; font-weight: 500; }"
            "QPushButton:hover { background: rgba(255,255,255,26); color: #FFFFFF; }"
        )
        self.setup_toggle_btn.clicked.connect(self._toggle_setup_drawer)
        hdr.addWidget(self.setup_toggle_btn)
        lay.addLayout(hdr)

        # Collapsible Pairing & Diagnostics Drawer (auto-hides once phone is live!)
        self.setup_box = QFrame(card)
        self.setup_box.setObjectName("setupDrawer")
        self.setup_box.setStyleSheet(
            "#setupDrawer { background: rgba(255, 255, 255, 8); border: 0.5px solid rgba(255, 255, 255, 18); border-radius: 14px; }"
        )
        s_lay = QVBoxLayout(self.setup_box)
        s_lay.setContentsMargins(10, 9, 10, 9)
        s_lay.setSpacing(7)

        # Segmented QR Mode Switcher
        qr_seg = QFrame(self.setup_box)
        qr_seg.setStyleSheet("background: rgba(255, 255, 255, 11); border-radius: 9px;")
        qr_tabs = QHBoxLayout(qr_seg)
        qr_tabs.setContentsMargins(2, 2, 2, 2)
        qr_tabs.setSpacing(2)
        self.qr_web_btn = QPushButton("扫码遥控电脑")
        self.qr_adb_btn = QPushButton("无线调试配对")
        for b in (self.qr_web_btn, self.qr_adb_btn):
            b.setFixedHeight(22)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
        self.qr_web_btn.clicked.connect(lambda: self._switch_qr_mode("web"))
        self.qr_adb_btn.clicked.connect(lambda: self._switch_qr_mode("adb"))
        qr_tabs.addWidget(self.qr_web_btn)
        qr_tabs.addWidget(self.qr_adb_btn)
        s_lay.addWidget(qr_seg)

        qr_row = QHBoxLayout()
        qr_row.setSpacing(10)
        self.qr_widget = _QRWidget(self.hub.pairing_url, self.setup_box)
        qr_row.addWidget(self.qr_widget, alignment=Qt.AlignmentFlag.AlignVCenter)

        info_col = QVBoxLayout()
        info_col.setSpacing(4)
        self.qr_desc_lbl = QLabel()
        self.qr_desc_lbl.setWordWrap(True)
        self.qr_desc_lbl.setStyleSheet("color: #AEAEB2; font-size: 11px; background: transparent;")
        info_col.addWidget(self.qr_desc_lbl)

        self.url_lbl = QLabel(self.hub.pairing_url)
        self.url_lbl.setWordWrap(True)
        self.url_lbl.setStyleSheet("color: #64D2FF; font-size: 10.5px; font-weight: 500; background: transparent;")
        info_col.addWidget(self.url_lbl)

        self.copy_btn = QPushButton("复制链接")
        self.copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy_btn.setFixedHeight(24)
        self.copy_btn.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,18); color: #F5F5F7; border-radius: 7px; font-size: 11px; font-weight: 500; border: none; }"
            "QPushButton:hover { background: rgba(255,255,255,30); }"
        )
        self.copy_btn.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.hub.pairing_url))
        info_col.addWidget(self.copy_btn)
        qr_row.addLayout(info_col, stretch=1)
        s_lay.addLayout(qr_row)

        inp_css = (
            "QLineEdit { background: rgba(0, 0, 0, 95); color: #F5F5F7; border: 0.5px solid rgba(255, 255, 255, 24); "
            "border-radius: 8px; padding: 0 8px; font-size: 11px; }"
            "QLineEdit:focus { border: 1px solid #0A84FF; }"
        )
        act_btn_css = (
            "QPushButton { background: #0A84FF; color: #FFFFFF; border-radius: 8px; padding: 0 10px; font-size: 11px; font-weight: 600; border: none; }"
            "QPushButton:hover { background: #409CFF; }"
        )
        sub_btn_css = (
            "QPushButton { background: rgba(255,255,255,12); color: #D1D1D6; border-radius: 7px; font-size: 10.5px; font-weight: 500; border: none; padding: 0 6px; }"
            "QPushButton:hover { background: rgba(255,255,255,24); color: #FFFFFF; }"
        )

        pair_row = QHBoxLayout()
        pair_row.setSpacing(5)
        self.pair_host_inp = QLineEdit()
        self.pair_host_inp.setPlaceholderText("首次配对 IP:端口")
        self.pair_host_inp.setFixedHeight(26)
        self.pair_host_inp.setStyleSheet(inp_css)
        self.pair_code_inp = QLineEdit()
        self.pair_code_inp.setPlaceholderText("6位配对码")
        self.pair_code_inp.setFixedWidth(72)
        self.pair_code_inp.setFixedHeight(26)
        self.pair_code_inp.setStyleSheet(inp_css)
        self.pair_code_inp.returnPressed.connect(self._pair_adb)
        pair_btn = QPushButton("配对")
        pair_btn.setFixedHeight(26)
        pair_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        pair_btn.setStyleSheet(sub_btn_css)
        pair_btn.clicked.connect(self._pair_adb)
        pair_row.addWidget(self.pair_host_inp, stretch=1)
        pair_row.addWidget(self.pair_code_inp)
        pair_row.addWidget(pair_btn)
        s_lay.addLayout(pair_row)

        adb_row = QHBoxLayout()
        adb_row.setSpacing(5)
        self.adb_inp = QLineEdit()
        self.adb_inp.setPlaceholderText("无线调试 IP:端口")
        self.adb_inp.setFixedHeight(26)
        self.adb_inp.setStyleSheet(inp_css)
        self.adb_inp.returnPressed.connect(self._connect_adb)
        adb_btn = QPushButton("连接")
        adb_btn.setFixedHeight(26)
        adb_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        adb_btn.setStyleSheet(act_btn_css)
        adb_btn.clicked.connect(self._connect_adb)
        adb_row.addWidget(self.adb_inp, stretch=1)
        adb_row.addWidget(adb_btn)
        s_lay.addLayout(adb_row)

        tools_row = QHBoxLayout()
        tools_row.setSpacing(5)
        for b_txt, cb in (
            ("开发者选项", self._open_dev_opts),
            ("USB转无线", self._usb_to_wifi),
            ("网络诊断", self._diagnose_net),
            ("防火墙", self._allow_firewall),
        ):
            tb = QPushButton(b_txt)
            tb.setFixedHeight(23)
            tb.setCursor(Qt.CursorShape.PointingHandCursor)
            tb.setStyleSheet(sub_btn_css)
            tb.clicked.connect(cb)
            tools_row.addWidget(tb)
        s_lay.addLayout(tools_row)
        lay.addWidget(self.setup_box)

        # Clean Single-Line Status / Permission Callout
        status_row = QHBoxLayout()
        status_row.setSpacing(6)
        self.status_lbl = QLabel("同一 Wi-Fi 下扫码或连接无线调试即可开启双端协同")
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setStyleSheet(
            "color: #8E8E93; font-size: 11px; background: transparent; padding: 2px 4px;"
        )
        status_row.addWidget(self.status_lbl, stretch=1)

        self.quick_dev_btn = QPushButton("开发者选项 ↗")
        self.quick_dev_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.quick_dev_btn.setFixedHeight(23)
        self.quick_dev_btn.setStyleSheet(
            "QPushButton { background: rgba(255, 159, 10, 215); color: #111114; border-radius: 7px; padding: 0 9px; font-size: 10.5px; font-weight: 600; border: none; }"
        )
        self.quick_dev_btn.clicked.connect(self._open_dev_opts)
        self.quick_dev_btn.hide()
        status_row.addWidget(self.quick_dev_btn)
        lay.addLayout(status_row)

        # Edge-to-Edge Live Phone Mirror
        self.mirror = _PhoneMirrorCanvas(self._dispatch_phone_input, self)
        lay.addWidget(self.mirror, stretch=1)

        # Minimalist Apple Gesture Bar
        nav_row = QHBoxLayout()
        nav_row.setSpacing(6)
        for label, nav_op in (("‹ 返回", "back"), ("○ 主屏幕", "home"), ("▢ 多任务", "recents")):
            nb = QPushButton(label)
            nb.setFixedHeight(26)
            nb.setCursor(Qt.CursorShape.PointingHandCursor)
            nb.setStyleSheet(sub_btn_css)
            nb.clicked.connect(lambda _, op=nav_op: self._dispatch_phone_input({"target": "phone", "op": "mobile_nav", "button": op}))
            nav_row.addWidget(nb)
        lay.addLayout(nav_row)

        # Continuity Shared Clipboard Bar
        v_row = QHBoxLayout()
        v_row.setSpacing(6)
        self.vault_inp = QLineEdit()
        self.vault_inp.setPlaceholderText("通用剪贴板：发送文字或链接至手机…")
        self.vault_inp.setFixedHeight(27)
        self.vault_inp.setStyleSheet(inp_css)
        self.vault_inp.returnPressed.connect(self._push_vault)
        v_btn = QPushButton("同步")
        v_btn.setFixedHeight(27)
        v_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        v_btn.setStyleSheet(sub_btn_css)
        v_btn.clicked.connect(self._push_vault)
        v_row.addWidget(self.vault_inp, stretch=1)
        v_row.addWidget(v_btn)
        lay.addLayout(v_row)

        self._switch_qr_mode("web")
        self._prefill_neighbor_ip()
        if self.hub.has_device("phone"):
            self.setup_box.hide()
            self.header_title.setText("设备协同  ·  已连接")

        self.hub.on_phone_frame_Listeners.append(lambda jpg, _w, _h: self._ui_q.put(("frame", jpg)))
        self.hub.on_hub_state_listeners.append(lambda snap: self._ui_q.put(("state", snap)))

        self._poll_timer = QTimer(self)
        self._poll_timer.timeout.connect(self._drain_ui_q)
        self._poll_timer.start(45)

    def _toggle_setup_drawer(self) -> None:
        self._setup_manually_toggled = True
        if self.setup_box.isVisible():
            self.setup_box.hide()
        else:
            self.setup_box.show()

    def _prefill_neighbor_ip(self) -> None:
        from .mobile_adb import list_lan_neighbor_ips

        peers = list_lan_neighbor_ips(self.hub.lan_ip)
        if peers:
            p0 = peers[0]
            if not self.pair_host_inp.text():
                self.pair_host_inp.setText(f"{p0}:")
            if not self.adb_inp.text():
                self.adb_inp.setText(f"{p0}:")
            self.status_lbl.setText(f"已发现同网设备 {p0}，填入无线调试端口即可连接")

    def _switch_qr_mode(self, mode: str) -> None:
        self._qr_mode = mode
        active_css = (
            "QPushButton { background: rgba(245, 245, 247, 242); color: #111114; border-radius: 7px; font-size: 11px; font-weight: 600; border: none; }"
        )
        idle_css = (
            "QPushButton { background: transparent; color: #8E8E93; border-radius: 7px; font-size: 11px; font-weight: 500; border: none; }"
            "QPushButton:hover { color: #F5F5F7; }"
        )
        if mode == "adb":
            self.qr_web_btn.setStyleSheet(idle_css)
            self.qr_adb_btn.setStyleSheet(active_css)
            payload = self.hub.adb_qr_payload or "WIFI:T:ADB;S:skydive;P:123456;;"
            self.qr_widget.set_payload(payload)
            self.qr_desc_lbl.setText("手机【开发者选项 → 无线调试 → 使用二维码配对】扫码即连")
            self.url_lbl.setText("若路由器开启隔离，请使用下方 6 位配对码")
            self.copy_btn.hide()
        else:
            self.qr_web_btn.setStyleSheet(active_css)
            self.qr_adb_btn.setStyleSheet(idle_css)
            self.qr_widget.set_payload(self.hub.pairing_url)
            self.qr_desc_lbl.setText("手机相机或浏览器扫码：免装 App 语音指挥与触控电脑")
            self.url_lbl.setText(self.hub.pairing_url)
            self.copy_btn.show()

    def _drain_ui_q(self) -> None:
        latest_frame: Optional[bytes] = None
        latest_state: Optional[dict] = None
        latest_msg: Optional[str] = None
        latest_ip_fill: Optional[str] = None
        while True:
            try:
                kind, payload = self._ui_q.get_nowait()
                if kind == "frame":
                    latest_frame = payload  # type: ignore[assignment]
                elif kind == "state":
                    latest_state = payload  # type: ignore[assignment]
                elif kind == "msg":
                    latest_msg = str(payload)
                elif kind == "fill_ip":
                    latest_ip_fill = str(payload)
            except queue.Empty:
                break
        if latest_frame is not None:
            self.mirror.set_jpeg_frame(latest_frame)
        if latest_state is not None:
            if self._qr_mode == "web":
                url = str(latest_state.get("pairing_url", self.hub.pairing_url))
                self.url_lbl.setText(url)
                self.qr_widget.set_payload(url)
            elif self._qr_mode == "adb" and latest_state.get("adb_qr_payload"):
                self.qr_widget.set_payload(str(latest_state["adb_qr_payload"]))

            phone_dev = next((d for d in latest_state.get("devices", []) if d.get("id") == "phone" and d.get("online")), None)
            if phone_dev is not None:
                lbl = str(phone_dev.get("label", "Android")).split(" (")[0]
                self.header_title.setText(f"设备协同  ·  {lbl}")
                if not self._setup_manually_toggled and self.setup_box.isVisible():
                    self.setup_box.hide()
            else:
                self.header_title.setText("设备协同")

            det_ip = str(latest_state.get("detected_phone_ip", "")).strip()
            if det_ip:
                if not self.pair_host_inp.text():
                    self.pair_host_inp.setText(f"{det_ip}:")
                if not self.adb_inp.text():
                    self.adb_inp.setText(f"{det_ip}:")

            perm_warn = str(latest_state.get("phone_permission_warning", "")).strip()
            if perm_warn:
                self.quick_dev_btn.show()
                self.status_lbl.setStyleSheet(
                    "color: #FFD60A; font-size: 11px; background: rgba(255, 159, 10, 28); "
                    "border: 0.5px solid rgba(255, 159, 10, 95); border-radius: 8px; padding: 4px 8px;"
                )
                self.status_lbl.setText("请在手机开发者选项开启【USB 调试（安全设置）】以允许电脑触控")
            else:
                self.quick_dev_btn.hide()
        if latest_ip_fill:
            cur = self.adb_inp.text().strip()
            if not cur or cur.endswith(":"):
                self.adb_inp.setText(f"{latest_ip_fill}:")
                self.adb_inp.setFocus()
        if latest_msg is not None:
            is_warn = "⚠️" in latest_msg or "❌" in latest_msg or "拦截" in latest_msg
            self.status_lbl.setStyleSheet(
                (
                    "color: #FFD60A; font-size: 11px; background: rgba(255, 159, 10, 28); "
                    "border: 0.5px solid rgba(255, 159, 10, 95); border-radius: 8px; padding: 4px 8px;"
                )
                if is_warn
                else "color: #8E8E93; font-size: 11px; background: transparent; padding: 2px 4px;"
            )
            self.status_lbl.setText(latest_msg)

    def _run_bg(self, label: str, fn: Callable[[], None]) -> None:
        self.status_lbl.setText(label)
        threading.Thread(target=fn, daemon=True).start()

    def _pair_adb(self) -> None:
        hp = self.pair_host_inp.text().strip()
        code = self.pair_code_inp.text().strip()
        if not hp or not code:
            self.status_lbl.setText("请填入配对弹窗内的 IP:端口 与 6 位配对码")
            return
        from .mobile_adb import pair_wireless_adb

        def _work() -> None:
            res = pair_wireless_adb(hp, code, local_ip=self.hub.lan_ip, mesh_port=self.hub.port)
            if res.get("connected"):
                self.hub._try_discover_adb_once()
            elif res.get("paired") and res.get("phone_ip"):
                self._ui_q.put(("fill_ip", str(res["phone_ip"])))
            self._ui_q.put(("msg", str(res.get("message", ""))))

        self._run_bg(f"正在配对 {hp}…", _work)

    def _connect_adb(self) -> None:
        hp = self.adb_inp.text().strip()
        if not hp:
            self.status_lbl.setText("请填入无线调试主界面的 IP:端口")
            return
        from .mobile_adb import connect_wireless_adb

        def _work() -> None:
            ok, msg = connect_wireless_adb(hp, local_ip=self.hub.lan_ip, mesh_port=self.hub.port)
            if ok:
                self.hub._try_discover_adb_once()
            self._ui_q.put(("msg", msg))

        self._run_bg(f"正在连接 {hp}…", _work)

    def _usb_to_wifi(self) -> None:
        from .mobile_adb import enable_usb_to_wireless_adb

        def _work() -> None:
            ok, msg = enable_usb_to_wireless_adb(local_ip=self.hub.lan_ip, mesh_port=self.hub.port)
            if ok:
                self.hub._try_discover_adb_once()
            self._ui_q.put(("msg", msg))

        self._run_bg("正在将 USB 设备切换为无线模式…", _work)

    def _diagnose_net(self) -> None:
        target = self.adb_inp.text().strip() or self.pair_host_inp.text().strip()
        from .mobile_adb import diagnose_wireless_environment

        def _work() -> None:
            diag = diagnose_wireless_environment(self.hub.lan_ip, self.hub.port, target_phone_ip=target)
            if diag.get("adb_devices"):
                self.hub._try_discover_adb_once()
            self._ui_q.put(("msg", str(diag.get("summary", ""))))

        self._run_bg("正在检测局域网与无线调试环境…", _work)

    def _open_dev_opts(self) -> None:
        from .mobile_adb import open_adb_developer_options

        ep = self.hub.get_phone_endpoint()
        serial = getattr(getattr(ep, "actor", None), "serial", None) if ep else None

        def _work() -> None:
            _ok, msg = open_adb_developer_options(serial=serial)
            self._ui_q.put(("msg", msg))

        self._run_bg("正在手机上打开开发者选项…", _work)

    def _allow_firewall(self) -> None:
        from .mobile_adb import ensure_windows_firewall_rule

        _ok, msg = ensure_windows_firewall_rule(port=self.hub.port, interactive_uac=True)
        self.status_lbl.setText(msg)

    def _dispatch_phone_input(self, payload: dict) -> None:
        loop = getattr(self.hub, "_loop", None)
        if loop is not None and not loop.is_closed():
            import asyncio

            fut = asyncio.run_coroutine_threadsafe(self.hub.execute_human_remote_input(payload, source="pc"), loop)
            fut.add_done_callback(
                lambda f: self._ui_q.put(("msg", str(f.result().get("error", ""))))
                if (not f.cancelled() and not f.exception() and isinstance(f.result(), dict) and f.result().get("status") == "permission_denied")
                else None
            )

    def _push_vault(self) -> None:
        val = self.vault_inp.text().strip()
        if not val:
            return
        self.vault_inp.clear()
        self.hub.vault.put("剪贴板", val, source="pc")
        self.hub.record_feed("cmd", "PC 同步", val[:72])

    def paintEvent(self, event) -> None:  # type: ignore[override]
        _paint_glass_surface(self, radius=20.0, pad=8.0, bg_alpha=244, rim_alpha=38)

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        if sys.platform == "win32" and self._exclude_from_capture:
            try:
                ctypes.windll.user32.SetWindowDisplayAffinity(int(self.winId()), 0x00000011)
            except Exception:
                pass

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() < 44:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event) -> None:  # type: ignore[override]
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[override]
        self._drag_offset = None


class _SkydiveRegionSelector(QWidget):
    """Interactive dark-glass rubber-band screen region selector (`F8` / `⌖ 框选`)."""

    def __init__(
        self,
        target_geo,
        on_picked: Callable[[float, float, float, float], None],
        exclude_from_capture: bool = True,
    ) -> None:
        super().__init__(None)
        self._on_picked = on_picked
        self._exclude_from_capture = exclude_from_capture
        self._origin: Optional[QPointF] = None
        self._current: Optional[QPointF] = None
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setGeometry(target_geo)

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        if sys.platform == "win32" and self._exclude_from_capture:
            try:
                ctypes.windll.user32.SetWindowDisplayAffinity(int(self.winId()), 0x00000011)
            except Exception:
                pass

    def keyPressEvent(self, event) -> None:  # type: ignore[override]
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.RightButton:
            self.close()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._origin = event.position()
            self._current = event.position()
            self.update()

    def mouseMoveEvent(self, event) -> None:  # type: ignore[override]
        if self._origin is not None:
            self._current = event.position()
            self.update()

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton and self._origin is not None and self._current is not None:
            w = max(1.0, float(self.width()))
            h = max(1.0, float(self.height()))
            x1, x2 = sorted((self._origin.x(), self._current.x()))
            y1, y2 = sorted((self._origin.y(), self._current.y()))
            self._origin = None
            self._current = None
            self.close()
            if (x2 - x1) >= 24.0 and (y2 - y1) >= 24.0:
                self._on_picked(
                    max(0.0, min(1000.0, (x1 / w) * 1000.0)),
                    max(0.0, min(1000.0, (y1 / h) * 1000.0)),
                    max(0.0, min(1000.0, (x2 / w) * 1000.0)),
                    max(0.0, min(1000.0, (y2 / h) * 1000.0)),
                )

    def paintEvent(self, event) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())

        full_path = QPainterPath()
        full_path.addRect(QRectF(0, 0, w, h))
        sel_rect: Optional[QRectF] = None
        if self._origin is not None and self._current is not None:
            x1, x2 = sorted((self._origin.x(), self._current.x()))
            y1, y2 = sorted((self._origin.y(), self._current.y()))
            sel_rect = QRectF(x1, y1, max(2.0, x2 - x1), max(2.0, y2 - y1))
            hole = QPainterPath()
            hole.addRoundedRect(sel_rect, 8.0, 8.0)
            full_path = full_path.subtracted(hole)

        p.fillPath(full_path, QColor(8, 10, 16, 128))
        if sel_rect is not None:
            p.setPen(QPen(QColor(100, 210, 255, 240), 2.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(sel_rect, 8.0, 8.0)

        banner = "⌖ 拖拽框选专注区域（框外隐私自动屏蔽 · 右键或 Esc 取消）"
        p.setFont(QFont("Microsoft YaHei UI", 10, QFont.Weight.DemiBold))
        tw = p.fontMetrics().horizontalAdvance(banner) + 36
        brect = QRectF((w - tw) / 2.0, 24.0, tw, 34.0)
        p.setPen(QPen(QColor(100, 210, 255, 110), 1.0))
        p.setBrush(QColor(18, 19, 26, 238))
        p.drawRoundedRect(brect, 17.0, 17.0)
        p.setPen(QColor(245, 245, 247))
        p.drawText(brect, Qt.AlignmentFlag.AlignCenter, banner)
        p.end()


class SkydiveApiKeyDialog(QDialog):
    """One-time foolproof DeepSeek API Key onboarding card for non-technical desktop users."""

    def __init__(
        self,
        monitor_geo,
        initial_key: str = "",
        reason: str = "",
        pending_task: str = "",
        allow_demo_fallback: bool = True,
        on_saved: Optional[Callable[[str, str, str, str], None]] = None,
        exclude_from_capture: bool = True,
    ) -> None:
        super().__init__(None)
        self._exclude_from_capture = exclude_from_capture
        self._on_saved = on_saved
        self._pending_task = pending_task
        self._demo_requested = False
        self._verify_result: Optional[dict[str, Any]] = None
        self._drag_offset: Optional[QPoint] = None

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Dialog
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        w, h = 480, 305
        self.setFixedSize(w, h)
        cx = monitor_geo.x() + (monitor_geo.width() - w) // 2
        cy = monitor_geo.y() + max(60, (monitor_geo.height() - h) // 2 - 30)
        self.move(cx, cy)

        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(12)

        top_row = QHBoxLayout()
        title = QLabel("✦ 欢迎使用 CoDive 智能电脑助手")
        title.setStyleSheet(f"color: #F5F5F7; font-size: 16.5px; font-weight: 700; font-family: {APPLE_FONT_CSS}; background: transparent;")
        top_row.addWidget(title)
        top_row.addStretch(1)
        close_btn = QPushButton("×")
        close_btn.setFixedSize(26, 26)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,14); color: #AEAEB2; border: none; border-radius: 13px; font-size: 15px; }"
            "QPushButton:hover { background: rgba(255,69,58,210); color: #FFFFFF; }"
        )
        close_btn.clicked.connect(self.reject)
        top_row.addWidget(close_btn)
        root.addLayout(top_row)

        sub = QLabel("只需粘贴一次 DeepSeek API 密钥，以后打开就能直接打字或说话让电脑帮你做事。")
        sub.setWordWrap(True)
        sub.setStyleSheet(f"color: #AEAEB2; font-size: 12.5px; line-height: 1.45; font-family: {APPLE_FONT_CSS}; background: transparent;")
        root.addWidget(sub)

        inp_row = QHBoxLayout()
        inp_row.setSpacing(7)
        self.key_input = QLineEdit()
        self.key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_input.setPlaceholderText("在此粘贴 sk- 开头的 DeepSeek 密钥…")
        if initial_key:
            self.key_input.setText(initial_key)
        self.key_input.setFixedHeight(38)
        self.key_input.setStyleSheet(
            f"QLineEdit {{ background: rgba(255,255,255,12); color: #F5F5F7; border: 1px solid rgba(255,255,255,32); "
            f"border-radius: 10px; padding: 0 12px; font-size: 13px; font-family: {APPLE_FONT_CSS}; }}"
            "QLineEdit:focus { border: 1px solid #0A84FF; background: rgba(255,255,255,18); }"
        )
        self.key_input.returnPressed.connect(self._click_save)
        inp_row.addWidget(self.key_input, stretch=1)

        self.paste_btn = QPushButton("粘贴")
        self.paste_btn.setFixedHeight(38)
        self.paste_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.paste_btn.setStyleSheet(
            f"QPushButton {{ background: rgba(255,255,255,16); color: #F5F5F7; border: 1px solid rgba(255,255,255,26); "
            f"border-radius: 10px; padding: 0 13px; font-size: 12.5px; font-weight: 600; font-family: {APPLE_FONT_CSS}; }}"
            "QPushButton:hover { background: rgba(255,255,255,28); }"
        )
        self.paste_btn.clicked.connect(self._paste_clipboard)
        inp_row.addWidget(self.paste_btn)

        self.eye_btn = QPushButton("显示")
        self.eye_btn.setFixedHeight(38)
        self.eye_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.eye_btn.setStyleSheet(
            f"QPushButton {{ background: rgba(255,255,255,10); color: #AEAEB2; border: 1px solid rgba(255,255,255,20); "
            f"border-radius: 10px; padding: 0 11px; font-size: 12px; font-family: {APPLE_FONT_CSS}; }}"
            "QPushButton:hover { color: #FFFFFF; }"
        )
        self.eye_btn.clicked.connect(self._toggle_echo)
        inp_row.addWidget(self.eye_btn)
        root.addLayout(inp_row)

        link_btn = QPushButton("没有密钥？点此打开 DeepSeek 官网 30 秒免费获取 ↗")
        link_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        link_btn.setStyleSheet(
            f"QPushButton {{ background: transparent; color: #64D2FF; border: none; text-align: left; "
            f"padding: 2px 0; font-size: 12px; font-weight: 600; font-family: {APPLE_FONT_CSS}; }}"
            "QPushButton:hover { color: #99E2FF; text-decoration: underline; }"
        )
        link_btn.clicked.connect(lambda: webbrowser.open(DEEPSEEK_KEY_PORTAL_URL))
        root.addWidget(link_btn)

        self.status_lbl = QLabel(reason or "密钥仅加密保存在您自己的电脑本地，绝不上传第三方。")
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setStyleSheet(
            f"color: {'#FF9F0A' if reason else '#8E8E93'}; font-size: 12px; font-family: {APPLE_FONT_CSS}; background: transparent;"
        )
        root.addWidget(self.status_lbl)
        root.addStretch(1)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        if allow_demo_fallback:
            self.secondary_btn = QPushButton("先免密钥体验演示")
            self.secondary_btn.clicked.connect(self._choose_demo)
        else:
            self.secondary_btn = QPushButton("稍后再说")
            self.secondary_btn.clicked.connect(self.reject)
        self.secondary_btn.setFixedHeight(38)
        self.secondary_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.secondary_btn.setStyleSheet(
            f"QPushButton {{ background: rgba(255,255,255,12); color: #D1D1D6; border: 1px solid rgba(255,255,255,22); "
            f"border-radius: 11px; padding: 0 16px; font-size: 12.5px; font-weight: 600; font-family: {APPLE_FONT_CSS}; }}"
            "QPushButton:hover { background: rgba(255,255,255,22); color: #FFFFFF; }"
        )
        btn_row.addWidget(self.secondary_btn)
        btn_row.addStretch(1)

        self.save_btn = QPushButton("保存并开始使用")
        self.save_btn.setFixedHeight(38)
        self.save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_btn.setStyleSheet(
            f"QPushButton {{ background: #0A84FF; color: #FFFFFF; border: none; "
            f"border-radius: 11px; padding: 0 22px; font-size: 13.5px; font-weight: 700; font-family: {APPLE_FONT_CSS}; }}"
            "QPushButton:hover { background: #2B95FF; }"
            "QPushButton:disabled { background: rgba(10,132,255,110); color: rgba(255,255,255,160); }"
        )
        self.save_btn.clicked.connect(self._click_save)
        btn_row.addWidget(self.save_btn)
        root.addLayout(btn_row)

        self._poll_timer = QTimer(self)
        self._poll_timer.timeout.connect(self._check_verify_done)

    @property
    def demo_requested(self) -> bool:
        return self._demo_requested

    def set_pending_context(self, reason: str = "", pending_task: str = "") -> None:
        if pending_task:
            self._pending_task = pending_task
        if reason:
            self.status_lbl.setText(reason)
            self.status_lbl.setStyleSheet(f"color: #FF9F0A; font-size: 12px; font-family: {APPLE_FONT_CSS}; background: transparent;")

    def _paste_clipboard(self) -> None:
        clip = QGuiApplication.clipboard()
        txt = clean_pasted_api_key(clip.text() if clip is not None else "")
        if txt:
            self.key_input.setText(txt)
            self.status_lbl.setText("✓ 已从剪贴板粘贴，点击右下角【保存并开始使用】即可。")
            self.status_lbl.setStyleSheet(f"color: #30D158; font-size: 12px; font-family: {APPLE_FONT_CSS}; background: transparent;")

    def _toggle_echo(self) -> None:
        if self.key_input.echoMode() == QLineEdit.EchoMode.Password:
            self.key_input.setEchoMode(QLineEdit.EchoMode.Normal)
            self.eye_btn.setText("隐藏")
        else:
            self.key_input.setEchoMode(QLineEdit.EchoMode.Password)
            self.eye_btn.setText("显示")

    def _choose_demo(self) -> None:
        self._demo_requested = True
        self.reject()

    def _click_save(self) -> None:
        cleaned = clean_pasted_api_key(self.key_input.text())
        if not cleaned or len(cleaned) < 10:
            self.status_lbl.setText("请先粘贴完整的 DeepSeek API 密钥（以 sk- 开头）。")
            self.status_lbl.setStyleSheet(f"color: #FF453A; font-size: 12px; font-family: {APPLE_FONT_CSS}; background: transparent;")
            return
        self.key_input.setText(cleaned)
        self.save_btn.setEnabled(False)
        self.save_btn.setText("正在连接验证…")
        self.status_lbl.setText("正在连接 DeepSeek 验证密钥可用性…")
        self.status_lbl.setStyleSheet(f"color: #64D2FF; font-size: 12px; font-family: {APPLE_FONT_CSS}; background: transparent;")
        self._verify_result = None

        def _worker() -> None:
            self._verify_result = verify_deepseek_api_key(
                cleaned,
                base_url=DEEPSEEK_DEFAULT_BASE_URL,
                preferred_model=DEEPSEEK_DEFAULT_MODEL,
            )

        threading.Thread(target=_worker, name="codive-key-verify", daemon=True).start()
        self._poll_timer.start(40)

    def _check_verify_done(self) -> None:
        res = self._verify_result
        if res is None:
            return
        self._poll_timer.stop()
        self.save_btn.setEnabled(True)
        self.save_btn.setText("保存并开始使用")
        if not res.get("ok"):
            self.status_lbl.setText(str(res.get("error") or "验证未通过，请检查密钥是否正确。"))
            self.status_lbl.setStyleSheet(f"color: #FF453A; font-size: 12px; font-family: {APPLE_FONT_CSS}; background: transparent;")
            return
        key = str(res["api_key"])
        base = str(res.get("base_url") or DEEPSEEK_DEFAULT_BASE_URL)
        model = str(res.get("model") or DEEPSEEK_DEFAULT_MODEL)
        save_user_settings(api_key=key, base_url=base, model=model, provider="openai_compat")
        if self._on_saved is not None:
            self._on_saved(key, base, model, self._pending_task)
        self.accept()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        _paint_glass_surface(self, radius=20.0, pad=8.0, bg_alpha=246, rim_alpha=44)

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        if sys.platform == "win32" and self._exclude_from_capture:
            try:
                ctypes.windll.user32.SetWindowDisplayAffinity(int(self.winId()), 0x00000011)
            except Exception:
                pass
        self.key_input.setFocus()

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() < 52:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event) -> None:  # type: ignore[override]
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[override]
        self._drag_offset = None


class SkydiveConfirmDialog(QDialog):
    """Plain-Chinese GUI safety confirmation card replacing console-only `input()` for sensitive actions."""

    def __init__(self, monitor_geo, summary: str, exclude_from_capture: bool = True) -> None:
        super().__init__(None)
        self._exclude_from_capture = exclude_from_capture
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Dialog
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        w, h = 435, 225
        self.setFixedSize(w, h)
        cx = monitor_geo.x() + (monitor_geo.width() - w) // 2
        cy = monitor_geo.y() + max(80, (monitor_geo.height() - h) // 2)
        self.move(cx, cy)

        root = QVBoxLayout(self)
        root.setContentsMargins(26, 22, 26, 22)
        root.setSpacing(12)

        title = QLabel("🛡️ 安全保护：请确认此操作")
        title.setStyleSheet(f"color: #FF9F0A; font-size: 15.5px; font-weight: 700; font-family: {APPLE_FONT_CSS}; background: transparent;")
        root.addWidget(title)

        desc = QLabel(f"CoDive 即将执行可能涉及提交、删除或付款的动作：\n{summary[:140]}")
        desc.setWordWrap(True)
        desc.setStyleSheet(f"color: #F5F5F7; font-size: 12.8px; line-height: 1.45; font-family: {APPLE_FONT_CSS}; background: transparent;")
        root.addWidget(desc)
        root.addStretch(1)

        row = QHBoxLayout()
        row.setSpacing(12)
        cancel_btn = QPushButton("取消，不要执行")
        cancel_btn.setFixedHeight(36)
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.setStyleSheet(
            f"QPushButton {{ background: rgba(255,255,255,15); color: #F5F5F7; border: 1px solid rgba(255,255,255,28); "
            f"border-radius: 10px; padding: 0 18px; font-size: 12.5px; font-weight: 600; font-family: {APPLE_FONT_CSS}; }}"
            "QPushButton:hover { background: rgba(255,255,255,28); }"
        )
        cancel_btn.clicked.connect(self.reject)
        row.addWidget(cancel_btn)
        row.addStretch(1)

        ok_btn = QPushButton("允许执行")
        ok_btn.setFixedHeight(36)
        ok_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        ok_btn.setStyleSheet(
            f"QPushButton {{ background: #FF9F0A; color: #111114; border: none; "
            f"border-radius: 10px; padding: 0 22px; font-size: 13px; font-weight: 700; font-family: {APPLE_FONT_CSS}; }}"
            "QPushButton:hover { background: #FFB340; }"
        )
        ok_btn.clicked.connect(self.accept)
        row.addWidget(ok_btn)
        root.addLayout(row)

    def paintEvent(self, event) -> None:  # type: ignore[override]
        _paint_glass_surface(self, radius=18.0, pad=8.0, bg_alpha=246, rim_alpha=44)

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        if sys.platform == "win32" and self._exclude_from_capture:
            try:
                ctypes.windll.user32.SetWindowDisplayAffinity(int(self.winId()), 0x00000011)
            except Exception:
                pass

    @classmethod
    def ask(cls, monitor_geo, summary: str, exclude_from_capture: bool = True) -> bool:
        dlg = cls(monitor_geo=monitor_geo, summary=summary, exclude_from_capture=exclude_from_capture)
        return dlg.exec() == int(QDialog.DialogCode.Accepted)
