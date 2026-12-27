"""Zero-Install Android Mobile Touch & Voice Cockpit PWA for CoDive (`SDP/1.0`).

Served directly by `SkydiveMeshHub` over LAN HTTP (`http://<PC-LAN-IP>:8765/?token=...`) with zero
external CDN dependencies (<30ms load time, 60fps canvas binary JPEG renderer, direct touch control,
Android voice barge-in, lockstep mode/collab sync, and bidirectional Shared Context Vault).
"""

from __future__ import annotations

import json


def build_pwa_manifest_json() -> bytes:
    manifest = {
        "name": "CoDive Mobile Cockpit",
        "short_name": "CoDive",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#0A0A0C",
        "theme_color": "#0A0A0C",
        "orientation": "portrait",
    }
    return json.dumps(manifest, ensure_ascii=False).encode("utf-8")


def render_mobile_cockpit_html(default_token: str = "", host_label: str = "Windows PC") -> bytes:
    html = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no, viewport-fit=cover"/>
<meta name="theme-color" content="#060b16"/>
<meta name="mobile-web-app-capable" content="yes"/>
<meta name="apple-mobile-web-app-capable" content="yes"/>
<link rel="manifest" href="/manifest.json"/>
<title>CoDive · 多端协同驾驶舱</title>
<style>
  :root {
    --bg: #0A0A0C;
    --card: rgba(28, 28, 30, 0.88);
    --border: rgba(255, 255, 255, 0.14);
    --cyan: #0A84FF;
    --indigo: #5E5CE6;
    --emerald: #30D158;
    --amber: #FF9F0A;
    --rose: #FF453A;
    --text: #F5F5F7;
    --muted: #8E8E93;
  }
  * { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
  html, body {
    margin: 0; padding: 0; width: 100%; height: 100%;
    background: var(--bg); color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "PingFang SC", system-ui, sans-serif;
    overflow: hidden; overscroll-behavior: none; -webkit-font-smoothing: antialiased;
  }
  .app {
    display: flex; flex-direction: column; height: 100dvh;
    padding-top: env(safe-area-inset-top, 0px);
    padding-bottom: env(safe-area-inset-bottom, 6px);
  }
  /* Top Status Bar */
  .topbar {
    display: flex; align-items: center; justify-content: space-between;
    padding: 8px 12px; background: rgba(10, 15, 29, 0.96);
    border-bottom: 1px solid var(--border); gap: 8px; flex-shrink: 0;
  }
  .brand { display: flex; align-items: center; gap: 7px; min-width: 0; }
  .dot {
    width: 10px; height: 10px; border-radius: 50%; background: var(--cyan);
    box-shadow: 0 0 10px var(--cyan); flex-shrink: 0;
  }
  .state-txt { font-size: 13px; font-weight: 700; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .rtt-badge {
    font-size: 11px; color: #7dd3fc; background: rgba(2, 132, 199, 0.22);
    border: 1px solid rgba(56, 189, 248, 0.35); padding: 2px 7px; border-radius: 999px; white-space: nowrap;
  }
  .top-actions { display: flex; gap: 6px; flex-shrink: 0; }
  .btn-mini {
    border: 1px solid var(--border); background: #1e293b; color: var(--text);
    border-radius: 9px; padding: 6px 10px; font-size: 12px; font-weight: 700; cursor: pointer;
  }
  .btn-mini.stop { background: rgba(153, 27, 27, 0.85); color: #fecaca; border-color: rgba(248, 113, 113, 0.45); }
  .btn-mini.paused { background: #d97706; color: #fff; }
  /* Device & Vault Tabs */
  .tabs {
    display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 4px;
    padding: 5px; margin: 6px 10px 4px; background: rgba(255, 255, 255, 0.08);
    border-radius: 12px; flex-shrink: 0;
  }
  .tab {
    border: none; background: transparent;
    color: var(--muted); border-radius: 9px; padding: 7px 6px;
    font-size: 12px; font-weight: 600; text-align: center; cursor: pointer;
  }
  .tab.active {
    background: rgba(245, 245, 247, 0.95); color: #111114;
  }
  /* Viewport Stage */
  .stage {
    position: relative; flex: 1; min-height: 170px; background: #020617;
    display: flex; align-items: center; justify-content: center; overflow: hidden;
  }
  #screenCanvas {
    width: 100%; height: 100%; touch-action: none; display: block;
  }
  .stage-hint {
    position: absolute; bottom: 8px; left: 10px; right: 10px;
    display: flex; justify-content: space-between; align-items: center;
    pointer-events: none; font-size: 11px; color: rgba(226, 232, 240, 0.72);
  }
  .pill-overlay {
    background: rgba(2, 6, 23, 0.75); padding: 3px 8px; border-radius: 8px;
    border: 1px solid rgba(148, 163, 184, 0.2);
  }
  /* Phone offline / ADB quick pair overlay */
  .phone-setup {
    position: absolute; inset: 12px; background: rgba(15, 23, 42, 0.95);
    border: 1px solid var(--border); border-radius: 14px; padding: 16px;
    display: none; flex-direction: column; justify-content: center; gap: 10px; z-index: 8;
  }
  .phone-setup h3 { margin: 0; font-size: 15px; color: var(--cyan); }
  .phone-setup p { margin: 0; font-size: 12px; color: var(--muted); line-height: 1.45; }
  .row-inline { display: flex; gap: 7px; }
  .inp {
    flex: 1; background: rgba(2, 6, 23, 0.9); color: var(--text);
    border: 1px solid rgba(148, 163, 184, 0.35); border-radius: 10px;
    padding: 9px 11px; font-size: 13px; outline: none;
  }
  .inp:focus { border-color: var(--cyan); }
  .btn-primary {
    background: #0284c7; color: #fff; border: 1px solid #38bdf8;
    border-radius: 10px; padding: 0 14px; font-size: 13px; font-weight: 700; cursor: pointer; white-space: nowrap;
  }
  /* Vault View */
  .vault-pane {
    position: absolute; inset: 0; background: #070d1b; padding: 12px;
    display: none; flex-direction: column; gap: 10px; overflow-y: auto; z-index: 9;
  }
  .vault-list { display: flex; flex-direction: column; gap: 8px; flex: 1; overflow-y: auto; }
  .vault-item {
    background: rgba(30, 41, 59, 0.72); border: 1px solid var(--border);
    border-radius: 11px; padding: 9px 11px; font-size: 12px;
  }
  .vault-item .vk { color: var(--cyan); font-weight: 700; display: flex; justify-content: space-between; margin-bottom: 4px; }
  .vault-item .vv { color: #f1f5f9; word-break: break-all; line-height: 1.4; }
  /* Touch Quick Controls Bar */
  .quickbar {
    display: flex; gap: 6px; padding: 6px 10px; overflow-x: auto;
    background: rgba(11, 17, 32, 0.95); border-top: 1px solid var(--border); flex-shrink: 0;
  }
  .qbtn {
    background: rgba(30, 41, 59, 0.85); color: #e2e8f0; border: 1px solid var(--border);
    border-radius: 8px; padding: 5px 10px; font-size: 12px; font-weight: 600;
    white-space: nowrap; cursor: pointer; flex-shrink: 0;
  }
  .qbtn:active { background: #0284c7; color: #fff; }
  /* Collab Handoff Banner */
  .collab-banner {
    display: none; align-items: center; justify-content: space-between; gap: 10px;
    margin: 6px 10px 0; padding: 9px 12px; border-radius: 12px;
    background: linear-gradient(90deg, rgba(13, 148, 136, 0.32), rgba(2, 132, 199, 0.28));
    border: 1px solid #2dd4bf; flex-shrink: 0;
  }
  .collab-banner .ct { font-size: 12px; line-height: 1.35; }
  .btn-cont {
    background: #0d9488; color: #fff; border: 1px solid #5eead4;
    border-radius: 9px; padding: 8px 13px; font-size: 12px; font-weight: 800;
    white-space: nowrap; cursor: pointer;
  }
  /* Live Sync Feed */
  .feed {
    max-height: 82px; min-height: 44px; overflow-y: auto; padding: 5px 11px;
    background: rgba(6, 11, 22, 0.95); border-top: 1px solid var(--border);
    font-size: 11.5px; display: flex; flex-direction: column; gap: 3px; flex-shrink: 0;
  }
  .fline { color: #cbd5e1; line-height: 1.35; }
  .fline .tag { font-weight: 700; margin-right: 5px; }
  .tag.say { color: #38bdf8; }
  .tag.act { color: #a78bfa; }
  .tag.cmd { color: #34d399; }
  .tag.done { color: #fbbf24; }
  /* Bottom Command & Voice Dock */
  .dock {
    padding: 7px 10px 8px; background: rgba(15, 23, 42, 0.98);
    border-top: 1px solid rgba(56, 189, 248, 0.32); display: flex; flex-direction: column; gap: 7px; flex-shrink: 0;
  }
  .modes { display: flex; gap: 5px; align-items: center; }
  .mpill {
    flex: 1; background: rgba(30, 41, 59, 0.85); color: var(--muted);
    border: 1px solid transparent; border-radius: 8px; padding: 5px 0;
    font-size: 12px; font-weight: 700; text-align: center; cursor: pointer;
  }
  .mpill.active { background: #0284c7; color: #fff; border-color: #7dd3fc; }
  .cmd-row { display: flex; gap: 7px; align-items: center; }
  .mic-btn {
    width: 42px; height: 40px; border-radius: 11px; border: 1px solid rgba(255,255,255,0.2);
    background: #1e293b; color: #fff; font-size: 17px; cursor: pointer; flex-shrink: 0;
  }
  .mic-btn.listening { background: #dc2626; box-shadow: 0 0 14px rgba(220, 38, 38, 0.8); }
</style>
</head>
<body>
<div class="app">
  <div class="topbar">
    <div class="brand">
      <div id="stateDot" class="dot"></div>
      <div id="stateTxt" class="state-txt">连接 SDP/1.0…</div>
      <div id="rttBadge" class="rtt-badge">-- ms</div>
    </div>
    <div class="top-actions">
      <button id="ttsBtn" class="btn-mini" title="手机语音播报">🔇</button>
      <button id="pauseBtn" class="btn-mini">⏸ 暂停</button>
      <button id="stopBtn" class="btn-mini stop">🛑 急停</button>
    </div>
  </div>

  <div class="tabs">
    <div class="tab active" data-tab="pc">🖥️ 电脑桌面 (PC)</div>
    <div class="tab" data-tab="phone" id="phoneTabBtn">📱 安卓手机</div>
    <div class="tab" data-tab="vault" id="vaultTabBtn">🔗 双端共享舱</div>
  </div>

  <div class="stage">
    <canvas id="screenCanvas"></canvas>
    <div class="stage-hint">
      <span id="resBadge" class="pill-overlay">SDP/1.0 Binary Stream</span>
      <span class="pill-overlay">轻点=单击 · 双击 · 长按=右键/长按 · 滑动=拖拽</span>
    </div>

    <div id="phoneSetup" class="phone-setup">
      <h3>📱 接入安卓系统级无线控屏 (Android 11–16 无线调试)</h3>
      <p>当前你已连入<b>手机语音 & 触控驾驶舱</b>（可切回【🖥️ 电脑桌面】直接触控电脑）。<br/>
      若要让 Dive 跨 App 操控你的安卓手机：打开手机<b>【设置 → 开发者选项 → 无线调试】</b>：</p>
      <div style="font-size:11.5px;color:#7dd3fc;font-weight:700;">① 首次无线配对（点手机「使用配对码配对设备」弹窗）：</div>
      <div class="row-inline">
        <input id="adbPairHostInp" class="inp" placeholder="配对 IP:端口 (如 192.168.0.103:37xxx)"/>
        <input id="adbPairCodeInp" class="inp" style="max-width:98px;" placeholder="6位配对码"/>
        <button id="adbPairBtn" class="btn-primary">🔗 配对</button>
      </div>
      <div style="font-size:11.5px;color:#34d399;font-weight:700;">② 无线连接（填手机「无线调试主界面」显示的 IP:端口）：</div>
      <div class="row-inline">
        <input id="adbHostInp" class="inp" placeholder="连接 IP:端口 (如 192.168.0.103:41xxx)"/>
        <button id="adbConnBtn" class="btn-primary">⚡ 连接</button>
      </div>
      <div class="row-inline">
        <button id="adbUsbBtn" class="qbtn" style="flex:1;">🔌 USB一键转无线</button>
        <button id="adbDiagBtn" class="qbtn" style="flex:1;">🩺 网络与配对自检</button>
      </div>
      <div id="adbMsg" style="font-size:12px;color:#38bdf8;line-height:1.4;"></div>
    </div>

    <div id="vaultPane" class="vault-pane">
      <div class="row-inline">
        <input id="vaultKeyInp" class="inp" style="max-width:105px;" placeholder="标签 (可选)"/>
        <input id="vaultValInp" class="inp" placeholder="粘贴手机文字/链接/验证码同步到 PC & Dive…"/>
        <button id="vaultSendBtn" class="btn-primary">⚡ 同步</button>
      </div>
      <div id="vaultList" class="vault-list"></div>
    </div>
  </div>

  <div id="quickBar" class="quickbar">
    <button class="qbtn" data-q="scroll_up">🔼 上滚</button>
    <button class="qbtn" data-q="scroll_down">🔽 下滚</button>
    <button class="qbtn" data-q="right_click">🖱️ 右键</button>
    <button class="qbtn" data-q="type_modal">⌨️ 发送文字</button>
    <button class="qbtn" data-q="key_enter">⏎ Enter</button>
    <button class="qbtn" data-q="key_esc">⎋ Esc</button>
    <button class="qbtn phone-only" data-q="nav_back" style="display:none;">◀ 返回</button>
    <button class="qbtn phone-only" data-q="nav_home" style="display:none;">● 桌面</button>
    <button class="qbtn phone-only" data-q="nav_recents" style="display:none;">■ 最近</button>
  </div>

  <div id="collabBanner" class="collab-banner">
    <div class="ct">
      <div style="font-weight:800;color:#5eead4;">🤝 协作交棒 · 控制权归你</div>
      <div id="collabMsg">你可在上方直接触控点选，输入新指令，或点右侧继续。</div>
    </div>
    <button id="contBtn" class="btn-cont">⏭ 继续</button>
  </div>

  <div id="feedBox" class="feed"></div>

  <div class="dock">
    <div class="modes">
      <div class="mpill active" data-mode="auto">Auto</div>
      <div class="mpill" data-mode="act">Act 代劳</div>
      <div class="mpill" data-mode="teach">Teach 教学</div>
      <div class="mpill" data-mode="collab">Collab 协作</div>
    </div>
    <div class="cmd-row">
      <button id="micBtn" class="mic-btn" title="语音下达指令">🎙️</button>
      <input id="cmdInp" class="inp" placeholder="在手机端输入指令，双端实时同步执行…"/>
      <button id="sendBtn" class="btn-primary" style="height:40px;">发送</button>
    </div>
  </div>
</div>

<script>
(() => {
  const DEFAULT_TOKEN = __DEFAULT_TOKEN__;
  const params = new URLSearchParams(location.search);
  const token = params.get("token") || DEFAULT_TOKEN || localStorage.getItem("skydive_sdp_token") || "";
  if (token) localStorage.setItem("skydive_sdp_token", token);

  const canvas = document.getElementById("screenCanvas");
  const ctx = canvas.getContext("2d");
  const stateDot = document.getElementById("stateDot");
  const stateTxt = document.getElementById("stateTxt");
  const rttBadge = document.getElementById("rttBadge");
  const resBadge = document.getElementById("resBadge");
  const pauseBtn = document.getElementById("pauseBtn");
  const stopBtn = document.getElementById("stopBtn");
  const ttsBtn = document.getElementById("ttsBtn");
  const phoneSetup = document.getElementById("phoneSetup");
  const vaultPane = document.getElementById("vaultPane");
  const vaultList = document.getElementById("vaultList");
  const collabBanner = document.getElementById("collabBanner");
  const collabMsg = document.getElementById("collabMsg");
  const feedBox = document.getElementById("feedBox");
  const cmdInp = document.getElementById("cmdInp");
  const micBtn = document.getElementById("micBtn");

  let ws = null;
  let activeTab = "pc";
  let isPaused = false;
  let phoneOnline = false;
  let mobileTts = false;
  let lastSpokenSeq = 0;
  let pingTs = 0;
  const frames = { pc: null, phone: null };
  const frameMeta = { pc: { w: 1600, h: 1000 }, phone: { w: 1080, h: 2400 } };
  let viewRect = { x: 0, y: 0, w: 1, h: 1 };
  let ripples = [];
  let hudBoxes = [];
  let lastTapNorm = { x: 500, y: 500 };

  const STATE_COLORS = {
    IDLE: "#788291", WATCHING: "#38bdf8", ACTING: "#6366f1",
    GUIDING: "#10b981", PAUSED: "#f59e0b", STOPPED: "#ef4444"
  };

  function sendJson(obj) {
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify(obj));
    }
  }

  function resizeCanvas() {
    const dpr = window.devicePixelRatio || 1;
    const rect = canvas.getBoundingClientRect();
    canvas.width = Math.max(1, Math.round(rect.width * dpr));
    canvas.height = Math.max(1, Math.round(rect.height * dpr));
    renderCanvas();
  }
  window.addEventListener("resize", resizeCanvas);

  function renderCanvas() {
    const cw = canvas.width, ch = canvas.height;
    ctx.fillStyle = "#020617";
    ctx.fillRect(0, 0, cw, ch);
    const dev = activeTab === "phone" ? "phone" : "pc";
    const bmp = frames[dev];
    if (bmp) {
      const iw = bmp.width || frameMeta[dev].w;
      const ih = bmp.height || frameMeta[dev].h;
      const scale = Math.min(cw / iw, ch / ih);
      const dw = iw * scale, dh = ih * scale;
      const dx = (cw - dw) / 2, dy = (ch - dh) / 2;
      viewRect = { x: dx, y: dy, w: dw, h: dh };
      ctx.drawImage(bmp, dx, dy, dw, dh);
    }
    const now = performance.now();
    hudBoxes = hudBoxes.filter(b => now - b.born < 6500);
    for (const b of hudBoxes) {
      if (b.device !== dev) continue;
      const bx = viewRect.x + (b.x1 / 1000) * viewRect.w;
      const by = viewRect.y + (b.y1 / 1000) * viewRect.h;
      const bw = ((b.x2 - b.x1) / 1000) * viewRect.w;
      const bh = ((b.y2 - b.y1) / 1000) * viewRect.h;
      ctx.strokeStyle = "#10b981";
      ctx.lineWidth = 3;
      ctx.strokeRect(bx, by, bw, bh);
    }
    ripples = ripples.filter(r => now - r.born < 650);
    for (const r of ripples) {
      if (r.device !== dev) continue;
      const p = (now - r.born) / 650;
      const rx = viewRect.x + (r.nx / 1000) * viewRect.w;
      const ry = viewRect.y + (r.ny / 1000) * viewRect.h;
      ctx.beginPath();
      ctx.arc(rx, ry, 10 + p * 38, 0, Math.PI * 2);
      ctx.strokeStyle = `rgba(${r.rgb}, ${1 - p})`;
      ctx.lineWidth = 3;
      ctx.stroke();
    }
    if (ripples.length > 0) requestAnimationFrame(renderCanvas);
  }

  function clientToNorm(clientX, clientY) {
    const dpr = window.devicePixelRatio || 1;
    const rect = canvas.getBoundingClientRect();
    const px = (clientX - rect.left) * dpr;
    const py = (clientY - rect.top) * dpr;
    const nx = Math.max(0, Math.min(1000, ((px - viewRect.x) / Math.max(1, viewRect.w)) * 1000));
    const ny = Math.max(0, Math.min(1000, ((py - viewRect.y) / Math.max(1, viewRect.h)) * 1000));
    return { x: Math.round(nx * 10) / 10, y: Math.round(ny * 10) / 10 };
  }

  function addRipple(device, nx, ny, rgb = "56, 189, 248") {
    ripples.push({ device, nx, ny, rgb, born: performance.now() });
    requestAnimationFrame(renderCanvas);
  }

  // Touch & Pointer Gesture Engine (Single-tap, Double-tap, Long-press, Smooth Drag)
  let pDown = null;
  let holdTimer = null;
  let lastTapTs = 0;

  canvas.addEventListener("pointerdown", (e) => {
    if (activeTab === "vault") return;
    canvas.setPointerCapture(e.pointerId);
    const norm = clientToNorm(e.clientX, e.clientY);
    pDown = { id: e.pointerId, cx: e.clientX, cy: e.clientY, norm, moved: false, held: false };
    clearTimeout(holdTimer);
    holdTimer = setTimeout(() => {
      if (pDown && !pDown.moved) {
        pDown.held = true;
        if (navigator.vibrate) navigator.vibrate(35);
        const target = activeTab === "phone" ? "phone" : "pc";
        addRipple(target, norm.x, norm.y, "245, 158, 11");
        sendJson({
          type: "REMOTE_INPUT",
          target,
          op: target === "phone" ? "long_press" : "right_click",
          x: norm.x, y: norm.y, duration_ms: 950
        });
      }
    }, 520);
  });

  canvas.addEventListener("pointermove", (e) => {
    if (!pDown || e.pointerId !== pDown.id) return;
    if (Math.hypot(e.clientX - pDown.cx, e.clientY - pDown.cy) > 12) {
      pDown.moved = true;
      clearTimeout(holdTimer);
    }
  });

  canvas.addEventListener("pointerup", (e) => {
    if (!pDown || e.pointerId !== pDown.id) return;
    clearTimeout(holdTimer);
    const start = pDown;
    pDown = null;
    if (start.held) return;
    const endNorm = clientToNorm(e.clientX, e.clientY);
    const target = activeTab === "phone" ? "phone" : "pc";
    lastTapNorm = endNorm;
    if (start.moved) {
      addRipple(target, endNorm.x, endNorm.y, "99, 102, 241");
      sendJson({
        type: "REMOTE_INPUT", target, op: "drag",
        x1: start.norm.x, y1: start.norm.y, x2: endNorm.x, y2: endNorm.y, duration_ms: 300
      });
    } else {
      const now = performance.now();
      const isDouble = (now - lastTapTs) < 270;
      lastTapTs = isDouble ? 0 : now;
      if (navigator.vibrate) navigator.vibrate(12);
      addRipple(target, endNorm.x, endNorm.y);
      sendJson({
        type: "REMOTE_INPUT", target,
        op: isDouble ? "double_click" : "click",
        x: endNorm.x, y: endNorm.y
      });
    }
  });

  // Tabs
  document.querySelectorAll(".tab").forEach(btn => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach(b => b.classList.remove("active"));
      btn.classList.add("active");
      activeTab = btn.dataset.tab;
      vaultPane.style.display = activeTab === "vault" ? "flex" : "none";
      phoneSetup.style.display = (activeTab === "phone" && !phoneOnline) ? "flex" : "none";
      document.querySelectorAll(".phone-only").forEach(el => {
        el.style.display = activeTab === "phone" ? "inline-block" : "none";
      });
      if (activeTab === "pc" || activeTab === "phone") {
        sendJson({ type: "WATCH_DEVICE", device_id: activeTab });
      }
      renderCanvas();
    });
  });

  // Quickbar actions
  document.querySelectorAll(".qbtn").forEach(btn => {
    btn.addEventListener("click", () => {
      const q = btn.dataset.q;
      const target = activeTab === "phone" ? "phone" : "pc";
      if (q === "scroll_up") sendJson({ type: "REMOTE_INPUT", target, op: "scroll", x: lastTapNorm.x, y: lastTapNorm.y, dy: 5 });
      else if (q === "scroll_down") sendJson({ type: "REMOTE_INPUT", target, op: "scroll", x: lastTapNorm.x, y: lastTapNorm.y, dy: -5 });
      else if (q === "right_click") sendJson({ type: "REMOTE_INPUT", target, op: "right_click", x: lastTapNorm.x, y: lastTapNorm.y });
      else if (q === "key_enter") sendJson({ type: "REMOTE_INPUT", target, op: "hotkey", keys: ["enter"] });
      else if (q === "key_esc") sendJson({ type: "REMOTE_INPUT", target, op: "hotkey", keys: ["esc"] });
      else if (q === "nav_back") sendJson({ type: "REMOTE_INPUT", target: "phone", op: "mobile_nav", button: "back" });
      else if (q === "nav_home") sendJson({ type: "REMOTE_INPUT", target: "phone", op: "mobile_nav", button: "home" });
      else if (q === "nav_recents") sendJson({ type: "REMOTE_INPUT", target: "phone", op: "mobile_nav", button: "recents" });
      else if (q === "type_modal") {
        const txt = prompt(`直接输入文字到当前 ${target.toUpperCase()} 焦点位置：`);
        if (txt) sendJson({ type: "REMOTE_INPUT", target, op: "type_text", text: txt, press_enter: false });
      }
    });
  });

  // Mode pills
  document.querySelectorAll(".mpill").forEach(pill => {
    pill.addEventListener("click", () => {
      sendJson({ type: "MODE_SET", mode: pill.dataset.mode, source: "phone" });
    });
  });

  function submitCommand() {
    const text = cmdInp.value.trim();
    if (!text) return;
    cmdInp.value = "";
    sendJson({ type: "USER_CMD", text, source: "phone" });
  }
  document.getElementById("sendBtn").addEventListener("click", submitCommand);
  cmdInp.addEventListener("keydown", e => { if (e.key === "Enter") submitCommand(); });

  document.getElementById("contBtn").addEventListener("click", () => {
    collabBanner.style.display = "none";
    sendJson({ type: "COLLAB_CONTINUE", source: "phone" });
  });

  pauseBtn.addEventListener("click", () => {
    sendJson({ type: "PAUSE_SET", paused: !isPaused, source: "phone" });
  });
  stopBtn.addEventListener("click", () => {
    sendJson({ type: "EMERGENCY_STOP", source: "phone" });
  });
  ttsBtn.addEventListener("click", () => {
    mobileTts = !mobileTts;
    ttsBtn.textContent = mobileTts ? "🔊" : "🔇";
    if (!mobileTts && window.speechSynthesis) window.speechSynthesis.cancel();
  });

  // Wireless ADB pair / connect / USB bridge / diagnostics
  document.getElementById("adbPairBtn").addEventListener("click", () => {
    const hp = document.getElementById("adbPairHostInp").value.trim();
    const code = document.getElementById("adbPairCodeInp").value.trim();
    if (!hp || !code) {
      document.getElementById("adbMsg").textContent = "请同时填入手机配对弹窗里的【IP:配对端口】与【6位配对码】";
      return;
    }
    document.getElementById("adbMsg").textContent = "正在与安卓手机无线配对…";
    sendJson({ type: "ADB_PAIR", host_port: hp, code });
  });
  document.getElementById("adbConnBtn").addEventListener("click", () => {
    const hp = document.getElementById("adbHostInp").value.trim();
    if (!hp) return;
    document.getElementById("adbMsg").textContent = "正在连接无线 ADB…";
    sendJson({ type: "ADB_CONNECT", host_port: hp });
  });
  document.getElementById("adbUsbBtn").addEventListener("click", () => {
    document.getElementById("adbMsg").textContent = "正在将 USB 手机切换至 5555 无线模式…";
    sendJson({ type: "ADB_USB_TO_WIFI" });
  });
  document.getElementById("adbDiagBtn").addEventListener("click", () => {
    document.getElementById("adbMsg").textContent = "正在执行同 Wi-Fi / 路由隔离 / ADB 自检…";
    sendJson({ type: "ADB_DIAGNOSE", target_ip: document.getElementById("adbHostInp").value.trim() });
  });

  // Shared Context Vault send
  document.getElementById("vaultSendBtn").addEventListener("click", () => {
    const val = document.getElementById("vaultValInp").value.trim();
    if (!val) return;
    const key = document.getElementById("vaultKeyInp").value.trim() || "手机共享内容";
    document.getElementById("vaultValInp").value = "";
    sendJson({ type: "SHARED_PUT", key, value: val, source: "phone", copy_clipboard: true });
  });

  // Android Voice Barge-in & Speech Recognition
  const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
  let rec = null;
  let recActive = false;
  if (SpeechRec) {
    rec = new SpeechRec();
    rec.lang = "zh-CN";
    rec.interimResults = true;
    rec.continuous = false;
    rec.onspeechstart = () => { sendJson({ type: "INTERRUPT", reason: "Android voice barge-in" }); };
    rec.onresult = (ev) => {
      let txt = "";
      let isFinal = false;
      for (let i = ev.resultIndex; i < ev.results.length; i++) {
        txt += ev.results[i][0].transcript;
        if (ev.results[i].isFinal) isFinal = true;
      }
      cmdInp.value = txt;
      if (isFinal && txt.trim()) {
        cmdInp.value = "";
        sendJson({ type: "USER_CMD", text: txt.trim(), source: "phone_voice" });
      }
    };
    rec.onend = () => { recActive = false; micBtn.classList.remove("listening"); };
    rec.onerror = () => { recActive = false; micBtn.classList.remove("listening"); };
  }
  micBtn.addEventListener("click", () => {
    if (!rec) {
      alert("当前浏览器未启用语音识别，可直接使用输入法键盘上的麦克风语音输入！");
      cmdInp.focus();
      return;
    }
    if (recActive) { rec.stop(); }
    else {
      recActive = true;
      micBtn.classList.add("listening");
      if (window.speechSynthesis) window.speechSynthesis.cancel();
      rec.start();
    }
  });

  function applyStateSync(msg) {
    const st = msg.agent_state || "WATCHING";
    isPaused = (st === "PAUSED");
    stateDot.style.background = STATE_COLORS[st] || "#38bdf8";
    stateDot.style.boxShadow = `0 0 10px ${STATE_COLORS[st] || "#38bdf8"}`;
    stateTxt.textContent = `${st}${msg.status_reason ? " · " + msg.status_reason : ""}`;
    pauseBtn.textContent = isPaused ? "▶ 恢复" : "⏸ 暂停";
    pauseBtn.classList.toggle("paused", isPaused);

    if (msg.collab_mode) {
      document.querySelectorAll(".mpill").forEach(p => {
        p.classList.toggle("active", p.dataset.mode === msg.collab_mode);
      });
    }
    if (msg.collab_waiting) {
      collabBanner.style.display = "flex";
      collabMsg.textContent = msg.collab_handoff_text || "你可直接触控屏幕，或点右侧继续下一步。";
    } else {
      collabBanner.style.display = "none";
    }

    const devs = msg.devices || [];
    const ph = devs.find(d => d.id === "phone" && d.online);
    phoneOnline = Boolean(ph);
    document.getElementById("phoneTabBtn").textContent = phoneOnline ? `📱 ${ph.label || "安卓已连"}` : "📱 安卓手机";
    if (activeTab === "phone") {
      phoneSetup.style.display = phoneOnline ? "none" : "flex";
    }
    if (msg.detected_phone_ip) {
      const pInp = document.getElementById("adbPairHostInp");
      const cInp = document.getElementById("adbHostInp");
      if (pInp && !pInp.value) pInp.value = msg.detected_phone_ip + ":";
      if (cInp && !cInp.value) cInp.value = msg.detected_phone_ip + ":";
    }

    const vault = msg.vault || [];
    document.getElementById("vaultTabBtn").textContent = vault.length ? `🔗 共享舱 (${vault.length})` : "🔗 双端共享舱";
    vaultList.innerHTML = "";
    if (!vault.length) {
      vaultList.innerHTML = '<div style="color:#64748b;font-size:12px;padding:10px;">暂无共享记录。Dive 在手机或电脑提取到的关键信息会自动同步到这里。</div>';
    } else {
      for (const item of vault) {
        const div = document.createElement("div");
        div.className = "vault-item";
        div.innerHTML = `<div class="vk"><span>${escapeHtml(item.key)} · <small style="color:#94a3b8">${escapeHtml(item.source)}</small></span><button class="qbtn" style="padding:2px 7px;font-size:11px;">复制</button></div><div class="vv">${escapeHtml(item.value)}</div>`;
        div.querySelector("button").onclick = () => navigator.clipboard && navigator.clipboard.writeText(item.value);
        vaultList.appendChild(div);
      }
    }

    if (Array.isArray(msg.recent_feed)) {
      feedBox.innerHTML = "";
      for (const f of msg.recent_feed.slice(-14)) {
        const row = document.createElement("div");
        row.className = "fline";
        const cls = f.kind || "say";
        row.innerHTML = `<span class="tag ${cls}">[${escapeHtml(f.badge || cls.toUpperCase())}]</span>${escapeHtml(f.text)}`;
        feedBox.appendChild(row);
        if (mobileTts && f.kind === "say" && f.seq > lastSpokenSeq && window.speechSynthesis) {
          lastSpokenSeq = f.seq;
          window.speechSynthesis.cancel();
          window.speechSynthesis.speak(new SpeechSynthesisUtterance(f.text));
        } else if (f.seq > lastSpokenSeq) {
          lastSpokenSeq = f.seq;
        }
      }
      feedBox.scrollTop = feedBox.scrollHeight;
    }
  }

  function escapeHtml(s) {
    return String(s || "").replace(/[&<>"']/g, c => ({ "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;" }[c]));
  }

  function ensureDeviceCanvas(devId, w, h) {
    let c = frames[devId];
    if (!c || c.tagName !== "CANVAS") {
      c = document.createElement("canvas");
      c.width = Math.max(1, w);
      c.height = Math.max(1, h);
      frames[devId] = c;
    } else if (w > 0 && h > 0 && (c.width !== w || c.height !== h)) {
      c.width = w;
      c.height = h;
    }
    return c;
  }

  async function handleBinaryFrame(buf) {
    if (buf.byteLength < 12) return;
    const view = new DataView(buf);
    if (view.getUint8(0) !== 0x53 || view.getUint8(1) !== 0x44) return;
    const ftype = view.getUint8(2);
    const devLen = view.getUint8(3);
    const w = view.getUint16(4, false);
    const h = view.getUint16(6, false);
    if (buf.byteLength < 12 + devLen) return;
    const devId = new TextDecoder().decode(new Uint8Array(buf, 12, devLen));
    const payloadOff = 12 + devLen;
    if (ftype === 0x11) {
      frameMeta[devId] = { w, h };
      const blob = new Blob([new Uint8Array(buf, payloadOff)], { type: "image/jpeg" });
      try {
        const bmp = await createImageBitmap(blob);
        const offC = ensureDeviceCanvas(devId, w || bmp.width, h || bmp.height);
        offC.getContext("2d").drawImage(bmp, 0, 0, offC.width, offC.height);
        if (bmp.close) bmp.close();
        if (devId === activeTab) {
          resBadge.textContent = `${devId.toUpperCase()} ${offC.width}×${offC.height}`;
          renderCanvas();
        }
      } catch (_) {}
    } else if (ftype === 0x14) {
      // P-Frame Dirty-Macroblock Delta Patch (0x14)
      const offC = frames[devId];
      if (!offC || offC.tagName !== "CANVAS") {
        sendJson({ type: "WATCH_DEVICE", device_id: devId });
        return;
      }
      if (buf.byteLength < payloadOff + 2) return;
      const count = view.getUint16(payloadOff, false);
      let cursor = payloadOff + 2;
      const octx = offC.getContext("2d");
      for (let i = 0; i < count; i++) {
        if (cursor + 12 > buf.byteLength) break;
        const tx = view.getUint16(cursor, false);
        const ty = view.getUint16(cursor + 2, false);
        const tw = view.getUint16(cursor + 4, false);
        const th = view.getUint16(cursor + 6, false);
        const jlen = view.getUint32(cursor + 8, false);
        cursor += 12;
        if (cursor + jlen > buf.byteLength) break;
        const tBlob = new Blob([new Uint8Array(buf, cursor, jlen)], { type: "image/jpeg" });
        cursor += jlen;
        try {
          const tbmp = await createImageBitmap(tBlob);
          octx.drawImage(tbmp, tx, ty, tw, th);
          if (tbmp.close) tbmp.close();
        } catch (_) {}
      }
      if (devId === activeTab) {
        resBadge.textContent = `${devId.toUpperCase()} ${offC.width}×${offC.height} · PΔ${count}`;
        renderCanvas();
      }
    } else if (ftype === 0x15) {
      // CopyRect Vertical Scroll Shift + Strip Delta Patch (0x15)
      const offC = frames[devId];
      if (!offC || offC.tagName !== "CANVAS") {
        sendJson({ type: "WATCH_DEVICE", device_id: devId });
        return;
      }
      if (buf.byteLength < payloadOff + 4) return;
      const dy = view.getInt16(payloadOff, false);
      const count = view.getUint16(payloadOff + 2, false);
      let cursor = payloadOff + 4;
      const octx = offC.getContext("2d");
      const tmpC = document.createElement("canvas");
      tmpC.width = offC.width;
      tmpC.height = offC.height;
      tmpC.getContext("2d").drawImage(offC, 0, 0);
      octx.drawImage(tmpC, 0, dy);
      for (let i = 0; i < count; i++) {
        if (cursor + 12 > buf.byteLength) break;
        const tx = view.getUint16(cursor, false);
        const ty = view.getUint16(cursor + 2, false);
        const tw = view.getUint16(cursor + 4, false);
        const th = view.getUint16(cursor + 6, false);
        const jlen = view.getUint32(cursor + 8, false);
        cursor += 12;
        if (cursor + jlen > buf.byteLength) break;
        const tBlob = new Blob([new Uint8Array(buf, cursor, jlen)], { type: "image/jpeg" });
        cursor += jlen;
        try {
          const tbmp = await createImageBitmap(tBlob);
          octx.drawImage(tbmp, tx, ty, tw, th);
          if (tbmp.close) tbmp.close();
        } catch (_) {}
      }
      if (devId === activeTab) {
        resBadge.textContent = `${devId.toUpperCase()} ${offC.width}×${offC.height} · ScrollΔ${dy}`;
        renderCanvas();
      }
    }
  }

  function connectWs() {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    ws = new WebSocket(`${proto}//${location.host}/sdp?token=${encodeURIComponent(token)}`);
    ws.binaryType = "arraybuffer";
    ws.onopen = () => {
      sendJson({
        v: "SDP/1.0", type: "HELLO", token,
        role: "controller", device_id: "android-cockpit",
        label: "Android Mobile Cockpit", watch_device: activeTab === "phone" ? "phone" : "pc"
      });
      pingTs = performance.now();
      sendJson({ type: "PING", ts: pingTs });
    };
    ws.onmessage = (ev) => {
      if (ev.data instanceof ArrayBuffer) {
        handleBinaryFrame(ev.data);
        return;
      }
      let msg;
      try { msg = JSON.parse(ev.data); } catch (_) { return; }
      if (msg.type === "WELCOME" || msg.type === "STATE_SYNC") {
        applyStateSync(msg);
      } else if (msg.type === "PONG") {
        const rtt = Math.max(1, Math.round(performance.now() - (msg.ts || pingTs)));
        rttBadge.textContent = `⚡ ${rtt}ms`;
      } else if (msg.type === "HUD_EVENT") {
        const dev = msg.device || "pc";
        if (msg.kind === "ripple" || msg.kind === "pointer") {
          addRipple(dev, msg.x || 500, msg.y || 500, "16, 185, 129");
        } else if (msg.kind === "box") {
          hudBoxes.push({ device: dev, x1: msg.x1, y1: msg.y1, x2: msg.x2, y2: msg.y2, born: performance.now() });
          renderCanvas();
        } else if (msg.kind === "clear") {
          hudBoxes = [];
          renderCanvas();
        }
      } else if (msg.type === "ADB_RESULT") {
        document.getElementById("adbMsg").textContent = msg.message || "";
        if (msg.paired && !msg.connected && msg.phone_ip) {
          const cInp = document.getElementById("adbHostInp");
          if (cInp && (!cInp.value || cInp.value.endsWith(":"))) {
            cInp.value = msg.phone_ip + ":";
            cInp.focus();
          }
        }
      }
    };
    ws.onclose = (ev) => {
      stateTxt.textContent = ev.code === 4401 ? "Token 鉴权失败" : "重连 SDP/1.0…";
      if (ev.code !== 4401) setTimeout(connectWs, 1200);
    };
  }

  setInterval(() => {
    if (ws && ws.readyState === WebSocket.OPEN) {
      pingTs = performance.now();
      sendJson({ type: "PING", ts: pingTs });
    }
  }, 2500);

  resizeCanvas();
  connectWs();
})();
</script>
</body>
</html>
"""
    return html.replace("__DEFAULT_TOKEN__", json.dumps(default_token)).encode("utf-8")
