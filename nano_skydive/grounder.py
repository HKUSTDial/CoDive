"""System-2 Visual Grounder: refines semantic UI targets on full-res screenshots."""

from __future__ import annotations

import base64
import json
import re
from typing import Optional

import httpx
from google import genai
from google.genai import types

from .protocol import Config
from .screen import ScreenStreamer

GROUNDING_PROMPT_TEMPLATE = (
    "Locate the center of this UI element on the screenshot: {target!r}.\n"
    "Return ONLY valid JSON with normalized 0..1000 coordinates: "
    '{{"x": <number 0..1000>, "y": <number 0..1000>}}.'
)

_COORD_JSON_RE = re.compile(r"\{[^{}]*\"x\"\s*:\s*([0-9]+(?:\.[0-9]+)?)[^{}]*\"y\"\s*:\s*([0-9]+(?:\.[0-9]+)?)[^{}]*\}")
_COORD_PAIR_RE = re.compile(r"[\[\(]\s*([0-9]{1,4}(?:\.[0-9]+)?)\s*,\s*([0-9]{1,4}(?:\.[0-9]+)?)\s*[\]\)]")


def parse_grounded_xy(text: str) -> Optional[tuple[float, float]]:
    """Extract normalized (x, y) in [0, 1000] from JSON or tuple model output."""
    if not text:
        return None
    try:
        obj = json.loads(text.strip())
        if isinstance(obj, dict) and "x" in obj and "y" in obj:
            x, y = float(obj["x"]), float(obj["y"])
            if 0.0 <= x <= 1000.0 and 0.0 <= y <= 1000.0:
                return x, y
    except Exception:
        pass

    m = _COORD_JSON_RE.search(text) or _COORD_PAIR_RE.search(text)
    if m:
        x, y = float(m.group(1)), float(m.group(2))
        if 0.0 <= x <= 1000.0 and 0.0 <= y <= 1000.0:
            return x, y
    return None


class VisualGrounder:
    """Optional high-resolution System-2 coordinate refiner (OpenAI-compatible / UI-TARS / Gemini)."""

    def __init__(self, config: Config, streamer: ScreenStreamer) -> None:
        self.mode = (config.grounder or "none").lower().strip()
        self.base_url = config.grounder_base_url.rstrip("/")
        self.api_key = config.grounder_api_key or config.openai_api_key or config.gemini_api_key
        self.model = config.grounder_model
        self.gemini_key = config.gemini_api_key
        self.streamer = streamer

    @property
    def enabled(self) -> bool:
        return self.mode in ("openai_compat", "gemini")

    async def refine(self, target: str, fallback_x: float, fallback_y: float) -> tuple[float, float]:
        if not self.enabled or not target.strip():
            return fallback_x, fallback_y
        try:
            frame = self.streamer.capture_high_res()
            if self.mode == "gemini":
                coords = await self._query_gemini(frame.jpeg_bytes, target)
            else:
                coords = await self._query_openai_compat(frame.jpeg_bytes, target)
            return coords if coords is not None else (fallback_x, fallback_y)
        except Exception:
            return fallback_x, fallback_y

    async def _query_openai_compat(self, jpeg_bytes: bytes, target: str) -> Optional[tuple[float, float]]:
        b64 = base64.b64encode(jpeg_bytes).decode("ascii")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload = {
            "model": self.model,
            "temperature": 0.0,
            "max_tokens": 64,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": GROUNDING_PROMPT_TEMPLATE.format(target=target)},
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                    ],
                }
            ],
        }
        async with httpx.AsyncClient(timeout=3.5) as client:
            resp = await client.post(f"{self.base_url}/chat/completions", headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
            content = data["choices"][0]["message"]["content"]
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
