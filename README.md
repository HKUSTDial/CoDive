<div align="center">

# ✦ CoDive

### **A Full-Duplex, Self-Evolving Computer & Mobile Agent That Works With You.**

*Talk to your computer. Watch it work in a zero-conflict background sandbox.*  
*Teach, barge in, or touch your mouse anytime — and watch it get **7× faster** as it learns.*

<p>
  <strong>English</strong> &nbsp;·&nbsp; <a href="README_CN.md"><strong>简体中文</strong></a> &nbsp;·&nbsp; <a href="https://github.com/HKUSTDial/CoDive/releases/latest"><strong>📥 Download Windows EXE (One-Click Release)</strong></a> &nbsp;·&nbsp; <a href="assets/codive-promo.mp4"><strong>🎬 Product Launch Film (1080p)</strong></a> &nbsp;·&nbsp; <a href="docs/EdgeJev_Offline_CUA_Academic_Reference.md"><strong>📄 EdgeJev Offline CUA Spec</strong></a> &nbsp;·&nbsp; <a href="docs/proposals/streaming-imitation.md"><strong>📐 Streaming Imitation RFC</strong></a>
</p>

<p>
  <a href="https://github.com/HKUSTDial"><img src="https://img.shields.io/badge/HKUST(GZ)-DIAL%20Lab-003366?style=flat-square" alt="HKUST(GZ) DIAL Lab" /></a>
  <a href="https://github.com/HKUSTDial/CoDive/releases/latest"><img src="https://img.shields.io/badge/version-0.6.0-0A84FF?style=flat-square" alt="Version 0.6.0" /></a>
  <a href="https://github.com/HKUSTDial/CoDive/releases/latest"><img src="https://img.shields.io/badge/Windows%20EXE-Zero--Setup%20Download-0078D4?style=flat-square&logo=windows" alt="Download CoDive.exe" /></a>
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.10+" /></a>
  <a href="https://github.com/HKUSTDial/CoDive/tree/main/tests"><img src="https://img.shields.io/badge/tests-105%20%2F%20105%20passed-30D158?style=flat-square" alt="105/105 Tests Passed" /></a>
  <img src="https://img.shields.io/badge/mouse%20conflict-0%20px%20(Background%20Sandbox)-5E5CE6?style=flat-square" alt="0px Mouse Conflict" />
  <img src="https://img.shields.io/badge/4--Layer%20RSI-7%20%E2%86%92%201%20skill%20call-BF5AF2?style=flat-square" alt="4-Layer RSI" />
  <a href="https://opensource.org/licenses/MIT"><img src="https://img.shields.io/badge/license-MIT-F5F5F7?style=flat-square" alt="MIT License" /></a>
</p>

<br/>

<img src="assets/codive-preview.gif" width="100%" alt="CoDive Product Launch Preview" />

<p>
  <sub>🔊 <a href="assets/codive-promo.mp4"><strong>Watch the full 1080p Product Keynote Film with real two-voice full-duplex barge-in audio →</strong></a></sub>
</p>

</div>

---

## ⚡ Why CoDive?

Most GUI agents still trap you in a **1990s batch loop**: *type a prompt → wait 15 seconds → lose control of your physical mouse and active window → watch it repeat the exact same slow clicks tomorrow*.

**CoDive** rethinks Computer-Use around **Full-Duplex Human-Agent Collaboration** and **Recursive Self-Improvement (RSI)** inside a featherweight, Apple-minimalist translucent interface:

| Dimension | Traditional GUI Agents | ✦ **CoDive** |
| :--- | :--- | :--- |
| **Cursor & Focus** | Hijacks your physical OS mouse & steals active focus | **`0 px` Mouse Conflict** — isolated `1280×800` Background Sandbox + Virtual AI Cursor (`F10` live Stage PiP) |
| **Human Co-Control** | Touching your mouse breaks the agent or requires manual confirm dialogs | **`2.0 s` Auto-Yield Lease** + **`15 ms` Phantom Snap-Back** — grab the mouse anytime; CoDive auto-resumes when you let go |
| **Voice & Interruption** | Turn-based; ignores mid-run corrections until old actions finish | **`< 5 ms` Audio Flush & `< 25 ms` Mid-Step Abort** — streaming `0.48 s` clause ASR + `abort / append / redirect` scheduler |
| **Cross-Model Grounding** | Locked to one model's coordinate grid ("Harness Tax") | **Mixture-of-Grounding (`MoG`) + Universal Harness** — `~2 ms` 0-token CDP/Win32 Structural Snap + Uncertainty-Gated 1:1 Square `UI-Zoomer` |
| **Privacy & Focus Scope** | Sends full multi-window screenshot (leaks private chats & blurs tiny text) | **Spotlight Region Lens (`F8` / `⌖ 框选`)** — draw a box anywhere: 100% physical privacy crop + 2.5× small-text clarity + in-box action clamp |
| **Rollback & Risk Safety** | No undo on mistakes; blind goal-directedness clicks destructive buttons | **Action Time-Machine (`↶` / `/undo` / Voice Undo) + Local Semantic Risk Guard** — instant DOM/window rewind & model-independent Pay/Delete hold |
| **Cross-App Text Reading** | Slow multi-scroll screenshot OCR with typos | **Ambient Selection & Clipboard Bridge (`grab_context`)** — `< 1 ms` lossless read of highlighted text, clipboard, or full webpage tables |
| **Action Primitives** | Blindly clicks 12px window buttons for everything | **OS-Native + Visual Hybrid** — `~2 ms` mouse-free `window_control`, instant Unicode `paste_text`, `long_press`, `draw_path` |
| **Learning Over Time** | Stateless — makes the same mistakes & slow 8-step clicks forever | **4-Layer RSI Engine** — self-calibrates model offset, tracks shifted UI via 2D `dHash`, and compiles trajectories into **1-call `run_skill` macros** |
| **Frame & Step Codec** | Re-sends full-screen I-frame JPEGs & waits 1 LLM turn per atomic click | **Video-Codec I/P-Frame Delta (`0x14`) + Predictive Residual Execution** — **~80%+ stream bandwidth saved**, foveated VLM delta zoom, and `< 4 ms` residual-gated multi-action chains |
| **Air-Gapped Weak CPU** | Requires cloud API or `16 GB` GPU VRAM; `<3B` VLMs stall for `10s+` & corrupt JSON | **`EdgeJev-CUA` (`--provider edge_jev`)** — INT8 ONNX System-1 decision head (`16.7 KB`) + `MoG` control tree: **`~3–10 ms` pure-CPU steps**, `0` generated tokens, `0%` JSON errors, `100%` offline |
| **Device Boundary** | Desktop screen only | **`0.28 ms` `SDP/1.0` Binary Continuity** — simultaneous Desktop PC ↔ Wireless Android Phone control + Shared Clipboard Vault |

---

## 🎯 Five Collaboration Modes, One Single-Dialog Capsule

CoDive stays out of your way as a **single borderless 430px Apple Spotlight capsule** (expanding fluidly on focus or `⋯`), unifying five natural ways humans and agents work together:

1. **👻 Act for Me *(Zero-Conflict Background Default)***  
   Keep coding, chatting, or gaming in the foreground while CoDive browses the web, scrubs videos, fills forms, or drafts slides in its isolated background workspace. Press **`F10`** anytime to pop up the non-focus-stealing **Stage Manager PiP** viewer (or click **`前台 ↗`** to pop out to your desktop browser).
2. **🎓 Teach Me *(Zero-Takeover Live Visual Coach)***  
   New to Excel PivotTables or unfamiliar software? CoDive never touches your cursor—it draws click-through `highlight_box` frames, bouncing `point_at` arrows, and frosted coach cards on your screen, **watches you perform each step**, gently corrects misclicks, and advances automatically.
3. **🤝 Work With Me *(Zero-Confirm Co-Pilot)***  
   No tedious *"Click Continue"* popups. Whether co-clicking inside the `F10` PiP window or running directly on your foreground desktop (`--foreground`), moving your mouse instantly returns control for **`2.0 s`**, registers your partner clicks, and adapts to whatever item you picked.
4. **👣 Imitate Me *(Show, Don't Tell)***  
   Don't know how to phrase a repetitive task? Click **`示范`**, perform 2–3 example clicks (`[1]→[2]→[3]`), and click **`● AI接力`**—or let `ProactivePatternDetector` spot your loop automatically and finish the remaining items.
5. **🎙️ Listen to Me & Mobile Continuity *(`SDP/1.0`)***  
   Speak naturally while CoDive acts. Say *"Hold on—switch that to a Bar Chart"* to cancel in-flight drags mid-pixel, or say *"Also copy the flight code from my Android phone"* to bridge wireless Android & PC in real time.

---

## 🧠 4-Layer Recursive Self-Improvement (RSI)

Unlike naive RAG memory that bloats prompts and decays when UIs change, CoDive's **`RSIEngine`** (`nano_skydive/rsi.py`) recursively distills slow **System-2 visual trial-and-error** into deterministic **System-1 muscle memory**:

```mermaid
flowchart LR
    Signal["Live Supervision Signals\n• Red-✕ Miss → Retry Hit\n• Voice Barge-In Redirect\n• 2s Human Partner Clicks\n• Post-Action Pixel/DOM Diff"] --> L1 & L2 & L3
    L1["L1 · Spatial & 2D-dHash Atlas\nOnline (Δx, Δy) model bias +\n<2ms 64-bit 2D gradient relocation"] --> Exec["System-1 Execution\nFaster · Dead-Center · Self-Healing"]
    L2["L2 · Trajectory → Skill Compiler\nPrunes dead clicks · Upgrades to\nwindow_control/paste · {slot} params"] --> Exec
    L3["L3 · Gated Policy Gene Pool\nTop-3 domain-scoped rules +\nUCB win-rate auto-retirement"] --> Exec
    Exec <--> L4["L4 · Background Self-Play Gym\ncodive --evolve 3 (0px OS mouse)"]
```

### Measured 3-Epoch RSI Learning Curve

Verified both in the built-in headless Chromium **RSI Self-Play Gym** (`codive --evolve 3`) and end-to-end with live **`deepseek-flash`** (`python scripts/benchmark_rsi_curve.py --live-vlm`):

| Epoch | Scenario & Disturbance | VLM / Tool Turns | Missed Clicks | Verified DOM Pass | What CoDive Evolved |
| :--- | :--- | :---: | :---: | :---: | :--- |
| **Epoch 1** *(Cold Start)* | Blocking login modal + uncalibrated offset | `7` steps (`4` VLM actions) | `2` → self-corrected | **100% ✓** | Distilled modal `Esc` **PolicyGene**, `4` **2D-dHash Affordances**, and parameterized **`skill_*({query})`** |
| **Epoch 2** *(New Topic)* | Brand-new query parameter on fresh session | **`1` `run_skill` call** *(or `4` calibrated)* | **`0`** | **100% ✓** | Substituted `{query}` slot dynamically; skipped redundant visual retries |
| **Epoch 3** *(UI Shifted `+32px`)* | Entire toolbar/form shifted `+32px` right + new query | **`1` `run_skill` call** | **`0`** | **100% ✓** | 64-bit **2D `dHash`** automatically relocated shifted buttons in `< 2 ms` |

> **Self-Healing Guarantee:** If an app redesigns its UI and a compiled skill step fails its `verified_change` postcondition, `execute_skill` immediately halts at that step, hands control back to the live VLM to finish visually, and hot-patches the skill.

---

## 🔌 Plug-and-Play Multi-Model Matrix (Zero Harness Tax)

Different VLMs are trained on incompatible coordinate spaces—a major reason lightweight models miss small buttons. CoDive's **`CoordinateHarness`** (`--coord-space auto`) auto-detects and aligns every major model family:

| Model Family | Provider Flag | Native Coordinate Grid | Auto Rescale & Alignment |
| :--- | :--- | :--- | :--- |
| **DeepSeek V4.1 Flash / VL** | `--provider openai_compat` | `image_px` (pixel space) | Auto-scaled `1080p` + exact `(W, H)` header + `crop_zoom` |
| **Qwen2.5-VL / Qwen3.8-Omni / UI-TARS** | `--provider openai_compat` | `norm_1000` (`0..1000`) | Direct `[0, 1000]` normalized grid |
| **OpenAI `gpt-realtime` / `6.1-terra` / `gpt-4.1`** | `--provider openai` / `openai_compat` | `image_px` (`1080p`) | Native WebSocket speech-to-speech or SSE `ACT:` stream |
| **Anthropic Claude Computer-Use** | `--provider openai_compat` | `claude_px` (`1280×800` / `720p`) | Auto-rescaled WXGA/720p viewport mapping |
| **Google Gemini 2.5 Live** | `--provider gemini` | `norm_1000` / `gemini_yx` | Native bidirectional audio + live screen stream |
| **Kimi-VL / Moonshot / Local Ollama & vLLM** | `--provider openai_compat` | `norm_1` (`0.0..1.0`) or `norm_1000` | Automatic float/grid normalization |
| **EdgeJev Offline System-1 (`Laya` / INT8 ONNX)** | `--provider edge_jev` | `norm_1000` (`0 px` DOM/Win32 snap) | `100%` air-gapped CPU (`~3–10 ms`/decision, `0` tokens, optional `--jev-l2-url` VLM fallback) |

---

## 🚀 Quick Start (60 Seconds)

### 1. Install

```bash
git clone https://github.com/HKUSTDial/CoDive.git
cd CoDive
python -m venv .venv

# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

pip install -e ".[dev]"
```

### 2. Instant Zero-API-Key Experience (100% Safe)

```bash
# 1) Visual Apple-minimalist HUD tour (Dynamic Island, Teach Coach frames, ripples):
codive --demo-once

# 2) Run 3-Epoch Zero-Interference RSI Self-Play Evolution in Background Sandbox (0px mouse movement):
codive --evolve 3
```

### 3. Launch CoDive with Your Model

Copy `.env.example` to `.env`, add your API key, and launch:

```bash
# Windows console-free desktop launch (double-click `start.bat`, or `start-voice.bat` for hands-free mic):
.\start.bat

# Or launch from CLI with any OpenAI-compatible Vision LLM (e.g. DeepSeek, Qwen-Omni, GPT, Claude, Ollama):
codive --provider openai_compat \
  --base-url https://api.deepseek.com/v1 \
  --model deepseek-flash \
  --grounder crop_zoom \
  --mic

# Switch to direct Foreground Desktop Control anytime via the `⋯ -> 后台/前台` pill, or start in foreground:
codive --provider openai_compat --foreground

# Native bidirectional voice + vision via Gemini Live or OpenAI Realtime:
codive --provider gemini
codive --provider openai

# 100% Air-Gapped Low-Power CPU Mode (Zero API Key, Zero Cloud Calls, ~3-10ms INT8 System-1 Decisions):
codive --provider edge_jev
```

### 4. Optional: Wireless Android ↔ PC Continuity (`SDP/1.0`)

Multi-device continuity is modular and **off by default** so desktop startup stays ultra-light. Enable whenever you want unified PC + Android control:

```bash
codive --mesh
# Optional one-line Android 11+ Wireless Debugging pair & connect:
codive --mesh --adb-pair 192.168.0.103:37421 123456 --adb-connect 192.168.0.103:46227
```

- **Zero-Install Mobile Web Cockpit**: Scan the QR code in the `多端` Continuity window (`http://<PC-LAN-IP>:8765`) from your phone browser for `60 FPS` binary screen streaming, mobile voice barge-in, and touch control.
- *Xiaomi / Redmi HyperOS tip*: Also toggle on **Developer Options → `USB 调试（安全设置）`** to allow desktop touch injection (`INJECT_EVENTS`).

---

## 📊 Architecture & Verified Performance

```mermaid
flowchart LR
    Mic["Voice / Single-Dialog Capsule"] <--> Brain["brain.py (Full-Duplex Async)\n5 FPS Rolling Buffer · Utterance Scheduler"]
    BG["background.py (Default)\n1280x800 Headless CDP + Studio\nVirtual AI Cursor (0px OS Conflict)"] <--> Router["WorkspaceRouted\nStreamer & Actor"]
    FG["screen.py + actor.py\nWin32 window_control · 15ms Phantom\n2.0s Human-Mouse Auto-Yield"] <--> Router
    Phone["mobile_adb.py + mesh.py\nSDP/1.0 Zero-Base64 Binary\nWireless Android + Shared Vault"] <--> Brain
    Router <--> Grounder["grounder.py + coords.py\nAsync Off-Loop Capture + Pool Reuse"]
    Grounder <--> Brain
    RSI["rsi.py (4-Layer RSI)\nL1 2D-dHash · L2 Skill Compiler\nL3 Policy Genes · L4 Self-Play"] <--> Brain
    Router --> UI["overlay.py (Apple Minimalist)\nDynamic Island · F10 Stage PiP · Continuity"]
```

| Subsystem Benchmark | Measured Result | Engineering Mechanism |
| :--- | :--- | :--- |
| **Foreground Cursor Interference (BG Default)** | **`0 px` / `0` Focus Steals** | Isolated `1280×800` headless Chromium CDP + dedicated Virtual AI Cursor |
| **Voice Barge-In & Mid-Action Kill Switch** | **`< 5 ms` audio / `< 25 ms` action** | Ring-buffer purge + off-loop interruptible grounding + per-slice epoch check (`Esc×2`) |
| **4K Grounding Event-Loop Block** | **`14.1 ms`** *(down from `78.3 ms`)* | Off-loop `asyncio.to_thread` capture + persistent `httpx.AsyncClient` connection pool |
| **OS-Native Window Management (`window_control`)** | **`~2 ms`** (`0 px` mouse) | Direct Win32 `EnumWindows` / process matching (minimize/focus/snap without clicking titlebars) |
| **`SDP/1.0` PC ↔ Android LAN Round-Trip** | **`0.22 – 0.35 ms`** | Raw binary WebSocket frames (`0x11` JPEG, `0x13` touch) with zero Base64 overhead |
| **RSI 3-Epoch Workflow Compression** | **`7 → 1` calls (`0` misses)** | Causal trajectory pruning + `{slot}` extraction + `< 2 ms` 64-bit 2D `dHash` relocation |
| **I/P-Frame Dirty-Macroblock Delta (`0x14`)** | **`75% – 90%` Bandwidth Saved** | `8×5` vectorized NumPy block diff + coalesced JPEG patches + foveated VLM `[Δ P-FRAME]` zoom |
| **Predictive Residual Multi-Action Gate** | **`< 4 ms` Residual Brake** | Executes 2–3 chained `ACT:` steps in 1 turn; aborts tail instantly on popup/dead-click residual |
| **Automated Test & Security Suite** | **`85 / 85 Passed`** (`0` leaked keys) | Unit, PyQt6 UI, I/P-Frame Codec, Residual Brake, MoG, Region Lens, Time-Machine, `SDP/1.0`, RSI |

<details>
<summary><strong>⌨️ Keyboard Shortcuts, Slash Commands & Benchmark Suite</strong></summary>

<br/>

| Control / Command | Action |
| :--- | :--- |
| **`F8` / `⌖ 框选` Pill** | Draw a **Spotlight Region Lens** box (masks private sidebars + zooms tiny text + clamps clicks inside box) |
| **`↶` Button / `/undo` / *"撤回"*** | **Action Time-Machine** — instantly rewind the last step (restores DOM inputs/URL, window placement, or OS undo) |
| **`F10` / `视窗` Pill** | Show or hide the non-focus-stealing **Background Stage PiP** window |
| **`⋯` → `后台 / 前台` Pill** | Live-switch between **Background Sandbox** *(default)* and **Foreground Desktop** |
| **`✦ 进化·N` Pill / `/skills`** | View learned RSI skills, policy genes, and calibrated affordances (or `/rsi on` / `/rsi off`) |
| **Move Physical Mouse** | Zero conflict in Background Mode; auto-yields cursor for **`2.0 s`** in Foreground Mode |
| **`F9` / `⏸` Button** | Independent human **`PAUSED`** lock (AI guidance tools can never override human pause) |
| **`Esc` twice (`< 450 ms`)** | Hardware **`STOPPED`** emergency stop — aborts drags/typing mid-step immediately |

```bash
# Run the full regression test suite:
pytest -v

# Run live VLM 3-Epoch RSI learning curve benchmark:
python scripts/benchmark_rsi_curve.py --live-vlm

# Run 3-scenario PC <-> Android SDP/1.0 continuity benchmark:
python -m benchmarks.multi_device_synergy_bench

# Run 8-scenario long-horizon desktop torture suite:
python -m benchmarks.omnibus_boundary_bench
```

</details>

---

## 🤝 Maintainers & Community Contributors

Developed at **Data Intelligence and Analytics Lab (DIAL) @ HKUST(GZ)** ([HKUSTDial](https://github.com/HKUSTDial)), led by [@IatomicreactorI](https://github.com/IatomicreactorI), with awesome community contributions from [@souvenir20](https://github.com/souvenir20) (persistent grounder HTTP pooling & off-loop interruptible capture) and [@ziyangliu-666](https://github.com/ziyangliu-666) ([Streaming Imitation RFC](docs/proposals/streaming-imitation.md)). PRs and new RSI skill packs are warmly welcome!

## 📄 License

Released under the [MIT License](pyproject.toml).
