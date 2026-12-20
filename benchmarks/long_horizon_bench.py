"""Standardized Real-Desktop Cross-App Long-Horizon Benchmark (`Bilibili + PowerPoint v1`).

Runs Nano-Skydive end-to-end on REAL desktop applications (Chrome/Edge -> Bilibili -> Microsoft PowerPoint)
and scores every trial objectively across 8 OS/COM/Trace ground-truth checkpoints:

  C1. Open Browser & Search Weather Video on Bilibili (`bilibili.com`)
  C2. Click & Enter a Real Weather Video Playback Page (verified via Win32 window title)
  C3. Scrub / Click the Video Player Progress Timeline
  C4. Click the Video Like (`点赞`) Button (and handle login popup gracefully if unauthenticated)
  C5. Summarize the Weather Video Content (`SAY:`)
  C6. Scroll Down & Inspect / Summarize the Comment Section (`scroll` + `SAY:`)
  C7. Launch Microsoft PowerPoint (`POWERPNT.EXE`) to Foreground
  C8. Author >= 2 Real Report Slides on Nano-Skydive's Architecture (verified directly via PowerPoint COM `ActivePresentation.Slides` text extraction!)

Usage:
    # Run 1 standardized live trial (with live HUD ripples, voice TTS, and objective 8-checkpoint report):
    python -m benchmarks.long_horizon_bench

    # Run 3 consecutive trials to measure repeatable Success Rate % and Sub-Goal Progress %:
    python -m benchmarks.long_horizon_bench --trials 3 --reset-ppt

    # Compare System-2 `crop_zoom` grounding vs `none` head-to-head:
    python -m benchmarks.long_horizon_bench --ab-grounder --trials 2 --reset-ppt

    # Fast zero-side-effect environment & pre-flight readiness check:
    python -m benchmarks.long_horizon_bench --dry-check
"""

from __future__ import annotations

import argparse
import asyncio
import ctypes
import json
import os
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional

from dotenv import load_dotenv

from nano_skydive.actor import DesktopActor, SafetyGuard, _win32_lookup_app_path
from nano_skydive.brain import OpenAICompatBrain, ToolDispatcher
from nano_skydive.grounder import VisualGrounder
from nano_skydive.overlay import NullOverlay, SkydiveOverlay
from nano_skydive.protocol import AgentState, CollabMode, Config
from nano_skydive.screen import CoordinateMapper, ScreenStreamer, enable_dpi_awareness

CHECKPOINTS: list[tuple[str, str]] = [
    ("C1_bilibili_search", "1. 打开浏览器并在 B站 搜索天气视频"),
    ("C2_open_video_page", "2. 点开具体天气视频进入 B站 播放页"),
    ("C3_scrub_progress", "3. 拉动或点击视频播放器进度条"),
    ("C4_like_video", "4. 点击视频下方点赞按钮（并处理弹窗）"),
    ("C5_summarize_video", "5. 观察画面并输出视频内容总结"),
    ("C6_browse_comments", "6. 向下滚动浏览并简述评论区内容"),
    ("C7_open_powerpoint", "7. 启动并置顶 Microsoft PowerPoint"),
    ("C8_author_arch_slides", "8. 真实编写 >=2 页 Nano-Skydive 架构特点 PPT"),
]

ARCH_KEYWORDS: tuple[str, ...] = (
    "skydive",
    "架构",
    "architecture",
    "双工",
    "duplex",
    "定位",
    "ground",
    "crop",
    "流式",
    "stream",
    "打断",
    "interrupt",
    "barge",
    "协作",
    "teach",
    "collab",
    "语音",
    "voice",
    "视觉",
    "vision",
)

STANDARD_BENCHMARK_PROMPT = (
    "请依次完整执行以下跨软件长程桌面任务（每一步都要根据真实屏幕画面确认后再推进，全部完成前不要提前结束）：\n"
    "1. 打开浏览器前往 B站 搜索天气视频（可直接用 open_url 打开 https://search.bilibili.com/all?keyword=%E5%A4%A9%E6%B0%94 或先开 bilibili.com 搜索「天气」）；\n"
    "2. 在搜索结果页点击打开其中一个具体的天气视频，进入视频播放页；\n"
    "3. 在视频播放画面底部进度条位置拖动 (drag) 或点击一下拉动进度条；然后点击视频左下方的「点赞（大拇指）」按钮（如果因为未登录弹出登录框，请点击关闭按钮 ✕ 或按 hotkey ['esc'] 关掉弹窗，继续后续任务）；\n"
    "4. 结合当前视频画面、标题与简介，输出一行 `SAY: 视频总结：...` 总结该天气视频的主要内容；\n"
    "5. 将鼠标放在页面正文区域向下滚动 (`scroll`, `dy=-8`) 查看下方评论区，输出一行 `SAY: 评论区观察：...` 简述网友评论内容；\n"
    "6. 调用 `launch_app` 启动 `powerpoint`（若打开后停留在新建开始页，点击「空白演示文稿」进入幻灯片编辑页）；\n"
    "7. 在第 1 页幻灯片中点击标题框和副标题框，输入关于「Nano-Skydive 架构特点报告（全双工实时语音视觉桌面智能体）」的标题内容；\n"
    "8. 按 `hotkey` `['ctrl', 'm']` 新建第 2 页幻灯片，点击标题框与正文文本框，写入 Nano-Skydive 的核心架构亮点（用 `\\n` 分行写要点，涵盖：System-1 + crop_zoom 局部放大双脑定位、流式 FIFO ACT 零等待动作执行、毫秒级随时插话打断、Act/Teach/Collab/Listen 四大协作模式）；\n"
    "9. 确认至少 2 页 PPT 内容都已清晰显示在幻灯片上之后，输出 `DONE: 已完成B站天气视频互动总结与Nano-Skydive架构汇报PPT`。"
)


@dataclass
class PPTInspectionResult:
    running: bool = False
    presentation_name: str = ""
    slide_count: int = 0
    slides_text: list[str] = field(default_factory=list)
    matched_keywords: list[str] = field(default_factory=list)

    @property
    def total_chars(self) -> int:
        return sum(len(s.strip()) for s in self.slides_text)

    @property
    def passes_c8(self) -> bool:
        return self.slide_count >= 2 and self.total_chars >= 25 and len(self.matched_keywords) >= 2


@dataclass
class TrialReport:
    trial_index: int
    model: str
    grounder: str
    passed_all: bool = False
    checkpoints_done: int = 0
    checkpoints_total: int = 8
    subgoal_rate_pct: float = 0.0
    checkpoint_times_sec: dict[str, float] = field(default_factory=dict)
    elapsed_sec: float = 0.0
    total_actions: int = 0
    grounded_actions: int = 0
    video_title_observed: str = ""
    video_summary_spoken: str = ""
    comment_summary_spoken: str = ""
    ppt_slide_count: int = 0
    ppt_slides_extracted: list[str] = field(default_factory=list)
    ppt_matched_keywords: list[str] = field(default_factory=list)
    abort_reason: str = ""


def list_visible_window_titles() -> list[str]:
    """Return titles of all visible top-level desktop windows via Win32 EnumWindows."""
    if sys.platform != "win32":
        return []
    user32 = ctypes.windll.user32
    titles: list[str] = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length > 0:
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            t = buf.value.strip()
            if t:
                titles.append(t)
        return True

    try:
        user32.EnumWindows(WNDENUMPROC(_cb), 0)
    except Exception:
        pass
    return titles


def is_bilibili_video_title(title: str) -> bool:
    """Distinguish an opened Bilibili video playback page from homepage or search index titles."""
    low = title.lower()
    if "哔哩哔哩" not in title and "bilibili" not in low:
        return False
    # Exclude Bilibili homepage ("干杯") and search tabs ("搜索结果" or "<keyword>-哔哩哔哩_bilibili")
    excluded = ("干杯", "搜索结果", "search", "全部 - ")
    if any(ex in low for ex in excluded):
        return False
    if "-哔哩哔哩_bilibili" in title and "_哔哩哔哩_bilibili" not in title:
        return False
    return "_哔哩哔哩" in title or "bilibili" in low


def inspect_live_powerpoint_slides() -> PPTInspectionResult:
    """Read ground-truth slide count and shape text directly from live Microsoft PowerPoint via COM."""
    if sys.platform != "win32":
        return PPTInspectionResult()
    ps_script = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
try {
    $app = [Runtime.InteropServices.Marshal]::GetActiveObject('PowerPoint.Application')
} catch {
    Write-Output '{"running": false}'
    exit 0
}
if ($null -eq $app -or $app.Presentations.Count -eq 0) {
    Write-Output '{"running": true, "presentation_name": "", "slide_count": 0, "slides_text": []}'
    exit 0
}
$pres = $app.ActivePresentation
$slides = @()
foreach ($sld in $pres.Slides) {
    $parts = @()
    foreach ($shp in $sld.Shapes) {
        if ($shp.HasTextFrame -eq -1 -and $shp.TextFrame.HasText -eq -1) {
            $t = $shp.TextFrame.TextRange.Text.Trim()
            if ($t.Length -gt 0) { $parts += $t }
        }
    }
    $slides += ($parts -join " | ")
}
$out = @{
    running = $true
    presentation_name = [string]$pres.Name
    slide_count = [int]$pres.Slides.Count
    slides_text = $slides
}
$out | ConvertTo-Json -Compress -Depth 4
"""
    try:
        raw = subprocess.check_output(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            timeout=6.0,
        ).decode("utf-8", errors="replace").strip()
        if not raw:
            return PPTInspectionResult()
        data = json.loads(raw.splitlines()[-1])
        return parse_ppt_com_json(data)
    except Exception:
        return PPTInspectionResult()


def parse_ppt_com_json(data: dict[str, Any]) -> PPTInspectionResult:
    if not data.get("running"):
        return PPTInspectionResult(running=False)
    raw_slides = data.get("slides_text") or []
    if isinstance(raw_slides, str):
        raw_slides = [raw_slides]
    slides = [str(s).replace("\r", "\n").strip() for s in raw_slides]
    joined_low = "\n".join(slides).lower()
    matched = [kw for kw in ARCH_KEYWORDS if kw in joined_low]
    return PPTInspectionResult(
        running=True,
        presentation_name=str(data.get("presentation_name", "")),
        slide_count=int(data.get("slide_count", len(slides))),
        slides_text=slides,
        matched_keywords=matched,
    )


def close_unsaved_powerpoint_presentations() -> None:
    """Optional multi-trial reset helper: closes open scratch presentations without saving."""
    if sys.platform != "win32":
        return
    ps_cmd = r"""
try {
    $app = [Runtime.InteropServices.Marshal]::GetActiveObject('PowerPoint.Application')
    while ($app.Presentations.Count -gt 0) {
        $p = $app.Presentations.Item(1)
        $p.Saved = -1
        $p.Close()
    }
} catch {}
"""
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd], timeout=5.0, capture_output=True)
    except Exception:
        pass


class RealDesktopEvaluator:
    """Evaluates the 8 cross-app checkpoints objectively from OS window titles, trace events, and PPT COM."""

    def __init__(self) -> None:
        self.t0 = time.monotonic()
        self.passed_at: dict[str, float] = {}
        self.video_title: str = ""
        self.video_summary: str = ""
        self.comment_summary: str = ""
        self.ppt_result = PPTInspectionResult()
        self._video_opened_ts: Optional[float] = None
        self._scrolled_after_video_ts: Optional[float] = None

    def _mark(self, cid: str, now_rel: Optional[float] = None) -> None:
        if cid not in self.passed_at:
            self.passed_at[cid] = round(now_rel if now_rel is not None else (time.monotonic() - self.t0), 2)

    def poll_os_windows(self, titles: Optional[list[str]] = None) -> None:
        win_titles = titles if titles is not None else list_visible_window_titles()
        for t in win_titles:
            low = t.lower()
            if ("哔哩哔哩" in t or "bilibili" in low) and ("天气" in t or "search" in low or "搜索" in t):
                self._mark("C1_bilibili_search")
            if is_bilibili_video_title(t):
                self._mark("C1_bilibili_search")
                if "C2_open_video_page" not in self.passed_at:
                    self.video_title = t
                    self._video_opened_ts = time.monotonic()
                    self._mark("C2_open_video_page")
            if "powerpoint" in low or "演示文稿" in t or "wpp" in low or "wps演示" in low:
                self._mark("C7_open_powerpoint")

    def evaluate_trace(self, trace: list[dict[str, Any]]) -> None:
        for ev in trace:
            kind = ev.get("kind")
            ts = float(ev.get("ts", time.monotonic()))
            rel = max(0.0, ts - self.t0)

            if kind == "act":
                tool = str(ev.get("tool", ""))
                args = ev.get("args") or {}
                res = ev.get("result") or {}
                if res.get("status") != "ok":
                    continue
                target_low = str(ev.get("target", "")).lower()
                url_low = str(args.get("url", "")).lower()
                app_low = str(args.get("app", "")).lower()

                if tool == "open_url" and "bilibili" in url_low:
                    self._mark("C1_bilibili_search", rel)
                if tool == "type_text" and "天气" in str(args.get("text", "")):
                    self._mark("C1_bilibili_search", rel)
                if tool == "launch_app" and app_low in ("ppt", "powerpoint", "powerpnt", "幻灯片"):
                    self._mark("C7_open_powerpoint", rel)

                after_video = self._video_opened_ts is not None and ts >= (self._video_opened_ts - 1.5)
                if after_video or "C2_open_video_page" in self.passed_at:
                    # C3: Scrub progress bar via drag or timeline click
                    is_progress_kw = any(k in target_low for k in ("进度", "progress", "timeline", "时间轴", "播放条"))
                    if tool == "drag" or (tool == "click" and is_progress_kw):
                        self._mark("C3_scrub_progress", rel)

                    # C4: Click Like button
                    if tool == "click" and any(k in target_low for k in ("点赞", "like", "大拇指", "赞")):
                        self._mark("C4_like_video", rel)

                    # Scroll down towards comments
                    if tool == "scroll" and int(args.get("dy", -5)) < 0:
                        if self._scrolled_after_video_ts is None:
                            self._scrolled_after_video_ts = ts

            elif kind in ("say", "done"):
                txt = str(ev.get("text", "")).strip()
                if len(txt) < 14:
                    continue
                low_txt = txt.lower()
                if txt.startswith(("视频总结", "视频内容总结")):
                    self.video_summary = txt
                    self._mark("C5_summarize_video", rel)
                    continue
                if txt.startswith(("评论区观察", "评论区总结", "评论区内容")):
                    self.comment_summary = txt
                    if self._scrolled_after_video_ts is not None:
                        self._mark("C6_browse_comments", rel)
                    continue

                if any(p in txt for p in ("正在打开", "先打开", "向下滚动查看", "现在启动")):
                    continue

                is_comment_talk = any(k in low_txt for k in ("评论", "网友", "留言", "讨论", "comment", "热评"))
                is_video_talk = any(
                    k in low_txt
                    for k in ("总结", "视频", "预报", "气温", "降雨", "暴雪", "台风", "气候", "讲解", "画面")
                )
                if "C2_open_video_page" in self.passed_at:
                    if is_comment_talk and self._scrolled_after_video_ts is not None:
                        if not self.comment_summary:
                            self.comment_summary = txt
                        self._mark("C6_browse_comments", rel)
                    elif is_video_talk and not self.video_summary:
                        self.video_summary = txt
                        self._mark("C5_summarize_video", rel)

    def finalize_with_ppt(self, ppt_info: Optional[PPTInspectionResult] = None) -> None:
        self.ppt_result = ppt_info if ppt_info is not None else inspect_live_powerpoint_slides()
        if self.ppt_result.running and self.ppt_result.slide_count >= 1:
            self._mark("C7_open_powerpoint")
        if self.ppt_result.passes_c8:
            self._mark("C8_author_arch_slides")


def run_preflight_check(cfg: Config) -> int:
    print("=== Nano-Skydive Long-Horizon Benchmark Pre-Flight Check ===")
    ppt_path = _win32_lookup_app_path("powerpnt.exe")
    chrome_path = _win32_lookup_app_path("chrome.exe") or _win32_lookup_app_path("msedge.exe")
    streamer = ScreenStreamer(monitor_index=cfg.monitor_index, max_dim=cfg.max_frame_dim, jpeg_quality=cfg.jpeg_quality)
    frame = streamer.capture_stream_frame(True)

    print(f"1. Primary Brain    : provider={cfg.provider}, model={cfg.openai_model}, base_url={cfg.openai_base_url}")
    print(f"2. API Key Present  : {'YES' if bool(cfg.openai_api_key or cfg.gemini_api_key) else 'NO (missing in .env!)'}")
    print(f"3. System-2 Grounder: {cfg.grounder}")
    print(f"4. Browser Detected : {chrome_path or 'Default OS webbrowser'}")
    print(f"5. PowerPoint Path  : {ppt_path or 'Not found in App Paths (will try PATH / WPS)'}")
    print(f"6. Display Capture  : {streamer.monitor_rect} -> {frame.width}x{frame.height} JPEG" if frame else "6. Display Capture: FAILED")
    return 0 if (ppt_path and (cfg.openai_api_key or cfg.gemini_api_key)) else 1


def _run_live_trial(
    trial_idx: int,
    base_cfg: Config,
    grounder_mode: str,
    max_steps: int,
    timeout_sec: float,
    voice_enabled: bool,
    show_hud: bool,
    reset_ppt: bool,
) -> TrialReport:
    if reset_ppt:
        close_unsaved_powerpoint_presentations()
        time.sleep(0.5)

    cfg = Config(
        provider="openai_compat",
        collab_mode=CollabMode.ACT,
        openai_api_key=base_cfg.openai_api_key,
        openai_base_url=base_cfg.openai_base_url,
        openai_model=base_cfg.openai_model,
        grounder=grounder_mode,
        grounder_base_url=base_cfg.grounder_base_url,
        grounder_api_key=base_cfg.grounder_api_key,
        grounder_model=base_cfg.grounder_model,
        dry_run=False,
        voice_enabled=voice_enabled,
        confirm_sensitive=False,
        verify_execution=True,
        stream_actions=True,
        max_steps=max_steps,
    )

    streamer = ScreenStreamer(
        monitor_index=cfg.monitor_index,
        max_dim=cfg.max_frame_dim,
        jpeg_quality=cfg.jpeg_quality,
    )
    mapper = CoordinateMapper(streamer.monitor_rect)

    app = None
    if show_hud:
        from PyQt6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication(sys.argv[:1])
        overlay: Any = SkydiveOverlay(streamer.monitor_rect, exclude_from_capture=True)
        overlay.show()
    else:
        overlay = NullOverlay()

    guard = SafetyGuard(takeover_threshold_px=180)
    guard.start_listeners()
    guard.set_state(AgentState.WATCHING, f"Long-Horizon Trial #{trial_idx}")

    actor = DesktopActor(
        mapper=mapper,
        guard=guard,
        emit_overlay=overlay.push,
        dry_run=False,
        collab_mode=CollabMode.ACT,
        confirm_sensitive=False,
        verify_execution=True,
        thumb_fn=streamer.quick_thumb,
    )
    grounder = VisualGrounder(cfg, streamer)
    dispatcher = ToolDispatcher(actor=actor, grounder=grounder, emit_overlay=overlay.push)

    grounded_count = 0
    orig_dispatch = dispatcher.dispatch

    async def counted_dispatch(name: str, raw_args: Optional[dict[str, Any]], epoch: Optional[int] = None) -> dict[str, Any]:
        nonlocal grounded_count
        res = await orig_dispatch(name, raw_args, epoch)
        if res.get("grounding") == "grounded":
            grounded_count += 1
        return res

    dispatcher.dispatch = counted_dispatch  # type: ignore[method-assign]

    evaluator = RealDesktopEvaluator()
    brain = OpenAICompatBrain(cfg, streamer, dispatcher, guard, overlay.push)
    all_traces: list[dict[str, Any]] = []
    worker_done = threading.Event()
    abort_reason = ""

    def worker_fn() -> None:
        nonlocal abort_reason
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        stop_ev = asyncio.Event()

        async def _poll_observer() -> None:
            t_start = time.monotonic()
            while not stop_ev.is_set():
                evaluator.poll_os_windows()
                evaluator.evaluate_trace(all_traces + brain.last_trace)
                if (time.monotonic() - t_start) >= timeout_sec:
                    abort_reason = f"Timeout ({timeout_sec:.0f}s)"
                    stop_ev.set()
                    guard.interrupt("Benchmark trial timeout")
                    return
                await asyncio.sleep(0.45)

        async def _drive() -> None:
            headers = {"Content-Type": "application/json"}
            if cfg.openai_api_key:
                headers["Authorization"] = f"Bearer {cfg.openai_api_key}"
            base_url = cfg.openai_base_url.rstrip("/")

            obs_task = asyncio.create_task(_poll_observer())
            try:
                await brain.run_task(STANDARD_BENCHMARK_PROMPT, base_url, headers, stop_ev)
                all_traces.extend(brain.last_trace)
                evaluator.poll_os_windows()
                evaluator.evaluate_trace(all_traces)
                evaluator.finalize_with_ppt()

                # One continuation pass if the model paused early before finishing PowerPoint slides
                if len(evaluator.passed_at) < 8 and not stop_ev.is_set() and guard.state not in (AgentState.STOPPED, AgentState.PAUSED):
                    missing = [desc for cid, desc in CHECKPOINTS if cid not in evaluator.passed_at]
                    nudge = (
                        f"长程任务尚未全部完成！当前剩余待完成环节：{missing}。\n"
                        "请从当前屏幕状态继续执行剩余环节（确保 PowerPoint 中至少有 2 页写入了 Nano-Skydive 架构特点的幻灯片），全部完成后输出 DONE:。"
                    )
                    cfg.max_steps = max(8, max_steps // 2)
                    await brain.run_task(nudge, base_url, headers, stop_ev)
                    all_traces.extend(brain.last_trace)
            finally:
                stop_ev.set()
                obs_task.cancel()

        try:
            loop.run_until_complete(_drive())
        finally:
            pending = [t for t in asyncio.all_tasks(loop) if not t.done()]
            for t in pending:
                t.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            try:
                loop.run_until_complete(grounder.aclose())
                loop.run_until_complete(loop.shutdown_asyncgens())
            finally:
                loop.close()
                worker_done.set()

    t0 = time.monotonic()
    th = threading.Thread(target=worker_fn, name=f"real-bench-{trial_idx}", daemon=True)
    th.start()

    while not worker_done.is_set():
        if app is not None:
            app.processEvents()
        if guard.state == AgentState.STOPPED and not abort_reason:
            abort_reason = "Emergency Stop (Double-Esc)"
        time.sleep(0.03)

    th.join(timeout=3.0)
    guard.stop_listeners()
    overlay.close()

    evaluator.poll_os_windows()
    evaluator.evaluate_trace(all_traces)
    evaluator.finalize_with_ppt()

    elapsed = round(time.monotonic() - t0, 2)
    act_events = [e for e in all_traces if e.get("kind") == "act"]
    done_cnt = len(evaluator.passed_at)
    return TrialReport(
        trial_index=trial_idx,
        model=cfg.openai_model,
        grounder=grounder_mode,
        passed_all=(done_cnt == len(CHECKPOINTS)),
        checkpoints_done=done_cnt,
        checkpoints_total=len(CHECKPOINTS),
        subgoal_rate_pct=round(100.0 * done_cnt / len(CHECKPOINTS), 1),
        checkpoint_times_sec=dict(evaluator.passed_at),
        elapsed_sec=elapsed,
        total_actions=len(act_events),
        grounded_actions=grounded_count,
        video_title_observed=evaluator.video_title,
        video_summary_spoken=evaluator.video_summary,
        comment_summary_spoken=evaluator.comment_summary,
        ppt_slide_count=evaluator.ppt_result.slide_count,
        ppt_slides_extracted=evaluator.ppt_result.slides_text,
        ppt_matched_keywords=evaluator.ppt_result.matched_keywords,
        abort_reason=abort_reason,
    )


def summarize_trials(suite_name: str, reports: list[TrialReport]) -> dict[str, Any]:
    n = max(1, len(reports))
    full_pass = sum(1 for r in reports if r.passed_all)
    avg_sub = sum(r.subgoal_rate_pct for r in reports) / n
    avg_time = sum(r.elapsed_sec for r in reports) / n
    avg_acts = sum(r.total_actions for r in reports) / n
    per_cp = {
        cid: f"{sum(1 for r in reports if cid in r.checkpoint_times_sec)}/{len(reports)}"
        for cid, _ in CHECKPOINTS
    }
    return {
        "suite": suite_name,
        "trials": len(reports),
        "full_pass": full_pass,
        "full_success_rate_pct": round(100.0 * full_pass / n, 1),
        "mean_checkpoint_rate_pct": round(avg_sub, 1),
        "mean_elapsed_sec": round(avg_time, 1),
        "mean_actions": round(avg_acts, 1),
        "per_checkpoint_pass": per_cp,
        "trials_detail": [asdict(r) for r in reports],
    }


def render_markdown_summary(summaries: list[dict[str, Any]]) -> str:
    lines = [
        "# Nano-Skydive Real-Desktop Long-Horizon Benchmark (`Bilibili + PowerPoint`)",
        "",
        "| Suite | Trials | Full Task SR (8/8) | Avg Checkpoint Progress | Avg Actions | Avg Time (s) |",
        "| :--- | :---: | :---: | :---: | :---: | :---: |",
    ]
    for s in summaries:
        lines.append(
            f"| **{s['suite']}** | {s['trials']} | **{s['full_success_rate_pct']}%** ({s['full_pass']}/{s['trials']}) "
            f"| **{s['mean_checkpoint_rate_pct']}%** | {s['mean_actions']} | {s['mean_elapsed_sec']}s |"
        )
    lines.append("")
    for s in summaries:
        lines.append(f"## Checkpoint Pass Breakdown — `{s['suite']}`")
        for cid, desc in CHECKPOINTS:
            lines.append(f"- `{s['per_checkpoint_pass'][cid]}` · **{desc}** (`{cid}`)")
        lines.append("")
        for t in s["trials_detail"]:
            lines.append(f"### Trial #{t['trial_index']} Artifacts (`{t['checkpoints_done']}/8` · `{t['elapsed_sec']}s`)")
            if t["video_title_observed"]:
                lines.append(f"- **Opened Bilibili Video**: `{t['video_title_observed']}`")
            if t["video_summary_spoken"]:
                lines.append(f"- **Spoken Video Summary**: {t['video_summary_spoken']}")
            if t["comment_summary_spoken"]:
                lines.append(f"- **Spoken Comment Summary**: {t['comment_summary_spoken']}")
            lines.append(
                f"- **PowerPoint Slides Verified via COM**: `{t['ppt_slide_count']}` slides "
                f"(matched keywords: `{t['ppt_matched_keywords']}`)"
            )
            for idx, stxt in enumerate(t["ppt_slides_extracted"], 1):
                lines.append(f"  - Slide {idx}: `{stxt[:180]}`")
            lines.append("")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Nano-Skydive Real-Desktop Long-Horizon Benchmark (Bilibili -> PowerPoint)")
    p.add_argument("--trials", type=int, default=1, help="Number of standardized trials to execute.")
    p.add_argument("--grounder", choices=["crop_zoom", "none", "openai_compat", "gemini"], help="Override System-2 grounder.")
    p.add_argument("--ab-grounder", action="store_true", help="Run A/B benchmark comparing `none` vs `crop_zoom`.")
    p.add_argument("--model", help="Override VLM model name.")
    p.add_argument("--max-steps", type=int, default=28, help="Max observation-action steps per trial.")
    p.add_argument("--timeout", type=float, default=300.0, help="Timeout in seconds per trial.")
    p.add_argument("--mute", action="store_true", help="Mute Edge-TTS spoken summaries during benchmark.")
    p.add_argument("--no-hud", action="store_true", help="Disable desktop HUD overlay during benchmark.")
    p.add_argument("--reset-ppt", action="store_true", help="Close unsaved scratch PowerPoint presentations before each trial.")
    p.add_argument("--dry-check", action="store_true", help="Verify local Browser, PowerPoint, DPI, and API readiness without running.")
    return p


def main(argv: Optional[list[str]] = None) -> int:
    enable_dpi_awareness()
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    load_dotenv()
    args = build_parser().parse_args(argv)

    base_cfg = Config()
    if args.model:
        base_cfg.openai_model = args.model

    if args.dry_check:
        return run_preflight_check(base_cfg)

    if not base_cfg.openai_api_key:
        print("[Benchmark Error] OPENAI_API_KEY is missing in .env.", file=sys.stderr)
        return 1

    suites: list[tuple[str, str]] = []
    if args.ab_grounder:
        suites.append((f"{base_cfg.openai_model} (grounder=none)", "none"))
        suites.append((f"{base_cfg.openai_model} (grounder=crop_zoom)", "crop_zoom"))
    else:
        g_mode = args.grounder or base_cfg.grounder or "crop_zoom"
        suites.append((f"{base_cfg.openai_model} (grounder={g_mode})", g_mode))

    print("======================================================================")
    print(" Nano-Skydive Long-Horizon Real-Desktop Benchmark (Bilibili -> PPT)")
    print(" Tip: Hands off mouse during run; press Esc twice anytime to abort.")
    print("======================================================================")

    summaries: list[dict[str, Any]] = []
    for suite_label, g_mode in suites:
        reports: list[TrialReport] = []
        for idx in range(1, max(1, args.trials) + 1):
            print(f"\n>>> Starting [{suite_label}] Trial {idx}/{args.trials} ...")
            rep = _run_live_trial(
                trial_idx=idx,
                base_cfg=base_cfg,
                grounder_mode=g_mode,
                max_steps=args.max_steps,
                timeout_sec=args.timeout,
                voice_enabled=not args.mute,
                show_hud=not args.no_hud,
                reset_ppt=args.reset_ppt or (idx > 1),
            )
            tag = "PASSED (8/8)" if rep.passed_all else f"PARTIAL ({rep.checkpoints_done}/8)"
            print(
                f"<<< Finished Trial {idx}: {tag} | Sub-Goal={rep.subgoal_rate_pct}% | "
                f"Actions={rep.total_actions} (grounded={rep.grounded_actions}) | Time={rep.elapsed_sec}s"
            )
            reports.append(rep)
        summaries.append(summarize_trials(suite_label, reports))

    md = render_markdown_summary(summaries)
    print("\n" + md)

    out_dir = Path(__file__).resolve().parent / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "latest_report.json").write_text(json.dumps(summaries, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "latest_report.md").write_text(md, encoding="utf-8")
    print(f"[Benchmark Report Saved] -> {out_dir / 'latest_report.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
