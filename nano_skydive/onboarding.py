"""Foolproof Consumer Onboarding & Persistent User Settings Store (`~/.codive/user_settings.json`).

Designed for non-technical desktop users:
- Stores the user's DeepSeek (or custom OpenAI-compatible) API key once in `~/.codive/user_settings.json`
  so moving `CoDive.exe`, launching from Desktop shortcuts, or upgrading versions never loses configuration.
- Auto-cleans common copy-paste mistakes (accidental spaces, quotes, newlines, or leading `Bearer `).
- Validates the key against `/v1/models` with plain-Chinese human-friendly diagnostics and automatic model resolution.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import httpx

DEEPSEEK_DEFAULT_BASE_URL = "https://api.deepseek.com/v1"
DEEPSEEK_DEFAULT_MODEL = "deepseek-flash"
DEEPSEEK_KEY_PORTAL_URL = "https://platform.deepseek.com/api_keys"


def clean_pasted_api_key(raw: str) -> str:
    """Strip common novice copy-paste artifacts (whitespace, quotes, 'Bearer ' prefix, invisible chars)."""
    s = (raw or "").strip().strip("\"'“”‘’`").strip()
    if s.lower().startswith("bearer "):
        s = s[7:].strip()
    # Remove accidental internal whitespace/newlines from wrapped copy-paste
    s = "".join(ch for ch in s if not ch.isspace() and ch not in ("\u200b", "\ufeff"))
    return s


def get_user_settings_path(override_path: Optional[str | Path] = None) -> Path:
    if override_path:
        return Path(override_path)
    env_p = (os.getenv("CODIVE_USER_SETTINGS_PATH") or "").strip()
    if env_p:
        return Path(env_p)
    return Path.home() / ".codive" / "user_settings.json"


@dataclass
class UserSettings:
    api_key: str = ""
    provider: str = "openai_compat"
    base_url: str = DEEPSEEK_DEFAULT_BASE_URL
    model: str = DEEPSEEK_DEFAULT_MODEL


def load_user_settings(path: Optional[str | Path] = None) -> UserSettings:
    target = get_user_settings_path(path)
    if not target.is_file():
        return UserSettings()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return UserSettings()
        return UserSettings(
            api_key=clean_pasted_api_key(str(raw.get("api_key") or "")),
            provider=str(raw.get("provider") or "openai_compat").strip() or "openai_compat",
            base_url=str(raw.get("base_url") or DEEPSEEK_DEFAULT_BASE_URL).strip() or DEEPSEEK_DEFAULT_BASE_URL,
            model=str(raw.get("model") or DEEPSEEK_DEFAULT_MODEL).strip() or DEEPSEEK_DEFAULT_MODEL,
        )
    except Exception:
        return UserSettings()


def save_user_settings(
    api_key: str,
    base_url: str = DEEPSEEK_DEFAULT_BASE_URL,
    model: str = DEEPSEEK_DEFAULT_MODEL,
    provider: str = "openai_compat",
    path: Optional[str | Path] = None,
) -> Path:
    target = get_user_settings_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    cleaned_key = clean_pasted_api_key(api_key)
    payload = {
        "version": 1,
        "provider": (provider or "openai_compat").strip(),
        "base_url": (base_url or DEEPSEEK_DEFAULT_BASE_URL).strip().rstrip("/"),
        "model": (model or DEEPSEEK_DEFAULT_MODEL).strip(),
        "api_key": cleaned_key,
    }
    tmp_path = target.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        if os.name != "nt":
            os.chmod(tmp_path, 0o600)
    except OSError:
        pass
    os.replace(tmp_path, target)
    return target


def _is_placeholder_key(k: str) -> bool:
    low = (k or "").strip().lower()
    if not low:
        return True
    return low in (
        "your_openai_or_provider_api_key_here",
        "your_gemini_api_key_here",
        "your_deepseek_api_key_here",
        "sk-xxx",
        "sk-your-key",
    ) or low.startswith("your_")


def has_usable_api_key(cfg: Any) -> bool:
    """Return True if the active provider already has a real non-placeholder API key (or is mock/edge_jev/local Ollama)."""
    prov = str(getattr(cfg, "provider", "") or "").lower().strip()
    if prov in ("mock", "edge_jev") or getattr(cfg, "demo_mode", False):
        return True
    if prov == "gemini":
        return not _is_placeholder_key(getattr(cfg, "gemini_api_key", ""))
    base_url = str(getattr(cfg, "openai_base_url", "") or "").lower()
    if "localhost" in base_url or "127.0.0.1" in base_url:
        return True
    return not _is_placeholder_key(getattr(cfg, "openai_api_key", ""))


def apply_consumer_defaults_and_saved_key(
    cfg: Any,
    explicit_provider: bool = False,
    explicit_base_url: bool = False,
    explicit_model: bool = False,
    settings_path: Optional[str | Path] = None,
) -> bool:
    """Apply saved `~/.codive/user_settings.json` or `DEEPSEEK_API_KEY` and default fresh consumer installs to DeepSeek.

    Returns True if a usable API key is ready after resolution, False if first-run onboarding is needed.
    """
    # Strip template placeholder keys from `.env` if user copied `.env.example` untouched
    if _is_placeholder_key(getattr(cfg, "openai_api_key", "")):
        cfg.openai_api_key = ""
    if _is_placeholder_key(getattr(cfg, "gemini_api_key", "")):
        cfg.gemini_api_key = ""

    ds_env_key = clean_pasted_api_key(os.getenv("DEEPSEEK_API_KEY", ""))
    saved = load_user_settings(settings_path)

    env_has_provider = bool(os.getenv("CODIVE_PROVIDER") or os.getenv("NANO_SKYDIVE_PROVIDER"))
    env_has_base = bool(os.getenv("OPENAI_BASE_URL"))
    env_has_model = bool(os.getenv("CODIVE_OPENAI_MODEL") or os.getenv("NANO_SKYDIVE_OPENAI_MODEL"))

    # 1) Explicit DEEPSEEK_API_KEY environment variable
    if ds_env_key and not _is_placeholder_key(ds_env_key) and not cfg.openai_api_key:
        cfg.openai_api_key = ds_env_key
        if not explicit_provider and not env_has_provider:
            cfg.provider = "openai_compat"
        if not explicit_base_url and not env_has_base:
            cfg.openai_base_url = DEEPSEEK_DEFAULT_BASE_URL
        if not explicit_model and not env_has_model:
            cfg.openai_model = DEEPSEEK_DEFAULT_MODEL

    # 2) Saved 1-time user settings (`~/.codive/user_settings.json`)
    if saved.api_key and not _is_placeholder_key(saved.api_key):
        if not cfg.openai_api_key:
            cfg.openai_api_key = saved.api_key
        if not explicit_provider and not env_has_provider and not cfg.gemini_api_key:
            cfg.provider = saved.provider or "openai_compat"
        if cfg.provider == "openai_compat":
            if not explicit_base_url and not env_has_base:
                cfg.openai_base_url = saved.base_url or DEEPSEEK_DEFAULT_BASE_URL
            if not explicit_model and not env_has_model:
                cfg.openai_model = saved.model or DEEPSEEK_DEFAULT_MODEL

    # 3) Fresh consumer install with NO key configured anywhere -> default preset to DeepSeek so pasting 1 key works!
    if not has_usable_api_key(cfg) and not explicit_provider and not env_has_provider:
        cfg.provider = "openai_compat"
        if not explicit_base_url and not env_has_base:
            cfg.openai_base_url = DEEPSEEK_DEFAULT_BASE_URL
        if not explicit_model and not env_has_model:
            cfg.openai_model = DEEPSEEK_DEFAULT_MODEL

    return has_usable_api_key(cfg)


def verify_deepseek_api_key(
    raw_key: str,
    base_url: str = DEEPSEEK_DEFAULT_BASE_URL,
    preferred_model: str = DEEPSEEK_DEFAULT_MODEL,
    timeout: float = 6.0,
) -> dict[str, Any]:
    """Validate a DeepSeek / OpenAI-compatible API key against `/models` and pick the best model."""
    key = clean_pasted_api_key(raw_key)
    if not key or len(key) < 10:
        return {
            "ok": False,
            "error": "请先粘贴完整的 DeepSeek API 密钥（通常以 sk- 开头）。",
            "api_key": key,
            "model": preferred_model,
        }

    clean_base = (base_url or DEEPSEEK_DEFAULT_BASE_URL).strip().rstrip("/")
    headers = {"Authorization": f"Bearer {key}", "Accept": "application/json"}
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.get(f"{clean_base}/models", headers=headers)
        if resp.status_code in (401, 403):
            return {
                "ok": False,
                "error": "密钥验证未通过（无效或已失效），请检查是否完整复制了 sk- 开头的密钥。",
                "api_key": key,
                "model": preferred_model,
            }
        if resp.status_code == 402:
            return {
                "ok": False,
                "error": "该 DeepSeek 账户当前余额不足，请前往 DeepSeek 开放平台充值后再试。",
                "api_key": key,
                "model": preferred_model,
            }
        chosen_model = preferred_model
        if resp.status_code == 200:
            body = resp.json()
            models = [str(m.get("id") or "") for m in (body.get("data") or []) if isinstance(m, dict)]
            if models:
                # Prefer deepseek-flash (multimodal V4.1 Flash) when available
                for candidate in (preferred_model, "deepseek-flash", "deepseek-vl2", "deepseek-chat"):
                    if candidate in models:
                        chosen_model = candidate
                        break
        return {
            "ok": True,
            "api_key": key,
            "base_url": clean_base,
            "model": chosen_model,
            "warning": "",
        }
    except Exception:
        # Offline or campus proxy blocking `/models` GET: allow saving well-formed `sk-...` keys gracefully
        if key.startswith("sk-") and len(key) >= 18:
            return {
                "ok": True,
                "api_key": key,
                "base_url": clean_base,
                "model": preferred_model,
                "warning": "当前网络无法预检模型列表，已直接保存密钥。",
            }
        return {
            "ok": False,
            "error": "无法连接到 DeepSeek 服务器，请检查电脑网络连接后再试。",
            "api_key": key,
            "model": preferred_model,
        }


def format_friendly_api_error(exc: BaseException) -> tuple[str, bool]:
    """Translate raw HTTP / network exceptions into plain, reassuring Chinese for non-technical users.

    Returns `(friendly_message, should_open_key_dialog)`.
    """
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        if code in (401, 403):
            return ("🔑 DeepSeek 密钥无效或已过期，请在弹窗中重新粘贴密钥", True)
        if code == 402:
            return ("💳 DeepSeek 账户余额不足，请前往 DeepSeek 官网充值后再试", False)
        if code == 429:
            return ("⏳ 请求太频繁啦，请稍等几秒钟再试", False)
        if code >= 500:
            return ("☁️ DeepSeek 服务器当前繁忙，请稍后再试", False)
    if isinstance(exc, (httpx.ConnectError, httpx.TimeoutException, httpx.NetworkError)):
        return ("🌐 网络连接不稳定，请检查电脑是否已连上网", False)
    msg = str(exc)
    if "401" in msg or "unauthorized" in msg.lower() or "invalid api key" in msg.lower():
        return ("🔑 DeepSeek 密钥无效或未填写，请重新粘贴密钥", True)
    if "402" in msg or "insufficient" in msg.lower():
        return ("💳 DeepSeek 账户余额不足，请前往官网充值后再试", False)
    return (f"⚠️ 服务暂时开小差了：{msg[:48]}", False)
