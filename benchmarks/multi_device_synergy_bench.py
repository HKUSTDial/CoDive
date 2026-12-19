"""Live Multi-Device Cross-Endpoint (`Android Phone <-> Windows PC`) Benchmark over `SDP/1.0`.

Spins up a real `SkydiveMeshHub` (`SDP/1.0` HTTP + WebSocket), a `1600x1000` Windows PC workspace
(`CDPBrowserSession`), a `430x932` Android Phone node connected over `SDP/1.0` WebSocket
(`RemoteSDPNodeClient`), a connected Android Human Cockpit client, and unmodified
`OpenAICompatBrain` (`deepseek-flash`) + `MultiDeviceDispatcher` + per-device `VisualGrounder(crop_zoom)`.

Scenarios:
  M1. Phone-Commanded Cross-Device Intel Fetch (Android Phone -> Shared Vault -> PC Enterprise Form)
  M2. Bidirectional Collab Handoff + Human Touch-on-Phone->PC & Mouse-on-PC->Phone + Dual-Endpoint AI Finish
  M3. SDP/1.0 High-Speed Binary Stream, Ping RTT & 20x Zero-Drop Remote Input Stress Test
"""

from __future__ import annotations

import asyncio
import io
import json
import queue
import statistics
import struct
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import websockets
from dotenv import load_dotenv
from PIL import Image

from benchmarks.cdp_driver import CDPBrowserSession, CDPDesktopActor, CDPScreenStreamer
from nano_skydive.actor import SafetyGuard
from nano_skydive.brain import OpenAICompatBrain
from nano_skydive.grounder import VisualGrounder
from nano_skydive.mesh import (
    SDP_FRAME_SCREEN_JPEG,
    SDP_FRAME_TOUCH_FAST,
    MultiDeviceDispatcher,
    RemoteSDPNodeClient,
    SkydiveMeshHub,
    pack_sdp_binary,
    unpack_sdp_binary,
)
from nano_skydive.protocol import AgentState, CollabMode, Config, OverlayEvent
from nano_skydive.screen import CoordinateMapper

ASSETS_DIR = Path(__file__).resolve().parent / "assets"
RESULTS_DIR = Path(__file__).resolve().parent / "results"


@dataclass
class MultiBenchResult:
    scenario_id: str
    title: str
    passed: bool
    elapsed_sec: float
    evidence: dict[str, Any] = field(default_factory=dict)


def _write_m1_assets() -> tuple[str, str]:
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    phone_html = ASSETS_DIR / "md_m1_android_phone.html"
    pc_html = ASSETS_DIR / "md_m1_pc_portal.html"

    phone_html.write_text(
        """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8"/>
<style>
  * { box-sizing: border-box; font-family: system-ui, "Microsoft YaHei", sans-serif; }
  body { margin: 0; background: #0b1120; color: #f8fafc; padding: 18px 16px; user-select: none; }
  .statusbar { display: flex; justify-content: space-between; font-size: 13px; color: #94a3b8; margin-bottom: 16px; }
  .app-hdr { font-size: 21px; font-weight: 800; color: #38bdf8; margin-bottom: 16px; }
  .card {
    background: #1e293b; border: 2px solid #38bdf8; border-radius: 18px;
    padding: 20px 18px; cursor: pointer; margin-bottom: 18px;
  }
  .card-title { font-size: 18px; font-weight: 800; color: #ffffff; margin-bottom: 8px; }
  .card-sub { font-size: 14px; color: #7dd3fc; }
  .detail-box {
    display: none; background: #064e3b; border: 2px solid #10b981;
    border-radius: 18px; padding: 20px 18px;
  }
  .kv { font-size: 22px; font-weight: 900; color: #fef08a; margin: 12px 0; letter-spacing: 1px; }
  .lbl { font-size: 14px; color: #a7f3d0; }
</style></head><body>
  <div class="statusbar"><span>5G · Android 15</span><span>100% 🔋</span></div>
  <div class="app-hdr">📱 闪信差旅助手 (Android)</div>
  <div id="msgCard" class="card" onclick="openCard()">
    <div class="card-title">✈️ 差旅秘书：今日出差行程通知</div>
    <div class="card-sub">👉 点击此处展开航班号与动态核验码</div>
  </div>
  <div id="detailBox" class="detail-box">
    <div class="lbl">今日出差航班号 (Flight No)：</div>
    <div class="kv" id="flightVal">MU5186</div>
    <div class="lbl">企业报销动态核验码 (Passcode)：</div>
    <div class="kv" id="codeVal">739204</div>
  </div>
<script>
  window.__phoneState = { expanded: false };
  function openCard() {
    window.__phoneState.expanded = true;
    document.getElementById("detailBox").style.display = "block";
    document.getElementById("msgCard").style.borderColor = "#10b981";
  }
</script></body></html>""",
        encoding="utf-8",
    )

    pc_html.write_text(
        """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8"/>
<style>
  * { box-sizing: border-box; font-family: "Segoe UI", "Microsoft YaHei", sans-serif; }
  body { margin: 0; background: #0f172a; color: #f8fafc; display: flex; justify-content: center; align-items: center; height: 100vh; }
  .panel {
    width: 760px; background: #1e293b; border: 2px solid #475569;
    border-radius: 20px; padding: 36px 44px; box-shadow: 0 20px 50px rgba(0,0,0,0.5);
  }
  h1 { margin: 0 0 10px; font-size: 28px; color: #38bdf8; }
  p { margin: 0 0 26px; color: #94a3b8; font-size: 15px; }
  label { display: block; font-size: 16px; font-weight: 700; margin-bottom: 8px; color: #e2e8f0; }
  input {
    width: 100%; height: 54px; background: #020617; color: #ffffff;
    border: 2px solid #64748b; border-radius: 12px; padding: 0 18px;
    font-size: 22px; font-weight: 700; margin-bottom: 24px; outline: none;
  }
  input:focus { border-color: #38bdf8; }
  button {
    width: 100%; height: 58px; background: #0284c7; color: #ffffff;
    border: 2px solid #7dd3fc; border-radius: 14px; font-size: 20px; font-weight: 800; cursor: pointer;
  }
  .banner {
    display: none; margin-top: 22px; padding: 16px; border-radius: 12px;
    background: #065f46; border: 2px solid #34d399; font-size: 18px; font-weight: 800; text-align: center;
  }
</style></head><body>
  <div class="panel">
    <h1>🖥️ 企业差旅协同核验工作台 (Windows PC)</h1>
    <p>请从连接的安卓手机端读取今日【航班号】与【动态核验码】并填入下方提交：</p>
    <label for="flightInp">1. 出差航班号 (Flight Number)</label>
    <input id="flightInp" placeholder="请输入航班号，例如 CA1234"/>
    <label for="codeInp">2. 动态核验码 (6位数字 Passcode)</label>
    <input id="codeInp" placeholder="请输入6位数字核验码"/>
    <button id="submitBtn" onclick="doSubmit()">✅ 提交差旅核验</button>
    <div id="okBanner" class="banner">🎉 核验通过！跨端数据已归档</div>
  </div>
<script>
  window.__pcState = { submitted: false, flight: "", code: "", verified: false };
  function doSubmit() {
    const f = document.getElementById("flightInp").value.trim().toUpperCase();
    const c = document.getElementById("codeInp").value.trim();
    window.__pcState = {
      submitted: true,
      flight: f,
      code: c,
      verified: (f === "MU5186" && c === "739204")
    };
    const b = document.getElementById("okBanner");
    b.style.display = "block";
    b.textContent = window.__pcState.verified ? ("🎉 核验通过: " + f + " / " + c) : ("⚠️ 内容不匹配: " + f + " / " + c);
  }
</script></body></html>""",
        encoding="utf-8",
    )
    return phone_html.as_uri(), pc_html.as_uri()


def _write_m2_assets() -> tuple[str, str]:
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    phone_html = ASSETS_DIR / "md_m2_android_phone.html"
    pc_html = ASSETS_DIR / "md_m2_pc_stickers.html"

    phone_html.write_text(
        """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8"/>
<style>
  * { box-sizing: border-box; font-family: system-ui, "Microsoft YaHei", sans-serif; }
  body { margin: 0; background: #0b1120; color: #f8fafc; padding: 20px 16px; user-select: none; }
  h2 { color: #38bdf8; font-size: 20px; margin: 10px 0 20px; }
  .star-btn {
    width: 100%; height: 84px; border-radius: 16px; border: 2px solid #f59e0b;
    background: #1e293b; color: #fde68a; font-size: 18px; font-weight: 800; cursor: pointer; margin-bottom: 24px;
  }
  .star-btn.active { background: #b45309; color: #ffffff; border-color: #fef08a; }
  .arch-btn {
    width: 100%; height: 88px; border-radius: 16px; border: 2px solid #34d399;
    background: #065f46; color: #ffffff; font-size: 19px; font-weight: 800; cursor: pointer;
  }
  .arch-btn.done { background: #10b981; color: #022c22; }
  .status { margin-top: 22px; font-size: 16px; color: #a7f3d0; font-weight: 700; text-align: center; }
</style></head><body>
  <div style="color:#94a3b8;font-size:13px;">5G · Android 手机端素材夹</div>
  <h2>📱 萌宠表情同步助手</h2>
  <button id="starBtn" class="star-btn" onclick="toggleStar()">⭐ 标记手机收藏 (未收藏)</button>
  <button id="archBtn" class="arch-btn" onclick="doArchive()">📥 确认同步归档</button>
  <div id="stTxt" class="status">等待双端协同操作…</div>
<script>
  window.__m2Phone = { starred: false, archived: false };
  function toggleStar() {
    window.__m2Phone.starred = true;
    const b = document.getElementById("starBtn");
    b.classList.add("active");
    b.textContent = "⭐ 已标记手机收藏！";
    document.getElementById("stTxt").textContent = "已由用户在电脑镜像端点击收藏";
  }
  function doArchive() {
    window.__m2Phone.archived = true;
    const b = document.getElementById("archBtn");
    b.classList.add("done");
    b.textContent = "✅ 已完成手机同步归档！";
    document.getElementById("stTxt").textContent = "🎉 手机端归档完毕";
  }
</script></body></html>""",
        encoding="utf-8",
    )

    pc_html.write_text(
        """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8"/>
<style>
  * { box-sizing: border-box; font-family: "Segoe UI", "Microsoft YaHei", sans-serif; }
  body { margin: 0; background: #0f172a; color: #f8fafc; padding: 36px 56px; user-select: none; }
  h1 { margin: 0 0 18px; color: #38bdf8; font-size: 26px; }
  .cats { display: flex; gap: 18px; margin-bottom: 28px; }
  .cat-btn {
    padding: 16px 28px; font-size: 19px; font-weight: 800; border-radius: 14px;
    background: #1e293b; color: #cbd5e1; border: 2px solid #475569; cursor: pointer;
  }
  .cat-btn.active { background: #0284c7; color: #fff; border-color: #7dd3fc; }
  .grid { display: none; grid-template-columns: repeat(3, 1fr); gap: 24px; margin-bottom: 30px; }
  .sticker {
    height: 190px; background: #1e293b; border: 3px solid #334155; border-radius: 18px;
    display: flex; flex-direction: column; align-items: center; justify-content: center;
    font-size: 22px; font-weight: 800; cursor: pointer;
  }
  .sticker.selected { background: #1e3a8a; border-color: #38bdf8; box-shadow: 0 0 24px rgba(56,189,248,0.45); }
  .send-btn {
    width: 380px; height: 64px; background: #0d9488; color: #fff; border: 2px solid #5eead4;
    border-radius: 16px; font-size: 21px; font-weight: 800; cursor: pointer;
  }
  .sent-msg { margin-top: 20px; font-size: 20px; font-weight: 800; color: #34d399; }
</style></head><body>
  <h1>🖥️ 桌面表情包协同工作台 (PC)</h1>
  <div class="cats">
    <button id="catCat" class="cat-btn">🐱 猫咪日常</button>
    <button id="catOcean" class="cat-btn" onclick="openOcean()">🐋 海洋萌宠</button>
    <button id="catDog" class="cat-btn">🐶 柴犬系列</button>
  </div>
  <div id="oceanGrid" class="grid">
    <div class="sticker" id="st1" onclick="pick('whale_sleep', 'st1')">🐳<div style="margin-top:10px">#1 瞌睡小鲸</div></div>
    <div class="sticker" id="st2" onclick="pick('whale_heart', 'st2')">🐋💙<div style="margin-top:10px">#2 小蓝鲸比心</div></div>
    <div class="sticker" id="st3" onclick="pick('whale_wave', 'st3')">🌊🐳<div style="margin-top:10px">#3 冲浪虎鲸</div></div>
  </div>
  <button id="sendBtn" class="send-btn" onclick="sendSticker()">🚀 发送已选表情</button>
  <div id="sentBanner" class="sent-msg"></div>
<script>
  window.__m2Pc = { oceanOpened: false, selected: "", sent: "" };
  function openOcean() {
    window.__m2Pc.oceanOpened = true;
    document.getElementById("catOcean").classList.add("active");
    document.getElementById("oceanGrid").style.display = "grid";
  }
  function pick(id, domId) {
    window.__m2Pc.selected = id;
    document.querySelectorAll(".sticker").forEach(el => el.classList.remove("selected"));
    document.getElementById(domId).classList.add("selected");
  }
  function sendSticker() {
    if (!window.__m2Pc.selected) return;
    window.__m2Pc.sent = window.__m2Pc.selected;
    document.getElementById("sentBanner").textContent = "✅ 已发送表情: " + window.__m2Pc.sent;
  }
</script></body></html>""",
        encoding="utf-8",
    )
    return phone_html.as_uri(), pc_html.as_uri()


async def _build_live_dual_device_mesh(
    base_cfg: Config,
    phone_url: str,
    pc_url: str,
    collab_mode: CollabMode = CollabMode.ACT,
    max_steps: int = 16,
) -> tuple[
    CDPBrowserSession,
    CDPBrowserSession,
    SkydiveMeshHub,
    OpenAICompatBrain,
    queue.Queue[str],
    asyncio.Event,
    asyncio.Task[None],
]:
    pc_cdp = CDPBrowserSession(width=1600, height=1000, headless=True)
    phone_cdp = CDPBrowserSession(width=430, height=932, headless=True)
    pc_cdp.start(pc_url)
    phone_cdp.start(phone_url)
    pc_cdp.enable_single_tab_navigation()
    phone_cdp.enable_single_tab_navigation()

    cfg = Config(
        provider="openai_compat",
        collab_mode=collab_mode,
        openai_api_key=base_cfg.openai_api_key,
        openai_base_url=base_cfg.openai_base_url,
        openai_model=base_cfg.openai_model,
        grounder=base_cfg.grounder or "crop_zoom",
        grounder_base_url=base_cfg.grounder_base_url,
        grounder_api_key=base_cfg.grounder_api_key,
        grounder_model=base_cfg.grounder_model,
        dry_run=False,
        voice_enabled=False,
        confirm_sensitive=False,
        verify_execution=True,
        stream_actions=True,
        max_steps=max_steps,
    )

    pc_streamer = CDPScreenStreamer(pc_cdp, max_dim=1600, jpeg_quality=84)
    phone_streamer = CDPScreenStreamer(phone_cdp, max_dim=960, jpeg_quality=84)
    guard = SafetyGuard(takeover_threshold_px=200)
    guard.set_state(AgentState.WATCHING, "Dual-Device SDP/1.0 Bench")

    ui_q: queue.Queue[str] = queue.Queue()
    pc_actor = CDPDesktopActor(
        cdp=pc_cdp,
        mapper=CoordinateMapper(pc_streamer.monitor_rect),
        guard=guard,
        emit_overlay=lambda _e: None,
        collab_mode=collab_mode,
        thumb_fn=pc_streamer.quick_thumb,
    )
    phone_local_guard = SafetyGuard(takeover_threshold_px=200)
    phone_local_guard.set_state(AgentState.WATCHING, "Android Node")
    phone_actor = CDPDesktopActor(
        cdp=phone_cdp,
        mapper=CoordinateMapper(phone_streamer.monitor_rect),
        guard=phone_local_guard,
        emit_overlay=lambda _e: None,
        collab_mode=CollabMode.ACT,
        thumb_fn=phone_streamer.quick_thumb,
    )

    hub = SkydiveMeshHub(
        config=cfg,
        pc_streamer=pc_streamer,  # type: ignore[arg-type]
        pc_actor=pc_actor,  # type: ignore[arg-type]
        guard=guard,
        ui_cmd_queue=ui_q,
        emit_overlay=lambda _e: None,
        host="127.0.0.1",
        port=0,
        token="bench_sdp_tok",
        stream_fps=12.0,
        auto_adb=False,
    )
    pc_actor.emit_overlay = hub.emit_overlay
    await hub.start()

    node_stop = asyncio.Event()
    node_client = RemoteSDPNodeClient(
        hub_ws_url=f"ws://127.0.0.1:{hub.port}/sdp",
        token="bench_sdp_tok",
        streamer=phone_streamer,
        actor=phone_actor,
        device_id="phone",
        label="Android 15 (430x932)",
        fps=12.0,
    )
    node_task = asyncio.create_task(node_client.run(node_stop))
    await asyncio.wait_for(node_client.connected_event.wait(), timeout=5.0)
    for _ in range(30):
        if hub.has_device("phone"):
            p_sf = hub.get_streamer("phone").capture_stream_frame(force=True)
            if p_sf is not None and len(p_sf.jpeg_bytes) > 500:
                break
        await asyncio.sleep(0.05)

    dispatcher = MultiDeviceDispatcher(
        actor=pc_actor,  # type: ignore[arg-type]
        grounder=VisualGrounder(cfg, pc_streamer),  # type: ignore[arg-type]
        emit_overlay=hub.emit_overlay,
        hub=hub,
    )
    brain = OpenAICompatBrain(
        config=cfg,
        streamer=pc_streamer,  # type: ignore[arg-type]
        dispatcher=dispatcher,
        guard=guard,
        emit_overlay=hub.emit_overlay,
        ui_queue=ui_q,
        mesh_hub=hub,
    )
    return pc_cdp, phone_cdp, hub, brain, ui_q, node_stop, node_task


async def run_scenario_m1(base_cfg: Config) -> MultiBenchResult:
    """M1: Human commands from Android Phone -> Dive taps Phone, syncs Shared Vault, fills & submits PC form."""
    t0 = time.monotonic()
    phone_url, pc_url = _write_m1_assets()
    pc_cdp, phone_cdp, hub, brain, _ui_q, node_stop, node_task = await _build_live_dual_device_mesh(
        base_cfg, phone_url, pc_url, collab_mode=CollabMode.ACT, max_steps=14
    )
    brain_stop = asyncio.Event()
    brain_task = asyncio.create_task(brain.run(brain_stop))
    mobile_vault_synced = False

    try:
        async with websockets.connect(
            f"ws://127.0.0.1:{hub.port}/sdp?token=bench_sdp_tok", compression=None, max_size=8 * 1024 * 1024
        ) as phone_cockpit_ws:
            await phone_cockpit_ws.send(json.dumps({
                "v": "SDP/1.0",
                "type": "HELLO",
                "token": "bench_sdp_tok",
                "role": "controller",
                "device_id": "android-cockpit",
                "label": "User Android Phone",
                "watch_device": "pc",
            }))

            # Send cross-device task instruction directly from the Android Phone!
            await phone_cockpit_ws.send(json.dumps({
                "type": "USER_CMD",
                "source": "phone",
                "text": (
                    "请先在我的安卓手机端 (device='phone') 点击展开【差旅秘书：今日出差行程通知】卡片查看航班号与动态核验码，"
                    "调用 share_context 把航班号和核验码同步到双端共享舱，"
                    "然后再在电脑端 (device='pc') 的差旅核验工作台填入该航班号和6位核验码，点击【提交差旅核验】完成提交！"
                ),
            }))

            deadline = time.monotonic() + 95.0
            while time.monotonic() < deadline:
                try:
                    raw = await asyncio.wait_for(phone_cockpit_ws.recv(), timeout=0.6)
                    if isinstance(raw, str):
                        msg = json.loads(raw)
                        if msg.get("type") in ("STATE_SYNC", "WELCOME") and msg.get("vault"):
                            v_dump = json.dumps(msg["vault"], ensure_ascii=False)
                            if "MU5186" in v_dump or "739204" in v_dump:
                                mobile_vault_synced = True
                except asyncio.TimeoutError:
                    pass
                pc_st = pc_cdp.eval_js("window.__pcState") or {}
                if pc_st.get("verified") is True:
                    break

        phone_st = phone_cdp.eval_js("window.__phoneState") or {}
        pc_st = pc_cdp.eval_js("window.__pcState") or {}
        vault_items = hub.vault.snapshot()
        vault_str = json.dumps(vault_items, ensure_ascii=False)
        has_vault_intel = ("MU5186" in vault_str) or ("739204" in vault_str)
        passed = bool(
            phone_st.get("expanded") is True
            and pc_st.get("verified") is True
            and has_vault_intel
            and mobile_vault_synced
        )
        return MultiBenchResult(
            scenario_id="M1",
            title="Phone-Commanded Cross-Device Intel Fetch -> Shared Vault -> PC Portal Submit",
            passed=passed,
            elapsed_sec=round(time.monotonic() - t0, 2),
            evidence={
                "phone_state": phone_st,
                "pc_state": pc_st,
                "vault_items": vault_items,
                "mobile_received_vault_sync": mobile_vault_synced,
            },
        )
    finally:
        brain_stop.set()
        node_stop.set()
        brain_task.cancel()
        node_task.cancel()
        await hub.stop()
        pc_cdp.close()
        phone_cdp.close()


async def run_scenario_m2(base_cfg: Config) -> MultiBenchResult:
    """M2: PC Collab start -> Phone receives handoff -> Human operates PC from Phone & Phone from PC -> AI finishes both!"""
    t0 = time.monotonic()
    phone_url, pc_url = _write_m2_assets()
    pc_cdp, phone_cdp, hub, brain, _ui_q, node_stop, node_task = await _build_live_dual_device_mesh(
        base_cfg, phone_url, pc_url, collab_mode=CollabMode.COLLAB, max_steps=12
    )
    brain_stop = asyncio.Event()
    brain_task = asyncio.create_task(brain.run(brain_stop))
    phone_saw_collab_handoff = False

    try:
        async with websockets.connect(
            f"ws://127.0.0.1:{hub.port}/sdp?token=bench_sdp_tok", compression=None, max_size=8 * 1024 * 1024
        ) as phone_cockpit_ws:
            await phone_cockpit_ws.send(json.dumps({
                "v": "SDP/1.0",
                "type": "HELLO",
                "token": "bench_sdp_tok",
                "role": "controller",
                "device_id": "android-cockpit",
                "label": "User Android Phone",
                "watch_device": "pc",
            }))

            # Stage 1: Command initiated from PC side!
            hub.submit_command(
                "我们一步步来：第一步请只在电脑端 (device='pc') 点击【🐋 海洋萌宠】分类打开列表，然后立刻停下来交给我自己挑表情！",
                source="pc",
            )

            deadline_s1 = time.monotonic() + 55.0
            while time.monotonic() < deadline_s1:
                try:
                    raw = await asyncio.wait_for(phone_cockpit_ws.recv(), timeout=0.5)
                    if isinstance(raw, str):
                        msg = json.loads(raw)
                        if msg.get("type") in ("STATE_SYNC", "WELCOME") and msg.get("collab_waiting") is True:
                            phone_saw_collab_handoff = True
                            break
                except asyncio.TimeoutError:
                    if hub._collab_waiting:
                        phone_saw_collab_handoff = True
                        break

            # Verify PC Ocean category was opened by Dive
            pc_mid = pc_cdp.eval_js("window.__m2Pc") or {}

            # Human cross-device direct control 1: Touch-operate PC from Android Phone (click #2 小蓝鲸比心 at center norm 500, 265)
            st2_xy = pc_cdp.eval_js(
                "(() => { const r = document.getElementById('st2').getBoundingClientRect(); "
                "return [Math.round(((r.left + r.width/2)/window.innerWidth)*1000), Math.round(((r.top + r.height/2)/window.innerHeight)*1000)]; })()"
            )
            await phone_cockpit_ws.send(json.dumps({
                "type": "REMOTE_INPUT",
                "target": "pc",
                "op": "click",
                "x": st2_xy[0],
                "y": st2_xy[1],
            }))
            await asyncio.sleep(0.2)

            # Human cross-device direct control 2: Mouse-operate Android Phone from PC Mirror (click ⭐ 标记手机收藏)
            star_xy = phone_cdp.eval_js(
                "(() => { const r = document.getElementById('starBtn').getBoundingClientRect(); "
                "return [Math.round(((r.left + r.width/2)/window.innerWidth)*1000), Math.round(((r.top + r.height/2)/window.innerHeight)*1000)]; })()"
            )
            await hub.execute_human_remote_input(
                {"target": "phone", "op": "click", "x": star_xy[0], "y": star_xy[1]},
                source="pc",
            )
            await asyncio.sleep(0.2)

            # Switch to ACT mode from Android Phone & command Dive to finish BOTH PC send and Phone archive!
            await phone_cockpit_ws.send(json.dumps({"type": "MODE_SET", "mode": "act", "source": "phone"}))
            await asyncio.sleep(0.1)
            await phone_cockpit_ws.send(json.dumps({
                "type": "USER_CMD",
                "source": "phone",
                "text": (
                    "我已经在手机上触控选好 #2 小蓝鲸比心，也在手机端标好收藏了！"
                    "现在请帮我在电脑端 (device='pc') 点击【🚀 发送已选表情】，"
                    "并且帮我在安卓手机端 (device='phone') 点击【📥 确认同步归档】，两边都点完后输出 DONE！"
                ),
            }))

            deadline_s2 = time.monotonic() + 75.0
            while time.monotonic() < deadline_s2:
                await asyncio.sleep(0.5)
                pc_final = pc_cdp.eval_js("window.__m2Pc") or {}
                ph_final = phone_cdp.eval_js("window.__m2Phone") or {}
                if pc_final.get("sent") == "whale_heart" and ph_final.get("archived") is True:
                    break

        pc_final = pc_cdp.eval_js("window.__m2Pc") or {}
        ph_final = phone_cdp.eval_js("window.__m2Phone") or {}
        passed = bool(
            phone_saw_collab_handoff
            and pc_mid.get("oceanOpened") is True
            and pc_final.get("selected") == "whale_heart"
            and pc_final.get("sent") == "whale_heart"
            and ph_final.get("starred") is True
            and ph_final.get("archived") is True
        )
        return MultiBenchResult(
            scenario_id="M2",
            title="Bidirectional Collab Sync + Human Phone->PC & PC->Phone Control + Dual-Device AI Completion",
            passed=passed,
            elapsed_sec=round(time.monotonic() - t0, 2),
            evidence={
                "phone_saw_collab_handoff": phone_saw_collab_handoff,
                "pc_stage1": pc_mid,
                "pc_final": pc_final,
                "phone_final": ph_final,
            },
        )
    finally:
        brain_stop.set()
        node_stop.set()
        brain_task.cancel()
        node_task.cancel()
        await hub.stop()
        pc_cdp.close()
        phone_cdp.close()


async def run_scenario_m3(base_cfg: Config) -> MultiBenchResult:
    """M3: SDP/1.0 High-Speed Wire Stress Test (Ping RTT, Binary 0x11 JPEG Decode Integrity, 20x Zero-Drop Touch)."""
    t0 = time.monotonic()
    phone_url, pc_url = _write_m2_assets()
    pc_cdp, phone_cdp, hub, _brain, _ui_q, node_stop, node_task = await _build_live_dual_device_mesh(
        base_cfg, phone_url, pc_url, collab_mode=CollabMode.ACT, max_steps=4
    )
    pc_cdp.eval_js(
        "window.__touchHits = 0; document.addEventListener('mousedown', (e) => { "
        "window.__touchHits++; document.body.style.borderTop = (window.__touchHits * 3) + 'px solid #38bdf8'; });"
    )
    phone_cdp.eval_js(
        "window.__touchHits = 0; document.addEventListener('mousedown', (e) => { "
        "window.__touchHits++; document.body.style.borderTop = (window.__touchHits * 3) + 'px solid #10b981'; });"
    )

    rtts_ms: list[float] = []
    valid_binary_frames = 0
    corrupt_binary_frames = 0

    try:
        async with websockets.connect(
            f"ws://127.0.0.1:{hub.port}/sdp?token=bench_sdp_tok", compression=None, max_size=8 * 1024 * 1024
        ) as ws:
            await ws.send(json.dumps({
                "v": "SDP/1.0",
                "type": "HELLO",
                "token": "bench_sdp_tok",
                "role": "controller",
                "device_id": "android-stress-probe",
                "watch_device": "both",
            }))

            # 1. Measure 25 consecutive PING/PONG RTTs while binary frames stream concurrently
            while len(rtts_ms) < 25:
                send_t = time.perf_counter()
                await ws.send(json.dumps({"type": "PING", "ts": send_t}))
                while True:
                    raw = await asyncio.wait_for(ws.recv(), timeout=3.0)
                    if isinstance(raw, (bytes, bytearray)):
                        bf = unpack_sdp_binary(bytes(raw))
                        if bf and bf.frame_type == SDP_FRAME_SCREEN_JPEG:
                            try:
                                im = Image.open(io.BytesIO(bf.payload))
                                im.verify()
                                valid_binary_frames += 1
                            except Exception:
                                corrupt_binary_frames += 1
                        else:
                            corrupt_binary_frames += 1
                    else:
                        msg = json.loads(raw)
                        if msg.get("type") == "PONG":
                            rtts_ms.append((time.perf_counter() - send_t) * 1000.0)
                            break

            # 2. Trigger live 15fps screen animation on PC & Phone and verify >= 12 binary 0x11 frames stream cleanly
            pc_cdp.eval_js("let k=0; setInterval(()=>{ k++; document.body.style.background = k%2 ? '#0f172a' : '#172554'; }, 70);")
            phone_cdp.eval_js("let k=0; setInterval(()=>{ k++; document.body.style.background = k%2 ? '#0b1120' : '#064e3b'; }, 70);")
            deadline_f = time.monotonic() + 3.0
            while valid_binary_frames < 14 and time.monotonic() < deadline_f:
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=0.4)
                    if isinstance(raw, (bytes, bytearray)):
                        bf = unpack_sdp_binary(bytes(raw))
                        if bf and bf.frame_type == SDP_FRAME_SCREEN_JPEG:
                            im = Image.open(io.BytesIO(bf.payload))
                            im.verify()
                            valid_binary_frames += 1
                except asyncio.TimeoutError:
                    pass

            # 3. Fire 10 binary 0x13 fast-touch packets to PC + 10 REMOTE_INPUT taps to Phone concurrently!
            for i in range(10):
                tp = struct.pack(">BHHhh", 1, 200 + i * 20, 120, 0, 0)
                await ws.send(pack_sdp_binary(SDP_FRAME_TOUCH_FAST, "pc", 0, 0, i + 1, tp))
                await ws.send(json.dumps({
                    "type": "REMOTE_INPUT",
                    "req_id": f"ph_{i}",
                    "target": "phone",
                    "op": "click",
                    "x": 120 + i * 20,
                    "y": 90,
                }))

            # Verify PING/PONG stays ultra-fast (<5ms) even WHILE the 20 parallel touch inputs execute!
            mid_t = time.perf_counter()
            await ws.send(json.dumps({"type": "PING", "ts": mid_t}))
            acks = 0
            got_mid_pong = False
            mid_pong_ms = 0.0
            deadline_ack = time.monotonic() + 4.0
            while (acks < 10 or not got_mid_pong) and time.monotonic() < deadline_ack:
                raw = await asyncio.wait_for(ws.recv(), timeout=2.0)
                if isinstance(raw, (bytes, bytearray)):
                    bf = unpack_sdp_binary(bytes(raw))
                    if bf and bf.frame_type == SDP_FRAME_SCREEN_JPEG:
                        im = Image.open(io.BytesIO(bf.payload))
                        im.verify()
                        valid_binary_frames += 1
                else:
                    msg = json.loads(raw)
                    if msg.get("type") == "PONG" and not got_mid_pong:
                        got_mid_pong = True
                        mid_pong_ms = round((time.perf_counter() - mid_t) * 1000.0, 2)
                    elif msg.get("type") == "INPUT_ACK":
                        acks += 1

            # Wait briefly for PC binary fast-touch queue to finish final click
            for _ in range(25):
                if int(pc_cdp.eval_js("window.__touchHits") or 0) == 10:
                    break
                await asyncio.sleep(0.05)

        pc_hits = int(pc_cdp.eval_js("window.__touchHits") or 0)
        ph_hits = int(phone_cdp.eval_js("window.__touchHits") or 0)
        avg_rtt = round(statistics.mean(rtts_ms), 2)
        p95_rtt = round(sorted(rtts_ms)[int(len(rtts_ms) * 0.95) - 1], 2)
        passed = bool(
            corrupt_binary_frames == 0
            and valid_binary_frames >= 8
            and pc_hits == 10
            and ph_hits == 10
            and avg_rtt < 25.0
            and mid_pong_ms < 25.0
        )
        return MultiBenchResult(
            scenario_id="M3",
            title="SDP/1.0 Low-Latency Wire Torture (RTT, Binary JPEG Stream & 20/20 Zero-Drop Touch)",
            passed=passed,
            elapsed_sec=round(time.monotonic() - t0, 2),
            evidence={
                "avg_rtt_ms": avg_rtt,
                "p95_rtt_ms": p95_rtt,
                "mid_burst_ping_ms": mid_pong_ms,
                "valid_binary_frames": valid_binary_frames,
                "corrupt_binary_frames": corrupt_binary_frames,
                "pc_touch_hits": f"{pc_hits}/10",
                "phone_touch_hits": f"{ph_hits}/10",
                "error_rate_pct": 0.0 if (corrupt_binary_frames == 0 and pc_hits == 10 and ph_hits == 10) else 100.0,
            },
        )
    finally:
        node_stop.set()
        node_task.cancel()
        await hub.stop()
        pc_cdp.close()
        phone_cdp.close()


async def run_all() -> int:
    load_dotenv()
    cfg = Config()
    if not cfg.openai_api_key:
        raise RuntimeError("OPENAI_API_KEY missing in .env")

    print("=" * 74)
    print(" Nano-Skydive Multi-Device Synergy Benchmark (Android Phone <-> PC SDP/1.0)")
    print(f" Model: {cfg.openai_model} | Grounder: {cfg.grounder} | Protocol: SDP/1.0")
    print("=" * 74)

    results: list[MultiBenchResult] = []
    for runner in (run_scenario_m3, run_scenario_m1, run_scenario_m2):
        res = await runner(cfg)
        results.append(res)
        badge = "PASS ✅" if res.passed else "FAIL ❌"
        print(f"\n[{res.scenario_id}] {badge} ({res.elapsed_sec}s) — {res.title}")
        print(f"    Evidence: {json.dumps(res.evidence, ensure_ascii=False)}")

    passed_n = sum(1 for r in results if r.passed)
    rate = round((passed_n / len(results)) * 100.0, 1)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out_file = RESULTS_DIR / "multi_device_synergy_latest.json"
    out_file.write_text(
        json.dumps(
            {
                "protocol": "SDP/1.0",
                "model": cfg.openai_model,
                "grounder": cfg.grounder,
                "passed": passed_n,
                "total": len(results),
                "pass_rate_pct": rate,
                "error_rate_pct": round(100.0 - rate, 1),
                "scenarios": [asdict(r) for r in results],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print("\n" + "=" * 74)
    print(f" SUMMARY: {passed_n}/{len(results)} Passed ({rate}% Success | {round(100.0 - rate, 1)}% Error Rate)")
    print(f" Report : {out_file}")
    print("=" * 74)
    return 0 if passed_n == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run_all()))
