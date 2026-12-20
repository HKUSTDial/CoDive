"""Comprehensive unit & integration tests for `SDP/1.0` Multi-Device Synergy (Android Phone <-> PC)."""

from __future__ import annotations

import asyncio
import io
import json
import queue
import struct
from typing import Any

import httpx
import numpy as np
import pytest
import websockets
from PIL import Image, ImageDraw

from nano_skydive.actor import DesktopActor, SafetyGuard
from nano_skydive.grounder import VisualGrounder
from nano_skydive.mesh import (
    SDP_FRAME_AUDIO_PCM16,
    SDP_FRAME_SCREEN_JPEG,
    SDP_FRAME_TOUCH_FAST,
    MultiDeviceDispatcher,
    RemoteSDPNodeClient,
    SharedContextVault,
    SkydiveMeshHub,
    detect_lan_ipv4,
    pack_sdp_binary,
    score_lan_ipv4,
    unpack_sdp_binary,
)
from nano_skydive.mobile_adb import (
    ADBAndroidActor,
    ADBAndroidStreamer,
    WirelessADBQRPairer,
    connect_wireless_adb,
    format_adb_ascii_text,
    pair_wireless_adb,
    parse_adb_devices_output,
    parse_mdns_adb_packet,
)
from nano_skydive.protocol import AgentState, CollabMode, Config, MonitorRect, OverlayEvent, ScreenFrame
from nano_skydive.qr_mini import encode_qr_matrix, encode_qr_svg
from nano_skydive.screen import CoordinateMapper


class _FakeEndpointStreamer:
    def __init__(self, width: int, height: int, color: tuple[int, int, int]) -> None:
        self.rect = MonitorRect(0, 0, width, height)
        self.color = color
        self.ticks = 0

    @property
    def monitor_rect(self) -> MonitorRect:
        return self.rect

    def _make_img(self) -> Image.Image:
        self.ticks += 1
        img = Image.new("RGB", (self.rect.width, self.rect.height), self.color)
        draw = ImageDraw.Draw(img)
        draw.rectangle((40, 60, 180, 140), fill=(255, 255, (self.ticks * 23) % 255))
        return img

    def capture_stream_frame(self, force: bool = False) -> ScreenFrame:
        img = self._make_img()
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=80)
        return ScreenFrame(buf.getvalue(), img.width, img.height, self.rect, 1.0, 42.0)

    def quick_thumb(self) -> np.ndarray:
        img = self._make_img()
        return np.asarray(img.resize((36, 64)), dtype=np.float32)

    def capture_high_res(self, max_dim: int = 1920, quality: int = 88) -> ScreenFrame:
        return self.capture_stream_frame(force=True)

    def capture_crop_zoom(
        self, center_x: float, center_y: float, half_span: float = 180.0, quality: int = 92
    ) -> tuple[bytes, float, float, float, float]:
        frame = self.capture_stream_frame(force=True)
        return frame.jpeg_bytes, max(0.0, center_x - 150.0), max(0.0, center_y - 150.0), min(1000.0, center_x + 150.0), min(1000.0, center_y + 150.0)


class _RecordingPhoneActor:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.collab_mode = CollabMode.AUTO

    def execute(self, name: str, args: dict[str, Any], epoch: Any = None) -> dict[str, Any]:
        self.calls.append((name, dict(args)))
        return {"status": "ok", "executed_on": "remote_phone_node", "tool": name, "args": dict(args)}


def test_sdp_binary_codec_roundtrip_and_malformed_safety() -> None:
    jpg = b"\xff\xd8\xff\xe0FAKE_JPEG_PAYLOAD\xff\xd9"
    pkt = pack_sdp_binary(SDP_FRAME_SCREEN_JPEG, "phone", 1080, 2400, 77, jpg)
    unpacked = unpack_sdp_binary(pkt)
    assert unpacked is not None
    assert unpacked.frame_type == SDP_FRAME_SCREEN_JPEG
    assert unpacked.device_id == "phone"
    assert unpacked.arg1 == 1080
    assert unpacked.arg2 == 2400
    assert unpacked.seq == 77
    assert unpacked.payload == jpg

    pcm = b"\x00\x01" * 160
    pkt_audio = pack_sdp_binary(SDP_FRAME_AUDIO_PCM16, "android-mic", 16000, 1, 9, pcm)
    up_a = unpack_sdp_binary(pkt_audio)
    assert up_a is not None and up_a.frame_type == SDP_FRAME_AUDIO_PCM16 and up_a.arg1 == 16000

    assert unpack_sdp_binary(b"") is None
    assert unpack_sdp_binary(b"BADHEADER12345") is None
    assert unpack_sdp_binary(b"SD\x11\x40\x00\x10\x00\x10\x00\x00\x00\x01short") is None


def test_lan_ipv4_detection_filters_clash_tun_and_loopback() -> None:
    assert score_lan_ipv4("127.0.0.1") < 0
    assert score_lan_ipv4("198.18.0.1") < 0
    assert score_lan_ipv4("198.19.255.4") < 0
    assert score_lan_ipv4("169.254.8.9") < 0
    assert score_lan_ipv4("192.168.0.106") > score_lan_ipv4("172.24.16.1")

    chosen = detect_lan_ipv4(["127.0.0.1", "198.18.0.1", "169.254.1.2", "172.24.16.1", "192.168.0.106"])
    assert chosen == "192.168.0.106"


def test_qr_mini_matrix_and_svg_generation() -> None:
    url = "http://192.168.0.106:8765/?token=a1b2c3"
    mat = encode_qr_matrix(url)
    n = len(mat)
    assert n in (29, 33, 37)
    # Verify 7x7 finder outer borders & inner 3x3 centers at top-left, top-right, bottom-left
    for top, left in ((0, 0), (0, n - 7), (n - 7, 0)):
        assert all(mat[top][left + i] for i in range(7))
        assert all(mat[top + 6][left + i] for i in range(7))
        assert mat[top + 3][left + 3] is True
    svg = encode_qr_svg(url)
    assert svg.startswith("<svg ") and "</svg>" in svg and "<rect " in svg


def test_shared_context_vault_sync_and_prompt_formatting() -> None:
    changes = [0]
    vault = SharedContextVault(on_change=lambda: changes.__setitem__(0, changes[0] + 1))
    vault.put("flight_no", "MU5108", source="phone")
    vault.put("passcode", "884219", source="dive")
    vault.put("flight_no", "MU5108-UPDATED", source="phone")  # Upsert moves to top

    snap = vault.snapshot()
    assert len(snap) == 2
    assert snap[0]["key"] == "flight_no" and snap[0]["value"] == "MU5108-UPDATED"
    assert vault.get("passcode") == "884219"
    assert changes[0] == 3
    prompt_txt = vault.format_for_prompt()
    assert "SHARED CROSS-DEVICE VAULT" in prompt_txt
    assert "MU5108-UPDATED" in prompt_txt and "884219" in prompt_txt


def test_adb_android_streamer_and_actor_commands() -> None:
    sample_out = (
        "List of devices attached\n"
        "R5CW12345AB    device product:dm1q model:SM_S9110 device:dm1q transport_id:2\n"
        "emulator-5554  offline\n"
    )
    devs = parse_adb_devices_output(sample_out)
    assert len(devs) == 1
    assert devs[0].serial == "R5CW12345AB" and devs[0].model == "SM S9110"
    assert format_adb_ascii_text("hello world!") == "hello%sworld\\!"

    img = Image.new("RGB", (1080, 2400), (20, 40, 80))
    png_buf = io.BytesIO()
    img.save(png_buf, format="PNG")
    png_bytes = png_buf.getvalue()

    streamer = ADBAndroidStreamer(
        serial="R5CW12345AB",
        adb_bin="adb",
        runner=lambda _cmd, _t: png_bytes,
    )
    sf = streamer.capture_stream_frame(force=True)
    assert sf is not None and streamer.monitor_rect.width == 1080 and streamer.monitor_rect.height == 2400
    patch_jpg, x0, y0, x1, y1 = streamer.capture_crop_zoom(500, 500)
    assert len(patch_jpg) > 200 and x0 < 500 < x1 and y0 < 500 < y1

    shell_cmds: list[str] = []
    guard = SafetyGuard()
    actor = ADBAndroidActor(
        serial="R5CW12345AB",
        streamer=streamer,
        guard=guard,
        emit_overlay=lambda _ev: None,
        verify_execution=False,
        shell_runner=lambda cmd, _t: (shell_cmds.append(cmd) or 0, "ok"),
    )

    r1 = actor.execute("click", {"x": 500, "y": 500, "clicks": 1})
    assert r1["status"] == "ok" and "input tap 540 1200" in shell_cmds[-1]

    r2 = actor.execute("long_press", {"x": 500, "y": 500, "duration_ms": 1400})
    assert r2["status"] == "ok" and "input swipe 540 1200 540 1200 1400" in shell_cmds[-1]

    r3 = actor.execute("scroll", {"x": 500, "y": 500, "dy": -5})
    assert r3["status"] == "ok"
    # Negative dy scrolls down page -> finger swipes UP (y1 > y2)
    assert r3["swipe"][0][1] > r3["swipe"][1][1]

    r4 = actor.execute("type_text", {"text": "数据智能体2026", "clear_first": True, "press_enter": True})
    assert r4["status"] == "ok"
    assert any("cmd clipboard set-text" in c and "279" in c for c in shell_cmds)
    assert shell_cmds[-1] == "input keyevent 66"

    r5 = actor.execute("mobile_nav", {"button": "back"})
    assert r5["status"] == "ok" and shell_cmds[-1] == "input keyevent 4"

    r6 = actor.execute("launch_app", {"app": "微信"})
    assert r6["status"] == "ok" and "com.tencent.mm" in shell_cmds[-1]


@pytest.mark.asyncio
async def test_sdp_mesh_hub_auth_binary_stream_and_bidirectional_routing() -> None:
    cfg = Config(provider="mock", dry_run=True, grounder="none")
    pc_streamer = _FakeEndpointStreamer(1600, 1000, (12, 24, 48))
    phone_streamer = _FakeEndpointStreamer(430, 932, (20, 60, 45))
    guard = SafetyGuard()
    guard.set_state(AgentState.WATCHING, "Mesh Test")
    pc_actor = DesktopActor(
        mapper=CoordinateMapper(pc_streamer.monitor_rect),
        guard=guard,
        emit_overlay=lambda _e: None,
        dry_run=True,
    )
    ui_q: queue.Queue[str] = queue.Queue()

    hub = SkydiveMeshHub(
        config=cfg,
        pc_streamer=pc_streamer,  # type: ignore[arg-type]
        pc_actor=pc_actor,
        guard=guard,
        ui_cmd_queue=ui_q,
        emit_overlay=lambda _e: None,
        host="127.0.0.1",
        port=0,
        token="secret99",
        stream_fps=15.0,
        auto_adb=False,
    )
    await hub.start()
    stop_ev = asyncio.Event()
    phone_actor = _RecordingPhoneActor()
    node_client = RemoteSDPNodeClient(
        hub_ws_url=f"ws://127.0.0.1:{hub.port}/sdp",
        token="secret99",
        streamer=phone_streamer,
        actor=phone_actor,
        device_id="phone",
        label="Pixel 9 Pro",
        fps=15.0,
    )
    node_task = asyncio.create_task(node_client.run(stop_ev))

    try:
        await asyncio.wait_for(node_client.connected_event.wait(), timeout=4.0)
        for _ in range(20):
            if hub.has_device("phone"):
                break
            await asyncio.sleep(0.05)
        assert hub.has_device("phone")

        # 1. HTTP endpoints & token guard
        async with httpx.AsyncClient() as http:
            r_bad = await http.get(f"http://127.0.0.1:{hub.port}/?token=wrong")
            assert r_bad.status_code == 401
            r_ok = await http.get(f"http://127.0.0.1:{hub.port}/?token=secret99")
            assert r_ok.status_code == 200 and "Nano-Skydive" in r_ok.text
            r_qr = await http.get(f"http://127.0.0.1:{hub.port}/qr.svg")
            assert r_qr.status_code == 200 and "<svg" in r_qr.text

        # 2. Unauthorized WebSocket rejected with 4401
        async with websockets.connect(f"ws://127.0.0.1:{hub.port}/sdp?token=bad", compression=None) as bad_ws:
            await bad_ws.send(json.dumps({"type": "PING"}))
            with pytest.raises(websockets.ConnectionClosed) as exc_info:
                await bad_ws.recv()
            assert exc_info.value.rcvd is not None and exc_info.value.rcvd.code == 4401

        # 3. Authenticated Android Mobile Cockpit receives WELCOME, binary 0x11 PC & Phone streams, and controls both!
        async with websockets.connect(f"ws://127.0.0.1:{hub.port}/sdp?token=secret99", compression=None) as mobile_ws:
            first_raw = await asyncio.wait_for(mobile_ws.recv(), timeout=3.0)
            welcome = json.loads(str(first_raw))
            assert welcome["type"] == "WELCOME"
            assert any(d["id"] == "phone" and d["online"] for d in welcome["devices"])

            # Wait for at least one binary 0x11 PC JPEG frame
            got_pc_binary = False
            for _ in range(15):
                msg = await asyncio.wait_for(mobile_ws.recv(), timeout=2.0)
                if isinstance(msg, (bytes, bytearray)):
                    bf = unpack_sdp_binary(bytes(msg))
                    if bf and bf.frame_type == SDP_FRAME_SCREEN_JPEG and bf.device_id == "pc":
                        got_pc_binary = True
                        break
            assert got_pc_binary

            # Command from Android Phone -> PC queue
            await mobile_ws.send(json.dumps({"type": "USER_CMD", "source": "phone", "text": "打开手机备忘录查航班号"}))
            await asyncio.sleep(0.08)
            assert ui_q.get_nowait() == "打开手机备忘录查航班号"

            # Mode sync from Android Phone -> PC & Phone actors
            await mobile_ws.send(json.dumps({"type": "MODE_SET", "mode": "collab", "source": "phone"}))
            await asyncio.sleep(0.08)
            assert pc_actor.collab_mode == CollabMode.COLLAB
            assert phone_actor.collab_mode == CollabMode.COLLAB

            # Binary fast-touch packet (`0x13`) from Android Phone -> PC
            touch_payload = struct.pack(">BHHhh", 1, 420, 610, 0, 0)
            await mobile_ws.send(pack_sdp_binary(SDP_FRAME_TOUCH_FAST, "pc", 0, 0, 1, touch_payload))
            await asyncio.sleep(0.08)
            rem_clicks = hub.drain_remote_partner_clicks()
            assert (420.0, 610.0) in rem_clicks["pc"]

            # Direct human remote input onto Phone
            await mobile_ws.send(json.dumps({"type": "REMOTE_INPUT", "target": "phone", "op": "click", "x": 310, "y": 740}))
            await asyncio.sleep(0.12)
            assert any(name == "click" and args["x"] == 310.0 and args["y"] == 740.0 for name, args in phone_actor.calls)

        # 4. MultiDeviceDispatcher routes PC vs Phone + share_context cleanly
        pc_actor.collab_mode = CollabMode.ACT
        phone_actor.collab_mode = CollabMode.ACT
        disp = MultiDeviceDispatcher(
            actor=pc_actor,
            grounder=VisualGrounder(cfg, pc_streamer),  # type: ignore[arg-type]
            emit_overlay=hub.emit_overlay,
            hub=hub,
        )
        res_ph = await disp.dispatch("click", {"device": "phone", "x": 220, "y": 480, "target": "确认按钮"})
        assert res_ph["status"] == "ok" and res_ph["device"] == "phone"
        assert phone_actor.calls[-1][0] == "click" and phone_actor.calls[-1][1]["x"] == 220

        res_sh = await disp.dispatch("share_context", {"key": "order_code", "value": "SD-2026-9981"})
        assert res_sh["status"] == "ok" and hub.vault.get("order_code") == "SD-2026-9981"

        res_pc = await disp.dispatch("click", {"device": "pc", "x": 640, "y": 520, "target": "PC提交框"})
        assert res_pc["status"] == "ok" and res_pc["device"] == "pc"
    finally:
        stop_ev.set()
        node_task.cancel()
        await hub.stop()


def test_pyqt6_mesh_panel_and_command_bar_badge() -> None:
    import sys
    from PyQt6.QtCore import QRect
    from PyQt6.QtWidgets import QApplication
    from nano_skydive.overlay import SkydiveCommandBar, SkydiveMeshPanel

    app = QApplication.instance() or QApplication(sys.argv[:1])
    assert app is not None
    cfg = Config(provider="mock", dry_run=True)
    pc_streamer = _FakeEndpointStreamer(1600, 1000, (12, 24, 48))
    guard = SafetyGuard()
    pc_actor = DesktopActor(
        mapper=CoordinateMapper(pc_streamer.monitor_rect),
        guard=guard,
        emit_overlay=lambda _e: None,
        dry_run=True,
    )
    hub = SkydiveMeshHub(
        config=cfg,
        pc_streamer=pc_streamer,  # type: ignore[arg-type]
        pc_actor=pc_actor,
        guard=guard,
        ui_cmd_queue=queue.Queue(),
        emit_overlay=lambda _e: None,
        auto_adb=False,
    )
    panel = SkydiveMeshPanel(hub=hub, monitor_geo=QRect(0, 0, 1600, 1000), exclude_from_capture=False)
    bar = SkydiveCommandBar(
        monitor_geo=QRect(0, 0, 1600, 1000),
        initial_mode=CollabMode.AUTO,
        on_submit_command=lambda _c: None,
        on_toggle_mic=lambda _m: None,
        on_toggle_tts=lambda _t: None,
        on_toggle_pause=lambda: None,
        on_quit=lambda: None,
        on_toggle_mesh=lambda: None,
        exclude_from_capture=False,
    )
    bar.update_mesh_badge(connected_count=1, phone_online=True)
    assert "协同(1)" in bar.mesh_btn.text()
    panel._switch_qr_mode("adb")
    panel._switch_qr_mode("web")
    frame = pc_streamer.capture_stream_frame(force=True)
    panel.mirror.set_jpeg_frame(frame.jpeg_bytes)
    panel.close()
    bar.close()


def test_wireless_adb_self_loop_guard_qr_payload_and_mdns_parser() -> None:
    # 1. Prevent accidental self-loop connecting ADB to PC's own SDP port (192.168.0.106:8765)
    ok, msg = connect_wireless_adb("192.168.0.106:8765", adb_bin="adb", local_ip="192.168.0.106", mesh_port=8765)
    assert ok is False and "当前这台电脑的地址" in msg

    pres = pair_wireless_adb("192.168.0.106:8765", "123456", local_ip="192.168.0.106", mesh_port=8765, adb_bin="adb")
    assert pres["ok"] is False and "这台电脑的地址" in pres["message"]

    # 2. Android 11+ Wireless Debugging QR payload format (`WIFI:T:ADB;S:...;P:...;;`)
    pairer = WirelessADBQRPairer(local_ip="192.168.0.106", mesh_port=8765, adb_bin="adb")
    qr_str = pairer.qr_payload
    assert qr_str.startswith("WIFI:T:ADB;S:skydive_") and qr_str.endswith(";;")
    mat = encode_qr_matrix(qr_str)
    assert len(mat) >= 29

    # 3. Raw mDNS SRV + A packet parser for `_adb-tls-pairing._tcp.local`
    def _enc_name(name: str) -> bytes:
        return b"".join(bytes([len(p)]) + p.encode("utf-8") for p in name.split(".")) + b"\x00"

    hdr = struct.pack(">HHHHHH", 0, 0x8400, 0, 2, 0, 0)
    srv_name = _enc_name("skydive_abc._adb-tls-pairing._tcp.local")
    srv_target = _enc_name("android.local")
    srv_rdata = struct.pack(">HHH", 0, 0, 37421) + srv_target
    rr_srv = srv_name + struct.pack(">HHIH", 33, 1, 120, len(srv_rdata)) + srv_rdata

    a_rdata = bytes([192, 168, 0, 103])
    rr_a = srv_target + struct.pack(">HHIH", 1, 1, 120, 4) + a_rdata

    parsed = parse_mdns_adb_packet(hdr + rr_srv + rr_a, sender_ip="192.168.0.103")
    assert len(parsed) == 1
    assert parsed[0].kind == "pairing"
    assert parsed[0].ip == "192.168.0.103"
    assert parsed[0].port == 37421


def test_xiaomi_inject_events_permission_detection_and_dynamic_mapper_sync() -> None:
    events: list[OverlayEvent] = []
    calls: list[str] = []

    class _DynamicStreamer:
        def __init__(self, width: int, height: int) -> None:
            self.adb_bin = "adb"
            self.monitor_rect = MonitorRect(left=0, top=0, width=width, height=height)

        def quick_thumb(self) -> Any:
            import numpy as np
            return np.zeros((32, 32), dtype=np.float32)

    # 1. Non-default phone resolution (Redmi 1156x2510) synced even on fast direct `_dispatch()` mirror clicks
    streamer = _DynamicStreamer(1156, 2510)
    guard = SafetyGuard()

    def _ok_shell(cmd: str, _timeout: float) -> tuple[int, str]:
        calls.append(cmd)
        return 0, ""

    actor = ADBAndroidActor(
        serial="192.168.0.103:46227",
        streamer=streamer,  # type: ignore[arg-type]
        guard=guard,
        emit_overlay=events.append,
        dry_run=False,
        verify_execution=False,
        shell_runner=_ok_shell,
    )
    res_click = actor._dispatch("click", {"x": 500, "y": 500}, guard.current_epoch)
    assert res_click["status"] == "ok"
    assert res_click["screen_xy"] == [578, 1254]
    assert calls[-1] == "input tap 578 1254"

    # 2. Xiaomi/Redmi `SecurityException: INJECT_EVENTS` returns explicit `permission_denied` + emits warning
    def _miui_blocked_shell(cmd: str, _timeout: float) -> tuple[int, str]:
        calls.append(cmd)
        if cmd.startswith("input "):
            return (
                255,
                "Exception occurred while executing 'tap':\n"
                "java.lang.SecurityException: Injecting input events requires the caller to have the INJECT_EVENTS permission.",
            )
        if "com.miui.gallery" in cmd:
            return 0, "Events injected: 1"
        return 1, "No activities found"

    blocked_actor = ADBAndroidActor(
        serial="192.168.0.103:46227",
        streamer=streamer,  # type: ignore[arg-type]
        guard=guard,
        emit_overlay=events.append,
        dry_run=False,
        verify_execution=False,
        shell_runner=_miui_blocked_shell,
    )
    res_denied = blocked_actor.execute("click", {"x": 500, "y": 500})
    assert res_denied["status"] == "permission_denied"
    assert res_denied["permission"] == "INJECT_EVENTS"
    assert any(ev.kind == "phone_permission_error" for ev in events)

    # 3. Xiaomi OEM Gallery (`com.miui.gallery`) launched cleanly via `launch_app("相册")`
    res_app = blocked_actor.execute("launch_app", {"app": "相册"})
    assert res_app["status"] == "ok"
    assert res_app["package"] == "com.miui.gallery"


def test_default_background_mode_dual_cursor_isolation_and_popup() -> None:
    import sys
    from PyQt6.QtCore import QRect
    from PyQt6.QtWidgets import QApplication
    from nano_skydive.background import BG_HEIGHT, BG_WIDTH, BackgroundWorkspace, WorkspaceRoutedActor, WorkspaceRoutedStreamer
    from nano_skydive.brain import OpenAICompatBrain, ToolDispatcher
    from nano_skydive.main import load_config
    from nano_skydive.overlay import SkydiveBackgroundPopup, SkydiveCommandBar, SkydiveOverlay

    # 1. Default config enables zero-interference Background Mode + Auto Pop-Up
    cfg_default, _ = load_config(["--provider", "mock"])
    assert cfg_default.background_mode is True
    assert cfg_default.auto_popup_on_done is True

    cfg_fg, _ = load_config(["--provider", "mock", "--foreground"])
    assert cfg_fg.background_mode is False

    events: list[OverlayEvent] = []
    fg_streamer = _FakeEndpointStreamer(1920, 1080, (20, 30, 50))
    guard = SafetyGuard(human_yield_sec=2.0)
    fg_actor = DesktopActor(
        mapper=CoordinateMapper(fg_streamer.monitor_rect),
        guard=guard,
        emit_overlay=events.append,
        dry_run=True,
    )
    bg_ws = BackgroundWorkspace(guard=guard, emit_overlay=events.append, dry_run=True)
    routed_actor = WorkspaceRoutedActor(fg_actor=fg_actor, bg_workspace=bg_ws, background_mode=True)
    routed_streamer = WorkspaceRoutedStreamer(
        fg_streamer=fg_streamer,  # type: ignore[arg-type]
        bg_workspace=bg_ws,
        use_bg_fn=lambda: routed_actor.effective_background_active,
    )

    # 2. Foreground physical mouse movement NEVER blocks Background Mode execution!
    guard.record_remote_human_activity()
    assert guard.human_active_remaining() > 0.5
    assert routed_actor.human_active_remaining() == 0.0
    assert routed_streamer.monitor_rect.width == BG_WIDTH and routed_streamer.monitor_rect.height == BG_HEIGHT

    # Execute actions inside Background Workspace (0 physical mouse touches)
    r_paint = routed_actor.execute("launch_app", {"app": "mspaint"})
    assert r_paint["status"] == "ok" and r_paint["background"] is True and r_paint["launched"] == "background:paint"
    r_star = routed_actor.execute("draw_path", {"points": [[500, 200], [600, 500], [350, 320]], "closed": True})
    assert r_star["status"] == "ok" and r_star["background"] is True and r_star["vertices"] == 4
    r_cp = routed_actor.execute("checkpoint_user", {"x": 420, "y": 360, "label": "选一张小鲸鱼表情包"})
    assert r_cp["status"] == "ok" and any(ev.kind == "bg_popup_request" for ev in events)

    # 3. Human interaction INSIDE Pop-Up window yields background virtual cursor & records partner click
    bg_ws.record_popup_click(415.0, 365.0)
    assert routed_actor.human_active_remaining() > 0.5

    disp = ToolDispatcher(actor=routed_actor, grounder=VisualGrounder(cfg_default, routed_streamer), emit_overlay=events.append)  # type: ignore[arg-type]
    brain = OpenAICompatBrain(cfg_default, routed_streamer, disp, guard, events.append)  # type: ignore[arg-type]
    assert brain._collect_partner_clicks_norm() == [(415.0, 365.0)]

    # 4. Switching to TEACH or Foreground routes back to physical screen (`1920x1080`) seamlessly
    routed_actor.collab_mode = CollabMode.TEACH
    assert routed_actor.effective_background_active is False
    assert routed_streamer.monitor_rect.width == 1920
    routed_actor.collab_mode = CollabMode.AUTO
    routed_actor.set_background_mode(False)
    assert routed_actor.effective_background_active is False
    assert routed_actor.human_active_remaining() > 0.0
    routed_actor.set_background_mode(True)
    assert routed_actor.effective_background_active is True

    # 5. PyQt6 Pop-Up live PiP window + Command Bar toggle verification
    app = QApplication.instance() or QApplication(sys.argv[:1])
    assert app is not None
    overlay = SkydiveOverlay(MonitorRect(0, 0, 1920, 1080), exclude_from_capture=False)
    popup = SkydiveBackgroundPopup(bg_workspace=bg_ws, monitor_geo=QRect(0, 0, 1920, 1080), auto_popup_on_done=True, exclude_from_capture=False)
    bar = SkydiveCommandBar(
        monitor_geo=QRect(0, 0, 1920, 1080),
        initial_mode=CollabMode.AUTO,
        on_submit_command=lambda _c: None,
        on_toggle_mic=lambda _m: None,
        on_toggle_tts=lambda _t: None,
        on_toggle_pause=lambda: None,
        on_quit=lambda: None,
        on_toggle_bg_mode=lambda en: routed_actor.set_background_mode(en),
        on_toggle_popup=popup.toggle_popup,
        background_mode=True,
        exclude_from_capture=False,
    )
    overlay.attach_bg_popup(popup)
    overlay.attach_command_bar(bar)
    assert "后台" in bar.bg_mode_btn.text()
    assert not popup.isVisible()
    popup.notify_task_done("已搜好小鲸鱼表情包合集")
    assert popup.isVisible()
    popup.toggle_popup()
    assert not popup.isVisible()
    overlay.close()
    bg_ws.close()


