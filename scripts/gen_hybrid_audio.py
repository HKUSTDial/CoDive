"""Synthesize 2-voice (Human + AI) dialogue with real mid-word barge-in cutoff + marimba bed + foley."""

from __future__ import annotations

import asyncio
import json
import math
import shutil
import subprocess
import wave
from pathlib import Path

import edge_tts
import imageio_ffmpeg
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
BUILD_DIR = ROOT / "assets" / "_build_audio"
ASSETS_DIR = ROOT / "assets"
USER_VOICE = "en-US-AndrewNeural"
AI_VOICE = "en-US-AvaNeural"
SR = 44100

# Dialogue & narrator beats across Intro -> Demo 1 (Act) -> Demo 2 (Teach) -> Demo 3 (Interrupt + Collab) -> Finale
SEGMENTS = [
    # ACT 1: Storybook Hook & 4 Collaboration Pillars
    {
        "scene": "intro_hook",
        "step": 0,
        "speaker": "NARRATOR",
        "caption": "Most desktop agents still work like batch scripts: give a prompt, wait, and hope it clicks right.",
        "tts": "Most desktop agents still work like batch scripts: give a prompt, wait, and hope it clicks right.",
        "sfx": ["pop"],
        "pad_before": 0.30,
        "pad_after": 0.22,
    },
    {
        "scene": "intro_hook",
        "step": 1,
        "speaker": "NARRATOR",
        "caption": "Nano-Skydive is different: talk to your computer, watch it work, and take control anytime.",
        "tts": "Nano-Skydive is different. Talk to your computer, watch it work, and take control anytime.",
        "sfx": ["burst", "ding"],
        "pad_before": 0.12,
        "pad_after": 0.22,
    },
    {
        "scene": "intro_pillars",
        "step": 0,
        "speaker": "NARRATOR",
        "caption": "Four real-time modes in one ~2,000-line Python kernel: Act, Teach, Work With Me, and Listen.",
        "tts": "Four real-time modes in one clean Python kernel: Act for me, Teach me, Work with me, and Listen to me.",
        "sfx": ["bubbles", "stamp"],
        "pad_before": 0.18,
        "pad_after": 0.40,
    },
    # ACT 2: LIVE DEMO 1 — Talk & Act (Spreadsheet Revenue Analysis & Chart)
    {
        "scene": "demo1_act",
        "step": 0,
        "speaker": "USER",
        "caption": '🎙️ User: "Hey Skydive, sum up Q1 to Q4 revenue in this sheet and plot a trend chart."',
        "tts": "Hey Skydive, sum up Q1 to Q4 revenue in this sheet, and plot a trend chart for me.",
        "sfx": ["pop"],
        "pad_before": 0.25,
        "pad_after": 0.12,
    },
    {
        "scene": "demo1_act",
        "step": 1,
        "speaker": "AI",
        "caption": '🔊 Skydive: "On it—streaming AutoSum across all five regions and inserting your Q1–Q4 trend chart."',
        "tts": "On it! Streaming AutoSum across all five regions, and inserting your Q1 to Q4 trend chart right now.",
        "sfx": ["click", "click", "ding"],
        "pad_before": 0.06,
        "pad_after": 0.45,
    },
    # ACT 3: LIVE DEMO 2 — Teach Me (Real-Time PivotTable Guidance, Zero Takeover)
    {
        "scene": "demo2_teach",
        "step": 0,
        "speaker": "USER",
        "caption": '🎙️ User: "Nice! Now teach me how to build a regional PivotTable myself—don\'t click for me."',
        "tts": "Nice! Now teach me how to build a regional PivotTable myself. Don't click for me.",
        "sfx": ["pop"],
        "pad_before": 0.22,
        "pad_after": 0.14,
    },
    {
        "scene": "demo2_teach",
        "step": 1,
        "speaker": "AI",
        "caption": '🔊 Skydive (Teach Mode): "First click PivotTable in the green box, then check Group by Region."',
        "tts": "Switching to Teach Mode! First, click PivotTable inside the glowing green box, then check Group by Region where the arrow points.",
        "sfx": ["ding", "pop"],
        "pad_before": 0.06,
        "pad_after": 0.48,
    },
    # ACT 4: LIVE DEMO 3 — Interrupt Anytime & Work With Me (Real Mid-Word Barge-In!)
    {
        "scene": "demo3_interrupt",
        "step": 0,
        "speaker": "USER",
        "caption": '🎙️ User: "Export that Line Chart report as a PDF."',
        "tts": "Export that Line Chart report as a PDF.",
        "sfx": ["pop"],
        "pad_before": 0.22,
        "pad_after": 0.10,
    },
    {
        "scene": "demo3_interrupt",
        "step": 1,
        "speaker": "AI_CUT",
        "caption": '🔊 Skydive: "Sure, exporting the Line Chart PDF to your default—"',
        "tts": "Sure, exporting the Line Chart PDF to your default workspace folder right now.",
        "truncate_ratio": 0.56,  # Cut off mid-sentence as user barges in!
        "sfx": ["click"],
        "pad_before": 0.05,
        "pad_after": 0.02,
    },
    {
        "scene": "demo3_interrupt",
        "step": 2,
        "speaker": "USER",
        "caption": '⚡ User (Barges In!): "Hold on! Switch it to a Bar Chart first, and let me pick the client folder!"',
        "tts": "Hold on! Switch it to a Bar Chart first, and let me pick the client folder!",
        "sfx": ["barge", "stamp"],
        "pad_before": 0.02,
        "pad_after": 0.10,
    },
    {
        "scene": "demo3_interrupt",
        "step": 3,
        "speaker": "AI",
        "caption": '🔊 Skydive: "Cancelled! Switched to Bar Chart and opened the folder picker—your turn to confirm."',
        "tts": "Cancelled! Switched to a Bar Chart and opened the folder picker. Your turn to choose the folder!",
        "sfx": ["click", "ding"],
        "pad_before": 0.06,
        "pad_after": 0.50,
    },
    # ACT 5: Storybook Finale & Benchmarks
    {
        "scene": "finale",
        "step": 0,
        "speaker": "NARRATOR",
        "caption": "Move your mouse anytime to pause, or double-tap Escape to stop cold. Free & MIT open source.",
        "tts": "Move your mouse anytime to pause, or double-tap Escape to stop cold. Nano-Skydive is free and open source on GitHub!",
        "sfx": ["bubbles", "burst", "ding"],
        "pad_before": 0.25,
        "pad_after": 1.35,
    },
]


async def synth_segments(ffmpeg_exe: str) -> list[tuple[dict, np.ndarray]]:
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    # Preserve pure concept video if not already backed up
    orig_mp4 = ASSETS_DIR / "nano-skydive-promo.mp4"
    concept_mp4 = ASSETS_DIR / "nano-skydive-concept.mp4"
    if orig_mp4.exists() and not concept_mp4.exists():
        shutil.copy2(orig_mp4, concept_mp4)

    out: list[tuple[dict, np.ndarray]] = []
    for idx, seg in enumerate(SEGMENTS):
        mp3_p = BUILD_DIR / f"hyb_{idx:02d}.mp3"
        pcm_p = BUILD_DIR / f"hyb_{idx:02d}.pcm"
        spk = seg["speaker"]
        voice = AI_VOICE if spk.startswith("AI") else USER_VOICE
        rate = "+9%" if spk == "USER" else "+6%"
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

        # Real mid-word barge-in cutoff!
        if "truncate_ratio" in seg:
            cut_n = int(len(pcm) * float(seg["truncate_ratio"]))
            pcm = pcm[:cut_n]
            # 12ms micro-fade to avoid harsh digital pop at exact cut instant
            fade_n = min(len(pcm), int(0.012 * SR))
            if fade_n > 0:
                pcm[-fade_n:] *= np.linspace(1.0, 0.0, fade_n, dtype=np.float32)

        out.append((seg, pcm))
    return out


def make_bed_and_sfx(total_samples: int, timeline: list[dict]) -> tuple[np.ndarray, np.ndarray]:
    left = np.zeros(total_samples, dtype=np.float32)
    right = np.zeros(total_samples, dtype=np.float32)
    bpm = 116.0
    eighth_s = (60.0 / bpm) / 2.0
    step_n = int(eighth_s * SR)
    steps = int(math.ceil(total_samples / max(1, step_n)))

    prog = [
        (130.81, [261.63, 329.63, 392.00, 523.25]),
        (98.00, [246.94, 293.66, 392.00, 493.88]),
        (110.00, [220.00, 261.63, 329.63, 440.00]),
        (87.31, [174.61, 261.63, 349.23, 440.00]),
    ]
    pat = [0, 2, 1, 3, 0, 2, 3, 1]
    rng = np.random.default_rng(19)

    for s in range(steps):
        s0 = s * step_n
        if s0 >= total_samples:
            break
        bass_f, notes = prog[(s // 8) % len(prog)]
        s1 = min(total_samples, s0 + int(0.26 * SR))
        lt = np.arange(s1 - s0, dtype=np.float32) / SR
        nf = notes[pat[s % len(pat)]]
        env = np.exp(-lt * 14.5) * (1.0 - np.exp(-lt * 300.0))
        mar = (np.sin(2 * np.pi * nf * lt) + 0.16 * np.sin(8 * np.pi * nf * lt) * np.exp(-lt * 35.0)) * env * 0.052
        pan = 0.5 + 0.25 * math.sin(s * 0.8)
        left[s0:s1] += mar * (1.0 - 0.4 * pan)
        right[s0:s1] += mar * (0.6 + 0.4 * pan)

        if s % 4 == 0:
            b1 = min(total_samples, s0 + int(0.36 * SR))
            bt = np.arange(b1 - s0, dtype=np.float32) / SR
            pizz = np.sin(2 * np.pi * bass_f * bt) * np.exp(-bt * 8.5) * 0.07
            left[s0:b1] += pizz
            right[s0:b1] += pizz

    fl = np.zeros(total_samples, dtype=np.float32)
    fr = np.zeros(total_samples, dtype=np.float32)

    def add_pop(at: float, pitch: float = 540.0, gain: float = 0.13) -> None:
        i0, i1 = max(0, int(at * SR)), min(total_samples, int((at + 0.07) * SR))
        if i1 > i0:
            pt = np.arange(i1 - i0, dtype=np.float32) / SR
            fc = pitch * (0.55 + 0.9 * (pt / 0.07))
            sig = np.sin(2 * np.pi * np.cumsum(fc) / SR) * np.exp(-pt * 40.0) * gain
            fl[i0:i1] += sig; fr[i0:i1] += sig

    def add_click(at: float) -> None:
        for off in (0.0, 0.032):
            i0, i1 = max(0, int((at + off) * SR)), min(total_samples, int((at + off + 0.018) * SR))
            if i1 > i0:
                ct = np.arange(i1 - i0, dtype=np.float32) / SR
                sig = (np.sin(2 * np.pi * 1800 * ct) + rng.normal(0, 0.4, i1 - i0).astype(np.float32)) * np.exp(-ct * 180.0) * 0.11
                fl[i0:i1] += sig; fr[i0:i1] += sig

    def add_stamp(at: float) -> None:
        i0, i1 = max(0, int(at * SR)), min(total_samples, int((at + 0.15) * SR))
        if i1 > i0:
            st = np.arange(i1 - i0, dtype=np.float32) / SR
            fd = 60.0 + 135.0 * np.exp(-st * 45.0)
            sig = np.sin(2 * np.pi * np.cumsum(fd) / SR) * np.exp(-st * 22.0) * 0.19
            fl[i0:i1] += sig; fr[i0:i1] += sig

    def add_ding(at: float) -> None:
        i0, i1 = max(0, int(at * SR)), min(total_samples, int((at + 0.38) * SR))
        if i1 > i0:
            dt = np.arange(i1 - i0, dtype=np.float32) / SR
            sig = (np.sin(2 * np.pi * 1318.5 * dt) + 0.5 * np.sin(2 * np.pi * 1975.5 * dt)) * np.exp(-dt * 9.5) * 0.11
            fl[i0:i1] += sig; fr[i0:i1] += sig

    def add_barge(at: float) -> None:
        # Crisp electric interrupt double-blip right at barge-in instant!
        add_pop(at, pitch=980.0, gain=0.16)
        add_pop(at + 0.055, pitch=1420.0, gain=0.15)

    for seg in timeline:
        st = seg["start"]
        mid = seg["voice_start"] + (seg["voice_end"] - seg["voice_start"]) * 0.55
        for tag in seg["sfx"]:
            if tag == "pop": add_pop(st + 0.10)
            elif tag == "click": add_click(mid)
            elif tag == "stamp": add_stamp(mid)
            elif tag == "ding": add_ding(seg["voice_end"] - 0.15)
            elif tag == "barge": add_barge(st)
            elif tag == "bubbles":
                for k in range(5): add_pop(st + k * 0.042, 430.0 + k * 105.0, 0.085)
            elif tag == "burst":
                add_stamp(st + 0.1); add_ding(st + 0.18)

    t = np.arange(total_samples, dtype=np.float32) / SR
    fade = np.clip(t / 0.4, 0.0, 1.0) * np.clip((total_samples / SR - t) / 1.1, 0.0, 1.0)
    return np.stack([left * fade, right * fade], axis=1), np.stack([fl, fr], axis=1)


async def main() -> None:
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    clips = await synth_segments(ff)

    timeline: list[dict] = []
    chunks: list[np.ndarray] = []
    cur = 0
    for idx, (seg, pcm) in enumerate(clips):
        pre = np.zeros(int(seg["pad_before"] * SR), dtype=np.float32)
        post = np.zeros(int(seg["pad_after"] * SR), dtype=np.float32)
        full = np.concatenate([pre, pcm, post])
        s_sec = cur / SR
        vs_sec = (cur + len(pre)) / SR
        ve_sec = (cur + len(pre) + len(pcm)) / SR
        cur += len(full)
        e_sec = cur / SR
        timeline.append({
            "index": idx,
            "scene": seg["scene"],
            "step": seg["step"],
            "speaker": seg["speaker"],
            "caption": seg["caption"],
            "sfx": seg["sfx"],
            "start": round(s_sec, 4),
            "voice_start": round(vs_sec, 4),
            "voice_end": round(ve_sec, 4),
            "end": round(e_sec, 4),
            "duration": round(e_sec - s_sec, 4),
        })
        chunks.append(full)

    voice = np.concatenate(chunks)
    voice = (voice / (float(np.max(np.abs(voice))) or 1.0)) * 0.88
    bed, foley = make_bed_and_sfx(len(voice), timeline)

    win = int(0.08 * SR)
    env = np.convolve(np.abs(voice), np.ones(win, dtype=np.float32) / win, mode="same")
    duck = 1.0 - 0.54 * np.clip(env * 4.5, 0.0, 1.0)

    master = np.zeros((len(voice), 2), dtype=np.float32)
    master[:, 0] = voice + bed[:, 0] * duck + foley[:, 0]
    master[:, 1] = voice + bed[:, 1] * duck + foley[:, 1]
    master = np.tanh(master * 1.06) * 0.93
    pcm16 = (np.clip(master, -1.0, 1.0) * 32767.0).astype(np.int16)

    wav_p = BUILD_DIR / "hybrid_audio.wav"
    with wave.open(str(wav_p), "wb") as wf:
        wf.setnchannels(2); wf.setsampwidth(2); wf.setframerate(SR)
        wf.writeframes(pcm16.tobytes())

    scenes: dict[str, dict] = {}
    for b in timeline:
        sc = b["scene"]
        if sc not in scenes:
            scenes[sc] = {"start": b["start"], "end": b["end"], "beats": []}
        scenes[sc]["end"] = b["end"]
        scenes[sc]["beats"].append(b)

    meta = {"total_duration": round(len(voice) / SR, 4), "sample_rate": SR, "wav_path": str(wav_p), "beats": timeline, "scenes": scenes}
    (BUILD_DIR / "hybrid_timeline.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Hybrid 2-voice audio ready: {meta['total_duration']}s across {len(timeline)} segments")


if __name__ == "__main__":
    asyncio.run(main())
