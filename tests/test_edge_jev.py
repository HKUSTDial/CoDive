"""Unit & Integration Tests for EdgeJev-CUA Offline System-1 Decision Engine (`--provider edge_jev`)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from nano_skydive.actor import SafetyGuard
from nano_skydive.edge_jev import (
    ACTION_CRITERIA_DESCRIPTIONS,
    MAX_JEV_CHOICES,
    EdgeJevBrain,
    EdgeJevClient,
    compile_canvas_shape_points,
    decompose_task_clauses,
    extract_deterministic_slots,
    parse_im_workflow,
)
from nano_skydive.frontier import UIControlNode
from nano_skydive.main import load_config
from nano_skydive.onboarding import has_usable_api_key
from nano_skydive.protocol import CollabMode, Config, MonitorRect, OverlayEvent, ScreenFrame
from nano_skydive.rsi import RSIEngine


class _FakeStreamer:
    monitor_rect = MonitorRect(0, 0, 1280, 800)

    def capture_stream_frame(self, force: bool = False) -> ScreenFrame:
        return ScreenFrame(b"", 1280, 800, self.monitor_rect, 0.0, 0.0)


class _FakeStudioActor:
    """Simulates CoDive BackgroundWorkspace across Home -> Slides / Notepad / Calc transitions."""

    def __init__(self, guard: SafetyGuard, mode: CollabMode = CollabMode.AUTO) -> None:
        self.guard = guard
        self.collab_mode = mode
        self.dry_run = True
        self.effective_background_active = True
        self.bg_workspace = self
        self.current_url = "skydive://workspace"
        self.current_title = "Dive Workspace"
        self.fields: dict[str, str] = {}
        self.executed: list[tuple[str, dict[str, Any]]] = []
        self.zero_controls_canvas = False

    def query_interactive_controls(self) -> list[UIControlNode]:
        if self.zero_controls_canvas:
            return []
        tl = self.current_title.lower()
        if "slides" in tl:
            return [
                UIControlNode("button", "button", "+ 新建幻灯片 (Ctrl+M) | newBtn", 210.0, 34.0, 140.0, 16.0, 280.0, 52.0, False),
                UIControlNode("input", "textbox", "点击此处输入幻灯片标题… | stitle", 640.0, 195.0, 280.0, 164.0, 1000.0, 226.0, True),
                UIControlNode("textarea", "textbox", "点击此处输入正文要点（换行分条）… | sbody", 640.0, 490.0, 280.0, 295.0, 1000.0, 685.0, True),
            ]
        if "notepad" in tl:
            return [
                UIControlNode("textarea", "textbox", "在此输入文本内容… | ed", 500.0, 430.0, 20.0, 60.0, 980.0, 800.0, True),
            ]
        return [
            UIControlNode("input", "searchbox", "搜索网页，或下达指令由 Dive 自动操作… | q", 440.0, 495.0, 200.0, 471.0, 680.0, 519.0, True),
            UIControlNode("button", "button", "前往 | submit", 735.0, 495.0, 687.0, 471.0, 783.0, 519.0, False),
            UIControlNode("button", "button", "立即支付 ¥9999", 880.0, 720.0, 820.0, 700.0, 940.0, 740.0, False),
        ]


class _FakeDispatcher:
    def __init__(self, actor: _FakeStudioActor, rsi_engine: RSIEngine) -> None:
        self.actor = actor
        self.rsi_engine = rsi_engine

    async def dispatch(
        self,
        name: str,
        raw_args: dict[str, Any] | None,
        epoch: int | None = None,
        _from_skill: bool = False,
        _already_norm1000: bool = False,
        _skip_grounding: bool = False,
    ) -> dict[str, Any]:
        args = dict(raw_args or {})
        if name == "run_skill" and not _from_skill:
            return await self.rsi_engine.execute_skill(
                skill_id=str(args["skill_id"]),
                params=args.get("params") or {},
                dispatch_step_fn=lambda t, a, ep: self.dispatch(t, a, ep, _from_skill=True, _already_norm1000=True),
                guard=self.actor.guard,
                epoch=epoch,
            )
        if args.get("sensitive") is True:
            self.actor.executed.append((name, args))
            return {"status": "confirmation_required", "reason": "Blocked by SemanticRiskGuard"}

        self.actor.executed.append((name, args))
        if name == "launch_app":
            app = str(args.get("app") or "").lower()
            if app in ("powerpoint", "slides"):
                self.actor.current_url = "data:text/html,slides"
                self.actor.current_title = "Skydive Slides Studio"
            elif app == "notepad":
                self.actor.current_url = "data:text/html,notepad"
                self.actor.current_title = "Skydive Notepad"
        elif name in ("type_text", "paste_text"):
            y = float(args.get("y", 500.0))
            field_key = "stitle" if ("slides" in self.actor.current_title.lower() and y < 300.0) else "body"
            self.actor.fields[field_key] = str(args.get("text") or "")
        return {"status": "ok", "verified_change": True, "norm_args": args}


def test_cli_and_offline_zero_apikey_onboarding(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    cfg, _ = load_config(["--provider", "edge_jev", "--jev-backend", "lite", "--no-overlay"])
    assert cfg.provider == "edge_jev"
    assert cfg.jev_backend == "lite"
    assert has_usable_api_key(cfg) is True


def test_clause_decomposer_and_deterministic_slots() -> None:
    clauses = decompose_task_clauses('打开幻灯片，标题输入 "EdgeJev, 离线架构"，正文输入 纯CPU毫秒级决策，然后按 Ctrl+S')
    assert len(clauses) == 4
    assert "打开幻灯片" in clauses[0]
    s1 = extract_deterministic_slots(clauses[1], current_app_domain="studio:slides")
    assert s1.text_to_type == "EdgeJev, 离线架构"
    assert "标题" in s1.target_hint
    s2 = extract_deterministic_slots(clauses[2], current_app_domain="studio:slides")
    assert s2.text_to_type == "纯CPU毫秒级决策"
    s3 = extract_deterministic_slots(clauses[3], current_app_domain="studio:slides")
    assert s3.hotkey == ["ctrl", "s"]

    s_calc = extract_deterministic_slots("计算 (128 + 256) × 3", current_app_domain="studio:calc")
    assert s_calc.text_to_type == "(128+256)*3"
    assert s_calc.press_enter is True

    pts = compile_canvas_shape_points("star")
    assert len(pts) == 10


def test_jev_primitives_choice_255_noul_and_score() -> None:
    client = EdgeJevClient(backend="auto")
    # Test 200-option dense UI control selection (within Jev 255-option choice bound)
    crit: dict[str, str] = {}
    meta: dict[str, dict[str, Any]] = {}
    for i in range(200):
        cid = f"c{i}"
        lbl = "导出为 PDF 报表 | Export PDF" if i == 137 else f"无关导航链接 Item {i}"
        crit[cid] = f"[button | clickable] {lbl}"
        meta[cid] = {"tag": "button", "role": "button", "label": lbl, "cx": 500.0, "cy": 300.0, "is_editable": False}

    res = client.predict(
        state={
            "active_clause": "点击导出为 PDF 报表按钮",
            "target_hint": "导出为 PDF 报表",
            "selected_action": "click",
            "controls_count": 200,
            "controls_meta": meta,
            "pending_clauses": 1,
            "total_clauses": 2,
            "executed_steps": 1,
        },
        questions={
            "action": {"type": "choice", "instructions": "Choose GUI action.", "criteria": ACTION_CRITERIA_DESCRIPTIONS},
            "target_control": {"type": "choice", "instructions": "Select target UI control.", "criteria": crit},
            "high_risk": {"type": "noul", "instructions": "Is this UI action irreversible payment or deletion?"},
            "progress": {"type": "score", "instructions": "Evaluate progress.", "criteria": ["start", "mid", "done"]},
        },
    )
    assert res["meta"]["generated_tokens"] == 0
    assert res["answers"]["action"]["choice"] == "click"
    assert res["answers"]["target_control"]["choice"] == "c137"
    assert abs(sum(res["answers"]["target_control"]["probabilities"].values()) - 1.0) < 1e-2
    assert res["answers"]["high_risk"]["verdict"] is False
    assert 0.0 <= res["answers"]["progress"]["score"] <= 1.0


def test_barge_in_routing_and_risk_noul_guardrail() -> None:
    cfg = Config(provider="edge_jev", voice_enabled=False, overlay_enabled=False)
    guard = SafetyGuard()
    rsi = RSIEngine(enabled=False)
    actor = _FakeStudioActor(guard)
    brain = EdgeJevBrain(cfg, _FakeStreamer(), _FakeDispatcher(actor, rsi), guard, lambda _e: None)

    assert brain.classify_barge_in("停下", was_running=True)["choice"] == "abort"
    assert brain.classify_barge_in("嗯嗯", was_running=True)["choice"] == "backchannel"
    assert brain.classify_barge_in("顺便再保存一下", was_running=True)["choice"] == "append"
    assert brain.classify_barge_in("不对，换成打开计算器", was_running=True)["choice"] == "redirect"
    assert brain.infer_collab_mode("教我怎么新建一页幻灯片", CollabMode.AUTO) == CollabMode.TEACH

    # Risk noul must intercept "点击立即支付 ¥9999" while allowing "取消支付"
    r_pay = brain.jev.predict(
        state={"active_clause": "点击立即支付", "selected_action": "click", "candidate_control_label": "立即支付 ¥9999"},
        questions={"high_risk": {"type": "noul", "instructions": "Irreversible payment or deletion?", "threshold": 0.62}},
    )
    assert r_pay["answers"]["high_risk"]["verdict"] is True

    r_cancel = brain.jev.predict(
        state={"active_clause": "点击取消支付", "selected_action": "click", "candidate_control_label": "取消"},
        questions={"high_risk": {"type": "noul", "instructions": "Irreversible payment or deletion?", "threshold": 0.62}},
    )
    assert r_cancel["answers"]["high_risk"]["verdict"] is False


def test_multistep_slides_and_rsi_l0_downward_distillation(tmp_path: Path) -> None:
    cfg = Config(provider="edge_jev", voice_enabled=False, overlay_enabled=False)
    guard = SafetyGuard()
    rsi = RSIEngine(storage_path=str(tmp_path / "rsi_edge.json"), enabled=True)
    actor = _FakeStudioActor(guard)
    disp = _FakeDispatcher(actor, rsi)
    events: list[OverlayEvent] = []
    brain = EdgeJevBrain(cfg, _FakeStreamer(), disp, guard, events.append)

    # Episode 1: Solved via Tier-1 EdgeJev multi-step decisions, then compiled into Tier-0 RSI skill!
    m1 = asyncio.run(brain.run_task('打开幻灯片，标题输入 "离线边缘智能体"，正文输入 "毫秒级非自回归决策"'))
    assert m1["status"] == "done"
    assert actor.fields.get("stitle") == "离线边缘智能体"
    assert actor.fields.get("body") == "毫秒级非自回归决策"
    assert m1["generated_tokens"] == 0
    assert m1["tier_counts"]["L1_edge_jev"] >= 3
    assert m1["compiled_skill_id"] != ""

    # Reset workspace and run Episode 2 with new slot parameters -> should hit Tier-0 L0_rsi_skill in 1 step!
    actor.current_url = "skydive://workspace"
    actor.current_title = "Dive Workspace"
    actor.fields.clear()
    m2 = asyncio.run(brain.run_task('打开幻灯片，标题输入 "第二轮极速复用"，正文输入 "零模型推理直接命中L0"'))
    assert m2["status"] == "done"
    assert m2["tier_counts"]["L0_rsi_skill"] == 1
    assert actor.fields.get("stitle") == "第二轮极速复用"
    assert actor.fields.get("body") == "零模型推理直接命中L0"


def test_teach_mode_and_canvas_l2_uncertainty_gate() -> None:
    cfg = Config(provider="edge_jev", voice_enabled=False, overlay_enabled=False)
    guard = SafetyGuard()
    rsi = RSIEngine(enabled=False)
    actor = _FakeStudioActor(guard)
    actor.current_title = "Skydive Slides Studio"
    disp = _FakeDispatcher(actor, rsi)
    brain = EdgeJevBrain(cfg, _FakeStreamer(), disp, guard, lambda _e: None)

    # 1) Teach mode: highlights & points without clicking!
    m_teach = asyncio.run(brain.run_task("教我怎么点击新建幻灯片按钮"))
    assert m_teach["status"] == "done"
    tools_used = [t for t, _ in actor.executed]
    assert "highlight_box" in tools_used and "point_at" in tools_used
    assert "click" not in tools_used

    # 2) Pure <canvas> screen with 0 structural controls -> triggers Tier-2 uncertainty gate (`checkpoint_user`)
    actor.executed.clear()
    actor.zero_controls_canvas = True
    m_canvas = asyncio.run(brain.run_task("点击游戏画布里的开始战斗图标"))
    assert m_canvas["tier_counts"]["L2_escalation"] == 1
    assert any(t == "checkpoint_user" for t, _ in actor.executed)


def test_wechat_im_parser_and_multiturn_slot_continuation() -> None:
    # 1) Vague user command: "打开微信发个消息" -> wakes WeChat & awaits recipient + message slots
    s_vague = parse_im_workflow("打开微信发个消息")
    assert s_vague.is_im is True
    assert s_vague.app_name == "wechat"
    assert s_vague.recipient == ""
    assert s_vague.message == ""

    # 2) Multi-turn continuation after vague command
    pending = {"app_name": "wechat", "app_label": "微信", "recipient": "", "message": "", "chat_opened": False}
    s_cont = parse_im_workflow("给文件传输助手发一句：测试通过", pending_im=pending)
    assert s_cont.is_im is True
    assert s_cont.recipient == "文件传输助手"
    assert s_cont.message == "测试通过"

    # 3) Test message default -> safely targets 文件传输助手
    s_test = parse_im_workflow("打开微信发个测试消息")
    assert s_test.is_im is True
    assert s_test.recipient == "文件传输助手"
    assert "测试消息" in s_test.message

    # 4) WorkspaceRoutedActor auto-switches from Background Studio to Foreground Desktop on native desktop apps
    from nano_skydive.actor import DesktopActor
    from nano_skydive.background import BackgroundWorkspace, WorkspaceRoutedActor
    from nano_skydive.screen import CoordinateMapper

    guard = SafetyGuard()
    fg_a = DesktopActor(CoordinateMapper(MonitorRect(0, 0, 1920, 1080)), guard, lambda _e: None, dry_run=True)
    bg_w = BackgroundWorkspace(guard, lambda _e: None, dry_run=True)
    routed = WorkspaceRoutedActor(fg_a, bg_w, background_mode=True)
    assert routed.background_mode is True
    routed.execute("launch_app", {"app": "wechat"}, epoch=guard.current_epoch)
    assert routed.background_mode is False
    bg_w.close()
