# Nano-Skydive 🪂

### **Talk to your computer. Watch it work. Take control anytime.**
*A real-time, full-duplex voice and vision desktop agent in ~2,000 lines of clean Python.*  
*(和你的电脑对话，让它帮你操作，随时接管。)*

![Nano-Skydive Hybrid Live Demo Preview](assets/nano-skydive-preview.gif)

<p align="center">
  🎬 <a href="assets/nano-skydive-promo.mp4"><strong>Watch Full Demo Video (Concept + 3 Live Desktop Demos · Sound ON!)</strong></a>
  &nbsp;|&nbsp;
  🎨 <a href="assets/nano-skydive-concept.mp4"><strong>Watch Hand-Drawn Concept Explainer</strong></a>
</p>

---

## Why Nano-Skydive?

Most open-source GUI agents still operate like batch scripts: **type a prompt → wait 15 seconds → hope the blind click lands → lose control of your mouse**. And full desktop clients often balloon past 30,000+ lines across four languages.

**Nano-Skydive** distills **Full-Duplex Human-Agent Collaboration** into **8 readable Python modules (~2,080 SLOC)** you can read in 30 minutes and hack in an afternoon:

| Collaboration Pillar | Flag / Trigger | What Happens on Your Desktop |
| :--- | :--- | :--- |
| **1. Act for me** | `--mode act` *(or auto)* | Streams FIFO `ACT:` directives **before generation finishes**, executing clicks, `long_press` (长按三连), `draw_path` multi-stroke drawing, `hold_key` game controls, CJK typing (`clear_first`), and dual-grounded `drag` with red-`✕` anti-stagnation self-correction. |
| **2. Teach me (Live Coach)** | `--mode teach` *(or `Teach` pill)* | Interactive newcomer coach: draws emerald `highlight_box` + bouncing `point_at` + readable top-right **Step Coach Card**, **watches you perform each step**, gently corrects misclicks, and advances automatically without ever hijacking your mouse. |
| **3. Work with me (`Collab`)** | `--mode collab` *(or "一步步来")* | **Human-first mouse courtesy + Turn-gated stages**: executes **1 atomic stage**, restores your cursor position, and **auto-parks (`🤝 鼠标完全归你`)** until you click **`⏭ 继续` (`F8`)** or add instructions—yielding in `<15ms` if your hand moves the mouse. |
| **4. Imitate me (Proactive)** | `👣 示范 → ⚡ AI接力` *(or `/record`)* | Click *"here, then there, then there"* with **zero verbal explanation**: renders a numbered `[1]→[2]→[3]` visual trajectory map, infers your repetitive intent (or **proactively offers** takeover via `ProactivePatternDetector`), and automates all remaining items. |
| **5. Listen to me** | *Always-on Full-Duplex* | Speak or redirect mid-action: flushes audio in `<5ms`, aborts in-flight drags/holds mid-step, **merges your live override with ongoing mission memory (`compose_redirected_goal`)**, and adapts seamlessly. |

---

## Three Core Showcase Workflows

1. **Talk & Act (Full-Duplex Desktop Execution)** — Ask Nano-Skydive to sum quarterly revenue and plot a trend chart; `ActionStreamParser` dispatches actions line-by-line while the assistant is still speaking, verifying screen pixel updates after every step.
2. **Teach Me (Zero-Takeover Visual Guidance)** — Ask how to build a PivotTable; the HUD switches to emerald `GUIDING` mode and highlights each ribbon control in sequence while your physical mouse passes cleanly through the transparent overlay.
3. **Interrupt Anytime (Mid-Action Barge-In & Redirect)** — Say *"Hold on—switch that to a Bar Chart and let me choose the folder!"* while the agent is mid-export; epoch cancellation halts the old action immediately, sends `response.cancel`, switches chart type, and hands you the folder picker.

---

## Quick Start (Verified Commands)

### 1. Install

```bash
git clone https://github.com/IatomicreactorI/nano-skydive.git
cd nano-skydive
python -m venv .venv

# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

pip install -e ".[dev]"
```

### 2. Zero-API-Key Visual Tour (100% Safe Dry-Run)

```bash
# Run an automated visual HUD tour (Teach boxes, pointers, ripples, co-pilot checkpoint) and exit:
nano-skydive --demo-once

# Or launch the interactive HUD REPL (/box, /point, /click, /mode teach|act|collab, /quit):
nano-skydive --demo
```

### 3. Connect a Real Multimodal Brain

Copy `.env.example` to `.env` and choose any of the three supported System-1 backends:

```bash
# Option A: Google Gemini Live API (Native bidirectional audio + live screen frames)
# Set GEMINI_API_KEY in .env
nano-skydive --provider gemini

# Gemini quiet-office text streaming mode (auto-routes to gemini-2.5-flash with streaming ACT: execution):
nano-skydive --provider gemini --text-only

# Option B: OpenAI Realtime API (GA `gpt-realtime` bidirectional voice + vision WebSocket)
# Set OPENAI_API_KEY in .env
nano-skydive --provider openai

# Option C: Any OpenAI-Compatible Vision LLM (DeepSeek V4.1 Flash `deepseek-flash`, Qwen2.5-VL, OpenRouter, vLLM, Ollama)
# Includes floating Spotlight desktop command & voice dock (`--mic` for hands-free VAD + ASR + neural Edge-TTS)
# and `--grounder crop_zoom` for zero-extra-key local ROI zoom refinement on small taskbar/toolbar icons:
nano-skydive --provider openai_compat \
  --base-url https://api.deepseek.com/v1 \
  --model deepseek-flash \
  --grounder crop_zoom \
  --mic

# Windows console-free desktop launch (no terminal window — just the floating Spotlight dock & perimeter HUD):
# Double-click `start.bat` (typing + click-to-talk) or `start-voice.bat` (hands-free mic auto-on)
```

### 4. Pair with a 2K System-2 Visual Grounder (Optional)

Eliminate low-res misclicks on dense desktop toolbars by pairing your fast live voice model (System 1) with a dedicated high-resolution GUI grounder (System 2):

```bash
nano-skydive --provider gemini \
  --grounder openai_compat \
  --grounder-url http://localhost:11434/v1 \
  --grounder-model qwen2.5vl:7b
```

> Add `--grounder-strict` to abort clicks cleanly (`status="grounding_failed"`) rather than falling back to System-1 coordinates when an element is off-screen.

### 5. Multi-Device Cross-Endpoint Synergy (`SDP/1.0`: Android Phone ↔ Desktop PC)

Unify your **Android Phone** and **Desktop PC** over **`SDP/1.0` (Skydive Duplex Protocol)**—a private, zero-Base64 binary + JSON LAN duplex protocol on a single port:

- **Command from Anywhere & Lockstep Sync**: Speak or type instructions, switch modes (`Auto / Act / Teach / Collab`), tap `⏭ 继续`, pause (`⏸`), or emergency-stop (`🛑`) from **either your Android Phone or PC**; state and live timelines synchronize across both screens in `< 5 ms`.
- **Binocular Dual-Device AI (`device="pc"` & `device="phone"`)**: `Dive` inspects both screens simultaneously with per-device `VisualGrounder(crop_zoom)`, operates Android apps (`USB / Wireless ADB` or `SDP/1.0` node) to fetch codes/notes, syncs them via `share_context` (`SharedContextVault`), and finishes work on PC in one continuous loop.
- **Human Controls Either Device from Either Side**: Touch-control your PC desktop live from the zero-install Android PWA Cockpit (`http://<LAN-IP>:8765/?token=...`), or mouse-control your Android Phone live inside the PC `📱 多端协同舱` mirror drawer!

```bash
# Double-click `start-mesh.bat` on Windows, or launch from CLI:
nano-skydive --mesh

# Optional: auto-connect to an Android phone over Wi-Fi Wireless Debugging on startup:
nano-skydive --mesh --adb-connect 192.168.0.108:5555

# Run the 3-scenario live Android <-> PC SDP/1.0 Multi-Device Synergy Benchmark:
python -m benchmarks.multi_device_synergy_bench
```

### 6. Standardized Long-Horizon Real-Desktop Benchmark (`Bilibili + PowerPoint`)

Measure repeatable multi-app task success rate across **8 objective OS / Win32 / PowerPoint-COM ground-truth checkpoints** (Browser → Bilibili weather video search → open video → scrub timeline → click Like → spoken video summary → scroll & summarize comments → launch Microsoft PowerPoint → author `>= 2` architecture report slides):

```bash
# Pre-flight environment check (Browser, PowerPoint COM, DPI, API Key):
python -m benchmarks.long_horizon_bench --dry-check

# Run 1 standardized live trial (or double-click `run-benchmark.bat` on Windows):
python -m benchmarks.long_horizon_bench

# Run 3 consecutive trials (auto-resetting scratch PPT) or A/B compare `crop_zoom` vs `none`:
python -m benchmarks.long_horizon_bench --trials 3 --reset-ppt
python -m benchmarks.long_horizon_bench --ab-grounder --trials 2 --reset-ppt

# Run the 8-Scenario Boundary & Ultra-Long-Horizon Torture Suite
# (Paint multi-stroke drawing, 4-wave game, right-click/Ctrl-select file explorer, slider/Kanban,
#  interactive Teach misclick coach, zero-text trajectory imitation, hostile popups + human redirect,
#  and live Bilibili 3.2s triple-like + 3-slide PowerPoint COM verification):
python -m benchmarks.omnibus_boundary_bench
```

---

## Architecture & Measured Performance

```mermaid
flowchart LR
    Mic["Mic / Speaker (16k/24k PCM)"] <--> Audio["audio.py\n<5ms Barge-In Flush"]
    Screen["Desktop (Per-Monitor DPI v2)"] --> Streamer["screen.py\nFrame-Diff + QuickThumb"]
    Audio <--> Brain["brain.py (Decoupled Async)\nGemini Live · OpenAI GA · SSE ACT:"]
    Streamer -- "Changed JPEG Frames" --> Brain
    Brain -- "Epoch-Tagged Actions" --> Grounder["grounder.py\nGrounded / Fallback / Failed"]
    Streamer -. "2K Hi-Res + Post-Verify" .-> Grounder
    Grounder --> Actor["actor.py\nMid-Step Abort · Pause Latch · CJK Sync"]
    Actor --> OS["OS Mouse & IME-Proof Unicode"]
    Actor --> HUD["overlay.py\nClick-Through HUD · WDA_EXCLUDE"]
```

### Verified Local Subsystem Metrics

| Subsystem Metric | Measured Value | Mechanism |
| :--- | :--- | :--- |
| **Audio Barge-In Buffer Flush** | **`< 1 ms`** (`~0.01 ms` local ring clear) | Lock-protected speaker buffer purge + `guard.interrupt()` epoch bump |
| **Mid-Action Emergency Stop (`Esc×2`)** | **`< 25 ms`** (single interpolation slice) | Per-step epoch/latch check inside `drag`, `wait`, and `type_text` |
| **Barge-In During 350ms+ Tool Call** | **`< 50 ms`** WebSocket event handling | 3-way async decoupling (`_recv_loop` never blocks on OS tool execution) |
| **High-DPI Frame Capture + JPEG** | **`~125 ms`** (`2560×1600` → `1280×800`) | Thread-local `mss` handle reuse + `64×36` frame-diff deduplication |
| **Automated Regression & E2E Suite** | **`41 / 41 Passed`** (`0` warnings) | Covers P0/P1 safety latches, `Collab` mouse courtesy/restore, `crop_zoom`, `Teach`/`Imitate`, secret scan |

### Provider Trade-Off Reference

| Provider (`--provider`) | Voice Latency | Action Dispatch | Best For |
| :--- | :--- | :--- | :--- |
| **`gemini`** (`Gemini Live API`) | Ultra-low native audio (~200–400ms RTT) | Non-blocking Live Function Call / `--text-only` `ACT:` stream | Lowest-friction native voice + continuous 1 FPS screen streaming |
| **`openai`** (`gpt-realtime` GA) | Ultra-low native audio (~200–400ms RTT) | Non-blocking Realtime Function Call + `response.cancel` | Crisp speech-to-speech prosody & server VAD interruption |
| **`openai_compat`** (`SSE Vision`) | Turn-based VLM (~0.8–3.5s TTFT) | **Line-by-line `ACT:` SSE streaming** before completion | Local/open weights (`Qwen2.5-VL`, `UI-TARS`, `Ollama`, `vLLM`) & custom proxies |

---

## Human-in-the-Loop Safety Controls

| Control | Guarantee |
| :--- | :--- |
| **Move physical mouse (`>45px`)** | Engages independent **`PAUSED`** latch (Amber aura) — AI yields cursor immediately |
| **`F9` Key** | Toggles **`PAUSED`** lock (guidance tools like `point_at` / `highlight_box` **cannot** unlock human pause) |
| **`Esc` twice (`<450ms`)** | Instant **`STOPPED`** kill switch — halts active `drag` / `type_text` mid-step and flushes audio |
| **`--dry-run` / `--provider mock`** | Enforces `dry_run=True` automatically — zero real OS clicks or keystrokes |
| **Post-Action Verification** | Compares pre/post `64×36` thumbnails and flags `verified_change=False` if UI did not respond |

---

## Codebase Map (~2,080 SLOC across 8 modules)

| File | Role |
| :--- | :--- |
| `nano_skydive/protocol.py` | `CollabMode` (5 pillars), GA `Config` invariants, `SAY:`/`ACT:`/`DONE:` grammar, 15 tool schemas |
| `nano_skydive/screen.py` | Per-Monitor DPI v2, lock-screen resilient `mss` capture, `capture_crop_zoom`, `quick_thumb` verifier |
| `nano_skydive/actor.py` | Interruptible 15-tool `DesktopActor` (`long_press`, `draw_path`, `hold_key`, `clear_first`), Win32/X11 CJK |
| `nano_skydive/overlay.py` | Click-through HUD + Step Coach Card + Spotlight Floating Voice/Command/Imitation Dock (`👣 示范`) |
| `nano_skydive/audio.py` | Full-duplex PortAudio PCM + echo-safe adaptive VAD `VoiceListener` + neural `edge-tts` speaker |
| `nano_skydive/grounder.py` | Zero-extra-key `crop_zoom` ROI refiner & 2K System-2 grounder (`grounded / fallback / failed`) |
| `nano_skydive/imitate.py` | `TrajectoryRecorder` (`[1]→[2]→[3]` visual map), `ProactivePatternDetector`, `LearnerStepWatcher` |
| `nano_skydive/brain.py` | FIFO `ActionStreamParser`, anti-stagnation red-`✕` loop breaker, mid-task redirect memory, 4 brains |
| `nano_skydive/main.py` | Console-free GUI & CLI coordinator (`--mic`, `--grounder crop_zoom`, `--mode teach|imitate`) |

## Running the Test Suite

```bash
pytest -v
```

## License

MIT
