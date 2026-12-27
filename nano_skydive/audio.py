"""Full-duplex PCM audio streaming, hands-free VAD SpeechListener (ASR), and Edge-TTS speaker."""

from __future__ import annotations

import asyncio
import collections
import io
import os
import queue
import re
import tempfile
import threading
import time
import wave
from pathlib import Path
from typing import Callable, Optional

import httpx
import numpy as np
import sounddevice as sd


class AudioDuplex:
    """Streams raw 16-bit mono PCM from microphone and plays 16-bit mono PCM to speakers."""

    def __init__(self, input_rate: int = 16000, output_rate: int = 24000, chunk_ms: int = 60, enabled: bool = True) -> None:
        self.input_rate = input_rate
        self.output_rate = output_rate
        self.chunk_ms = chunk_ms
        self.enabled = enabled

        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self.mic_queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=64)
        self._out_buf = bytearray()
        self._out_lock = threading.Lock()
        self._in_stream: Optional[sd.RawInputStream] = None
        self._out_stream: Optional[sd.RawOutputStream] = None
        self.has_input = False
        self.has_output = False
        self._ducked = False
        self._duck_gain = 0.22
        self.recent_errors: collections.deque[str] = collections.deque(maxlen=5)

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        if not self.enabled:
            return
        in_frames = max(256, int(self.input_rate * self.chunk_ms / 1000))
        out_frames = max(256, int(self.output_rate * self.chunk_ms / 1000))
        try:
            self._in_stream = sd.RawInputStream(
                samplerate=self.input_rate, channels=1, dtype="int16", blocksize=in_frames, callback=self._mic_callback
            )
            self._in_stream.start()
            self.has_input = True
        except Exception as exc:
            self.recent_errors.append(f"Mic unavailable: {exc}")
            self._in_stream = None
        try:
            self._out_stream = sd.RawOutputStream(
                samplerate=self.output_rate, channels=1, dtype="int16", blocksize=out_frames, callback=self._speaker_callback
            )
            self._out_stream.start()
            self.has_output = True
        except Exception as exc:
            self.recent_errors.append(f"Speaker unavailable: {exc}")
            self._out_stream = None

    def stop(self) -> None:
        self.clear_playback()
        for stream in (self._in_stream, self._out_stream):
            if stream is not None:
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    pass
        self._in_stream = self._out_stream = None
        self.has_input = self.has_output = False

    def enqueue_playback(self, pcm_bytes: bytes) -> None:
        if not self.has_output or not pcm_bytes:
            return
        with self._out_lock:
            self._out_buf.extend(pcm_bytes)

    def clear_playback(self) -> None:
        """Flush speaker output immediately when user interrupts (barge-in) or stops."""
        with self._out_lock:
            self._out_buf.clear()
            self._ducked = False

    def set_ducking(self, ducked: bool, gain: float = 0.22) -> None:
        """Soft-duck speaker volume during brief onset grace windows before hard barge-in confirmation."""
        with self._out_lock:
            self._ducked = bool(ducked)
            self._duck_gain = max(0.05, min(1.0, float(gain)))

    def _mic_callback(self, indata, frames: int, time_info, status) -> None:
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._push_mic_nowait, bytes(indata))

    def _push_mic_nowait(self, chunk: bytes) -> None:
        if self.mic_queue.full():
            try:
                self.mic_queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            self.mic_queue.put_nowait(chunk)
        except asyncio.QueueFull:
            pass

    def _speaker_callback(self, outdata, frames: int, time_info, status) -> None:
        needed = frames * 2
        with self._out_lock:
            avail = len(self._out_buf)
            ducked = self._ducked
            gain = self._duck_gain
            if avail >= needed:
                chunk = bytes(self._out_buf[:needed])
                del self._out_buf[:needed]
            elif avail > 0:
                chunk = bytes(self._out_buf) + (b"\x00" * (needed - avail))
                self._out_buf.clear()
            else:
                outdata[:] = b"\x00" * needed
                return
        if ducked and gain < 0.99:
            arr = np.frombuffer(chunk, dtype=np.int16).astype(np.float32) * gain
            chunk = np.clip(arr, -32768, 32767).astype(np.int16).tobytes()
        outdata[:] = chunk


_ZH_DANGLING_SUFFIXES = (
    "那个", "这个", "把", "将", "并且", "或者", "以及", "然后", "接着", "顺便",
    "它的", "里的", "上的", "下的", "改成", "换成", "切换成", "调整为", "输入为",
)
_EN_DANGLING_PATTERN = re.compile(
    r"(?:^|\s)(?:the|a|an|to|into|onto|from|with|for|and|or|but|then|also|"
    r"instead of|change to|switch to|search for|click on|type in|uh|um)$",
    re.IGNORECASE,
)


def is_incomplete_clause(text: str) -> bool:
    """Zero-dependency <0.05ms syntactic check for mid-thought pauses ending on dangling prepositions/determiners."""
    raw = (text or "").strip()
    if not raw or raw[-1] in ".。!！?？":
        return False
    clean = re.sub(r"[,，、…~～\s]+$", "", raw)
    if not clean:
        return False
    low = clean.lower()
    if any(low.endswith(sfx) for sfx in _ZH_DANGLING_SUFFIXES):
        return True
    if _EN_DANGLING_PATTERN.search(low):
        return True
    return False


class VoiceListener:
    """Hands-free adaptive VAD + Chinese/English ASR for Vision models (e.g. DeepSeek V4.1 Flash)."""

    def __init__(
        self,
        on_transcript: Callable[[str], None],
        on_barge_in: Callable[[], None],
        on_status: Callable[[str, bool], None],
        is_tts_playing: Optional[Callable[[], bool]] = None,
        sample_rate: int = 16000,
        clause_hold_sec: float = 0.85,
    ) -> None:
        self.on_transcript = on_transcript
        self.on_barge_in = on_barge_in
        self.on_status = on_status
        self.is_tts_playing = is_tts_playing
        self.sample_rate = sample_rate
        self.clause_hold_sec = max(0.0, float(clause_hold_sec))
        self._active = False
        self._stream: Optional[sd.RawInputStream] = None
        self._q: queue.Queue[bytes] = queue.Queue()
        self._asr_q: queue.Queue[Optional[bytes]] = queue.Queue()
        self._worker: Optional[threading.Thread] = None
        self._asr_worker: Optional[threading.Thread] = None

    def set_enabled(self, enabled: bool) -> None:
        if enabled and not self._active:
            self.start()
        elif not enabled and self._active:
            self.stop()

    def start(self) -> None:
        if self._active:
            return
        self._active = True
        block = int(self.sample_rate * 0.06)  # 60ms frames
        try:
            self._stream = sd.RawInputStream(
                samplerate=self.sample_rate,
                channels=1,
                dtype="int16",
                blocksize=block,
                callback=lambda indata, f, ti, st: self._q.put_nowait(bytes(indata)),
            )
            self._stream.start()
            self._worker = threading.Thread(target=self._vad_loop, name="skydive-vad", daemon=True)
            self._asr_worker = threading.Thread(target=self._asr_loop, name="skydive-asr", daemon=True)
            self._worker.start()
            self._asr_worker.start()
            self.on_status("语音已开启：直接说话，支持流式连续指令与随时打断…", False)
        except Exception as exc:
            self._active = False
            self.on_status(f"麦克风启动失败: {exc}", False)

    def stop(self) -> None:
        self._active = False
        self._asr_q.put_nowait(None)
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        self.on_status("输入指令，或开口说话…", False)

    def _asr_loop(self) -> None:
        """Decoupled streaming clause transcriber with mid-thought dangling-clause coalescing."""
        pending_clause = ""
        pending_deadline = 0.0
        while self._active:
            wait_sec = 0.2
            if pending_clause:
                rem = pending_deadline - time.monotonic()
                if rem <= 0.0:
                    flushed, pending_clause = pending_clause, ""
                    self.on_status(f"已听清: {flushed}", False)
                    self.on_transcript(flushed)
                    continue
                wait_sec = min(0.2, max(0.02, rem))
            try:
                pcm_data = self._asr_q.get(timeout=wait_sec)
            except Exception:
                continue
            if pcm_data is None or not self._active:
                break
            text = transcribe_pcm16(pcm_data, self.sample_rate)
            if not self._active:
                break
            if text:
                merged = f"{pending_clause} {text}".strip() if pending_clause else text
                if self.clause_hold_sec > 0.0 and is_incomplete_clause(merged):
                    pending_clause = merged
                    pending_deadline = time.monotonic() + self.clause_hold_sec
                    self.on_status(f"聆听续接中: {merged}…", True)
                    continue
                pending_clause = ""
                self.on_status(f"已听清: {merged}", False)
                self.on_transcript(merged)
            elif not pending_clause:
                self.on_status("语音聆听中…", False)

    def _vad_loop(self) -> None:
        preroll: collections.deque[bytes] = collections.deque(maxlen=6)  # ~360ms pre-roll
        utterance = bytearray()
        speaking = False
        onset_hits = 0
        silence_frames = 0
        noise_floor = 0.008
        tts_cooldown_until = 0.0

        while self._active:
            try:
                chunk = self._q.get(timeout=0.15)
            except Exception:
                continue
            samples = np.frombuffer(chunk, dtype=np.int16).astype(np.float32) / 32768.0
            rms = float(np.sqrt(np.mean(samples * samples)))
            now = time.monotonic()
            if self.is_tts_playing and self.is_tts_playing():
                tts_cooldown_until = now + 0.45  # Suppress speaker reverb tail so TTS never self-interrupts!
            tts_echo_zone = now < tts_cooldown_until
            thresh = max(0.14 if tts_echo_zone else 0.018, noise_floor * (7.5 if tts_echo_zone else 2.6))
            needed_hits = 5 if tts_echo_zone else 2

            if not speaking:
                preroll.append(chunk)
                if rms >= thresh:
                    onset_hits += 1
                    if onset_hits >= needed_hits:
                        speaking = True
                        silence_frames = 0
                        utterance.clear()
                        for pre in preroll:
                            utterance.extend(pre)
                        self.on_barge_in()
                        self.on_status("🎙️ 正在听你说话…", True)
                else:
                    onset_hits = 0
                    if not tts_echo_zone:
                        noise_floor = 0.96 * noise_floor + 0.04 * min(rms, 0.025)
            else:
                utterance.extend(chunk)
                if rms < thresh * 0.72:
                    silence_frames += 1
                else:
                    silence_frames = 0

                # ~0.48s clause pause or 7.5s continuous streaming slice -> enqueue ASR without blocking mic!
                if silence_frames >= 8 or len(utterance) >= int(self.sample_rate * 2 * 7.5):
                    pcm_data = bytes(utterance)
                    utterance.clear()
                    speaking = False
                    onset_hits = 0
                    silence_frames = 0
                    self.on_status("识别中…", False)
                    self._asr_q.put_nowait(pcm_data)


def transcribe_pcm16(pcm_bytes: bytes, sample_rate: int = 16000) -> str:
    """Transcribe 16-bit mono PCM speech (custom OpenAI-compat Whisper/SenseVoice -> Google zh-CN -> offline)."""
    if len(pcm_bytes) < sample_rate * 2 * 0.25:
        return ""

    # 1. Optional custom OpenAI-compatible ASR endpoint (e.g. SiliconFlow FunAudioLLM/SenseVoiceSmall)
    asr_url = (os.getenv("CODIVE_ASR_URL") or os.getenv("NANO_SKYDIVE_ASR_URL") or "").strip()
    asr_key = (os.getenv("CODIVE_ASR_KEY") or os.getenv("NANO_SKYDIVE_ASR_KEY") or "").strip()
    asr_model = (os.getenv("CODIVE_ASR_MODEL") or os.getenv("NANO_SKYDIVE_ASR_MODEL") or "FunAudioLLM/SenseVoiceSmall").strip()
    if asr_url:
        try:
            wav_buf = io.BytesIO()
            with wave.open(wav_buf, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sample_rate)
                wf.writeframes(pcm_bytes)
            headers = {"Authorization": f"Bearer {asr_key}"} if asr_key else {}
            endpoint = asr_url if asr_url.endswith("/transcriptions") else f"{asr_url.rstrip('/')}/audio/transcriptions"
            with httpx.Client(timeout=8.0) as client:
                resp = client.post(
                    endpoint,
                    headers=headers,
                    data={"model": asr_model},
                    files={"file": ("speech.wav", wav_buf.getvalue(), "audio/wav")},
                )
                if resp.status_code == 200:
                    return str(resp.json().get("text", "")).strip()
        except Exception:
            pass

    # 2. Zero-API-key Google Speech Recognition (`zh-CN`, supports mixed Chinese + English!)
    try:
        import speech_recognition as sr

        rec = sr.Recognizer()
        audio_data = sr.AudioData(pcm_bytes, sample_rate, 2)
        return str(rec.recognize_google(audio_data, language="zh-CN")).strip()
    except Exception:
        return ""


_TTS_CACHE_DIR = Path(tempfile.gettempdir()) / "nano_skydive_tts"
_tts_counter = 0


async def synthesize_tts_mp3(text: str) -> Optional[str]:
    """Synthesize expressive neural TTS (`edge-tts`) to a temp MP3 file for instant Qt playback."""
    global _tts_counter
    clean = text.strip()
    if not clean:
        return None
    try:
        import edge_tts

        _TTS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        _tts_counter = (_tts_counter + 1) % 12
        out_path = _TTS_CACHE_DIR / f"say_{os.getpid()}_{_tts_counter}.mp3"
        has_cjk = any("\u4e00" <= c <= "\u9fff" for c in clean)
        voice = "zh-CN-YunxiNeural" if has_cjk else "en-US-AvaNeural"
        comm = edge_tts.Communicate(clean, voice=voice, rate="+10%")
        await comm.save(str(out_path))
        return str(out_path)
    except Exception:
        return None
