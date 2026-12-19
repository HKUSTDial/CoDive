# Nano-Skydive 🪂

**A `<2,000`-line minimal, hackable open-source reference implementation of real-time voice + vision desktop computer use (inspired by OpenAI Skydive).**

![Nano-Skydive MG Promo Preview](assets/nano-skydive-preview.gif)

> 🎬 **[Watch / Download Full 1080p Startup Promo Video (with Voiceover & Synth Soundtrack)](assets/nano-skydive-promo.mp4)**

While full desktop clients often balloon into tens of thousands of lines of UI boilerplate and platform wrappers, **Nano-Skydive** distills the core Skydive interaction loop into **~1,960 lines of clean, readable Python** across 8 focused files:

- **Full-Duplex Live Voice + Barge-In**: Speak naturally while the AI acts; interrupt mid-sentence to flush audio playback in `<5ms` (`Gemini Live API` & `OpenAI Realtime API`).
- **Live Screen Streaming with Frame-Diff Deduplication**: Streams DPI-aligned desktop frames and skips static frames automatically to save tokens and latency.
- **Fast + Accurate Dual-Brain Architecture**: Pair a fast real-time voice/video **System 1** (`Gemini Live` / `OpenAI Realtime`) with an optional high-resolution **System 2 Visual Grounder** (`UI-TARS`, `Qwen2.5-VL`, `Ollama`, `GPT-4o`, or `Gemini`) for pixel-accurate clicks on tiny UI controls.
- **Tutor / Collaboration HUD Overlay**: Frameless, click-through transparent desktop overlay featuring Skydive's perimeter breathing aura, click ripples, glowing highlight boxes (`highlight_box`), and animated guidance pointers (`point_at`) — invisible to the AI's own screenshots via Win32 `WDA_EXCLUDEFROMCAPTURE`.
- **Human-in-the-Loop Safety**: Move your physical mouse to immediately pause and reclaim control (`F9` to resume), double-press `Esc` for an instant kill switch, or run with `--dry-run`.

---

## Architecture & Line Budget (`< 2,000` LOC)

```mermaid
flowchart LR
    Mic["Mic / Speaker (16k/24k PCM)"] <--> Audio["audio.py (~130 LOC)"]
    Screen["Desktop (DPI-Aware mss)"] --> Streamer["screen.py (~175 LOC)"]
    Audio <--> Brain["brain.py (~460 LOC)\nSystem 1: Gemini Live / OpenAI Realtime"]
    Streamer -- "Changed JPEG Frames" --> Brain
    Brain -- "Tool Calls (0..1000)" --> Grounder["grounder.py (~115 LOC)\nSystem 2: Optional Hi-Res Refiner"]
    Streamer -. "On-Demand Hi-Res" .-> Grounder
    Grounder --> Actor["actor.py (~350 LOC)\nInput + SafetyGuard (Esc×2 / Mouse Takeover)"]
    Actor --> OS["OS Mouse & Keyboard"]
    Actor --> HUD["overlay.py (~320 LOC)\nClick-Through Aura, Ripples & Tutor Arrows"]
```

| Module | Lines | Responsibility |
| :--- | :---: | :--- |
| `nano_skydive/protocol.py` | ~216 | Config, state enum, system prompt, and 9 normalized `0..1000` tool schemas |
| `nano_skydive/screen.py` | ~177 | Per-Monitor DPI v2 alignment, `mss` capture, frame-diff deduplication, coordinate mapper |
| `nano_skydive/actor.py` | ~348 | Mouse/keyboard execution, physical mouse takeover detector, `Esc×2` kill switch, sensitive gate |
| `nano_skydive/overlay.py` | ~322 | PyQt6 click-through HUD: breathing perimeter aura, status pill, ripples, tutor boxes & arrows |
| `nano_skydive/audio.py` | ~128 | Low-latency PortAudio full-duplex PCM input/output with instant barge-in queue flush |
| `nano_skydive/grounder.py` | ~113 | Optional System-2 high-resolution visual coordinate refiner (`openai_compat` / `gemini`) |
| `nano_skydive/brain.py` | ~458 | `GeminiLiveBrain`, `OpenAIRealtimeBrain`, `ToolDispatcher`, and zero-key `DemoBrain` |
| `nano_skydive/main.py` | ~194 | CLI entrypoint coordinating main-thread Qt HUD loop + background `asyncio` runtime |
| **Total (`nano_skydive/`)** | **~1,959** | **Strictly `< 2,000` lines (including docstrings, comments, and blank lines)** |

---

## Quickstart

### 1. Install

```bash
cd nano-skydive
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

pip install -e ".[dev]"
```

### 2. Instant Zero-API-Key Visual Demo

Test the transparent click-through HUD aura, Tutor highlight box, animated guidance pointer, and click ripples right away without any API key (runs safely in `dry-run` mode):

```bash
# Run a 9-second automated visual showcase and exit:
nano-skydive --demo-once

# Or launch interactive visual REPL (/point, /box, /click, /clear, /quit):
nano-skydive --demo
```

### 3. Run Live with Gemini Live API (Recommended)

```bash
cp .env.example .env
# Set GEMINI_API_KEY=... in .env

# Voice + Vision live desktop control:
nano-skydive --provider gemini

# Safe preview mode (AI talks and draws clicks/pointers on HUD without touching real apps):
nano-skydive --provider gemini --dry-run

# Quiet office mode (text input in terminal + live screen vision, no microphone needed):
nano-skydive --provider gemini --text-only
```

### 4. Run Live with OpenAI Realtime API

```bash
# Set OPENAI_API_KEY=... in .env
nano-skydive --provider openai
```

### 5. Enable System-2 High-Res Grounder (Optional)

Eliminate misclicks on dense desktop UIs by pairing real-time voice with a dedicated GUI grounding model (e.g., local **UI-TARS** / **Qwen2.5-VL** via Ollama/vLLM, or cloud **GPT-4o** / **Gemini**):

```bash
# Local Ollama / vLLM / UI-TARS endpoint:
nano-skydive --provider gemini \
  --grounder openai_compat \
  --grounder-url http://localhost:11434/v1 \
  --grounder-model qwen2.5vl:7b

# Or Gemini high-res grounder:
nano-skydive --provider gemini --grounder gemini
```

---

## Built-In Human-in-the-Loop Controls

| Control | Behavior |
| :--- | :--- |
| **Move physical mouse** | Immediately switches state to `PAUSED` (Amber aura) so the AI never fights you for the cursor |
| **`F9`** | Toggle `PAUSED` / `WATCHING` (resume after taking over the mouse) |
| **`Esc` twice (`<450ms`)** | Instant **Emergency Stop** (`STOPPED`, Red aura) — flushes audio and terminates session |
| **`--dry-run`** | Renders all clicks, hotkeys, and tutor annotations on the HUD without OS input injection |
| **`--capture-overlay`** | Makes the HUD visible to OBS / screen recorders when filming demo videos |

---

## Running Tests

```bash
pytest -v
```

## License

MIT
