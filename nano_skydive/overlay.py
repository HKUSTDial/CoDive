"""Click-through desktop HUD overlay + floating Spotlight command & voice dock."""

from __future__ import annotations

import ctypes
import math
import queue
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from PyQt6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, QUrl
from PyQt6.QtGui import (
    QColor,
    QFont,
    QGuiApplication,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
)
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from .protocol import AgentState, CollabMode, MonitorRect, OverlayEvent
from .qr_mini import encode_qr_matrix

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


class SkydiveCommandBar(QWidget):
    """Floating bottom Spotlight-style desktop command & voice dock (excluded from AI screenshots)."""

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
        background_mode: bool = True,
        exclude_from_capture: bool = True,
        mic_active: bool = False,
        tts_active: bool = True,
    ) -> None:
        super().__init__(None)
        self._exclude_from_capture = exclude_from_capture
        self._on_submit = on_submit_command
        self._on_toggle_mic = on_toggle_mic
        self._on_toggle_tts = on_toggle_tts
        self._on_toggle_pause = on_toggle_pause
        self._on_quit = on_quit
        self._on_toggle_mesh = on_toggle_mesh
        self._on_toggle_bg_mode = on_toggle_bg_mode
        self._on_toggle_popup = on_toggle_popup
        self._bg_mode = bool(background_mode)
        self._bg_busy = False
        self._mic_active = mic_active
        self._tts_active = tts_active
        self._active_mode = initial_mode
        self._recording_demo = False
        self._proactive_ready = False
        self._collab_waiting = False
        self._drag_offset: Optional[QPoint] = None
        self._last_external_hwnd: int = 0
        self._player = None
        self._audio_out = None

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        bar_w = min(1180, max(820, monitor_geo.width() - 28))
        self.setFixedSize(bar_w, 58)
        cx = monitor_geo.x() + (monitor_geo.width() - bar_w) // 2
        cy = monitor_geo.y() + monitor_geo.height() - 106
        self.move(cx, cy)

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self.card = QFrame(self)
        self.card.setObjectName("dockCard")
        self._apply_card_border((56, 189, 248))
        outer.addWidget(self.card)

        row = QHBoxLayout(self.card)
        row.setContentsMargins(14, 7, 12, 7)
        row.setSpacing(8)

        # Drag Handle
        self.grip = QLabel("🪂")
        self.grip.setToolTip("按住拖动悬浮栏")
        self.grip.setStyleSheet("font-size: 18px; background: transparent; border: none; padding: 0 2px;")
        self.grip.setCursor(Qt.CursorShape.SizeAllCursor)
        row.addWidget(self.grip)

        # Hands-Free Mic Toggle
        self.mic_btn = QPushButton()
        self.mic_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mic_btn.setFixedHeight(36)
        self.mic_btn.clicked.connect(self._click_mic)
        row.addWidget(self.mic_btn)

        # TTS Voice Reply Toggle
        self.tts_btn = QPushButton()
        self.tts_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.tts_btn.setFixedSize(36, 36)
        self.tts_btn.setToolTip("开启/静音 AI 语音播报回复")
        self.tts_btn.clicked.connect(self._click_tts)
        row.addWidget(self.tts_btn)

        # Floating Input Field
        self.input = QLineEdit()
        self.input.setPlaceholderText("输入指令回车执行，或点左侧 🎙️ 直接开口说话…")
        self.input.setFixedHeight(38)
        self.input.setStyleSheet(
            "QLineEdit { background: rgba(2, 6, 23, 210); color: #f8fafc; border: 1px solid rgba(148, 163, 184, 80); "
            "border-radius: 11px; padding: 0 14px; font-size: 14px; font-family: 'Segoe UI', 'Microsoft YaHei UI'; }"
            "QLineEdit:focus { border: 1.5px solid #38bdf8; }"
        )
        self.input.returnPressed.connect(self._submit_input)
        row.addWidget(self.input, stretch=1)

        # 4 Collaboration Mode Pills
        self._mode_btns: dict[CollabMode, QPushButton] = {}
        mode_labels = [
            (CollabMode.AUTO, "Auto", "自动判断代劳或教学"),
            (CollabMode.ACT, "Act", "Act for me: 直接帮我操作"),
            (CollabMode.TEACH, "Teach", "Teach me: 只画框指路，绝不代点"),
            (CollabMode.COLLAB, "Collab", "Work with me: 关键步骤交棒协作"),
        ]
        for m, title, tip in mode_labels:
            b = QPushButton(title)
            b.setToolTip(tip)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFixedHeight(32)
            b.clicked.connect(lambda _, mode=m: self._select_mode(mode))
            self._mode_btns[m] = b
            row.addWidget(b)

        # Collab Turn-Gated Handoff "Continue Next Step" Button (shown only when waiting for human partner)
        self.continue_btn = QPushButton("⏭ 继续")
        self.continue_btn.setToolTip("协作模式：鼠标当前完全归你；点此（或按 F8）让 AI 推进下一步")
        self.continue_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.continue_btn.setFixedHeight(32)
        self.continue_btn.setStyleSheet(
            "QPushButton { background: #0d9488; color: #ffffff; border: 1px solid #5eead4; "
            "border-radius: 9px; padding: 0 11px; font-size: 12px; font-weight: bold; }"
            "QPushButton:hover { background: #0f766e; border-color: #ffffff; }"
        )
        self.continue_btn.clicked.connect(self._click_continue)
        self.continue_btn.hide()
        row.addWidget(self.continue_btn)

        # Trajectory Imitation & Proactive Takeover Button ("先点这里、后点那里 -> AI接力")
        self.imitate_btn = QPushButton("👣 示范")
        self.imitate_btn.setToolTip("轨迹模仿：点击开始示范（先点这里、后点那里），再点【⚡ AI接力】自动模仿完成剩余工作")
        self.imitate_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.imitate_btn.setFixedHeight(32)
        self.imitate_btn.clicked.connect(self._click_imitate)
        row.addWidget(self.imitate_btn)

        # Background vs Foreground Mode Toggle (Default = 👻 后台无干扰模式)
        self.bg_mode_btn = QPushButton()
        self.bg_mode_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.bg_mode_btn.setFixedHeight(32)
        self.bg_mode_btn.clicked.connect(self._click_bg_mode)
        row.addWidget(self.bg_mode_btn)

        # Pop-Up Live Background Workspace PiP Button (F10)
        self.popup_btn = QPushButton("🪟 看看")
        self.popup_btn.setToolTip("弹出 / 收起后台实时工作台画中画小窗 (快捷键 F10) — 不抢焦点，随时点击或切到前台")
        self.popup_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.popup_btn.setFixedHeight(32)
        if self._on_toggle_popup is not None:
            self.popup_btn.clicked.connect(self._on_toggle_popup)
        else:
            self.popup_btn.clicked.connect(lambda: self._on_submit("/popup"))
        row.addWidget(self.popup_btn)

        # Multi-Device Synergy (SDP/1.0 Android <-> PC) Drawer Toggle
        self.mesh_btn = QPushButton("📱 多端")
        self.mesh_btn.setToolTip("打开多端协同舱：手机扫码接入、双端共享信息舱、在电脑直接操控安卓屏幕")
        self.mesh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mesh_btn.setFixedHeight(32)
        self.mesh_btn.setStyleSheet(
            "QPushButton { background: rgba(30, 41, 59, 195); color: #7dd3fc; border: 1px solid rgba(56,189,248,110); "
            "border-radius: 9px; padding: 0 10px; font-size: 12px; font-weight: bold; }"
            "QPushButton:hover { border-color: #ffffff; color: #ffffff; }"
        )
        if self._on_toggle_mesh is not None:
            self.mesh_btn.clicked.connect(self._on_toggle_mesh)
        else:
            self.mesh_btn.hide()
        row.addWidget(self.mesh_btn)

        # Pause / Resume & Quit
        self.pause_btn = QPushButton("⏸")
        self.pause_btn.setToolTip("暂停 / 恢复 AI 控制 (快捷键 F9)")
        self.pause_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pause_btn.setFixedSize(34, 34)
        self.pause_btn.setStyleSheet(self._icon_btn_css("#334155", "#f8fafc"))
        self.pause_btn.clicked.connect(self._on_toggle_pause)
        row.addWidget(self.pause_btn)

        self.quit_btn = QPushButton("✕")
        self.quit_btn.setToolTip("紧急停止并退出 (快捷键 Esc×2)")
        self.quit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.quit_btn.setFixedSize(34, 34)
        self.quit_btn.setStyleSheet(self._icon_btn_css("rgba(127,29,29,190)", "#fecaca"))
        self.quit_btn.clicked.connect(self._on_quit)
        row.addWidget(self.quit_btn)

        self._refresh_mic_ui()
        self._refresh_tts_ui()
        self._refresh_mode_ui()
        self._refresh_imitate_ui()
        self._refresh_bg_ui()
        self._init_media_player()

        # Track previous foreground window so pressing Enter yields focus back to user's target app!
        self._fg_timer = QTimer(self)
        self._fg_timer.timeout.connect(self._track_foreground_hwnd)
        self._fg_timer.start(150)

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
    def _icon_btn_css(bg: str, fg: str) -> str:
        return (
            f"QPushButton {{ background: {bg}; color: {fg}; border: 1px solid rgba(148,163,184,70); "
            "border-radius: 10px; font-size: 13px; font-weight: bold; }"
            "QPushButton:hover { border-color: #f8fafc; }"
        )

    def _apply_card_border(self, rgb: tuple[int, int, int]) -> None:
        self.card.setStyleSheet(
            f"#dockCard {{ background: rgba(15, 23, 42, 238); "
            f"border: 1.6px solid rgba({rgb[0]}, {rgb[1]}, {rgb[2]}, 210); border-radius: 22px; }}"
        )

    def _refresh_mic_ui(self, listening_speech: bool = False) -> None:
        if self._mic_active:
            bg = "#dc2626" if listening_speech else "rgba(16, 185, 129, 210)"
            txt = "🎙️ 说话中…" if listening_speech else "🎙️ 聆听中"
        else:
            bg = "rgba(30, 41, 59, 210)"
            txt = "🎙️ 开麦"
        self.mic_btn.setText(txt)
        self.mic_btn.setStyleSheet(
            f"QPushButton {{ background: {bg}; color: #ffffff; border: 1px solid rgba(255,255,255,70); "
            "border-radius: 11px; padding: 0 11px; font-size: 13px; font-weight: bold; }"
        )

    def _refresh_tts_ui(self) -> None:
        self.tts_btn.setText("🔊" if self._tts_active else "🔇")
        bg = "rgba(2, 132, 199, 190)" if self._tts_active else "rgba(30, 41, 59, 190)"
        self.tts_btn.setStyleSheet(self._icon_btn_css(bg, "#f8fafc"))

    def _refresh_mode_ui(self) -> None:
        for m, btn in self._mode_btns.items():
            active = m == self._active_mode
            bg = "#0284c7" if active else "rgba(30, 41, 59, 175)"
            fg = "#ffffff" if active else "#94a3b8"
            btn.setStyleSheet(
                f"QPushButton {{ background: {bg}; color: {fg}; border: none; border-radius: 9px; "
                "padding: 0 9px; font-size: 12px; font-weight: bold; }"
                "QPushButton:hover { color: #ffffff; }"
            )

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
            self.input.setPlaceholderText("🤝 鼠标已归你自由点选！可随时输入新指令，或点右侧【⏭ 继续】(F8) 推进下一步…")
        else:
            self.continue_btn.hide()
            if not self._recording_demo and not self._proactive_ready:
                self.input.setPlaceholderText("输入指令回车执行，或点左侧 🎙️ 直接开口说话…")

    def _click_continue(self) -> None:
        self.set_collab_waiting(False)
        self.input.clearFocus()
        self._restore_external_focus()
        self.stop_speech()
        self._on_submit("/continue")

    def _refresh_imitate_ui(self) -> None:
        if self._recording_demo:
            txt, bg = "⚡ AI接力", "#db2777"
        elif self._proactive_ready:
            txt, bg = "⚡ 主动接力", "#9333ea"
        else:
            txt, bg = "👣 示范", "rgba(30, 41, 59, 195)"
        self.imitate_btn.setText(txt)
        self.imitate_btn.setStyleSheet(
            f"QPushButton {{ background: {bg}; color: #ffffff; border: 1px solid rgba(244,114,182,110); "
            "border-radius: 9px; padding: 0 10px; font-size: 12px; font-weight: bold; }"
            "QPushButton:hover { border-color: #ffffff; }"
        )

    def _click_imitate(self) -> None:
        if not self._recording_demo and not self._proactive_ready:
            self._recording_demo = True
            self._refresh_imitate_ui()
            self.input.setPlaceholderText("👣 正在记录轨迹：请直接去点点点示范，完成后点右侧【⚡ AI接力】…")
            self._restore_external_focus()
            self._on_submit("/record")
        else:
            hint = self.input.text().strip()
            self.input.clear()
            self.input.clearFocus()
            self._recording_demo = False
            self._proactive_ready = False
            self._refresh_imitate_ui()
            self.input.setPlaceholderText("输入指令回车执行，或点左侧 🎙️ 直接开口说话…")
            self._restore_external_focus()
            self.stop_speech()
            self._on_submit(f"/imitate {hint}".strip())

    def notify_proactive_pattern(self, summary: str) -> None:
        if not self._recording_demo:
            self._proactive_ready = True
            self._refresh_imitate_ui()
            self.input.setPlaceholderText(f"💡 {summary} — 点右侧【⚡ 主动接力】自动完成剩余工作！")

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
            self.input.setPlaceholderText("输入指令回车执行，或点左侧 🎙️ 直接开口说话…")
            self._on_submit(f"/imitate {text}")
            return
        self._proactive_ready = False
        self._refresh_imitate_ui()
        self._on_submit(text)

    def update_agent_state(self, state: AgentState) -> None:
        self._apply_card_border(STATE_COLORS.get(state, (56, 189, 248)))
        if state == AgentState.PAUSED:
            self.pause_btn.setText("▶")
            self.pause_btn.setStyleSheet(self._icon_btn_css("#d97706", "#ffffff"))
        else:
            self.pause_btn.setText("⏸")
            self.pause_btn.setStyleSheet(self._icon_btn_css("#334155", "#f8fafc"))

    def _refresh_bg_ui(self) -> None:
        if self._bg_mode:
            self.bg_mode_btn.setText("👻 后台")
            self.bg_mode_btn.setToolTip(
                "当前：零干扰后台模式（默认开启）— AI 使用独立后台沙盒与虚拟光标，完全不抢你的物理鼠标！点击可切换至前台桌面直控"
            )
            self.bg_mode_btn.setStyleSheet(
                "QPushButton { background: rgba(109, 40, 217, 220); color: #ffffff; border: 1px solid #c4b5fd; "
                "border-radius: 9px; padding: 0 10px; font-size: 12px; font-weight: bold; }"
                "QPushButton:hover { border-color: #ffffff; }"
            )
            self.popup_btn.show()
            if self._bg_busy:
                self.popup_btn.setText("🪟 后台●")
                self.popup_btn.setStyleSheet(
                    "QPushButton { background: rgba(5, 150, 105, 225); color: #ffffff; border: 1px solid #6ee7b7; "
                    "border-radius: 9px; padding: 0 10px; font-size: 12px; font-weight: bold; }"
                    "QPushButton:hover { border-color: #ffffff; }"
                )
            else:
                self.popup_btn.setText("🪟 看看")
                self.popup_btn.setStyleSheet(
                    "QPushButton { background: rgba(30, 41, 59, 195); color: #e9d5ff; border: 1px solid rgba(196,181,253,120); "
                    "border-radius: 9px; padding: 0 10px; font-size: 12px; font-weight: bold; }"
                    "QPushButton:hover { border-color: #ffffff; color: #ffffff; }"
                )
        else:
            self.bg_mode_btn.setText("🖥️ 前台")
            self.bg_mode_btn.setToolTip(
                "当前：前台桌面直控模式 — 直接操作当前桌面窗口（动鼠标自动归还 2s 权限）。点击可切回零干扰后台模式"
            )
            self.bg_mode_btn.setStyleSheet(
                "QPushButton { background: rgba(15, 118, 110, 215); color: #ffffff; border: 1px solid #5eead4; "
                "border-radius: 9px; padding: 0 10px; font-size: 12px; font-weight: bold; }"
                "QPushButton:hover { border-color: #ffffff; }"
            )
            self.popup_btn.setText("🪟 后台窗")
            self.popup_btn.setStyleSheet(
                "QPushButton { background: rgba(30, 41, 59, 165); color: #94a3b8; border: 1px solid rgba(148,163,184,70); "
                "border-radius: 9px; padding: 0 9px; font-size: 12px; font-weight: bold; }"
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
            self.mesh_btn.setText(f"📱 协同({max(1, connected_count)})")
            self.mesh_btn.setStyleSheet(
                "QPushButton { background: rgba(5, 150, 105, 215); color: #ffffff; border: 1px solid #6ee7b7; "
                "border-radius: 9px; padding: 0 10px; font-size: 12px; font-weight: bold; }"
            )
        else:
            self.mesh_btn.setText("📱 多端")
            self.mesh_btn.setStyleSheet(
                "QPushButton { background: rgba(30, 41, 59, 195); color: #7dd3fc; border: 1px solid rgba(56,189,248,110); "
                "border-radius: 9px; padding: 0 10px; font-size: 12px; font-weight: bold; }"
            )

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
            self.move(event.globalPosition().toPoint() - self._drag_offset)

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[override]
        self._drag_offset = None


class _BackgroundWorkspaceCanvas(QWidget):
    """Live interactive 1280x800 background workspace renderer with Virtual AI Cursor + Human Co-Control."""

    def __init__(self, on_human_action: Callable[[str, dict], None]) -> None:
        super().__init__(None)
        self._on_human_action = on_human_action
        self._qimg: Optional[QImage] = None
        self._draw_rect = QRectF(0, 0, 100, 100)
        self._ai_cursor: tuple[float, float] = (500.0, 500.0)
        self._ai_label: str = "Dive AI"
        self._ripples: list[_Ripple] = []
        self._pointers: list[_Pointer] = []
        self._boxes: list[_HighlightBox] = []
        self._down_norm: Optional[tuple[float, float]] = None
        self._down_ts: float = 0.0
        self.setMinimumSize(520, 340)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_qimage(self, qimg: QImage) -> None:
        self._qimg = qimg
        self.update()

    def update_ai_cursor(self, nx: float, ny: float, label: str, ripple: bool = True) -> None:
        now = time.monotonic()
        self._ai_cursor = (nx, ny)
        self._ai_label = label or "Dive AI"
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
        p.setPen(QPen(QColor(139, 92, 246, 120), 1.2))
        p.setBrush(QColor(2, 6, 23, 245))
        p.drawRoundedRect(QRectF(1, 1, w - 2, h - 2), 12.0, 12.0)

        if self._qimg is None or self._qimg.isNull():
            p.setPen(QColor(167, 139, 250))
            p.setFont(QFont("Segoe UI", 11))
            p.drawText(QRectF(16, 16, w - 32, h - 32), Qt.AlignmentFlag.AlignCenter, "👻 正在加载后台独立工作台画面…")
            p.end()
            return

        iw, ih = float(self._qimg.width()), float(self._qimg.height())
        pad = 6.0
        scale = min((w - pad * 2) / max(1.0, iw), (h - pad * 2) / max(1.0, ih))
        dw, dh = iw * scale, ih * scale
        dx, dy = (w - dw) / 2.0, (h - dh) / 2.0
        self._draw_rect = QRectF(dx, dy, dw, dh)
        p.drawImage(self._draw_rect, self._qimg)

        # Highlight boxes
        self._boxes = [b for b in self._boxes if (now - b.born) < b.ttl]
        for b in self._boxes:
            bx1, by1 = self._norm_to_canvas(b.x, b.y)
            bx2, by2 = self._norm_to_canvas(b.x + b.w, b.y + b.h)
            p.setPen(QPen(QColor(16, 185, 129, 235), 2.4))
            p.setBrush(QColor(16, 185, 129, 32))
            p.drawRoundedRect(QRectF(bx1, by1, max(12.0, bx2 - bx1), max(12.0, by2 - by1)), 8.0, 8.0)

        # Click ripples
        self._ripples = [r for r in self._ripples if (now - r.born) < r.ttl]
        for rip in self._ripples:
            prog = min(1.0, (now - rip.born) / rip.ttl)
            rx, ry = self._norm_to_canvas(rip.x, rip.y)
            rad = 8.0 + 30.0 * prog
            alpha = int(235 * (1.0 - prog))
            p.setPen(QPen(QColor(56, 189, 248, alpha), 2.2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(rx, ry), rad, rad)

        # Virtual AI Cursor (glowing violet-cyan arrow + Dive badge)
        cx, cy = self._norm_to_canvas(self._ai_cursor[0], self._ai_cursor[1])
        arrow = QPolygonF([
            QPointF(cx, cy),
            QPointF(cx + 4.0, cy + 18.0),
            QPointF(cx + 9.0, cy + 13.0),
            QPointF(cx + 16.0, cy + 14.0),
        ])
        p.setPen(QPen(QColor(255, 255, 255, 245), 1.6))
        p.setBrush(QColor(139, 92, 246, 235))
        p.drawPolygon(arrow)

        tag = (self._ai_label or "Dive AI")[:26]
        p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        tw = p.fontMetrics().horizontalAdvance(tag) + 14
        tag_rect = QRectF(min(w - tw - 8, cx + 14), min(h - 24, cy + 12), tw, 20)
        p.setPen(QPen(QColor(196, 181, 253, 200), 1.0))
        p.setBrush(QColor(15, 23, 42, 225))
        p.drawRoundedRect(tag_rect, 6.0, 6.0)
        p.setPen(QColor(233, 213, 255))
        p.drawText(tag_rect, Qt.AlignmentFlag.AlignCenter, tag)
        p.end()

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton):
            self._down_norm = self._pos_to_norm(event.position())
            self._down_ts = time.monotonic()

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
            self._on_human_action("click", {"x": x2, "y": y2, "button": btn, "clicks": 1, "target": "Pop-Up手动点击"})

    def mouseDoubleClickEvent(self, event) -> None:  # type: ignore[override]
        xy = self._pos_to_norm(event.position())
        if xy is not None:
            self._down_norm = None
            self._on_human_action("click", {"x": xy[0], "y": xy[1], "button": "left", "clicks": 2, "target": "Pop-Up双击"})

    def wheelEvent(self, event) -> None:  # type: ignore[override]
        xy = self._pos_to_norm(event.position()) or (500.0, 500.0)
        dy = 4 if event.angleDelta().y() > 0 else -4
        self._on_human_action("scroll", {"x": xy[0], "y": xy[1], "dy": dy})


class SkydiveBackgroundPopup(QWidget):
    """Pop-Up Live Picture-in-Picture window for watching & co-controlling Dive's zero-interference Background Workspace."""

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

        pw = min(840, max(640, int(monitor_geo.width() * 0.46)))
        ph = min(575, max(440, int(monitor_geo.height() * 0.52)))
        self.resize(pw, ph)
        self.move(
            monitor_geo.x() + monitor_geo.width() - pw - 24,
            max(monitor_geo.y() + 44, monitor_geo.y() + monitor_geo.height() - ph - 120),
        )

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.card = QFrame(self)
        self.card.setObjectName("bgPopupCard")
        self.card.setStyleSheet(
            "#bgPopupCard { background: rgba(11, 15, 29, 246); border: 1.8px solid rgba(167, 139, 250, 215); border-radius: 18px; }"
            "QLabel { color: #e2e8f0; font-family: 'Segoe UI', 'Microsoft YaHei UI'; }"
        )
        outer.addWidget(self.card)

        root = QVBoxLayout(self.card)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(7)

        # Header Row
        hdr = QHBoxLayout()
        hdr.setSpacing(6)
        self.title_lbl = QLabel("👻 Dive 后台实时工作台 · 独立虚拟光标（不抢前台鼠标）")
        self.title_lbl.setStyleSheet("font-size: 13px; font-weight: bold; color: #ddd6fe;")
        hdr.addWidget(self.title_lbl, stretch=1)

        self.auto_btn = QPushButton()
        self.auto_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.auto_btn.setFixedHeight(26)
        self.auto_btn.clicked.connect(self._toggle_auto_popup)
        hdr.addWidget(self.auto_btn)

        for label, tip, fn in [
            ("⬅", "后台页面后退", lambda: threading.Thread(target=self.bg_workspace.navigate_back, daemon=True).start()),
            ("🔄", "刷新后台页面", lambda: threading.Thread(target=self.bg_workspace.reload_page, daemon=True).start()),
            ("↗ 前台打开", "将当前后台网页移到你的前台真实浏览器中打开", self._pop_to_foreground),
        ]:
            b = QPushButton(label)
            b.setToolTip(tip)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFixedHeight(26)
            b.setStyleSheet(
                "QPushButton { background: #1e293b; color: #cbd5e1; border: 1px solid #475569; "
                "border-radius: 7px; padding: 0 9px; font-size: 11px; font-weight: bold; }"
                "QPushButton:hover { color: #ffffff; border-color: #a78bfa; }"
            )
            b.clicked.connect(fn)
            hdr.addWidget(b)

        hide_btn = QPushButton("➖ 收回后台 (F10)")
        hide_btn.setToolTip("隐藏此预览小窗，Dive 会继续在后台静默执行")
        hide_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        hide_btn.setFixedHeight(26)
        hide_btn.setStyleSheet(
            "QPushButton { background: rgba(109, 40, 217, 210); color: #ffffff; border: 1px solid #c4b5fd; "
            "border-radius: 7px; padding: 0 10px; font-size: 11px; font-weight: bold; }"
            "QPushButton:hover { border-color: #ffffff; }"
        )
        hide_btn.clicked.connect(self.hide)
        hdr.addWidget(hide_btn)
        root.addLayout(hdr)

        # Status Banner
        self.banner_lbl = QLabel("💡 你可以在前台自由用鼠标干别的事；也可直接在此小窗内点击、滚轮滑动协同操作！")
        self.banner_lbl.setStyleSheet(
            "font-size: 11px; color: #a5f3fc; background: rgba(8, 47, 73, 150); border-radius: 7px; padding: 4px 9px;"
        )
        root.addWidget(self.banner_lbl)

        # Live Canvas
        self.canvas = _BackgroundWorkspaceCanvas(on_human_action=self._handle_canvas_human_action)
        root.addWidget(self.canvas, stretch=1)

        # Quick URL / Text Bar
        btm = QHBoxLayout()
        btm.setSpacing(6)
        self.quick_inp = QLineEdit()
        self.quick_inp.setPlaceholderText("输入网址跳转，或输入文字直接发到后台当前焦点输入框…")
        self.quick_inp.setFixedHeight(28)
        self.quick_inp.setStyleSheet(
            "QLineEdit { background: #020617; color: #f8fafc; border: 1px solid #334155; border-radius: 7px; padding: 0 10px; font-size: 12px; }"
        )
        self.quick_inp.returnPressed.connect(self._send_quick_text)
        btm.addWidget(self.quick_inp, stretch=1)

        go_url_btn = QPushButton("🌐 跳网址")
        go_url_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        go_url_btn.setFixedHeight(28)
        go_url_btn.setStyleSheet(
            "QPushButton { background: #0369a1; color: #ffffff; border-radius: 7px; padding: 0 10px; font-size: 11px; font-weight: bold; }"
        )
        go_url_btn.clicked.connect(self._go_quick_url)
        btm.addWidget(go_url_btn)

        send_txt_btn = QPushButton("⌨️ 发文字")
        send_txt_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        send_txt_btn.setFixedHeight(28)
        send_txt_btn.setStyleSheet(
            "QPushButton { background: #4f46e5; color: #ffffff; border-radius: 7px; padding: 0 10px; font-size: 11px; font-weight: bold; }"
        )
        send_txt_btn.clicked.connect(self._send_quick_text)
        btm.addWidget(send_txt_btn)
        root.addLayout(btm)

        self._refresh_auto_btn()
        self._poll_timer = QTimer(self)
        self._poll_timer.timeout.connect(self._tick_preview)
        self._poll_timer.start(95)

    def _refresh_auto_btn(self) -> None:
        if self._auto_popup:
            self.auto_btn.setText("🔔 完成自动弹出: 开")
            self.auto_btn.setStyleSheet(
                "QPushButton { background: rgba(5, 150, 105, 195); color: #ffffff; border: 1px solid #6ee7b7; "
                "border-radius: 7px; padding: 0 8px; font-size: 11px; font-weight: bold; }"
            )
        else:
            self.auto_btn.setText("🔕 完成自动弹出: 关")
            self.auto_btn.setStyleSheet(
                "QPushButton { background: #1e293b; color: #94a3b8; border: 1px solid #475569; "
                "border-radius: 7px; padding: 0 8px; font-size: 11px; font-weight: bold; }"
            )

    def _toggle_auto_popup(self) -> None:
        self._auto_popup = not self._auto_popup
        self._refresh_auto_btn()

    def toggle_popup(self) -> None:
        if self.isVisible():
            self.hide()
        else:
            self.pop_up_gentle("手动查看后台实时工作台", force=True)

    def pop_up_gentle(self, reason: str = "", force: bool = False) -> None:
        """Show the PiP window without stealing OS keyboard focus or moving the user's physical mouse."""
        if not force and not self._auto_popup:
            return
        if reason:
            self.banner_lbl.setText(f"✨ {reason[:78]}")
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
        self.banner_lbl.setText(f"✅ {clean[:82]}")
        if self._auto_popup:
            self.pop_up_gentle(f"后台任务完成：{clean[:68]}", force=True)

    def push_bg_event(self, kind: str, payload: dict) -> None:
        if kind == "bg_cursor":
            self.canvas.update_ai_cursor(
                float(payload.get("x", 500)),
                float(payload.get("y", 500)),
                str(payload.get("label", "Dive AI")),
                ripple=bool(payload.get("ripple", True)),
            )
            t = str(payload.get("title", "")).strip()
            u = str(payload.get("url", "")).strip()
            if t or u:
                self.title_lbl.setText(f"👻 {t[:26] or '后台工作台'}  ·  {u[:44]}")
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
            self.title_lbl.setText(f"👻 {t[:26] or '后台工作台'}  ·  {u[:44]}")
            if act:
                self.banner_lbl.setText(f"⚡ {act[:82]}")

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
        self.banner_lbl.setText(f"🤝 你正在小窗内操作 ({tool_name}) · Dive 已自动让出后台虚拟光标 2 秒")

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
        if ok:
            self.banner_lbl.setText(f"↗ 已在前台浏览器打开: {info[:64]}")
        else:
            self.banner_lbl.setText(f"⚠️ 打开失败: {info[:64]}")

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        if sys.platform == "win32" and self._exclude_from_capture:
            try:
                ctypes.windll.user32.SetWindowDisplayAffinity(int(self.winId()), 0x00000011)
            except Exception:
                pass

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() < 42:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event) -> None:  # type: ignore[override]
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[override]
        self._drag_offset = None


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
        self._coach_title = ""
        self._coach_text = ""
        self._coach_rgb = (16, 185, 129)
        self._coach_until = 0.0
        self._ripples: list[_Ripple] = []
        self._pointers: list[_Pointer] = []
        self._boxes: list[_HighlightBox] = []
        self._t0 = time.monotonic()
        self._bg_mode_active = True
        self.command_bar: Optional[SkydiveCommandBar] = None
        self.mesh_panel: Optional[SkydiveMeshPanel] = None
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

    def attach_bg_popup(self, popup: "SkydiveBackgroundPopup") -> None:
        self.bg_popup = popup

    def close(self) -> bool:  # type: ignore[override]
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
            self._toast_until = now + float(p.get("duration", 3.2))
        elif ev.kind == "coach":
            self._coach_title = str(p.get("title", "🎓 实时教学指引"))
            self._coach_text = str(p.get("text", ""))
            self._coach_rgb = (219, 39, 119) if p.get("accent") == "magenta" else (16, 185, 129)
            self._coach_until = now + float(p.get("duration", 16.0))
        elif ev.kind == "proactive_offer":
            summary = str(p.get("summary", "发现重复操作规律"))
            self._coach_title = "💡 AI 主动交互建议 (轨迹模仿)"
            self._coach_text = f"{summary}\n点击底部悬浮栏【⚡ 主动接力】即可自动帮你完成剩余重复操作！"
            self._coach_rgb = (168, 85, 247)
            self._coach_until = now + 14.0
            if self.command_bar is not None:
                self.command_bar.notify_proactive_pattern(summary)
        elif ev.kind == "collab_handoff":
            msg = str(p.get("text", "本步已完成。")).strip()
            self._coach_title = str(p.get("title", "🤝 协作交棒 · 鼠标完全归你"))
            self._coach_text = f"{msg}\n👉 你可以自由移动鼠标点选，在下方输入新指令，或点【⏭ 继续 / F8】下一步。"
            self._coach_rgb = (14, 165, 233)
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

    def paintEvent(self, event) -> None:  # type: ignore[override]
        now = time.monotonic()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        r, g, b = STATE_COLORS.get(self._state, (56, 189, 248))

        pulse = 0.55 + 0.45 * math.sin((now - self._t0) * 3.0)
        # Keep foreground screen completely distraction-free while Dive works silently in Background Mode!
        draw_border = self._state != AgentState.IDLE and (
            not self._bg_mode_active or self._state in (AgentState.GUIDING, AgentState.PAUSED, AgentState.STOPPED)
        )
        if draw_border:
            for i, thickness in enumerate((10.0, 5.0, 2.0)):
                alpha = int((24 + i * 38) * pulse)
                painter.setPen(QPen(QColor(r, g, b, min(220, alpha)), thickness))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                half = thickness / 2.0
                painter.drawRoundedRect(QRectF(half, half, w - thickness, h - thickness), 12.0, 12.0)

        self._draw_status_pill(painter, w, now, (r, g, b))
        if now < self._coach_until and self._coach_text:
            self._draw_coach_card(painter, w)
        for box in self._boxes:
            self._draw_highlight_box(painter, box, now)
        for ptr in self._pointers:
            self._draw_pointer(painter, ptr, now)
        for rip in self._ripples:
            self._draw_ripple(painter, rip, now, (r, g, b))
        painter.end()

    def _draw_status_pill(self, painter: QPainter, w: float, now: float, rgb: tuple[int, int, int]) -> None:
        toast = f"  ·  {self._toast_text}" if now < self._toast_until and self._toast_text else ""
        detail = f" ({self._status_detail})" if self._status_detail and self._status_detail != self._state.value else ""
        bg_tag = "👻 后台不抢鼠 | F10 看看 | " if self._bg_mode_active else "🖥️ 前台直控 | "
        label = f"Nano-Skydive · {self._state.value}{detail}{toast}   [{bg_tag}Esc×2 Stop | F9 Pause]"

        painter.setFont(QFont("Segoe UI", 10, QFont.Weight.DemiBold))
        fm = painter.fontMetrics()
        tw = fm.horizontalAdvance(label) + 42
        pill_rect = QRectF((w - tw) / 2.0, 14.0, tw, 32.0)

        painter.setPen(QPen(QColor(rgb[0], rgb[1], rgb[2], 170), 1.5))
        painter.setBrush(QColor(15, 23, 42, 210))
        painter.drawRoundedRect(pill_rect, 16.0, 16.0)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(rgb[0], rgb[1], rgb[2], 245))
        painter.drawEllipse(QPointF(pill_rect.left() + 16.0, pill_rect.center().y()), 5.0, 5.0)

        painter.setPen(QColor(241, 245, 249, 240))
        text_rect = QRectF(pill_rect.left() + 28.0, pill_rect.top(), pill_rect.width() - 36.0, pill_rect.height())
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)

    def _draw_coach_card(self, painter: QPainter, w: float) -> None:
        cw, ch = min(410.0, w - 40.0), 96.0
        card_rect = QRectF(w - cw - 20.0, 56.0, cw, ch)
        cr, cg, cb = self._coach_rgb
        painter.setPen(QPen(QColor(cr, cg, cb, 225), 1.8))
        painter.setBrush(QColor(15, 23, 42, 232))
        painter.drawRoundedRect(card_rect, 14.0, 14.0)

        painter.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        painter.setPen(QColor(cr, cg, cb, 255))
        painter.drawText(
            QRectF(card_rect.left() + 14.0, card_rect.top() + 8.0, cw - 28.0, 22.0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            self._coach_title,
        )

        painter.setFont(QFont("Segoe UI", 10, QFont.Weight.Medium))
        painter.setPen(QColor(241, 245, 249, 245))
        painter.drawText(
            QRectF(card_rect.left() + 14.0, card_rect.top() + 32.0, cw - 28.0, ch - 40.0),
            int(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap),
            self._coach_text,
        )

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

        painter.setBrush(QColor(16, 185, 129, 45))
        painter.setPen(QPen(color, 2.4))
        painter.drawEllipse(QPointF(ptr.x, ptr.y), pulse_r, pulse_r)
        painter.setBrush(color)
        painter.drawEllipse(QPointF(ptr.x, ptr.y), 3.5, 3.5)

        dx = -1.0 if ptr.x > self.width() * 0.75 else 1.0
        tip = QPointF(ptr.x + dx * (16.0 + bounce), ptr.y - (16.0 + bounce))
        tail = QPointF(tip.x() + dx * 38.0, tip.y() - 38.0)
        painter.setPen(QPen(color, 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(tail, tip)

        head = QPolygonF([tip, QPointF(tip.x() + dx * 13.0, tip.y() - 3.0), QPointF(tip.x() + dx * 3.0, tip.y() - 13.0)])
        painter.setBrush(color)
        painter.drawPolygon(head)

        if ptr.label:
            cx = tail.x() + (8.0 if dx > 0 else -180.0)
            self._draw_caption(painter, max(12.0, cx), max(54.0, tail.y() - 16.0), ptr.label, QColor(16, 185, 129))

    def _draw_caption(self, painter: QPainter, x: float, y: float, text: str, accent: QColor) -> None:
        painter.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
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


class _QRWidget(QWidget):
    """Pure-QPainter crisp vector QR widget (ISO 4-module quiet zone) supporting live payload switching."""

    def __init__(self, payload: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFixedSize(140, 140)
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
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        p.fillRect(self.rect(), QColor(255, 255, 255))
        if not self._matrix:
            p.end()
            return
        n = len(self._matrix)
        quiet = 4
        cell = self.width() / float(n + quiet * 2)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(15, 23, 42))
        for r, row in enumerate(self._matrix):
            for c, dark in enumerate(row):
                if dark:
                    p.drawRect(QRectF((c + quiet) * cell, (r + quiet) * cell, cell + 0.3, cell + 0.3))
        p.end()


class _PhoneMirrorCanvas(QWidget):
    """Live Android Phone mirror canvas allowing direct PC mouse click, drag/swipe, right-hold, and wheel scroll."""

    def __init__(self, on_remote_input: Callable[[dict], None], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._on_remote = on_remote_input
        self._qimg: Optional[QImage] = None
        self._view_rect = QRectF(0, 0, 1, 1)
        self._press_pos: Optional[QPointF] = None
        self._press_norm: Optional[tuple[float, float]] = None
        self.setMinimumHeight(250)
        self.setCursor(Qt.CursorShape.CrossCursor)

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
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.fillRect(self.rect(), QColor(2, 6, 23))
        if self._qimg is None:
            p.setPen(QColor(148, 163, 184))
            p.setFont(QFont("Segoe UI", 9))
            p.drawText(
                self.rect().adjusted(16, 16, -16, -16),
                int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap),
                "等待安卓画面流 (插上 USB 手机或上方输入无线调试 IP:端口连接)\n\n手机浏览器扫码上方二维码，即可随时在手机语音/触控指挥 PC！",
            )
            p.end()
            return
        iw, ih = float(self._qimg.width()), float(self._qimg.height())
        cw, ch = float(self.width()), float(self.height())
        scale = min(cw / max(1.0, iw), ch / max(1.0, ih))
        dw, dh = iw * scale, ih * scale
        self._view_rect = QRectF((cw - dw) / 2.0, (ch - dh) / 2.0, dw, dh)
        p.drawImage(self._view_rect, self._qimg)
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
    """Floating PC Multi-Device Synergy Drawer: Dual-QR Wireless Pairing + Android Mirror + Shared Vault."""

    def __init__(self, hub, monitor_geo, exclude_from_capture: bool = True) -> None:
        super().__init__(None)
        self.hub = hub
        self._exclude_from_capture = exclude_from_capture
        self._ui_q: queue.Queue[tuple[str, object]] = queue.Queue()
        self._drag_offset: Optional[QPoint] = None
        self._qr_mode = "web"  # "web" | "adb"

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedSize(412, 668)
        self.move(monitor_geo.x() + monitor_geo.width() - 432, max(28, monitor_geo.y() + monitor_geo.height() - 778))

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card = QFrame(self)
        card.setStyleSheet(
            "QFrame { background: rgba(15, 23, 42, 246); border: 1.5px solid rgba(56, 189, 248, 205); border-radius: 18px; }"
        )
        outer.addWidget(card)

        lay = QVBoxLayout(card)
        lay.setContentsMargins(13, 10, 13, 11)
        lay.setSpacing(6)

        # Header
        hdr = QHBoxLayout()
        title = QLabel("📱 SDP/1.0 多端协同舱 (Android ↔ PC)")
        title.setStyleSheet("color: #38bdf8; font-size: 13px; font-weight: bold; border: none; background: transparent;")
        hdr.addWidget(title)
        close_b = QPushButton("✕")
        close_b.setFixedSize(26, 26)
        close_b.setCursor(Qt.CursorShape.PointingHandCursor)
        close_b.setStyleSheet("QPushButton { background: #1e293b; color: #cbd5e1; border-radius: 7px; border: none; font-weight: bold; }")
        close_b.clicked.connect(self.hide)
        hdr.addWidget(close_b)
        lay.addLayout(hdr)

        # Dual-QR Switcher Tabs (Web Cockpit QR vs Android 11+ Wireless Debugging QR)
        qr_tabs = QHBoxLayout()
        qr_tabs.setSpacing(6)
        self.qr_web_btn = QPushButton("🌐 浏览器扫码控电脑")
        self.qr_adb_btn = QPushButton("🤖 无线调试扫码配对")
        for b in (self.qr_web_btn, self.qr_adb_btn):
            b.setFixedHeight(26)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
        self.qr_web_btn.clicked.connect(lambda: self._switch_qr_mode("web"))
        self.qr_adb_btn.clicked.connect(lambda: self._switch_qr_mode("adb"))
        qr_tabs.addWidget(self.qr_web_btn)
        qr_tabs.addWidget(self.qr_adb_btn)
        lay.addLayout(qr_tabs)

        # QR + Guidance Column
        qr_row = QHBoxLayout()
        qr_row.setSpacing(10)
        self.qr_widget = _QRWidget(self.hub.pairing_url, self)
        qr_row.addWidget(self.qr_widget)

        info_col = QVBoxLayout()
        info_col.setSpacing(4)
        self.qr_desc_lbl = QLabel()
        self.qr_desc_lbl.setWordWrap(True)
        self.qr_desc_lbl.setStyleSheet("color: #cbd5e1; font-size: 11px; border: none; background: transparent;")
        info_col.addWidget(self.qr_desc_lbl)

        self.url_lbl = QLabel(self.hub.pairing_url)
        self.url_lbl.setWordWrap(True)
        self.url_lbl.setStyleSheet("color: #7dd3fc; font-size: 11px; font-weight: bold; border: none; background: transparent;")
        info_col.addWidget(self.url_lbl)

        self.copy_btn = QPushButton("📋 复制手机浏览器链接")
        self.copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy_btn.setFixedHeight(26)
        self.copy_btn.setStyleSheet("QPushButton { background: #0284c7; color: #fff; border-radius: 7px; font-size: 11px; font-weight: bold; border: none; }")
        self.copy_btn.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.hub.pairing_url))
        info_col.addWidget(self.copy_btn)
        qr_row.addLayout(info_col, stretch=1)
        lay.addLayout(qr_row)

        inp_css = (
            "QLineEdit { background: #020617; color: #f8fafc; border: 1px solid #334155; "
            "border-radius: 7px; padding: 0 7px; font-size: 11px; }"
            "QLineEdit:focus { border: 1px solid #38bdf8; }"
        )

        # Row 1: Android 11+ First-Time 6-Digit Pairing (`adb pair`)
        pair_row = QHBoxLayout()
        pair_row.setSpacing(5)
        self.pair_host_inp = QLineEdit()
        self.pair_host_inp.setPlaceholderText("①首次配对 IP:配对端口 (弹窗内)")
        self.pair_host_inp.setFixedHeight(27)
        self.pair_host_inp.setStyleSheet(inp_css)
        self.pair_code_inp = QLineEdit()
        self.pair_code_inp.setPlaceholderText("6位配对码")
        self.pair_code_inp.setFixedWidth(74)
        self.pair_code_inp.setFixedHeight(27)
        self.pair_code_inp.setStyleSheet(inp_css)
        self.pair_code_inp.returnPressed.connect(self._pair_adb)
        pair_btn = QPushButton("🔗 配对")
        pair_btn.setFixedHeight(27)
        pair_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        pair_btn.setStyleSheet("QPushButton { background: #0284c7; color: #fff; border-radius: 7px; padding: 0 9px; font-size: 11px; font-weight: bold; border: none; }")
        pair_btn.clicked.connect(self._pair_adb)
        pair_row.addWidget(self.pair_host_inp, stretch=1)
        pair_row.addWidget(self.pair_code_inp)
        pair_row.addWidget(pair_btn)
        lay.addLayout(pair_row)

        # Row 2: Wireless ADB Connect (`adb connect`)
        adb_row = QHBoxLayout()
        adb_row.setSpacing(5)
        self.adb_inp = QLineEdit()
        self.adb_inp.setPlaceholderText("②无线连接 IP:端口 (无线调试主界面)")
        self.adb_inp.setFixedHeight(27)
        self.adb_inp.setStyleSheet(inp_css)
        self.adb_inp.returnPressed.connect(self._connect_adb)
        adb_btn = QPushButton("⚡ 连接安卓")
        adb_btn.setFixedHeight(27)
        adb_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        adb_btn.setStyleSheet("QPushButton { background: #059669; color: #fff; border-radius: 7px; padding: 0 10px; font-size: 11px; font-weight: bold; border: none; }")
        adb_btn.clicked.connect(self._connect_adb)
        adb_row.addWidget(self.adb_inp, stretch=1)
        adb_row.addWidget(adb_btn)
        lay.addLayout(adb_row)

        # Row 3: USB->Wi-Fi 1-Click, Network Doctor, Firewall Allow
        tools_row = QHBoxLayout()
        tools_row.setSpacing(5)
        tool_css = "QPushButton { background: #1e293b; color: #cbd5e1; border-radius: 7px; font-size: 11px; font-weight: bold; border: 1px solid #334155; }"
        for b_txt, cb in (
            ("📲 跳开发者选项", self._open_dev_opts),
            ("🔌 USB转无线", self._usb_to_wifi),
            ("🩺 网络自检", self._diagnose_net),
            ("🛡️ 防火墙", self._allow_firewall),
        ):
            tb = QPushButton(b_txt)
            tb.setFixedHeight(25)
            tb.setCursor(Qt.CursorShape.PointingHandCursor)
            tb.setStyleSheet(tool_css)
            tb.clicked.connect(cb)
            tools_row.addWidget(tb)
        lay.addLayout(tools_row)

        # Live Status / Diagnostic Banner
        self.status_lbl = QLabel("💡 手机与电脑连同一 Wi-Fi：上方可浏览器扫码控电脑，或填手机无线调试配对码+端口接入手机画面。")
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setStyleSheet("color: #38bdf8; font-size: 11px; border: none; background: rgba(2,6,23,160); border-radius: 6px; padding: 4px 7px;")
        lay.addWidget(self.status_lbl)

        # Live Android Mirror Canvas
        self.mirror = _PhoneMirrorCanvas(self._dispatch_phone_input, self)
        self.mirror.setMinimumHeight(210)
        lay.addWidget(self.mirror, stretch=1)

        # Android Nav buttons
        nav_row = QHBoxLayout()
        for label, nav_op in (("◀ 返回", "back"), ("● 桌面", "home"), ("■ 最近任务", "recents")):
            nb = QPushButton(label)
            nb.setFixedHeight(26)
            nb.setCursor(Qt.CursorShape.PointingHandCursor)
            nb.setStyleSheet(tool_css)
            nb.clicked.connect(lambda _, op=nav_op: self._dispatch_phone_input({"target": "phone", "op": "mobile_nav", "button": op}))
            nav_row.addWidget(nb)
        lay.addLayout(nav_row)

        # Shared Vault Quick Push
        v_row = QHBoxLayout()
        self.vault_inp = QLineEdit()
        self.vault_inp.setPlaceholderText("同步文字/链接到手机共享舱…")
        self.vault_inp.setFixedHeight(27)
        self.vault_inp.setStyleSheet(inp_css)
        self.vault_inp.returnPressed.connect(self._push_vault)
        v_btn = QPushButton("⚡ 同步双端")
        v_btn.setFixedHeight(27)
        v_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        v_btn.setStyleSheet("QPushButton { background: #4f46e5; color: #fff; border-radius: 7px; padding: 0 9px; font-size: 11px; font-weight: bold; border: none; }")
        v_btn.clicked.connect(self._push_vault)
        v_row.addWidget(self.vault_inp, stretch=1)
        v_row.addWidget(v_btn)
        lay.addLayout(v_row)

        self._switch_qr_mode("web")
        self._prefill_neighbor_ip()

        self.hub.on_phone_frame_Listeners.append(lambda jpg, _w, _h: self._ui_q.put(("frame", jpg)))
        self.hub.on_hub_state_listeners.append(lambda snap: self._ui_q.put(("state", snap)))

        self._poll_timer = QTimer(self)
        self._poll_timer.timeout.connect(self._drain_ui_q)
        self._poll_timer.start(45)

    def _prefill_neighbor_ip(self) -> None:
        from .mobile_adb import list_lan_neighbor_ips

        peers = list_lan_neighbor_ips(self.hub.lan_ip)
        if peers:
            p0 = peers[0]
            if not self.pair_host_inp.text():
                self.pair_host_inp.setText(f"{p0}:")
            if not self.adb_inp.text():
                self.adb_inp.setText(f"{p0}:")
            self.status_lbl.setText(f"📡 检测到同 Wi-Fi 设备 {p0}（已自动预填 IP，补全手机【无线调试】端口号即可配对/连接）")

    def _switch_qr_mode(self, mode: str) -> None:
        self._qr_mode = mode
        active_css = "QPushButton { background: #0284c7; color: #fff; border-radius: 7px; font-size: 11px; font-weight: bold; border: 1px solid #7dd3fc; }"
        idle_css = "QPushButton { background: #1e293b; color: #94a3b8; border-radius: 7px; font-size: 11px; font-weight: bold; border: 1px solid #334155; }"
        if mode == "adb":
            self.qr_web_btn.setStyleSheet(idle_css)
            self.qr_adb_btn.setStyleSheet(active_css)
            payload = self.hub.adb_qr_payload or f"WIFI:T:ADB;S:skydive;P:123456;;"
            self.qr_widget.set_payload(payload)
            self.qr_desc_lbl.setText("打开安卓手机：\n【设置 → 开发者选项 → 无线调试 → 使用二维码配对设备】\n扫此码即可免输 IP 自动完成配对与连接！")
            self.url_lbl.setText("若路由器屏蔽局域网广播，请用下方 6 位配对码连接")
            self.copy_btn.hide()
        else:
            self.qr_web_btn.setStyleSheet(active_css)
            self.qr_adb_btn.setStyleSheet(idle_css)
            self.qr_widget.set_payload(self.hub.pairing_url)
            self.qr_desc_lbl.setText("安卓微信 / Chrome / 系统相机扫码即连：\n免装 App 开启语音下令 · 触控电脑 · 双端共享舱")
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
            det_ip = str(latest_state.get("detected_phone_ip", "")).strip()
            if det_ip:
                if not self.pair_host_inp.text():
                    self.pair_host_inp.setText(f"{det_ip}:")
                if not self.adb_inp.text():
                    self.adb_inp.setText(f"{det_ip}:")
            perm_warn = str(latest_state.get("phone_permission_warning", "")).strip()
            if perm_warn:
                self.status_lbl.setStyleSheet(
                    "color: #fde047; font-size: 11px; font-weight: bold; border: 1px solid #f59e0b; "
                    "background: rgba(120, 53, 15, 210); border-radius: 6px; padding: 5px 7px;"
                )
                self.status_lbl.setText(perm_warn)
        if latest_ip_fill:
            cur = self.adb_inp.text().strip()
            if not cur or cur.endswith(":"):
                self.adb_inp.setText(f"{latest_ip_fill}:")
                self.adb_inp.setFocus()
        if latest_msg is not None:
            is_warn = "⚠️" in latest_msg or "❌" in latest_msg
            self.status_lbl.setStyleSheet(
                (
                    "color: #fde047; font-size: 11px; font-weight: bold; border: 1px solid #f59e0b; "
                    "background: rgba(120, 53, 15, 210); border-radius: 6px; padding: 5px 7px;"
                )
                if is_warn
                else "color: #38bdf8; font-size: 11px; border: none; background: rgba(2,6,23,160); border-radius: 6px; padding: 4px 7px;"
            )
            self.status_lbl.setText(latest_msg)

    def _run_bg(self, label: str, fn: Callable[[], None]) -> None:
        self.status_lbl.setText(label)
        threading.Thread(target=fn, daemon=True).start()

    def _pair_adb(self) -> None:
        hp = self.pair_host_inp.text().strip()
        code = self.pair_code_inp.text().strip()
        if not hp or not code:
            self.status_lbl.setText("⚠️ 请同时填入手机【使用配对码配对设备】弹窗里的 IP:配对端口 和 6位配对码！")
            return
        from .mobile_adb import pair_wireless_adb

        def _work() -> None:
            res = pair_wireless_adb(hp, code, local_ip=self.hub.lan_ip, mesh_port=self.hub.port)
            if res.get("connected"):
                self.hub._try_discover_adb_once()
            elif res.get("paired") and res.get("phone_ip"):
                self._ui_q.put(("fill_ip", str(res["phone_ip"])))
            self._ui_q.put(("msg", str(res.get("message", ""))))

        self._run_bg(f"🔗 正在与 {hp} 进行无线配对…", _work)

    def _connect_adb(self) -> None:
        hp = self.adb_inp.text().strip()
        if not hp:
            self.status_lbl.setText("⚠️ 请填入手机【无线调试】主界面显示的 手机IP:连接端口！")
            return
        from .mobile_adb import connect_wireless_adb

        def _work() -> None:
            ok, msg = connect_wireless_adb(hp, local_ip=self.hub.lan_ip, mesh_port=self.hub.port)
            if ok:
                self.hub._try_discover_adb_once()
            self._ui_q.put(("msg", msg))

        self._run_bg(f"⚡ 正在无线连接安卓手机 {hp}…", _work)

    def _usb_to_wifi(self) -> None:
        from .mobile_adb import enable_usb_to_wireless_adb

        def _work() -> None:
            ok, msg = enable_usb_to_wireless_adb(local_ip=self.hub.lan_ip, mesh_port=self.hub.port)
            if ok:
                self.hub._try_discover_adb_once()
            self._ui_q.put(("msg", msg))

        self._run_bg("🔌 正在将 USB 手机一键切换为 5555 无线模式…", _work)

    def _diagnose_net(self) -> None:
        target = self.adb_inp.text().strip() or self.pair_host_inp.text().strip()
        from .mobile_adb import diagnose_wireless_environment

        def _work() -> None:
            diag = diagnose_wireless_environment(self.hub.lan_ip, self.hub.port, target_phone_ip=target)
            if diag.get("adb_devices"):
                self.hub._try_discover_adb_once()
            self._ui_q.put(("msg", str(diag.get("summary", ""))))

        self._run_bg("🩺 正在自检局域网 IP、路由器 AP 隔离、mDNS 与 ADB 状态…", _work)

    def _open_dev_opts(self) -> None:
        from .mobile_adb import open_adb_developer_options

        ep = self.hub.get_phone_endpoint()
        serial = getattr(getattr(ep, "actor", None), "serial", None) if ep else None

        def _work() -> None:
            _ok, msg = open_adb_developer_options(serial=serial)
            self._ui_q.put(("msg", msg))

        self._run_bg("📲 正在让手机直接跳转到【开发者选项】页面…", _work)

    def _allow_firewall(self) -> None:
        from .mobile_adb import ensure_windows_firewall_rule

        ok, msg = ensure_windows_firewall_rule(port=self.hub.port, interactive_uac=True)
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
        self.hub.vault.put("PC共享内容", val, source="pc")
        self.hub.record_feed("cmd", "🔗 PC共享", val[:72])

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        if sys.platform == "win32" and self._exclude_from_capture:
            try:
                ctypes.windll.user32.SetWindowDisplayAffinity(int(self.winId()), 0x00000011)
            except Exception:
                pass

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() < 42:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event) -> None:  # type: ignore[override]
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[override]
        self._drag_offset = None
