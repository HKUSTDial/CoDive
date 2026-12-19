"""System-1 Real-Time Brains: Gemini Live API, OpenAI Realtime API, and zero-key Demo mode."""

from __future__ import annotations

import asyncio
import base64
import json
import sys
from typing import Any, Callable, Optional

import httpx
import websockets
from google import genai
from google.genai import types

from .actor import DesktopActor, SafetyGuard
from .audio import AudioDuplex
from .grounder import VisualGrounder
from .protocol import SYSTEM_PROMPT, TOOL_SCHEMAS, AgentState, Config, OverlayEvent
from .screen import ScreenStreamer


class ToolDispatcher:
    """Bridges live model tool calls -> optional System-2 VisualGrounder -> DesktopActor."""

    def __init__(self, actor: DesktopActor, grounder: VisualGrounder, emit_overlay: Callable[[OverlayEvent], None]) -> None:
        self.actor, self.grounder, self.emit_overlay = actor, grounder, emit_overlay

    async def dispatch(self, name: str, raw_args: Optional[dict[str, Any]]) -> dict[str, Any]:
        args = dict(raw_args or {})
        if self.grounder.enabled and name in ("click", "type_text") and args.get("target") and args.get("x") is not None and args.get("y") is not None:
            gx, gy = await self.grounder.refine(str(args["target"]), float(args["x"]), float(args["y"]))
            args["x"], args["y"] = gx, gy
            self.emit_overlay(OverlayEvent("toast", {"text": f"Grounded: {args['target']} -> ({gx:.0f}, {gy:.0f})"}))
        return await asyncio.to_thread(self.actor.execute, name, args)


async def _stdin_line_reader(queue: asyncio.Queue[str], stop_event: asyncio.Event) -> None:
    """Allows seamless text commands alongside live voice in an interactive terminal."""
    if not sys.stdin or not sys.stdin.isatty():
        return
    loop = asyncio.get_running_loop()
    while not stop_event.is_set():
        line = await loop.run_in_executor(None, sys.stdin.readline)
        if not line:
            break
        text = line.strip()
        if text:
            await queue.put(text)


class GeminiLiveBrain:
    """Native bidirectional audio + live screen frame streaming over Google Gemini Live API."""

    def __init__(self, config: Config, streamer: ScreenStreamer, dispatcher: ToolDispatcher, guard: SafetyGuard, emit_overlay: Callable[[OverlayEvent], None]) -> None:
        self.config, self.streamer, self.dispatcher, self.guard, self.emit_overlay = config, streamer, dispatcher, guard, emit_overlay
        self.audio = AudioDuplex(input_rate=16000, output_rate=24000, enabled=config.voice_enabled)

    async def run(self, stop_event: asyncio.Event) -> None:
        if not self.config.gemini_api_key:
            raise RuntimeError("GEMINI_API_KEY is missing. Set it in .env or run with --demo.")

        client = genai.Client(
            api_key=self.config.gemini_api_key,
            http_options={"api_version": "v1beta"},
        )
        modalities = ["AUDIO"] if self.config.voice_enabled else ["TEXT"]
        live_cfg: dict[str, Any] = {
            "response_modalities": modalities,
            "system_instruction": SYSTEM_PROMPT,
            "tools": [{"function_declarations": TOOL_SCHEMAS}],
        }
        if self.config.voice_enabled:
            live_cfg["output_audio_transcription"] = {}

        loop = asyncio.get_running_loop()
        self.audio.start(loop)
        text_q: asyncio.Queue[str] = asyncio.Queue()

        try:
            async with client.aio.live.connect(model=self.config.gemini_model, config=live_cfg) as session:
                self.guard.set_state(AgentState.WATCHING, "Gemini Live connected")
                print(f"[Nano-Skydive] Connected to Gemini Live ({self.config.gemini_model}). Speak or type instructions.")
                tasks = [
                    asyncio.create_task(self._mic_loop(session, stop_event)),
                    asyncio.create_task(self._screen_loop(session, stop_event)),
                    asyncio.create_task(self._text_loop(session, text_q, stop_event)),
                    asyncio.create_task(_stdin_line_reader(text_q, stop_event)),
                    asyncio.create_task(self._recv_loop(session, stop_event)),
                ]
                done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                stop_event.set()
                for t in pending:
                    t.cancel()
                for t in done:
                    if not t.cancelled() and t.exception():
                        raise t.exception()  # type: ignore[misc]
        finally:
            self.audio.stop()

    async def _mic_loop(self, session: Any, stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            chunk = await self.audio.mic_queue.get()
            if self.guard.state == AgentState.STOPPED:
                break
            await session.send_realtime_input(
                audio=types.Blob(data=chunk, mime_type="audio/pcm;rate=16000")
            )

    async def _screen_loop(self, session: Any, stop_event: asyncio.Event) -> None:
        interval = 1.0 / max(0.2, self.config.fps)
        while not stop_event.is_set():
            if self.guard.state not in (AgentState.PAUSED, AgentState.STOPPED):
                frame = await asyncio.to_thread(self.streamer.capture_stream_frame, False)
                if frame is not None:
                    await session.send_realtime_input(
                        video=types.Blob(data=frame.jpeg_bytes, mime_type="image/jpeg")
                    )
            await asyncio.sleep(interval)

    async def _text_loop(self, session: Any, text_q: asyncio.Queue[str], stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            text = await text_q.get()
            if text.lower() in ("/quit", "/exit"):
                stop_event.set()
                return
            self.audio.clear_playback()
            frame = await asyncio.to_thread(self.streamer.capture_stream_frame, True)
            if frame is not None:
                await session.send_realtime_input(
                    video=types.Blob(data=frame.jpeg_bytes, mime_type="image/jpeg")
                )
            await session.send_client_content(
                turns={"role": "user", "parts": [{"text": text}]}, turn_complete=True
            )

    async def _recv_loop(self, session: Any, stop_event: asyncio.Event) -> None:
        # Note: session.receive() yields one turn and breaks; outer loop keeps session persistent.
        while not stop_event.is_set():
            async for msg in session.receive():
                if stop_event.is_set() or self.guard.state == AgentState.STOPPED:
                    stop_event.set()
                    return

                sc = getattr(msg, "server_content", None)
                if sc is not None:
                    if getattr(sc, "interrupted", False):
                        self.audio.clear_playback()
                    ot = getattr(sc, "output_transcription", None)
                    if ot and getattr(ot, "text", None):
                        print(ot.text, end="", flush=True)
                    mt = getattr(sc, "model_turn", None)
                    if mt and getattr(mt, "parts", None):
                        for part in mt.parts:
                            if getattr(part, "text", None) and not ot:
                                print(part.text, end="", flush=True)
                    if getattr(sc, "turn_complete", False):
                        print()

                if getattr(msg, "data", None):
                    self.audio.enqueue_playback(msg.data)

                tc = getattr(msg, "tool_call", None)
                if tc and getattr(tc, "function_calls", None):
                    responses: list[types.FunctionResponse] = []
                    for fc in tc.function_calls:
                        print(f"\n[Action] {fc.name}({fc.args})")
                        res = await self.dispatcher.dispatch(fc.name, fc.args)
                        responses.append(
                            types.FunctionResponse(id=fc.id, name=fc.name, response={"result": res})
                        )
                    await session.send_tool_response(function_responses=responses)
                    fresh = await asyncio.to_thread(self.streamer.capture_stream_frame, True)
                    if fresh is not None:
                        await session.send_realtime_input(
                            video=types.Blob(data=fresh.jpeg_bytes, mime_type="image/jpeg")
                        )


class OpenAIRealtimeBrain:
    """Bidirectional PCM16 voice + periodic screen frames over OpenAI Realtime WebSocket."""

    def __init__(self, config: Config, streamer: ScreenStreamer, dispatcher: ToolDispatcher, guard: SafetyGuard, emit_overlay: Callable[[OverlayEvent], None]) -> None:
        self.config, self.streamer, self.dispatcher, self.guard, self.emit_overlay = config, streamer, dispatcher, guard, emit_overlay
        self.audio = AudioDuplex(input_rate=24000, output_rate=24000, enabled=config.voice_enabled)

    async def run(self, stop_event: asyncio.Event) -> None:
        if not self.config.openai_api_key:
            raise RuntimeError("OPENAI_API_KEY is missing. Set it in .env or run with --demo.")

        url = f"wss://api.openai.com/v1/realtime?model={self.config.openai_model}"
        headers = {
            "Authorization": f"Bearer {self.config.openai_api_key}",
            "OpenAI-Beta": "realtime=v1",
        }
        loop = asyncio.get_running_loop()
        self.audio.start(loop)
        text_q: asyncio.Queue[str] = asyncio.Queue()

        try:
            async with websockets.connect(url, additional_headers=headers, max_size=16 * 1024 * 1024) as ws:
                await ws.send(
                    json.dumps(
                        {
                            "type": "session.update",
                            "session": {
                                "modalities": ["text", "audio"] if self.config.voice_enabled else ["text"],
                                "instructions": SYSTEM_PROMPT,
                                "input_audio_format": "pcm16",
                                "output_audio_format": "pcm16",
                                "turn_detection": {"type": "server_vad"},
                                "tools": [{"type": "function", **s} for s in TOOL_SCHEMAS],
                            },
                        }
                    )
                )
                self.guard.set_state(AgentState.WATCHING, "OpenAI Realtime connected")
                print(f"[Nano-Skydive] Connected to OpenAI Realtime ({self.config.openai_model}).")
                tasks = [
                    asyncio.create_task(self._mic_loop(ws, stop_event)),
                    asyncio.create_task(self._screen_loop(ws, stop_event)),
                    asyncio.create_task(self._text_loop(ws, text_q, stop_event)),
                    asyncio.create_task(_stdin_line_reader(text_q, stop_event)),
                    asyncio.create_task(self._recv_loop(ws, stop_event)),
                ]
                done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                stop_event.set()
                for t in pending:
                    t.cancel()
                for t in done:
                    if not t.cancelled() and t.exception():
                        raise t.exception()  # type: ignore[misc]
        finally:
            self.audio.stop()

    async def _send_frame(self, ws: Any, frame_bytes: bytes) -> None:
        b64 = base64.b64encode(frame_bytes).decode("ascii")
        await ws.send(
            json.dumps(
                {
                    "type": "conversation.item.create",
                    "item": {
                        "type": "message",
                        "role": "user",
                        "content": [{"type": "input_image", "image_url": f"data:image/jpeg;base64,{b64}"}],
                    },
                }
            )
        )

    async def _mic_loop(self, ws: Any, stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            chunk = await self.audio.mic_queue.get()
            if self.guard.state == AgentState.STOPPED:
                break
            b64 = base64.b64encode(chunk).decode("ascii")
            await ws.send(json.dumps({"type": "input_audio_buffer.append", "audio": b64}))

    async def _screen_loop(self, ws: Any, stop_event: asyncio.Event) -> None:
        interval = max(1.5, 1.0 / max(0.2, self.config.fps))
        while not stop_event.is_set():
            if self.guard.state not in (AgentState.PAUSED, AgentState.STOPPED):
                frame = await asyncio.to_thread(self.streamer.capture_stream_frame, False)
                if frame is not None:
                    await self._send_frame(ws, frame.jpeg_bytes)
            await asyncio.sleep(interval)

    async def _text_loop(self, ws: Any, text_q: asyncio.Queue[str], stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            text = await text_q.get()
            if text.lower() in ("/quit", "/exit"):
                stop_event.set()
                return
            self.audio.clear_playback()
            frame = await asyncio.to_thread(self.streamer.capture_stream_frame, True)
            if frame is not None:
                await self._send_frame(ws, frame.jpeg_bytes)
            await ws.send(
                json.dumps(
                    {
                        "type": "conversation.item.create",
                        "item": {
                            "type": "message",
                            "role": "user",
                            "content": [{"type": "input_text", "text": text}],
                        },
                    }
                )
            )
            await ws.send(json.dumps({"type": "response.create"}))

    async def _recv_loop(self, ws: Any, stop_event: asyncio.Event) -> None:
        async for raw in ws:
            if stop_event.is_set() or self.guard.state == AgentState.STOPPED:
                stop_event.set()
                return
            ev = json.loads(raw)
            etype = ev.get("type", "")

            if etype == "input_audio_buffer.speech_started":
                self.audio.clear_playback()
            elif etype in ("response.audio.delta", "response.output_audio.delta"):
                delta = ev.get("delta", "")
                if delta:
                    self.audio.enqueue_playback(base64.b64decode(delta))
            elif etype in ("response.audio_transcript.delta", "response.text.delta"):
                print(ev.get("delta", ""), end="", flush=True)
            elif etype in ("response.audio_transcript.done", "response.text.done"):
                print()
            elif etype == "response.function_call_arguments.done":
                fn_name = ev.get("name", "")
                call_id = ev.get("call_id", "")
                try:
                    fn_args = json.loads(ev.get("arguments") or "{}")
                except json.JSONDecodeError:
                    fn_args = {}
                print(f"\n[Action] {fn_name}({fn_args})")
                res = await self.dispatcher.dispatch(fn_name, fn_args)
                await ws.send(
                    json.dumps(
                        {
                            "type": "conversation.item.create",
                            "item": {
                                "type": "function_call_output",
                                "call_id": call_id,
                                "output": json.dumps(res),
                            },
                        }
                    )
                )
                fresh = await asyncio.to_thread(self.streamer.capture_stream_frame, True)
                if fresh is not None:
                    await self._send_frame(ws, fresh.jpeg_bytes)
                await ws.send(json.dumps({"type": "response.create"}))


class OpenAICompatBrain:
    """Universal /v1/chat/completions Vision + Tool-Calling brain (OpenRouter, Qwen-VL, vLLM, Ollama, proxies)."""

    def __init__(self, config: Config, streamer: ScreenStreamer, dispatcher: ToolDispatcher, guard: SafetyGuard, emit_overlay: Callable[[OverlayEvent], None]) -> None:
        self.config, self.streamer, self.dispatcher, self.guard, self.emit_overlay = config, streamer, dispatcher, guard, emit_overlay

    async def run(self, stop_event: asyncio.Event) -> None:
        base_url = self.config.openai_base_url.rstrip("/")
        headers = {"Content-Type": "application/json"}
        if self.config.openai_api_key:
            headers["Authorization"] = f"Bearer {self.config.openai_api_key}"
        tools = [{"type": "function", "function": s} for s in TOOL_SCHEMAS]
        self.guard.set_state(AgentState.WATCHING, f"Connected ({self.config.openai_model})")

        if self.config.initial_task:
            await self.run_task(self.config.initial_task, base_url, headers, tools, stop_event)
            stop_event.set()
            return

        print(f"[Nano-Skydive] OpenAI-Compatible Vision ready ({self.config.openai_model}). Type a task or /quit:")
        text_q: asyncio.Queue[str] = asyncio.Queue()
        reader = asyncio.create_task(_stdin_line_reader(text_q, stop_event))
        try:
            while not stop_event.is_set() and self.guard.state != AgentState.STOPPED:
                try:
                    task = await asyncio.wait_for(text_q.get(), timeout=0.5)
                except asyncio.TimeoutError:
                    continue
                if task.lower() in ("/quit", "/exit"):
                    stop_event.set()
                    break
                await self.run_task(task, base_url, headers, tools, stop_event)
        finally:
            reader.cancel()

    async def run_task(
        self, task: str, base_url: str, headers: dict[str, str], tools: list[dict[str, Any]], stop_event: asyncio.Event
    ) -> None:
        messages: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]
        async with httpx.AsyncClient(timeout=45.0) as client:
            for step in range(8):
                if stop_event.is_set() or self.guard.state == AgentState.STOPPED:
                    return
                # Prune prior screenshots so multi-step HTTP payloads stay O(1) (~115 KB)
                for m in messages:
                    if m.get("role") == "user" and isinstance(m.get("content"), list):
                        m["content"] = [c for c in m["content"] if c.get("type") != "image_url"]
                frame = await asyncio.to_thread(self.streamer.capture_stream_frame, True)
                b64 = base64.b64encode(frame.jpeg_bytes).decode("ascii") if frame else ""
                prompt = task if step == 0 else "Observe the updated screen after your action. Continue remaining steps or finish concisely."
                messages.append({
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                    ],
                })
                resp = await client.post(
                    f"{base_url}/chat/completions",
                    headers=headers,
                    json={"model": self.config.openai_model, "messages": messages, "tools": tools, "temperature": 0.1},
                )
                resp.raise_for_status()
                msg = resp.json()["choices"][0]["message"]
                messages.append(msg)
                if msg.get("content"):
                    print(f"[AI] {msg['content']}")
                    self.emit_overlay(OverlayEvent("toast", {"text": str(msg["content"])[:60]}))
                tcalls = msg.get("tool_calls") or []
                if not tcalls:
                    return
                for tc in tcalls:
                    fn = tc["function"]["name"]
                    fargs = json.loads(tc["function"].get("arguments") or "{}")
                    print(f"[Action] {fn}({fargs})")
                    res = await self.dispatcher.dispatch(fn, fargs)
                    messages.append({"role": "tool", "tool_call_id": tc["id"], "content": json.dumps(res)})


class DemoBrain:
    """Zero-API-key visual showcase & interactive REPL to test HUD, Tutor overlays, and SafetyGuard."""

    def __init__(
        self,
        config: Config,
        streamer: ScreenStreamer,
        dispatcher: ToolDispatcher,
        guard: SafetyGuard,
        emit_overlay: Callable[[OverlayEvent], None],
        auto_exit_sec: Optional[float] = None,
    ) -> None:
        self.config = config
        self.streamer = streamer
        self.dispatcher = dispatcher
        self.guard = guard
        self.emit_overlay = emit_overlay
        self.auto_exit_sec = auto_exit_sec

    async def run(self, stop_event: asyncio.Event) -> None:
        self.guard.set_state(AgentState.WATCHING, "Demo Showcase")
        frame = await asyncio.to_thread(self.streamer.capture_stream_frame, True)
        if frame:
            print(
                f"[Demo] Captured live screen {frame.width}x{frame.height} "
                f"({len(frame.jpeg_bytes) // 1024} KB JPEG, monitor={frame.monitor.width}x{frame.monitor.height})"
            )

        steps: list[tuple[float, str, dict[str, Any]]] = [
            (0.8, "highlight_box", {"x1": 220, "y1": 200, "x2": 780, "y2": 760, "label": "Tutor Mode: Highlight target region"}),
            (2.2, "point_at", {"x": 500, "y": 480, "label": "Tutor Mode: Animated guidance pointer"}),
            (2.2, "click", {"x": 500, "y": 480, "target": "Demo center ripple (dry-run)"}),
            (1.8, "point_at", {"x": 880, "y": 120, "label": "Top-right controls check"}),
            (1.8, "clear_annotations", {}),
        ]
        for delay, tool_name, tool_args in steps:
            if stop_event.is_set() or self.guard.state == AgentState.STOPPED:
                break
            await asyncio.sleep(delay)
            print(f"[Demo] -> {tool_name}({tool_args})")
            await self.dispatcher.dispatch(tool_name, tool_args)

        if self.auto_exit_sec is not None:
            await asyncio.sleep(max(0.2, self.auto_exit_sec))
            stop_event.set()
            return

        print("[Demo] Visual tour complete! Type /point x y label, /box x1 y1 x2 y2 label, /click x y, or /quit:")
        text_q: asyncio.Queue[str] = asyncio.Queue()
        reader = asyncio.create_task(_stdin_line_reader(text_q, stop_event))
        try:
            while not stop_event.is_set() and self.guard.state != AgentState.STOPPED:
                try:
                    cmd = await asyncio.wait_for(text_q.get(), timeout=0.5)
                except asyncio.TimeoutError:
                    continue
                if not await self._handle_repl_cmd(cmd):
                    stop_event.set()
                    break
        finally:
            reader.cancel()

    async def _handle_repl_cmd(self, cmd: str) -> bool:
        parts = cmd.strip().split()
        if not parts:
            return True
        op = parts[0].lower()
        if op in ("/quit", "/exit", "quit", "exit"):
            return False
        if op == "/point" and len(parts) >= 3:
            label = " ".join(parts[3:]) or "Click here"
            await self.dispatcher.dispatch("point_at", {"x": float(parts[1]), "y": float(parts[2]), "label": label})
        elif op == "/box" and len(parts) >= 5:
            label = " ".join(parts[5:]) or "Focus region"
            await self.dispatcher.dispatch(
                "highlight_box",
                {"x1": float(parts[1]), "y1": float(parts[2]), "x2": float(parts[3]), "y2": float(parts[4]), "label": label},
            )
        elif op == "/click" and len(parts) >= 3:
            await self.dispatcher.dispatch("click", {"x": float(parts[1]), "y": float(parts[2]), "target": "REPL click"})
        elif op == "/clear":
            await self.dispatcher.dispatch("clear_annotations", {})
        else:
            self.emit_overlay(OverlayEvent("toast", {"text": cmd}))
        return True
