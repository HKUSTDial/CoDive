"""Tests for 2026-12-24 Patrol Upgrades: Semantic Streaming Imitation (PR #1 Phase-1) & Full-Duplex Turn-Taking."""

from __future__ import annotations

import time
from typing import Any

import numpy as np
from pynput import mouse

from nano_skydive import audio as audio_mod
from nano_skydive.audio import AudioDuplex, VoiceListener, is_incomplete_clause
from nano_skydive.brain import classify_followup_intent, is_backchannel_utterance
from nano_skydive.frontier import StructuralGrounder, UIControlNode
from nano_skydive.imitate import (
    DemoStep,
    ProactivePatternDetector,
    TrajectoryRecorder,
    build_imitation_prompt,
    normalize_control_signature,
)
from nano_skydive.protocol import MonitorRect
from nano_skydive.screen import CoordinateMapper, ScreenStreamer


def test_structural_hit_test_and_pre_action_semantic_imitation() -> None:
    # Nested container + tight inner button: hit_test_control must pick the tightest inner control
    outer_card = UIControlNode("div", "region", "Invoice Card #1", 300.0, 250.0, 100.0, 150.0, 500.0, 350.0)
    inner_btn = UIControlNode("button", "button", "Approve #1 | btn_app_1", 420.0, 240.0, 380.0, 220.0, 460.0, 260.0)
    controls = [outer_card, inner_btn]

    hit = StructuralGrounder.hit_test_control(415.0, 238.0, controls)
    assert hit is not None and hit.label == "Approve #1 | btn_app_1"

    # Slight edge miss within max_pad=8.0 still resolves to nearby control when not inside another
    near_hit = StructuralGrounder.hit_test_control(465.0, 240.0, [inner_btn], max_pad=8.0)
    assert near_hit is not None and near_hit.role == "button"
    assert StructuralGrounder.hit_test_control(600.0, 600.0, [inner_btn], max_pad=8.0) is None

    # Pre-action capture on mouse-down: even if clicking destroys/closes the button before mouse-up,
    # TrajectoryRecorder preserves the control that was actually clicked!
    live_controls: list[Any] = [inner_btn]

    def provider() -> list[Any]:
        return list(live_controls)

    rec = TrajectoryRecorder(
        streamer=ScreenStreamer(),
        mapper=CoordinateMapper(MonitorRect(0, 0, 1000, 1000)),
        controls_provider=provider,
    )
    rec.recording = True
    rec._on_click(420, 240, mouse.Button.left, pressed=True)
    # Simulate UI mutating / menu closing immediately upon mouse-down
    live_controls.clear()
    rec._on_click(420, 240, mouse.Button.left, pressed=False)

    steps = rec.stop_recording()
    assert len(steps) == 1
    assert steps[0].target_role == "button"
    assert "Approve #1" in steps[0].target_desc

    prompt = build_imitation_prompt(steps)
    assert "#1 click [button: Approve #1" in prompt
    rec.close()


def test_layout_invariant_semantic_pattern_detector() -> None:
    assert normalize_control_signature("button", "Approve Row 12 | row_12_btn") == "button:approve row #"

    alerts: list[str] = []
    det = ProactivePatternDetector(on_pattern_detected=lambda desc, _s: alerts.append(desc))

    # Simulate 2-column Masonry grid OR shifted window (+520px X shift between item 1 and item 2):
    # Pure geometric X-column bucketing would fail here (x=180 vs x=700), but semantic signatures match!
    masonry_steps = [
        DemoStep(1, "click", x=180, y=220, target_role="button", target_desc="Approve Item 1"),
        DemoStep(2, "click", x=260, y=220, target_role="button", target_desc="Archive Item 1"),
        DemoStep(3, "click", x=700, y=220, target_role="button", target_desc="Approve Item 2"),
        DemoStep(4, "click", x=780, y=220, target_role="button", target_desc="Archive Item 2"),
    ]
    for st in masonry_steps:
        det.feed(st)
    assert len(alerts) == 1 and "2 步操作循环" in alerts[0]


def test_backchannel_immunity_in_full_duplex_arbiter() -> None:
    for ack in ("嗯", "嗯嗯", "好的", "知道了", "uh-huh", "mm-hmm", "yeah", "got it!"):
        assert is_backchannel_utterance(ack) is True
        assert classify_followup_intent(ack, was_running=True) == "backchannel"
        # When idle (not running), typing/saying a short token still follows normal idle handling
        assert classify_followup_intent(ack, was_running=False) == "new"

    # Real actionable commands must never be swallowed as backchannels
    assert is_backchannel_utterance("停一下") is False
    assert classify_followup_intent("停一下", was_running=True) == "abort"
    assert classify_followup_intent("顺便点个赞", was_running=True) == "append"
    assert classify_followup_intent("不对，换成柱状图", was_running=True) == "redirect"


def test_incomplete_clause_syntactic_coalescing_and_audio_ducking(monkeypatch) -> None:
    # 1. Zero-dependency dangling clause detection (Chinese & English)
    assert is_incomplete_clause("帮我点一下那个") is True
    assert is_incomplete_clause("把图表颜色换成") is True
    assert is_incomplete_clause("然后") is True
    assert is_incomplete_clause("please switch to") is True
    assert is_incomplete_clause("click on the") is True

    assert is_incomplete_clause("把图表颜色换成深海蓝") is False
    assert is_incomplete_clause("打开后台浏览器") is False
    assert is_incomplete_clause("please switch to bar chart") is False
    assert is_incomplete_clause("然后。") is False  # explicit terminal punctuation

    # 2. VoiceListener._asr_loop clause coalescing across mid-thought pause + timeout fallback
    emitted: list[str] = []
    statuses: list[str] = []
    fake_segments = iter(["把标题改成", "年度复盘报告", "帮我打开那个"])
    monkeypatch.setattr(audio_mod, "transcribe_pcm16", lambda _pcm, _sr=16000: next(fake_segments, ""))

    listener = VoiceListener(
        on_transcript=emitted.append,
        on_barge_in=lambda: None,
        on_status=lambda s, _spk: statuses.append(s),
        clause_hold_sec=0.18,
    )
    listener._active = True
    listener._asr_q.put_nowait(b"\x01\x00" * 400)
    listener._asr_q.put_nowait(b"\x01\x00" * 400)

    import threading

    t = threading.Thread(target=listener._asr_loop, daemon=True)
    t.start()
    time.sleep(0.08)
    # First two chunks ("把标题改成" + "年度复盘报告") coalesce immediately into one complete command!
    assert emitted == ["把标题改成 年度复盘报告"]

    # Lone dangling clause ("帮我打开那个") flushes cleanly once clause_hold_sec (0.18s) expires
    listener._asr_q.put_nowait(b"\x01\x00" * 400)
    time.sleep(0.32)
    listener._active = False
    listener._asr_q.put_nowait(None)
    t.join(timeout=1.0)
    assert emitted == ["把标题改成 年度复盘报告", "帮我打开那个"]
    assert any("聆听续接中" in s for s in statuses)

    # 3. Non-destructive AudioDuplex soft ducking
    duplex = AudioDuplex(enabled=False)
    duplex.has_output = True
    tone = (np.full(320, 10000, dtype=np.int16)).tobytes()
    duplex.enqueue_playback(tone + tone)
    duplex.set_ducking(True, gain=0.25)

    out_ducked = bytearray(640)
    duplex._speaker_callback(memoryview(out_ducked), 320, None, None)
    samples_ducked = np.frombuffer(bytes(out_ducked), dtype=np.int16)
    assert 2400 <= int(np.mean(samples_ducked)) <= 2600

    duplex.set_ducking(False)
    out_full = bytearray(640)
    duplex._speaker_callback(memoryview(out_full), 320, None, None)
    samples_full = np.frombuffer(bytes(out_full), dtype=np.int16)
    assert int(np.mean(samples_full)) == 10000
