"""End-to-End (E2E) task simulations across Spreadsheet/Excel, Browser, File Manager, and Mid-Task Interrupt."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from nano_skydive.actor import DesktopActor, SafetyGuard
from nano_skydive.brain import ActionStreamParser, ToolDispatcher
from nano_skydive.grounder import VisualGrounder
from nano_skydive.protocol import CollabMode, Config, MonitorRect, OverlayEvent
from nano_skydive.screen import CoordinateMapper, ScreenStreamer


class VirtualDesktopHarness:
    """Deterministic E2E GUI harness binding normalized 0..1000 hitboxes to real stateful widgets & disk files."""

    def __init__(self, tmp_path: Path) -> None:
        self.tmp_path = tmp_path
        self.events: list[OverlayEvent] = []
        self.mapper = CoordinateMapper(MonitorRect(0, 0, 1000, 1000))
        self.guard = SafetyGuard()
        self.guard.set_state(self.guard.state.__class__.WATCHING)
        self.actor = DesktopActor(
            mapper=self.mapper,
            guard=self.guard,
            emit_overlay=self.events.append,
            dry_run=True,
        )
        self.dispatcher = ToolDispatcher(
            actor=self.actor,
            grounder=VisualGrounder(Config(dry_run=True), ScreenStreamer()),
            emit_overlay=self.events.append,
        )
        # Application states
        self.focused_widget: str = ""
        self.browser_url: str = "about:blank"
        self.browser_results: list[str] = []
        self.excel_rows: list[tuple[str, int]] = [("Q1", 120), ("Q2", 185), ("Q3", 240), ("Q4", 310)]
        self.excel_summary: str = ""
        self.excel_chart: str = "none"
        self.selected_file: Path | None = None

    async def run_stream(self, sse_chunks: list[str], epoch: int | None = None) -> list[dict[str, Any]]:
        parser = ActionStreamParser()
        results: list[dict[str, Any]] = []
        ep = self.guard.current_epoch if epoch is None else epoch
        for chunk in sse_chunks:
            for kind, ev in parser.feed(chunk):
                if kind == "act":
                    res = await self.exec_action(ev["tool"], ev["args"], ep)
                    results.append(res)
        for kind, ev in parser.flush():
            if kind == "act":
                res = await self.exec_action(ev["tool"], ev["args"], ep)
                results.append(res)
        return results

    async def exec_action(self, name: str, args: dict[str, Any], epoch: int) -> dict[str, Any]:
        res = await self.dispatcher.dispatch(name, args, epoch)
        if res.get("status") != "ok":
            return res
        # Route normalized coordinates to stateful desktop apps
        if name == "click":
            self._route_click(float(args["x"]), float(args["y"]))
        elif name == "type_text":
            if args.get("x") is not None and args.get("y") is not None:
                self._route_click(float(args["x"]), float(args["y"]))
            self._route_type(str(args["text"]), bool(args.get("press_enter", False)))
        elif name == "hotkey":
            keys = [k.lower() for k in args.get("keys", [])]
            if keys == ["ctrl", "l"]:
                self.focused_widget = "browser_addr"
        return res

    def _route_click(self, x: float, y: float) -> None:
        if 100 <= x <= 800 and 40 <= y <= 90:
            self.focused_widget = "browser_addr"
        elif 200 <= x <= 360 and 150 <= y <= 210:
            total = sum(v for _, v in self.excel_rows)
            self.excel_summary = f"Total={total}, YoY=+158%"
        elif 380 <= x <= 540 and 150 <= y <= 210:
            self.excel_chart = "line_chart"
        elif 560 <= x <= 720 and 150 <= y <= 210:
            self.excel_chart = "bar_chart"
        elif 100 <= x <= 350 and 400 <= y <= 480:
            self.selected_file = self.tmp_path / "draft.txt"
        elif 400 <= x <= 600 and 400 <= y <= 480 and self.selected_file and self.selected_file.exists():
            archived = self.tmp_path / "archive" / "Q4_Report_Final.txt"
            archived.parent.mkdir(parents=True, exist_ok=True)
            self.selected_file.rename(archived)
            self.selected_file = archived

    def _route_type(self, text: str, enter: bool) -> None:
        if self.focused_widget == "browser_addr":
            self.browser_url = text
            if enter:
                self.browser_results = [f"Top results for: {text}"]


@pytest.mark.asyncio
async def test_e2e_spreadsheet_analysis_and_chart_generation(tmp_path: Path) -> None:
    """E2E Demo 1 (Talk & Act): Streaming ACT: directives analyze Q1-Q4 sales and build chart."""
    h = VirtualDesktopHarness(tmp_path)
    chunks = [
        "SAY: Calculating Q1-Q4 revenue summary and generating chart.\n",
        'ACT: {"tool": "click", "x": 280, "y": 180, "target": "Analyze Sum Button"}\n',
        'ACT: {"tool": "click", "x": 640, "y": 180, "target": "Insert Bar Chart Button"}\n',
    ]
    res = await h.run_stream(chunks)
    assert all(r["status"] == "ok" for r in res)
    assert h.excel_summary == "Total=855, YoY=+158%"
    assert h.excel_chart == "bar_chart"


@pytest.mark.asyncio
async def test_e2e_teach_me_pivot_table_guidance(tmp_path: Path) -> None:
    """E2E Demo 2 (Teach Me): Guides user visually with boxes/arrows while blocking OS takeover clicks."""
    h = VirtualDesktopHarness(tmp_path)
    h.actor.collab_mode = CollabMode.TEACH
    chunks = [
        "SAY: First open the Insert ribbon, then click PivotTable.\n",
        'ACT: {"tool": "highlight_box", "x1": 180, "y1": 140, "x2": 370, "y2": 220, "label": "1. Insert -> PivotTable"}\n',
        'ACT: {"tool": "click", "x": 280, "y": 180, "target": "PivotTable button"}\n',
    ]
    res = await h.run_stream(chunks)
    assert res[0]["status"] == "ok"
    assert res[1]["status"] == "guided_only"
    # Verify Teach Me did NOT trigger actual button click mutation!
    assert h.excel_summary == ""
    assert any(e.kind == "box" for e in h.events)
    assert any(e.kind == "pointer" for e in h.events)


@pytest.mark.asyncio
async def test_e2e_browser_cjk_search_workflow(tmp_path: Path) -> None:
    """E2E Browser workflow: Focus address bar via Ctrl+L, type CJK query '数据智能体', and navigate."""
    h = VirtualDesktopHarness(tmp_path)
    chunks = [
        'ACT: {"tool": "hotkey", "keys": ["ctrl", "l"]}\n',
        'ACT: {"tool": "type_text", "text": "https://search.example/q=数据智能体", "press_enter": true}\n',
    ]
    res = await h.run_stream(chunks)
    assert all(r["status"] == "ok" for r in res)
    assert h.browser_url == "https://search.example/q=数据智能体"
    assert h.browser_results == ["Top results for: https://search.example/q=数据智能体"]


@pytest.mark.asyncio
async def test_e2e_file_manager_archive_workflow(tmp_path: Path) -> None:
    """E2E File management workflow: Select local draft file and archive/rename on disk."""
    draft = tmp_path / "draft.txt"
    draft.write_text("Q4 revenue = 855M", encoding="utf-8")
    h = VirtualDesktopHarness(tmp_path)
    chunks = [
        'ACT: {"tool": "click", "x": 200, "y": 440, "target": "draft.txt file item"}\n',
        'ACT: {"tool": "click", "x": 500, "y": 440, "target": "Archive & Rename button"}\n',
    ]
    res = await h.run_stream(chunks)
    assert all(r["status"] == "ok" for r in res)
    archived = tmp_path / "archive" / "Q4_Report_Final.txt"
    assert archived.exists() and not draft.exists()
    assert archived.read_text(encoding="utf-8") == "Q4 revenue = 855M"


@pytest.mark.asyncio
async def test_e2e_interrupt_anytime_mid_task_redirect(tmp_path: Path) -> None:
    """E2E Demo 3 (Interrupt Anytime & Work With Me): Cancel old chart plan mid-flight and follow new instruction."""
    h = VirtualDesktopHarness(tmp_path)
    epoch_1 = h.guard.current_epoch

    # Step 1 of old plan executes (analyzes sum)
    await h.exec_action("click", {"x": 280, "y": 180, "target": "Analyze Sum"}, epoch_1)
    assert h.excel_summary == "Total=855, YoY=+158%"

    # User interrupts mid-sentence BEFORE old plan clicks Line Chart: "Wait, make a Bar Chart and let me pick export!"
    epoch_2 = h.guard.interrupt("User interrupted: switch to Bar Chart!")

    # Stale action from epoch_1 (Line Chart) arrives late and MUST be dropped!
    stale = await h.exec_action("click", {"x": 460, "y": 180, "target": "Line Chart"}, epoch_1)
    assert stale["status"] == "interrupted"
    assert h.excel_chart == "none"

    # Fresh redirected plan under epoch_2 executes Bar Chart + Work-With-Me user checkpoint!
    new_chunks = [
        'ACT: {"tool": "click", "x": 640, "y": 180, "target": "Bar Chart"}\n',
        'ACT: {"tool": "checkpoint_user", "x": 500, "y": 440, "label": "Choose export destination"}\n',
    ]
    res_new = await h.run_stream(new_chunks, epoch=epoch_2)
    assert all(r["status"] == "ok" for r in res_new)
    assert h.excel_chart == "bar_chart"
    assert any(e.kind == "pointer" and "Your turn:" in e.payload.get("label", "") for e in h.events)


def test_bilibili_powerpoint_long_horizon_evaluator_and_com_parser() -> None:
    """Verify standardized 8-checkpoint Bilibili + PowerPoint benchmark evaluator & strict PPT COM slide scoring."""
    import time
    from benchmarks.long_horizon_bench import (
        RealDesktopEvaluator,
        is_bilibili_video_title,
        parse_ppt_com_json,
    )

    # Homepage and search index titles MUST NOT falsely trigger C2 (video playback page)
    assert is_bilibili_video_title("哔哩哔哩 (゜-゜)つロ 干杯~-bilibili - Google Chrome") is False
    assert is_bilibili_video_title("天气 - 搜索结果_哔哩哔哩_bilibili - Google Chrome") is False
    assert is_bilibili_video_title("全国未来三天强降雨天气预报解读_哔哩哔哩_bilibili - Google Chrome") is True

    ev = RealDesktopEvaluator()
    # C1: Search page
    ev.poll_os_windows(["天气 - 搜索结果_哔哩哔哩_bilibili - Google Chrome"])
    assert "C1_bilibili_search" in ev.passed_at
    assert "C2_open_video_page" not in ev.passed_at

    # C2: Real weather video page opened
    ev.poll_os_windows(["全国未来三天强降雨天气预报解读_哔哩哔哩_bilibili - Google Chrome"])
    assert "C2_open_video_page" in ev.passed_at

    now = time.monotonic()
    trace = [
        {"kind": "act", "ts": now + 0.1, "tool": "drag", "args": {"x1": 220, "y1": 620, "x2": 520, "y2": 620}, "target": "视频进度条", "result": {"status": "ok"}},
        {"kind": "act", "ts": now + 0.2, "tool": "click", "args": {"x": 180, "y": 710}, "target": "视频下方点赞大拇指按钮", "result": {"status": "ok"}},
        {"kind": "say", "ts": now + 0.3, "text": "视频总结：该视频详细解读了未来三天南方强降雨与气温变化趋势。"},
        {"kind": "act", "ts": now + 0.4, "tool": "scroll", "args": {"x": 450, "y": 650, "dy": -8}, "target": "评论区", "result": {"status": "ok"}},
        {"kind": "say", "ts": now + 0.5, "text": "评论区观察：网友们主要在讨论周末出门要不要带伞以及各地降温体感。"},
    ]
    ev.evaluate_trace(trace)
    for cid in ("C3_scrub_progress", "C4_like_video", "C5_summarize_video", "C6_browse_comments"):
        assert cid in ev.passed_at

    # 1-slide incomplete PPT MUST NOT pass C8
    incomplete_ppt = parse_ppt_com_json({
        "running": True,
        "presentation_name": "演示文稿1",
        "slide_count": 1,
        "slides_text": ["Nano-Skydive 报告"],
    })
    ev.finalize_with_ppt(incomplete_ppt)
    assert "C7_open_powerpoint" in ev.passed_at
    assert "C8_author_arch_slides" not in ev.passed_at

    # >=2 genuine architecture slides pass C8
    valid_ppt = parse_ppt_com_json({
        "running": True,
        "presentation_name": "演示文稿1",
        "slide_count": 2,
        "slides_text": [
            "Nano-Skydive 架构特点报告 | 全双工实时语音视觉桌面智能体",
            "核心架构特点 | 1. System-1 + crop_zoom 局部放大双脑定位\n2. 流式 FIFO ACT 零等待执行\n3. 随时插话打断与 Teach/Collab 四大协作模式",
        ],
    })
    ev.finalize_with_ppt(valid_ppt)
    assert "C8_author_arch_slides" in ev.passed_at
    assert len(ev.passed_at) == 8

