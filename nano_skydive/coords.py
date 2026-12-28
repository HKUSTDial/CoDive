"""Universal Multi-Model GUI Coordinate Harness Adapter (eliminates cross-model 'Harness Tax').

Different VLM / CUA model families are trained with incompatible coordinate conventions:
- `norm_1000` : Qwen2.5-VL / Qwen3-VL / Qwen-Omni / UI-TARS / Seed-VL -> normalized [0, 1000]
- `image_px`  : OpenAI GPT-4o / GPT-4.1 / GPT-5 / 6.1-Terra / DeepSeek -> pixel coords on sent image (0..W, 0..H)
- `claude_px` : Anthropic Claude Computer-Use -> pixel coords on 1280x800 / 1280x720 (720p/WXGA) rescaled image
- `norm_1`    : Kimi-VL / Moonshot / ShowUI / SeeClick -> normalized float [0.0, 1.0]
- `vp_1080p`  : Fixed 1920x1080 virtual pixel grid
- `vp_720p`   : Fixed 1280x720 virtual pixel grid
- `gemini_yx` : Gemini spatial [y, x] / box_2d [ymin, xmin, ymax, xmax] in [0, 1000]

`CoordinateHarness` auto-detects the model's native coordinate space (or honors `--coord-space` /
`NANO_SKYDIVE_COORD_SPACE`), sets the optimal screenshot rescale dimension, generates matching prompt
instructions with exact image resolution, and normalizes all tool arguments into internal [0, 1000] coords.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

VALID_COORD_PROFILES = (
    "auto",
    "norm_1000",
    "image_px",
    "claude_px",
    "norm_1",
    "vp_1080p",
    "vp_720p",
    "gemini_yx",
)


@dataclass(frozen=True)
class ImageResolutionState:
    pc_size: tuple[int, int] = (1280, 800)
    phone_size: tuple[int, int] = (1080, 2400)


def infer_coord_profile(model_name: str, provider: str = "", configured: str = "auto") -> str:
    """Resolve explicit or auto-detected coordinate profile from model & provider identifiers."""
    cfg = (configured or "auto").lower().strip()
    if cfg and cfg != "auto" and cfg in VALID_COORD_PROFILES:
        return cfg

    m = (model_name or "").lower().strip()
    p = (provider or "").lower().strip()

    if p == "edge_jev":
        return "norm_1000"
    if any(k in m for k in ("claude", "anthropic")):
        return "claude_px"
    if any(k in m for k in ("kimi", "moonshot", "showui", "seeclick", "ferret")):
        return "norm_1"
    if any(k in m for k in ("qwen", "ui-tars", "uitars", "seed", "doubao", "glm-4v", "internvl")):
        return "norm_1000"
    if any(k in m for k in ("terra", "gpt-", "o1", "o3", "o4", "computer-use", "operator", "omniparser", "molmo", "deepseek")):
        return "image_px"
    if "gemini" in m or p == "gemini":
        return "norm_1000"
    if p == "openai":
        return "image_px"
    return "norm_1000"


def recommended_max_frame_dim(profile: str, default_dim: int = 1600) -> int:
    """Return optimal screenshot max dimension matching the model family's native vision training scale."""
    if profile == "claude_px":
        return 1280  # 1280x800 (16:10) or 1280x720 (16:9 720p)
    if profile in ("image_px", "vp_1080p"):
        return 1920  # 1920x1080 / 1080p native pixel precision for GPT / Terra / DeepSeek
    if profile == "vp_720p":
        return 1280
    return default_dim


def build_coord_prompt_hint(
    profile: str,
    pc_size: Optional[tuple[int, int]] = None,
    phone_size: Optional[tuple[int, int]] = None,
) -> str:
    """Generate explicit coordinate-system specification injected into the model prompt."""
    pw, ph = pc_size or (1280, 800)
    dev_line = f"PC screenshot size = {pw}x{ph} px"
    if phone_size:
        dev_line += f"; Phone screenshot size = {phone_size[0]}x{phone_size[1]} px"

    if profile in ("image_px", "claude_px"):
        return (
            f"COORDINATE SYSTEM (PIXEL SPACE — {dev_line}):\n"
            f"- Output EXACT pixel coordinates `(x, y)` directly on the provided screenshot image "
            f"(for PC: `0 <= x <= {pw}`, `0 <= y <= {ph}`, top-left is `(0, 0)`)."
        )
    if profile == "vp_1080p":
        return (
            "COORDINATE SYSTEM (1080P VIEWPORT PIXELS):\n"
            "- Output pixel coordinates `(x, y)` on a 1920x1080 grid (`0 <= x <= 1920`, `0 <= y <= 1080`)."
        )
    if profile == "vp_720p":
        return (
            "COORDINATE SYSTEM (720P VIEWPORT PIXELS):\n"
            "- Output pixel coordinates `(x, y)` on a 1280x720 grid (`0 <= x <= 1280`, `0 <= y <= 720`)."
        )
    if profile == "norm_1":
        return (
            "COORDINATE SYSTEM (NORMALIZED 0..1 FLOAT):\n"
            "- Output normalized float coordinates `(x, y)` where `0.0 <= x <= 1.0` and `0.0 <= y <= 1.0`."
        )
    return (
        "COORDINATE SYSTEM (NORMALIZED 0..1000 GRID):\n"
        "- Output normalized coordinates `(x, y)` where `(0, 0)`=top-left and `(1000, 1000)`=bottom-right."
    )


def _pair_to_norm1000(
    raw_x: float,
    raw_y: float,
    profile: str,
    img_w: int,
    img_h: int,
) -> tuple[float, float]:
    """Convert a single (x, y) pair from the model's coordinate profile into internal [0, 1000] space."""
    x, y = float(raw_x), float(raw_y)
    w = max(1.0, float(img_w))
    h = max(1.0, float(img_h))

    if profile == "gemini_yx":
        x, y = y, x
        profile = "norm_1000"

    # Universal 0..1 float safeguard: if either coord has fractional decimals and both are in (0, 1.0], treat as 0..1!
    is_unit_float = (
        0.0 <= x <= 1.0
        and 0.0 <= y <= 1.0
        and ((x not in (0.0, 1.0)) or (y not in (0.0, 1.0)))
    )
    if profile == "norm_1":
        if x <= 1.05 and y <= 1.05:
            nx, ny = x * 1000.0, y * 1000.0
        elif x <= 1000.0 and y <= 1000.0:
            nx, ny = x, y
        else:
            nx, ny = (x / w) * 1000.0, (y / h) * 1000.0
    elif is_unit_float:
        nx, ny = x * 1000.0, y * 1000.0
    elif profile in ("image_px", "claude_px"):
        nx = (x / w) * 1000.0
        ny = (y / h) * 1000.0
    elif profile == "vp_1080p":
        nx = (x / 1920.0) * 1000.0
        ny = (y / 1080.0) * 1000.0
    elif profile == "vp_720p":
        nx = (x / 1280.0) * 1000.0
        ny = (y / 720.0) * 1000.0
    else:
        # norm_1000 default, with pixel-overflow auto-rescue if model actually emitted raw image pixels (> 1005)
        if (x > 1005.0 or y > 1005.0) and (w > 1000.0 or h > 1000.0):
            nx = (x / w) * 1000.0
            ny = (y / h) * 1000.0
        else:
            nx, ny = x, y

    return (
        round(max(0.0, min(1000.0, nx)), 2),
        round(max(0.0, min(1000.0, ny)), 2),
    )


class CoordinateHarness:
    """Stateful per-session coordinate adapter tracking sent screenshot dimensions for PC and Phone."""

    def __init__(self, profile: str = "norm_1000") -> None:
        self.profile = profile if profile in VALID_COORD_PROFILES else "norm_1000"
        self._sizes: dict[str, tuple[int, int]] = {
            "pc": (1280, 800),
            "phone": (1080, 2400),
        }

    def update_sent_image_size(self, device: str, width: int, height: int) -> None:
        if width > 0 and height > 0:
            key = "phone" if str(device).lower().strip() == "phone" else "pc"
            self._sizes[key] = (int(width), int(height))

    def get_sent_image_size(self, device: str = "pc") -> tuple[int, int]:
        key = "phone" if str(device).lower().strip() == "phone" else "pc"
        return self._sizes.get(key, (1280, 800))

    def prompt_hint(self, has_phone: bool = False) -> str:
        return build_coord_prompt_hint(
            self.profile,
            pc_size=self._sizes["pc"],
            phone_size=self._sizes["phone"] if has_phone else None,
        )

    def normalize_tool_args(self, tool_name: str, raw_args: dict[str, Any], device: str = "pc") -> dict[str, Any]:
        """Translate any model-emitted coordinates in `raw_args` into internal [0, 1000] coordinates."""
        args = dict(raw_args)
        img_w, img_h = self.get_sent_image_size(device)

        # Unpack Gemini-style `point: [y, x]` or `box_2d: [ymin, xmin, ymax, xmax]` if present
        if "point" in args and isinstance(args["point"], (list, tuple)) and len(args["point"]) >= 2:
            py_v, px_v = float(args["point"][0]), float(args["point"][1])
            if args.get("x") is None and args.get("y") is None:
                args["x"], args["y"] = px_v, py_v
        if "box_2d" in args and isinstance(args["box_2d"], (list, tuple)) and len(args["box_2d"]) >= 4:
            by1, bx1, by2, bx2 = [float(v) for v in args["box_2d"][:4]]
            if tool_name == "highlight_box":
                args.setdefault("x1", bx1)
                args.setdefault("y1", by1)
                args.setdefault("x2", bx2)
                args.setdefault("y2", by2)
            elif args.get("x") is None and args.get("y") is None:
                args["x"] = (bx1 + bx2) / 2.0
                args["y"] = (by1 + by2) / 2.0

        if args.get("x") is not None and args.get("y") is not None:
            args["x"], args["y"] = _pair_to_norm1000(args["x"], args["y"], self.profile, img_w, img_h)

        for kx, ky in (("x1", "y1"), ("x2", "y2"), ("from_x", "from_y"), ("to_x", "to_y"), ("start_x", "start_y"), ("end_x", "end_y")):
            if args.get(kx) is not None and args.get(ky) is not None:
                args[kx], args[ky] = _pair_to_norm1000(args[kx], args[ky], self.profile, img_w, img_h)

        if tool_name == "draw_path" and isinstance(args.get("points"), list):
            norm_pts: list[Any] = []
            for pt in args["points"]:
                if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                    nx, ny = _pair_to_norm1000(pt[0], pt[1], self.profile, img_w, img_h)
                    norm_pts.append([nx, ny])
                elif isinstance(pt, dict) and "x" in pt and "y" in pt:
                    nx, ny = _pair_to_norm1000(pt["x"], pt["y"], self.profile, img_w, img_h)
                    norm_pts.append({"x": nx, "y": ny})
            args["points"] = norm_pts

        return args
