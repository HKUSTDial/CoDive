"""Synthesize 23-beat English explainer voiceover + light marimba groove + cartoon foley SFX."""

from __future__ import annotations

import asyncio
import json
import math
import subprocess
import wave
from pathlib import Path

import edge_tts
import imageio_ffmpeg
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
BUILD_DIR = ROOT / "assets" / "_build_audio"
ASSETS_DIR = ROOT / "assets"
VOICE = "en-US-AndrewNeural"
SR = 44100

# 23 brisk sentence beats grouped into 8 storybook chapters (mirroring the FastMM explainer style)
BEATS = [
    # Chapter 1: Old Screenshot Bot Pain
    {
        "scene": "old_bot",
        "beat_in_scene": 0,
        "caption": "Ever try asking an AI to use your computer?",
        "tts": "Ever try asking an AI to use your computer?",
        "sfx": ["pop"],
        "pad_before": 0.35,
        "pad_after": 0.25,
    },
    {
        "scene": "old_bot",
        "beat_in_scene": 1,
        "caption": "Most agents snap a screenshot, send it to the cloud, think, and click.",
        "tts": "Most agents snap a screenshot, send it to the cloud, think, and click.",
        "sfx": ["shutter"],
        "pad_before": 0.10,
        "pad_after": 0.22,
    },
    {
        "scene": "old_bot",
        "beat_in_scene": 2,
        "caption": "By the time it clicks, the window moved—and it misses.",
        "tts": "By the time it clicks, the window moved, and it misses.",
        "sfx": ["stamp"],
        "pad_before": 0.10,
        "pad_after": 0.45,
    },
    # Chapter 2: OpenAI Skydive Velvet Rope
    {
        "scene": "velvet_rope",
        "beat_in_scene": 0,
        "caption": "Then OpenAI showed off Skydive: real-time voice and live screen control.",
        "tts": "Then OpenAI showed off Skydive: real-time voice and live screen control.",
        "sfx": ["bubbles", "pop"],
        "pad_before": 0.28,
        "pad_after": 0.20,
    },
    {
        "scene": "velvet_rope",
        "beat_in_scene": 1,
        "caption": "It feels like magic—until you hit the velvet rope.",
        "tts": "It feels like magic, until you hit the velvet rope.",
        "sfx": ["pop"],
        "pad_before": 0.08,
        "pad_after": 0.20,
    },
    {
        "scene": "velvet_rope",
        "beat_in_scene": 2,
        "caption": "Closed source, pricey subscription tiers, and locked to one vendor.",
        "tts": "Closed source, pricey subscription tiers, and locked to one vendor.",
        "sfx": ["stamp"],
        "pad_before": 0.08,
        "pad_after": 0.50,
    },
    # Chapter 3: Hero Reveal — Nano-Skydive!
    {
        "scene": "hero_reveal",
        "beat_in_scene": 0,
        "caption": "That's where Nano-Skydive comes in.",
        "tts": "That's where Nano-Skydive comes in!",
        "sfx": ["burst"],
        "pad_before": 0.25,
        "pad_after": 0.22,
    },
    {
        "scene": "hero_reveal",
        "beat_in_scene": 1,
        "caption": "An open-source real-time desktop agent in under 2,000 lines of Python.",
        "tts": "An open-source real-time desktop agent, in under two thousand lines of Python.",
        "sfx": ["pop", "ding"],
        "pad_before": 0.08,
        "pad_after": 0.50,
    },
    # Chapter 4: Live Voice & <5ms Barge-In + Frame-Diff
    {
        "scene": "live_speed",
        "beat_in_scene": 0,
        "caption": "Speak naturally, and it starts acting while you're still talking.",
        "tts": "Speak naturally, and it starts acting while you're still talking.",
        "sfx": ["pop"],
        "pad_before": 0.18,
        "pad_after": 0.18,
    },
    {
        "scene": "live_speed",
        "beat_in_scene": 1,
        "caption": "Interrupt mid-sentence and audio flushes in under five milliseconds.",
        "tts": "Interrupt mid-sentence, and audio flushes in under five milliseconds.",
        "sfx": ["ding"],
        "pad_before": 0.08,
        "pad_after": 0.18,
    },
    {
        "scene": "live_speed",
        "beat_in_scene": 2,
        "caption": "That's twenty times faster than the blink of an eye.",
        "tts": "That's twenty times faster than the blink of an eye.",
        "sfx": ["stamp"],
        "pad_before": 0.08,
        "pad_after": 0.20,
    },
    {
        "scene": "live_speed",
        "beat_in_scene": 3,
        "caption": "And when your screen stays still, frame-diffing wastes zero tokens.",
        "tts": "And when your screen stays still, frame-diffing wastes zero tokens.",
        "sfx": ["pop"],
        "pad_before": 0.08,
        "pad_after": 0.45,
    },
    # Chapter 5: Dual-Brain (Fast Voice + 2K Sniper Grounder)
    {
        "scene": "dual_brain",
        "beat_in_scene": 0,
        "caption": "Low-res live video is fast, but it can misclick tiny buttons.",
        "tts": "Low-res live video is fast, but it can misclick tiny buttons.",
        "sfx": ["bubbles"],
        "pad_before": 0.22,
        "pad_after": 0.18,
    },
    {
        "scene": "dual_brain",
        "beat_in_scene": 1,
        "caption": "So Nano-Skydive pairs a fast live brain with an optional 2K visual grounder.",
        "tts": "So Nano-Skydive pairs a fast live brain with an optional two-K visual grounder.",
        "sfx": ["pop"],
        "pad_before": 0.08,
        "pad_after": 0.18,
    },
    {
        "scene": "dual_brain",
        "beat_in_scene": 2,
        "caption": "Fast conversation, pixel-accurate clicks.",
        "tts": "Fast conversation, pixel-accurate clicks.",
        "sfx": ["ding", "stamp"],
        "pad_before": 0.08,
        "pad_after": 0.45,
    },
    # Chapter 6: Lined Notebook Code & Tutor Ghost Overlay
    {
        "scene": "notebook_tutor",
        "beat_in_scene": 0,
        "caption": "Don't want a takeover? Ask it to guide you instead.",
        "tts": "Don't want a takeover? Ask it to guide you instead.",
        "sfx": ["scribble"],
        "pad_before": 0.20,
        "pad_after": 0.18,
    },
    {
        "scene": "notebook_tutor",
        "beat_in_scene": 1,
        "caption": "A click-through overlay draws glowing boxes and arrows right over your apps.",
        "tts": "A click-through overlay draws glowing boxes and arrows right over your apps.",
        "sfx": ["pop"],
        "pad_before": 0.08,
        "pad_after": 0.18,
    },
    {
        "scene": "notebook_tutor",
        "beat_in_scene": 2,
        "caption": "And it hides itself from screenshots, so the AI never sees its own ink.",
        "tts": "And it hides itself from screenshots, so the AI never sees its own ink.",
        "sfx": ["shutter", "stamp"],
        "pad_before": 0.08,
        "pad_after": 0.48,
    },
    # Chapter 7: Red Theater Curtains — Dry-Run & Human Takeover
    {
        "scene": "curtain_safety",
        "beat_in_scene": 0,
        "caption": "Before touching real apps, rehearse safely in dry-run mode.",
        "tts": "Before touching real apps, rehearse safely in dry-run mode.",
        "sfx": ["curtain"],
        "pad_before": 0.35,
        "pad_after": 0.20,
    },
    {
        "scene": "curtain_safety",
        "beat_in_scene": 1,
        "caption": "Move your mouse to reclaim control, or double-tap Escape to stop cold.",
        "tts": "Move your mouse to reclaim control, or double-tap Escape to stop cold.",
        "sfx": ["stamp"],
        "pad_before": 0.08,
        "pad_after": 0.48,
    },
    # Chapter 8: Multi-Model Hub + Honest Tool + Open-Source Finale
    {
        "scene": "hub_honest",
        "beat_in_scene": 0,
        "caption": "Plug in Gemini Live, OpenAI Realtime, or local models via Ollama and UI-TARS.",
        "tts": "Plug in Gemini Live, OpenAI Realtime, or local models via Ollama and UI-TARS.",
        "sfx": ["bubbles", "pop"],
        "pad_before": 0.25,
        "pad_after": 0.22,
    },
    {
        "scene": "hub_honest",
        "beat_in_scene": 1,
        "caption": "To be clear, it's a hackable 1,960-line codebase—not bloated enterprise software.",
        "tts": "To be clear, it's a hackable nineteen-hundred-line codebase, not bloated enterprise software.",
        "sfx": ["stamp"],
        "pad_before": 0.10,
        "pad_after": 0.45,
    },
    {
        "scene": "finale",
        "beat_in_scene": 0,
        "caption": "Nano-Skydive is free and open source. Try the demo today.",
        "tts": "Nano-Skydive is free and open source. Try the demo today!",
        "sfx": ["burst", "ding"],
        "pad_before": 0.28,
        "pad_after": 1.45,
    },
]


async def synth_beats(ffmpeg_exe: str) -> list[tuple[dict, np.ndarray]]:
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    out: list[tuple[dict, np.ndarray]] = []

    for idx, b in enumerate(BEATS):
        mp3_path = BUILD_DIR / f"en_beat_{idx:02d}.mp3"
        pcm_path = BUILD_DIR / f"en_beat_{idx:02d}.pcm"
        comm = edge_tts.Communicate(b["tts"], voice=VOICE, rate="+6%", pitch="+0Hz")
        await comm.save(str(mp3_path))
        subprocess.run(
            [
                ffmpeg_exe,
                "-y",
                "-i",
                str(mp3_path),
                "-f",
                "s16le",
                "-acodec",
                "pcm_s16le",
                "-ac",
                "1",
                "-ar",
                str(SR),
                str(pcm_path),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        samples = np.fromfile(pcm_path, dtype=np.int16).astype(np.float32) / 32768.0
        active = np.where(np.abs(samples) > 0.012)[0]
        if len(active) > 100:
            s0 = max(0, int(active[0]) - int(0.03 * SR))
            s1 = min(len(samples), int(active[-1]) + int(0.06 * SR))
            samples = samples[s0:s1]
        out.append((b, samples))
    return out


def make_storybook_bed_and_foley(total_samples: int, timeline: list[dict]) -> tuple[np.ndarray, np.ndarray]:
    """Warm, quirky marimba/pizzicato indie explainer groove + crisp cartoon foley SFX."""
    left = np.zeros(total_samples, dtype=np.float32)
    right = np.zeros(total_samples, dtype=np.float32)

    bpm = 112.0
    beat_sec = 60.0 / bpm
    eighth_sec = beat_sec / 2.0
    step_samples = int(eighth_sec * SR)
    total_steps = int(math.ceil(total_samples / max(1, step_samples)))

    # Cheerful major progression: C -> G -> Am -> F (classic warm explainer palette)
    prog = [
        (130.81, [261.63, 329.63, 392.00, 523.25]),  # C
        (98.00, [246.94, 293.66, 392.00, 493.88]),   # G
        (110.00, [220.00, 261.63, 329.63, 440.00]),  # Am
        (87.31, [174.61, 261.63, 349.23, 440.00]),   # F
    ]
    pattern = [0, 2, 1, 3, 0, 2, 3, 1]
    rng = np.random.default_rng(7)

    for s in range(total_steps):
        s0 = s * step_samples
        if s0 >= total_samples:
            break
        chord_idx = (s // 8) % len(prog)
        bass_f, notes = prog[chord_idx]

        # Warm wooden marimba pluck
        s1 = min(total_samples, s0 + int(0.28 * SR))
        lt = np.arange(s1 - s0, dtype=np.float32) / SR
        nf = notes[pattern[s % len(pattern)]]
        env = np.exp(-lt * 14.0) * (1.0 - np.exp(-lt * 320.0))
        marimba = (np.sin(2.0 * np.pi * nf * lt) + 0.18 * np.sin(2.0 * np.pi * nf * 4.0 * lt) * np.exp(-lt * 35.0)) * env * 0.055
        pan = 0.5 + 0.25 * math.sin(s * 0.9)
        left[s0:s1] += marimba * (1.0 - 0.4 * pan)
        right[s0:s1] += marimba * (0.6 + 0.4 * pan)

        # Gentle upright pizzicato bass on beats 0 and 4 of each bar
        if s % 4 == 0:
            b1 = min(total_samples, s0 + int(0.38 * SR))
            bt = np.arange(b1 - s0, dtype=np.float32) / SR
            b_env = np.exp(-bt * 8.5) * (1.0 - np.exp(-bt * 180.0))
            pizz = (np.sin(2.0 * np.pi * bass_f * bt) + 0.25 * np.sin(4.0 * np.pi * bass_f * bt)) * b_env * 0.075
            left[s0:b1] += pizz
            right[s0:b1] += pizz

        # Soft brush shaker on off-eighths
        if s % 2 == 1:
            h1 = min(total_samples, s0 + int(0.035 * SR))
            ht = np.arange(h1 - s0, dtype=np.float32) / SR
            shaker = np.diff(rng.normal(0.0, 1.0, h1 - s0).astype(np.float32), prepend=0.0) * np.exp(-ht * 110.0) * 0.014
            left[s0:h1] += shaker
            right[s0:h1] += shaker

    # Cartoon / Storybook Foley SFX
    fl = np.zeros(total_samples, dtype=np.float32)
    fr = np.zeros(total_samples, dtype=np.float32)

    def add_pop(at: float, pitch: float = 520.0, gain: float = 0.14) -> None:
        i0 = max(0, int(at * SR))
        i1 = min(total_samples, i0 + int(0.075 * SR))
        if i1 <= i0:
            return
        pt = np.arange(i1 - i0, dtype=np.float32) / SR
        f_curve = pitch * (0.55 + 0.9 * (pt / 0.075))
        sig = np.sin(2.0 * np.pi * np.cumsum(f_curve) / SR) * np.exp(-pt * 38.0) * gain
        fl[i0:i1] += sig
        fr[i0:i1] += sig

    def add_stamp(at: float) -> None:
        # Crisp rubber-stamp paper thud!
        i0 = max(0, int(at * SR))
        i1 = min(total_samples, i0 + int(0.16 * SR))
        if i1 <= i0:
            return
        st = np.arange(i1 - i0, dtype=np.float32) / SR
        f_drop = 62.0 + 140.0 * np.exp(-st * 45.0)
        thud = np.sin(2.0 * np.pi * np.cumsum(f_drop) / SR) * np.exp(-st * 22.0) * 0.20
        snap = rng.normal(0.0, 1.0, i1 - i0).astype(np.float32) * np.exp(-st * 95.0) * 0.07
        fl[i0:i1] += thud + snap
        fr[i0:i1] += thud + snap

    def add_ding(at: float) -> None:
        i0 = max(0, int(at * SR))
        i1 = min(total_samples, i0 + int(0.42 * SR))
        if i1 <= i0:
            return
        dt = np.arange(i1 - i0, dtype=np.float32) / SR
        bell = (np.sin(2.0 * np.pi * 1318.5 * dt) + 0.5 * np.sin(2.0 * np.pi * 1975.5 * dt)) * np.exp(-dt * 9.0) * 0.11
        fl[i0:i1] += bell
        fr[i0:i1] += bell

    def add_bubbles(at: float) -> None:
        for k in range(5):
            add_pop(at + k * 0.045, pitch=420.0 + k * 110.0, gain=0.09)

    def add_burst(at: float) -> None:
        add_stamp(at)
        add_pop(at + 0.04, pitch=660.0, gain=0.13)
        add_ding(at + 0.08)

    def add_shutter(at: float) -> None:
        for off in (0.0, 0.045):
            i0 = max(0, int((at + off) * SR))
            i1 = min(total_samples, i0 + int(0.03 * SR))
            if i1 > i0:
                ct = np.arange(i1 - i0, dtype=np.float32) / SR
                clk = rng.normal(0.0, 1.0, i1 - i0).astype(np.float32) * np.exp(-ct * 130.0) * 0.12
                fl[i0:i1] += clk
                fr[i0:i1] += clk

    def add_curtain(at: float) -> None:
        i0 = max(0, int(at * SR))
        i1 = min(total_samples, i0 + int(0.45 * SR))
        if i1 <= i0:
            return
        ct = np.arange(i1 - i0, dtype=np.float32) / SR
        raw = rng.normal(0.0, 1.0, i1 - i0).astype(np.float32)
        sw = np.convolve(raw, np.ones(16, dtype=np.float32) / 16.0, mode="same") * np.sin(np.pi * ct / 0.45) * 0.12
        fl[i0:i1] += sw
        fr[i0:i1] += sw

    def add_scribble(at: float) -> None:
        for k in range(6):
            i0 = max(0, int((at + 0.25 + k * 0.09) * SR))
            i1 = min(total_samples, i0 + int(0.04 * SR))
            if i1 > i0:
                ct = np.arange(i1 - i0, dtype=np.float32) / SR
                scr = np.diff(rng.normal(0.0, 1.0, i1 - i0).astype(np.float32), prepend=0.0) * np.exp(-ct * 80.0) * 0.06
                fl[i0:i1] += scr
                fr[i0:i1] += scr

    for b in timeline:
        st = b["start"]
        mid = b["voice_start"] + (b["voice_end"] - b["voice_start"]) * 0.62
        for tag in b["sfx"]:
            if tag == "pop":
                add_pop(st + 0.12)
            elif tag == "stamp":
                add_stamp(mid)
            elif tag == "ding":
                add_ding(mid + 0.1)
            elif tag == "bubbles":
                add_bubbles(st)
            elif tag == "burst":
                add_burst(st + 0.15)
            elif tag == "shutter":
                add_shutter(st + 0.55)
            elif tag == "curtain":
                add_curtain(st)
            elif tag == "scribble":
                add_scribble(st)

    t = np.arange(total_samples, dtype=np.float32) / SR
    fade = np.clip(t / 0.4, 0.0, 1.0) * np.clip((total_samples / SR - t) / 1.1, 0.0, 1.0)
    return np.stack([left * fade, right * fade], axis=1), np.stack([fl, fr], axis=1)


async def main() -> None:
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    beat_clips = await synth_beats(ffmpeg_exe)

    timeline: list[dict] = []
    chunks: list[np.ndarray] = []
    cursor = 0

    for idx, (b, v_pcm) in enumerate(beat_clips):
        pre = np.zeros(int(b["pad_before"] * SR), dtype=np.float32)
        post = np.zeros(int(b["pad_after"] * SR), dtype=np.float32)
        seg = np.concatenate([pre, v_pcm, post])

        start_s = cursor / SR
        v_start_s = (cursor + len(pre)) / SR
        v_end_s = (cursor + len(pre) + len(v_pcm)) / SR
        cursor += len(seg)
        end_s = cursor / SR

        timeline.append(
            {
                "index": idx,
                "scene": b["scene"],
                "beat_in_scene": b["beat_in_scene"],
                "caption": b["caption"],
                "sfx": b["sfx"],
                "start": round(start_s, 4),
                "voice_start": round(v_start_s, 4),
                "voice_end": round(v_end_s, 4),
                "end": round(end_s, 4),
                "duration": round(end_s - start_s, 4),
            }
        )
        chunks.append(seg)

    voice = np.concatenate(chunks)
    peak = float(np.max(np.abs(voice))) or 1.0
    voice = (voice / peak) * 0.88

    total_samples = len(voice)
    bed, foley = make_storybook_bed_and_foley(total_samples, timeline)

    win = int(0.08 * SR)
    env = np.convolve(np.abs(voice), np.ones(win, dtype=np.float32) / win, mode="same")
    duck = 1.0 - 0.52 * np.clip(env * 4.5, 0.0, 1.0)

    master = np.zeros((total_samples, 2), dtype=np.float32)
    master[:, 0] = voice + bed[:, 0] * duck + foley[:, 0]
    master[:, 1] = voice + bed[:, 1] * duck + foley[:, 1]
    master = np.tanh(master * 1.06) * 0.93

    pcm16 = (np.clip(master, -1.0, 1.0) * 32767.0).astype(np.int16)
    wav_path = BUILD_DIR / "master_audio.wav"
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(pcm16.tobytes())

    # Group scene time spans for easy scene progress calculation
    scene_spans: dict[str, dict] = {}
    for b in timeline:
        sc = b["scene"]
        if sc not in scene_spans:
            scene_spans[sc] = {"start": b["start"], "end": b["end"], "beats": []}
        scene_spans[sc]["end"] = b["end"]
        scene_spans[sc]["beats"].append(b)

    meta = {
        "total_duration": round(total_samples / SR, 4),
        "sample_rate": SR,
        "wav_path": str(wav_path),
        "beats": timeline,
        "scenes": scene_spans,
    }
    (BUILD_DIR / "timeline.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Total duration: {meta['total_duration']}s across {len(timeline)} English beats")


if __name__ == "__main__":
    asyncio.run(main())
