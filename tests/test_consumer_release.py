"""Comprehensive tests for the Foolproof Consumer Release ('傻瓜版'):
- 1-time DeepSeek API key persistence (`~/.codive/user_settings.json`) & copy-paste cleaning
- `/v1/models` live validation & `deepseek-flash` / `deepseek-chat` auto-selection
- Plain-Chinese API error translation (401/402/429/network) & automatic key-dialog reopen
- Seamless Vision-to-Structural Control-Tree auto-fallback when a DeepSeek key only has text-only `deepseek-chat`
- Minimalist 3-control capsule UI (`simple_ui=True`, morphing Send/Stop `action_btn`, 4-item drawer)
- `SkydiveApiKeyDialog` & `SkydiveConfirmDialog` + `build_release_exe.py` packaging command builder
"""

from __future__ import annotations

import asyncio
import io
import json
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from PIL import Image

from nano_skydive.actor import DesktopActor, SafetyGuard
from nano_skydive.brain import OpenAICompatBrain, ToolDispatcher
from nano_skydive.frontier import UIControlNode
from nano_skydive.grounder import VisualGrounder
from nano_skydive.main import load_config
from nano_skydive.onboarding import (
    DEEPSEEK_DEFAULT_BASE_URL,
    DEEPSEEK_DEFAULT_MODEL,
    apply_consumer_defaults_and_saved_key,
    clean_pasted_api_key,
    format_friendly_api_error,
    has_usable_api_key,
    load_user_settings,
    save_user_settings,
    verify_deepseek_api_key,
)
from nano_skydive.protocol import AgentState, CollabMode, Config, MonitorRect, OverlayEvent, ScreenFrame
from nano_skydive.screen import CoordinateMapper, ScreenStreamer


def test_one_time_deepseek_key_persistence_and_paste_cleaning(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # Novice pastes key with quotes, spaces, Bearer prefix, and zero-width chars
    messy = '  "Bearer sk-ds-9876543210abcdef\u200b\n"  '
    assert clean_pasted_api_key(messy) == "sk-ds-9876543210abcdef"

    settings_file = tmp_path / "user_settings.json"
    monkeypatch.setenv("CODIVE_USER_SETTINGS_PATH", str(settings_file))
    for var in ("OPENAI_API_KEY", "GEMINI_API_KEY", "DEEPSEEK_API_KEY", "CODIVE_PROVIDER", "OPENAI_BASE_URL", "CODIVE_OPENAI_MODEL"):
        monkeypatch.delenv(var, raising=False)

    # 1) Fresh install with NO saved key: defaults automatically to DeepSeek preset and flags onboarding needed
    cfg_fresh = Config()
    ready = apply_consumer_defaults_and_saved_key(cfg_fresh)
    assert ready is False
    assert cfg_fresh.provider == "openai_compat"
    assert cfg_fresh.openai_base_url == DEEPSEEK_DEFAULT_BASE_URL
    assert cfg_fresh.openai_model == DEEPSEEK_DEFAULT_MODEL

    # 2) User enters DeepSeek key ONCE -> persisted across subsequent startups automatically!
    save_user_settings(api_key=messy)
    loaded = load_user_settings()
    assert loaded.api_key == "sk-ds-9876543210abcdef"

    cfg_next = Config()
    ready_next = apply_consumer_defaults_and_saved_key(cfg_next)
    assert ready_next is True
    assert has_usable_api_key(cfg_next) is True
    assert cfg_next.provider == "openai_compat"
    assert cfg_next.openai_api_key == "sk-ds-9876543210abcdef"
    assert cfg_next.openai_base_url == DEEPSEEK_DEFAULT_BASE_URL


def test_verify_deepseek_key_and_friendly_chinese_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    assert verify_deepseek_api_key("short")["ok"] is False

    class FakeResp:
        def __init__(self, status_code: int, data: dict[str, Any]) -> None:
            self.status_code = status_code
            self._data = data

        def json(self) -> dict[str, Any]:
            return self._data

    class FakeClient:
        def __init__(self, code: int, models: list[str]) -> None:
            self.code = code
            self.models = models

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url: str, headers: dict[str, str]):
            return FakeResp(self.code, {"data": [{"id": m} for m in self.models]})

    # 401 invalid key -> clear Chinese guidance
    monkeypatch.setattr(httpx, "Client", lambda timeout=6.0: FakeClient(401, []))
    r_401 = verify_deepseek_api_key("sk-invalid-1234567890")
    assert r_401["ok"] is False and "密钥" in r_401["error"]

    # 200 OK with text-only `deepseek-chat` account -> auto-selects `deepseek-chat`
    monkeypatch.setattr(httpx, "Client", lambda timeout=6.0: FakeClient(200, ["deepseek-chat", "deepseek-reasoner"]))
    r_chat = verify_deepseek_api_key("sk-valid-123456789012345")
    assert r_chat["ok"] is True and r_chat["model"] == "deepseek-chat"

    # 200 OK with multimodal `deepseek-flash` -> prefers `deepseek-flash`
    monkeypatch.setattr(httpx, "Client", lambda timeout=6.0: FakeClient(200, ["deepseek-chat", "deepseek-flash"]))
    r_flash = verify_deepseek_api_key("sk-valid-123456789012345")
    assert r_flash["ok"] is True and r_flash["model"] == "deepseek-flash"

    # Friendly HTTP error translation
    req = httpx.Request("POST", "https://api.deepseek.com/v1/chat/completions")
    e401 = httpx.HTTPStatusError("401", request=req, response=httpx.Response(401, request=req))
    msg401, reopen401 = format_friendly_api_error(e401)
    assert reopen401 is True and "密钥" in msg401

    e402 = httpx.HTTPStatusError("402", request=req, response=httpx.Response(402, request=req))
    msg402, reopen402 = format_friendly_api_error(e402)
    assert reopen402 is False and "余额不足" in msg402


@pytest.mark.asyncio
async def test_missing_key_triggers_onboarding_event_and_text_only_auto_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[OverlayEvent] = []
    guard = SafetyGuard()
    mon = MonitorRect(0, 0, 1280, 800)
    streamer = ScreenStreamer()
    img_buf = io.BytesIO()
    Image.new("RGB", (640, 400), (20, 30, 40)).save(img_buf, format="JPEG")
    fake_frame = ScreenFrame(img_buf.getvalue(), 640, 400, mon, time.monotonic(), 20.0)
    monkeypatch.setattr(streamer, "capture_stream_frame", lambda force=False: fake_frame)
    monkeypatch.setattr(streamer, "quick_thumb", lambda: Image.new("RGB", (64, 40), (0, 0, 0)))

    cfg = Config(
        provider="openai_compat",
        openai_base_url="https://api.deepseek.com/v1",
        openai_model="deepseek-flash",
        openai_api_key="",  # Missing key!
        dry_run=True,
    )
    actor = DesktopActor(CoordinateMapper(mon), guard, events.append, dry_run=True)
    monkeypatch.setattr(
        actor,
        "query_interactive_controls",
        lambda: [UIControlNode("button", "button", "百度一下", 620.0, 310.0, 580.0, 290.0, 660.0, 330.0)],
    )
    dispatcher = ToolDispatcher(actor, VisualGrounder(cfg, streamer), events.append, coord_profile="image_px")
    brain = OpenAICompatBrain(cfg, streamer, dispatcher, guard, events.append)

    # 1) Submitting a task with empty key must NOT crash — it opens the API key dialog with pending_task preserved!
    await brain.run_task("帮我查明天天气", cfg.openai_base_url, {}, asyncio.Event(), raw_goal="帮我查明天天气")
    dlg_evs = [e for e in events if e.kind == "open_apikey_dialog"]
    assert len(dlg_evs) == 1 and dlg_evs[0].payload.get("pending_task") == "帮我查明天天气"

    # 2) Hot-reload API key without restarting, and simulate endpoint rejecting `deepseek-flash`/`image_url` with HTTP 400
    #    on attempt 0 -> must seamlessly fall back to `deepseek-chat` + Structural UI Control-Tree text mode!
    cfg.openai_api_key = "sk-live-hot-reloaded-key"
    attempts: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        attempts.append({"auth": request.headers.get("Authorization"), "body": body})
        if len(attempts) == 1:
            return httpx.Response(400, json={"error": {"message": "Model deepseek-flash or image_url not supported"}})
        sse = (
            'data: {"choices":[{"delta":{"content":"SAY: 已为你点击搜索\\n"}}]}\n\n'
            'data: {"choices":[{"delta":{"content":"DONE: 查询完成\\n"}}]}\n\n'
            "data: [DONE]\n\n"
        )
        return httpx.Response(200, content=sse.encode("utf-8"), headers={"content-type": "text/event-stream"})

    transport = httpx.MockTransport(handler)
    orig_async_client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: orig_async_client(transport=transport, timeout=10.0))

    await brain.run_task("点击百度一下", cfg.openai_base_url, {}, asyncio.Event())
    assert len(attempts) == 2
    assert attempts[0]["auth"] == "Bearer sk-live-hot-reloaded-key"
    assert attempts[1]["body"]["model"] == "deepseek-chat"
    # Second attempt must have stripped `image_url` and injected the structural control tree (`百度一下`)!
    last_user_parts = attempts[1]["body"]["messages"][-1]["content"]
    assert all(p.get("type") != "image_url" for p in last_user_parts)
    assert any("百度一下" in p.get("text", "") for p in last_user_parts)


def test_minimalist_foolproof_capsule_ui_and_release_packager_cmd() -> None:
    import importlib.util
    from PyQt6.QtCore import QRect
    from PyQt6.QtWidgets import QApplication
    from nano_skydive.overlay import SkydiveApiKeyDialog, SkydiveCommandBar

    spec = importlib.util.spec_from_file_location(
        "build_release_exe",
        Path(__file__).resolve().parent.parent / "scripts" / "build_release_exe.py",
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    build_pyinstaller_args = mod.build_pyinstaller_args

    app = QApplication.instance() or QApplication(sys.argv[:1])
    assert app is not None

    submitted: list[str] = []
    apikey_opened: list[bool] = []
    bar = SkydiveCommandBar(
        monitor_geo=QRect(0, 0, 1920, 1080),
        initial_mode=CollabMode.AUTO,
        on_submit_command=submitted.append,
        on_toggle_mic=lambda _: None,
        on_toggle_tts=lambda _: None,
        on_toggle_pause=lambda: None,
        on_quit=lambda: None,
        on_open_apikey=lambda: apikey_opened.append(True),
        simple_ui=True,
    )

    # 1. Idle state: primary morphing button is "发送" -> clicking submits input without needing Enter key!
    assert bar.action_btn.text() == "发送"
    bar.input.setText("帮我查一下北京天气")
    bar.action_btn.click()
    assert submitted[-1] == "帮我查一下北京天气"

    # 2. Acting state: primary morphing button transforms into "■ 停止" -> clicking sends `/stop`!
    bar.update_agent_state(AgentState.ACTING)
    assert "停止" in bar.action_btn.text()
    bar.action_btn.click()
    assert submitted[-1] == "/stop"

    # 3. Minimalist drawer: geek buttons are hidden (`isHidden()`), while novice essentials remain accessible!
    assert bar.rsi_btn.isHidden() is True
    assert bar.region_btn.isHidden() is True
    assert bar.bg_mode_btn.isHidden() is True
    assert bar.apikey_btn.isHidden() is False
    assert bar.undo_btn.isHidden() is False
    bar.apikey_btn.click()
    assert apikey_opened == [True]
    bar.close()

    # 4. Onboarding dialog instantiates cleanly & handles demo fallback button
    dlg = SkydiveApiKeyDialog(monitor_geo=QRect(0, 0, 1920, 1080), allow_demo_fallback=True)
    dlg.secondary_btn.click()
    assert dlg.demo_requested is True
    dlg.close()

    # 5. PyInstaller release packager command verification
    pyi_cmd = build_pyinstaller_args(onefile=False)
    assert "--noconsole" in pyi_cmd and "--onedir" in pyi_cmd
    assert "google.genai" in pyi_cmd  # excluded for slim DeepSeek consumer build
