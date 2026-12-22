"""Synthesize CoDive Product Launch Keynote 2-voice dialogue + mid-word barge-in + ambient synth score."""

from __future__ import annotations

import asyncio
import json
import math
import shutil
import subprocess
import wave
from pathlib import Path

import edge_tts
import numpy as np


def _get_ffmpeg_exe() -> str:
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError:
        pass
    found = shutil.which("ffmpeg")
    if found:
        return found
    for p in Path.home().glob("AppData/Roaming/Python/*/site-packages/imageio_ffmpeg/binaries/ffmpeg*.exe"):
        return str(p)
    raise RuntimeError("ffmpeg binary not found")


ROOT = Path(__file__).resolve().parent.parent
BUILD_DIR = ROOT / "assets" / "_build_audio"
ASSETS_DIR = ROOT / "assets"
USER_VOICE = "en-US-AndrewNeural"
AI_VOICE = "en-US-AvaNeural"
SR = 44100

# Product Keynote script: Hook -> Bento Pillars -> Demo 1 (BG Sandbox) -> Demo 2 (Teach) -> Demo 3 (Barge-In) -> Demo 4 (Mesh) -> RSI Curve -> Finale
SEGMENTS = [
    # SCENE 1: The Flaw & Keynote Product Reveal
    {
        "scene": "intro_hook",
        "step": 0,
        "speaker": "NARRATOR",
        "caption": "Every desktop agent had a fatal flaw: give a prompt, wait, and lose your mouse.",
        "tts": "Every desktop agent had a fatal flaw. Give a prompt, wait, and lose control of your mouse.",
        "sfx": ["whoosh"],
        "pad_before": 0.25,
        "pad_after": 0.16,
    },
    {
        "scene": "intro_hook",
        "step": 1,
        "speaker": "NARRATOR",
        "caption": "Meet CoDive — a full-duplex, self-evolving computer agent that works with you.",
        "tts": "Meet CoDive. A full-duplex, self-evolving computer agent that works with you.",
        "sfx": ["reveal", "chime"],
        "pad_before": 0.10,
        "pad_after": 0.24,
    },
    # SCENE 2: 2x2 Architecture Bento Grid
    {
        "scene": "intro_pillars",
        "step": 0,
        "speaker": "NARRATOR",
        "caption": "Zero-conflict background execution, live visual coaching, instant barge-in, mobile continuity, and 4-layer RSI.",
        "tts": "Built with a zero-conflict background sandbox, live screen coaching, instant voice barge-in, mobile continuity, and four-layer recursive self-improvement.",
        "sfx": ["whoosh", "tick"],
        "pad_before": 0.14,
        "pad_after": 0.30,
    },
    # SCENE 3: LIVE DEMO 01 — Zero-Conflict Background Sandbox & F10 Stage PiP
    {
        "scene": "demo1_act",
        "step": 0,
        "speaker": "USER",
        "caption": '"CoDive, draft a Q4 revenue slide deck in the background while I keep editing this sheet."',
        "tts": "CoDive, draft a Q4 revenue slide deck in the background while I keep editing this sheet.",
        "sfx": ["tick"],
        "pad_before": 0.18,
        "pad_after": 0.08,
    },
    {
        "scene": "demo1_act",
        "step": 1,
        "speaker": "AI",
        "caption": '"Running in my isolated background workspace—zero cursor conflict. Sliding up your Stage preview now."',
        "tts": "Running in my isolated background workspace with zero cursor conflict. Sliding up your finished preview now.",
        "sfx": ["tick", "chime"],
        "pad_before": 0.05,
        "pad_after": 0.32,
    },
    # SCENE 4: LIVE DEMO 02 — Teach Me (Zero-Takeover Visual Onboarding)
    {
        "scene": "demo2_teach",
        "step": 0,
        "speaker": "USER",
        "caption": '"Teach me how to build a regional PivotTable myself—don\'t take over my cursor."',
        "tts": "Now teach me how to build a regional PivotTable myself. Don't take over my cursor.",
        "sfx": ["whoosh"],
        "pad_before": 0.16,
        "pad_after": 0.08,
    },
    {
        "scene": "demo2_teach",
        "step": 1,
        "speaker": "AI",
        "caption": '"Teach Mode on. Click PivotTable in the green frame—I\'ll watch your step and guide you next."',
        "tts": "Teach Mode on. Click PivotTable inside the green frame. I'll watch your click and guide the next step.",
        "sfx": ["chime"],
        "pad_before": 0.05,
        "pad_after": 0.30,
    },
    # SCENE 5: LIVE DEMO 03 — <5ms Voice Barge-In & 2.0s Human-Mouse Auto-Yield
    {
        "scene": "demo3_interrupt",
        "step": 0,
        "speaker": "USER",
        "caption": '"Export that Line Chart report as a PDF."',
        "tts": "Export that Line Chart report as a PDF.",
        "sfx": ["tick"],
        "pad_before": 0.16,
        "pad_after": 0.06,
    },
    {
        "scene": "demo3_interrupt",
        "step": 1,
        "speaker": "AI_CUT",
        "caption": '"Exporting the Line Chart PDF to your default workspace—"',
        "tts": "Exporting the Line Chart PDF to your default workspace folder right now.",
        "truncate_ratio": 0.54,
        "sfx": ["tick"],
        "pad_before": 0.04,
        "pad_after": 0.02,
    },
    {
        "scene": "demo3_interrupt",
        "step": 2,
        "speaker": "USER",
        "caption": '"Hold on—switch it to a Bar Chart, and let me pick the client folder!"',
        "tts": "Hold on! Switch it to a Bar Chart, and let me pick the client folder!",
        "sfx": ["snap"],
        "pad_before": 0.02,
        "pad_after": 0.06,
    },
    {
        "scene": "demo3_interrupt",
        "step": 3,
        "speaker": "AI",
        "caption": '"Aborted in 5 milliseconds. Switched to Bar Chart and yielded your mouse—auto-resuming in 2 seconds."',
        "tts": "Aborted! Switched to a Bar Chart and yielded your mouse. Auto-resuming two seconds after you click.",
        "sfx": ["tick", "chime"],
        "pad_before": 0.05,
        "pad_after": 0.32,
    },
    # SCENE 6: LIVE DEMO 04 — SDP/1.0 Wireless Android <-> PC Continuity
    {
        "scene": "demo4_mesh",
        "step": 0,
        "speaker": "USER",
        "caption": '"Sync Flight MU5108 and Gate B12 from my wireless Android phone to my PC."',
        "tts": "Sync my flight number and gate code from my wireless Android phone to my PC.",
        "sfx": ["whoosh"],
        "pad_before": 0.16,
        "pad_after": 0.06,
    },
    {
        "scene": "demo4_mesh",
        "step": 1,
        "speaker": "AI",
        "caption": '"Synced Flight MU5108 · Gate B12 over SDP/1.0 binary mesh in 0.28 milliseconds."',
        "tts": "Synced Flight M U 5 1 0 8, Gate B 12 from Android to your PC Vault in point-three milliseconds.",
        "sfx": ["chime"],
        "pad_before": 0.05,
        "pad_after": 0.32,
    },
    # SCENE 7: 4-Layer RSI Self-Improvement Learning Curve
    {
        "scene": "rsi_curve",
        "step": 0,
        "speaker": "NARRATOR",
        "caption": "And with 4-Layer RSI, CoDive compiles multi-step visual trials into 1-call self-healing skills.",
        "tts": "And with four-layer recursive self-improvement, CoDive distills multi-step visual trials into single-call, self-healing skills—getting seven times faster as you use it.",
        "sfx": ["whoosh", "reveal", "chime"],
        "pad_before": 0.16,
        "pad_after": 0.34,
    },
    # SCENE 8: Keynote Finale
    {
        "scene": "finale",
        "step": 0,
        "speaker": "NARRATOR",
        "caption": "CoDive — 72/72 tests passing, MIT open source. Star and try it on GitHub today.",
        "tts": "CoDive. Free, MIT open source, and ready for every model. Try it on GitHub today.",
        "sfx": ["reveal", "chime"],
        "pad_before": 0.20,
        "pad_after": 1.30,
    },
]


async def synth_segments(ffmpeg_exe: str) -> list[tuple[dict, np.ndarray]]:
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)

    out: list[tuple[dict, np.ndarray]] = []
    for idx, seg in enumerate(SEGMENTS):
        mp3_p = BUILD_DIR / f"kn_{idx:02d}.mp3"
        pcm_p = BUILD_DIR / f"kn_{idx:02d}.pcm"
        spk = seg["speaker"]
        voice = AI_VOICE if spk.startswith("AI") else USER_VOICE
        rate = "+8%" if spk == "USER" else "+5%"
        comm = edge_tts.Communicate(seg["tts"], voice=voice, rate=rate)
        await comm.save(str(mp3_p))
        subprocess.run(
            [ffmpeg_exe, "-y", "-i", str(mp3_p), "-f", "s16le", "-acodec", "pcm_s16le", "-ac", "1", "-ar", str(SR), str(pcm_p)],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        pcm = np.fromfile(pcm_p, dtype=np.int16).astype(np.float32) / 32768.0
        active = np.where(np.abs(pcm) > 0.012)[0]
        if len(active) > 100:
            s0 = max(0, int(active[0]) - int(0.03 * SR))
            s1 = min(len(pcm), int(active[-1]) + int(0.05 * SR))
            pcm = pcm[s0:s1]

        if "truncate_ratio" in seg:
            cut_n = int(len(pcm) * float(seg["truncate_ratio"]))
            pcm = pcm[:cut_n]
            fade_n = min(len(pcm), int(0.010 * SR))
            if fade_n > 0:
                pcm[-fade_n:] *= np.linspace(1.0, 0.0, fade_n, dtype=np.float32)

        out.append((seg, pcm))
    return out


def _add_stereo(left: np.ndarray, right: np.ndarray, pos: int, sig: np.ndarray, pan: float = 0.0) -> None:
    if pos >= len(left) or len(sig) == 0:
        return
    start = max(0, pos)
    end = min(len(left), pos + len(sig))
    chunk = sig[start - pos : end - pos]
    lg = math.sqrt(0.5 * (1.0 - max(-1.0, min(1.0, pan))))
    rg = math.sqrt(0.5 * (1.0 + max(-1.0, min(1.0, pan))))
    left[start:end] += chunk * lg
    right[start:end] += chunk * rg


def make_keynote_ambient_and_sfx(total_samples: int, timeline: list[dict]) -> tuple[np.ndarray, np.ndarray]:
    """Modern Apple / Linear keynote ambient electronic pulse + subtle glass foley."""
    left = np.zeros(total_samples, dtype=np.float32)
    right = np.zeros(total_samples, dtype=np.float32)

    # 1. Warm evolving ambient synth pad (Cmaj9 -> Am9 -> Fmaj9 -> G6)
    chords = [
        (130.81, 196.00, 246.94, 293.66),  # Cmaj9
        (110.00, 164.81, 196.00, 246.94),  # Am9
        (87.31, 174.61, 220.00, 261.63),   # Fmaj9
        (98.00, 196.00, 246.94, 329.63),   # G6
    ]
    bar_dur = 4.0
    bar_n = int(bar_dur * SR)
    num_bars = int(math.ceil(total_samples / max(1, bar_n)))
    for b in range(num_bars):
        pos = b * bar_n
        dur_n = min(int((bar_dur + 0.8) * SR), total_samples - pos)
        if dur_n <= 0:
            break
        t = np.arange(dur_n, dtype=np.float32) / SR
        env = np.sin(np.pi * np.clip(t / (bar_dur + 0.8), 0.0, 1.0)) ** 0.75
        chord = chords[b % len(chords)]
        pad_l = np.zeros(dur_n, dtype=np.float32)
        pad_r = np.zeros(dur_n, dtype=np.float32)
        for idx_f, freq in enumerate(chord):
            detune = 1.0 + (idx_f - 1.5) * 0.0018
            pad_l += np.sin(2 * np.pi * freq * t) * 0.018
            pad_r += np.sin(2 * np.pi * (freq * detune) * t + 0.4) * 0.018
        left[pos : pos + dur_n] += pad_l * env
        right[pos : pos + dur_n] += pad_r * env

    # 2. Crystalline minimal 120 BPM 8th-note glass pulse
    bpm = 120.0
    step_s = (60.0 / bpm) / 2.0
    step_n = int(step_s * SR)
    arp_notes = [523.25, 659.25, 783.99, 987.77, 783.99, 659.25, 587.33, 659.25]
    n_steps = int(math.ceil(total_samples / max(1, step_n)))
    pluck_len = int(0.22 * SR)
    pt = np.arange(pluck_len, dtype=np.float32) / SR
    penv = np.exp(-pt * 18.0) * (1.0 - np.exp(-pt * 240.0))
    for s in range(n_steps):
        pos = s * step_n
        freq = arp_notes[s % len(arp_notes)]
        accent = 1.0 if (s % 4 == 0) else 0.52
        sig = (np.sin(2 * np.pi * freq * pt) + 0.22 * np.sin(2 * np.pi * freq * 2.0 * pt)) * penv * (0.022 * accent)
        pan = 0.28 if (s % 2 == 0) else -0.28
        _add_stereo(left, right, pos, sig, pan=pan)

    # 3. Sleek tactile Apple-keynote UI foley
    def sfx_tick() -> np.ndarray:
        n = int(0.032 * SR)
        t = np.arange(n, dtype=np.float32) / SR
        return np.sin(2 * np.pi * (1450 - 700 * (t / 0.032)) * t) * np.exp(-t * 140.0) * 0.14

    def sfx_whoosh() -> np.ndarray:
        n = int(0.26 * SR)
        t = np.arange(n, dtype=np.float32) / SR
        rng = np.random.default_rng(42)
        noise = rng.normal(0.0, 1.0, n).astype(np.float32)
        # Smooth moving-average low-pass filter for silky air sweep
        kernel = np.ones(28, dtype=np.float32) / 28.0
        filt = np.convolve(noise, kernel, mode="same")
        env = np.sin(np.pi * (t / 0.26)) ** 1.6
        tone = np.sin(2 * np.pi * (180 + 240 * (t / 0.26)) * t) * 0.35
        return (filt * 0.65 + tone) * env * 0.11

    def sfx_chime() -> np.ndarray:
        n = int(0.55 * SR)
        t = np.arange(n, dtype=np.float32) / SR
        env = np.exp(-t * 6.5) * (1.0 - np.exp(-t * 180.0))
        return (np.sin(2 * np.pi * 880.0 * t) + 0.55 * np.sin(2 * np.pi * 1318.5 * t) + 0.25 * np.sin(2 * np.pi * 1760.0 * t)) * env * 0.075

    def sfx_reveal() -> np.ndarray:
        n = int(0.75 * SR)
        t = np.arange(n, dtype=np.float32) / SR
        env = np.sin(np.pi * np.clip(t / 0.75, 0, 1)) ** 0.8 * np.exp(-t * 2.2)
        return (np.sin(2 * np.pi * 261.63 * t) + 0.8 * np.sin(2 * np.pi * 392.00 * t) + 0.6 * np.sin(2 * np.pi * 523.25 * t) + 0.4 * np.sin(2 * np.pi * 659.25 * t)) * env * 0.065

    def sfx_snap() -> np.ndarray:
        n = int(0.09 * SR)
        t = np.arange(n, dtype=np.float32) / SR
        sub = np.sin(2 * np.pi * (240 * np.exp(-t * 28.0)) * t) * np.exp(-t * 34.0)
        click = np.sin(2 * np.pi * 2100.0 * t) * np.exp(-t * 190.0) * 0.45
        return (sub + click) * 0.22

    bank = {
        "tick": sfx_tick(),
        "whoosh": sfx_whoosh(),
        "chime": sfx_chime(),
        "reveal": sfx_reveal(),
        "snap": sfx_snap(),
    }

    for beat in timeline:
        p0 = int(beat["start"] * SR)
        for idx_s, name in enumerate(beat.get("sfx", [])):
            sig = bank.get(name)
            if sig is not None:
                _add_stereo(left, right, p0 + idx_s * int(0.09 * SR), sig, pan=0.0)

    # Gentle master fade-out at end
    fade_out = min(total_samples, int(1.1 * SR))
    if fade_out > 0:
        curve = np.linspace(1.0, 0.0, fade_out, dtype=np.float32)
        left[-fade_out:] *= curve
        right[-fade_out:] *= curve
    return left, right


async def build_all() -> None:
    ffmpeg_exe = _get_ffmpeg_exe()
    segs = await synth_segments(ffmpeg_exe)

    cursor_s = 0.15
    beats: list[dict] = []
    voice_placements: list[tuple[int, np.ndarray, str]] = []

    for seg, pcm in segs:
        start_s = cursor_s
        voice_start_s = start_s + float(seg["pad_before"])
        voice_dur_s = len(pcm) / SR
        end_s = voice_start_s + voice_dur_s + float(seg["pad_after"])
        beats.append({
            "scene": seg["scene"],
            "step": seg["step"],
            "speaker": seg["speaker"],
            "caption": seg["caption"],
            "sfx": seg.get("sfx", []),
            "start": round(start_s, 4),
            "voice_start": round(voice_start_s, 4),
            "voice_end": round(voice_start_s + voice_dur_s, 4),
            "end": round(end_s, 4),
            "duration": round(end_s - start_s, 4),
        })
        voice_placements.append((int(voice_start_s * SR), pcm, seg["speaker"]))
        cursor_s = end_s

    total_dur = round(cursor_s + 0.35, 4)
    total_samples = int(total_dur * SR)
    bed_l, bed_r = make_keynote_ambient_and_sfx(total_samples, beats)

    # Sidechain duck ambient bed slightly when voice speaks for crystal-clear dialogue
    env_duck = np.ones(total_samples, dtype=np.float32)
    for pos, pcm, _spk in voice_placements:
        s0 = max(0, pos - int(0.06 * SR))
        s1 = min(total_samples, pos + len(pcm) + int(0.10 * SR))
        env_duck[s0:s1] = 0.56
    kernel = np.ones(int(0.04 * SR), dtype=np.float32) / max(1, int(0.04 * SR))
    env_duck = np.convolve(env_duck, kernel, mode="same")
    bed_l *= env_duck
    bed_r *= env_duck

    for pos, pcm, spk in voice_placements:
        pan = -0.06 if spk == "USER" else (0.06 if spk.startswith("AI") else 0.0)
        _add_stereo(bed_l, bed_r, pos, pcm * 0.92, pan=pan)

    stereo = np.stack([bed_l, bed_r], axis=1)
    peak = float(np.max(np.abs(stereo)))
    if peak > 0.96:
        stereo *= 0.96 / peak
    pcm16 = np.clip(stereo * 32767.0, -32768, 32767).astype(np.int16)

    wav_path = BUILD_DIR / "hybrid_master.wav"
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(pcm16.tobytes())

    meta_path = BUILD_DIR / "hybrid_timeline.json"
    meta_path.write_text(
        json.dumps({"total_duration": total_dur, "wav_path": str(wav_path), "beats": beats}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"Keynote 2-voice master audio ready: {total_dur:.4f}s across {len(beats)} segments")


if __name__ == "__main__":
    asyncio.run(build_all())
