# CoDive

### **A Full-Duplex Computer Agent That Works With You.**
*Talk to your computer. Watch it work. Take control anytime — with a zero-conflict background sandbox, live screen coaching, 2-second mouse auto-yield, PC ↔ Android continuity, and 4-layer Recursive Self-Improvement (RSI).*  
*(和你的电脑与手机实时对话：后台独立干活不抢鼠标，前台随时教学与无感接管，越用越聪明。)*

![CoDive Hybrid Live Demo Preview](assets/codive-preview.gif)

<p align="center">
  🎬 <a href="assets/codive-promo.mp4"><strong>Watch Full CoDive Demo Video (Concept + Live Background, Teach, Barge-In & Multi-Device Demos · Sound ON!)</strong></a>
  &nbsp;|&nbsp;
  🎨 <a href="assets/nano-skydive-concept.mp4"><strong>Watch Hand-Drawn Concept Explainer</strong></a>
</p>

---

## Why CoDive?

Most GUI agents still force a painful one-way batch loop: **type a prompt → wait 15 seconds → lose control of your physical mouse and active window**.

**CoDive** is built around **Full-Duplex Human-Agent Collaboration** and **Recursive Self-Improvement (RSI)** inside an **Apple-minimalist translucent interface** (Dynamic Island status capsule + borderless Spotlight single-dialog dock + `F10` Stage Manager PiP viewer + Continuity Phone Mirror):

| Collaboration Pillar | Trigger / Shortcut | Experience |
| :--- | :--- | :--- |
| **1. Act for me (Zero-Interference Background Default)** | Default (`后台` pill / `--background`) | Executes web browsing, video scrubbing, search, CJK typing, and built-in Paint / Slides / Notepad / Calculator studio tasks inside an isolated `1280×800` **Background Workspace** with its own **Virtual AI Cursor** — **`0 px` physical mouse movement and `0` focus steals**. Press **`F10`** (or click **`视窗`**) anytime to pop up the live interactive PiP window, or click **`前台 ↗`** to materialize into your desktop browser. |
| **2. Teach me (Live Visual Coach)** | `教学` pill / `--mode teach` | Interactive newcomer coach on your real screen: draws click-through `highlight_box` + `point_at` + frosted **Step Coach Card**, **watches you perform each step**, gently corrects misclicks, and advances automatically with zero cursor takeover. |
| **3. Work with me (Zero-Confirm Co-Pilot)** | Unified Auto+Collab / `--mode collab` | **No tedious "Click Next" confirmation loops**: whether co-clicking inside the **`F10` Background Pop-Up** or operating directly on your **Foreground Desktop (`前台` pill / `--foreground`)**, moving your mouse automatically returns control for **`2.0s`** (`--yield-sec 2.0`) with **`15ms` Phantom Cursor** snap-back, then seamlessly resumes from the updated screen state. |
| **4. Imitate me (Trajectory Takeover)** | `示范 → ● AI接力` (`/record`) | Demonstrate *"click here, then there, then there"* with **zero verbal explanation**: captures a numbered `[1]→[2]→[3]` visual trajectory map, proactively detects repetitive workflows, and automates all remaining items. |
| **5. Listen to me & Continuity (`SDP/1.0`)** | Always-on Voice + `--mesh` (`多端`) | Interrupt or change instructions mid-sentence (`< 5 ms` speaker flush + mid-step epoch abort), and unify **Desktop PC ↔ Wireless Android Phone** over zero-Base64 binary **`SDP/1.0`** (`< 0.35 ms` LAN RTT) with live Phone Mirroring and a bidirectional **Shared Context Vault**. |
| **6. Recursive Self-Improvement (`rsi.py`)** | Default ON (`✦ 进化` pill / `--evolve`) | **Gets smarter, faster, and more accurate with use**: (L1) online spatial residual calibration + 2D `dHash` visual control relocation; (L2) Trajectory-to-Skill compiler distilling multi-step visual episodes into parameterized 1-call `run_skill` macros with self-healing visual fallback; (L3) barge-in & stagnation policy genes with confidence pruning; (L4) zero-interference `BackgroundWorkspace` self-play evolution (`codive --evolve 3`). |

---

## Signature Workflows

1. **Zero-Interference Background Work + On-Demand Pop-Up (`F10`)** — Keep coding, gaming, or chatting with your real mouse in the foreground while CoDive searches videos/memes or drafts slides in its isolated background workspace; the sleek macOS-style Stage PiP window gently slides up (`SW_SHOWNOACTIVATE`) when results are ready for your review.
2. **Teach Me (Interactive Zero-Takeover Onboarding)** — Ask how to build a PivotTable or navigate unfamiliar software; CoDive highlights one control at a time on the transparent HUD and waits for your real click before coaching the next step.
3. **Interrupt Anytime & Seamless 2s Mouse Yield** — Say *"Hold on—switch that to a Bar Chart!"* or simply touch your mouse mid-task; stale actions abort within `< 25 ms`, cursor control yields for `2s` while your hand moves, and CoDive adapts to whatever item you selected.
4. **Recursive Self-Improvement (System-2 Vision → System-1 Muscle Memory)** — First time running a workflow takes 4–7 visual steps; CoDive automatically denoises dead-end clicks, upgrades window clicks to OS-native `window_control`, extracts `{query}` parameters, and compiles a reusable 1-call `run_skill` macro that even tracks `+32px` shifted UI layouts via 64-bit 2D `dHash` relocation.
5. **PC ↔ Android Multi-Device Continuity (`SDP/1.0`)** — Ask CoDive (from either your phone or PC) to check a note/code on your wireless Android phone, sync it to the Shared Clipboard Vault via `share_context`, and complete the workflow on PC—or control your Android screen directly with your mouse inside the PC Continuity window.

---

## Quick Start

### 1. Install

```bash
git clone https://github.com/IatomicreactorI/CoDive.git
cd CoDive
python -m venv .venv

# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

pip install -e ".[dev]"
```

### 2. Zero-API-Key Visual Tour & RSI Self-Play (100% Safe)

```bash
# Automated visual HUD tour (Dynamic Island, highlight boxes, pointers, ripples) and exit:
codive --demo-once

# Interactive dry-run HUD playground:
codive --demo

# Run 3-Epoch Zero-Interference RSI Self-Play Evolution inside Background Sandbox (0px mouse movement):
codive --evolve 3
```

### 3. Launch with Your Multimodal Brain

Copy `.env.example` to `.env`, configure your API key, and launch:

```bash
# Windows console-free desktop launch (Pure Single-Dialog Apple Spotlight Capsule + Zero-Conflict Background Workspace):
# Double-click `start.bat` (or `start-voice.bat` for auto-mic).
# Multi-Device PC <-> Android Continuity is modular and OFF by default; double-click `start-mesh.bat` (or pass `--mesh`) when needed!

# Option A: OpenAI-Compatible Vision LLM (Qwen2.5/3.8-Omni, GPT-6.1-Terra, Claude, DeepSeek, Kimi, OpenRouter, vLLM, Ollama)
# Coordinate space (`norm_1000`, `image_px` 1080p, `claude_px` 720p, `norm_1`, `gemini_yx`) is auto-adapted per model (`--coord-space auto`):
codive --provider openai_compat \
  --base-url https://api.deepseek.com/v1 \
  --model deepseek-flash \
  --grounder crop_zoom \
  --mic

# Prefer direct foreground desktop control from startup? Pass `--foreground` (or click the `后台 / 前台` pill in `⋯`):
codive --provider openai_compat --foreground

# Option B: Google Gemini Live API (Native bidirectional audio + live vision)
codive --provider gemini --mesh
codive --provider gemini --text-only

# Option C: OpenAI Realtime API (GA `gpt-realtime` speech-to-speech WebSocket)
codive --provider openai --mesh
```

### 4. Wireless Android ↔ PC Continuity (`SDP/1.0` Mesh)

```bash
# Launch with SDP/1.0 Continuity Hub enabled (default port 8765):
codive --mesh

# Optional one-step Android 11+ Wireless Debugging pair & connect from CLI:
codive --mesh --adb-pair 192.168.0.103:37421 123456
codive --mesh --adb-connect 192.168.0.103:46227
```

- **Zero-Install Mobile Web Cockpit**: Scan the **扫码遥控电脑** QR code in the `多端` Continuity sheet (`http://<PC-LAN-IP>:8765`) from your phone camera/browser to stream live screens, speak commands, touch-control PC/Phone, and share clipboard items.
- **Wireless Android Screen Control**: Enable **Developer Options → Wireless Debugging** on Android (same Wi-Fi) and scan the **无线调试配对** QR code or enter the 6-digit pairing code. *(Note for **Xiaomi / Redmi HyperOS**: also toggle on **Developer Options → `USB 调试（安全设置）`** so Android allows desktop touch injection `INJECT_EVENTS`; click **`开发者选项 ↗`** in the Continuity panel to jump straight to that setting on your phone.)*

### 5. Standardized Benchmarks

```bash
# 1) 4-Layer RSI Self-Play Evolution & Live VLM 3-Epoch Learning Curve (4 steps -> 1 compiled skill call):
codive --evolve 3
python scripts/benchmark_rsi_curve.py --live-vlm

# 2) 3-Scenario PC <-> Android SDP/1.0 Multi-Device Synergy Benchmark (100% pass, ~0.28ms LAN RTT):
python -m benchmarks.multi_device_synergy_bench

# 3) Standardized Long-Horizon Real-Desktop Benchmark (Bilibili Video + Comments + PowerPoint Deck):
codive-bench --dry-check
codive-bench

# 4) 8-Scenario Boundary & Ultra-Long-Horizon Torture Suite (Paint, Game, File Ops, Teach, Imitate, Barge-In):
python -m benchmarks.omnibus_boundary_bench
```

---

## Architecture & Measured Performance

```mermaid
flowchart LR
    Mic["Voice / Spotlight Dock"] <--> Brain["brain.py (Decoupled Async)\nGemini Live · OpenAI GA · SSE ACT:"]
    BG["background.py (Default)\n1280x800 Headless CDP + Studio\nVirtual AI Cursor (0px OS Conflict)"] <--> Router["WorkspaceRouted\nStreamer & Actor"]
    FG["screen.py + actor.py\nPer-Monitor DPI v2 · 15ms Phantom\n2.0s Human-Mouse Auto-Yield"] <--> Router
    Phone["mobile_adb.py + mesh.py\nSDP/1.0 Zero-Base64 Binary\nWireless Android + Shared Vault"] <--> Brain
    Router <--> Grounder["grounder.py + coords.py\nMulti-Model Harness + crop_zoom"]
    Grounder <--> Brain
    RSI["rsi.py (4-Layer RSI)\nL1 Spatial/2D-dHash · L2 Skill Compiler\nL3 Policy Gene Pool · L4 BG Self-Play"] <--> Brain
    Router --> UI["overlay.py (Apple Minimalist)\nDynamic Island · F10 Stage PiP · Continuity"]
```

### Verified Subsystem Metrics

| Metric | Measured Value | Mechanism |
| :--- | :--- | :--- |
| **Foreground Mouse Interference (Default BG Mode)** | **`0 px` / `0` Focus Steals** | Isolated `1280×800` headless Chromium CDP sandbox + dedicated Virtual AI Cursor |
| **RSI 3-Epoch Action Compression** | **`7 → 1` calls (`0` misses)** | Trajectory denoising + `{query}` parameterization + 64-bit 2D `dHash` relocation (`< 2 ms`) |
| **Background Workspace Frame Capture** | **`~33 ms`** (`1280×800` JPEG) | Persistent CDP WebSocket + `65ms` multi-consumer frame cache |
| **`SDP/1.0` Multi-Device LAN Round-Trip** | **`0.22 – 0.35 ms`** | Raw binary WebSocket frames (`0x11` JPEG, `0x13` fast touch) with zero Base64 bloat |
| **Audio Barge-In & Mid-Action Emergency Stop** | **`< 5 ms` audio / `< 25 ms` action** | Ring-buffer purge + per-interpolation-slice epoch check (`Esc×2` / voice override) |
| **Foreground Human Mouse Courtesy Lease** | **`2.0 s` auto-yield + `15 ms` snap-back** | `SafetyGuard.human_active_remaining()` + `phantom_cursor` instant restoration |
| **Multi-Model Coordinate Harness** | **`0` Harness Tax** | Auto-adapts `norm_1000` (Qwen/UI-TARS), `image_px` 1080p (GPT/Terra/DeepSeek), `claude_px` 720p, `norm_1` (Kimi), `gemini_yx` |
| **OS-Native Window Control (`window_control`)** | **`~2 ms`** (`0 px` mouse) | Direct Win32 `ShowWindow` / process matching (minimize/focus WeChat, Chrome, Office without clicking 12px buttons) |
| **Continuous Rolling Video + Utterance Queue** | **`5 FPS` / `< 1 ms` read** | Rolling frame buffer + serialized `abort / append / redirect` intent arbiter prevents rapid-command tangling |
| **Automated Unit, UI, RSI & Security Test Suite** | **`61 / 61 Passed`** (`0` leaked keys) | Covers 4-Layer RSI, Multi-Model Coords, `window_control`, Utterance Arbiter, Animated Single-Dialog Bar, `SDP/1.0` Mesh |

---

## Keyboard & Runtime Commands

| Shortcut / Command | Behavior |
| :--- | :--- |
| **`⋯` → `后台 / 前台` Pill** | Live-switch between **Zero-Interference Background Sandbox** *(default)* and **Foreground Desktop Control** |
| **`F10` / `视窗` Pill** | Toggle the macOS-style **Background Stage Pop-Up Window** (watch live, co-click, scroll, or **`前台 ↗`**) |
| **`✦ 进化·N` Pill / `/skills`** | Inspect or toggle **4-Layer RSI Self-Improvement** (learned skills, policy genes, calibrated UI affordances) |
| **Move Physical Mouse** | In Background Mode: **zero conflict** (AI continues undisturbed). In Foreground Mode: **auto-yields cursor for `2.0s`**, then resumes automatically |
| **`F9` / `⏸` Button** | Independent human **`PAUSED`** lock (model guidance tools can never unlock human pause) |
| **`Esc` twice (`< 450 ms`)** | Instant **`STOPPED`** hardware kill switch — aborts active drags/typing mid-step and flushes audio |

---

## Codebase Map

| Module | Role |
| :--- | :--- |
| `codive/` | Top-level `codive` package & CLI entrypoint (`python -m codive`, `codive`, `nano-skydive` backward-compatible alias) |
| `nano_skydive/rsi.py` | 4-Layer RSI Engine: L1 Spatial/2D-`dHash` calibrator, L2 Trajectory-to-Skill compiler, L3 Policy Gene Pool, L4 BG Self-Play Gym |
| `nano_skydive/coords.py` | Multi-model coordinate harness (`norm_1000`, `image_px` 1080p, `claude_px` 720p, `norm_1`, `gemini_yx`) |
| `nano_skydive/background.py` | Zero-interference `1280×800` headless CDP workspace, Paint/Slides/Notepad/Calc studio, Dual-Cursor router |
| `nano_skydive/overlay.py` | Apple-minimalist Dynamic Island HUD, Single-Dialog Spotlight capsule, `F10` Stage PiP, Continuity Phone Mirror |
| `nano_skydive/mesh.py` | Private `SDP/1.0` binary+JSON LAN hub, `SharedContextVault`, `MultiDeviceDispatcher` (`pc` ↔ `phone`) |
| `nano_skydive/mobile_adb.py` | Clash-proof Wi-Fi mDNS scanner, Dual-QR & 6-digit Wireless Debugging pairing, Xiaomi `INJECT_EVENTS` detector |
| `nano_skydive/mobile_cockpit_html.py` | Zero-install iOS/Cupertino dark-glass mobile PWA (`60fps` binary canvas, touch pass-through, voice & vault) |
| `nano_skydive/brain.py` | Rolling `5 FPS` perception, SSE `ACT:` FIFO streamer, `abort/append/redirect` scheduler, 4 multimodal brains |
| `nano_skydive/actor.py` | Interruptible 21-tool `DesktopActor` (`window_control`, `paste_text`, `mouse_move`, `run_skill`), 2.0s mouse courtesy lease |
| `nano_skydive/grounder.py` | Zero-extra-key `crop_zoom` ROI refiner & 2K System-2 visual grounder (`grounded / fallback / failed`) |
| `nano_skydive/imitate.py` | `TrajectoryRecorder` (`[1]→[2]→[3]` visual map), `ProactivePatternDetector`, `LearnerStepWatcher` |
| `nano_skydive/protocol.py` | 5 collaboration modes, `CODIVE_*` / `NANO_SKYDIVE_*` `Config` invariants, 21 tool schemas & prompts |
| `nano_skydive/main.py` | Console-free desktop GUI & CLI entrypoint (`--background`, `--foreground`, `--evolve`, `--mesh`, `--mic`) |

## Running the Test Suite

```bash
pytest -v
```

## License

MIT
