"""Core data structures, configuration, system prompt, and tool schemas."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class AgentState(str, Enum):
    IDLE = "IDLE"
    WATCHING = "WATCHING"
    ACTING = "ACTING"
    GUIDING = "GUIDING"
    PAUSED = "PAUSED"
    STOPPED = "STOPPED"


@dataclass
class Config:
    provider: str = field(default_factory=lambda: os.getenv("NANO_SKYDIVE_PROVIDER", "gemini"))
    gemini_api_key: str = field(default_factory=lambda: os.getenv("GEMINI_API_KEY", ""))
    gemini_model: str = field(
        default_factory=lambda: os.getenv(
            "NANO_SKYDIVE_GEMINI_MODEL", "gemini-2.5-flash-native-audio-preview-12-2025"
        )
    )
    openai_api_key: str = field(default_factory=lambda: os.getenv("OPENAI_API_KEY", ""))
    openai_model: str = field(
        default_factory=lambda: os.getenv("NANO_SKYDIVE_OPENAI_MODEL", "gpt-4o-realtime-preview")
    )
    grounder: str = field(default_factory=lambda: os.getenv("NANO_SKYDIVE_GROUNDER", "none"))
    grounder_base_url: str = field(
        default_factory=lambda: os.getenv("NANO_SKYDIVE_GROUNDER_BASE_URL", "https://api.openai.com/v1")
    )
    grounder_api_key: str = field(default_factory=lambda: os.getenv("NANO_SKYDIVE_GROUNDER_API_KEY", ""))
    grounder_model: str = field(default_factory=lambda: os.getenv("NANO_SKYDIVE_GROUNDER_MODEL", "gpt-4o"))
    monitor_index: int = field(default_factory=lambda: int(os.getenv("NANO_SKYDIVE_MONITOR", "1")))
    fps: float = field(default_factory=lambda: float(os.getenv("NANO_SKYDIVE_FPS", "1.0")))
    max_frame_dim: int = 1280
    jpeg_quality: int = 72
    frame_diff_threshold: float = 2.5
    heartbeat_frame_sec: float = 5.0
    takeover_threshold_px: int = 45
    dry_run: bool = field(
        default_factory=lambda: os.getenv("NANO_SKYDIVE_DRY_RUN", "false").lower() in ("1", "true", "yes")
    )
    voice_enabled: bool = True
    overlay_enabled: bool = True
    confirm_sensitive: bool = True
    demo_mode: bool = False


@dataclass(frozen=True)
class MonitorRect:
    left: int
    top: int
    width: int
    height: int


@dataclass(frozen=True)
class ScreenFrame:
    jpeg_bytes: bytes
    width: int
    height: int
    monitor: MonitorRect
    timestamp: float
    diff_score: float


@dataclass(frozen=True)
class OverlayEvent:
    kind: str  # state | ripple | pointer | box | clear | toast
    payload: dict[str, Any] = field(default_factory=dict)


SYSTEM_PROMPT = """You are Nano-Skydive, a real-time voice-and-vision desktop assistant inspired by OpenAI Skydive.
You see live frames of the user's screen and execute actions or visually guide the user.

COORDINATE SYSTEM:
- All coordinates (x, y, x1, y1, x2, y2) use a normalized 0..1000 grid across the captured screen.
  (0, 0) is top-left, (500, 500) is center, (1000, 1000) is bottom-right.

BEHAVIOR RULES:
1. Be concise and conversational. Acknowledge tasks briefly while starting tool execution immediately.
2. Always include a concise visual `target` description when calling `click` or `type_text` (e.g. "Chrome address bar", "Settings gear icon in top-right") so the high-res grounder can refine precision.
3. TUTOR / GUIDANCE MODE: When the user asks "show me where", "how do I", or wants guidance without takeover, use `point_at` or `highlight_box` instead of clicking for them.
4. SAFETY: Set `sensitive=true` for any irreversible action (sending emails/messages, deleting data, submitting payments, closing unsaved work, system shutdown).
5. If an action reports `PAUSED` or `STOPPED`, respect human control and wait until resumed.
"""


TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "name": "click",
        "description": "Click at normalized screen coordinates (0..1000).",
        "parameters": {
            "type": "object",
            "properties": {
                "x": {"type": "number", "description": "Normalized X coordinate (0..1000)."},
                "y": {"type": "number", "description": "Normalized Y coordinate (0..1000)."},
                "button": {"type": "string", "enum": ["left", "right", "middle"]},
                "clicks": {"type": "integer", "description": "1 for single click, 2 for double click."},
                "target": {"type": "string", "description": "Short visual description of target UI element."},
                "sensitive": {"type": "boolean", "description": "True if action is irreversible/sensitive."},
            },
            "required": ["x", "y"],
        },
    },
    {
        "name": "type_text",
        "description": "Type text into the focused field, optionally clicking (x, y) first.",
        "parameters": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Text content to type."},
                "press_enter": {"type": "boolean", "description": "Press Enter after typing."},
                "x": {"type": "number", "description": "Optional normalized X (0..1000) to click first."},
                "y": {"type": "number", "description": "Optional normalized Y (0..1000) to click first."},
                "target": {"type": "string", "description": "Optional target description if clicking first."},
                "sensitive": {"type": "boolean", "description": "True if submitting sensitive content."},
            },
            "required": ["text"],
        },
    },
    {
        "name": "hotkey",
        "description": "Press a keyboard shortcut combination such as ['ctrl', 'l'] or ['alt', 'tab'].",
        "parameters": {
            "type": "object",
            "properties": {
                "keys": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Ordered list of keys to hold and press.",
                },
                "sensitive": {"type": "boolean", "description": "True if shortcut performs destructive action."},
            },
            "required": ["keys"],
        },
    },
    {
        "name": "scroll",
        "description": "Scroll mouse wheel at optional normalized (x, y). Negative dy scrolls down.",
        "parameters": {
            "type": "object",
            "properties": {
                "dx": {"type": "integer", "description": "Horizontal scroll ticks."},
                "dy": {"type": "integer", "description": "Vertical scroll ticks (negative = down, positive = up)."},
                "x": {"type": "number", "description": "Optional normalized X (0..1000)."},
                "y": {"type": "number", "description": "Optional normalized Y (0..1000)."},
            },
            "required": ["dy"],
        },
    },
    {
        "name": "drag",
        "description": "Click and drag from normalized (x1, y1) to (x2, y2).",
        "parameters": {
            "type": "object",
            "properties": {
                "x1": {"type": "number"},
                "y1": {"type": "number"},
                "x2": {"type": "number"},
                "y2": {"type": "number"},
                "duration_ms": {"type": "integer", "description": "Drag duration in milliseconds."},
            },
            "required": ["x1", "y1", "x2", "y2"],
        },
    },
    {
        "name": "point_at",
        "description": "Draw an on-screen animated pointer arrow and label at (x, y) to guide the user.",
        "parameters": {
            "type": "object",
            "properties": {
                "x": {"type": "number", "description": "Normalized X (0..1000)."},
                "y": {"type": "number", "description": "Normalized Y (0..1000)."},
                "label": {"type": "string", "description": "Short guidance caption displayed next to pointer."},
            },
            "required": ["x", "y", "label"],
        },
    },
    {
        "name": "highlight_box",
        "description": "Draw a glowing highlight rectangle and guidance caption over a screen region.",
        "parameters": {
            "type": "object",
            "properties": {
                "x1": {"type": "number", "description": "Left X (0..1000)."},
                "y1": {"type": "number", "description": "Top Y (0..1000)."},
                "x2": {"type": "number", "description": "Right X (0..1000)."},
                "y2": {"type": "number", "description": "Bottom Y (0..1000)."},
                "label": {"type": "string", "description": "Guidance label shown above the highlight box."},
            },
            "required": ["x1", "y1", "x2", "y2", "label"],
        },
    },
    {
        "name": "clear_annotations",
        "description": "Clear all on-screen guidance pointers and highlight boxes.",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "wait",
        "description": "Pause briefly for UI animations or page loads to settle.",
        "parameters": {
            "type": "object",
            "properties": {
                "ms": {"type": "integer", "description": "Duration to wait in milliseconds (100..5000)."}
            },
        },
    },
]
