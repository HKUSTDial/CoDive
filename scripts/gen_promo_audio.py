"""Synthesize neural TTS voiceover + procedural startup synthwave BGM + MG sound effects."""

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
VOICE = "zh-CN-YunxiNeural"
SR = 44100

SCENES = [
    {
        "id": "hook",
        "title": "THE <2,000 LOC CHALLENGE",
        "subtitle": "OpenAI Skydive 惊艳了所有人，但它是闭源黑盒。如果用不到两千行纯 Python，亲手复刻它呢？",
        "tts": "OpenAI 刚刚发布的 Skydive 惊艳了所有人，但它是闭源的，还绑死高价订阅。如果，用不到两千行纯 Python，就能亲手复刻它呢？",
        "pad_before": 0.35,
        "pad_after": 0.55,
    },
    {
        "id": "duplex",
        "title": "FULL-DUPLEX VOICE & DIFF STREAM",
        "subtitle": "全双工实时语音，5ms 极速打断；高 DPI 帧差视觉流，静止画面零冗余上传。",
        "tts": "认识一下 Nano Skydive！全双工实时语音，随时插话打断，五毫秒极速响应；配合高 DPI 帧差视觉流，静止画面零冗余上传。",
        "pad_before": 0.20,
        "pad_after": 0.50,
    },
    {
        "id": "dual_brain",
        "title": "SYSTEM 1 + SYSTEM 2 DUAL BRAIN",
        "subtitle": "快慢双脑协同：System 1 实时听聊理解意图，System 2 高清准脑像素级锁定微小按钮。",
        "tts": "独创快慢双脑架构：System 1 实时大脑负责边听边聊、理解意图；System 2 高清视觉准脑，瞬间锁定微小按钮，彻底告别点偏！",
        "pad_before": 0.20,
        "pad_after": 0.50,
    },
    {
        "id": "tutor_hud",
        "title": "CLICK-THROUGH TUTOR HUD",
        "subtitle": "原生鼠标穿透透明层：呼吸灯边框、高亮框选与动态箭头指引，并对 AI 截图自动隐身。",
        "tts": "它不只是代劳，更是你的屏幕导师。原生鼠标穿透透明层，支持呼吸灯边框、高亮框选与动态箭头指引，还能对 AI 截图自动隐身。",
        "pad_before": 0.20,
        "pad_after": 0.50,
    },
    {
        "id": "safety_code",
        "title": "HUMAN-IN-THE-LOOP & ZERO BLACKBOX",
        "subtitle": "物理鼠标一动立刻让权，双击 Esc 瞬间急停。8 个模块共 1,960 行，半小时彻底读懂。",
        "tts": "安全感同样拉满：物理鼠标一动，AI 立刻让权；双击 Escape 瞬间急停。八个核心模块，零黑盒代码，半小时就能彻底读懂。",
        "pad_before": 0.20,
        "pad_after": 0.50,
    },
    {
        "id": "finale",
        "title": "OPEN SOURCE ON GITHUB NOW",
        "subtitle": "Nano-Skydive 现已开源 · 一行命令即刻起飞，让你的桌面听懂每一句话。",
        "tts": "Nano Skydive，现已在 GitHub 全面开源。一行命令即刻起飞，让你的桌面，从此听懂你说的每一句话！",
        "pad_before": 0.20,
        "pad_after": 1.35,
    },
]


async def synth_tts_clips(ffmpeg_exe: str) -> list[tuple[dict, np.ndarray]]:
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    results: list[tuple[dict, np.ndarray]] = []

    for idx, sc in enumerate(SCENES):
        mp3_path = BUILD_DIR / f"scene_{idx:02d}.mp3"
        pcm_path = BUILD_DIR / f"scene_{idx:02d}.pcm"
        comm = edge_tts.Communicate(sc["tts"], voice=VOICE, rate="+8%", pitch="+2Hz")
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
        # Trim leading/trailing near-silence for tight startup pacing
        active = np.where(np.abs(samples) > 0.012)[0]
        if len(active) > 100:
            start = max(0, int(active[0]) - int(0.04 * SR))
            end = min(len(samples), int(active[-1]) + int(0.08 * SR))
            samples = samples[start:end]
        results.append((sc, samples))
    return results


def make_bgm_and_sfx(total_samples: int, timeline: list[dict]) -> tuple[np.ndarray, np.ndarray]:
    """Synthesize a stereo 124-BPM startup electronic synthwave track + frame-accurate MG SFX."""
    t = np.arange(total_samples, dtype=np.float32) / SR
    left = np.zeros(total_samples, dtype=np.float32)
    right = np.zeros(total_samples, dtype=np.float32)

    bpm = 124.0
    beat_sec = 60.0 / bpm
    step_sec = beat_sec / 4.0  # 16th-note arpeggiator

    # Chord progression: Am9 -> Fmaj7 -> Cmaj7 -> G6 (classic optimistic tech launch vibe)
    chords = [
        (55.00, [220.00, 261.63, 329.63, 392.00, 493.88]),  # Am9
        (43.65, [174.61, 220.00, 261.63, 329.63, 440.00]),  # Fmaj7
        (65.41, [196.00, 261.63, 329.63, 392.00, 493.88]),  # Cmaj7
        (49.00, [196.00, 246.94, 293.66, 392.00, 440.00]),  # G6
    ]
    bar_sec = beat_sec * 4.0

    # 1. Warm analog sub-bass + sidechained eighth-note pulse
    bar_idx = (np.floor(t / bar_sec).astype(np.int32)) % len(chords)
    bass_freqs = np.array([chords[i][0] for i in range(len(chords))], dtype=np.float32)[bar_idx]
    phase_bass = 2.0 * np.pi * np.cumsum(bass_freqs) / SR
    beat_phase = (t % beat_sec) / beat_sec
    sidechain = 0.35 + 0.65 * np.clip(beat_phase * 2.2, 0.0, 1.0)
    bass_wave = (0.68 * np.sin(phase_bass) + 0.22 * np.tanh(2.2 * np.sin(phase_bass * 2.0))) * sidechain * 0.20
    left += bass_wave
    right += bass_wave

    # 2. Lush stereo detuned synth pad
    for voice_i in range(3):
        pad_freqs = np.array([chords[i][1][voice_i] for i in range(len(chords))], dtype=np.float32)[bar_idx]
        ph_l = 2.0 * np.pi * np.cumsum(pad_freqs * (1.0 - 0.0025 * (voice_i + 1))) / SR
        ph_r = 2.0 * np.pi * np.cumsum(pad_freqs * (1.0 + 0.0025 * (voice_i + 1))) / SR
        left += 0.045 * np.sin(ph_l) * sidechain
        right += 0.045 * np.sin(ph_r) * sidechain

    # 3. Crisp 16th-note pluck arpeggio with stereo pan
    total_steps = int(math.ceil((total_samples / SR) / step_sec))
    arp_pattern = [0, 1, 2, 4, 3, 2, 1, 3]
    step_len = int(step_sec * SR)
    for s in range(total_steps):
        s0 = s * step_len
        if s0 >= total_samples:
            break
        s1 = min(total_samples, s0 + int(step_len * 1.6))
        n = s1 - s0
        local_t = np.arange(n, dtype=np.float32) / SR
        c_idx = int((s * step_sec) / bar_sec) % len(chords)
        note_freq = chords[c_idx][1][arp_pattern[s % len(arp_pattern)]] * (2.0 if s % 16 == 15 else 1.0)
        env = np.exp(-local_t * 15.0) * (1.0 - np.exp(-local_t * 220.0))
        pluck = (np.sin(2.0 * np.pi * note_freq * local_t) + 0.35 * np.sin(4.0 * np.pi * note_freq * local_t)) * env * 0.085
        pan = 0.5 + 0.35 * math.sin(s * 0.7)
        left[s0:s1] += pluck * (1.0 - pan * 0.5)
        right[s0:s1] += pluck * (0.5 + pan * 0.5)

    # 4. Electronic kick + crisp hi-hat groove
    total_beats = int((total_samples / SR) / beat_sec)
    rng = np.random.default_rng(42)
    for b in range(total_beats):
        b0 = int(b * beat_sec * SR)
        # Soft punchy tech kick
        k_len = min(int(0.16 * SR), total_samples - b0)
        if k_len > 0:
            kt = np.arange(k_len, dtype=np.float32) / SR
            k_freq = 46.0 + 110.0 * np.exp(-kt * 38.0)
            k_phase = 2.0 * np.pi * np.cumsum(k_freq) / SR
            kick = np.sin(k_phase) * np.exp(-kt * 16.0) * 0.22
            left[b0 : b0 + k_len] += kick
            right[b0 : b0 + k_len] += kick
        # Off-beat crisp hat
        h0 = b0 + int(0.5 * beat_sec * SR)
        h_len = min(int(0.045 * SR), total_samples - h0)
        if h_len > 0:
            ht = np.arange(h_len, dtype=np.float32) / SR
            noise = rng.normal(0.0, 1.0, h_len).astype(np.float32)
            # Simple high-pass difference filter
            hp = np.diff(noise, prepend=0.0)
            hat = hp * np.exp(-ht * 90.0) * 0.045
            left[h0 : h0 + h_len] += hat * 0.9
            right[h0 : h0 + h_len] += hat * 1.1

    # 5. Scene-transition MG Sound Effects (Whoosh + Sub Impact + Tech Chimes)
    sfx_l = np.zeros(total_samples, dtype=np.float32)
    sfx_r = np.zeros(total_samples, dtype=np.float32)

    def add_whoosh_impact(at_sec: float, intensity: float = 1.0) -> None:
        center = int(at_sec * SR)
        w0 = max(0, center - int(0.18 * SR))
        w1 = min(total_samples, center + int(0.32 * SR))
        if w1 <= w0:
            return
        wt = (np.arange(w1 - w0, dtype=np.float32) - (center - w0)) / SR
        # Filtered noise whoosh + sub drop
        n_raw = rng.normal(0.0, 1.0, w1 - w0).astype(np.float32)
        smooth = np.convolve(n_raw, np.ones(12, dtype=np.float32) / 12.0, mode="same")
        env = np.exp(-((wt / 0.11) ** 2))
        pan_curve = np.clip(0.5 + wt * 2.0, 0.1, 0.9)
        sfx_l[w0:w1] += smooth * env * (1.0 - pan_curve) * 0.22 * intensity
        sfx_r[w0:w1] += smooth * env * pan_curve * 0.22 * intensity

        # Sub impact boom starting at center
        i1 = min(total_samples, center + int(0.42 * SR))
        if i1 > center:
            it = np.arange(i1 - center, dtype=np.float32) / SR
            f_drop = 38.0 + 95.0 * np.exp(-it * 20.0)
            boom = np.sin(2.0 * np.pi * np.cumsum(f_drop) / SR) * np.exp(-it * 8.5) * 0.26 * intensity
            sfx_l[center:i1] += boom
            sfx_r[center:i1] += boom

    def add_chime(at_sec: float, freqs: list[float], dur: float = 0.28, gain: float = 0.12) -> None:
        c0 = int(at_sec * SR)
        c1 = min(total_samples, c0 + int(dur * SR))
        if c1 <= c0:
            return
        ct = np.arange(c1 - c0, dtype=np.float32) / SR
        sig = np.zeros_like(ct)
        for f in freqs:
            sig += np.sin(2.0 * np.pi * f * ct) * np.exp(-ct * 12.0)
        sig *= (1.0 - np.exp(-ct * 250.0)) * (gain / max(1, len(freqs)))
        sfx_l[c0:c1] += sig
        sfx_r[c0:c1] += sig * 0.95

    for idx, sc in enumerate(timeline):
        add_whoosh_impact(sc["start"], intensity=1.1 if idx in (0, 5) else 0.85)
        mid = sc["start"] + (sc["end"] - sc["start"]) * 0.52
        if sc["id"] == "hook":
            # Odometer digital ticks as 1,960 LOC counts up
            for k in range(12):
                add_chime(sc["start"] + 3.8 + k * 0.065, [1320.0 + k * 70.0], dur=0.05, gain=0.06)
            add_chime(sc["start"] + 4.65, [880.0, 1318.5, 1760.0], dur=0.35, gain=0.14)
        elif sc["id"] == "duplex":
            # Barge-in lightning ping
            add_chime(mid, [1046.5, 1567.98], dur=0.25, gain=0.13)
        elif sc["id"] == "dual_brain":
            # System-2 Grounder radar lock-on double-ping
            add_chime(mid + 0.3, [1174.66], dur=0.12, gain=0.12)
            add_chime(mid + 0.44, [1760.0, 2349.32], dur=0.30, gain=0.14)
        elif sc["id"] == "tutor_hud":
            # Soft glass UI shimmer
            add_chime(mid, [659.25, 987.77, 1318.5], dur=0.40, gain=0.12)
        elif sc["id"] == "safety_code":
            # Double-Esc alert chime
            add_chime(sc["start"] + 2.9, [783.99], dur=0.10, gain=0.13)
            add_chime(sc["start"] + 3.05, [587.33, 1174.66], dur=0.24, gain=0.14)
        elif sc["id"] == "finale":
            # Final triumphant major chord shimmer
            add_chime(sc["end"] - 1.5, [523.25, 659.25, 783.99, 1046.5], dur=1.2, gain=0.16)

    # Smooth fade-in and fade-out on BGM
    fade_in = np.clip(t / 0.6, 0.0, 1.0)
    fade_out = np.clip((total_samples / SR - t) / 1.1, 0.0, 1.0)
    bgm_stereo = np.stack([left * fade_in * fade_out, right * fade_in * fade_out], axis=1)
    sfx_stereo = np.stack([sfx_l, sfx_r], axis=1)
    return bgm_stereo, sfx_stereo


async def build_master_audio() -> None:
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    clips = await synth_tts_clips(ffmpeg_exe)

    timeline: list[dict] = []
    voice_chunks: list[np.ndarray] = []
    cursor_samples = 0

    for sc, v_samples in clips:
        pre = np.zeros(int(sc["pad_before"] * SR), dtype=np.float32)
        post = np.zeros(int(sc["pad_after"] * SR), dtype=np.float32)
        seg = np.concatenate([pre, v_samples, post])

        start_sec = cursor_samples / SR
        voice_start_sec = (cursor_samples + len(pre)) / SR
        voice_end_sec = (cursor_samples + len(pre) + len(v_samples)) / SR
        cursor_samples += len(seg)
        end_sec = cursor_samples / SR

        timeline.append(
            {
                "id": sc["id"],
                "title": sc["title"],
                "subtitle": sc["subtitle"],
                "start": round(start_sec, 4),
                "voice_start": round(voice_start_sec, 4),
                "voice_end": round(voice_end_sec, 4),
                "end": round(end_sec, 4),
                "duration": round(end_sec - start_sec, 4),
            }
        )
        voice_chunks.append(seg)

    voice_mono = np.concatenate(voice_chunks)
    # Normalize voice peak cleanly
    v_peak = float(np.max(np.abs(voice_mono))) or 1.0
    voice_mono = (voice_mono / v_peak) * 0.88

    total_samples = len(voice_mono)
    bgm_stereo, sfx_stereo = make_bgm_and_sfx(total_samples, timeline)

    # Smooth voice envelope follower for sidechain ducking of BGM
    win = int(0.08 * SR)
    env = np.convolve(np.abs(voice_mono), np.ones(win, dtype=np.float32) / win, mode="same")
    duck = 1.0 - 0.56 * np.clip(env * 4.2, 0.0, 1.0)

    master = np.zeros((total_samples, 2), dtype=np.float32)
    master[:, 0] = voice_mono + bgm_stereo[:, 0] * duck + sfx_stereo[:, 0]
    master[:, 1] = voice_mono + bgm_stereo[:, 1] * duck + sfx_stereo[:, 1]

    # Soft limiter so zero clipping occurs
    master = np.tanh(master * 1.08) * 0.92
    pcm16 = (np.clip(master, -1.0, 1.0) * 32767.0).astype(np.int16)

    wav_path = BUILD_DIR / "master_audio.wav"
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(pcm16.tobytes())

    meta = {
        "total_duration": round(total_samples / SR, 4),
        "sample_rate": SR,
        "wav_path": str(wav_path),
        "scenes": timeline,
    }
    meta_path = BUILD_DIR / "timeline.json"
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(meta, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(build_master_audio())
