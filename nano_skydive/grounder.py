"""System-2 Visual Grounder: refines semantic UI targets with explicit grounded/fallback/failed status."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
from dataclasses import dataclass
from typing import Any, Callable, Optional

import httpx
try:
    from google import genai
    from google.genai import types
except Exception:  # pragma: no cover - optional when packaged without google-genai
    genai = None  # type: ignore[assignment]
    types = None  # type: ignore[assignment]

from .protocol import Config
from .screen import ScreenStreamer

GROUNDING_PROMPT_TEMPLATE = (
    "Locate the exact center of this UI element on the screenshot: {target!r}.\n"
    "For text inputs or search boxes, return a point INSIDE the editable box interior (not the text label outside/above it).\n"
    "If found, return ONLY valid JSON: "
    '{{"found": true, "x": <number 0..1000>, "y": <number 0..1000>}}.\n'
    'If not visible, return {{"found": false}}.'
)

_COORD_JSON_RE = re.compile(r"\{[^{}]*\"x\"\s*:\s*([0-9]+(?:\.[0-9]+)?)[^{}]*\"y\"\s*:\s*([0-9]+(?:\.[0-9]+)?)[^{}]*\}")
_COORD_PAIR_RE = re.compile(r"[\[\(]\s*([0-9]{1,4}(?:\.[0-9]+)?)\s*,\s*([0-9]{1,4}(?:\.[0-9]+)?)\s*[\]\)]")


@dataclass(frozen=True)
class GroundingResult:
    status: str  # skipped | grounded | fallback | failed
    x: float
    y: float
    reason: str = ""


def parse_grounded_xy(text: str) -> Optional[tuple[float, float]]:
    """Extract normalized (x, y) in [0, 1000] from JSON or tuple model output."""
    if not text:
        return None
    try:
        obj = json.loads(text.strip())
        if isinstance(obj, dict):
            if obj.get("found") is False:
                return None
            if "x" in obj and "y" in obj:
                x, y = float(obj["x"]), float(obj["y"])
                if 0.0 <= x <= 1000.0 and 0.0 <= y <= 1000.0:
                    return x, y
    except Exception:
        pass

    if '"found": false' in text.lower() or '"found":false' in text.lower():
        return None

    m = _COORD_JSON_RE.search(text) or _COORD_PAIR_RE.search(text)
    if m:
        x, y = float(m.group(1)), float(m.group(2))
        if 0.0 <= x <= 1000.0 and 0.0 <= y <= 1000.0:
            return x, y
    return None


class VisualGrounder:
    """Optional high-resolution System-2 coordinate refiner (`auto` UI-Zoomer, `crop_zoom`, or full-frame)."""

    def __init__(self, config: Config, streamer: ScreenStreamer) -> None:
        self.mode = (config.grounder or "none").lower().strip()
        self.strict = config.grounder_strict
        self.provider = config.provider.lower().strip()
        self.dry_run = bool(config.dry_run)
        if self.mode in ("crop_zoom", "auto"):
            custom_g_url = (os.getenv("CODIVE_GROUNDER_BASE_URL") or os.getenv("NANO_SKYDIVE_GROUNDER_BASE_URL") or "").strip()
            custom_g_model = (os.getenv("CODIVE_GROUNDER_MODEL") or os.getenv("NANO_SKYDIVE_GROUNDER_MODEL") or "").strip()
            self.base_url = (custom_g_url or config.openai_base_url).rstrip("/")
            self.model = custom_g_model or (config.gemini_text_model if self.provider == "gemini" else config.openai_model)
        else:
            self.base_url = config.grounder_base_url.rstrip("/")
            self.model = config.grounder_model
        self.api_key = config.grounder_api_key or config.openai_api_key or config.gemini_api_key
        self.gemini_key = config.gemini_api_key
        self.streamer = streamer
        self._client: Optional[httpx.AsyncClient] = None

    async def aclose(self) -> None:
        """Release the HTTP pool on the session's event loop after its last lookup."""
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    @property
    def enabled(self) -> bool:
        if self.mode == "auto":
            return (not self.dry_run) and bool(self.api_key or self.gemini_key)
        return self.mode in ("crop_zoom", "openai_compat", "gemini")

    async def refine(
        self,
        target: str,
        fallback_x: float,
        fallback_y: float,
        *,
        should_abort: Optional[Callable[[], bool]] = None,
        half_span: float = 180.0,
    ) -> GroundingResult:
        if not self.enabled or not target.strip():
            return GroundingResult("skipped", fallback_x, fallback_y)

        use_crop = self.mode in ("crop_zoom", "auto")

        def capture():
            # A voice override can invalidate the action while the worker is queued.
            if should_abort and should_abort():
                return None
            if use_crop:
                if half_span == 180.0:
                    return self.streamer.capture_crop_zoom(fallback_x, fallback_y)
                return self.streamer.capture_crop_zoom(fallback_x, fallback_y, half_span=half_span)
            return self.streamer.capture_high_res()

        try:
            frame = await asyncio.to_thread(capture)
            if frame is None or (should_abort and should_abort()):
                return GroundingResult("skipped", fallback_x, fallback_y)
            if use_crop:
                jpg, x0, y0, x1, y1 = frame
                use_gemini = self.provider == "gemini" and bool(self.gemini_key)
                local_xy = await (self._query_gemini(jpg, target) if use_gemini else self._query_openai_compat(jpg, target))
                if local_xy is not None:
                    gx = round(x0 + (local_xy[0] / 1000.0) * (x1 - x0), 1)
                    gy = round(y0 + (local_xy[1] / 1000.0) * (y1 - y0), 1)
                    return GroundingResult("grounded", gx, gy)
                reason = f"Target {target!r} not resolved in crop_zoom window"
            else:
                if self.mode == "gemini":
                    coords = await self._query_gemini(frame.jpeg_bytes, target)
                else:
                    coords = await self._query_openai_compat(frame.jpeg_bytes, target)
                if coords is not None:
                    return GroundingResult("grounded", coords[0], coords[1])
                reason = f"Target {target!r} not resolved by grounder"
        except httpx.TimeoutException:
            reason = "Grounder timed out"
        except Exception as exc:
            reason = f"Grounder error: {type(exc).__name__}"

        if self.strict:
            return GroundingResult("failed", fallback_x, fallback_y, reason=reason)
        return GroundingResult("fallback", fallback_x, fallback_y, reason=reason)

    async def _query_openai_compat(self, jpeg_bytes: bytes, target: str) -> Optional[tuple[float, float]]:
        b64 = base64.b64encode(jpeg_bytes).decode("ascii")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload: dict[str, Any] = {
            "model": self.model,
            "temperature": 0.0,
            "max_tokens": 64,
            "messages": [{
                "role": "user",
                "content": [
                    {"type": "text", "text": GROUNDING_PROMPT_TEMPLATE.format(target=target)},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                ],
            }],
        }
        if "deepseek" in self.model.lower():
            payload["thinking"] = {"type": "disabled"}
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=5.5)
        resp = await self._client.post(f"{self.base_url}/chat/completions", headers=headers, json=payload)
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"]
        return parse_grounded_xy(str(content))

    async def _query_gemini(self, jpeg_bytes: bytes, target: str) -> Optional[tuple[float, float]]:
        client = genai.Client(api_key=self.gemini_key or self.api_key)
        model_name = self.model if "gemini" in self.model else "gemini-2.5-flash"
        resp = await client.aio.models.generate_content(
            model=model_name,
            contents=[
                types.Part.from_bytes(data=jpeg_bytes, mime_type="image/jpeg"),
                GROUNDING_PROMPT_TEMPLATE.format(target=target),
            ],
            config=types.GenerateContentConfig(temperature=0.0, max_output_tokens=64),
        )
        return parse_grounded_xy(resp.text or "")
