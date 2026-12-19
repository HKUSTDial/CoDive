"""Isolate unit tests from any developer-local `.env` file in the repository root."""

from __future__ import annotations

import os
import pytest


@pytest.fixture(autouse=True)
def _isolate_local_dotenv(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("nano_skydive.main.load_dotenv", lambda *a, **kw: False)
    for k in list(os.environ.keys()):
        if k.startswith("NANO_SKYDIVE_") or k in ("OPENAI_API_KEY", "OPENAI_BASE_URL", "GEMINI_API_KEY"):
            monkeypatch.delenv(k, raising=False)
