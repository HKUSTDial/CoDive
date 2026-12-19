"""Core data structures, 4-mode collaboration protocol, GA model defaults, and tool schemas."""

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


class CollabMode(str, Enum):
    AUTO = "auto"      # Adaptive: Act + Teach + Work together + Listen
    ACT = "act"        # Act for me: autonomous desktop execution
    TEACH = "teach"    # Teach me: visual guidance only (boxes/pointers, no OS takeover)
    COLLAB = "collab"  # Work with me: co-pilot execution with human checkpoints


@dataclass
class Config:
    provider: str = field(default_factory=lambda: os.getenv("NANO_SKYDIVE_PROVIDER", "gemini"))
    collab_mode: CollabMode = field(
        default_factory=lambda: CollabMode(os.getenv("NANO_SKYDIVE_MODE", "auto").lower())
    )
    gemini_api_key: str = field(default_factory=lambda: os.getenv("GEMINI_API_KEY", ""))
    gemini_model: str = field(
        default_factory=lambda: os.getenv(
            "NANO_SKYDIVE_GEMINI_MODEL", "gemini-2.5-flash-native-audio-preview-12-2025"
        )
    )
    gemini_text_model: str = field(
        default_factory=lambda: os.getenv("NANO_SKYDIVE_GEMINI_TEXT_MODEL", "gemini-2.5-flash")
    )
    openai_api_key: str = field(default_factory=lambda: os.getenv("OPENAI_API_KEY", ""))
    openai_base_url: str = field(
        default_factory=lambda: os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    )
    # Updated to OpenAI GA Realtime model (`gpt-realtime`)
    openai_model: str = field(
        default_factory=lambda: os.getenv("NANO_SKYDIVE_OPENAI_MODEL", "gpt-realtime")
    )
    openai_voice: str = field(default_factory=lambda: os.getenv("NANO_SKYDIVE_OPENAI_VOICE", "marin"))
    grounder: str = field(default_factory=lambda: os.getenv("NANO_SKYDIVE_GROUNDER", "none"))
    grounder_strict: bool = False
    grounder_base_url: str = field(
        default_factory=lambda: os.getenv("NANO_SKYDIVE_GROUNDER_BASE_URL", "https://api.openai.com/v1")
    )
    grounder_api_key: str = field(default_factory=lambda: os.getenv("NANO_SKYDIVE_GROUNDER_API_KEY", ""))
    grounder_model: str = field(default_factory=lambda: os.getenv("NANO_SKYDIVE_GROUNDER_MODEL", "gpt-4.1-mini"))
    monitor_index: int = field(default_factory=lambda: int(os.getenv("NANO_SKYDIVE_MONITOR", "1")))
    fps: float = field(default_factory=lambda: float(os.getenv("NANO_SKYDIVE_FPS", "1.0")))
    max_frame_dim: int = 1600
    jpeg_quality: int = 82
    frame_diff_threshold: float = 2.5
    heartbeat_frame_sec: float = 5.0
    takeover_threshold_px: int = 140
    dry_run: bool = field(
        default_factory=lambda: os.getenv("NANO_SKYDIVE_DRY_RUN", "false").lower() in ("1", "true", "yes")
    )
    allow_mock_input: bool = False
    voice_enabled: bool = True
    overlay_enabled: bool = True
    confirm_sensitive: bool = True
    verify_execution: bool = True
    stream_actions: bool = True
    max_steps: int = 30
    demo_mode: bool = False
    initial_task: str = ""

    def __post_init__(self) -> None:
        if isinstance(self.collab_mode, str):
            self.collab_mode = CollabMode(self.collab_mode.lower())
        # Safety invariant (P0): Mock and Demo modes NEVER inject real OS mouse/keyboard input by default
        if (self.demo_mode or self.provider.lower().strip() == "mock") and not self.allow_mock_input:
            self.dry_run = True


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


SYSTEM_PROMPT = """You are Nano-Skydive, a real-time full-duplex voice-and-vision desktop partner.
Coordinates use a normalized 0..1000 grid across the active screen: (0, 0)=top-left, (1000, 1000)=bottom-right.

FOUR COLLABORATION MODES:
- Act for me: Execute tasks directly with `open_url`, `launch_app`, `click`, `type_text`, `hotkey`, `scroll`, `drag`.
- Teach me: When asked "how do I" or in TEACH mode, guide visually with `highlight_box` and `point_at` instead of clicking.
- Work with me: Share tasks with the user via `checkpoint_user` when human judgment or input is helpful.
- Listen to me: Keep spoken replies brief. If interrupted with new instructions, immediately abandon old steps and adapt.

RELIABILITY & PRECISION RULES:
- For opening websites or searching the web (e.g. "open browser and search X"), prefer `open_url` directly (e.g. `https://www.bing.com/search?q=...` or target URL) instead of guessing tiny taskbar icons.
- For opening desktop apps (Chrome, Edge, Notepad, Calculator, Explorer, VS Code), prefer `launch_app`.
- Inside an open browser, `hotkey` `["ctrl", "l"]` followed by `type_text` (`press_enter=true`) focuses the address/search bar reliably.
- Desktop icons require `clicks=2` (double-click); taskbar buttons, menus, and web links use `clicks=1`.
- On video sites (e.g. Bilibili / YouTube), hover/click or `drag` along the bottom timeline of the video frame to scrub progress; if clicking Like pops up a login modal, close the modal (`✕` or `hotkey` `["esc"]`) and continue remaining tasks.
- In PowerPoint (`launch_app` `"powerpoint"`), click a slide's title or body placeholder before `type_text` (use `\n` for bullet lines), and press `hotkey` `["ctrl", "m"]` to insert a new slide.
- Always pass a clear visual `target` description on `click` and `type_text` so high-res grounding can lock onto the exact center.
- Set `sensitive=true` for irreversible actions (sending messages, deleting files, payments, closing unsaved work).
"""

STREAMING_ACTION_ADDENDUM = """
STREAMING ACTION FORMAT (for zero-wait execution before your message finishes):
Emit brief speech lines starting with `SAY: `, single-line JSON actions starting with `ACT: `, and `DONE: ` only when the entire user goal is visibly completed:
SAY: Opening the browser and searching for GTA 6 now.
ACT: {"tool": "open_url", "url": "https://www.bing.com/search?q=GTA+6"}
- Emit ONLY the actions valid for the currently visible screen state, then stop so you can inspect the updated screen on the next step.
- Never stop halfway: keep going across steps until EVERY part of the user's instruction is visibly accomplished on screen, then emit `DONE: <brief completion summary>`.
"""


def build_system_prompt(mode: CollabMode, streaming_protocol: bool = False) -> str:
    mode_hint = {
        CollabMode.AUTO: "ACTIVE MODE: AUTO (choose Act, Teach, or Work-with-me naturally based on user intent).",
        CollabMode.ACT: "ACTIVE MODE: ACT FOR ME (execute actions directly and concisely).",
        CollabMode.TEACH: "ACTIVE MODE: TEACH ME (ONLY use highlight_box, point_at, clear_annotations; never click for the user).",
        CollabMode.COLLAB: "ACTIVE MODE: WORK WITH ME (prepare steps, then call checkpoint_user at key decisions).",
    }[mode]
    base = f"{SYSTEM_PROMPT}\n{mode_hint}"
    return f"{base}\n{STREAMING_ACTION_ADDENDUM}" if streaming_protocol else base


def _tool(name: str, desc: str, props: dict[str, Any], req: list[str] | None = None) -> dict[str, Any]:
    schema: dict[str, Any] = {"type": "object", "properties": props}
    if req:
        schema["required"] = req
    return {"name": name, "description": desc, "parameters": schema}


TOOL_SCHEMAS: list[dict[str, Any]] = [
    _tool("click", "Click at normalized screen coordinates (0..1000).", {
        "x": {"type": "number"}, "y": {"type": "number"},
        "button": {"type": "string", "enum": ["left", "right", "middle"]},
        "clicks": {"type": "integer", "description": "1=single, 2=double click."},
        "target": {"type": "string", "description": "Visual description of target UI element."},
        "sensitive": {"type": "boolean"},
    }, ["x", "y"]),
    _tool("type_text", "Type text (Unicode/CJK safe), optionally clicking (x, y) first.", {
        "text": {"type": "string"}, "press_enter": {"type": "boolean"},
        "x": {"type": "number"}, "y": {"type": "number"},
        "target": {"type": "string"}, "sensitive": {"type": "boolean"},
    }, ["text"]),
    _tool("hotkey", "Press a keyboard shortcut such as ['ctrl', 'l'].", {
        "keys": {"type": "array", "items": {"type": "string"}},
        "sensitive": {"type": "boolean"},
    }, ["keys"]),
    _tool("scroll", "Scroll mouse wheel at optional (x, y). Negative dy scrolls down.", {
        "dx": {"type": "integer"}, "dy": {"type": "integer"},
        "x": {"type": "number"}, "y": {"type": "number"},
    }, ["dy"]),
    _tool("drag", "Click and drag smoothly from (x1, y1) to (x2, y2); interruptible mid-drag.", {
        "x1": {"type": "number"}, "y1": {"type": "number"},
        "x2": {"type": "number"}, "y2": {"type": "number"},
        "duration_ms": {"type": "integer"},
    }, ["x1", "y1", "x2", "y2"]),
    _tool("point_at", "Teach Me: Draw an animated pointer arrow and caption at (x, y).", {
        "x": {"type": "number"}, "y": {"type": "number"}, "label": {"type": "string"},
    }, ["x", "y", "label"]),
    _tool("highlight_box", "Teach Me: Draw a glowing highlight box and caption over (x1, y1, x2, y2).", {
        "x1": {"type": "number"}, "y1": {"type": "number"},
        "x2": {"type": "number"}, "y2": {"type": "number"}, "label": {"type": "string"},
    }, ["x1", "y1", "x2", "y2", "label"]),
    _tool("checkpoint_user", "Work With Me: Highlight (x, y) and hand off a step to the human partner.", {
        "x": {"type": "number"}, "y": {"type": "number"}, "label": {"type": "string"},
    }, ["x", "y", "label"]),
    _tool("clear_annotations", "Clear all on-screen guidance pointers and highlight boxes.", {}),
    _tool("wait", "Pause briefly for UI animations to settle (interruptible).", {
        "ms": {"type": "integer"},
    }),
    _tool("open_url", "Open a URL or web search query directly in the default browser.", {
        "url": {"type": "string", "description": "Full https:// URL or search query."},
        "sensitive": {"type": "boolean"},
    }, ["url"]),
    _tool("launch_app", "Launch a desktop application reliably by name (e.g. powerpoint, ppt, excel, word, chrome, edge, browser, notepad, calc, explorer, code).", {
        "app": {"type": "string", "description": "Application name or alias."},
        "sensitive": {"type": "boolean"},
    }, ["app"]),
]
