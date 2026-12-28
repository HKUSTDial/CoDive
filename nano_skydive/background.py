"""Zero-interference Background Workspace (CDP headless browser + built-in studio apps + Dual-Cursor router).

By default (`background_mode=True`), Nano-Skydive executes PC web & workspace tasks inside an isolated
1280x800 background sandbox with its own Virtual AI Cursor — 0px physical OS mouse movement and 0 focus steal.
Users can continue using their real mouse/keyboard in the foreground and pop up a live interactive PiP window anytime.
"""

from __future__ import annotations

import asyncio
import atexit
import base64
import io
import json
import math
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import webbrowser
from typing import Any, Callable, Optional

import httpx
import numpy as np
from PIL import Image, ImageDraw
import websockets

from .actor import DANGEROUS_HOTKEYS, DesktopActor, SafetyGuard
from .frontier import (
    CDP_CAPTURE_DOM_STATE_JS,
    CDP_EXTRACT_CLEAN_PAGE_JS,
    CDP_EXTRACT_CONTROLS_JS,
    StructuralGrounder,
    UIControlNode,
    build_cdp_await_dom_settle_js,
    build_cdp_restore_dom_js,
)
from .protocol import AgentState, CollabMode, MonitorRect, OverlayEvent, ScreenFrame
from .screen import CoordinateMapper, ScreenStreamer, crop_square_zoom_pil

BG_WIDTH = 1280
BG_HEIGHT = 800
BG_MONITOR = MonitorRect(left=0, top=0, width=BG_WIDTH, height=BG_HEIGHT)

_CDP_KEY_MAP: dict[str, tuple[str, str, int]] = {
    "enter": ("Enter", "Enter", 13),
    "return": ("Enter", "Enter", 13),
    "esc": ("Escape", "Escape", 27),
    "escape": ("Escape", "Escape", 27),
    "tab": ("Tab", "Tab", 9),
    "space": (" ", "Space", 32),
    "backspace": ("Backspace", "Backspace", 8),
    "delete": ("Delete", "Delete", 46),
    "del": ("Delete", "Delete", 46),
    "up": ("ArrowUp", "ArrowUp", 38),
    "arrowup": ("ArrowUp", "ArrowUp", 38),
    "arrow_up": ("ArrowUp", "ArrowUp", 38),
    "down": ("ArrowDown", "ArrowDown", 40),
    "arrowdown": ("ArrowDown", "ArrowDown", 40),
    "arrow_down": ("ArrowDown", "ArrowDown", 40),
    "left": ("ArrowLeft", "ArrowLeft", 37),
    "arrowleft": ("ArrowLeft", "ArrowLeft", 37),
    "arrow_left": ("ArrowLeft", "ArrowLeft", 37),
    "right": ("ArrowRight", "ArrowRight", 39),
    "arrowright": ("ArrowRight", "ArrowRight", 39),
    "arrow_right": ("ArrowRight", "ArrowRight", 39),
    "home": ("Home", "Home", 36),
    "end": ("End", "End", 35),
    "pageup": ("PageUp", "PageUp", 33),
    "pagedown": ("PageDown", "PageDown", 34),
    "f5": ("F5", "F5", 116),
}


def find_local_chromium_binary() -> Optional[str]:
    """Locate an installed Chrome or Edge binary across Windows, macOS, and Linux."""
    env_bin = (os.getenv("CODIVE_CHROME_BIN") or os.getenv("NANO_SKYDIVE_CHROME_BIN") or "").strip()
    if env_bin and os.path.isfile(env_bin):
        return env_bin

    candidates: list[str] = []
    if sys.platform == "win32":
        local_app = os.getenv("LOCALAPPDATA", "")
        candidates.extend([
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            os.path.join(local_app, r"Google\Chrome\Application\chrome.exe") if local_app else "",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        ])
    elif sys.platform == "darwin":
        candidates.extend([
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
        ])

    for path in candidates:
        if path and os.path.isfile(path):
            return path

    for cmd in ("google-chrome", "chrome", "chromium", "chromium-browser", "msedge", "microsoft-edge"):
        found = shutil.which(cmd)
        if found:
            return found
    return None


def build_studio_data_url(kind: str) -> str:
    """Build crisp 1280x800 zero-dependency interactive background workspace apps as safe data: URLs."""
    k = kind.lower().strip()
    if k == "paint":
        html = """<!doctype html><html><head><meta charset="utf-8"><title>Skydive Paint Studio</title>
<style>
  body{margin:0;background:#0f172a;font-family:system-ui,sans-serif;user-select:none;overflow:hidden}
  #bar{height:56px;background:#1e293b;display:flex;align-items:center;gap:12px;padding:0 18px;color:#f8fafc;border-bottom:1px solid #334155}
  .sw{width:26px;height:26px;border-radius:50%;cursor:pointer;border:2px solid rgba(255,255,255,.35)}
  .btn{background:#334155;color:#f8fafc;border:1px solid #475569;border-radius:8px;padding:5px 12px;cursor:pointer;font-weight:600}
  canvas{display:block;background:#f8fafc;cursor:crosshair}
</style></head><body>
<div id="bar">
  <b>🎨 Dive 后台画板 Studio</b>
  <div class="sw" style="background:#0f172a" onclick="col='#0f172a'"></div>
  <div class="sw" style="background:#0284c7" onclick="col='#0284c7'"></div>
  <div class="sw" style="background:#ef4444" onclick="col='#ef4444'"></div>
  <div class="sw" style="background:#10b981" onclick="col='#10b981'"></div>
  <div class="sw" style="background:#f59e0b" onclick="col='#f59e0b'"></div>
  <button class="btn" onclick="lw=4">细笔</button>
  <button class="btn" onclick="lw=8">粗笔</button>
  <button class="btn" onclick="ctx.fillStyle='#f8fafc';ctx.fillRect(0,0,cv.width,cv.height)">清空画布</button>
  <span id="info" style="margin-left:auto;color:#94a3b8;font-size:13px">Ready (1280×744)</span>
</div>
<canvas id="cv" width="1280" height="744"></canvas>
<script>
const cv=document.getElementById('cv'),ctx=cv.getContext('2d');
ctx.fillStyle='#f8fafc';ctx.fillRect(0,0,cv.width,cv.height);
ctx.lineCap='round';ctx.lineJoin='round';
let down=false,col='#0284c7',lw=5,strokes=0;
function pt(e){const r=cv.getBoundingClientRect();return [e.clientX-r.left,e.clientY-r.top];}
cv.addEventListener('mousedown',e=>{down=true;const [x,y]=pt(e);ctx.beginPath();ctx.strokeStyle=col;ctx.lineWidth=lw;ctx.moveTo(x,y);ctx.lineTo(x+.1,y+.1);ctx.stroke();});
window.addEventListener('mousemove',e=>{if(!down)return;const [x,y]=pt(e);ctx.lineTo(x,y);ctx.stroke();});
window.addEventListener('mouseup',()=>{if(down){down=false;strokes++;document.getElementById('info').innerText='Strokes: '+strokes;}});
</script></body></html>"""
    elif k == "slides":
        html = """<!doctype html><html><head><meta charset="utf-8"><title>Skydive Slides Studio</title>
<style>
  *{box-sizing:border-box} body{margin:0;background:#0b1120;color:#f8fafc;font-family:system-ui,sans-serif;height:800px;display:flex;flex-direction:column;overflow:hidden}
  #top{height:54px;background:#1e293b;display:flex;align-items:center;gap:14px;padding:0 18px;border-bottom:1px solid #334155}
  .btn{background:#0284c7;color:#fff;border:none;border-radius:8px;padding:7px 14px;font-weight:700;cursor:pointer}
  #main{flex:1;display:flex}
  #rail{width:220px;background:#111827;border-right:1px solid #1f2937;padding:12px;overflow-y:auto;display:flex;flex-direction:column;gap:10px}
  .thumb{padding:10px;border-radius:8px;background:#1e293b;border:2px solid transparent;cursor:pointer;font-size:13px}
  .thumb.act{border-color:#38bdf8;background:#0f172a}
  #stage{flex:1;padding:34px 54px;display:flex;align-items:center;justify-content:center}
  #card{width:100%;height:100%;background:#ffffff;color:#0f172a;border-radius:16px;padding:42px 52px;display:flex;flex-direction:column;gap:22px;box-shadow:0 20px 50px rgba(0,0,0,.45)}
  #stitle{font-size:34px;font-weight:800;border:2px dashed #cbd5e1;border-radius:10px;padding:14px 18px;width:100%;outline:none;color:#0f172a}
  #sbody{flex:1;font-size:21px;line-height:1.6;border:2px dashed #cbd5e1;border-radius:10px;padding:16px 18px;width:100%;resize:none;outline:none;color:#1e293b}
  #stitle:focus,#sbody:focus{border-color:#0284c7;background:#f8fafc}
</style></head><body>
<div id="top">
  <b>📊 Dive 后台幻灯片 Studio (PowerPoint 兼容快捷键 Ctrl+M 新建页)</b>
  <button class="btn" id="newBtn" onclick="addSlide()">+ 新建幻灯片 (Ctrl+M)</button>
  <span id="cnt" style="margin-left:auto;color:#7dd3fc;font-weight:700">第 1 / 1 页</span>
</div>
<div id="main">
  <div id="rail"></div>
  <div id="stage"><div id="card">
    <input id="stitle" placeholder="点击此处输入幻灯片标题…" oninput="saveCur()"/>
    <textarea id="sbody" placeholder="点击此处输入正文要点（换行分条）…" oninput="saveCur()"></textarea>
  </div></div>
</div>
<script>
let slides=[{t:'',b:''}],idx=0;
function render(){
  const rail=document.getElementById('rail');rail.innerHTML='';
  slides.forEach((s,i)=>{
    const d=document.createElement('div');d.className='thumb'+(i===idx?' act':'');
    d.innerText=(i+1)+'. '+(s.t||'未命名幻灯片');
    d.onclick=()=>{saveCur();idx=i;loadCur();render();};
    rail.appendChild(d);
  });
  document.getElementById('cnt').innerText='第 '+(idx+1)+' / '+slides.length+' 页';
}
function saveCur(){slides[idx].t=document.getElementById('stitle').value;slides[idx].b=document.getElementById('sbody').value;render();}
function loadCur(){document.getElementById('stitle').value=slides[idx].t;document.getElementById('sbody').value=slides[idx].b;}
function addSlide(){saveCur();slides.push({t:'',b:''});idx=slides.length-1;loadCur();render();document.getElementById('stitle').focus();}
window.addEventListener('keydown',e=>{if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='m'){e.preventDefault();addSlide();}});
render();
</script></body></html>"""
    elif k == "notepad":
        html = """<!doctype html><html><head><meta charset="utf-8"><title>Skydive Notepad</title>
<style>
  body{margin:0;background:#0f172a;color:#f8fafc;font-family:system-ui,sans-serif;height:800px;display:flex;flex-direction:column}
  #bar{height:48px;background:#1e293b;display:flex;align-items:center;padding:0 18px;border-bottom:1px solid #334155;justify-content:space-between}
  textarea{flex:1;background:#0f172a;color:#f1f5f9;border:none;padding:24px 32px;font-size:20px;line-height:1.65;outline:none;resize:none}
</style></head><body>
<div id="bar"><b>📝 Dive 后台记事本 Notepad</b><span id="stat" style="color:#38bdf8;font-size:13px">0 字</span></div>
<textarea id="ed" autofocus placeholder="在此输入文本内容…" oninput="document.getElementById('stat').innerText=this.value.length+' 字'"></textarea>
</body></html>"""
    elif k == "calc":
        html = """<!doctype html><html><head><meta charset="utf-8"><title>Skydive Calculator</title>
<style>
  body{margin:0;background:#0f172a;color:#f8fafc;font-family:system-ui,sans-serif;height:800px;display:flex;align-items:center;justify-content:center}
  #box{width:420px;background:#1e293b;border-radius:18px;padding:24px;box-shadow:0 20px 50px rgba(0,0,0,.5);border:1px solid #334155}
  #disp{width:100%;height:68px;background:#090d16;color:#38bdf8;border:1px solid #334155;border-radius:12px;font-size:30px;text-align:right;padding:0 16px;box-sizing:border-box;margin-bottom:16px}
  .grid{display:grid;grid-template-columns:repeat(4,1fr);gap:10px}
  button{height:58px;border-radius:12px;border:none;background:#334155;color:#fff;font-size:22px;font-weight:700;cursor:pointer}
  button.eq{background:#0284c7} button.cl{background:#be123c}
</style></head><body>
<div id="box">
  <div style="margin-bottom:10px;font-weight:700;color:#94a3b8">🧮 Dive 后台计算器</div>
  <input id="disp" autofocus placeholder="0"/>
  <div class="grid">
    <button class="cl" onclick="d.value=''">C</button><button onclick="a('(')">(</button><button onclick="a(')')">)</button><button onclick="a('/')">÷</button>
    <button onclick="a('7')">7</button><button onclick="a('8')">8</button><button onclick="a('9')">9</button><button onclick="a('*')">×</button>
    <button onclick="a('4')">4</button><button onclick="a('5')">5</button><button onclick="a('6')">6</button><button onclick="a('-')">−</button>
    <button onclick="a('1')">1</button><button onclick="a('2')">2</button><button onclick="a('3')">3</button><button onclick="a('+')">+</button>
    <button onclick="a('0')" style="grid-column:span 2">0</button><button onclick="a('.')">.</button><button class="eq" onclick="ev()">=</button>
  </div>
</div>
<script>
const d=document.getElementById('disp');
function a(c){d.value+=c;}
function ev(){try{d.value=String(Function('return ('+d.value+')')());}catch(e){d.value='ERR';}}
d.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();ev();}});
</script></body></html>"""
    else:
        html = """<!doctype html><html><head><meta charset="utf-8"><title>Dive Workspace</title>
<style>
  *{box-sizing:border-box}
  body{margin:0;background:radial-gradient(circle at 50% 18%,#1C1C22,#0A0A0D 72%);color:#F5F5F7;font-family:-apple-system,BlinkMacSystemFont,'SF Pro Display','Inter','PingFang SC','Segoe UI',sans-serif;height:800px;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:22px;-webkit-font-smoothing:antialiased}
  .pill{padding:5px 14px;border-radius:99px;background:rgba(255,255,255,.07);border:.5px solid rgba(255,255,255,.16);color:#AEAEB2;font-size:12.5px;font-weight:500;letter-spacing:.2px}
  h1{margin:0;font-size:40px;font-weight:600;letter-spacing:-.8px;color:#F5F5F7}
  p{margin:0;color:#8E8E93;font-size:15px;font-weight:400}
  form{display:flex;gap:10px;width:640px;margin-top:6px}
  input{flex:1;height:48px;border-radius:14px;border:1px solid rgba(255,255,255,.15);background:rgba(28,28,32,.88);color:#F5F5F7;padding:0 18px;font-size:16px;outline:none}
  input:focus{border-color:#0A84FF}
  button{height:48px;padding:0 22px;border-radius:14px;border:none;background:#F5F5F7;color:#111114;font-size:15px;font-weight:600;cursor:pointer}
  .cards{display:flex;gap:12px;margin-top:10px}
  a.c{padding:11px 20px;border-radius:12px;background:rgba(255,255,255,.06);border:.5px solid rgba(255,255,255,.13);color:#D1D1D6;text-decoration:none;font-size:13.5px;font-weight:500}
</style></head><body>
  <div class="pill">● 独立后台沙盒 · 虚拟光标已就绪</div>
  <h1>Dive Workspace</h1>
  <p>AI 在此独立空间中浏览、点击与创作，完全不干扰你的前台鼠标与窗口焦点</p>
  <form onsubmit="event.preventDefault();if(q.value.trim())location.href='https://www.bing.com/search?q='+encodeURIComponent(q.value.trim())">
    <input id="q" placeholder="搜索网页，或下达指令由 Dive 自动操作…"/>
    <button type="submit">前往</button>
  </form>
  <div class="cards">
    <a class="c" href="https://www.bing.com">Bing</a>
    <a class="c" href="https://www.bilibili.com">Bilibili</a>
    <a class="c" href="https://github.com">GitHub</a>
  </div>
</body></html>"""
    return "data:text/html;charset=utf-8," + urllib.parse.quote(html)


class BackgroundWorkspace:
    """Isolated 1280x800 headless Chromium/Edge CDP workspace with pure-Pillow dry-run/CI fallback."""

    def __init__(
        self,
        guard: SafetyGuard,
        emit_overlay: Callable[[OverlayEvent], None],
        dry_run: bool = False,
        width: int = BG_WIDTH,
        height: int = BG_HEIGHT,
        browser_bin: Optional[str] = None,
    ) -> None:
        self.guard = guard
        self.emit_overlay = emit_overlay
        self.dry_run = dry_run
        self.width = width
        self.height = height
        self.monitor_rect = MonitorRect(0, 0, width, height)
        self.mapper = CoordinateMapper(self.monitor_rect)
        self.browser_bin = browser_bin if browser_bin is not None else find_local_chromium_binary()

        self._lock = threading.Lock()
        self._virtual_cursor: tuple[float, float] = (500.0, 500.0)
        self._current_url: str = "skydive://workspace"
        self._current_title: str = "CoDive 后台工作台"
        self._last_action_label: str = "待命"
        self._busy: bool = False

        # Independent Pop-Up human co-control tracking (foreground physical mouse NEVER blocks background AI!)
        self._last_popup_human_ts: float = 0.0
        self._popup_human_clicks: list[tuple[float, float]] = []

        # Cached frame state
        self._cached_pil: Optional[Image.Image] = None
        self._cached_pil_ts: float = 0.0
        self._prev_thumb: Optional[np.ndarray] = None
        self._last_emit_ts: float = 0.0

        # Virtual fallback canvas (used when dry_run=True or no browser binary installed)
        self._fallback_canvas = self._make_initial_fallback_canvas()

        # Dedicated background asyncio thread + CDP browser process
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._loop_thread: Optional[threading.Thread] = None
        self._loop_ready = threading.Event()
        self._proc: Optional[subprocess.Popen[bytes]] = None
        self._cdp_port: int = 0
        self._user_data_dir: str = ""
        self._ws: Any = None
        self._active_target_id: str = ""
        self._known_target_ids: list[str] = []
        self._msg_id: int = 0
        self._async_lock: Optional[asyncio.Lock] = None
        self._closed: bool = False

        atexit.register(self.close)

    @property
    def virtual_cursor(self) -> tuple[float, float]:
        with self._lock:
            return self._virtual_cursor

    @property
    def current_url(self) -> str:
        with self._lock:
            return self._current_url

    @property
    def current_title(self) -> str:
        with self._lock:
            return self._current_title

    @property
    def last_action_label(self) -> str:
        with self._lock:
            return self._last_action_label

    @property
    def is_busy(self) -> bool:
        with self._lock:
            return self._busy

    def _make_initial_fallback_canvas(self) -> Image.Image:
        img = Image.new("RGB", (self.width, self.height), (11, 17, 32))
        draw = ImageDraw.Draw(img)
        draw.rectangle((40, 36, self.width - 40, self.height - 36), outline=(56, 189, 248), width=2)
        draw.text((70, 72), "CoDive Zero-Interference Background Workspace (1280x800)", fill=(125, 211, 252))
        draw.text((70, 110), "Virtual AI Cursor Ready — Foreground physical mouse is 100% untouched.", fill=(148, 163, 184))
        return img

    def record_popup_human_activity(self) -> None:
        """Mark human mouse/wheel/keyboard interaction inside the Background Pop-Up PiP window."""
        with self._lock:
            self._last_popup_human_ts = time.monotonic()

    def record_popup_click(self, norm_x: float, norm_y: float) -> None:
        with self._lock:
            self._last_popup_human_ts = time.monotonic()
            self._popup_human_clicks.append((round(norm_x, 1), round(norm_y, 1)))
            if len(self._popup_human_clicks) > 16:
                self._popup_human_clicks = self._popup_human_clicks[-16:]

    def human_active_remaining(self, quiet_sec: float = 2.0) -> float:
        """Seconds remaining on Pop-Up human interaction lease (0.0 when user is only using foreground desktop!)."""
        with self._lock:
            ts = self._last_popup_human_ts
        if ts <= 0.0:
            return 0.0
        return max(0.0, float(quiet_sec) - (time.monotonic() - ts))

    def drain_popup_clicks(self) -> list[tuple[float, float]]:
        with self._lock:
            out = list(self._popup_human_clicks)
            self._popup_human_clicks.clear()
            return out

    def start_warmup(self) -> None:
        """Pre-warm headless browser asynchronously in the background so first task has 0ms cold start."""
        if self.dry_run or not self.browser_bin or self._closed:
            return
        threading.Thread(target=self._safe_warmup, name="skydive-bg-warmup", daemon=True).start()

    def _safe_warmup(self) -> None:
        try:
            self._run_coro(self._ensure_cdp_ready_async(), timeout=10.0)
        except Exception:
            pass

    def _ensure_loop_thread(self) -> asyncio.AbstractEventLoop:
        with self._lock:
            if self._loop is not None and self._loop_thread is not None and self._loop_thread.is_alive():
                return self._loop
            self._loop_ready.clear()
            t = threading.Thread(target=self._loop_main, name="skydive-bg-cdp-loop", daemon=True)
            self._loop_thread = t
            t.start()
        self._loop_ready.wait(timeout=3.0)
        assert self._loop is not None
        return self._loop

    def _loop_main(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self._async_lock = asyncio.Lock()
        self._loop_ready.set()
        loop.run_forever()

    def _run_coro(self, coro: Any, timeout: float = 12.0) -> Any:
        loop = self._ensure_loop_thread()
        fut = asyncio.run_coroutine_threadsafe(coro, loop)
        return fut.result(timeout=timeout)

    async def _ensure_cdp_ready_async(self) -> bool:
        if self.dry_run or not self.browser_bin or self._closed:
            return False
        assert self._async_lock is not None
        async with self._async_lock:
            if self._proc is None or self._proc.poll() is not None:
                await self._spawn_headless_browser_async()
            if self._ws is None:
                await self._attach_latest_tab_async()
            return self._ws is not None

    async def _spawn_headless_browser_async(self) -> None:
        assert self.browser_bin is not None
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        self._cdp_port = int(sock.getsockname()[1])
        sock.close()

        if not self._user_data_dir:
            base_profile = os.path.join(tempfile.gettempdir(), "nano_skydive_bg_profile")
            os.makedirs(base_profile, exist_ok=True)
            self._user_data_dir = tempfile.mkdtemp(prefix="session_", dir=base_profile)

        home_url = build_studio_data_url("home")
        cmd = [
            self.browser_bin,
            "--headless=new",
            "--disable-gpu",
            f"--remote-debugging-port={self._cdp_port}",
            "--remote-allow-origins=*",
            f"--user-data-dir={self._user_data_dir}",
            f"--window-size={self.width},{self.height}",
            "--force-device-scale-factor=1",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-timer-throttling",
            "--disable-renderer-backgrounding",
            "--disable-backgrounding-occluded-windows",
            "--autoplay-policy=no-user-gesture-required",
            "--mute-audio",
            home_url,
        ]
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        self._proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
        )
        self._ws = None
        self._active_target_id = ""
        self._known_target_ids.clear()

        # Wait up to 6s for CDP HTTP list endpoint
        async with httpx.AsyncClient(timeout=1.2) as client:
            for _ in range(45):
                try:
                    r = await client.get(f"http://127.0.0.1:{self._cdp_port}/json/list")
                    if r.status_code == 200 and any(t.get("type") == "page" for t in r.json()):
                        break
                except Exception:
                    pass
                await asyncio.sleep(0.12)

    async def _attach_latest_tab_async(self) -> None:
        if not self._cdp_port:
            return
        async with httpx.AsyncClient(timeout=1.5) as client:
            r = await client.get(f"http://127.0.0.1:{self._cdp_port}/json/list")
            pages = [t for t in r.json() if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]
        if not pages:
            return

        # Detect newly opened tabs (e.g. target="_blank" video/image links) and follow the newest tab!
        chosen = pages[0]
        for p in pages:
            tid = str(p.get("id", ""))
            if tid and tid not in self._known_target_ids:
                self._known_target_ids.append(tid)
                chosen = p
        if self._active_target_id and chosen.get("id") == self._active_target_id and self._ws is not None:
            self._update_meta(str(chosen.get("url", "")), str(chosen.get("title", "")))
            return

        if self._ws is not None:
            try:
                await self._ws.close()
            except Exception:
                pass
            self._ws = None

        ws_url = str(chosen["webSocketDebuggerUrl"])
        self._ws = await websockets.connect(ws_url, max_size=24 * 1024 * 1024, compression=None)
        self._active_target_id = str(chosen.get("id", ""))
        self._update_meta(str(chosen.get("url", "")), str(chosen.get("title", "")))
        await self._cdp_send_unlocked("Page.enable", {})
        await self._cdp_send_unlocked(
            "Emulation.setDeviceMetricsOverride",
            {"width": self.width, "height": self.height, "deviceScaleFactor": 1, "mobile": False},
        )
        await self._cdp_send_unlocked("Emulation.setFocusEmulationEnabled", {"enabled": True})

    def _update_meta(self, url: str, title: str) -> None:
        clean_url = "skydive://studio" if url.startswith("data:text/html") else (url or self._current_url)
        clean_title = title.strip() or self._current_title
        with self._lock:
            self._current_url = clean_url
            self._current_title = clean_title

    async def _cdp_send_unlocked(self, method: str, params: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        if self._ws is None:
            raise RuntimeError("CDP WebSocket is not connected")
        self._msg_id += 1
        req_id = self._msg_id
        await self._ws.send(json.dumps({"id": req_id, "method": method, "params": params or {}}))
        while True:
            raw = await asyncio.wait_for(self._ws.recv(), timeout=8.0)
            msg = json.loads(raw)
            if msg.get("id") == req_id:
                if "error" in msg:
                    raise RuntimeError(f"CDP {method} error: {msg['error']}")
                return msg.get("result") or {}

    async def _cdp_call(self, method: str, params: Optional[dict[str, Any]] = None, check_tabs: bool = False) -> dict[str, Any]:
        ready = await self._ensure_cdp_ready_async()
        if not ready:
            return {}
        assert self._async_lock is not None
        async with self._async_lock:
            try:
                if check_tabs:
                    await self._attach_latest_tab_async()
                return await self._cdp_send_unlocked(method, params)
            except Exception:
                # Auto-heal broken tab WebSocket once
                self._ws = None
                await self._attach_latest_tab_async()
                if self._ws is None:
                    return {}
                return await self._cdp_send_unlocked(method, params)

    def capture_pil(self, force_fresh: bool = False) -> Image.Image:
        """Capture 1280x800 PIL RGB image from the background workspace without touching OS foreground."""
        now = time.monotonic()
        with self._lock:
            if not force_fresh and self._cached_pil is not None and (now - self._cached_pil_ts) < 0.065:
                return self._cached_pil.copy()

        if self.dry_run or not self.browser_bin or self._closed:
            with self._lock:
                img = self._fallback_canvas.copy()
                self._cached_pil = img
                self._cached_pil_ts = now
                return img.copy()

        try:
            res = self._run_coro(
                self._cdp_call(
                    "Page.captureScreenshot",
                    {"format": "jpeg", "quality": 82, "optimizeForSpeed": True},
                ),
                timeout=6.0,
            )
            b64 = res.get("data", "")
            if b64:
                raw = base64.b64decode(b64)
                img = Image.open(io.BytesIO(raw)).convert("RGB")
                if img.size != (self.width, self.height):
                    img = img.resize((self.width, self.height), Image.Resampling.BILINEAR)
                with self._lock:
                    self._cached_pil = img
                    self._cached_pil_ts = time.monotonic()
                return img.copy()
        except Exception:
            pass

        with self._lock:
            if self._cached_pil is not None:
                return self._cached_pil.copy()
            return self._fallback_canvas.copy()

    def capture_stream_frame(self, force: bool = False, max_dim: int = 1600, jpeg_quality: int = 82) -> Optional[ScreenFrame]:
        now = time.monotonic()
        img = self.capture_pil(force_fresh=force)
        thumb = np.asarray(img.resize((64, 40), Image.Resampling.BILINEAR), dtype=np.float32)
        diff_score = 100.0 if self._prev_thumb is None else float(np.mean(np.abs(thumb - self._prev_thumb)))
        heartbeat_due = (now - self._last_emit_ts) >= 4.0
        if not force and not heartbeat_due and diff_score < 1.8:
            return None

        self._prev_thumb = thumb
        self._last_emit_ts = now
        w, h = img.size
        scale = min(1.0, max_dim / float(max(w, h)))
        if scale < 1.0:
            w, h = max(1, round(w * scale)), max(1, round(h * scale))
            img = img.resize((w, h), Image.Resampling.BILINEAR)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=jpeg_quality, optimize=False)
        return ScreenFrame(
            jpeg_bytes=buf.getvalue(),
            width=w,
            height=h,
            monitor=self.monitor_rect,
            timestamp=now,
            diff_score=round(diff_score, 2),
        )

    def quick_thumb(self, force_fresh: bool = True) -> np.ndarray:
        img = self.capture_pil(force_fresh=force_fresh)
        return np.asarray(img.resize((64, 40), Image.Resampling.BILINEAR), dtype=np.float32)

    def capture_high_res(self, max_dim: int = 2048, quality: int = 88) -> ScreenFrame:
        img = self.capture_pil(force_fresh=True)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality)
        return ScreenFrame(
            jpeg_bytes=buf.getvalue(),
            width=img.width,
            height=img.height,
            monitor=self.monitor_rect,
            timestamp=time.monotonic(),
            diff_score=100.0,
        )

    def capture_crop_zoom(
        self, center_x: float, center_y: float, half_span: float = 180.0, quality: int = 92
    ) -> tuple[bytes, float, float, float, float]:
        img = self.capture_pil(force_fresh=True)
        return crop_square_zoom_pil(img, center_x, center_y, half_span=half_span, quality=quality)

    def wait_for_dom_settle(self, quiet_ms: int = 55, max_ms: int = 520) -> Optional[dict[str, Any]]:
        """Event-driven CDP DOM MutationObserver + in-flight fetch/XHR + rAF settle barrier (0 screenshot overhead)."""
        if self.dry_run or not self.browser_bin or self._closed:
            return None
        try:
            js = build_cdp_await_dom_settle_js(quiet_ms=quiet_ms, max_ms=max_ms)
            res = self._run_coro(
                self._cdp_call(
                    "Runtime.evaluate",
                    {"expression": js, "awaitPromise": True, "returnByValue": True},
                ),
                timeout=max(1.0, (max_ms / 1000.0) + 0.75),
            )
            raw_val = (res.get("result") or {}).get("value")
            if isinstance(raw_val, str):
                parsed = json.loads(raw_val)
                if isinstance(parsed, dict):
                    with self._lock:
                        self._cached_pil_ts = 0.0
                    return parsed
        except Exception:
            pass
        return None

    def query_interactive_controls(self) -> list[UIControlNode]:
        """Extract live interactive DOM bounding boxes & labels in ~2ms for zero-token MoG structural grounding."""
        if self.dry_run or not self.browser_bin or self._closed:
            return []
        try:
            res = self._run_coro(
                self._cdp_call("Runtime.evaluate", {"expression": CDP_EXTRACT_CONTROLS_JS, "returnByValue": True}),
                timeout=1.5,
            )
            raw_val = (res.get("result") or {}).get("value")
            return StructuralGrounder.parse_controls_payload(raw_val)
        except Exception:
            return []

    def capture_dom_checkpoint(self) -> dict[str, Any]:
        """Snapshot form input values, scroll offset, and URL before a mutating action for Time-Machine `/undo`."""
        if self.dry_run or not self.browser_bin or self._closed:
            return {"url": self.current_url, "title": self.current_title, "sx": 0, "sy": 0, "fields": []}
        try:
            res = self._run_coro(
                self._cdp_call("Runtime.evaluate", {"expression": CDP_CAPTURE_DOM_STATE_JS, "returnByValue": True}),
                timeout=1.5,
            )
            raw_val = (res.get("result") or {}).get("value")
            if isinstance(raw_val, str):
                parsed = json.loads(raw_val)
                if isinstance(parsed, dict):
                    return parsed
        except Exception:
            pass
        return {}

    def restore_dom_checkpoint(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        """Rewind Background Workspace DOM state (URL navigation or form values + scroll) deterministically."""
        if self.dry_run or not self.browser_bin or self._closed or not snapshot:
            return {"restored": False, "dry_run": self.dry_run}
        snap_url = str(snapshot.get("url") or "")
        try:
            cur_r = self._run_coro(
                self._cdp_call("Runtime.evaluate", {"expression": "location.href", "returnByValue": True}),
                timeout=1.5,
            )
            cur_url = str((cur_r.get("result") or {}).get("value") or "")
            if snap_url and cur_url and snap_url != cur_url:
                self._run_coro(self._cdp_call("Page.navigate", {"url": snap_url}), timeout=4.0)
                time.sleep(0.22)
            js = build_cdp_restore_dom_js(snapshot)
            res = self._run_coro(
                self._cdp_call("Runtime.evaluate", {"expression": js, "returnByValue": True}),
                timeout=2.0,
            )
            raw_val = (res.get("result") or {}).get("value")
            info = json.loads(raw_val) if isinstance(raw_val, str) else {}
            self.capture_pil(force_fresh=True)
            return {"restored": True, "method": "cdp_dom_restore", **(info if isinstance(info, dict) else {})}
        except Exception as exc:
            return {"restored": False, "error": str(exc)}

    def extract_clean_page_text(self, max_chars: int = 4000) -> dict[str, Any]:
        """Extract clean full-page visible text, input fields, and Markdown tables via CDP without OCR errors."""
        if self.dry_run or not self.browser_bin or self._closed:
            return {"title": self.current_title, "url": self.current_url, "content": "", "length": 0}
        try:
            js = CDP_EXTRACT_CLEAN_PAGE_JS.replace("(4000)", f"({max(200, min(12000, int(max_chars)))})")
            res = self._run_coro(
                self._cdp_call("Runtime.evaluate", {"expression": js, "returnByValue": True}),
                timeout=2.0,
            )
            raw_val = (res.get("result") or {}).get("value")
            if isinstance(raw_val, str):
                parsed = json.loads(raw_val)
                if isinstance(parsed, dict):
                    return parsed
        except Exception:
            pass
        return {"title": self.current_title, "url": self.current_url, "content": "", "length": 0}

    def pop_out_to_foreground(self) -> tuple[bool, str]:
        """Materialize the current background workspace page into the user's real foreground browser."""
        url = self.current_url
        if not url or url.startswith("skydive://"):
            url = "https://www.bing.com"
        try:
            webbrowser.open(url, new=2)
            return True, url
        except Exception as exc:
            return False, str(exc)

    def navigate_back(self) -> None:
        if self.dry_run or not self.browser_bin:
            return
        try:
            self._run_coro(
                self._cdp_call("Runtime.evaluate", {"expression": "history.back()", "returnByValue": True}),
                timeout=4.0,
            )
        except Exception:
            pass

    def reload_page(self) -> None:
        if self.dry_run or not self.browser_bin:
            return
        try:
            self._run_coro(self._cdp_call("Page.reload", {}), timeout=5.0)
        except Exception:
            pass

    def _set_cursor_and_emit(self, nx: float, ny: float, label: str, ripple: bool = True) -> tuple[int, int]:
        clamped_x = max(0.0, min(1000.0, float(nx)))
        clamped_y = max(0.0, min(1000.0, float(ny)))
        px, py = self.mapper.to_screen(clamped_x, clamped_y)
        with self._lock:
            self._virtual_cursor = (clamped_x, clamped_y)
            self._last_action_label = label
        self.emit_overlay(
            OverlayEvent(
                "bg_cursor",
                {
                    "x": clamped_x,
                    "y": clamped_y,
                    "label": label,
                    "ripple": ripple,
                    "title": self.current_title,
                    "url": self.current_url,
                },
            )
        )
        return px, py

    def _draw_fallback_mark(self, px: int, py: int, label: str, line_to: Optional[tuple[int, int]] = None) -> None:
        with self._lock:
            draw = ImageDraw.Draw(self._fallback_canvas)
            if line_to is not None:
                draw.line((px, py, line_to[0], line_to[1]), fill=(56, 189, 248), width=4)
            else:
                draw.ellipse((px - 8, py - 8, px + 8, py + 8), outline=(16, 185, 129), width=3)
            draw.rectangle((60, self.height - 84, self.width - 60, self.height - 46), fill=(15, 23, 42))
            draw.text((74, self.height - 74), f"Last BG Action: {label} @ ({px},{py})", fill=(226, 232, 240))

    def execute(
        self,
        name: str,
        args: dict[str, Any],
        epoch: Optional[int] = None,
        collab_mode: CollabMode = CollabMode.AUTO,
        verify_execution: bool = True,
        from_human_popup: bool = False,
    ) -> dict[str, Any]:
        """Execute a GUI tool inside the isolated Background Workspace (0px physical mouse interference)."""
        act_epoch = self.guard.current_epoch if epoch is None else epoch

        if name in ("point_at", "highlight_box", "clear_annotations", "checkpoint_user"):
            if self.guard.state == AgentState.STOPPED:
                return {"status": "stopped", "reason": "Session stopped", "background": True}
            if act_epoch != self.guard.current_epoch:
                return {"status": "interrupted", "reason": "Stale instruction epoch", "background": True}
            return self._exec_bg_guidance(name, args)

        if not from_human_popup:
            aborted, reason = self.guard.should_abort(act_epoch)
            if aborted:
                return {"status": "blocked", "reason": reason, "background": True}

            if collab_mode == CollabMode.TEACH:
                tx = float(args.get("x", args.get("x1", 500.0)))
                ty = float(args.get("y", args.get("y1", 500.0)))
                lbl = str(args.get("target") or f"Teach: {name}")
                self._exec_bg_guidance("point_at", {"x": tx, "y": ty, "label": lbl})
                return {"status": "guided_only", "mode": "teach", "label": lbl, "background": True}

            # Yield ONLY if human is actively clicking inside the Background Pop-Up window!
            if not self.dry_run and self.human_active_remaining(0.65) > 0.0:
                return {
                    "status": "yielded_to_human",
                    "yielded": True,
                    "background": True,
                    "reason": "Human is interacting inside the Background Pop-Up window; yielded virtual cursor.",
                }

        before_thumb = None
        if verify_execution and not self.dry_run and not from_human_popup and name != "wait":
            try:
                # Reuse cached frame if captured within the last 120ms (avoids redundant CDP roundtrip inside RSI skills!)
                fresh_needed = (time.monotonic() - self._cached_pil_ts) > 0.12
                before_thumb = self.quick_thumb(force_fresh=fresh_needed)
            except Exception:
                before_thumb = None

        with self._lock:
            self._busy = True
        if not from_human_popup:
            self.guard.set_state(AgentState.ACTING, f"👻 后台: {name}")
        try:
            res = self._dispatch_bg(name, args, act_epoch)
            res["background"] = True
            if not from_human_popup and self.guard.state == AgentState.ACTING:
                self.guard.set_state(AgentState.WATCHING, f"👻 后台就绪 · {self.current_title[:24]}")
            if before_thumb is not None and res.get("status") == "ok":
                time.sleep(0.08)
                try:
                    after_thumb = self.quick_thumb()
                    abs_d = np.abs(after_thumb - before_thumb)
                    diff = round(float(np.mean(abs_d)), 2)
                    max_diff = round(float(np.max(abs_d)), 2)
                    res["pixel_diff"] = diff
                    res["verified_change"] = (diff >= 0.18) or (max_diff >= 4.5)
                except Exception:
                    pass
            return res
        except Exception as exc:
            if not from_human_popup and self.guard.state == AgentState.ACTING:
                self.guard.set_state(AgentState.WATCHING)
            return {"status": "error", "error": str(exc), "background": True}
        finally:
            with self._lock:
                self._busy = False

    def _exec_bg_guidance(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "clear_annotations":
            self.emit_overlay(OverlayEvent("bg_clear", {}))
            return {"status": "ok", "action": "clear_annotations", "background": True}
        if name in ("point_at", "checkpoint_user"):
            nx, ny = float(args.get("x", 500.0)), float(args.get("y", 500.0))
            lbl = ("请你确认: " if name == "checkpoint_user" else "") + str(args.get("label", "Look here"))
            self._set_cursor_and_emit(nx, ny, lbl, ripple=True)
            self.emit_overlay(OverlayEvent("bg_pointer", {"x": nx, "y": ny, "label": lbl}))
            if name == "checkpoint_user":
                self.emit_overlay(OverlayEvent("bg_popup_request", {"reason": lbl, "auto": True}))
            return {"status": "ok", "action": name, "x": nx, "y": ny, "label": lbl, "background": True}
        x1, y1 = float(args.get("x1", 300)), float(args.get("y1", 300))
        x2, y2 = float(args.get("x2", 700)), float(args.get("y2", 700))
        lbl = str(args.get("label", "Look here"))
        self.emit_overlay(OverlayEvent("bg_box", {"x1": x1, "y1": y1, "x2": x2, "y2": y2, "label": lbl}))
        return {"status": "ok", "action": "highlight_box", "label": lbl, "background": True}

    @staticmethod
    def _cdp_modifiers_mask(mods: list[str]) -> int:
        mask = 0
        for m in mods:
            ml = m.lower().strip()
            if ml in ("alt", "option"):
                mask |= 1
            elif ml in ("ctrl", "control"):
                mask |= 2
            elif ml in ("cmd", "command", "meta", "win", "super"):
                mask |= 4
            elif ml == "shift":
                mask |= 8
        return mask

    def _dispatch_bg(self, name: str, args: dict[str, Any], epoch: int) -> dict[str, Any]:
        use_virtual_only = self.dry_run or not self.browser_bin

        if name == "click":
            btn = str(args.get("button", "left")).lower()
            if btn not in ("left", "right", "middle"):
                btn = "left"
            clicks = max(1, min(3, int(args.get("clicks", 1))))
            mods = [str(m) for m in (args.get("modifiers") or [])]
            mod_mask = self._cdp_modifiers_mask(mods)
            lbl = str(args.get("target") or f"{btn}×{clicks}")
            px, py = self._set_cursor_and_emit(args["x"], args["y"], f"点击: {lbl}", ripple=True)
            if use_virtual_only:
                self._draw_fallback_mark(px, py, f"click({lbl})")
                return {"status": "ok", "dry_run": self.dry_run, "screen_xy": [px, py], "clicks": clicks}

            async def _do_click() -> None:
                await self._cdp_call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": px, "y": py, "modifiers": mod_mask})
                for c in range(1, clicks + 1):
                    await self._cdp_call(
                        "Input.dispatchMouseEvent",
                        {"type": "mousePressed", "x": px, "y": py, "button": btn, "clickCount": c, "modifiers": mod_mask},
                    )
                    await self._cdp_call(
                        "Input.dispatchMouseEvent",
                        {"type": "mouseReleased", "x": px, "y": py, "button": btn, "clickCount": c, "modifiers": mod_mask},
                    )
                    if c < clicks:
                        await asyncio.sleep(0.035)
                await asyncio.sleep(0.12)
                # Follow newly opened tab if target="_blank" link was clicked
                await self._cdp_call("Runtime.evaluate", {"expression": "document.title", "returnByValue": True}, check_tabs=True)
                await self._refresh_title_url_async()

            self._run_coro(_do_click(), timeout=8.0)
            return {"status": "ok", "dry_run": False, "screen_xy": [px, py], "clicks": clicks}

        if name == "long_press":
            btn = str(args.get("button", "left")).lower()
            dur_ms = max(200, min(10000, int(args.get("duration_ms", args.get("ms", 3100)))))
            lbl = str(args.get("target") or f"长按 {dur_ms}ms")
            px, py = self._set_cursor_and_emit(args["x"], args["y"], f"长按: {lbl}", ripple=True)
            if use_virtual_only:
                self._draw_fallback_mark(px, py, f"long_press({dur_ms}ms)")
                return {"status": "ok", "dry_run": self.dry_run, "screen_xy": [px, py], "held_ms": dur_ms}

            self._run_coro(
                self._cdp_call("Input.dispatchMouseEvent", {"type": "mousePressed", "x": px, "y": py, "button": btn, "clickCount": 1}),
                timeout=5.0,
            )
            try:
                deadline = time.monotonic() + dur_ms / 1000.0
                while time.monotonic() < deadline:
                    aborted, why = self.guard.should_abort(epoch)
                    if aborted:
                        return {"status": "interrupted", "reason": why}
                    time.sleep(min(0.025, max(0.0, deadline - time.monotonic())))
            finally:
                try:
                    self._run_coro(
                        self._cdp_call("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": px, "y": py, "button": btn, "clickCount": 1}),
                        timeout=4.0,
                    )
                except Exception:
                    pass
            return {"status": "ok", "dry_run": False, "screen_xy": [px, py], "held_ms": dur_ms}

        if name == "drag":
            x1 = args.get("x1", args.get("from_x", args.get("start_x")))
            y1 = args.get("y1", args.get("from_y", args.get("start_y")))
            x2 = args.get("x2", args.get("to_x", args.get("end_x")))
            y2 = args.get("y2", args.get("to_y", args.get("end_y")))
            if None in (x1, y1, x2, y2):
                return {"status": "error", "error": "drag requires x1, y1, x2, y2"}
            px1, py1 = self._set_cursor_and_emit(float(x1), float(y1), "拖拽起点", ripple=True)
            px2, py2 = self.mapper.to_screen(float(x2), float(y2))
            dur = max(100, min(3000, int(args.get("duration_ms", 320)))) / 1000.0
            steps = max(8, int(dur * 45))
            if use_virtual_only:
                self._draw_fallback_mark(px1, py1, "drag", line_to=(px2, py2))
                self._set_cursor_and_emit(float(x2), float(y2), "拖拽终点", ripple=True)
                return {"status": "ok", "dry_run": self.dry_run, "from": [px1, py1], "to": [px2, py2]}

            self._run_coro(
                self._cdp_call("Input.dispatchMouseEvent", {"type": "mousePressed", "x": px1, "y": py1, "button": "left", "buttons": 1, "clickCount": 1}),
                timeout=5.0,
            )
            try:
                for i in range(1, steps + 1):
                    aborted, why = self.guard.should_abort(epoch)
                    if aborted:
                        return {"status": "interrupted", "reason": why, "completed_steps": i - 1, "total_steps": steps}
                    t = i / steps
                    cx, cy = round(px1 + (px2 - px1) * t), round(py1 + (py2 - py1) * t)
                    self._run_coro(
                        self._cdp_call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": cx, "y": cy, "button": "left", "buttons": 1}),
                        timeout=4.0,
                    )
                    time.sleep(max(0.005, dur / steps))
            finally:
                try:
                    self._run_coro(
                        self._cdp_call("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": px2, "y": py2, "button": "left", "buttons": 0, "clickCount": 1}),
                        timeout=4.0,
                    )
                except Exception:
                    pass
            self._set_cursor_and_emit(float(x2), float(y2), "拖拽完成", ripple=True)
            return {"status": "ok", "dry_run": False, "from": [px1, py1], "to": [px2, py2]}

        if name == "draw_path":
            raw_pts = args.get("points") or []
            norm_pts: list[tuple[float, float]] = []
            for pt in raw_pts:
                if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                    norm_pts.append((float(pt[0]), float(pt[1])))
                elif isinstance(pt, dict) and "x" in pt and "y" in pt:
                    norm_pts.append((float(pt["x"]), float(pt["y"])))
            if len(norm_pts) < 2:
                return {"status": "error", "error": "draw_path requires at least 2 [x, y] points"}
            if bool(args.get("closed", False)) and norm_pts[0] != norm_pts[-1]:
                norm_pts.append(norm_pts[0])
            px_pts = [self.mapper.to_screen(nx, ny) for nx, ny in norm_pts]
            self._set_cursor_and_emit(norm_pts[0][0], norm_pts[0][1], f"绘制轨迹 ({len(norm_pts)}点)", ripple=True)
            if use_virtual_only:
                for i in range(len(px_pts) - 1):
                    self._draw_fallback_mark(px_pts[i][0], px_pts[i][1], "draw_path", line_to=px_pts[i + 1])
                self._set_cursor_and_emit(norm_pts[-1][0], norm_pts[-1][1], "绘制完成", ripple=True)
                return {"status": "ok", "dry_run": self.dry_run, "vertices": len(norm_pts)}

            x0, y0 = px_pts[0]
            self._run_coro(
                self._cdp_call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x0, "y": y0}),
                timeout=4.0,
            )
            self._run_coro(
                self._cdp_call("Input.dispatchMouseEvent", {"type": "mousePressed", "x": x0, "y": y0, "button": "left", "buttons": 1, "clickCount": 1}),
                timeout=4.0,
            )
            try:
                for seg_i in range(len(px_pts) - 1):
                    ax, ay = px_pts[seg_i]
                    bx, by = px_pts[seg_i + 1]
                    sub = max(4, min(14, int(math.hypot(bx - ax, by - ay) // 24) + 1))
                    for s in range(1, sub + 1):
                        aborted, why = self.guard.should_abort(epoch)
                        if aborted:
                            return {"status": "interrupted", "reason": why, "completed_segments": seg_i}
                        cx, cy = round(ax + (bx - ax) * (s / sub)), round(ay + (by - ay) * (s / sub))
                        self._run_coro(
                            self._cdp_call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": cx, "y": cy, "button": "left", "buttons": 1}),
                            timeout=4.0,
                        )
                        time.sleep(0.005)
            finally:
                xe, ye = px_pts[-1]
                try:
                    self._run_coro(
                        self._cdp_call("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": xe, "y": ye, "button": "left", "buttons": 0, "clickCount": 1}),
                        timeout=4.0,
                    )
                except Exception:
                    pass
            self._set_cursor_and_emit(norm_pts[-1][0], norm_pts[-1][1], "绘制完成", ripple=True)
            return {"status": "ok", "dry_run": False, "vertices": len(norm_pts)}

        if name == "scroll":
            nx = float(args.get("x", self.virtual_cursor[0]))
            ny = float(args.get("y", self.virtual_cursor[1]))
            dx = int(args.get("dx", 0))
            dy = int(args.get("dy", -5))
            px, py = self._set_cursor_and_emit(nx, ny, f"滚动 ({dy})", ripple=False)
            if use_virtual_only:
                self._draw_fallback_mark(px, py, f"scroll(dy={dy})")
                return {"status": "ok", "dry_run": self.dry_run, "dx": dx, "dy": dy}
            # Negative dy in our protocol means scroll DOWN page -> positive wheel deltaY in browser
            wheel_y = -dy * 95
            wheel_x = dx * 95
            self._run_coro(
                self._cdp_call(
                    "Input.dispatchMouseEvent",
                    {"type": "mouseWheel", "x": px, "y": py, "deltaX": wheel_x, "deltaY": wheel_y},
                ),
                timeout=5.0,
            )
            time.sleep(0.08)
            return {"status": "ok", "dry_run": False, "dx": dx, "dy": dy}

        if name == "mouse_move":
            lbl = str(args.get("target") or "hover")
            px, py = self._set_cursor_and_emit(args["x"], args["y"], f"悬停: {lbl}", ripple=False)
            if not use_virtual_only:
                self._run_coro(
                    self._cdp_call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": px, "y": py}),
                    timeout=4.0,
                )
            return {"status": "ok", "dry_run": self.dry_run, "screen_xy": [px, py], "hovered": True}

        if name in ("type_text", "paste_text"):
            text = str(args.get("text", "")).replace("\r\n", "\n").replace("\r", "\n")
            clear_first = bool(args.get("clear_first", False))
            press_enter = bool(args.get("press_enter", False))
            px, py = None, None
            if args.get("x") is not None and args.get("y") is not None:
                px, py = self._set_cursor_and_emit(float(args["x"]), float(args["y"]), f"输入: {text[:16]}", ripple=True)
            if use_virtual_only:
                self._draw_fallback_mark(px or 640, py or 400, f"type({text[:20]})")
                return {"status": "ok", "dry_run": self.dry_run, "typed_chars": len(text)}

            async def _do_type() -> None:
                if px is not None and py is not None:
                    # Only click (px, py) if that element is not already focused — prevents wiping Ctrl+A selection or scrambling textarea caret!
                    r_same = await self._cdp_call(
                        "Runtime.evaluate",
                        {
                            "expression": f"(() => {{ const hit = document.elementFromPoint({px}, {py}); return !!(hit && hit === document.activeElement); }})()",
                            "returnByValue": True,
                        },
                    )
                    already_focused = bool((r_same.get("result") or {}).get("value"))
                    if not already_focused:
                        await self._cdp_call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": px, "y": py})
                        await self._cdp_call("Input.dispatchMouseEvent", {"type": "mousePressed", "x": px, "y": py, "button": "left", "clickCount": 1})
                        await self._cdp_call("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": px, "y": py, "button": "left", "clickCount": 1})
                        await asyncio.sleep(0.04)
                if clear_first:
                    await self._cdp_call(
                        "Runtime.evaluate",
                        {
                            "expression": (
                                "(() => { const el = document.activeElement; "
                                "if (el && ('value' in el)) { el.value = ''; el.dispatchEvent(new Event('input', {bubbles:true})); } "
                                "else if (el && el.isContentEditable) { el.innerText = ''; } })()"
                            )
                        },
                    )
                if text:
                    lines = text.split("\n")
                    for idx_l, chunk in enumerate(lines):
                        if chunk:
                            await self._cdp_call("Input.insertText", {"text": chunk})
                        if idx_l < len(lines) - 1:
                            # `Input.insertText("\n")` reliably inserts a real line break inside <textarea> & contenteditable in Chromium CDP!
                            await self._cdp_call("Input.insertText", {"text": "\n"})
                    await self._cdp_call(
                        "Runtime.evaluate",
                        {
                            "expression": (
                                "(() => { const el = document.activeElement; "
                                "if (el) el.dispatchEvent(new Event('input', {bubbles:true})); })()"
                            )
                        },
                    )
                if press_enter:
                    await asyncio.sleep(0.04)
                    await self._send_cdp_key_event("keyDown", "enter")
                    await self._send_cdp_key_event("keyUp", "enter")
                    await asyncio.sleep(0.15)
                    await self._refresh_title_url_async()

            self._run_coro(_do_type(), timeout=10.0)
            return {"status": "ok", "dry_run": False, "typed_chars": len(text)}

        if name == "hotkey":
            raw_keys = [str(k).lower().strip() for k in (args.get("keys") or []) if str(k).strip()]
            if not raw_keys:
                return {"status": "error", "error": "Empty keys list"}
            if tuple(raw_keys) in DANGEROUS_HOTKEYS:
                return {"status": "blocked", "reason": f"Blocked dangerous hotkey {raw_keys}"}
            combo = "+".join(raw_keys)
            with self._lock:
                self._last_action_label = f"快捷键: {combo}"
            if use_virtual_only:
                self._draw_fallback_mark(640, 400, f"hotkey({combo})")
                return {"status": "ok", "dry_run": self.dry_run, "keys": raw_keys}

            async def _do_hotkey() -> None:
                if raw_keys in (["alt", "left"], ["cmd", "left"]):
                    await self._cdp_call("Runtime.evaluate", {"expression": "history.back()"})
                    return
                if raw_keys in (["ctrl", "r"], ["f5"]):
                    await self._cdp_call("Page.reload", {})
                    return
                if raw_keys in (["ctrl", "a"], ["cmd", "a"]):
                    await self._cdp_call(
                        "Runtime.evaluate",
                        {"expression": "(() => { const el=document.activeElement; if(el&&el.select) el.select(); else document.execCommand('selectAll'); })()"},
                    )
                    return
                mods = [k for k in raw_keys[:-1] if k in ("ctrl", "control", "alt", "option", "shift", "cmd", "command", "meta", "win")]
                main_k = raw_keys[-1]
                await self._send_cdp_key_tap(main_k, modifiers=self._cdp_modifiers_mask(mods))

            self._run_coro(_do_hotkey(), timeout=6.0)
            return {"status": "ok", "dry_run": False, "keys": raw_keys}

        if name == "hold_key":
            raw_k = args.get("keys") or ([args["key"]] if args.get("key") else [])
            raw_keys = [str(k).lower().strip() for k in raw_k if str(k).strip()]
            if not raw_keys:
                return {"status": "error", "error": "hold_key requires keys"}
            dur_ms = max(40, min(6000, int(args.get("duration_ms", args.get("ms", 450)))))
            if use_virtual_only:
                return {"status": "ok", "dry_run": self.dry_run, "keys": raw_keys, "held_ms": dur_ms}
            main_k = raw_keys[-1]
            deadline = time.monotonic() + dur_ms / 1000.0
            try:
                while time.monotonic() < deadline:
                    aborted, why = self.guard.should_abort(epoch)
                    if aborted:
                        return {"status": "interrupted", "reason": why}
                    self._run_coro(self._send_cdp_key_event("rawKeyDown", main_k), timeout=3.0)
                    time.sleep(min(0.035, max(0.0, deadline - time.monotonic())))
            finally:
                try:
                    self._run_coro(self._send_cdp_key_event("keyUp", main_k), timeout=3.0)
                except Exception:
                    pass
            return {"status": "ok", "dry_run": False, "keys": raw_keys, "held_ms": dur_ms}

        if name == "open_url":
            raw = str(args.get("url", "")).strip()
            if not raw:
                return {"status": "error", "error": "Empty url"}
            if raw.startswith(("http://", "https://", "data:")):
                final_url = raw
            elif "." in raw and " " not in raw and not any("\u4e00" <= c <= "\u9fff" for c in raw):
                final_url = f"https://{raw}"
            else:
                final_url = f"https://www.bing.com/search?q={urllib.parse.quote_plus(raw)}"
            with self._lock:
                self._current_url = "skydive://studio" if final_url.startswith("data:") else final_url
                self._last_action_label = f"打开: {self._current_url[:36]}"
            self.emit_overlay(OverlayEvent("bg_status", {"title": self.current_title, "url": self.current_url, "action": self._last_action_label}))
            if use_virtual_only:
                self._draw_fallback_mark(640, 120, f"open_url({final_url[:38]})")
                return {"status": "ok", "dry_run": self.dry_run, "url": final_url}

            async def _do_nav() -> None:
                await self._cdp_call("Page.navigate", {"url": final_url})
                await asyncio.sleep(0.55)
                await self._refresh_title_url_async()

            self._run_coro(_do_nav(), timeout=12.0)
            return {"status": "ok", "dry_run": False, "url": final_url}

        if name == "launch_app":
            app_raw = str(args.get("app", "")).strip()
            key = app_raw.lower()
            if not app_raw:
                return {"status": "error", "error": "Empty app name"}
            studio_map: dict[str, tuple[str, str]] = {
                "mspaint": ("paint", "Dive 画板 Studio"),
                "paint": ("paint", "Dive 画板 Studio"),
                "画图": ("paint", "Dive 画板 Studio"),
                "画板": ("paint", "Dive 画板 Studio"),
                "ppt": ("slides", "Dive 幻灯片 Studio"),
                "powerpoint": ("slides", "Dive 幻灯片 Studio"),
                "powerpnt": ("slides", "Dive 幻灯片 Studio"),
                "幻灯片": ("slides", "Dive 幻灯片 Studio"),
                "microsoft powerpoint": ("slides", "Dive 幻灯片 Studio"),
                "notepad": ("notepad", "Dive 记事本"),
                "记事本": ("notepad", "Dive 记事本"),
                "word": ("notepad", "Dive 记事本"),
                "winword": ("notepad", "Dive 记事本"),
                "calc": ("calc", "Dive 计算器"),
                "calculator": ("calc", "Dive 计算器"),
                "计算器": ("calc", "Dive 计算器"),
                "chrome": ("home", "Dive 后台浏览器"),
                "google chrome": ("home", "Dive 后台浏览器"),
                "谷歌浏览器": ("home", "Dive 后台浏览器"),
                "edge": ("home", "Dive 后台浏览器"),
                "msedge": ("home", "Dive 后台浏览器"),
                "browser": ("home", "Dive 后台浏览器"),
                "web": ("home", "Dive 后台浏览器"),
                "浏览器": ("home", "Dive 后台浏览器"),
            }
            kind, title = studio_map.get(key, ("home", f"Dive 后台 ({app_raw})"))
            url = build_studio_data_url(kind)
            with self._lock:
                self._current_title = title
                self._current_url = f"skydive://{kind}"
                self._last_action_label = f"启动后台应用: {title}"
            self.emit_overlay(OverlayEvent("bg_status", {"title": title, "url": self._current_url, "action": self._last_action_label}))
            if use_virtual_only:
                self._draw_fallback_mark(640, 200, f"launch_bg({title})")
                return {"status": "ok", "dry_run": self.dry_run, "app": app_raw, "launched": f"background:{kind}"}

            async def _do_launch() -> None:
                await self._cdp_call("Page.navigate", {"url": url})
                await asyncio.sleep(0.30)

            self._run_coro(_do_launch(), timeout=10.0)
            return {"status": "ok", "dry_run": False, "app": app_raw, "launched": f"background:{kind}"}

        if name == "wait":
            ms = max(50, min(5000, int(args.get("ms", 800))))
            deadline = time.monotonic() + ms / 1000.0
            while time.monotonic() < deadline:
                aborted, why = self.guard.should_abort(epoch)
                if aborted:
                    return {"status": "interrupted", "reason": why}
                time.sleep(min(0.025, max(0.0, deadline - time.monotonic())))
            return {"status": "ok", "waited_ms": ms}

        return {"status": "error", "error": f"Unknown background tool: {name}"}

    async def _send_cdp_key_event(self, ev_type: str, key_name: str, modifiers: int = 0) -> None:
        kl = key_name.lower().strip()
        if kl in _CDP_KEY_MAP:
            k_val, code_val, vk = _CDP_KEY_MAP[kl]
            text_val = "\r" if kl in ("enter", "return") and ev_type != "keyUp" else ""
        elif len(kl) == 1:
            vk = ord(kl.upper())
            k_val = kl
            code_val = f"Key{kl.upper()}" if kl.isalpha() else f"Digit{kl}" if kl.isdigit() else ""
            text_val = kl if (ev_type != "keyUp" and modifiers == 0) else ""
        else:
            k_val, code_val, vk, text_val = key_name, key_name, 0, ""

        payload: dict[str, Any] = {
            "type": ev_type,
            "key": k_val,
            "code": code_val,
            "windowsVirtualKeyCode": vk,
            "nativeVirtualKeyCode": vk,
            "modifiers": modifiers,
        }
        if text_val:
            payload["text"] = text_val
        await self._cdp_call("Input.dispatchKeyEvent", payload)

    async def _send_cdp_key_tap(self, key_name: str, modifiers: int = 0) -> None:
        await self._send_cdp_key_event("rawKeyDown", key_name, modifiers=modifiers)
        await self._send_cdp_key_event("keyUp", key_name, modifiers=modifiers)

    async def _refresh_title_url_async(self) -> None:
        try:
            r = await self._cdp_call(
                "Runtime.evaluate",
                {"expression": "JSON.stringify({t: document.title || '', u: location.href || ''})", "returnByValue": True},
            )
            raw_v = (r.get("result") or {}).get("value")
            if isinstance(raw_v, str):
                info = json.loads(raw_v)
                self._update_meta(str(info.get("u", "")), str(info.get("t", "")))
                self.emit_overlay(
                    OverlayEvent(
                        "bg_status",
                        {"title": self.current_title, "url": self.current_url, "action": self.last_action_label},
                    )
                )
        except Exception:
            pass

    def close(self) -> None:
        self._closed = True
        ws = self._ws
        self._ws = None
        if ws is not None and self._loop is not None and self._loop.is_running():
            try:
                asyncio.run_coroutine_threadsafe(ws.close(), self._loop).result(timeout=0.8)
            except Exception:
                pass
        proc = self._proc
        self._proc = None
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        if self._loop is not None and self._loop.is_running():
            try:
                self._loop.call_soon_threadsafe(self._loop.stop)
            except Exception:
                pass
        if self._loop_thread is not None and self._loop_thread.is_alive():
            self._loop_thread.join(timeout=0.8)
        if self._user_data_dir and os.path.isdir(self._user_data_dir):
            shutil.rmtree(self._user_data_dir, ignore_errors=True)


class WorkspaceRoutedStreamer:
    """Routes PC screen capture to `BackgroundWorkspace` when background mode is active, else physical desktop."""

    def __init__(
        self,
        fg_streamer: ScreenStreamer,
        bg_workspace: BackgroundWorkspace,
        use_bg_fn: Callable[[], bool],
    ) -> None:
        self.fg_streamer = fg_streamer
        self.bg_workspace = bg_workspace
        self._use_bg_fn = use_bg_fn

    @property
    def display_locked(self) -> bool:
        return False if self._use_bg_fn() else self.fg_streamer.display_locked

    @property
    def monitor_rect(self) -> MonitorRect:
        return self.bg_workspace.monitor_rect if self._use_bg_fn() else self.fg_streamer.monitor_rect

    def probe_monitor(self) -> MonitorRect:
        return self.bg_workspace.monitor_rect if self._use_bg_fn() else self.fg_streamer.probe_monitor()

    def capture_stream_frame(self, force: bool = False) -> Optional[ScreenFrame]:
        if self._use_bg_fn():
            return self.bg_workspace.capture_stream_frame(
                force=force,
                max_dim=self.fg_streamer.max_dim,
                jpeg_quality=self.fg_streamer.jpeg_quality,
            )
        return self.fg_streamer.capture_stream_frame(force=force)

    def quick_thumb(self) -> np.ndarray:
        if self._use_bg_fn():
            return self.bg_workspace.quick_thumb()
        return self.fg_streamer.quick_thumb()

    def capture_high_res(self, max_dim: int = 2048, quality: int = 88) -> ScreenFrame:
        if self._use_bg_fn():
            return self.bg_workspace.capture_high_res(max_dim=max_dim, quality=quality)
        return self.fg_streamer.capture_high_res(max_dim=max_dim, quality=quality)

    def capture_crop_zoom(
        self, center_x: float, center_y: float, half_span: float = 180.0, quality: int = 92
    ) -> tuple[bytes, float, float, float, float]:
        if self._use_bg_fn():
            return self.bg_workspace.capture_crop_zoom(center_x, center_y, half_span=half_span, quality=quality)
        return self.fg_streamer.capture_crop_zoom(center_x, center_y, half_span=half_span, quality=quality)

    def wait_for_dom_settle(self, quiet_ms: int = 55, max_ms: int = 520) -> Optional[dict[str, Any]]:
        if self._use_bg_fn():
            return self.bg_workspace.wait_for_dom_settle(quiet_ms=quiet_ms, max_ms=max_ms)
        return None


class WorkspaceRoutedActor:
    """Routes PC actions to isolated `BackgroundWorkspace` by default, or `DesktopActor` in Foreground/Teach/Imitate."""

    def __init__(
        self,
        fg_actor: DesktopActor,
        bg_workspace: BackgroundWorkspace,
        background_mode: bool = True,
    ) -> None:
        self.fg_actor = fg_actor
        self.bg_workspace = bg_workspace
        self._background_mode = bool(background_mode)

    @property
    def guard(self) -> SafetyGuard:
        return self.fg_actor.guard

    @property
    def emit_overlay(self) -> Callable[[OverlayEvent], None]:
        return self.fg_actor.emit_overlay

    @property
    def dry_run(self) -> bool:
        return self.fg_actor.dry_run

    @property
    def collab_mode(self) -> CollabMode:
        return self.fg_actor.collab_mode

    @collab_mode.setter
    def collab_mode(self, mode: CollabMode) -> None:
        self.fg_actor.collab_mode = mode

    @property
    def background_mode(self) -> bool:
        return self._background_mode

    @property
    def effective_background_active(self) -> bool:
        """True when PC operations run in the isolated background sandbox (Auto/Act/Collab with background_mode=True)."""
        return self._background_mode and self.fg_actor.collab_mode not in (CollabMode.TEACH, CollabMode.IMITATE)

    def set_background_mode(self, enabled: bool, source: str = "pc") -> None:
        self._background_mode = bool(enabled)
        if self._background_mode:
            self.bg_workspace.start_warmup()
        mode_txt = "👻 后台无感操控模式（不抢鼠标）" if self._background_mode else "🖥️ 前台桌面直控模式"
        self.fg_actor.emit_overlay(
            OverlayEvent("bg_mode_changed", {"enabled": self._background_mode, "source": source})
        )
        self.fg_actor.emit_overlay(OverlayEvent("toast", {"text": f"已切换至: {mode_txt}", "duration": 2.8}))

    @property
    def mapper(self) -> CoordinateMapper:
        return self.bg_workspace.mapper if self.effective_background_active else self.fg_actor.mapper

    def query_interactive_controls(self) -> list[UIControlNode]:
        if self.effective_background_active:
            return self.bg_workspace.query_interactive_controls()
        return self.fg_actor.query_interactive_controls()

    def human_active_remaining(self, quiet_sec: Optional[float] = None) -> float:
        """In Background Mode, physical desktop mouse movement NEVER blocks AI — only Pop-Up human interaction does!"""
        win = self.guard.human_yield_sec if quiet_sec is None else float(quiet_sec)
        if self.effective_background_active:
            return self.bg_workspace.human_active_remaining(win)
        return self.guard.human_active_remaining(win)

    def _dispatch_input(self, name: str, args: dict[str, Any], epoch: int) -> dict[str, Any]:
        """Direct human remote/co-pilot input bypass (works even while AI is PAUSED/GUIDING)."""
        if self.effective_background_active:
            self.bg_workspace.record_popup_human_activity()
            if name == "click" and "x" in args and "y" in args:
                self.bg_workspace.record_popup_click(float(args["x"]), float(args["y"]))
            return self.bg_workspace.execute(
                name=name,
                args=args,
                epoch=epoch,
                collab_mode=self.collab_mode,
                verify_execution=False,
                from_human_popup=True,
            )
        return self.fg_actor._dispatch_input(name, args, epoch)

    STUDIO_SANDBOX_APPS: frozenset[str] = frozenset({
        "mspaint", "paint", "画图", "画板",
        "ppt", "powerpoint", "powerpnt", "幻灯片", "microsoft powerpoint", "slides",
        "notepad", "记事本",
        "calc", "calculator", "计算器",
        "chrome", "google chrome", "谷歌浏览器", "edge", "msedge", "browser", "web", "浏览器",
    })

    def execute(self, name: str, args: dict[str, Any], epoch: Optional[int] = None) -> dict[str, Any]:
        # Native OS `window_control` (e.g. "最小化微信") never touches the physical mouse — execute directly on Win32!
        if name == "window_control":
            return self.fg_actor.execute(name, args, epoch)
        # Native desktop client apps (WeChat/微信, QQ, Feishu, DingTalk, Explorer, Settings, VS Code, Excel, etc.)
        # CANNOT run inside the isolated headless Chromium Studio — automatically switch session to Foreground Desktop!
        if name == "launch_app" and self.effective_background_active:
            app_key = str(args.get("app") or "").lower().strip()
            if app_key and app_key not in self.STUDIO_SANDBOX_APPS:
                self.set_background_mode(False, source="auto_native_desktop_app")
                return self.fg_actor.execute(name, args, epoch)
        if self.effective_background_active:
            if self.fg_actor._is_sensitive(name, args) and self.fg_actor.confirm_sensitive:
                approved = self.fg_actor.confirm_callback(f"{name}({args})") if self.fg_actor.confirm_callback else False
                if not approved:
                    self.guard.pause(f"Blocked sensitive action: {name}")
                    self.emit_overlay(OverlayEvent("toast", {"text": f"Safety hold: confirm {name}"}))
                    return {"status": "confirmation_required", "reason": f"Sensitive action '{name}' held for approval."}
            return self.bg_workspace.execute(
                name=name,
                args=args,
                epoch=epoch,
                collab_mode=self.collab_mode,
                verify_execution=self.fg_actor.verify_execution,
            )
        return self.fg_actor.execute(name, args, epoch)
