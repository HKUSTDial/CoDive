"""Low-latency full-duplex PCM audio streaming with instant barge-in playback flush."""

from __future__ import annotations

import asyncio
import collections
import threading
from typing import Optional

import sounddevice as sd


class AudioDuplex:
    """Streams raw 16-bit mono PCM from microphone and plays 16-bit mono PCM to speakers."""

    def __init__(
        self,
        input_rate: int = 16000,
        output_rate: int = 24000,
        chunk_ms: int = 60,
        enabled: bool = True,
    ) -> None:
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
        self.recent_errors: collections.deque[str] = collections.deque(maxlen=5)

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        if not self.enabled:
            return

        in_frames = max(256, int(self.input_rate * self.chunk_ms / 1000))
        out_frames = max(256, int(self.output_rate * self.chunk_ms / 1000))

        try:
            self._in_stream = sd.RawInputStream(
                samplerate=self.input_rate,
                channels=1,
                dtype="int16",
                blocksize=in_frames,
                callback=self._mic_callback,
            )
            self._in_stream.start()
            self.has_input = True
        except Exception as exc:
            self.recent_errors.append(f"Mic unavailable: {exc}")
            self._in_stream = None

        try:
            self._out_stream = sd.RawOutputStream(
                samplerate=self.output_rate,
                channels=1,
                dtype="int16",
                blocksize=out_frames,
                callback=self._speaker_callback,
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
        self._in_stream = None
        self._out_stream = None
        self.has_input = False
        self.has_output = False

    def enqueue_playback(self, pcm_bytes: bytes) -> None:
        if not self.has_output or not pcm_bytes:
            return
        with self._out_lock:
            self._out_buf.extend(pcm_bytes)

    def clear_playback(self) -> None:
        """Flush speaker output immediately when user interrupts (barge-in) or stops."""
        with self._out_lock:
            self._out_buf.clear()

    def _mic_callback(self, indata, frames: int, time_info, status) -> None:
        if self._loop is None:
            return
        chunk = bytes(indata)
        self._loop.call_soon_threadsafe(self._push_mic_nowait, chunk)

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
        needed = frames * 2  # int16 mono = 2 bytes/frame
        with self._out_lock:
            avail = len(self._out_buf)
            if avail >= needed:
                outdata[:] = self._out_buf[:needed]
                del self._out_buf[:needed]
            elif avail > 0:
                outdata[:avail] = self._out_buf
                outdata[avail:] = b"\x00" * (needed - avail)
                self._out_buf.clear()
            else:
                outdata[:] = b"\x00" * needed
