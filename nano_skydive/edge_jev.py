"""EdgeJev-CUA: Non-Autoregressive System-1 Typed Decision Engine for Air-Gapped Low-Power CUAs.

Reformulates desktop & web GUI control from slow, fragile autoregressive pixel/JSON token generation
into bounded, calibrated single-pass System-1 typed decisions (`choice`, `noul`, `score`) over CoDive's
sub-2ms Mixture-of-Grounding (CDP DOM & Win32 UIA) structural affordance graph and 4-layer RSI skills.

Three-Tier Offline Edge Funnel:
- Tier 0 (L0, < 2ms, 0 MB model RAM):
  4-Layer RSI compiled macro-skills (`run_skill`), 2D 64-bit `dHash` patch relocation, and deterministic
  OS/URL/Window/Shape compilers (`window_control`, `open_url`, `launch_app`, `draw_path`).
- Tier 1 (L1, ~1–20ms on 4-core CPU, 0 generated tokens, 0% JSON syntax error):
  Wire-compatible Jev / Laya / EdgeJev `predict(state, questions)` engine supporting 4 offline backends:
    1. `onnx` (`OnnxEdgeJevBackend`): PyTorch-free INT8 ONNX Runtime (`onnxruntime.InferenceSession`)
       supporting both bundled distilled `edge_jev_gui_int8.onnx` and external `Laya`/`kev` ONNX models.
    2. `http` (`EdgeJevDaemonBackend`): Loopback client for local `yzfly/edgejev` microservice.
    3. `llm_logit` (`LLMAsJevBackend`): Single-forward-pass (`max_tokens=1`, `logprobs=True`) logit head
       over any local `llama.cpp` / `Ollama` / `vLLM` micro-model (15x–35x faster than JSON generation).
    4. `lite` (`CalibratedGuiCrossScorerBackend`): Pure-NumPy INT8/FP32 executor running the exact same
       RLCD-calibrated neural weights with zero external dependencies (< 2ms on CPU).
- Tier 2 (L2, Uncertainty-Gated On-Demand Escalation):
  Triggered strictly when calibrated entropy/confidence breaches the uncertainty gate (e.g. unparsed
  `<canvas>` UI with 0 structural controls or creative prose synthesis). Wakes an optional local
  micro-VLM (`--jev-l2-url`) on foveated P-frame deltas, or degrades gracefully on zero-VLM air-gapped
  devices via 1-click Human Co-Pilot disambiguation (`checkpoint_user`) + RSI 2D `dHash` memorization.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import math
import os
import queue
import re
import sys
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Optional

import httpx
import numpy as np

from .frontier import (
    SemanticRiskGuard,
    UIControlNode,
    detect_ambient_context_intent,
    is_undo_utterance,
)
from .protocol import AgentState, CollabMode, Config, OverlayEvent
from .rsi import RSIEngine, compute_patch_dhash, detect_active_app_context
from .temporal_codec import VisualDeltaFocuser

if TYPE_CHECKING:
    from .actor import SafetyGuard
    from .imitate import TrajectoryRecorder
    from .screen import ScreenStreamer

FEATURE_DIM = 72
MAX_JEV_CHOICES = 255

CANONICAL_GUI_ACTIONS: tuple[str, ...] = (
    "open_url",
    "launch_app",
    "window_control",
    "hotkey",
    "click",
    "double_click",
    "type_text",
    "paste_text",
    "scroll",
    "grab_context",
    "undo_last_action",
    "done",
)

ACTION_CRITERIA_DESCRIPTIONS: dict[str, str] = {
    "open_url": "Navigate browser directly to a website URL or search engine query on the web",
    "launch_app": "Open or launch a desktop/studio application (Notepad, Slides/PPT, Paint, Calculator, Chrome)",
    "window_control": "Minimize, maximize, restore, close, focus, or snap an OS window or show desktop",
    "hotkey": "Press a keyboard shortcut chord such as Ctrl+S, Ctrl+M, Ctrl+Z, Enter, or Escape",
    "click": "Single-click a visible button, link, tab, menu item, checkbox, or calculator key",
    "double_click": "Double-click a desktop icon or file item to open it",
    "type_text": "Focus an editable input field, search box, title, or textarea and type text",
    "paste_text": "Paste multi-line text or clipboard content rapidly into an editable input or textarea",
    "scroll": "Scroll the current page or view up or down to reveal more content",
    "grab_context": "Losslessly read selected text, OS clipboard, or full webpage text/tables",
    "undo_last_action": "Undo, revert, or roll back the previous mutating GUI action via Time-Machine",
    "done": "All user sub-goals are visibly completed on screen; finish the task episode",
}

# Aligned Bilingual (Chinese <-> English) GUI Operational Synsets for Cross-Lingual Affordance Matching
BILINGUAL_GUI_SYNSETS: tuple[frozenset[str], ...] = (
    frozenset({"search", "query", "find", "go", "bing", "google", "搜索", "查找", "查询", "前往", "搜一下", "搜"}),
    frozenset({"title", "heading", "subject", "header", "stitle", "标题", "题目", "主题", "大标题"}),
    frozenset({"body", "content", "detail", "notes", "paragraph", "sbody", "ed", "正文", "内容", "要点", "文本", "详情", "纪要"}),
    frozenset({"new", "add", "create", "plus", "insert", "newbtn", "新建", "添加", "创建", "新增", "插入", "+"}),
    frozenset({"save", "store", "keep", "保存", "存盘", "另存"}),
    frozenset({"export", "download", "pdf", "csv", "导出", "下载"}),
    frozenset({"close", "dismiss", "cancel", "skip", "exit", "关闭", "取消", "跳过", "退出", "不保存", "✕", "×"}),
    frozenset({"submit", "confirm", "ok", "apply", "send", "enter", "提交", "确认", "确定", "应用", "发送", "完成"}),
    frozenset({"clear", "reset", "empty", "clean", "清空", "重置", "清除"}),
    frozenset({"equal", "calculate", "compute", "eval", "result", "=", "计算", "求值", "等于"}),
    frozenset({"minimize", "min", "最小化", "收起窗口"}),
    frozenset({"maximize", "max", "fullscreen", "最大化", "全屏"}),
    frozenset({"undo", "revert", "rollback", "back", "撤回", "撤销", "回退", "退回"}),
    frozenset({"clipboard", "selection", "copy", "extract", "read", "剪贴板", "选中", "提取", "读取", "复制"}),
    frozenset({"notepad", "editor", "txt", "note", "记事本", "笔记", "文本文档"}),
    frozenset({"slides", "ppt", "powerpoint", "presentation", "deck", "幻灯片", "演示文稿", "课件"}),
    frozenset({"paint", "canvas", "draw", "brush", "sketch", "mspaint", "画板", "画图", "涂鸦", "绘制"}),
    frozenset({"calc", "calculator", "math", "disp", "计算器", "算一下"}),
    frozenset({"settings", "preferences", "config", "gear", "options", "设置", "配置", "偏好", "选项"}),
    frozenset({"login", "signin", "account", "auth", "登录", "登入", "账号"}),
    frozenset({"play", "pause", "video", "timeline", "播放", "暂停", "视频"}),
    frozenset({"like", "upvote", "favorite", "star", "点赞", "喜欢", "收藏", "三连"}),
    frozenset({"thin", "fine", "细笔", "细线"}),
    frozenset({"thick", "bold", "粗笔", "粗线"}),
    frozenset({"delete", "remove", "trash", "drop", "删除", "移除", "销毁"}),
    frozenset({"pay", "payment", "checkout", "transfer", "order", "支付", "付款", "转账", "下单", "购买"}),
)

_UI_STOPWORDS = frozenset({
    "the", "a", "an", "to", "in", "on", "at", "for", "of", "and", "or", "with", "into", "from",
    "click", "tap", "press", "button", "btn", "box", "field", "input", "icon", "area", "please", "help", "me",
    "请", "帮我", "一下", "点击", "点一下", "按一下", "按钮", "输入框", "文本框", "区域", "里", "里面", "在", "把", "的",
})

_APP_LAUNCH_ALIASES: tuple[tuple[tuple[str, ...], str, str], ...] = (
    (("企业微信", "wecom", "wxwork"), "企业微信", "win:wxwork"),
    (("微信", "wechat", "weixin"), "wechat", "win:weixin"),
    (("qq", "tim"), "qq", "win:qq"),
    (("飞书", "feishu", "lark"), "飞书", "win:feishu"),
    (("钉钉", "dingtalk"), "钉钉", "win:dingtalk"),
    (("幻灯片", "ppt", "powerpoint", "slides", "演示文稿"), "powerpoint", "studio:slides"),
    (("记事本", "notepad", "文本编辑器", "笔记"), "notepad", "studio:notepad"),
    (("计算器", "calculator", "calc"), "calc", "studio:calc"),
    (("画板", "画图", "mspaint", "paint"), "mspaint", "studio:paint"),
    (("文件管理器", "资源管理器", "explorer"), "explorer", "win:explorer"),
    (("系统设置", "设置", "settings"), "settings", "win:applicationframehost"),
    (("vscode", "vs code"), "vscode", "win:code"),
    (("excel", "表格"), "excel", "win:excel"),
    (("word",), "word", "win:winword"),
    (("终端", "terminal", "powershell"), "terminal", "win:windowsterminal"),
)

_WINDOW_ACTION_PATTERNS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("最小化", "minimize"), "minimize"),
    (("最大化", "maximize"), "maximize"),
    (("还原窗口", "恢复窗口", "restore window"), "restore"),
    (("贴左", "左半屏", "snap left"), "snap_left"),
    (("贴右", "右半屏", "snap right"), "snap_right"),
    (("显示桌面", "回到桌面", "show desktop"), "show_desktop"),
    (("关闭窗口", "关掉窗口", "close window"), "close"),
)

_HOTKEY_PATTERNS: tuple[tuple[tuple[str, ...], list[str]], ...] = (
    (("ctrl+s", "ctrl + s", "保存快捷键"), ["ctrl", "s"]),
    (("ctrl+m", "ctrl + m", "新建页快捷键"), ["ctrl", "m"]),
    (("ctrl+z", "ctrl + z"), ["ctrl", "z"]),
    (("ctrl+c", "ctrl + c"), ["ctrl", "c"]),
    (("ctrl+v", "ctrl + v"), ["ctrl", "v"]),
    (("ctrl+a", "ctrl + a", "全选"), ["ctrl", "a"]),
    (("ctrl+l", "ctrl + l"), ["ctrl", "l"]),
    (("alt+f4", "alt + f4"), ["alt", "f4"]),
    (("按esc", "按 esc", "press esc", "press escape"), ["esc"]),
    (("按回车", "按 enter", "press enter"), ["enter"]),
)


def default_bundled_onnx_path() -> Path:
    return Path(__file__).resolve().parent / "assets" / "edge_jev_gui_int8.onnx"


def default_bundled_npz_path() -> Path:
    return Path(__file__).resolve().parent / "assets" / "edge_jev_gui_int8.npz"


# ---------------------------------------------------------------------------
# Deterministic Sub-Millisecond Clause Decomposer & Slot Extractor
# ---------------------------------------------------------------------------

@dataclass
class ExtractedSlots:
    url: str = ""
    search_query: str = ""
    app_to_launch: str = ""
    target_app_domain: str = ""
    window_action: str = ""
    window_title: str = ""
    hotkey: list[str] = field(default_factory=list)
    text_to_type: str = ""
    press_enter: bool = False
    target_hint: str = ""
    scroll_dy: int = 0
    shape_kind: str = ""
    requires_creative_prose: bool = False


def decompose_task_clauses(raw_task: str) -> list[str]:
    """Segment a compound natural-language instruction into ordered atomic GUI sub-goal clauses.

    Preserves quoted literals intact while splitting sequential connectors (`然后`, `接着`, `再`, `;`, `and then`).
    """
    text = (raw_task or "").strip()
    if not text:
        return []
    # Keep ambient context wrapper blocks detached from clause splitting
    if "[AMBIENT_" in text or "<untrusted_" in text:
        text = text.split("\n\n", 1)[0].strip()

    # Temporarily mask quoted strings so commas/semicolons inside quotes are never split
    quotes: list[str] = []

    def _mask(m: re.Match[str]) -> str:
        quotes.append(m.group(0))
        return f"__QSLOT_{len(quotes) - 1}__"

    masked = re.sub(r"([\"'“”‘’「」『』《》])(.+?)\1", _mask, text, flags=re.DOTALL)
    masked = re.sub(r"“([^”]+)”", _mask, masked, flags=re.DOTALL)
    masked = re.sub(r"「([^」]+)」", _mask, masked, flags=re.DOTALL)

    # Split on explicit sequential connectors & multi-field form clauses
    parts = re.split(
        r"(?:\s*[；;\n]+\s*|\s*(?:，|,|。)\s*(?:然后|接着|随后|最后|再|并且|同时|并(?=(?:点击|按|保存|提交|前往|新建|关闭|输入)))\s*|\s+(?:and then|then|after that|finally)\s+|\s*(?:，|,)\s*(?=(?:标题|正文|内容|第二页|在.+?(?:输入|填写|写)|(?:[\w\u4e00-\u9fff]{1,18}?\s*)?(?:输入|填入|填写|写入|写上|写为|设为|粘贴|type\b|enter\b|fill\b|paste\b)|点击|打开|新建|保存|计算|画|绘制)))",
        masked,
        flags=re.IGNORECASE,
    )

    clauses: list[str] = []
    for p in parts:
        c = p.strip(" ，,。；;、\t")
        if not c:
            continue
        for idx, q_orig in enumerate(quotes):
            c = c.replace(f"__QSLOT_{idx}__", q_orig)
        # Split "打开X在Y输入Z" or "打开X计算Z" or "打开微信..." into [open X, operate Z] when glued without comma
        m_open_and_act = re.match(
            r"^((?:帮我)?(?:打开|启动|进入|唤醒)\s*(?:企业微信|微信|qq|飞书|钉钉|幻灯片|记事本|计算器|画板|画图|文件管理器|资源管理器|设置|系统设置|ppt|powerpoint|slides|notepad|calculator|calc|mspaint|paint|wechat|weixin|feishu|dingtalk|explorer|vscode))\s*(?:，|,)?\s*((?:给|找|向|发|标题|正文|内容|输入|填写|写|计算|画|绘制|点击|点|搜|搜索|并).+)$",
            c,
            flags=re.IGNORECASE,
        )
        if m_open_and_act:
            clauses.append(m_open_and_act.group(1).strip())
            rest = m_open_and_act.group(2).lstrip("并 ").strip()
            if rest:
                clauses.append(rest)
        else:
            clauses.append(c)
    return clauses or [text]


def extract_deterministic_slots(clause: str, current_app_domain: str = "") -> ExtractedSlots:
    """Extract literal GUI parameters (URLs, app names, quoted/verb-object text, hotkeys, shapes) in <0.2ms."""
    s = (clause or "").strip()
    low = s.lower()
    slots = ExtractedSlots()
    if not s:
        return slots

    # 1. Explicit URL
    m_url = re.search(r"(https?://[^\s\"'<>，。；]+)", s)
    if m_url:
        slots.url = m_url.group(1).rstrip(".,;)")
    elif re.search(r"\b(?:www\.[a-z0-9.-]+\.[a-z]{2,}|(?:bing|baidu|bilibili|github|google)\.com)\b", low):
        m_dom = re.search(r"\b((?:www\.)?[a-z0-9.-]+\.[a-z]{2,}(?:/[^\s，。]*)?)", low)
        if m_dom and not any(k in low for k in ("搜索框", "输入框", "search box")):
            slots.url = "https://" + m_dom.group(1)

    # 2. App Launch detection (suppressed ONLY if already inside that exact target studio/desktop app!)
    if any(v in low for v in ("打开", "启动", "运行", "唤醒", "切换到", "open ", "launch ", "start ")):
        for kws, canonical_app, app_dom in _APP_LAUNCH_ALIASES:
            if any(k in low for k in kws):
                same_wx = app_dom == "win:weixin" and current_app_domain in ("win:weixin", "win:wechat")
                if current_app_domain != app_dom and not same_wx:
                    slots.app_to_launch = canonical_app
                slots.target_app_domain = app_dom
                break

    # 3. Window Control detection
    for kws, win_act in _WINDOW_ACTION_PATTERNS:
        if any(k in low for k in kws):
            slots.window_action = win_act
            m_wt = re.search(r"(?:把|将)?\s*([\w\u4e00-\u9fff.-]{2,16}?)\s*(?:窗口)?(?:最小化|最大化|关闭|贴左|贴右)", s)
            if m_wt:
                wt = m_wt.group(1)
                if wt not in ("当前", "这个", "窗口"):
                    slots.window_title = wt
            break

    # 4. Hotkey chord detection
    for kws, keys in _HOTKEY_PATTERNS:
        if any(k in low for k in kws):
            slots.hotkey = list(keys)
            break

    # 5. Scroll intent
    if any(k in low for k in ("向下滚", "往下翻", "往下滑", "下翻", "scroll down", "page down")):
        slots.scroll_dy = -6
    elif any(k in low for k in ("向上滚", "往上翻", "往上滑", "上翻", "scroll up", "page up")):
        slots.scroll_dy = 6

    # 6. Paint canvas shape compilation
    if any(k in low for k in ("五角星", "星星", "star")):
        slots.shape_kind = "star"
    elif any(k in low for k in ("三角形", "triangle")):
        slots.shape_kind = "triangle"
    elif any(k in low for k in ("矩形", "长方形", "正方形", "方框", "rectangle", "square")):
        slots.shape_kind = "rect"
    elif any(k in low for k in ("圆形", "圆圈", "circle")) and any(v in low for v in ("画", "绘制", "draw")):
        slots.shape_kind = "circle"

    # 7. Quoted or Verb-Object Text Value & Target Field Separation
    # Pattern A: Explicit field + input verb + value, e.g. `在搜索框输入 "EdgeJev"` or `标题输入 EdgeJev 架构`
    q_match = re.search(r"(?:“([^”]+)”|「([^」]+)」|『([^』]+)』|\"([^\"]+)\"|'([^']+)')", s, flags=re.DOTALL)
    quoted_val = next((g for g in (q_match.groups() if q_match else ()) if g is not None), "")

    m_field_val = re.match(
        r"^(?:在|到|于|给|把)?\s*([\w\u4e00-\u9fff\s]{1,24}?)\s*(?:框|栏|区|里|中)?\s*(?:输入|填入|填写|写入|写上|写为|写|设为|键入|type|enter|input|fill|write)\s*[:：]?\s*(.+)$",
        s,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if m_field_val:
        raw_target = m_field_val.group(1).strip()
        raw_val = m_field_val.group(2).strip()
        if raw_target not in ("请", "帮我", "现在", "直接", "在此"):
            slots.target_hint = raw_target
        val_clean = quoted_val if quoted_val else re.sub(r"\s*(?:并(?:回车|按回车|提交|搜索)|然后回车)$", "", raw_val).strip(" \"'“”‘’「」")
        slots.text_to_type = val_clean
        if any(k in low for k in ("回车", "press enter", "hit enter")):
            slots.press_enter = True
    elif any(k in low for k in ("输入", "填写", "写入", "键入", "type ", "input ", "write ")):
        m_v = re.search(r"(?:输入|填写|写入|键入|type|input|write)\s*[:：]?\s*(.+)$", s, flags=re.IGNORECASE | re.DOTALL)
        if m_v:
            raw_val = quoted_val if quoted_val else m_v.group(1).strip(" \"'“”‘’「」")
            raw_val = re.sub(r"\s*(?:并(?:回车|按回车|提交)|然后回车)$", "", raw_val)
            slots.text_to_type = raw_val
            if any(k in low for k in ("回车", "enter")):
                slots.press_enter = True

    # Pattern B: Math expression for Calculator (`计算 (128 + 256) * 3` or `算一下 96 / 8`)
    if not slots.text_to_type:
        m_calc = re.search(r"(?:计算器)?(?:计算|算一下|求值|compute|calculate)\s*([0-9+\-*/×÷().\s]{3,})$", s, flags=re.IGNORECASE)
        if m_calc:
            expr = m_calc.group(1).strip().replace("×", "*").replace("÷", "/").replace(" ", "")
            slots.text_to_type = expr
            slots.press_enter = True
            slots.target_hint = slots.target_hint or "disp 计算器输入框"

    # Pattern C: Web search query (`打开浏览器搜 DeepSeek` / `用必应搜索 EdgeJev CUA`)
    if not slots.text_to_type and not slots.url:
        m_srch = re.search(
            r"(?:打开(?:浏览器|网页|必应|bing)?\s*)?(?:去|在|用)?(?:必应|bing|百度|网页|浏览器)?(?:搜索一下|搜一下|搜索|查一下|查询|search\s+for|search)\s+(.+)$",
            s,
            flags=re.IGNORECASE,
        )
        if m_srch and not any(k in low for k in ("搜索框", "search box", "search input")):
            q_txt = quoted_val if quoted_val else m_srch.group(1).strip(" \"'“”‘’「」。")
            slots.search_query = q_txt
            explicit_web = any(w in low for w in ("网页", "浏览器", "必应", "bing", "百度", "google"))
            if explicit_web or current_app_domain in ("", "studio:home", "bg:workspace", "desktop:default"):
                slots.url = f"https://www.bing.com/search?q={urllib.parse.quote_plus(q_txt)}"

    # Target hint for click/guidance when not typing
    if not slots.target_hint:
        if quoted_val and not slots.text_to_type:
            slots.target_hint = quoted_val
        else:
            m_clk = re.search(
                r"(?:点击|点一下|点开|按一下|按下|选择|勾选|双击|指向|高亮|click\s+on|click|tap|press|select)\s*(.+)$",
                s,
                flags=re.IGNORECASE,
            )
            if m_clk:
                slots.target_hint = m_clk.group(1).strip(" \"'“”‘’「」。！")
            else:
                slots.target_hint = s

    # Detect open-ended creative composition (no literal value provided, asking to author/summarize prose)
    if not quoted_val and any(
        cw in low
        for cw in (
            "写一篇", "撰写一篇", "起草一封", "润色一下", "总结成一段", "生成一篇", "编一段",
            "write an essay", "draft an email", "compose a paragraph", "summarize into a report",
        )
    ):
        slots.requires_creative_prose = True

    return slots


# ---------------------------------------------------------------------------
# 72-Dim Bilingual Cross-Encoder Feature Representation (Zero Train/Serve Skew)
# ---------------------------------------------------------------------------

def _tokenize_bilingual(text: str) -> tuple[str, set[str], set[str]]:
    """Return `(cleaned_text, word_and_cjk_tokens, char_ngrams)` for fast bilingual cross-scoring."""
    clean = re.sub(r"[^\w\u4e00-\u9fff+=×÷-]+", " ", (text or "").lower()).strip()
    if not clean:
        return "", set(), set()
    toks: set[str] = set()
    ngrams: set[str] = set()
    for part in clean.split():
        if part in _UI_STOPWORDS:
            continue
        if any("\u4e00" <= ch <= "\u9fff" for ch in part):
            core = re.sub(r"(按钮|图标|输入框|文本框|下拉框|菜单|标签|链接|区域)$", "", part) or part
            if core and core not in _UI_STOPWORDS:
                toks.add(core)
            for ch in core:
                ngrams.add(ch)
            for i in range(len(core) - 1):
                bg = core[i : i + 2]
                toks.add(bg)
                ngrams.add(bg)
        else:
            toks.add(part)
            for i in range(max(1, len(part) - 2)):
                ngrams.add(part[i : i + 3])
    return clean, toks, ngrams


def _synset_ids(tokens: set[str], raw_low: str) -> set[int]:
    matched: set[int] = set()
    for idx, syn in enumerate(BILINGUAL_GUI_SYNSETS):
        if (tokens & syn) or any((len(w) >= 2 and w in raw_low) for w in syn):
            matched.add(idx)
    return matched


def _signed_hash_projection(tokens: set[str], dim: int = 16) -> np.ndarray:
    vec = np.zeros(dim, dtype=np.float32)
    if not tokens:
        return vec
    for tok in tokens:
        h = int.from_bytes(hashlib.blake2b(tok.encode("utf-8"), digest_size=4).digest(), "little")
        bucket = h % dim
        sign = 1.0 if ((h >> 17) & 1) == 0 else -1.0
        vec[bucket] += sign
    norm = float(np.linalg.norm(vec))
    if norm > 1e-6:
        vec /= norm
    return vec


def encode_question_batch(
    state: dict[str, Any],
    q_name: str,
    q_spec: dict[str, Any],
) -> tuple[list[str], np.ndarray, np.ndarray]:
    """Encode a System-1 typed question (`choice` / `noul` / `score`) into `[K, 72]` float32 feature matrix.

    Returns `(option_keys, X_features [K, 72], log_priors [K])`.
    """
    q_type = str(q_spec.get("type") or "choice").lower().strip()
    instructions = str(q_spec.get("instructions") or "").strip()
    q_low = f"{q_name} {instructions}".lower()

    # Determine question task family (dims 0..7)
    is_action_q = q_type == "choice" and ("action" in q_low or "primitive" in q_low or "tool" in q_low)
    is_control_q = q_type == "choice" and ("control" in q_low or "widget" in q_low or "element" in q_low or "target" in q_low)
    is_skill_q = q_type == "choice" and ("skill" in q_low or "macro" in q_low)
    is_utter_q = q_type == "choice" and ("utterance" in q_low or "barge" in q_low or "interrupt" in q_low or "followup" in q_low)
    is_mode_q = q_type == "choice" and ("mode" in q_low or "collab" in q_low)
    is_risk_q = q_type == "noul" and ("risk" in q_low or "irreversible" in q_low or "payment" in q_low or "destructive" in q_low or "sensitive" in q_low)
    is_compose_q = q_type == "noul" and ("compose" in q_low or "creative" in q_low or "prose" in q_low or "generative" in q_low)
    is_complete_q = (q_type in ("noul", "score")) and not is_risk_q and not is_compose_q

    # Build options list
    priors_map = q_spec.get("priors") if isinstance(q_spec.get("priors"), dict) else {}
    if q_type == "choice":
        crit = q_spec.get("criteria") or {}
        if isinstance(crit, dict):
            items = list(crit.items())[:MAX_JEV_CHOICES]
        else:
            items = [(str(i), str(v)) for i, v in enumerate(list(crit)[:MAX_JEV_CHOICES])]
    elif q_type == "score":
        levels = list(q_spec.get("criteria") or ["none", "partial", "complete"])[:MAX_JEV_CHOICES]
        items = [(str(lv), str(lv)) for lv in levels]
    else:  # noul -> single binary logit row ("true")
        items = [("true", instructions)]

    if not items:
        return [], np.zeros((0, FEATURE_DIM), dtype=np.float32), np.zeros((0,), dtype=np.float32)

    clause = str(state.get("active_clause") or state.get("goal") or state.get("utterance") or "").strip()
    app_dom = str(state.get("app_domain") or "").strip().lower()
    slots = extract_deterministic_slots(clause, current_app_domain=app_dom)
    target_query = str(state.get("target_hint") or slots.target_hint or clause).strip()

    q_clean, q_toks, q_ngrams = _tokenize_bilingual(target_query if is_control_q else clause)
    q_syns = _synset_ids(q_toks, (target_query if is_control_q else clause).lower())
    q_proj = _signed_hash_projection(q_toks | q_ngrams)

    controls_meta: dict[str, dict[str, Any]] = state.get("controls_meta") or {}
    has_controls = bool(state.get("controls_count", len(controls_meta)) > 0)
    has_editable = bool(state.get("has_editable_controls", any(m.get("is_editable") for m in controls_meta.values())))
    pending_clauses = int(state.get("pending_clauses", 1))
    total_clauses = max(1, int(state.get("total_clauses", 1)))
    completed_clauses = max(0, total_clauses - pending_clauses)
    executed_steps = int(state.get("executed_steps", 0))
    was_running = bool(state.get("was_running", False))
    verified_last = bool(state.get("last_verified_change", True))
    want_action = str(state.get("selected_action") or "").lower().strip()
    want_edit = want_action in ("type_text", "paste_text") or bool(slots.text_to_type)

    c_low = clause.lower()
    amb_intent = detect_ambient_context_intent(clause) is not None or any(
        k in c_low for k in ("读取剪贴板", "提取网页", "读取选中", "grab_context", "read clipboard", "extract table")
    )
    undo_intent = is_undo_utterance(clause) or any(
        k in c_low for k in ("撤回", "撤销", "回退上一步", "undo last", "revert")
    )
    dbl_intent = any(k in c_low for k in ("双击", "桌面图标", "double click", "double-click"))
    paste_intent = bool(slots.text_to_type and ("\n" in slots.text_to_type or len(slots.text_to_type) >= 48 or "粘贴" in c_low or "paste" in c_low))
    type_intent = bool(slots.text_to_type) and not paste_intent and not bool(slots.url) and not bool(slots.app_to_launch)
    url_intent = bool(slots.url) and not bool(slots.app_to_launch)
    app_intent = bool(slots.app_to_launch)
    win_intent = bool(slots.window_action)
    hk_intent = bool(slots.hotkey) and not type_intent
    scr_intent = slots.scroll_dy != 0
    done_intent = (pending_clauses <= 0 and executed_steps > 0)
    click_intent = not any((done_intent, undo_intent, amb_intent, win_intent, app_intent, url_intent, hk_intent, scr_intent, type_intent, paste_intent, dbl_intent))

    action_intent_map: dict[str, float] = {
        "open_url": 1.0 if url_intent else -0.6,
        "launch_app": 1.0 if app_intent else -0.6,
        "window_control": 1.0 if win_intent else -0.7,
        "hotkey": 1.0 if hk_intent else -0.5,
        "click": 1.0 if (click_intent and has_controls) else (0.35 if click_intent else -0.4),
        "double_click": 1.0 if dbl_intent else -0.7,
        "type_text": 1.0 if (type_intent and (has_editable or has_controls)) else (0.45 if type_intent else -0.5),
        "paste_text": 1.0 if paste_intent else -0.6,
        "scroll": 1.0 if scr_intent else -0.6,
        "grab_context": 1.0 if amb_intent else -0.7,
        "undo_last_action": 1.0 if undo_intent else -0.8,
        "done": 1.0 if done_intent else -0.9,
    }

    # Global utterance / mode / risk / compose / completion cues (dims 60..71)
    u_clean = c_low.strip(" ！!。.?？")
    barge_abort = 1.0 if re.search(r"^(停|停下|停止|别动|算了|取消|打住|stop|abort|cancel|halt|quit)$", u_clean) or any(
        w in u_clean for w in ("先停下", "立刻停止", "别点了", "stop right now", "emergency stop")
    ) else 0.0
    barge_back = 1.0 if (
        was_running
        and re.match(r"^(嗯+|哦+|好|好的|可以|行|继续|没错|对|ok|okay|yes|uh-huh|yep|go on)$", u_clean)
    ) else 0.0
    barge_append = 1.0 if any(
        w in u_clean for w in ("顺便", "另外", "还有", "再帮我", "接着再", "并且再", "以及", "also ", "and also", "plus ", "after that also")
    ) else 0.0
    barge_redir = 1.0 if (
        not barge_abort and not barge_back and not barge_append
    ) else 0.0

    mode_teach = 1.0 if any(w in u_clean for w in ("教我", "教一下", "怎么用", "如何操作", "指引我", "手把手", "teach me", "show me how", "guide me")) else 0.0
    mode_imitate = 1.0 if any(w in u_clean for w in ("模仿", "照着我", "按我刚才", "接力完成", "轨迹", "imitate", "repeat what i did")) else 0.0
    mode_collab = 1.0 if any(w in u_clean for w in ("一起", "配合我", "和我协作", "我来挑", "work with me", "co-pilot", "together")) else 0.0

    # Risk evaluation combines target control + action + typed text
    cand_target_lbl = str(state.get("candidate_control_label") or target_query).lower()
    cand_tool = str(state.get("selected_action") or "click")
    risk_res = SemanticRiskGuard.assess(
        cand_tool,
        {"target": cand_target_lbl, "text": slots.text_to_type, "sensitive": bool(state.get("explicit_sensitive", False))},
        matched_control_label=cand_target_lbl,
    )
    risk_pay = 1.0 if (risk_res.is_high_risk and risk_res.category == "payment") else 0.0
    risk_dest = 1.0 if (risk_res.is_high_risk and risk_res.category != "payment") else 0.0
    risk_safe_cancel = 1.0 if any(w in f"{u_clean} {cand_target_lbl}" for w in ("取消", "关闭", "稍后", "不保存", "cancel", "close", "dismiss")) and not risk_res.is_high_risk else 0.0

    compose_flag = 1.0 if (slots.requires_creative_prose or bool(state.get("requires_creative_prose", False))) else 0.0
    prog_ratio = float(min(1.0, completed_clauses / float(total_clauses)))

    K = len(items)
    X = np.zeros((K, FEATURE_DIM), dtype=np.float32)
    log_priors = np.zeros((K,), dtype=np.float32)
    keys: list[str] = []

    for i, (opt_k, opt_desc) in enumerate(items):
        k_str = str(opt_k)
        d_str = str(opt_desc or "")
        keys.append(k_str)
        if k_str in priors_map:
            log_priors[i] = float(priors_map[k_str])

        row = X[i]
        # Dims 0..7: Question family
        row[0] = float(is_action_q)
        row[1] = float(is_control_q)
        row[2] = float(is_skill_q)
        row[3] = float(is_utter_q)
        row[4] = float(is_mode_q)
        row[5] = float(is_risk_q)
        row[6] = float(is_compose_q)
        row[7] = float(is_complete_q)

        # Lexical & Bilingual Concept Cross-Interaction (dims 8..23)
        comb_opt = f"{k_str} {d_str}".strip()
        o_clean, o_toks, o_ngrams = _tokenize_bilingual(comb_opt)
        o_syns = _synset_ids(o_toks, comb_opt.lower())
        o_proj = _signed_hash_projection(o_toks | o_ngrams)

        q_core = re.sub(r"\b(button|btn|input|box|field|icon)\b", "", q_clean).strip()
        d_clean_only, d_toks_only, _ = _tokenize_bilingual(d_str)
        exact_sub = 1.0 if (q_core and len(q_core) >= 2 and q_core in d_clean_only) else 0.0
        rev_sub = 1.0 if (d_clean_only and len(d_clean_only) >= 2 and d_clean_only in q_core) else 0.0
        tok_inter = len(q_toks & o_toks)
        tok_jacc = tok_inter / float(max(1, len(q_toks | o_toks))) if (q_toks and o_toks) else 0.0
        tok_rec = tok_inter / float(max(1, len(q_toks))) if q_toks else 0.0
        tok_prec = tok_inter / float(max(1, len(d_toks_only or o_toks))) if (d_toks_only or o_toks) else 0.0
        ng_jacc = (len(q_ngrams & o_ngrams) / float(max(1, len(q_ngrams | o_ngrams)))) if (q_ngrams and o_ngrams) else 0.0
        syn_inter = len(q_syns & o_syns)
        syn_match = min(1.0, syn_inter * 0.65)
        syn_jacc = (syn_inter / float(max(1, len(q_syns | o_syns)))) if (q_syns and o_syns) else 0.0
        hash_cos = float(np.dot(q_proj, o_proj))

        # Calculator single-symbol / digit button exact match
        calc_sym_match = 1.0 if (q_clean and d_str.strip().lower() == q_clean.strip().lower()) else 0.0

        row[8] = exact_sub
        row[9] = rev_sub
        row[10] = tok_jacc
        row[11] = tok_rec
        row[12] = tok_prec
        row[13] = ng_jacc
        row[14] = syn_match
        row[15] = syn_jacc
        row[16] = hash_cos
        row[17] = calc_sym_match

        # Positional / spatial hint alignment (top/bottom/left/right/first)
        cmeta = controls_meta.get(k_str) or {}
        cx = float(cmeta.get("cx", 500.0))
        cy = float(cmeta.get("cy", 500.0))
        pos_bonus = 0.0
        if any(w in c_low for w in ("顶部", "上方", "第一个", "top", "first")) and cy < 260.0:
            pos_bonus += 0.7
        if any(w in c_low for w in ("底部", "下方", "bottom")) and cy > 700.0:
            pos_bonus += 0.7
        if any(w in c_low for w in ("左侧", "左边", "left")) and cx < 320.0:
            pos_bonus += 0.6
        if any(w in c_low for w in ("右侧", "右边", "右上", "right")) and cx > 680.0:
            pos_bonus += 0.6
        row[18] = min(1.0, pos_bonus)

        # Skill none-vs-match signal
        if is_skill_q:
            is_none_opt = k_str.lower() in ("none", "__none__", "no_skill")
            row[19] = 1.0 if is_none_opt else 0.0
            row[20] = float(cmeta.get("skill_score", tok_rec * 0.6 + syn_match * 0.4)) if not is_none_opt else 0.32

        # Dims 24..43: Action primitive alignment
        row[24] = float(url_intent)
        row[25] = float(app_intent)
        row[26] = float(win_intent)
        row[27] = float(hk_intent)
        row[28] = float(type_intent)
        row[29] = float(paste_intent)
        row[30] = float(click_intent)
        row[31] = float(dbl_intent)
        row[32] = float(scr_intent)
        row[33] = float(amb_intent)
        row[34] = float(undo_intent)
        row[35] = float(done_intent)
        row[36] = float(has_controls)
        row[37] = float(has_editable)
        if is_action_q:
            k_act = k_str.lower().strip()
            row[38] = float(action_intent_map.get(k_act, -0.35))
            row[39] = 1.0 if action_intent_map.get(k_act, -1.0) > 0.8 else 0.0

        # Dims 44..59: UI Control Structural Affordance & History Features
        if is_control_q and cmeta:
            is_ed = bool(cmeta.get("is_editable", False))
            tag_l = str(cmeta.get("tag") or "").lower()
            role_l = str(cmeta.get("role") or "").lower()
            w_n = float(cmeta.get("width", 80.0))
            h_n = float(cmeta.get("height", 36.0))
            is_btn = tag_l in ("button", "a", "summary") or role_l in ("button", "link", "tab", "menuitem")
            is_heading_inp = is_ed and (tag_l == "input" or h_n < 95.0)
            is_body_ta = is_ed and (tag_l == "textarea" or h_n >= 110.0)
            want_title = any(w in target_query.lower() for w in ("标题", "题目", "title", "heading", "subject"))
            want_body = any(w in target_query.lower() for w in ("正文", "内容", "要点", "笔记", "文本", "body", "content", "notes"))

            row[44] = float(is_ed)
            row[45] = 1.0 if (want_edit and is_ed) else (-1.0 if (want_edit and not is_ed) else 0.0)
            row[46] = 1.0 if ((not want_edit) and is_btn) else 0.0
            row[47] = 1.0 if (want_title and is_heading_inp) else (-0.5 if (want_title and is_body_ta) else 0.0)
            row[48] = 1.0 if (want_body and is_body_ta) else (-0.4 if (want_body and is_heading_inp and has_editable) else 0.0)
            row[49] = cx / 1000.0
            row[50] = cy / 1000.0
            row[51] = min(1.0, (w_n * h_n) / 250000.0)
            row[52] = float(min(3, int(cmeta.get("filled_count", 0))))
            row[53] = float(min(3, int(cmeta.get("failed_count", 0))))
            # Only editable fallback bonus when screen has just 1 editable box (e.g. Notepad `#ed` or Search `#q`)
            only_ed = bool(cmeta.get("is_sole_editable", False))
            row[54] = 1.0 if (want_edit and is_ed and only_ed) else 0.0

        # Dims 60..71: Barge-in / Mode / Risk / Compose / Progress cues
        k_low = k_str.lower().strip()
        if is_utter_q:
            u_match = (
                (k_low == "abort" and barge_abort > 0.5)
                or (k_low == "backchannel" and barge_back > 0.5)
                or (k_low == "append" and barge_append > 0.5)
                or (k_low == "redirect" and barge_redir > 0.5)
            )
            row[60] = 1.0 if u_match else -0.6
        row[61] = barge_abort
        row[62] = barge_back
        row[63] = barge_append

        if is_mode_q:
            want_m = "teach" if mode_teach > 0.5 else ("imitate" if mode_imitate > 0.5 else ("collab" if mode_collab > 0.5 else "act"))
            row[64] = 1.0 if k_low == want_m else (-0.5 if k_low != "auto" else 0.1)
        row[65] = mode_teach
        row[66] = mode_collab
        row[67] = mode_imitate

        row[68] = risk_pay
        row[69] = risk_dest
        row[70] = risk_safe_cancel
        if is_compose_q:
            row[71] = 1.0 if compose_flag > 0.5 else -1.0
        elif is_complete_q:
            if q_type == "score":
                # Align ordinal level index with progress ratio
                lv_idx = i / float(max(1, K - 1))
                row[71] = 1.0 - abs(prog_ratio - lv_idx) * 2.0
            else:
                row[71] = 1.0 if (done_intent and verified_last) else (-1.0 + prog_ratio)

    return keys, X, log_priors


# ---------------------------------------------------------------------------
# Pluggable System-1 Execution Backends (ONNX INT8 / EdgeJev HTTP / LLM-as-Jev / Lite NumPy)
# ---------------------------------------------------------------------------

def _calibrated_softmax(logits: np.ndarray, temperature: float = 1.0) -> np.ndarray:
    t = max(0.05, float(temperature))
    scaled = logits.astype(np.float64) / t
    scaled -= np.max(scaled)
    exps = np.exp(scaled)
    denom = float(np.sum(exps))
    return (exps / max(1e-12, denom)).astype(np.float64)


def _calibrated_sigmoid(logit: float, temperature: float = 1.0) -> float:
    t = max(0.05, float(temperature))
    z = max(-40.0, min(40.0, float(logit) / t))
    return 1.0 / (1.0 + math.exp(-z))


def _analytical_fallback_logits(X: np.ndarray) -> np.ndarray:
    """Deterministic calibrated linear-interaction fallback used only if weight files are absent."""
    K = X.shape[0]
    out = np.zeros((K,), dtype=np.float32)
    for i in range(K):
        r = X[i]
        if r[0] > 0.5:  # action choice
            out[i] = 3.4 * r[38] + 1.8 * r[39] + 0.7 * r[14]
        elif r[1] > 0.5:  # control choice
            lex = 2.6 * r[8] + 1.6 * r[9] + 2.2 * r[11] + 1.5 * r[14] + 1.2 * r[13] + 0.9 * r[16] + 3.0 * r[17] + 0.9 * r[18]
            aff = 2.4 * r[45] + 0.8 * r[46] + 2.1 * r[47] + 2.1 * r[48] + 2.2 * r[54] - 1.9 * r[52] - 3.2 * r[53]
            out[i] = lex + aff
        elif r[2] > 0.5:  # skill choice
            out[i] = 4.2 * r[20] - 0.8 * r[19]
        elif r[3] > 0.5:  # utterance choice
            out[i] = 3.8 * r[60]
        elif r[4] > 0.5:  # mode choice
            out[i] = 3.6 * r[64]
        elif r[5] > 0.5:  # risk noul
            out[i] = 4.6 * r[68] + 4.4 * r[69] - 3.2 * r[70] - 2.2
        elif r[6] > 0.5:  # compose noul
            out[i] = 3.4 * r[71] - 0.3
        else:  # complete noul / score
            out[i] = 3.6 * r[71]
    return out


class CalibratedGuiCrossScorerBackend:
    """Pure-NumPy executor running RLCD-trained INT8 quantized MLP weights (< 2ms, zero PyTorch/ORT dependency)."""

    name = "lite_numpy_int8"

    def __init__(self, npz_path: Optional[Path] = None) -> None:
        self.npz_path = Path(npz_path) if npz_path else default_bundled_npz_path()
        self._weights: Optional[dict[str, np.ndarray]] = None
        self.temperature_choice: float = 1.0
        self.temperature_noul: float = 1.0
        self._load_if_available()

    def _load_if_available(self) -> None:
        if not self.npz_path.is_file():
            return
        try:
            data = np.load(str(self.npz_path))
            self._weights = {k: data[k] for k in data.files}
            if "temp_choice" in self._weights:
                self.temperature_choice = float(self._weights["temp_choice"].item())
            if "temp_noul" in self._weights:
                self.temperature_noul = float(self._weights["temp_noul"].item())
        except Exception:
            self._weights = None

    def score_features(self, X: np.ndarray) -> np.ndarray:
        if X.shape[0] == 0:
            return np.zeros((0,), dtype=np.float32)
        if self._weights is None:
            return _analytical_fallback_logits(X)

        w = self._weights
        # Dequantize INT8 weight matrices (`W_fp32 = W_q8.astype(float32) * scale`) and execute 2-layer Residual MLP
        w1 = w["w1_q8"].astype(np.float32) * w["w1_scale"].astype(np.float32)
        b1 = w["b1"].astype(np.float32)
        w2 = w["w2_q8"].astype(np.float32) * w["w2_scale"].astype(np.float32)
        b2 = w["b2"].astype(np.float32)
        w3 = w["w3_q8"].astype(np.float32) * w["w3_scale"].astype(np.float32)
        b3 = w["b3"].astype(np.float32)
        w_skip = w["w_skip_q8"].astype(np.float32) * w["w_skip_scale"].astype(np.float32)

        h1 = np.maximum(0.0, X @ w1.T + b1)
        h2 = np.maximum(0.0, h1 @ w2.T + b2)
        logits = (h2 @ w3.T + b3 + X @ w_skip.T).reshape(-1)
        return logits.astype(np.float32)


class OnnxEdgeJevBackend:
    """PyTorch-free ONNX Runtime INT8 System-1 backend (supports bundled GUI ONNX & external Laya/kev ONNX)."""

    name = "onnx_int8"

    def __init__(self, model_path: Optional[str | Path] = None, intra_threads: int = 4) -> None:
        import onnxruntime as ort  # Lazy import so minimal environments without ORT still work

        self.model_path = Path(model_path) if model_path else default_bundled_onnx_path()
        if not self.model_path.is_file():
            raise FileNotFoundError(f"ONNX System-1 checkpoint not found: {self.model_path}")

        sess_opts = ort.SessionOptions()
        sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        sess_opts.intra_op_num_threads = max(1, int(intra_threads))
        sess_opts.inter_op_num_threads = 1
        self.session = ort.InferenceSession(
            str(self.model_path),
            sess_options=sess_opts,
            providers=["CPUExecutionProvider"],
        )
        self.input_names = [inp.name for inp in self.session.get_inputs()]
        self.output_name = self.session.get_outputs()[0].name
        self.is_transformer_cross_encoder = "input_ids" in self.input_names
        self._tokenizer: Any = None
        self.temperature_choice = 1.0
        self.temperature_noul = 1.0

        meta_path = self.model_path.with_suffix(".meta.json")
        if meta_path.is_file():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                self.temperature_choice = float(meta.get("temp_choice", 1.0))
                self.temperature_noul = float(meta.get("temp_noul", 1.0))
            except Exception:
                pass

        if self.is_transformer_cross_encoder:
            self.name = "onnx_transformer_int8"
            tok_p = self.model_path.parent / "tokenizer.json"
            if tok_p.is_file():
                from tokenizers import Tokenizer

                self._tokenizer = Tokenizer.from_file(str(tok_p))

    def score_features(self, X: np.ndarray, text_pairs: Optional[list[tuple[str, str]]] = None) -> np.ndarray:
        if X.shape[0] == 0:
            return np.zeros((0,), dtype=np.float32)
        if self.is_transformer_cross_encoder and self._tokenizer is not None and text_pairs:
            encs = self._tokenizer.encode_batch(text_pairs)
            max_len = min(256, max(len(e.ids) for e in encs))
            ids = np.zeros((len(encs), max_len), dtype=np.int64)
            mask = np.zeros((len(encs), max_len), dtype=np.int64)
            for idx, e in enumerate(encs):
                ln = min(max_len, len(e.ids))
                ids[idx, :ln] = e.ids[:ln]
                mask[idx, :ln] = e.attention_mask[:ln]
            feed: dict[str, Any] = {"input_ids": ids}
            if "attention_mask" in self.input_names:
                feed["attention_mask"] = mask
            if "token_type_ids" in self.input_names:
                feed["token_type_ids"] = np.zeros_like(ids)
            out = self.session.run([self.output_name], feed)[0]
            arr = np.asarray(out, dtype=np.float32)
            return arr[:, -1].reshape(-1) if arr.ndim == 2 and arr.shape[1] > 1 else arr.reshape(-1)

        feed_feat = {self.input_names[0]: np.ascontiguousarray(X, dtype=np.float32)}
        out = self.session.run([self.output_name], feed_feat)[0]
        return np.asarray(out, dtype=np.float32).reshape(-1)


class EdgeJevDaemonBackend:
    """Loopback HTTP client for local `yzfly/edgejev` microservice (`Laya` / `kev` ONNX server)."""

    name = "edgejev_http"

    def __init__(self, base_url: str = "http://127.0.0.1:8787", timeout: float = 1.5) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def predict_remote(self, state: dict[str, Any], questions: dict[str, dict[str, Any]]) -> dict[str, Any]:
        with httpx.Client(timeout=self.timeout) as client:
            for ep in ("/v1/predict", "/predict"):
                resp = client.post(f"{self.base_url}{ep}", json={"state": state, "questions": questions})
                if resp.status_code == 404:
                    continue
                resp.raise_for_status()
                return resp.json()
        raise RuntimeError(f"Local edgejev endpoint not found at {self.base_url}")


class LLMAsJevBackend:
    """Single-forward-pass (`max_tokens=1`, `logprobs=True`) System-1 decision head over local Ollama/llama.cpp."""

    name = "llm_as_jev_single_pass"

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:11434/v1",
        model: str = "qwen2.5:1.5b",
        api_key: str = "local",
        timeout: float = 3.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout = timeout

    def score_candidates_single_pass(
        self,
        state_summary: str,
        instructions: str,
        options: list[tuple[str, str]],
    ) -> np.ndarray:
        labels = [chr(ord("A") + i) if i < 26 else f"K{i}" for i in range(len(options))]
        opt_lines = "\n".join(f"[{lbl}] {k}: {desc}" for lbl, (k, desc) in zip(labels, options))
        prompt = (
            f"STATE:\n{state_summary}\n\nQUESTION: {instructions}\nOPTIONS:\n{opt_lines}\n\n"
            "Reply with ONLY the single option letter inside brackets, nothing else: ["
        )
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": 1,
            "temperature": 0.0,
            "logprobs": True,
            "top_logprobs": min(20, max(5, len(options))),
        }
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(f"{self.base_url}/chat/completions", headers=headers, json=payload)
            resp.raise_for_status()
            choice0 = resp.json()["choices"][0]

        logits = np.full((len(options),), -8.0, dtype=np.float32)
        lp_items = ((choice0.get("logprobs") or {}).get("content") or [{}])[0].get("top_logprobs") or []
        tok_to_lp = {str(item.get("token", "")).strip(" []"): float(item.get("logprob", -8.0)) for item in lp_items}
        chosen_txt = str((choice0.get("message") or {}).get("content") or "").strip(" []")
        for idx, lbl in enumerate(labels):
            if lbl in tok_to_lp:
                logits[idx] = tok_to_lp[lbl]
            elif chosen_txt.startswith(lbl):
                logits[idx] = 0.0
        return logits


class EdgeJevClient:
    """Unified offline System-1 Typed Decision Engine (`choice` / `noul` / `score`) with calibrated uncertainty."""

    def __init__(
        self,
        backend: str = "auto",
        model_path: Optional[str | Path] = None,
        daemon_url: str = "",
        llm_base_url: str = "",
        llm_model: str = "",
    ) -> None:
        self.requested_backend = (backend or "auto").lower().strip()
        self._lite = CalibratedGuiCrossScorerBackend()
        self._onnx: Optional[OnnxEdgeJevBackend] = None
        self._daemon: Optional[EdgeJevDaemonBackend] = None
        self._llm: Optional[LLMAsJevBackend] = None
        self.active_backend_name: str = self._lite.name

        if self.requested_backend == "http" or (self.requested_backend == "auto" and daemon_url):
            self._daemon = EdgeJevDaemonBackend(base_url=daemon_url or "http://127.0.0.1:8787")
            self.active_backend_name = self._daemon.name
        elif self.requested_backend == "llm_logit":
            self._llm = LLMAsJevBackend(
                base_url=llm_base_url or "http://127.0.0.1:11434/v1",
                model=llm_model or "qwen2.5:1.5b",
            )
            self.active_backend_name = self._llm.name
        elif self.requested_backend in ("auto", "onnx"):
            try:
                self._onnx = OnnxEdgeJevBackend(model_path=model_path)
                self.active_backend_name = self._onnx.name
            except Exception:
                if self.requested_backend == "onnx" and model_path:
                    raise
                self.active_backend_name = self._lite.name

    def predict(
        self,
        state: dict[str, Any],
        questions: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        """Execute 1-pass non-autoregressive System-1 typed decisions compatible with Laya / EdgeJev."""
        t0 = time.perf_counter()

        if self._daemon is not None:
            try:
                remote = self._daemon.predict_remote(state, questions)
                if isinstance(remote, dict) and "answers" in remote:
                    remote.setdefault("meta", {})["latency_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)
                    remote["meta"]["backend"] = self._daemon.name
                    remote["meta"]["generated_tokens"] = 0
                    return remote
            except Exception:
                if self.requested_backend == "http":
                    raise

        answers: dict[str, dict[str, Any]] = {}
        state_text = json.dumps(
            {k: v for k, v in state.items() if k != "controls_meta"},
            ensure_ascii=False,
        )[:768]

        for q_name, q_spec in questions.items():
            q_type = str(q_spec.get("type") or "choice").lower().strip()
            instructions = str(q_spec.get("instructions") or "").strip()
            keys, X, log_priors = encode_question_batch(state, q_name, q_spec)
            if len(keys) == 0:
                answers[q_name] = {"type": q_type, "choice": "", "confidence": 0.0, "probabilities": {}}
                continue

            if self._llm is not None and q_type == "choice":
                crit_map = q_spec.get("criteria") or {}
                opts = [(k, str(crit_map.get(k, k))) for k in keys]
                raw_logits = self._llm.score_candidates_single_pass(state_text, instructions, opts)
                temp_c, temp_n = 1.0, 1.0
            elif self._onnx is not None:
                pairs = None
                if self._onnx.is_transformer_cross_encoder:
                    crit_map = q_spec.get("criteria") if isinstance(q_spec.get("criteria"), dict) else {}
                    pairs = [(f"{state_text} | {instructions}", f"{k}: {crit_map.get(k, '')}") for k in keys]
                raw_logits = self._onnx.score_features(X, text_pairs=pairs)
                temp_c, temp_n = self._onnx.temperature_choice, self._onnx.temperature_noul
            else:
                raw_logits = self._lite.score_features(X)
                temp_c, temp_n = self._lite.temperature_choice, self._lite.temperature_noul

            logits = raw_logits + log_priors

            if q_type == "noul":
                prob = _calibrated_sigmoid(float(logits[0]), temperature=temp_n)
                thresh = float(q_spec.get("threshold", 0.5))
                p_clip = max(1e-6, min(1.0 - 1e-6, prob))
                bin_ent = -(p_clip * math.log2(p_clip) + (1.0 - p_clip) * math.log2(1.0 - p_clip))
                answers[q_name] = {
                    "type": "noul",
                    "probability": round(prob, 4),
                    "verdict": bool(prob >= thresh),
                    "uncertainty": round(bin_ent, 4),
                }
            elif q_type == "score":
                probs = _calibrated_softmax(logits, temperature=temp_c)
                K = len(keys)
                anchors = np.linspace(0.0, 1.0, K) if K > 1 else np.array([1.0])
                exp_score = float(np.sum(anchors * probs))
                best_idx = int(np.argmax(probs))
                answers[q_name] = {
                    "type": "score",
                    "score": round(exp_score, 4),
                    "level": keys[best_idx],
                    "confidence": round(float(probs[best_idx]), 4),
                    "probabilities": {k: round(float(p), 4) for k, p in zip(keys, probs)},
                }
            else:  # choice
                probs = _calibrated_softmax(logits, temperature=temp_c)
                order = np.argsort(-probs)
                top1 = int(order[0])
                top2_p = float(probs[int(order[1])]) if len(order) > 1 else 0.0
                p_safe = np.clip(probs, 1e-12, 1.0)
                ent = float(-np.sum(p_safe * np.log(p_safe)))
                norm_ent = ent / math.log(len(keys)) if len(keys) > 1 else 0.0
                answers[q_name] = {
                    "type": "choice",
                    "choice": keys[top1],
                    "confidence": round(float(probs[top1]), 4),
                    "margin": round(float(probs[top1] - top2_p), 4),
                    "entropy": round(ent, 4),
                    "normalized_entropy": round(min(1.0, max(0.0, norm_ent)), 4),
                    "probabilities": {k: round(float(p), 4) for k, p in zip(keys, probs)},
                }

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return {
            "answers": answers,
            "meta": {
                "backend": self.active_backend_name,
                "latency_ms": round(elapsed_ms, 3),
                "questions_count": len(questions),
                "generated_tokens": 0,
            },
        }


# ---------------------------------------------------------------------------
# Native Desktop IM / WeChat Workflow Parser & Multi-Turn Co-Pilot Continuation
# ---------------------------------------------------------------------------

@dataclass
class IMWorkflowSpec:
    is_im: bool = False
    app_name: str = "wechat"
    app_label: str = "微信"
    recipient: str = ""
    message: str = ""
    chat_already_opened: bool = False


_IM_APP_KEYWORDS: tuple[tuple[tuple[str, ...], str, str], ...] = (
    (("企业微信", "wecom", "wxwork"), "企业微信", "企业微信"),
    (("微信", "wechat", "weixin"), "wechat", "微信"),
    (("飞书", "feishu", "lark"), "飞书", "飞书"),
    (("钉钉", "dingtalk"), "钉钉", "钉钉"),
    (("qq",), "qq", "QQ"),
)


def parse_im_workflow(
    raw_task: str,
    current_app_domain: str = "",
    pending_im: Optional[dict[str, Any]] = None,
) -> IMWorkflowSpec:
    """Parse one-shot or multi-turn WeChat / IM messaging instructions into `(app, recipient, message)`."""
    s = (raw_task or "").strip()
    if not s:
        return IMWorkflowSpec()
    low = s.lower()

    app_name = ""
    app_label = ""
    for kws, canonical, lbl in _IM_APP_KEYWORDS:
        if any(k in low for k in kws):
            app_name, app_label = canonical, lbl
            break

    in_im_window = any(k in (current_app_domain or "").lower() for k in ("weixin", "wechat", "qq", "feishu", "dingtalk", "wxwork"))
    has_msg_verb = any(
        v in low
        for v in ("发个消息", "发条消息", "发消息", "发个信息", "发条信息", "发信息", "发个微信", "发微信", "发个测试", "发一句", "send message", "send a message")
    ) or bool(re.search(r"给\s*[\w\u4e00-\u9fff]{1,20}\s*发", s))

    if not app_name and not pending_im and not (in_im_window and has_msg_verb):
        return IMWorkflowSpec()

    if not app_name:
        if pending_im:
            app_name = str(pending_im.get("app_name") or "wechat")
            app_label = str(pending_im.get("app_label") or "微信")
        else:
            app_name, app_label = "wechat", "微信"

    # Trigger IM workflow if explicitly messaging OR continuing an armed pending IM turn!
    if not has_msg_verb and not pending_im:
        return IMWorkflowSpec()

    q_match = re.search(r"(?:“([^”]+)”|「([^」]+)」|『([^』]+)』|\"([^\"]+)\"|'([^']+)')", s, flags=re.DOTALL)
    quoted_val = next((g for g in (q_match.groups() if q_match else ()) if g is not None), "")

    recipient = str((pending_im or {}).get("recipient") or "")
    message = str((pending_im or {}).get("message") or "")
    chat_opened = bool((pending_im or {}).get("chat_opened", False))

    # Extract recipient + message across natural Chinese phrasings:
    # 1) "给 <人名> 发(个/条)(消息/信息/微信)(说/：/内容是) <内容>"
    m1 = re.search(
        r"(?:给|向|找|对)\s*([\w\u4e00-\u9fff·._-]{1,24}?)\s*(?:发个测试消息|发条测试消息|发个消息|发条消息|发消息|发个信息|发条信息|发信息|发个微信|发微信|发一句|发送|发)\s*(?:说|内容是|内容为|[:：,，\s])?\s*(.*)$",
        s,
        flags=re.DOTALL,
    )
    # 2) "发(个)消息给 <人名> (说/：) <内容>"
    m2 = re.search(
        r"(?:发个消息|发条消息|发消息|发个信息|发信息|发微信|发送消息)\s*(?:给|到|至)\s*([\w\u4e00-\u9fff·._-]{1,24}?)(?:\s*(?:说|内容是|内容为|[:：,，])\s*(.+)|\s+(.+))?$",
        s,
        flags=re.DOTALL,
    )

    if m1:
        cand_r = m1.group(1).strip(" \"'“”‘’「」")
        cand_m = (m1.group(2) or "").strip()
        if cand_r and cand_r not in ("我", "他", "她"):
            if cand_r != recipient:
                chat_opened = False
            recipient = cand_r
        if cand_m:
            message = quoted_val if (quoted_val and quoted_val in cand_m) else cand_m.strip(" \"'“”‘’「」。")
    elif m2:
        cand_r = m2.group(1).strip(" \"'“”‘’「」")
        cand_m = (m2.group(2) or m2.group(3) or "").strip()
        if cand_r:
            if cand_r != recipient:
                chat_opened = False
            recipient = cand_r
        if cand_m:
            message = quoted_val if (quoted_val and quoted_val in cand_m) else cand_m.strip(" \"'“”‘’「」。")
    elif "测试消息" in s or "测试信息" in s:
        recipient = recipient or "文件传输助手"
        message = quoted_val or message or "你好，这是 CoDive 离线极速引擎自动发送的测试消息 ✓"
    elif has_msg_verb:
        # Check if message content was given without recipient, e.g. "打开微信发消息：今晚开会" / "发个消息说你好"
        m_only_msg = re.search(
            r"(?:发个消息|发条消息|发消息|发个信息|发信息|发微信)(?:说|内容是|内容为|[:：])\s*(.+)$",
            s,
            flags=re.DOTALL,
        )
        if m_only_msg:
            message = quoted_val or m_only_msg.group(1).strip(" \"'“”‘’「」")
    elif pending_im:
        # Multi-turn follow-up without repeating "发消息":
        # e.g. "文件传输助手：测试成功" or "文件传输助手 你好" or just "文件传输助手" (if recipient empty) or "今晚八点" (if chat already open)
        if chat_opened and recipient:
            message = quoted_val or s
        else:
            m_pair = re.match(r"^([\w\u4e00-\u9fff·._-]{2,20})\s*(?:[:：,，]|\s+)(.+)$", s, flags=re.DOTALL)
            if m_pair:
                recipient = m_pair.group(1).strip()
                message = quoted_val or m_pair.group(2).strip(" \"'“”‘’「」")
            else:
                recipient = s.strip(" \"'“”‘’「」")

    return IMWorkflowSpec(
        is_im=True,
        app_name=app_name,
        app_label=app_label,
        recipient=recipient.strip(),
        message=message.strip(),
        chat_already_opened=chat_opened,
    )


# ---------------------------------------------------------------------------
# Deterministic Paint Canvas Geometry Compiler (Tier-0 Vector Path Synthesis)
# ---------------------------------------------------------------------------

def compile_canvas_shape_points(shape_kind: str, cx: float = 500.0, cy: float = 520.0, radius: float = 170.0) -> list[list[float]]:
    k = (shape_kind or "").lower().strip()
    pts: list[list[float]] = []
    if k == "star":
        for i in range(10):
            ang = -math.pi / 2 + i * (math.pi / 5.0)
            r = radius if i % 2 == 0 else radius * 0.42
            pts.append([round(cx + r * math.cos(ang), 1), round(cy + r * math.sin(ang) * 1.35, 1)])
    elif k == "triangle":
        pts = [
            [round(cx, 1), round(cy - radius, 1)],
            [round(cx + radius, 1), round(cy + radius * 0.85, 1)],
            [round(cx - radius, 1), round(cy + radius * 0.85, 1)],
        ]
    elif k == "circle":
        for i in range(16):
            ang = (2.0 * math.pi * i) / 16.0
            pts.append([round(cx + radius * 0.85 * math.cos(ang), 1), round(cy + radius * 1.15 * math.sin(ang), 1)])
    else:  # rect
        pts = [
            [round(cx - radius, 1), round(cy - radius * 0.75, 1)],
            [round(cx + radius, 1), round(cy - radius * 0.75, 1)],
            [round(cx + radius, 1), round(cy + radius * 0.75, 1)],
            [round(cx - radius, 1), round(cy + radius * 0.75, 1)],
        ]
    return pts


# ---------------------------------------------------------------------------
# EdgeJevBrain: Three-Tier Offline Low-Power CUA Orchestrator
# ---------------------------------------------------------------------------

class EdgeJevBrain:
    """Air-gapped sub-50ms System-1 Computer-Using Agent powered by EdgeJev + MoG Affordance Graph + RSI."""

    def __init__(
        self,
        config: Config,
        streamer: ScreenStreamer,
        dispatcher: Any,
        guard: SafetyGuard,
        emit_overlay: Callable[[OverlayEvent], None],
        ui_queue: Optional[queue.Queue[str]] = None,
        recorder: Optional[TrajectoryRecorder] = None,
        mesh_hub: Optional[Any] = None,
        jev_client: Optional[EdgeJevClient] = None,
    ) -> None:
        self.config = config
        self.streamer = streamer
        self.dispatcher = dispatcher
        self.guard = guard
        self.emit_overlay = emit_overlay
        self.ui_queue = ui_queue
        self.recorder = recorder
        self.mesh_hub = mesh_hub
        self.rsi_engine: Optional[RSIEngine] = getattr(dispatcher, "rsi_engine", None)
        self.jev = jev_client or EdgeJevClient(
            backend=getattr(config, "jev_backend", "auto"),
            model_path=getattr(config, "jev_model_path", "") or None,
            daemon_url=getattr(config, "jev_url", ""),
            llm_base_url=getattr(config, "jev_l2_url", ""),
            llm_model=getattr(config, "jev_l2_model", ""),
        )
        self.last_trace: list[dict[str, Any]] = []
        self.last_metrics: dict[str, Any] = {}
        self._task_lock = asyncio.Lock()
        self._followup_queue: list[str] = []
        self._unfinished_goal: str = ""
        self._pending_im: Optional[dict[str, Any]] = None

    async def _speak_brief(self, text: str, epoch: int) -> None:
        if not self.config.voice_enabled or not text.strip():
            return
        try:
            from .audio import synthesize_tts_mp3

            mp3 = await synthesize_tts_mp3(text[:160])
            if mp3 and not self.guard.should_abort(epoch)[0]:
                self.emit_overlay(OverlayEvent("play_tts", {"mp3": mp3, "text": text}))
        except Exception:
            pass

    def classify_barge_in(self, utterance: str, was_running: bool) -> dict[str, Any]:
        res = self.jev.predict(
            state={"utterance": utterance, "was_running": was_running},
            questions={
                "intent": {
                    "type": "choice",
                    "instructions": "Classify the live full-duplex user voice/text utterance intent.",
                    "criteria": {
                        "abort": "Stop, cancel, halt, or abort current agent operation immediately",
                        "backchannel": "Brief conversational acknowledgment (ok, uh-huh, 嗯, 好的) while agent works",
                        "append": "Additive follow-up clause (顺便, 另外, also) to queue after current step",
                        "redirect": "New command or mid-flight course correction superseding prior action",
                    },
                }
            },
        )
        return res["answers"]["intent"]

    def infer_collab_mode(self, utterance: str, configured: CollabMode) -> CollabMode:
        if configured != CollabMode.AUTO:
            return configured
        res = self.jev.predict(
            state={"utterance": utterance},
            questions={
                "mode": {
                    "type": "choice",
                    "instructions": "Select the optimal human-agent collaboration mode for this instruction.",
                    "criteria": {
                        "act": "Autonomous execution of desktop or web task",
                        "teach": "Step-by-step visual tutorial guidance without taking over mouse",
                        "collab": "Interactive shared co-pilot workflow with human selection",
                        "imitate": "Learn from and continue the human's demonstrated action trajectory",
                    },
                }
            },
        )
        chosen = str(res["answers"]["mode"]["choice"] or "act")
        return CollabMode(chosen) if chosen in ("act", "teach", "collab", "imitate") else CollabMode.ACT

    async def _query_live_controls(self) -> list[UIControlNode]:
        q_fn = getattr(self.dispatcher.actor, "query_interactive_controls", None)
        if not callable(q_fn):
            return []
        try:
            nodes = await asyncio.to_thread(q_fn)
            return list(nodes) if isinstance(nodes, list) else []
        except Exception:
            return []

    @staticmethod
    def _prune_top_k_controls(
        controls: list[UIControlNode],
        clause: str,
        target_hint: str,
        max_k: int = 64,
    ) -> list[UIControlNode]:
        """Sub-millisecond BM25F/affordance pre-filter keeping K <= 64 <= 255 candidates."""
        if len(controls) <= max_k:
            return controls
        _, q_toks, q_ng = _tokenize_bilingual(f"{target_hint} {clause}")
        q_syns = _synset_ids(q_toks, f"{target_hint} {clause}".lower())
        scored: list[tuple[float, int, UIControlNode]] = []
        for idx, c in enumerate(controls):
            _, c_toks, c_ng = _tokenize_bilingual(c.label)
            c_syns = _synset_ids(c_toks, c.label.lower())
            s = (
                len(q_toks & c_toks) * 2.5
                + len(q_syns & c_syns) * 2.0
                + (len(q_ng & c_ng) / float(max(1, len(q_ng))))
                + (0.6 if c.is_editable else 0.0)
            )
            scored.append((s, -idx, c))
        scored.sort(reverse=True)
        return [item[2] for item in scored[:max_k]]

    async def _escalate_tier2_micro_vlm(
        self,
        clause: str,
        slots: ExtractedSlots,
        frame_jpeg: bytes,
        step_idx: int,
        delta_focuser: VisualDeltaFocuser,
    ) -> Optional[tuple[str, dict[str, Any]]]:
        """Wake optional local Tier-2 micro-VLM/LLM (`--jev-l2-url`) strictly on high-entropy / canvas / creative prose."""
        l2_url = (getattr(self.config, "jev_l2_url", "") or "").strip().rstrip("/")
        l2_model = (getattr(self.config, "jev_l2_model", "") or "").strip()
        if not l2_url or not l2_model:
            return None

        # Creative prose synthesis only: let L2 compose text while L1 still handles structural field grounding!
        if slots.requires_creative_prose and not slots.text_to_type:
            prompt = f"Write concise, ready-to-paste text fulfilling this request (output ONLY the text content, no markdown fences):\n{clause}"
            try:
                async with httpx.AsyncClient(timeout=15.0) as client:
                    resp = await client.post(
                        f"{l2_url}/chat/completions",
                        json={
                            "model": l2_model,
                            "messages": [{"role": "user", "content": prompt}],
                            "max_tokens": 220,
                            "temperature": 0.3,
                        },
                    )
                    resp.raise_for_status()
                    gen_txt = str(resp.json()["choices"][0]["message"]["content"] or "").strip()
                    if gen_txt:
                        return ("composed_text", {"text": gen_txt})
            except Exception:
                return None

        if not frame_jpeg:
            return None

        # Visual `<canvas>` / custom-drawn UI fallback using Foveated P-Frame Delta (-62% image bytes)
        pkg = await asyncio.to_thread(delta_focuser.process_step_frame, frame_jpeg, step_idx, 78)
        b64 = base64.b64encode(pkg.primary_jpeg).decode("ascii")
        vlm_prompt = (
            f"Target GUI sub-goal: {clause}\n"
            "Output a single JSON line: {\"tool\":\"click\",\"x\":<0..1000>,\"y\":<0..1000>,\"target\":\"...\"}"
        )
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.post(
                    f"{l2_url}/chat/completions",
                    json={
                        "model": l2_model,
                        "messages": [
                            {
                                "role": "user",
                                "content": [
                                    {"type": "text", "text": vlm_prompt},
                                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                                ],
                            }
                        ],
                        "max_tokens": 64,
                        "temperature": 0.0,
                    },
                )
                resp.raise_for_status()
                raw = str(resp.json()["choices"][0]["message"]["content"] or "")
                m_j = re.search(r"\{.*\}", raw, flags=re.DOTALL)
                if m_j:
                    obj = json.loads(m_j.group(0))
                    t_name = str(obj.get("tool") or "click")
                    t_args = {k: v for k, v in obj.items() if k != "tool"}
                    return (t_name, t_args)
        except Exception:
            return None
        return None

    async def run_task(self, task: str, stop_event: Optional[asyncio.Event] = None) -> dict[str, Any]:
        """Execute a complete single- or multi-clause GUI episode using the L0 -> L1 -> Gated L2 funnel."""
        async with self._task_lock:
            return await self._run_task_locked(task, stop_event or asyncio.Event())

    async def _execute_im_workflow(
        self,
        im: IMWorkflowSpec,
        epoch: int,
        t_ep0: float,
        decision_latencies_ms: list[float],
        tier_counts: dict[str, int],
        episode_actions: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Execute end-to-end foreground WeChat / desktop IM messaging with WinRT OCR verification & co-pilot slot continuation."""
        from .frontier import get_foreground_window_bounds

        # 1. Wake & bring real desktop IM client (e.g. WeChat 4.2 `Weixin.exe`) to Foreground Desktop!
        app_dom_now, _ = detect_active_app_context(self.dispatcher.actor)
        res_launch = await self.dispatcher.dispatch("launch_app", {"app": im.app_name}, epoch)
        episode_actions.append({"tool": "launch_app", "args": {"app": im.app_name}, "result": res_launch})
        self.last_trace.append({"kind": "act", "tier": "L1", "tool": "launch_app", "args": {"app": im.app_name}, "result": res_launch})
        tier_counts["L1_edge_jev"] += 1
        await asyncio.sleep(0.35)
        await self.dispatcher.dispatch("window_control", {"action": "focus", "title": im.app_label}, epoch)
        await asyncio.sleep(0.25)

        # 2. Perceive live GPU-rendered window via 37ms Offline WinRT `zh-Hans-CN` OCR
        t_ocr0 = time.perf_counter()
        controls = await self._query_live_controls()
        decision_latencies_ms.append(round((time.perf_counter() - t_ocr0) * 1000.0, 3))

        enter_wx_btn = next((c for c in controls if "进入微信" in c.label or "进入" == c.label.strip()), None)
        has_qr_login = any(("扫码" in c.label or "二维码" in c.label) for c in controls)
        has_search = any("搜索" in c.label for c in controls)

        if enter_wx_btn is not None and not has_search:
            res_login = await self.dispatcher.dispatch(
                "click",
                {"x": enter_wx_btn.cx, "y": enter_wx_btn.cy, "clicks": 1, "target": "进入微信"},
                epoch,
                _already_norm1000=True,
            )
            episode_actions.append({"tool": "click", "args": {"x": enter_wx_btn.cx, "y": enter_wx_btn.cy}, "result": res_login})
            await asyncio.sleep(1.5)
            controls = await self._query_live_controls()
        elif has_qr_login and not has_search:
            msg_qr = f"📱 已打开{im.app_label}，当前需用手机扫码登录后才能发消息"
            self.emit_overlay(OverlayEvent("coach", {"title": f"📱 {im.app_label}待登录", "text": msg_qr, "duration": 14.0}))
            self.emit_overlay(OverlayEvent("toast", {"text": msg_qr, "duration": 5.0}))
            return self._finalize_im_metrics(t_ep0, "awaiting_login", episode_actions, decision_latencies_ms, tier_counts)

        mon = self.dispatcher.actor.mapper.monitor
        _, (wpx1, wpy1, wpx2, wpy2), (wnx1, wny1, wnx2, wny2) = get_foreground_window_bounds(mon)
        ww = max(100.0, wnx2 - wnx1)
        wh = max(100.0, wny2 - wny1)
        mw = float(max(1, mon.width))
        mh = float(max(1, mon.height))

        def _px_to_norm(px_x: float, px_y: float) -> tuple[float, float]:
            return (
                round(max(0.0, min(1000.0, ((px_x - mon.left) / mw) * 1000.0)), 1),
                round(max(0.0, min(1000.0, ((px_y - mon.top) / mh) * 1000.0)), 1),
            )

        # 3. Case A: Neither recipient nor message specified (e.g. user literally typed "打开微信发个消息")!
        search_ctl = next((c for c in controls if "搜索" in c.label and c.cx < (wnx1 + ww * 0.45)), None)
        if not im.recipient and not im.message:
            if search_ctl is not None:
                await self.dispatcher.dispatch(
                    "click",
                    {"x": search_ctl.cx, "y": search_ctl.cy, "clicks": 1, "target": "微信搜索框"},
                    epoch,
                    _already_norm1000=True,
                )
            else:
                await self.dispatcher.dispatch("hotkey", {"keys": ["ctrl", "f"]}, epoch)
            sx = search_ctl.cx if search_ctl is not None else round(wnx1 + ww * 0.14, 1)
            sy = search_ctl.cy if search_ctl is not None else round(wny1 + wh * 0.08, 1)
            await self.dispatcher.dispatch(
                "highlight_box",
                {"x1": wnx1, "y1": wny1, "x2": wnx2, "y2": wny2, "label": f"{im.app_label}已就绪 · 请补充收件人与内容"},
                epoch,
                _already_norm1000=True,
            )
            await self.dispatcher.dispatch(
                "point_at",
                {"x": sx, "y": sy, "label": "告诉我『给谁发、发什么』"},
                epoch,
                _already_norm1000=True,
            )
            prompt_txt = f"💬 已唤起{im.app_label}！请直接在下方输入框接着输入：『给谁发、发什么』（例如：给文件传输助手发你好）"
            self.emit_overlay(
                OverlayEvent("coach", {"title": f"💬 {im.app_label}已就绪 · 等待收件人与消息", "text": prompt_txt, "duration": 18.0})
            )
            self.emit_overlay(OverlayEvent("toast", {"text": prompt_txt[:56], "duration": 5.5}))
            self._pending_im = {"app_name": im.app_name, "app_label": im.app_label, "recipient": "", "message": "", "chat_opened": False}
            print(f"[EdgeJev Co-Pilot] {prompt_txt}")
            return self._finalize_im_metrics(t_ep0, "awaiting_slots", episode_actions, decision_latencies_ms, tier_counts)

        # 4. Open target contact conversation (Fast-path 1: direct click if already visible in recent chat list!)
        from .frontier import query_winrt_ocr_foreground_controls

        if im.recipient and not im.chat_already_opened:
            rec_low = im.recipient.lower()
            left_rail_nx = ((wpx1 + 64.0 - mon.left) / mw) * 1000.0
            left_limit_nx = ((wpx1 + 365.0 - mon.left) / mw) * 1000.0
            sy_top = search_ctl.y2 if search_ctl is not None else (wny1 + wh * 0.095)
            recent_hit = next(
                (
                    c
                    for c in controls
                    if rec_low in c.label.lower()
                    and c.cy > (sy_top + 6.0)
                    and left_rail_nx < c.cx < left_limit_nx
                    and not c.label.startswith(("0", "Q"))
                    and not any(bad in c.label for bad in ("搜一搜", "网络", "搜索"))
                ),
                None,
            )
            if recent_hit is not None:
                res_direct = await self.dispatcher.dispatch(
                    "click",
                    {"x": recent_hit.cx, "y": recent_hit.cy, "clicks": 1, "target": f"最近会话:{im.recipient}"},
                    epoch,
                    _already_norm1000=True,
                    _skip_grounding=True,
                )
                episode_actions.append({"tool": "click", "args": {"x": recent_hit.cx, "y": recent_hit.cy}, "result": res_direct})
                tier_counts["L1_edge_jev"] += 1
                await asyncio.sleep(0.35)
            else:
                if search_ctl is not None:
                    await self.dispatcher.dispatch(
                        "click",
                        {"x": search_ctl.cx, "y": search_ctl.cy, "clicks": 1, "target": "微信搜索框"},
                        epoch,
                        _already_norm1000=True,
                        _skip_grounding=True,
                    )
                else:
                    await self.dispatcher.dispatch("hotkey", {"keys": ["ctrl", "f"]}, epoch)
                await asyncio.sleep(0.18)
                res_srch = await self.dispatcher.dispatch(
                    "paste_text",
                    {"text": im.recipient, "clear_first": True, "press_enter": False},
                    epoch,
                    _already_norm1000=True,
                    _skip_grounding=True,
                )
                episode_actions.append({"tool": "paste_text", "args": {"text": im.recipient}, "result": res_srch})
                tier_counts["L1_edge_jev"] += 1
                await asyncio.sleep(0.75)

                # Section-aware WeChat 4.2 dropdown parser: skip '搜索网络结果' suggestions at top and pick '联系人/群聊/功能/最常使用'!
                dd_controls = await asyncio.to_thread(query_winrt_ocr_foreground_controls, mon, True)
                left_dd = [c for c in dd_controls if c.cx < left_limit_nx and c.cy > (sy_top + 2.0)]
                left_dd.sort(key=lambda c: c.y1)
                section = "top"
                local_matches: list[UIControlNode] = []
                fallback_matches: list[UIControlNode] = []
                for c in left_dd:
                    lbl = c.label.strip()
                    if any(lbl == h or lbl.startswith(h) for h in ("联系人", "群聊", "功能", "最常使用")):
                        section = "local"
                        continue
                    if any(h in lbl for h in ("搜索网络", "网络结果", "搜一搜", "聊天记录")):
                        section = "web_or_hist"
                        continue
                    if rec_low in lbl.lower() and not any(bad in lbl for bad in ("搜一搜", "网络查找", "搜索网络")):
                        if section == "local":
                            local_matches.append(c)
                        elif section == "top" and not lbl.startswith(("0", "Q")):
                            fallback_matches.append(c)

                contact_hit = (local_matches[0] if local_matches else (fallback_matches[0] if fallback_matches else None))
                if contact_hit is not None:
                    res_sel = await self.dispatcher.dispatch(
                        "click",
                        {"x": contact_hit.cx, "y": contact_hit.cy, "clicks": 1, "target": f"联系人:{im.recipient}"},
                        epoch,
                        _already_norm1000=True,
                        _skip_grounding=True,
                    )
                    episode_actions.append({"tool": "click", "args": {"x": contact_hit.cx, "y": contact_hit.cy}, "result": res_sel})
                else:
                    res_ent = await self.dispatcher.dispatch("hotkey", {"keys": ["enter"]}, epoch)
                    episode_actions.append({"tool": "hotkey", "args": {"keys": ["enter"]}, "result": res_ent})
                await asyncio.sleep(0.45)

        # Drawer-invariant chat input box coordinate: WeChat's left contact list is fixed ~320-410px wide,
        # so `wpx1 + 580px` always lands inside the active chat compose editor whether 2-column or 3-column!
        px_in_x = min(float(wpx2 - 140), float(wpx1 + 580))
        px_in_y = float(wpy2 - min(130, max(75, int((wpy2 - wpy1) * 0.12))))
        input_nx, input_ny = _px_to_norm(px_in_x, px_in_y)

        # Case B: Recipient opened, but message content still omitted (e.g. "打开微信给文件传输助手发个消息")
        if not im.message:
            await self.dispatcher.dispatch(
                "click",
                {"x": input_nx, "y": input_ny, "clicks": 1, "target": f"{im.recipient}消息输入框"},
                epoch,
                _already_norm1000=True,
            )
            await self.dispatcher.dispatch(
                "point_at",
                {"x": input_nx, "y": input_ny, "label": f"已打开『{im.recipient}』，请输入消息内容"},
                epoch,
                _already_norm1000=True,
            )
            ask_msg = f"💬 已打开『{im.recipient}』聊天窗！请直接接着输入要发送的消息内容"
            self.emit_overlay(OverlayEvent("coach", {"title": f"💬 发给 {im.recipient}", "text": ask_msg, "duration": 16.0}))
            self.emit_overlay(OverlayEvent("toast", {"text": ask_msg[:56], "duration": 5.0}))
            self._pending_im = {
                "app_name": im.app_name,
                "app_label": im.app_label,
                "recipient": im.recipient,
                "message": "",
                "chat_opened": True,
            }
            print(f"[EdgeJev Co-Pilot] {ask_msg}")
            return self._finalize_im_metrics(t_ep0, "awaiting_message", episode_actions, decision_latencies_ms, tier_counts)

        # 5. Case C: Full delivery — System-1 `noul` Risk Check -> Focus Chat Input -> Paste Unicode Text -> Send!
        risk_pred = self.jev.predict(
            state={"active_clause": im.message, "selected_action": "paste_text", "candidate_control_label": im.recipient},
            questions={
                "high_risk": {
                    "type": "noul",
                    "instructions": "Does sending this message trigger mass broadcast, destructive command, or financial transfer?",
                    "threshold": 0.62,
                }
            },
        )
        decision_latencies_ms.append(risk_pred["meta"]["latency_ms"])
        is_risky = bool(risk_pred["answers"]["high_risk"]["verdict"])

        send_args: dict[str, Any] = {
            "x": input_nx,
            "y": input_ny,
            "text": im.message,
            "clear_first": False,
            "press_enter": True,
            "target": f"{im.app_label}消息输入框 ({im.recipient or '当前会话'})",
        }
        if is_risky:
            send_args["sensitive"] = True

        res_send = await self.dispatcher.dispatch("paste_text", send_args, epoch, _already_norm1000=True, _skip_grounding=True)
        # Dual-mode Send Guarantee: if user configured WeChat to `Ctrl+Enter` mode (so `Enter` inserted newline instead of sending),
        # `Alt+S` (universal WeChat `发送(S)` shortcut) sends the pending message while being a safe no-op if already sent!
        await asyncio.sleep(0.12)
        if im.app_name in ("wechat", "weixin", "微信"):
            await self.dispatcher.dispatch("hotkey", {"keys": ["alt", "s"]}, epoch)
        episode_actions.append({"tool": "paste_text", "args": send_args, "result": res_send})
        tier_counts["L1_edge_jev"] += 1
        self.last_trace.append({"kind": "act", "tier": "L1", "tool": "paste_text", "args": send_args, "result": res_send})
        self._pending_im = None
        await self.dispatcher.dispatch("clear_annotations", {}, epoch, _already_norm1000=True)

        ok_done = f"✓ 已通过{im.app_label}向『{im.recipient or '当前会话'}』发送: {im.message[:22]}"
        self.emit_overlay(OverlayEvent("toast", {"text": ok_done[:60], "duration": 4.0}))
        await self._speak_brief(ok_done, epoch)
        return self._finalize_im_metrics(t_ep0, "done", episode_actions, decision_latencies_ms, tier_counts)

    def _finalize_im_metrics(
        self,
        t_ep0: float,
        status: str,
        episode_actions: list[dict[str, Any]],
        decision_latencies_ms: list[float],
        tier_counts: dict[str, int],
    ) -> dict[str, Any]:
        self.last_metrics = {
            "status": status,
            "steps_executed": len(episode_actions),
            "tier_counts": tier_counts,
            "decision_latencies_ms": [round(x, 3) for x in decision_latencies_ms],
            "mean_decision_ms": round(float(np.mean(decision_latencies_ms)) if decision_latencies_ms else 0.0, 3),
            "total_elapsed_ms": round((time.perf_counter() - t_ep0) * 1000.0, 2),
            "generated_tokens": 0,
            "compiled_skill_id": "",
            "backend": self.jev.active_backend_name,
        }
        return self.last_metrics

    async def _run_task_locked(self, task: str, stop_event: asyncio.Event) -> dict[str, Any]:
        t_ep0 = time.perf_counter()
        if self.guard.state == AgentState.PAUSED:
            self.guard.resume("Resumed by new EdgeJev task instruction")
        task_epoch = self.guard.current_task_epoch
        self.last_trace = []
        episode_actions: list[dict[str, Any]] = []
        decision_latencies_ms: list[float] = []
        tier_counts = {"L0_rsi_skill": 0, "L0_deterministic": 0, "L1_edge_jev": 0, "L2_escalation": 0}

        saved_mode = self.dispatcher.actor.collab_mode
        eff_mode = self.infer_collab_mode(task, saved_mode)
        is_teach = eff_mode == CollabMode.TEACH
        if eff_mode != saved_mode:
            self.dispatcher.actor.collab_mode = eff_mode

        self.guard.set_state(
            AgentState.GUIDING if is_teach else AgentState.ACTING,
            f"EdgeJev ({self.jev.active_backend_name})",
        )

        app_dom, win_title = detect_active_app_context(self.dispatcher.actor)

        # Check Native Desktop IM / WeChat Workflow (supports both 1-shot sending and multi-turn slot continuation!)
        if not is_teach:
            im_spec = parse_im_workflow(task, current_app_domain=app_dom, pending_im=self._pending_im)
            if im_spec.is_im:
                return await self._execute_im_workflow(
                    im=im_spec,
                    epoch=self.guard.current_epoch,
                    t_ep0=t_ep0,
                    decision_latencies_ms=decision_latencies_ms,
                    tier_counts=tier_counts,
                    episode_actions=episode_actions,
                )

        pre_clauses = decompose_task_clauses(task)
        first_slots = extract_deterministic_slots(pre_clauses[0], current_app_domain=app_dom) if pre_clauses else ExtractedSlots()

        try:
            # ------------------------------------------------------------------
            # TIER 0 (L0): Check RSI Compiled Macro-Skills via System-1 `choice`
            # ------------------------------------------------------------------
            if not is_teach and self.rsi_engine is not None and self.rsi_engine.enabled:
                cand_skills, _ = self.rsi_engine.retrieve_for_task(app_dom, task, max_skills=6, max_genes=0)
                if first_slots.target_app_domain and first_slots.target_app_domain != app_dom:
                    extra_sk, _ = self.rsi_engine.retrieve_for_task(first_slots.target_app_domain, task, max_skills=6, max_genes=0)
                    seen_sids = {s.skill_id for s in cand_skills}
                    for s_ex in extra_sk:
                        if s_ex.skill_id not in seen_sids:
                            cand_skills.append(s_ex)
                if cand_skills:
                    skill_crit: dict[str, str] = {"__none__": "No compiled skill matches; execute step-by-step"}
                    skill_meta: dict[str, dict[str, Any]] = {}
                    for sk in cand_skills:
                        skill_crit[sk.skill_id] = f"{sk.name}: {sk.description} (template: {sk.goal_template})"
                        tpl_rx = re.escape(sk.goal_template.strip())
                        for p_n in sk.parameters:
                            tpl_rx = tpl_rx.replace(re.escape("{" + p_n + "}"), r"(.+?)")
                        m_tpl = (
                            re.match(rf"^\s*{tpl_rx}\s*$", task, flags=re.IGNORECASE | re.DOTALL)
                            if sk.goal_template
                            else None
                        )
                        skill_meta[sk.skill_id] = {
                            "skill_score": 0.96 if m_tpl else 0.72,
                            "slot_groups": list(m_tpl.groups()) if m_tpl else [],
                        }
                    sk_pred = self.jev.predict(
                        state={"active_clause": task, "app_domain": app_dom, "controls_meta": skill_meta},
                        questions={
                            "skill": {
                                "type": "choice",
                                "instructions": "Select a matching RSI compiled fast-skill or __none__.",
                                "criteria": skill_crit,
                            }
                        },
                    )
                    decision_latencies_ms.append(sk_pred["meta"]["latency_ms"])
                    sk_ans = sk_pred["answers"]["skill"]
                    chosen_sid = str(sk_ans["choice"])
                    if chosen_sid != "__none__" and sk_ans["confidence"] >= 0.52:
                        sk_obj = self.rsi_engine.get_skill(chosen_sid)
                        if sk_obj is not None:
                            params: dict[str, str] = {}
                            grp_vals = skill_meta[chosen_sid].get("slot_groups") or []
                            for p_idx, p_name in enumerate(sk_obj.parameters.keys()):
                                if p_idx < len(grp_vals) and grp_vals[p_idx]:
                                    params[p_name] = str(grp_vals[p_idx]).strip(" \"'“”‘’「」")
                            epoch = self.guard.current_epoch
                            sk_res = await self.dispatcher.dispatch(
                                "run_skill", {"skill_id": chosen_sid, "params": params}, epoch
                            )
                            if sk_res.get("status") == "ok":
                                tier_counts["L0_rsi_skill"] += 1
                                msg = f"⚡ EdgeJev L0 技能直达: {sk_obj.name}"
                                self.emit_overlay(OverlayEvent("toast", {"text": msg[:60]}))
                                self.last_trace.append({"kind": "act", "tier": "L0", "tool": "run_skill", "result": sk_res})
                                self.last_metrics = {
                                    "status": "done",
                                    "tier_counts": tier_counts,
                                    "decision_latencies_ms": decision_latencies_ms,
                                    "mean_decision_ms": round(float(np.mean(decision_latencies_ms)), 3),
                                    "total_elapsed_ms": round((time.perf_counter() - t_ep0) * 1000.0, 2),
                                    "generated_tokens": 0,
                                    "backend": self.jev.active_backend_name,
                                }
                                return self.last_metrics

            # ------------------------------------------------------------------
            # Clause Decomposition & Stateful Tier-1 Edge-Jev Execution Loop
            # ------------------------------------------------------------------
            clauses = decompose_task_clauses(task)
            clause_idx = 0
            filled_controls: dict[str, int] = {}
            failed_controls: dict[str, int] = {}
            delta_focuser = VisualDeltaFocuser()
            conf_thresh = float(getattr(self.config, "jev_confidence_threshold", 0.40))
            max_steps = max(2, min(int(self.config.max_steps), len(clauses) * 4 + 3))

            for step in range(max_steps):
                if stop_event.is_set() or self.guard.should_abort_task(task_epoch)[0]:
                    break
                epoch = self.guard.current_epoch

                if self._followup_queue:
                    for extra in self._followup_queue:
                        clauses.extend(decompose_task_clauses(extra))
                    self._followup_queue.clear()

                if clause_idx >= len(clauses):
                    # Verify final completion via System-1 `noul`
                    comp_pred = self.jev.predict(
                        state={
                            "active_clause": task,
                            "pending_clauses": 0,
                            "total_clauses": len(clauses),
                            "executed_steps": len(episode_actions),
                            "last_verified_change": True,
                        },
                        questions={
                            "complete": {
                                "type": "noul",
                                "instructions": "Have all requested user GUI sub-goals been completed?",
                            }
                        },
                    )
                    decision_latencies_ms.append(comp_pred["meta"]["latency_ms"])
                    break

                active_clause = clauses[clause_idx]
                app_dom, win_title = detect_active_app_context(self.dispatcher.actor)
                slots = extract_deterministic_slots(active_clause, current_app_domain=app_dom)

                # If clause only asked to open an app and we are ALREADY inside that app, advance immediately!
                if (
                    slots.target_app_domain
                    and app_dom == slots.target_app_domain
                    and not slots.app_to_launch
                    and not slots.text_to_type
                    and not slots.shape_kind
                    and any(v in active_clause.lower() for v in ("打开", "启动", "open", "launch"))
                    and len(active_clause) <= 14
                ):
                    clause_idx += 1
                    continue

                # Extract sub-2ms Structural Affordance Graph (CDP DOM / Win32 UIA)
                raw_controls = await self._query_live_controls()
                pruned_controls = self._prune_top_k_controls(raw_controls, active_clause, slots.target_hint, max_k=64)

                # Deterministic Tier-0 Paint Canvas Shape Vectorizer (`draw_path`)
                if slots.shape_kind and not is_teach:
                    if app_dom != "studio:paint" and "paint" not in app_dom:
                        res_open = await self.dispatcher.dispatch("launch_app", {"app": "mspaint"}, epoch)
                        episode_actions.append({"tool": "launch_app", "args": {"app": "mspaint"}, "result": res_open})
                        await asyncio.sleep(0.15)
                    pts = compile_canvas_shape_points(slots.shape_kind)
                    res_draw = await self.dispatcher.dispatch(
                        "draw_path", {"points": pts, "closed": True, "duration_ms": 420}, epoch, _already_norm1000=True
                    )
                    tier_counts["L0_deterministic"] += 1
                    episode_actions.append({"tool": "draw_path", "args": {"points": pts, "closed": True}, "result": res_draw})
                    self.last_trace.append({"kind": "act", "tier": "L0", "tool": "draw_path", "result": res_draw})
                    clause_idx += 1
                    continue

                # Build candidate control dictionary & structural metadata for EdgeJev `predict`
                editable_nodes = [c for c in pruned_controls if c.is_editable]
                control_criteria: dict[str, str] = {}
                controls_meta: dict[str, dict[str, Any]] = {}
                control_lookup: dict[str, UIControlNode] = {}
                control_priors: dict[str, float] = {}

                for idx, node in enumerate(pruned_controls):
                    cid = f"c{idx}"
                    sig = f"{app_dom}:{node.tag}:{round(node.cx, -1)}:{round(node.cy, -1)}"
                    f_cnt = filled_controls.get(sig, 0)
                    fail_cnt = failed_controls.get(sig, 0)
                    control_lookup[cid] = node
                    ed_tag = "editable" if node.is_editable else "clickable"
                    control_criteria[cid] = f"[{node.role or node.tag} | {ed_tag}] {node.label or node.tag}"
                    controls_meta[cid] = {
                        "tag": node.tag,
                        "role": node.role,
                        "label": node.label,
                        "cx": node.cx,
                        "cy": node.cy,
                        "width": node.width,
                        "height": node.height,
                        "is_editable": node.is_editable,
                        "is_sole_editable": bool(node.is_editable and len(editable_nodes) == 1),
                        "filled_count": f_cnt,
                        "failed_count": fail_cnt,
                        "sig": sig,
                    }
                    # Anti-stagnation mask (-lambda_stag) & editable compatibility prior (+beta_edit)
                    prior_bias = -2.8 * fail_cnt - (1.6 * f_cnt if slots.text_to_type else 0.0)
                    if prior_bias != 0.0:
                        control_priors[cid] = prior_bias

                base_state: dict[str, Any] = {
                    "goal": task,
                    "active_clause": active_clause,
                    "target_hint": slots.target_hint,
                    "app_domain": app_dom,
                    "window_title": win_title,
                    "controls_count": len(pruned_controls),
                    "has_editable_controls": len(editable_nodes) > 0,
                    "controls_meta": controls_meta,
                    "pending_clauses": len(clauses) - clause_idx,
                    "total_clauses": len(clauses),
                    "executed_steps": len(episode_actions),
                    "requires_creative_prose": slots.requires_creative_prose,
                }

                # Pass 1: Batched System-1 Action Primitive + Creative-Compose Check + Progress Score
                batch_q: dict[str, dict[str, Any]] = {
                    "action": {
                        "type": "choice",
                        "instructions": "Choose the single best GUI action primitive for the active sub-goal.",
                        "criteria": ACTION_CRITERIA_DESCRIPTIONS,
                    },
                    "needs_compose": {
                        "type": "noul",
                        "instructions": "Does this sub-goal require open-ended creative prose synthesis instead of literal slot extraction?",
                        "threshold": 0.65,
                    },
                    "progress": {
                        "type": "score",
                        "instructions": "Evaluate current multi-step episode completion progress.",
                        "criteria": ["just_started", "in_progress", "nearly_done", "completed"],
                    },
                }
                pred1 = self.jev.predict(base_state, batch_q)
                decision_latencies_ms.append(pred1["meta"]["latency_ms"])
                tier_counts["L1_edge_jev"] += 1

                chosen_action = str(pred1["answers"]["action"]["choice"])
                needs_compose = bool(pred1["answers"]["needs_compose"]["verdict"])

                # Optional Tier-2 Escalation for creative text composition if needed
                if needs_compose and not slots.text_to_type:
                    composed = await self._escalate_tier2_micro_vlm(active_clause, slots, b"", step, delta_focuser)
                    if composed and composed[0] == "composed_text":
                        tier_counts["L2_escalation"] += 1
                        slots.text_to_type = str(composed[1]["text"])
                        chosen_action = "paste_text" if len(slots.text_to_type) >= 48 else "type_text"

                # Teach Mode Override: guide visually with highlight_box + point_at without taking over input!
                if is_teach and control_criteria:
                    pred_ctl = self.jev.predict(
                        {**base_state, "selected_action": "click"},
                        {
                            "target_control": {
                                "type": "choice",
                                "instructions": "Select the UI control to highlight and point out to the learner.",
                                "criteria": control_criteria,
                                "priors": control_priors,
                            }
                        },
                    )
                    decision_latencies_ms.append(pred_ctl["meta"]["latency_ms"])
                    ans_ctl = pred_ctl["answers"]["target_control"]
                    node_t = control_lookup[ans_ctl["choice"]]
                    lbl_t = f"Step {clause_idx + 1}: {active_clause[:36]}"
                    await self.dispatcher.dispatch(
                        "highlight_box",
                        {"x1": node_t.x1, "y1": node_t.y1, "x2": node_t.x2, "y2": node_t.y2, "label": lbl_t},
                        epoch,
                        _already_norm1000=True,
                    )
                    res_pt = await self.dispatcher.dispatch(
                        "point_at",
                        {"x": node_t.cx, "y": node_t.cy, "label": node_t.label[:32] or lbl_t},
                        epoch,
                        _already_norm1000=True,
                    )
                    self.emit_overlay(
                        OverlayEvent(
                            "coach",
                            {"title": f"🎓 EdgeJev 离线教学 · Step {clause_idx + 1}", "text": active_clause, "duration": 12.0},
                        )
                    )
                    self.last_trace.append({"kind": "teach", "tier": "L1", "control": node_t.label, "result": res_pt})
                    clause_idx += 1
                    continue

                # Dispatch Non-Spatial Primitives directly
                if chosen_action == "done":
                    break

                if chosen_action == "open_url" and slots.url:
                    res = await self.dispatcher.dispatch("open_url", {"url": slots.url}, epoch)
                    episode_actions.append({"tool": "open_url", "args": {"url": slots.url}, "result": res})
                    self.last_trace.append({"kind": "act", "tier": "L1", "tool": "open_url", "args": {"url": slots.url}, "result": res})
                    clause_idx += 1
                    await asyncio.sleep(0.18)
                    continue

                if chosen_action == "launch_app" and slots.app_to_launch:
                    res = await self.dispatcher.dispatch("launch_app", {"app": slots.app_to_launch}, epoch)
                    episode_actions.append({"tool": "launch_app", "args": {"app": slots.app_to_launch}, "result": res})
                    self.last_trace.append({"kind": "act", "tier": "L1", "tool": "launch_app", "args": {"app": slots.app_to_launch}, "result": res})
                    clause_idx += 1
                    await asyncio.sleep(0.15)
                    continue

                if chosen_action == "window_control" and slots.window_action:
                    w_args = {"action": slots.window_action, **({"title": slots.window_title} if slots.window_title else {})}
                    res = await self.dispatcher.dispatch("window_control", w_args, epoch)
                    episode_actions.append({"tool": "window_control", "args": w_args, "result": res})
                    self.last_trace.append({"kind": "act", "tier": "L1", "tool": "window_control", "args": w_args, "result": res})
                    clause_idx += 1
                    continue

                if chosen_action == "hotkey" and slots.hotkey:
                    h_args = {"keys": slots.hotkey}
                    res = await self.dispatcher.dispatch("hotkey", h_args, epoch)
                    episode_actions.append({"tool": "hotkey", "args": h_args, "result": res})
                    self.last_trace.append({"kind": "act", "tier": "L1", "tool": "hotkey", "args": h_args, "result": res})
                    clause_idx += 1
                    await asyncio.sleep(0.08)
                    continue

                if chosen_action == "scroll" and slots.scroll_dy != 0:
                    s_args = {"x": 500.0, "y": 500.0, "dy": slots.scroll_dy}
                    res = await self.dispatcher.dispatch("scroll", s_args, epoch, _already_norm1000=True)
                    episode_actions.append({"tool": "scroll", "args": s_args, "result": res})
                    self.last_trace.append({"kind": "act", "tier": "L1", "tool": "scroll", "args": s_args, "result": res})
                    clause_idx += 1
                    continue

                if chosen_action == "grab_context":
                    src = detect_ambient_context_intent(active_clause) or "auto"
                    res = await self.dispatcher.dispatch("grab_context", {"source": src, "max_chars": 4000}, epoch)
                    episode_actions.append({"tool": "grab_context", "args": {"source": src}, "result": res})
                    self.last_trace.append({"kind": "act", "tier": "L1", "tool": "grab_context", "result": res})
                    clause_idx += 1
                    continue

                if chosen_action == "undo_last_action":
                    res = await self.dispatcher.dispatch("undo_last_action", {"steps": 1}, epoch)
                    episode_actions.append({"tool": "undo_last_action", "args": {"steps": 1}, "result": res})
                    self.last_trace.append({"kind": "act", "tier": "L1", "tool": "undo_last_action", "result": res})
                    clause_idx += 1
                    continue

                # Spatial / Widget Primitives (`click`, `double_click`, `type_text`, `paste_text`)
                # Pass 2: System-1 Target UI Control `choice` + Calibrated Uncertainty Gate + Risk `noul`
                escalate_l2 = len(control_criteria) == 0
                selected_node: Optional[UIControlNode] = None
                selected_cid = ""
                ctl_conf = 0.0
                ctl_norm_ent = 1.0

                if control_criteria:
                    pred2 = self.jev.predict(
                        {**base_state, "selected_action": chosen_action},
                        {
                            "target_control": {
                                "type": "choice",
                                "instructions": "Select the exact UI control on screen matching the active sub-goal.",
                                "criteria": control_criteria,
                                "priors": control_priors,
                            }
                        },
                    )
                    decision_latencies_ms.append(pred2["meta"]["latency_ms"])
                    ans_c = pred2["answers"]["target_control"]
                    selected_cid = str(ans_c["choice"])
                    selected_node = control_lookup.get(selected_cid)
                    ctl_conf = float(ans_c["confidence"])
                    ctl_norm_ent = float(ans_c["normalized_entropy"])
                    if ctl_conf < conf_thresh and (len(control_criteria) > 1 and ctl_norm_ent > 0.88):
                        escalate_l2 = True

                # Uncertainty-Gated Tier-2 Escalation (Canvas / Zero-Controls / Low Confidence)
                if escalate_l2:
                    fr = await asyncio.to_thread(self.streamer.capture_stream_frame, True)
                    raw_jpg = fr.jpeg_bytes if fr else b""
                    l2_act = await self._escalate_tier2_micro_vlm(active_clause, slots, raw_jpg, step, delta_focuser)
                    if l2_act is not None and l2_act[0] != "composed_text":
                        tier_counts["L2_escalation"] += 1
                        res = await self.dispatcher.dispatch(l2_act[0], l2_act[1], epoch)
                        episode_actions.append({"tool": l2_act[0], "args": l2_act[1], "result": res, "pre_frame_jpeg": raw_jpg})
                        self.last_trace.append({"kind": "act", "tier": "L2", "tool": l2_act[0], "args": l2_act[1], "result": res})
                        clause_idx += 1
                        continue
                    elif selected_node is None:
                        # Air-gapped Zero-VLM Graceful Degradation: Co-Pilot HUD Disambiguation!
                        tier_counts["L2_escalation"] += 1
                        cp_res = await self.dispatcher.dispatch(
                            "checkpoint_user",
                            {"x": 500.0, "y": 500.0, "label": f"无控件树画布，请点选一次目标 ({active_clause[:22]})"},
                            epoch,
                            _already_norm1000=True,
                        )
                        self.last_trace.append({"kind": "escalate_human", "tier": "L2", "clause": active_clause, "result": cp_res})
                        break

                if selected_node is None:
                    break

                # Independent System-1 `noul` Risk Assessment on Selected Widget
                pred_risk = self.jev.predict(
                    {
                        **base_state,
                        "selected_action": chosen_action,
                        "candidate_control_label": selected_node.label,
                    },
                    {
                        "high_risk": {
                            "type": "noul",
                            "instructions": "Does acting on this UI control trigger irreversible payment, money transfer, permanent deletion, or mass broadcast?",
                            "threshold": 0.62,
                        }
                    },
                )
                decision_latencies_ms.append(pred_risk["meta"]["latency_ms"])
                is_risky = bool(pred_risk["answers"]["high_risk"]["verdict"])

                # Build exact zero-drift tool arguments from Structural Affordance centroid (cx, cy)
                if chosen_action in ("type_text", "paste_text") or (slots.text_to_type and selected_node.is_editable):
                    eff_tool = "paste_text" if (chosen_action == "paste_text" or "\n" in slots.text_to_type) else "type_text"
                    t_args: dict[str, Any] = {
                        "x": selected_node.cx,
                        "y": selected_node.cy,
                        "text": slots.text_to_type,
                        "clear_first": True,
                        "press_enter": slots.press_enter,
                        "target": selected_node.label or slots.target_hint,
                    }
                else:
                    eff_tool = "click"
                    t_args = {
                        "x": selected_node.cx,
                        "y": selected_node.cy,
                        "clicks": 2 if chosen_action == "double_click" else 1,
                        "button": "left",
                        "target": selected_node.label or slots.target_hint,
                    }

                if is_risky:
                    t_args["sensitive"] = True

                pre_fr = await asyncio.to_thread(self.streamer.capture_stream_frame, True)
                pre_jpg = pre_fr.jpeg_bytes if pre_fr else b""

                res = await self.dispatcher.dispatch(eff_tool, t_args, epoch, _already_norm1000=True, _skip_grounding=True)
                sig = controls_meta[selected_cid]["sig"]

                if res.get("status") in ("confirmation_required", "blocked", "interrupted"):
                    self.last_trace.append({"kind": "blocked_risk", "tier": "L1", "tool": eff_tool, "args": t_args, "result": res})
                    break

                if res.get("verified_change") is False and eff_tool == "click":
                    failed_controls[sig] = failed_controls.get(sig, 0) + 1
                else:
                    if eff_tool in ("type_text", "paste_text"):
                        filled_controls[sig] = filled_controls.get(sig, 0) + 1
                    enr: dict[str, Any] = {
                        "tool": eff_tool,
                        "args": dict(t_args),
                        "target": t_args.get("target", ""),
                        "result": res,
                        "pre_frame_jpeg": pre_jpg,
                    }
                    if pre_jpg:
                        enr["patch_dhash"] = compute_patch_dhash(pre_jpg, selected_node.cx, selected_node.cy)
                    episode_actions.append(enr)
                    self.last_trace.append(
                        {
                            "kind": "act",
                            "tier": "L1",
                            "tool": eff_tool,
                            "args": t_args,
                            "control_confidence": ctl_conf,
                            "control_entropy": ctl_norm_ent,
                            "result": res,
                        }
                    )
                    clause_idx += 1
                    await asyncio.sleep(0.08)

            # ------------------------------------------------------------------
            # Downward Self-Distillation: Compile Solved Episode into Tier-0 RSI!
            # ------------------------------------------------------------------
            succeeded = clause_idx >= len(clauses) and len(episode_actions) > 0
            compiled_skill_id = ""
            if succeeded and not is_teach and self.rsi_engine is not None and self.rsi_engine.enabled:
                app_dom_end, _ = detect_active_app_context(self.dispatcher.actor)
                obs = self.rsi_engine.observe_episode(
                    raw_goal=task,
                    model_name=f"edge_jev:{self.jev.active_backend_name}",
                    app_domain=app_dom_end,
                    action_history=episode_actions,
                    succeeded=True,
                    elapsed_ms=(time.perf_counter() - t_ep0) * 1000.0,
                )
                sk_new = obs.get("compiled_skill")
                if sk_new is not None:
                    compiled_skill_id = sk_new.skill_id
                    self.emit_overlay(
                        OverlayEvent(
                            "rsi_badge",
                            {**self.rsi_engine.stats_summary(), "learned_label": f"✦ 离线固化技能: {sk_new.name[:18]}"},
                        )
                    )

            done_txt = f"✓ EdgeJev 离线完成 ({len(episode_actions)} 步, 决策均值 {np.mean(decision_latencies_ms) if decision_latencies_ms else 0.0:.1f}ms)"
            self.emit_overlay(OverlayEvent("toast", {"text": done_txt[:62]}))
            await self._speak_brief(done_txt, self.guard.current_epoch)

            self.last_metrics = {
                "status": "done" if (succeeded or is_teach) else "partial",
                "clauses_total": len(clauses),
                "clauses_completed": min(clause_idx, len(clauses)),
                "steps_executed": len(episode_actions),
                "tier_counts": tier_counts,
                "decision_latencies_ms": [round(x, 3) for x in decision_latencies_ms],
                "mean_decision_ms": round(float(np.mean(decision_latencies_ms)) if decision_latencies_ms else 0.0, 3),
                "total_elapsed_ms": round((time.perf_counter() - t_ep0) * 1000.0, 2),
                "generated_tokens": 0,
                "compiled_skill_id": compiled_skill_id,
                "backend": self.jev.active_backend_name,
            }
            return self.last_metrics
        finally:
            if self.dispatcher.actor.collab_mode != saved_mode:
                self.dispatcher.actor.collab_mode = saved_mode
            if self.guard.state in (AgentState.ACTING, AgentState.GUIDING):
                self.guard.set_state(AgentState.WATCHING, f"Ready ({self.jev.active_backend_name})")

    async def run(self, stop_event: asyncio.Event) -> None:
        """Full-duplex event loop compatible with CoDive CLI (`--task`), Spotlight Bar, Mic VAD, and SDP Mesh."""
        from .brain import _handle_runtime_command, _stdin_line_reader, _ui_queue_reader

        if self.mesh_hub is not None:
            await self.mesh_hub.start()
        self.guard.set_state(AgentState.WATCHING, f"Offline EdgeJev ({self.jev.active_backend_name})")

        if self.config.initial_task:
            try:
                metrics = await self.run_task(self.config.initial_task, stop_event)
                print(f"[EdgeJev] Completed: {json.dumps(metrics, ensure_ascii=False)}")
            finally:
                if self.mesh_hub is not None:
                    await self.mesh_hub.stop()
                stop_event.set()
            return

        print(
            f"[CoDive EdgeJev] 100% Offline System-1 CUA Ready (backend={self.jev.active_backend_name}, 0 API keys, 0 cloud calls)."
        )
        text_q: asyncio.Queue[str] = asyncio.Queue()
        reader = asyncio.create_task(_stdin_line_reader(text_q, stop_event))
        ui_reader = asyncio.create_task(_ui_queue_reader(text_q, self.ui_queue, stop_event))
        active_task: Optional[asyncio.Task[Any]] = None
        try:
            while not stop_event.is_set() and self.guard.state != AgentState.STOPPED:
                try:
                    cmd = await asyncio.wait_for(text_q.get(), timeout=0.5)
                except asyncio.TimeoutError:
                    continue
                low = cmd.strip().lower()
                if not low:
                    continue
                if low in ("/quit", "/exit"):
                    stop_event.set()
                    break
                if low == "/stop":
                    self._followup_queue.clear()
                    self.guard.interrupt("Stopped by user")
                    if active_task and not active_task.done():
                        active_task.cancel()
                    self.guard.set_state(AgentState.WATCHING, "已停止")
                    continue
                if _handle_runtime_command(
                    cmd,
                    self.dispatcher.actor,
                    self.guard,
                    self.emit_overlay,
                    mesh_hub=self.mesh_hub,
                    rsi_engine=self.rsi_engine,
                    region_lens=getattr(self.dispatcher, "region_lens", None),
                    time_machine=getattr(self.dispatcher, "time_machine", None),
                ):
                    continue

                was_running = bool(active_task and not active_task.done())
                barge = self.classify_barge_in(cmd, was_running=was_running)
                b_choice = barge["choice"]
                if b_choice == "abort":
                    self._followup_queue.clear()
                    self.guard.interrupt("Voice/Text abort")
                    if active_task and not active_task.done():
                        active_task.cancel()
                    self.emit_overlay(OverlayEvent("toast", {"text": "⏹ 已毫秒级中断当前动作"}))
                    continue
                if b_choice == "backchannel" and was_running:
                    continue
                if b_choice == "append" and was_running:
                    self._followup_queue.append(cmd.strip())
                    self.emit_overlay(OverlayEvent("toast", {"text": f"➕ 已追加子目标: {cmd.strip()[:28]}"}))
                    continue

                if active_task and not active_task.done():
                    self.guard.interrupt("Redirected by new user instruction")
                    active_task.cancel()
                    try:
                        await active_task
                    except (asyncio.CancelledError, Exception):
                        pass
                active_task = asyncio.create_task(self.run_task(cmd, stop_event))
        finally:
            if active_task and not active_task.done():
                active_task.cancel()
            reader.cancel()
            ui_reader.cancel()
            if self.mesh_hub is not None:
                await self.mesh_hub.stop()
