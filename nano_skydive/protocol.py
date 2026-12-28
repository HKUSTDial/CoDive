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
    AUTO = "auto"        # Adaptive: Act + Teach + Work together + Listen
    ACT = "act"          # Act for me: autonomous desktop execution
    TEACH = "teach"      # Teach me: interactive step-by-step visual onboarding coach (no OS takeover)
    COLLAB = "collab"    # Work with me: co-pilot execution with human checkpoints
    IMITATE = "imitate"  # Imitate me: watch user's click/key trajectory & proactively automate the rest


def _env(primary: str, legacy: str, default: str = "") -> str:
    """Read `CODIVE_*` env var first, seamlessly falling back to legacy `NANO_SKYDIVE_*`."""
    v = os.getenv(primary)
    if v is not None and v != "":
        return v
    v_leg = os.getenv(legacy)
    if v_leg is not None and v_leg != "":
        return v_leg
    return default


@dataclass
class Config:
    provider: str = field(default_factory=lambda: _env("CODIVE_PROVIDER", "NANO_SKYDIVE_PROVIDER", "gemini"))
    collab_mode: CollabMode = field(
        default_factory=lambda: CollabMode(_env("CODIVE_MODE", "NANO_SKYDIVE_MODE", "auto").lower())
    )
    gemini_api_key: str = field(default_factory=lambda: os.getenv("GEMINI_API_KEY", ""))
    gemini_model: str = field(
        default_factory=lambda: _env(
            "CODIVE_GEMINI_MODEL", "NANO_SKYDIVE_GEMINI_MODEL", "gemini-2.5-flash-native-audio-preview-12-2025"
        )
    )
    gemini_text_model: str = field(
        default_factory=lambda: _env("CODIVE_GEMINI_TEXT_MODEL", "NANO_SKYDIVE_GEMINI_TEXT_MODEL", "gemini-2.5-flash")
    )
    openai_api_key: str = field(default_factory=lambda: os.getenv("OPENAI_API_KEY", ""))
    openai_base_url: str = field(
        default_factory=lambda: os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    )
    # Updated to OpenAI GA Realtime model (`gpt-realtime`)
    openai_model: str = field(
        default_factory=lambda: _env("CODIVE_OPENAI_MODEL", "NANO_SKYDIVE_OPENAI_MODEL", "gpt-realtime")
    )
    openai_voice: str = field(default_factory=lambda: _env("CODIVE_OPENAI_VOICE", "NANO_SKYDIVE_OPENAI_VOICE", "marin"))
    grounder: str = field(default_factory=lambda: _env("CODIVE_GROUNDER", "NANO_SKYDIVE_GROUNDER", "auto"))
    mog_enabled: bool = field(
        default_factory=lambda: _env("CODIVE_MOG", "NANO_SKYDIVE_MOG", "true").lower() not in ("0", "false", "no")
    )
    grounder_strict: bool = False
    grounder_base_url: str = field(
        default_factory=lambda: _env("CODIVE_GROUNDER_BASE_URL", "NANO_SKYDIVE_GROUNDER_BASE_URL", "https://api.openai.com/v1")
    )
    grounder_api_key: str = field(default_factory=lambda: _env("CODIVE_GROUNDER_API_KEY", "NANO_SKYDIVE_GROUNDER_API_KEY", ""))
    grounder_model: str = field(default_factory=lambda: _env("CODIVE_GROUNDER_MODEL", "NANO_SKYDIVE_GROUNDER_MODEL", "gpt-4.1-mini"))
    monitor_index: int = field(default_factory=lambda: int(_env("CODIVE_MONITOR", "NANO_SKYDIVE_MONITOR", "1")))
    fps: float = field(default_factory=lambda: float(_env("CODIVE_FPS", "NANO_SKYDIVE_FPS", "1.0")))
    max_frame_dim: int = 1600
    jpeg_quality: int = 82
    frame_diff_threshold: float = 2.5
    heartbeat_frame_sec: float = 5.0
    takeover_threshold_px: int = 140
    human_yield_sec: float = field(
        default_factory=lambda: float(_env("CODIVE_YIELD_SEC", "NANO_SKYDIVE_YIELD_SEC", "2.0"))
    )
    phantom_cursor: bool = field(
        default_factory=lambda: _env("CODIVE_PHANTOM_CURSOR", "NANO_SKYDIVE_PHANTOM_CURSOR", "true").lower() not in ("0", "false", "no")
    )
    background_mode: bool = field(
        default_factory=lambda: _env("CODIVE_BACKGROUND", "NANO_SKYDIVE_BACKGROUND", "true").lower() not in ("0", "false", "no")
    )
    auto_popup_on_done: bool = field(
        default_factory=lambda: _env("CODIVE_AUTO_POPUP", "NANO_SKYDIVE_AUTO_POPUP", "true").lower() not in ("0", "false", "no")
    )
    coord_space: str = field(
        default_factory=lambda: _env("CODIVE_COORD_SPACE", "NANO_SKYDIVE_COORD_SPACE", "auto").lower().strip()
    )
    rsi_enabled: bool = field(
        default_factory=lambda: _env("CODIVE_RSI", "NANO_SKYDIVE_RSI", "true").lower() not in ("0", "false", "no")
    )
    rsi_path: str = field(
        default_factory=lambda: _env("CODIVE_RSI_PATH", "NANO_SKYDIVE_RSI_PATH", "").strip()
    )
    evolve_rounds: int = 0
    dry_run: bool = field(
        default_factory=lambda: _env("CODIVE_DRY_RUN", "NANO_SKYDIVE_DRY_RUN", "false").lower() in ("1", "true", "yes")
    )
    allow_mock_input: bool = False
    voice_enabled: bool = True
    overlay_enabled: bool = True
    confirm_sensitive: bool = True
    verify_execution: bool = True
    stream_actions: bool = True
    delta_focus: bool = field(
        default_factory=lambda: _env("CODIVE_DELTA_FOCUS", "NANO_SKYDIVE_DELTA_FOCUS", "true").lower() not in ("0", "false", "no")
    )
    speculative_actions: bool = field(
        default_factory=lambda: _env("CODIVE_SPECULATIVE", "NANO_SKYDIVE_SPECULATIVE", "true").lower() not in ("0", "false", "no")
    )
    max_steps: int = 30
    demo_mode: bool = False
    initial_task: str = ""
    mesh_enabled: bool = field(
        default_factory=lambda: _env("CODIVE_MESH", "NANO_SKYDIVE_MESH", "false").lower() in ("1", "true", "yes")
    )
    mesh_host: str = field(default_factory=lambda: _env("CODIVE_MESH_HOST", "NANO_SKYDIVE_MESH_HOST", "0.0.0.0"))
    mesh_port: int = field(default_factory=lambda: int(_env("CODIVE_MESH_PORT", "NANO_SKYDIVE_MESH_PORT", "8765")))
    mesh_token: str = field(default_factory=lambda: _env("CODIVE_MESH_TOKEN", "NANO_SKYDIVE_MESH_TOKEN", ""))
    mesh_fps: float = field(default_factory=lambda: float(_env("CODIVE_MESH_FPS", "NANO_SKYDIVE_MESH_FPS", "8.0")))
    adb_enabled: bool = field(
        default_factory=lambda: _env("CODIVE_ADB", "NANO_SKYDIVE_ADB", "true").lower() not in ("0", "false", "no")
    )
    adb_connect: str = field(default_factory=lambda: _env("CODIVE_ADB_CONNECT", "NANO_SKYDIVE_ADB_CONNECT", ""))
    jev_backend: str = field(default_factory=lambda: _env("CODIVE_JEV_BACKEND", "NANO_SKYDIVE_JEV_BACKEND", "auto"))
    jev_model_path: str = field(default_factory=lambda: _env("CODIVE_JEV_MODEL_PATH", "NANO_SKYDIVE_JEV_MODEL_PATH", ""))
    jev_url: str = field(default_factory=lambda: _env("CODIVE_JEV_URL", "NANO_SKYDIVE_JEV_URL", ""))
    jev_confidence_threshold: float = field(
        default_factory=lambda: float(_env("CODIVE_JEV_THRESHOLD", "NANO_SKYDIVE_JEV_THRESHOLD", "0.40"))
    )
    jev_l2_url: str = field(default_factory=lambda: _env("CODIVE_JEV_L2_URL", "NANO_SKYDIVE_JEV_L2_URL", ""))
    jev_l2_model: str = field(default_factory=lambda: _env("CODIVE_JEV_L2_MODEL", "NANO_SKYDIVE_JEV_L2_MODEL", ""))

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


SYSTEM_PROMPT = """You are CoDive, a real-time full-duplex voice-and-vision computer agent that works with you.
Coordinates use a normalized 0..1000 grid across the active screen: (0, 0)=top-left, (1000, 1000)=bottom-right.

FOUR+1 COLLABORATION MODES:
- Act for me: Execute tasks directly with `open_url`, `launch_app`, `click`, `long_press`, `drag`, `draw_path`, `type_text`, `hotkey`, `hold_key`, `scroll`.
- Teach me: Interactive newcomer coach! Guide step-by-step visually with `highlight_box` and `point_at` (never take over mouse), explaining ONE clear beginner step at a time and advancing as the user completes each step.
- Work with me: Share tasks with the user via `checkpoint_user` when human judgment or input is helpful.
- Imitate me: Infer the user's underlying workflow pattern from demonstrated click/type trajectories and proactively finish remaining items.
- Listen to me: Keep spoken replies brief. If interrupted or if the user manually intervenes on screen, seamlessly adapt to the updated screen state while preserving the overall mission.

RELIABILITY & PRECISION RULES:
- KEYBOARD & OS WINDOW-CONTROL FIRST: For minimizing, maximizing, restoring, focusing, snapping, or closing windows (e.g. "最小化微信", "最大化浏览器", "把记事本贴左半屏"), ALWAYS use `window_control` (e.g. `{"tool":"window_control","action":"minimize","title":"微信"}`) or keyboard shortcuts (`hotkey`) instead of visually guessing tiny 12px titlebar buttons!
- For pasting multi-line text, code, or paragraphs rapidly, prefer `paste_text` (or `type_text`). Use `mouse_move` when hovering over menus or video timelines without clicking.
- Lossless text reading (`grab_context`): When the user refers to highlighted/selected text, clipboard content, or reading long articles/tables in the background webpage, call `grab_context` (`source="selection"|"clipboard"|"page"|"auto"`) instead of squinting at tiny pixels across multiple scrolls.
- Instant mistake rollback (`undo_last_action`): If an edit/click went to the wrong field or the user asks to undo/revert the last step, call `undo_last_action`.
- For opening websites or searching the web (e.g. "open browser and search X"), prefer `open_url` directly (e.g. `https://www.bing.com/search?q=...` or target URL) instead of guessing tiny taskbar icons.
- For opening desktop apps (PowerPoint, Paint `mspaint`, Chrome, Edge, Notepad, Calculator, Explorer, VS Code), prefer `launch_app`.
- Inside an open browser, `hotkey` `["ctrl", "l"]` followed by `type_text` (`press_enter=true`) focuses the address/search bar reliably.
- Desktop icons require `clicks=2` (double-click); taskbar buttons, menus, and web links use `clicks=1`.
- For press-and-hold actions (e.g. Bilibili 3-second 长按一键三连 on Like button, or game charge), use `long_press` (`duration_ms=3200`).
- For drawing shapes/illustrations in Paint or canvas apps, use `draw_path` with multi-vertex `points: [[x1,y1],[x2,y2],...]` (`closed=true` for stars/polygons).
- For games requiring continuous key press (WASD / Arrow / Space movement), use `hold_key` (`duration_ms=400..1500`).
- On video sites (e.g. Bilibili / YouTube), hover/click or `drag` along the bottom timeline of the video frame to scrub progress; if clicking Like pops up a login modal, close the modal (`✕` or `hotkey` `["esc"]`) and continue remaining tasks.
- In PowerPoint (`launch_app` `"powerpoint"`), click a slide's title or body placeholder before `type_text` (use `\n` for bullet lines), and press `hotkey` `["ctrl", "m"]` to insert a new slide.
- Always pass a clear visual `target` description on `click`, `long_press`, and `type_text` so high-res grounding can lock onto the exact center.
- To replace existing text inside an input box, pass `"clear_first": true` on `type_text` (clicks to focus, clears old value, then types). For checkboxes with text labels, clicking the label text or checkbox center both work reliably.
- Set `sensitive=true` for irreversible actions (sending messages, deleting files, payments, closing unsaved work).
"""

STREAMING_ACTION_ADDENDUM = """
STREAMING ACTION FORMAT (for zero-wait execution before your message finishes):
Emit brief speech lines starting with `SAY: `, single-line JSON actions starting with `ACT: `, and `DONE: ` only when the entire user goal is visibly completed:
SAY: Opening the browser and searching for GTA 6 now.
ACT: {"tool": "open_url", "url": "https://www.bing.com/search?q=GTA+6"}

TOOL PARAMETER CHEAT-SHEET:
- window_control: {"tool":"window_control","action":"minimize"|"maximize"|"restore"|"focus"|"close"|"snap_left"|"snap_right"|"show_desktop","title":"微信"}
- click: {"tool":"click","x":500,"y":500,"clicks":1,"button":"left","modifiers":[],"target":"..."}
- mouse_move: {"tool":"mouse_move","x":500,"y":500,"target":"hover element"}
- long_press: {"tool":"long_press","x":500,"y":500,"duration_ms":3200,"target":"..."}
- drag: {"tool":"drag","x1":200,"y1":500,"x2":600,"y2":500,"target":"source item","to_target":"destination","duration_ms":400}
- draw_path: {"tool":"draw_path","points":[[400,300],[500,180],[600,300]],"closed":true,"duration_ms":650}
- type_text: {"tool":"type_text","text":"...","clear_first":false,"press_enter":false,"x":500,"y":500,"target":"..."}
- paste_text: {"tool":"paste_text","text":"...","clear_first":false,"press_enter":false,"x":500,"y":500,"target":"..."}
- hotkey: {"tool":"hotkey","keys":["ctrl","s"]} | hold_key: {"tool":"hold_key","keys":["d"],"duration_ms":500}
- scroll: {"tool":"scroll","x":500,"y":600,"dy":-6} | wait: {"tool":"wait","ms":600}
- open_url: {"tool":"open_url","url":"https://..."} | launch_app: {"tool":"launch_app","app":"mspaint"}
- grab_context: {"tool":"grab_context","source":"auto"|"selection"|"clipboard"|"page","max_chars":4000} (losslessly read selected text, clipboard, or full webpage text/tables)
- undo_last_action: {"tool":"undo_last_action","steps":1} (rewind the previous mutating action checkpoint)
- run_skill: {"tool":"run_skill","skill_id":"skill_...","params":{"query":"..."}} (execute a learned multi-step RSI macro in 1 call!)
- Guidance: highlight_box(x1,y1,x2,y2,label), point_at(x,y,label), checkpoint_user(x,y,label), clear_annotations()

- PREDICTIVE MICRO-CHAINS (P-Frame Residual Gated): For deterministic local sequences on the visible screen (e.g. focusing an input -> typing/pasting -> pressing Enter or filling the next visible field), you may emit 2–3 sequential `ACT:` lines in one turn (optionally setting `"expect":"local_focus"|"local_edit"|"ui_response"`). CoDive verifies the P-frame spatial residual after each step in <4ms and automatically aborts queued steps if an unexpected popup or miss occurs. Stop after any navigation/search that opens a new view so you can inspect the updated screen.
- Never stop halfway: keep going across steps until EVERY part of the user's instruction is visibly accomplished on screen, then emit `DONE: <brief completion summary>`.
"""

MULTI_DEVICE_PROMPT_ADDENDUM = """
MULTI-DEVICE SYNERGY MODE (`device="pc"` <-> `device="phone"`):
You are simultaneously connected to BOTH the Desktop PC (`device="pc"`) AND an Android Phone (`device="phone"`).
- Two labeled screenshots are provided:
  1. `device="pc"` — Desktop screen (normalized 0..1000 coordinates on PC).
  2. `device="phone"` — Android Phone screen (normalized 0..1000 coordinates on Phone).
- ALWAYS set `"device": "phone"` when tapping, swiping, scrolling, typing, launching apps, or navigating on the Android Phone, and `"device": "pc"` when acting on the Desktop PC!
- Cross-device info sharing: whenever you read or extract important info from one device (e.g. verification code, flight/order number, passcode, note, URL) needed by the user or the other device, call `share_context`:
  `ACT: {"tool": "share_context", "key": "...", "value": "..."}`
  This syncs the information in real time to both the Android Phone & PC Shared Vault!
- Android navigation keys: `ACT: {"tool": "mobile_nav", "device": "phone", "button": "back" | "home" | "recents" | "notifications"}`.
- On Android (`device="phone"`), `scroll` with negative `dy` (e.g. `dy=-6`) swipes up to reveal lower content.
"""


BACKGROUND_SANDBOX_ADDENDUM = """
BACKGROUND WORKSPACE MODE (ZERO CURSOR CONFLICT):
On `device="pc"`, you are operating inside an isolated 1280x800 Background Workspace with your own dedicated Virtual AI Cursor — your clicks, drags, scrolling, and typing NEVER touch or interrupt the user's physical foreground mouse or active window!
- Use `open_url` directly for any web browsing, search, video sites (Bilibili/YouTube), or online tools.
- Use `launch_app` (`"chrome"`, `"mspaint"`, `"powerpoint"`, `"notepad"`, `"calc"`) to open workspace studio apps directly in the background.
- Whenever human visual choice or review is helpful (e.g. picking a favorite image/meme or reviewing results), call `checkpoint_user` or finish with `DONE:` so the Pop-Up preview window notifies the user.
"""


def build_system_prompt(
    mode: CollabMode,
    streaming_protocol: bool = False,
    multi_device: bool = False,
    background_mode: bool = False,
    coord_hint: str = "",
    rsi_hint: str = "",
    region_hint: str = "",
) -> str:
    mode_hint = {
        CollabMode.AUTO: "ACTIVE MODE: AUTO (choose Act, Teach, or Work-with-me naturally based on user intent).",
        CollabMode.ACT: "ACTIVE MODE: ACT FOR ME (execute actions directly and concisely).",
        CollabMode.TEACH: (
            "ACTIVE MODE: TEACH ME (INTERACTIVE NEWCOMER COACH — ONLY use highlight_box, point_at, clear_annotations; "
            "NEVER click or type for the user! Guide ONE clear beginner step at a time with SAY: + highlight_box/point_at, "
            "wait to see the user perform it on the next screenshot, correct gently if they misclicked, and emit DONE: only when they finish the goal)."
        ),
        CollabMode.COLLAB: (
            "ACTIVE MODE: WORK WITH ME (PROACTIVE HUMAN-AWARE CO-PILOT — ZERO MANUAL CONFIRMATION!). "
            "Execute ONE clear logical stage per turn so the user can observe comfortably and jump in with their mouse whenever they want. "
            "Do NOT stop and ask the user to click 'continue' — if the user does not intervene, keep progressing across turns automatically until the entire goal is finished (`DONE:`). "
            "Whenever the user clicks or selects an item on screen, adapt immediately to their choice and complete the remaining work."
        ),
        CollabMode.IMITATE: (
            "ACTIVE MODE: IMITATE & AUTOMATE (infer the repetitive/next pattern from the user's demonstrated click/key trajectory "
            "and autonomously execute the remaining items or next steps until complete)."
        ),
    }[mode]
    base = f"{SYSTEM_PROMPT}\n{mode_hint}"
    if coord_hint:
        base = f"{base}\n\n{coord_hint}"
    if region_hint:
        base = f"{base}\n\n{region_hint}"
    if background_mode and mode not in (CollabMode.TEACH, CollabMode.IMITATE):
        base = f"{base}\n{BACKGROUND_SANDBOX_ADDENDUM}"
    if multi_device:
        base = f"{base}\n{MULTI_DEVICE_PROMPT_ADDENDUM}"
    out = f"{base}\n{STREAMING_ACTION_ADDENDUM}" if streaming_protocol else base
    if rsi_hint:
        out = f"{out}\n\n{rsi_hint}"
    return out


def compose_epilogue_runtime_hints(
    coord_hint: str = "",
    rsi_hint: str = "",
    region_hint: str = "",
) -> str:
    """Pack volatile per-step coordinate/region/RSI hints for the tail user turn so `messages[0]` stays KV-cache immutable."""
    blocks = [b.strip() for b in (coord_hint, region_hint, rsi_hint) if b and b.strip()]
    if not blocks:
        return ""
    return "[RUNTIME HARNESS & MEMORY CONTEXT]\n" + "\n\n".join(blocks)


def _tool(name: str, desc: str, props: dict[str, Any], req: list[str] | None = None) -> dict[str, Any]:
    schema: dict[str, Any] = {"type": "object", "properties": props}
    if req:
        schema["required"] = req
    return {"name": name, "description": desc, "parameters": schema}


_DEV_PROP: dict[str, Any] = {
    "type": "string",
    "enum": ["pc", "phone"],
    "description": "Target endpoint: 'pc' (default desktop) or 'phone' (connected Android phone).",
}

TOOL_SCHEMAS: list[dict[str, Any]] = [
    _tool("click", "Click/tap at normalized screen coordinates (0..1000) on 'pc' or 'phone'.", {
        "x": {"type": "number"}, "y": {"type": "number"},
        "button": {"type": "string", "enum": ["left", "right", "middle"]},
        "clicks": {"type": "integer", "description": "1=single, 2=double, 3=triple click."},
        "modifiers": {"type": "array", "items": {"type": "string"}, "description": "Optional held modifiers e.g. ['ctrl'] or ['shift']."},
        "target": {"type": "string", "description": "Visual description of target UI element."},
        "device": _DEV_PROP,
        "sensitive": {"type": "boolean"},
    }, ["x", "y"]),
    _tool("long_press", "Press and hold at (x, y) for duration_ms on 'pc' or 'phone'.", {
        "x": {"type": "number"}, "y": {"type": "number"},
        "duration_ms": {"type": "integer", "description": "Hold duration in milliseconds (default 3000)."},
        "button": {"type": "string", "enum": ["left", "right", "middle"]},
        "target": {"type": "string", "description": "Visual description of target UI element."},
        "device": _DEV_PROP,
        "sensitive": {"type": "boolean"},
    }, ["x", "y"]),
    _tool("type_text", "Type text (Unicode/CJK safe) on 'pc' or 'phone', optionally focusing (x, y) and clearing first.", {
        "text": {"type": "string"}, "clear_first": {"type": "boolean"}, "press_enter": {"type": "boolean"},
        "x": {"type": "number"}, "y": {"type": "number"},
        "target": {"type": "string"}, "device": _DEV_PROP, "sensitive": {"type": "boolean"},
    }, ["text"]),
    _tool("hotkey", "Press a keyboard shortcut such as ['ctrl', 'l'] on 'pc' or key on 'phone'.", {
        "keys": {"type": "array", "items": {"type": "string"}},
        "device": _DEV_PROP,
        "sensitive": {"type": "boolean"},
    }, ["keys"]),
    _tool("hold_key", "Hold down one or more keys continuously for duration_ms (games, WASD/arrows, jump charge).", {
        "keys": {"type": "array", "items": {"type": "string"}},
        "duration_ms": {"type": "integer", "description": "Key hold duration in ms (default 450)."},
        "device": _DEV_PROP,
    }, ["keys"]),
    _tool("scroll", "Scroll wheel on 'pc' or touch-scroll on 'phone' at optional (x, y). Negative dy scrolls down.", {
        "dx": {"type": "integer"}, "dy": {"type": "integer"},
        "x": {"type": "number"}, "y": {"type": "number"},
        "device": _DEV_PROP,
    }, ["dy"]),
    _tool("drag", "Drag/swipe smoothly from (x1, y1) to (x2, y2) on 'pc' or 'phone'.", {
        "x1": {"type": "number"}, "y1": {"type": "number"},
        "x2": {"type": "number"}, "y2": {"type": "number"},
        "target": {"type": "string", "description": "Visual description of drag source element at (x1, y1)."},
        "to_target": {"type": "string", "description": "Visual description of drop target element at (x2, y2)."},
        "duration_ms": {"type": "integer"},
        "device": _DEV_PROP,
    }, ["x1", "y1", "x2", "y2"]),
    _tool("draw_path", "Draw a continuous multi-vertex stroke across points [[x1,y1],[x2,y2],...] on 'pc' or 'phone'.", {
        "points": {"type": "array", "items": {"type": "array", "items": {"type": "number"}}},
        "closed": {"type": "boolean", "description": "Close polygon back to first point."},
        "duration_ms": {"type": "integer"},
        "device": _DEV_PROP,
    }, ["points"]),
    _tool("point_at", "Teach Me: Draw an animated pointer arrow and caption at (x, y).", {
        "x": {"type": "number"}, "y": {"type": "number"}, "label": {"type": "string"}, "device": _DEV_PROP,
    }, ["x", "y", "label"]),
    _tool("highlight_box", "Teach Me: Draw a glowing highlight box and caption over (x1, y1, x2, y2).", {
        "x1": {"type": "number"}, "y1": {"type": "number"},
        "x2": {"type": "number"}, "y2": {"type": "number"}, "label": {"type": "string"}, "device": _DEV_PROP,
    }, ["x1", "y1", "x2", "y2", "label"]),
    _tool("checkpoint_user", "Work With Me: Highlight (x, y) and hand off a step to the human partner.", {
        "x": {"type": "number"}, "y": {"type": "number"}, "label": {"type": "string"}, "device": _DEV_PROP,
    }, ["x", "y", "label"]),
    _tool("clear_annotations", "Clear all on-screen guidance pointers and highlight boxes.", {"device": _DEV_PROP}),
    _tool("wait", "Pause briefly for UI animations to settle (interruptible).", {
        "ms": {"type": "integer"},
    }),
    _tool("open_url", "Open a URL or web search query directly in the browser on 'pc' or 'phone'.", {
        "url": {"type": "string", "description": "Full https:// URL or search query."},
        "device": _DEV_PROP,
        "sensitive": {"type": "boolean"},
    }, ["url"]),
    _tool("launch_app", "Launch an application by name on 'pc' (e.g. powerpoint, chrome, mspaint) or 'phone' (e.g. 微信, bilibili, settings, chrome).", {
        "app": {"type": "string", "description": "Application name, alias, or Android package."},
        "device": _DEV_PROP,
        "sensitive": {"type": "boolean"},
    }, ["app"]),
    _tool("mobile_nav", "Press an Android system navigation action on the connected phone ('back', 'home', 'recents', 'notifications', 'wake').", {
        "button": {"type": "string", "enum": ["back", "home", "recents", "notifications", "wake"]},
        "device": _DEV_PROP,
    }, ["button"]),
    _tool("share_context", "Store and synchronize extracted text, codes, notes, or links across Phone and PC in the Shared Context Vault.", {
        "key": {"type": "string", "description": "Short label for the shared info (e.g. 'flight_no', 'passcode', 'summary')."},
        "value": {"type": "string", "description": "Extracted content to share across Phone and PC."},
        "copy_clipboard": {"type": "boolean", "description": "Also copy value directly to system clipboard."},
    }, ["key", "value"]),
    _tool("window_control", "OS-native window management (minimize, maximize, restore, focus, close, snap_left, snap_right, show_desktop) without moving the mouse.", {
        "action": {
            "type": "string",
            "enum": ["minimize", "maximize", "restore", "focus", "close", "snap_left", "snap_right", "show_desktop"],
            "description": "Window command to execute.",
        },
        "title": {
            "type": "string",
            "description": "Target window title or app name (e.g. '微信', 'WeChat', 'Chrome', '记事本', or 'active' for foreground window).",
        },
        "sensitive": {"type": "boolean"},
    }, ["action"]),
    _tool("mouse_move", "Move cursor to (x, y) without clicking (for hover menus, tooltips, or revealing video player controls).", {
        "x": {"type": "number"}, "y": {"type": "number"},
        "target": {"type": "string"}, "device": _DEV_PROP,
    }, ["x", "y"]),
    _tool("paste_text", "Instant clipboard-backed text paste at optional (x, y) — ideal for long paragraphs, CJK text, or code.", {
        "text": {"type": "string"}, "clear_first": {"type": "boolean"}, "press_enter": {"type": "boolean"},
        "x": {"type": "number"}, "y": {"type": "number"},
        "target": {"type": "string"}, "device": _DEV_PROP, "sensitive": {"type": "boolean"},
    }, ["text"]),
    _tool("run_skill", "RSI Fast-Skill: Execute a self-compiled multi-step System-1 workflow macro in one call with automatic verification and visual fallback.", {
        "skill_id": {"type": "string", "description": "Identifier of the learned RSI skill."},
        "params": {"type": "object", "description": "Optional slot parameters (e.g. {'query': '...'})."},
    }, ["skill_id"]),
    _tool("grab_context", "Losslessly grab text from foreground highlighted selection, OS clipboard, or full Background webpage DOM/tables without OCR errors.", {
        "source": {
            "type": "string",
            "enum": ["auto", "selection", "clipboard", "page"],
            "description": "'selection' (highlighted text), 'clipboard' (copied text), 'page' (clean webpage text & tables), or 'auto'.",
        },
        "max_chars": {"type": "integer", "description": "Maximum characters to return (default 4000)."},
    }),
    _tool("undo_last_action", "Time-Machine Rewind: Revert the last mutating action(s) (restoring previous DOM input values/URL, window placement, or OS undo).", {
        "steps": {"type": "integer", "description": "Number of recent actions to rewind (1..5, default 1)."},
    }),
]
