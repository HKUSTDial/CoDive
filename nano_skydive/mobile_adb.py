"""Android USB & Wireless ADB High-Speed Node (Streamer + Normalized 0..1000 Touch/CJK Actor).

Allows Nano-Skydive (`Dive`) and the human partner to inspect and operate a physical Android phone
with full `VisualGrounder(crop_zoom)` precision, CJK clipboard input, natural gestures, and 0% coordinate drift.
"""

from __future__ import annotations

import base64
import ctypes
import io
import math
import os
import re
import secrets
import shlex
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

import numpy as np
from PIL import Image, ImageDraw

from .actor import SafetyGuard
from .protocol import AgentState, CollabMode, MonitorRect, OverlayEvent, ScreenFrame
from .screen import NORM_SCALE, CoordinateMapper

_CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
_ARP_CACHE: dict[str, tuple[float, list[str]]] = {}


def _decode_proc_bytes(raw: Optional[bytes]) -> str:
    """Decode subprocess stdout/stderr safely on Chinese Windows (GBK/CP936) and UTF-8 systems."""
    if not raw:
        return ""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("gbk", errors="replace")


def _run_cmd_text(cmd: list[str], timeout: float = 4.5) -> tuple[int, str]:
    proc = subprocess.run(
        cmd,
        capture_output=True,
        timeout=timeout,
        creationflags=_CREATE_NO_WINDOW,
    )
    out = (_decode_proc_bytes(proc.stdout) + "\n" + _decode_proc_bytes(proc.stderr)).strip()
    return proc.returncode, out

ANDROID_APP_PACKAGES: dict[str, str] = {
    "wechat": "com.tencent.mm",
    "weixin": "com.tencent.mm",
    "微信": "com.tencent.mm",
    "qq": "com.tencent.mobileqq",
    "bilibili": "tv.danmaku.bili",
    "b站": "tv.danmaku.bili",
    "哔哩哔哩": "tv.danmaku.bili",
    "douyin": "com.ss.android.ugc.aweme",
    "抖音": "com.ss.android.ugc.aweme",
    "tiktok": "com.zhiliaoapp.musically",
    "xiaohongshu": "com.xingin.xhs",
    "xhs": "com.xingin.xhs",
    "小红书": "com.xingin.xhs",
    "taobao": "com.taobao.taobao",
    "淘宝": "com.taobao.taobao",
    "alipay": "com.eg.android.AlipayGphone",
    "支付宝": "com.eg.android.AlipayGphone",
    "dingtalk": "com.alibaba.android.rimet",
    "钉钉": "com.alibaba.android.rimet",
    "feishu": "com.ss.android.lark",
    "lark": "com.ss.android.lark",
    "飞书": "com.ss.android.lark",
    "weibo": "com.sina.weibo",
    "微博": "com.sina.weibo",
    "zhihu": "com.zhihu.android",
    "知乎": "com.zhihu.android",
    "meituan": "com.sankuai.meituan",
    "美团": "com.sankuai.meituan",
    "gaode": "com.autonavi.minimap",
    "高德地图": "com.autonavi.minimap",
    "chrome": "com.android.chrome",
    "谷歌浏览器": "com.android.chrome",
    "settings": "com.android.settings",
    "设置": "com.android.settings",
    "系统设置": "com.android.settings",
    "camera": "com.android.camera",
    "相机": "com.android.camera",
    "gallery": "com.android.gallery3d",
    "相册": "com.android.gallery3d",
    "calculator": "com.android.calculator2",
    "calc": "com.android.calculator2",
    "计算器": "com.android.calculator2",
    "calendar": "com.android.calendar",
    "日历": "com.android.calendar",
    "clock": "com.android.deskclock",
    "闹钟": "com.android.deskclock",
}

ANDROID_OEM_APP_CANDIDATES: dict[str, list[str]] = {
    "gallery": [
        "com.miui.gallery",
        "com.coloros.gallery3d",
        "com.vivo.gallery",
        "com.huawei.photos",
        "com.google.android.apps.photos",
        "com.sec.android.gallery3d",
        "com.android.gallery3d",
    ],
    "相册": [
        "com.miui.gallery",
        "com.coloros.gallery3d",
        "com.vivo.gallery",
        "com.huawei.photos",
        "com.google.android.apps.photos",
        "com.sec.android.gallery3d",
        "com.android.gallery3d",
    ],
    "camera": [
        "com.android.camera",
        "com.oplus.camera",
        "com.huawei.camera",
        "com.sec.android.app.camera",
    ],
    "相机": [
        "com.android.camera",
        "com.oplus.camera",
        "com.huawei.camera",
        "com.sec.android.app.camera",
    ],
    "notes": ["com.miui.notes", "com.coloros.note", "com.vivo.notes"],
    "笔记": ["com.miui.notes", "com.coloros.note", "com.vivo.notes"],
    "备忘录": ["com.miui.notes", "com.coloros.note", "com.vivo.notes"],
    "files": ["com.android.fileexplorer", "com.coloros.filemanager", "com.vivo.filemanager", "com.google.android.documentsui"],
    "文件管理": ["com.android.fileexplorer", "com.coloros.filemanager", "com.vivo.filemanager", "com.google.android.documentsui"],
}

ANDROID_KEYEVENTS: dict[str, int] = {
    "home": 3,
    "back": 4,
    "call": 5,
    "endcall": 6,
    "up": 19,
    "arrowup": 19,
    "down": 20,
    "arrowdown": 20,
    "left": 21,
    "arrowleft": 21,
    "right": 22,
    "arrowright": 22,
    "center": 23,
    "volume_up": 24,
    "volumeup": 24,
    "volume_down": 25,
    "volumedown": 25,
    "power": 26,
    "camera": 27,
    "tab": 61,
    "space": 62,
    "enter": 66,
    "return": 66,
    "backspace": 67,
    "del": 67,
    "delete": 112,
    "esc": 111,
    "escape": 111,
    "menu": 82,
    "recents": 187,
    "recent": 187,
    "app_switch": 187,
    "wake": 224,
    "wakeup": 224,
    "sleep": 223,
    "cut": 277,
    "copy": 278,
    "paste": 279,
}


@dataclass(frozen=True)
class ADBDeviceInfo:
    serial: str
    state: str
    model: str = "Android"
    product: str = ""


def find_adb_binary() -> Optional[str]:
    """Locate `adb` executable across PATH and standard Android SDK locations."""
    env_adb = os.getenv("NANO_SKYDIVE_ADB_PATH", "").strip()
    if env_adb and os.path.isfile(env_adb):
        return env_adb
    which_adb = shutil.which("adb")
    if which_adb:
        return which_adb
    candidates: list[Path] = []
    if sys.platform == "win32":
        local_app = os.getenv("LOCALAPPDATA", "")
        if local_app:
            candidates.append(Path(local_app) / "Android" / "Sdk" / "platform-tools" / "adb.exe")
        user_prof = os.getenv("USERPROFILE", "")
        if user_prof:
            candidates.append(Path(user_prof) / "AppData" / "Local" / "Android" / "Sdk" / "platform-tools" / "adb.exe")
    else:
        home = Path.home()
        candidates.extend([
            home / "Library" / "Android" / "sdk" / "platform-tools" / "adb",
            home / "Android" / "Sdk" / "platform-tools" / "adb",
        ])
    for cand in candidates:
        if cand.is_file():
            return str(cand)
    return None


def parse_adb_devices_output(stdout: str) -> list[ADBDeviceInfo]:
    """Parse `adb devices -l` output into online `ADBDeviceInfo` records."""
    devices: list[ADBDeviceInfo] = []
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("List of devices") or line.startswith("*"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        serial, state = parts[0], parts[1]
        if state != "device":
            continue
        meta: dict[str, str] = {}
        for tok in parts[2:]:
            if ":" in tok:
                k, v = tok.split(":", 1)
                meta[k] = v
        devices.append(
            ADBDeviceInfo(
                serial=serial,
                state=state,
                model=meta.get("model", "Android").replace("_", " "),
                product=meta.get("product", ""),
            )
        )
    return devices


def list_adb_devices(adb_bin: Optional[str] = None) -> list[ADBDeviceInfo]:
    adb = adb_bin or find_adb_binary()
    if not adb:
        return []
    try:
        _rc, out = _run_cmd_text([adb, "devices", "-l"], timeout=4.0)
        return parse_adb_devices_output(out)
    except Exception:
        return []


def purge_stale_adb_transports(
    local_ips: Optional[set[str]] = None,
    mesh_port: int = 8765,
    adb_bin: Optional[str] = None,
) -> list[str]:
    """Disconnect offline or accidental self-loop (PC IP / mesh_port) TCP entries from ADB."""
    adb = adb_bin or find_adb_binary()
    if not adb:
        return []
    own_ips = {ip.strip() for ip in (local_ips or set()) if ip.strip()} | {"127.0.0.1", "localhost", "0.0.0.0"}
    removed: list[str] = []
    try:
        _rc, out = _run_cmd_text([adb, "devices"], timeout=4.0)
        for raw_line in out.splitlines():
            parts = raw_line.strip().split()
            if len(parts) < 2 or parts[0] == "List":
                continue
            serial, state = parts[0], parts[1]
            if ":" not in serial:
                continue
            host, _, port_s = serial.rpartition(":")
            is_self = (host in own_ips and port_s == str(mesh_port)) or (host in own_ips and state != "device")
            if state == "offline" or is_self:
                _run_cmd_text([adb, "disconnect", serial], timeout=3.0)
                removed.append(serial)
    except Exception:
        pass
    return removed


def _is_self_endpoint(host: str, port: int, local_ip: str, mesh_port: int) -> bool:
    h = host.strip().lower()
    if h in ("127.0.0.1", "localhost", "0.0.0.0"):
        return port == mesh_port or port != 5555
    if local_ip and h == local_ip.strip().lower():
        return True
    return False


def ping_lan_host(ip: str, timeout_ms: int = 1300) -> bool:
    """Fast cross-platform ICMP ping check (2 probes to wake Android Wi-Fi power-save DTIM sleep)."""
    clean = ip.strip()
    if not clean or ":" in clean:
        return False
    cmd = (
        ["ping", "-n", "2", "-w", str(timeout_ms), clean]
        if sys.platform == "win32"
        else ["ping", "-c", "2", "-W", "1", clean]
    )
    try:
        rc, out = _run_cmd_text(cmd, timeout=4.0)
        low = out.lower()
        return "ttl=" in low or (rc == 0 and " bytes from " in low)
    except Exception:
        return False


def list_lan_neighbor_ips(local_ip: str, cache_ttl: float = 15.0) -> list[str]:
    """Inspect system ARP cache for active devices on the same /24 Wi-Fi subnet (GBK/UTF-8 safe, cached)."""
    parts = local_ip.strip().split(".")
    if len(parts) != 4 or parts[0] == "127":
        return []
    now = time.monotonic()
    cached = _ARP_CACHE.get(local_ip)
    if cached is not None and (now - cached[0]) < cache_ttl:
        return list(cached[1])
    prefix = ".".join(parts[:3]) + "."
    peers: list[str] = []
    try:
        _rc, out = _run_cmd_text(["arp", "-a"], timeout=3.0)
        for m in re.finditer(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b", out):
            ip = m.group(1)
            if not ip.startswith(prefix) or ip == local_ip:
                continue
            last_octet = int(ip.split(".")[-1])
            if last_octet in (0, 1, 255):
                continue
            if ip not in peers:
                peers.append(ip)
    except Exception:
        pass
    res = peers[:6]
    _ARP_CACHE[local_ip] = (now, res)
    return list(res)


def _read_dns_name(buf: bytes, offset: int) -> tuple[str, int]:
    labels: list[str] = []
    cur = offset
    jumped = False
    next_off = offset
    hops = 0
    while cur < len(buf) and hops < 18:
        hops += 1
        length = buf[cur]
        if length == 0:
            if not jumped:
                next_off = cur + 1
            break
        if (length & 0xC0) == 0xC0:
            if cur + 1 >= len(buf):
                break
            ptr = ((length & 0x3F) << 8) | buf[cur + 1]
            if not jumped:
                next_off = cur + 2
                jumped = True
            cur = ptr
            continue
        end = cur + 1 + length
        if end > len(buf):
            break
        labels.append(buf[cur + 1 : end].decode("utf-8", errors="ignore"))
        cur = end
        if not jumped:
            next_off = cur
    return ".".join(labels), next_off


@dataclass(frozen=True)
class DiscoveredADBService:
    kind: str  # "pairing" | "connect"
    instance: str
    ip: str
    port: int


def parse_mdns_adb_packet(data: bytes, sender_ip: str) -> list[DiscoveredADBService]:
    """Extract `_adb-tls-pairing._tcp` and `_adb-tls-connect._tcp` endpoints from raw mDNS UDP packets."""
    if len(data) < 12:
        return []
    try:
        _tid, _flags, qd, an, ns, ar = struct.unpack_from(">HHHHHH", data, 0)
    except struct.error:
        return []
    off = 12
    for _ in range(qd):
        if off >= len(data):
            return []
        _, off = _read_dns_name(data, off)
        off += 4
    total_rr = an + ns + ar
    a_records: dict[str, str] = {}
    srv_records: list[tuple[str, int, str]] = []
    for _ in range(total_rr):
        if off + 10 > len(data):
            break
        rr_name, off = _read_dns_name(data, off)
        if off + 10 > len(data):
            break
        rtype, _rclass, _ttl, rdlen = struct.unpack_from(">HHIH", data, off)
        off += 10
        rdata_end = off + rdlen
        if rdata_end > len(data):
            break
        if rtype == 1 and rdlen == 4:  # A record
            ip_s = socket.inet_ntoa(data[off:rdata_end])
            a_records[rr_name.lower()] = ip_s
        elif rtype == 33 and rdlen >= 7:  # SRV record
            _prio, _weight, port = struct.unpack_from(">HHH", data, off)
            target_host, _ = _read_dns_name(data, off + 6)
            srv_records.append((rr_name, int(port), target_host.lower()))
        off = rdata_end

    found: list[DiscoveredADBService] = []
    for rr_name, port, target_host in srv_records:
        low = rr_name.lower()
        if "_adb-tls-pairing._tcp" in low:
            kind = "pairing"
        elif "_adb-tls-connect._tcp" in low or "._adb._tcp" in low:
            kind = "connect"
        else:
            continue
        inst = rr_name.split(".")[0]
        ip = a_records.get(target_host, "") or sender_ip
        if ip and port > 0:
            found.append(DiscoveredADBService(kind=kind, instance=inst, ip=ip, port=port))
    return found


def discover_adb_mdns_services(local_ip: str, timeout: float = 1.6) -> list[DiscoveredADBService]:
    """Actively query mDNS directly on the physical Wi-Fi NIC (bypasses Clash TUN 224.0.0.0 metric hijack)."""
    if not local_ip or local_ip.startswith("127."):
        return []

    def _build_query(qname: str) -> bytes:
        hdr = struct.pack(">HHHHHH", 0, 0, 1, 0, 0, 0)
        q = b"".join(bytes([len(p)]) + p.encode("utf-8") for p in qname.split(".")) + b"\x00"
        return hdr + q + struct.pack(">HH", 12, 1)  # PTR IN

    results: dict[tuple[str, str, int], DiscoveredADBService] = {}
    sock: Optional[socket.socket] = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("0.0.0.0", 5353))
            mreq = struct.pack("4s4s", socket.inet_aton("224.0.0.251"), socket.inet_aton(local_ip))
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
        except OSError:
            sock.bind((local_ip, 0))
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(local_ip))
        sock.settimeout(0.35)

        peers = list_lan_neighbor_ips(local_ip)
        for svc in ("_adb-tls-connect._tcp.local", "_adb-tls-pairing._tcp.local"):
            pkt = _build_query(svc)
            try:
                sock.sendto(pkt, ("224.0.0.251", 5353))
            except OSError:
                pass
            for peer_ip in peers:
                try:
                    sock.sendto(pkt, (peer_ip, 5353))
                except OSError:
                    pass

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                data, addr = sock.recvfrom(4096)
                if addr[0] == local_ip:
                    continue
                for svc_item in parse_mdns_adb_packet(data, addr[0]):
                    results[(svc_item.kind, svc_item.ip, svc_item.port)] = svc_item
            except socket.timeout:
                continue
    except Exception:
        pass
    finally:
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass
    return list(results.values())


def connect_wireless_adb(
    host_port: str,
    adb_bin: Optional[str] = None,
    local_ip: str = "",
    mesh_port: int = 8765,
) -> tuple[bool, str]:
    """Connect to an Android phone over Wi-Fi (`adb connect <ip>:<port>`) with smart diagnostics."""
    adb = adb_bin or find_adb_binary()
    if not adb:
        return False, "未在电脑找到 adb.exe（请安装 Android Platform-Tools）。"
    target = host_port.strip().replace("：", ":")
    if not target:
        return False, "请输入安卓手机【无线调试】主界面的 IP:端口（如 192.168.0.103:41235）。"
    if ":" not in target:
        # Try auto-discovering the connect port on this phone IP via mDNS before falling back to :5555!
        if local_ip:
            for s in discover_adb_mdns_services(local_ip, timeout=1.2):
                if s.kind == "connect" and s.ip == target:
                    target = f"{s.ip}:{s.port}"
                    break
        if ":" not in target:
            target = f"{target}:5555"

    host, _, port_s = target.rpartition(":")
    try:
        port_n = int(port_s)
    except ValueError:
        return False, f"端口号无效：{port_s!r}，格式应为 手机IP:端口。"

    if _is_self_endpoint(host, port_n, local_ip, mesh_port):
        purge_stale_adb_transports({local_ip} if local_ip else set(), mesh_port, adb)
        return (
            False,
            f"⚠️ {target} 是当前这台电脑的地址！请查看安卓手机【设置 → 开发者选项 → 无线调试】页面显示的手机 IP:端口填入。",
        )

    purge_stale_adb_transports({local_ip} if local_ip else set(), mesh_port, adb)
    try:
        _rc, out = _run_cmd_text([adb, "connect", target], timeout=6.5)
        ok = ("connected to" in out.lower() or "already connected" in out.lower()) and "cannot connect" not in out.lower() and "failed to connect" not in out.lower()
        if ok:
            return True, f"✅ 已无线连接安卓手机 ({target})！"

        reachable = ping_lan_host(host)
        if not reachable:
            return (
                False,
                f"❌ 电脑无法访问手机 IP ({host})：请确认手机与电脑在同一 Wi-Fi；若校园网/办公网有【AP隔离】，请开手机热点连接！",
            )
        return (
            False,
            f"⚠️ 手机网络已通 ({host}) 但端口 {port_n} 拒绝连接：安卓 11+ 首次无线调试必须先在上方完成【6位配对码配对 / 无线调试扫码配对】，然后再填【无线调试主界面】显示的连接端口！",
        )
    except Exception as exc:
        return False, f"无线 ADB 连接异常: {exc}"


def pair_wireless_adb(
    host_port: str,
    pairing_code: str,
    local_ip: str = "",
    mesh_port: int = 8765,
    adb_bin: Optional[str] = None,
) -> dict[str, Any]:
    """Pair Android 11+ Wireless Debugging (`adb pair <ip>:<pair_port> <6_digit_code>`) and auto-connect!"""
    adb = adb_bin or find_adb_binary()
    if not adb:
        return {"ok": False, "paired": False, "connected": False, "message": "电脑未找到 adb.exe。"}
    target = host_port.strip().replace("：", ":")
    code = re.sub(r"\s+", "", pairing_code.strip())
    if ":" not in target or not code:
        return {
            "ok": False,
            "paired": False,
            "connected": False,
            "message": "请在安卓手机点【无线调试 → 使用配对码配对设备】，同时填入弹窗里的【IP:配对端口】与【6位配对码】！",
        }
    host, _, port_s = target.rpartition(":")
    try:
        port_n = int(port_s)
    except ValueError:
        return {"ok": False, "paired": False, "connected": False, "message": f"配对端口无效：{port_s!r}"}

    if _is_self_endpoint(host, port_n, local_ip, mesh_port):
        return {
            "ok": False,
            "paired": False,
            "connected": False,
            "message": f"⚠️ {target} 是这台电脑的地址！请填手机【配对弹窗】里的手机 IP:配对端口。",
        }

    try:
        _rc, out = _run_cmd_text([adb, "pair", target, code], timeout=10.0)
        paired = "successfully paired" in out.lower()
        if not paired:
            reachable = ping_lan_host(host)
            if not reachable:
                msg = f"❌ 配对失败：无法访问手机 IP ({host})，请检查是否同一 Wi-Fi（若路由器开启 AP 隔离请改用手机热点）。"
            else:
                msg = f"❌ 配对未成功（{out or '请保持手机配对码弹窗打开不要关闭，核对配对端口与6位配对码'}）。"
            return {"ok": False, "paired": False, "connected": False, "phone_ip": host, "message": msg}

        # Pairing succeeded! Immediately probe mDNS for the phone's main Wireless Debugging connect port:
        if local_ip:
            for svc in discover_adb_mdns_services(local_ip, timeout=1.8):
                if svc.kind == "connect" and svc.ip == host:
                    conn_ok, conn_msg = connect_wireless_adb(f"{host}:{svc.port}", adb_bin=adb, local_ip=local_ip, mesh_port=mesh_port)
                    if conn_ok:
                        return {
                            "ok": True,
                            "paired": True,
                            "connected": True,
                            "phone_ip": host,
                            "connect_target": f"{host}:{svc.port}",
                            "message": f"🎉 配对并自动连接成功 ({host}:{svc.port})！",
                        }
        return {
            "ok": True,
            "paired": True,
            "connected": False,
            "phone_ip": host,
            "message": f"✅ 配对成功！现在请看手机【无线调试】主界面的 IP:连接端口（{host}:xxxxx），填入下方连接框点【连接】即可（以后无需再配对）！",
        }
    except Exception as exc:
        return {"ok": False, "paired": False, "connected": False, "message": f"无线配对异常: {exc}"}


def enable_usb_to_wireless_adb(
    adb_bin: Optional[str] = None,
    local_ip: str = "",
    mesh_port: int = 8765,
) -> tuple[bool, str]:
    """Switch a temporarily USB-plugged Android phone to TCP/IP 5555 wireless mode in 1 click."""
    adb = adb_bin or find_adb_binary()
    if not adb:
        return False, "未找到 adb.exe。"
    devs = [d for d in list_adb_devices(adb) if ":" not in d.serial]
    if not devs:
        return False, "未检测到 USB 数据线连接的安卓手机（请插线并允许 USB 调试，或使用上方免插线 6 位配对码）。"
    usb_serial = devs[0].serial
    phone_ip = ""
    try:
        for cmd in (
            [adb, "-s", usb_serial, "shell", "ip", "-f", "inet", "addr", "show", "wlan0"],
            [adb, "-s", usb_serial, "shell", "ip", "route"],
        ):
            _rc, txt = _run_cmd_text(cmd, timeout=4.0)
            m = re.search(r"inet\s+(\d+\.\d+\.\d+\.\d+)", txt) or re.search(r"src\s+(\d+\.\d+\.\d+\.\d+)", txt)
            if m and not m.group(1).startswith("127."):
                phone_ip = m.group(1)
                break
        _run_cmd_text([adb, "-s", usb_serial, "tcpip", "5555"], timeout=5.0)
        time.sleep(1.1)
        if phone_ip:
            ok, msg = connect_wireless_adb(f"{phone_ip}:5555", adb_bin=adb, local_ip=local_ip, mesh_port=mesh_port)
            if ok:
                return True, f"🎉 已开启无线模式并连接 {phone_ip}:5555，现在可以拔掉 USB 数据线了！"
            return False, f"已开启端口 5555，但连接 {phone_ip}:5555 失败：{msg}"
        return True, "✅ 已开启手机 5555 无线端口，请在下方输入 手机Wi-Fi_IP:5555 连接。"
    except Exception as exc:
        return False, f"USB 转无线异常: {exc}"


class WirelessADBQRPairer:
    """Android 11+ Zero-Typing `WIFI:T:ADB;S:...;P:...;;` QR Pairing & Clash-Proof mDNS Auto-Connector."""

    def __init__(
        self,
        local_ip: str,
        mesh_port: int = 8765,
        adb_bin: Optional[str] = None,
        on_connected: Optional[Callable[[str, str], None]] = None,
        on_status: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.local_ip = local_ip
        self.mesh_port = mesh_port
        self.adb_bin = adb_bin or find_adb_binary()
        self.on_connected = on_connected
        self.on_status = on_status
        self.service_name = f"skydive_{secrets.token_hex(3)}"
        self.password = str(secrets.randbelow(900000) + 100000)
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._paired_ips: set[str] = set()
        self._connected_targets: set[str] = set()

    @property
    def qr_payload(self) -> str:
        """Exact QR string expected by Android `开发者选项 -> 无线调试 -> 使用二维码配对设备`."""
        return f"WIFI:T:ADB;S:{self.service_name};P:{self.password};;"

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        if not self.adb_bin or not self.local_ip or self.local_ip.startswith("127."):
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._watch_loop, name="adb-wifi-qr-mdns", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _watch_loop(self) -> None:
        while not self._stop.is_set():
            try:
                services = discover_adb_mdns_services(self.local_ip, timeout=1.5)
                for svc in services:
                    if self._stop.is_set():
                        return
                    target = f"{svc.ip}:{svc.port}"
                    if svc.kind == "pairing" and target not in self._paired_ips:
                        # Match our QR service name or attempt pairing on newly announced pairing port
                        if self.service_name in svc.instance or len(services) == 1:
                            self._paired_ips.add(target)
                            if self.on_status:
                                self.on_status(f"📡 发现手机扫码配对请求 ({target})，正在自动配对…")
                            res = pair_wireless_adb(
                                target,
                                self.password,
                                local_ip=self.local_ip,
                                mesh_port=self.mesh_port,
                                adb_bin=self.adb_bin,
                            )
                            if res.get("connected") and self.on_connected:
                                ct = str(res.get("connect_target", ""))
                                self._connected_targets.add(ct)
                                self.on_connected(ct, str(res.get("message", "")))
                            elif self.on_status:
                                self.on_status(str(res.get("message", "")))
                    elif svc.kind == "connect" and target not in self._connected_targets:
                        online_serials = {d.serial for d in list_adb_devices(self.adb_bin)}
                        if target in online_serials:
                            self._connected_targets.add(target)
                            continue
                        ok, msg = connect_wireless_adb(
                            target,
                            adb_bin=self.adb_bin,
                            local_ip=self.local_ip,
                            mesh_port=self.mesh_port,
                        )
                        self._connected_targets.add(target)
                        if ok and self.on_connected:
                            self.on_connected(target, msg)
            except Exception:
                pass
            self._stop.wait(1.6)


def ensure_windows_firewall_rule(port: int = 8765, interactive_uac: bool = False) -> tuple[bool, str]:
    """Ensure Windows Defender Firewall allows inbound LAN TCP on `port` & UDP 5353 across Public/Private."""
    if sys.platform != "win32":
        return True, "Non-Windows platform (no netsh firewall rule required)."
    rule_name = f"Nano-Skydive SDP Mesh ({port})"
    check_rc, check_out = _run_cmd_text(
        ["netsh", "advfirewall", "firewall", "show", "rule", f"name={rule_name}"],
        timeout=4.0,
    )
    if check_rc == 0 and str(port) in check_out:
        return True, f"防火墙规则已就绪 ({rule_name})。"

    add_args = f'advfirewall firewall add rule name="{rule_name}" dir=in action=allow protocol=TCP localport={port} profile=any'
    dir_rc, _ = _run_cmd_text(
        ["netsh", "advfirewall", "firewall", "add", "rule", f"name={rule_name}", "dir=in", "action=allow", "protocol=TCP", f"localport={port}", "profile=any"],
        timeout=4.0,
    )
    if dir_rc == 0:
        return True, f"✅ 已自动放行 Windows 防火墙端口 TCP {port}。"

    if interactive_uac:
        try:
            rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", "netsh", add_args, None, 0)
            if int(rc) > 32:
                return True, f"✅ 已请求管理员权限放行防火墙端口 TCP {port}（全部网络配置）。"
        except Exception as exc:
            return False, f"请求防火墙放行失败: {exc}"
    return False, f"提示：若手机浏览器打不开 http://<电脑IP>:{port}，可点【🛡️ 放行防火墙】一键开启公用/专用网络入站权限。"


def diagnose_wireless_environment(
    local_ip: str,
    mesh_port: int = 8765,
    target_phone_ip: str = "",
    adb_bin: Optional[str] = None,
) -> dict[str, Any]:
    """Run an all-in-one LAN, Wi-Fi neighbor, HTTP socket, Firewall, Clash-TUN, and ADB health check."""
    adb = adb_bin or find_adb_binary()
    purged = purge_stale_adb_transports({local_ip} if local_ip else set(), mesh_port, adb)
    neighbors = list_lan_neighbor_ips(local_ip)
    adb_devs = list_adb_devices(adb)
    mdns_svcs = discover_adb_mdns_services(local_ip, timeout=1.0)

    port_listening = False
    try:
        with socket.create_connection((local_ip or "127.0.0.1", mesh_port), timeout=1.0):
            port_listening = True
    except Exception:
        port_listening = False

    phone_clean = target_phone_ip.strip().split(":")[0] if target_phone_ip.strip() else (neighbors[0] if neighbors else "")
    phone_ping_ok = ping_lan_host(phone_clean) if phone_clean else None

    tips: list[str] = []
    if local_ip.startswith("127."):
        tips.append("❌ 未检测到电脑 Wi-Fi 局域网 IP，请先连接 Wi-Fi。")
    else:
        tips.append(f"✅ 电脑 Wi-Fi IP: {local_ip}:{mesh_port}（服务监听={'正常' if port_listening else '未就绪'}）")
    if purged:
        tips.append(f"🧹 已自动清理错误/离线 ADB 记录: {', '.join(purged)}")
    if neighbors:
        tips.append(f"📡 发现同 Wi-Fi 活跃设备 IP: {', '.join(neighbors)}")
    if phone_clean and phone_ping_ok is True:
        tips.append(f"✅ 电脑与 {phone_clean} 局域网互通正常（无路由器 AP 隔离）")
    elif phone_clean and phone_ping_ok is False:
        tips.append(f"⚠️ 无法 Ping 通 {phone_clean}：请确认同 Wi-Fi，若校园/公司路由有 AP 隔离请改开手机热点！")
    if mdns_svcs:
        s_desc = ", ".join(f"{s.kind}={s.ip}:{s.port}" for s in mdns_svcs)
        tips.append(f"🔍 已嗅探到安卓无线调试广播: {s_desc}")
    if adb_devs:
        tips.append(f"📱 当前已连安卓 ADB 设备: {', '.join(d.serial for d in adb_devs)}")
        ok_inj, inj_msg = check_adb_inject_permission(adb_devs[0].serial, adb)
        tips.append(inj_msg)

    return {
        "local_ip": local_ip,
        "mesh_port": mesh_port,
        "port_listening": port_listening,
        "neighbors": neighbors,
        "phone_ip_tested": phone_clean,
        "phone_ping_ok": phone_ping_ok,
        "mdns_services": [
            {"kind": s.kind, "ip": s.ip, "port": s.port, "instance": s.instance}
            for s in mdns_svcs
        ],
        "adb_devices": [d.serial for d in adb_devs],
        "summary": " | ".join(tips),
        "tips": tips,
    }


def check_adb_inject_permission(serial: str, adb_bin: Optional[str] = None) -> tuple[bool, str]:
    """Probe harmless `input keyevent 0` to detect Xiaomi/Redmi/OPPO/vivo `INJECT_EVENTS` restriction."""
    adb = adb_bin or find_adb_binary()
    if not adb or not serial:
        return False, "未找到已连接的安卓 ADB 设备。"
    rc, out = _run_cmd_text([adb, "-s", serial, "shell", "input keyevent 0"], timeout=3.5)
    if rc == 0 and "securityexception" not in out.lower() and "inject_events" not in out.lower():
        return True, "✅ 安卓触控注入权限 (INJECT_EVENTS) 正常，电脑可直接操控手机！"
    _b_rc, brand_out = _run_cmd_text([adb, "-s", serial, "shell", "getprop ro.product.brand"], timeout=2.5)
    brand = brand_out.strip().lower()
    if any(k in brand for k in ("redmi", "xiaomi", "poco")):
        return (
            False,
            "⚠️ 检测到小米/Redmi 手机拦截了电脑控屏！请在手机【设置 → 更多设置 → 开发者选项】往下滑开启【USB 调试（安全设置）】（允许通过调试模拟点击，点【📲 跳开发者选项】可一键直达）！",
        )
    return (
        False,
        "⚠️ 手机系统拦截了电脑模拟点击 (INJECT_EVENTS)！请在手机【开发者选项】中开启【USB 调试（安全设置）】或【禁止权限监控 / 允许模拟点击】！",
    )


def open_adb_developer_options(serial: Optional[str] = None, adb_bin: Optional[str] = None) -> tuple[bool, str]:
    """Jump the connected Android phone straight to the Developer Options settings screen."""
    adb = adb_bin or find_adb_binary()
    if not adb:
        return False, "未找到 adb.exe。"
    target_serial = serial
    if not target_serial:
        devs = list_adb_devices(adb)
        if not devs:
            return False, "当前没有已连接的安卓设备。"
        target_serial = devs[0].serial
    rc, out = _run_cmd_text(
        [adb, "-s", target_serial, "shell", "am start -a android.settings.APPLICATION_DEVELOPMENT_SETTINGS"],
        timeout=4.0,
    )
    if rc == 0 and "error" not in out.lower():
        return True, "📲 已在手机上自动打开【开发者选项】！请往下滑找到并开启【USB 调试（安全设置）】即可立即在电脑控屏！"
    return False, f"打开开发者选项失败：{out[:80]}"


def format_adb_ascii_text(text: str) -> str:
    """Escape printable ASCII string for `adb shell input text`."""
    out: list[str] = []
    for ch in text:
        if ch == " ":
            out.append("%s")
        elif ch in ('"', "'", "\\", "(", ")", "<", ">", "|", ";", "&", "*", "$", "`", "!", "?"):
            out.append("\\" + ch)
        else:
            out.append(ch)
    return "".join(out)


class ADBAndroidStreamer:
    """`ScreenStreamer`-compatible Android frame grabber supporting `crop_zoom` System-2 grounding."""

    def __init__(
        self,
        serial: str,
        adb_bin: Optional[str] = None,
        max_dim: int = 1280,
        jpeg_quality: int = 78,
        diff_threshold: float = 2.0,
        heartbeat_sec: float = 4.0,
        runner: Optional[Callable[[list[str], float], bytes]] = None,
    ) -> None:
        self.serial = serial
        self.adb_bin = adb_bin or find_adb_binary() or "adb"
        self.max_dim = max_dim
        self.jpeg_quality = jpeg_quality
        self.diff_threshold = diff_threshold
        self.heartbeat_sec = heartbeat_sec
        self._runner = runner
        self._lock = threading.Lock()
        self._prev_thumb: Optional[np.ndarray] = None
        self._last_emit_ts: float = 0.0
        self._cached_pil: Optional[Image.Image] = None
        self._cached_ts: float = 0.0
        self._cached_monitor = MonitorRect(0, 0, 1080, 2400)

    @property
    def monitor_rect(self) -> MonitorRect:
        return self._cached_monitor

    def _exec_bytes(self, args: list[str], timeout: float = 4.5) -> bytes:
        cmd = [self.adb_bin, "-s", self.serial, *args]
        if self._runner is not None:
            return self._runner(cmd, timeout)
        proc = subprocess.run(
            cmd,
            capture_output=True,
            timeout=timeout,
            creationflags=_CREATE_NO_WINDOW,
        )
        if proc.returncode != 0:
            raise RuntimeError((proc.stderr or b"").decode("utf-8", errors="ignore").strip() or "adb screencap failed")
        return proc.stdout

    def _grab_pil(self, max_cache_age: float = 0.08) -> tuple[Image.Image, MonitorRect]:
        now = time.monotonic()
        with self._lock:
            if self._cached_pil is not None and (now - self._cached_ts) <= max_cache_age:
                return self._cached_pil.copy(), self._cached_monitor
        try:
            png_bytes = self._exec_bytes(["exec-out", "screencap", "-p"], timeout=4.5)
            img = Image.open(io.BytesIO(png_bytes)).convert("RGB")
            rect = MonitorRect(0, 0, img.width, img.height)
            with self._lock:
                self._cached_pil = img
                self._cached_ts = time.monotonic()
                self._cached_monitor = rect
            return img.copy(), rect
        except Exception:
            with self._lock:
                if self._cached_pil is not None:
                    return self._cached_pil.copy(), self._cached_monitor
                rect = self._cached_monitor
            fallback = Image.new("RGB", (rect.width, rect.height), (15, 23, 42))
            draw = ImageDraw.Draw(fallback)
            draw.text((40, 80), f"Android ({self.serial}) Screen Offline / Locked", fill=(148, 163, 184))
            return fallback, rect

    def capture_stream_frame(self, force: bool = False) -> Optional[ScreenFrame]:
        now = time.monotonic()
        img, rect = self._grab_pil(max_cache_age=0.0 if force else 0.07)
        thumb = np.asarray(img.resize((36, 64), Image.Resampling.BILINEAR), dtype=np.float32)
        diff_score = 100.0 if self._prev_thumb is None else float(np.mean(np.abs(thumb - self._prev_thumb)))
        heartbeat_due = (now - self._last_emit_ts) >= self.heartbeat_sec
        if not force and not heartbeat_due and diff_score < self.diff_threshold:
            return None
        self._prev_thumb = thumb
        self._last_emit_ts = now

        w, h = img.size
        scale = min(1.0, self.max_dim / float(max(w, h)))
        if scale < 1.0:
            w, h = max(1, round(w * scale)), max(1, round(h * scale))
            img = img.resize((w, h), Image.Resampling.BILINEAR)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=self.jpeg_quality, optimize=False)
        return ScreenFrame(
            jpeg_bytes=buf.getvalue(),
            width=w,
            height=h,
            monitor=rect,
            timestamp=now,
            diff_score=round(diff_score, 2),
        )

    def quick_thumb(self) -> np.ndarray:
        img, _ = self._grab_pil(max_cache_age=0.02)
        return np.asarray(img.resize((36, 64), Image.Resampling.BILINEAR), dtype=np.float32)

    def capture_high_res(self, max_dim: int = 1920, quality: int = 88) -> ScreenFrame:
        img, rect = self._grab_pil(max_cache_age=0.04)
        w, h = img.size
        scale = min(1.0, max_dim / float(max(w, h)))
        if scale < 1.0:
            w, h = max(1, round(w * scale)), max(1, round(h * scale))
            img = img.resize((w, h), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality)
        return ScreenFrame(
            jpeg_bytes=buf.getvalue(),
            width=w,
            height=h,
            monitor=rect,
            timestamp=time.monotonic(),
            diff_score=100.0,
        )

    def capture_crop_zoom(
        self, center_x: float, center_y: float, half_span: float = 180.0, quality: int = 92
    ) -> tuple[bytes, float, float, float, float]:
        img, _ = self._grab_pil(max_cache_age=0.06)
        w, h = img.size
        span = max(80.0, min(500.0, half_span * 2.0))
        cx = max(0.0, min(NORM_SCALE, float(center_x)))
        cy = max(0.0, min(NORM_SCALE, float(center_y)))
        x0 = max(0.0, min(NORM_SCALE - span, cx - span / 2.0))
        y0 = max(0.0, min(NORM_SCALE - span, cy - span / 2.0))
        x1 = min(NORM_SCALE, x0 + span)
        y1 = min(NORM_SCALE, y0 + span)

        px0, py0 = round((x0 / NORM_SCALE) * w), round((y0 / NORM_SCALE) * h)
        px1, py1 = max(px0 + 16, round((x1 / NORM_SCALE) * w)), max(py0 + 16, round((y1 / NORM_SCALE) * h))
        patch = img.crop((px0, py0, px1, py1))
        if patch.width < 560:
            up = 560.0 / float(max(1, patch.width))
            patch = patch.resize((round(patch.width * up), round(patch.height * up)), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        patch.save(buf, format="JPEG", quality=quality)
        return buf.getvalue(), x0, y0, x1, y1


class ADBAndroidActor:
    """Executes normalized 0..1000 touch, swipe, CJK text, app launch, and nav tools on Android via ADB."""

    def __init__(
        self,
        serial: str,
        streamer: ADBAndroidStreamer,
        guard: SafetyGuard,
        emit_overlay: Callable[[OverlayEvent], None],
        adb_bin: Optional[str] = None,
        dry_run: bool = False,
        verify_execution: bool = True,
        shell_runner: Optional[Callable[[str, float], tuple[int, str]]] = None,
    ) -> None:
        self.serial = serial
        self.streamer = streamer
        self.guard = guard
        self.emit_overlay = emit_overlay
        self.adb_bin = adb_bin or streamer.adb_bin
        self.dry_run = dry_run
        self.verify_execution = verify_execution
        self._shell_runner = shell_runner
        self.mapper = CoordinateMapper(streamer.monitor_rect)
        self.collab_mode = CollabMode.AUTO

    def _sync_mapper(self) -> None:
        self.mapper.update_monitor(self.streamer.monitor_rect)

    def _shell(self, shell_cmd: str, timeout: float = 5.0) -> tuple[int, str]:
        if self._shell_runner is not None:
            return self._shell_runner(shell_cmd, timeout)
        return _run_cmd_text([self.adb_bin, "-s", self.serial, "shell", shell_cmd], timeout=timeout)

    def _shell_input_checked(self, shell_cmd: str, timeout: float = 5.0) -> Optional[dict[str, Any]]:
        """Run an `input ...` shell command and surface Xiaomi/OEM `INJECT_EVENTS` blocks immediately."""
        rc, out = self._shell(shell_cmd, timeout=timeout)
        low = out.lower()
        if "inject_events" in low or "securityexception" in low:
            hint = (
                "⚠️ 小米/Redmi 等手机需在【开发者选项】开启【USB 调试（安全设置）】（允许模拟点击）后，电脑才能点击手机屏幕！"
                "可点协同舱【📲 跳开发者选项】一键在手机打开该页面。"
            )
            self.emit_overlay(OverlayEvent("toast", {"text": "⚠️ 请在手机开发者选项开启【USB调试(安全设置)】", "duration": 5.5}))
            self.emit_overlay(OverlayEvent("phone_permission_error", {"message": hint}))
            return {"status": "permission_denied", "permission": "INJECT_EVENTS", "error": hint}
        if rc != 0 and out:
            return {"status": "error", "error": out[:160]}
        return None

    def set_clipboard(self, text: str) -> bool:
        code, _ = self._shell(f"cmd clipboard set-text {shlex.quote(text)}")
        return code == 0

    def get_clipboard(self) -> str:
        code, out = self._shell("cmd clipboard get-text")
        return out.strip() if code == 0 else ""

    def execute(self, name: str, args: dict[str, Any], epoch: Optional[int] = None) -> dict[str, Any]:
        act_epoch = self.guard.current_epoch if epoch is None else epoch
        self._sync_mapper()

        if name in ("point_at", "highlight_box", "clear_annotations", "checkpoint_user"):
            if self.guard.state == AgentState.STOPPED:
                return {"status": "stopped", "device": "phone"}
            self.emit_overlay(OverlayEvent("phone_guidance", {"tool": name, "args": dict(args)}))
            return {"status": "ok", "device": "phone", "action": name}

        aborted, reason = self.guard.should_abort(act_epoch)
        if aborted:
            return {"status": "blocked", "device": "phone", "reason": reason}

        if self.collab_mode == CollabMode.TEACH and name in (
            "click", "long_press", "type_text", "drag", "draw_path", "hotkey", "mobile_nav", "open_url", "launch_app"
        ):
            lbl = str(args.get("target") or f"Teach (Phone): {name}")
            self.emit_overlay(OverlayEvent("phone_guidance", {"tool": "point_at", "args": {"x": args.get("x", 500), "y": args.get("y", 500), "label": lbl}}))
            return {"status": "guided_only", "device": "phone", "mode": "teach", "label": lbl}

        before_thumb = None
        if self.verify_execution and not self.dry_run and name != "wait":
            try:
                before_thumb = self.streamer.quick_thumb()
            except Exception:
                before_thumb = None

        self.guard.set_state(AgentState.ACTING, f"📱 {name}")
        try:
            res = self._dispatch(name, args, act_epoch)
            res["device"] = "phone"
            if self.guard.state == AgentState.ACTING:
                self.guard.set_state(AgentState.WATCHING)
            if before_thumb is not None and res.get("status") == "ok":
                time.sleep(0.14)
                try:
                    after_thumb = self.streamer.quick_thumb()
                    diff = round(float(np.mean(np.abs(after_thumb - before_thumb))), 2)
                    res["pixel_diff"] = diff
                    res["verified_change"] = diff >= 0.30
                except Exception:
                    pass
            return res
        except Exception as exc:
            if self.guard.state == AgentState.ACTING:
                self.guard.set_state(AgentState.WATCHING)
            return {"status": "error", "device": "phone", "error": str(exc)}

    def _dispatch(self, name: str, args: dict[str, Any], epoch: int) -> dict[str, Any]:
        # Always synchronize CoordinateMapper to live phone screen resolution (e.g. 1156x2510) on EVERY path!
        self._sync_mapper()

        if name == "click":
            px, py = self.mapper.to_screen(args["x"], args["y"])
            clicks = max(1, min(3, int(args.get("clicks", 1))))
            self.emit_overlay(OverlayEvent("phone_ripple", {"x": float(args["x"]), "y": float(args["y"]), "label": str(args.get("target", "tap"))}))
            if not self.dry_run:
                cmd_s = f"input tap {px} {py}" if clicks == 1 else " && sleep 0.05 && ".join(f"input tap {px} {py}" for _ in range(clicks))
                err = self._shell_input_checked(cmd_s)
                if err is not None:
                    return err
            return {"status": "ok", "dry_run": self.dry_run, "screen_xy": [px, py], "clicks": clicks}

        if name == "long_press":
            px, py = self.mapper.to_screen(args["x"], args["y"])
            dur_ms = max(250, min(8000, int(args.get("duration_ms", 1200))))
            self.emit_overlay(OverlayEvent("phone_ripple", {"x": float(args["x"]), "y": float(args["y"]), "label": f"hold {dur_ms}ms"}))
            if not self.dry_run:
                err = self._shell_input_checked(f"input swipe {px} {py} {px} {py} {dur_ms}", timeout=max(5.0, dur_ms / 1000.0 + 3.0))
                if err is not None:
                    return err
            return {"status": "ok", "dry_run": self.dry_run, "screen_xy": [px, py], "held_ms": dur_ms}

        if name == "drag":
            x1 = args.get("x1", args.get("from_x", args.get("start_x")))
            y1 = args.get("y1", args.get("from_y", args.get("start_y")))
            x2 = args.get("x2", args.get("to_x", args.get("end_x")))
            y2 = args.get("y2", args.get("to_y", args.get("end_y")))
            if None in (x1, y1, x2, y2):
                return {"status": "error", "error": "drag requires x1, y1, x2, y2"}
            px1, py1 = self.mapper.to_screen(float(x1), float(y1))
            px2, py2 = self.mapper.to_screen(float(x2), float(y2))
            dur_ms = max(120, min(4000, int(args.get("duration_ms", 340))))
            self.emit_overlay(OverlayEvent("phone_ripple", {"x": float(x2), "y": float(y2), "label": "swipe"}))
            if not self.dry_run:
                err = self._shell_input_checked(f"input swipe {px1} {py1} {px2} {py2} {dur_ms}", timeout=max(5.0, dur_ms / 1000.0 + 2.5))
                if err is not None:
                    return err
            return {"status": "ok", "dry_run": self.dry_run, "from": [px1, py1], "to": [px2, py2]}

        if name == "draw_path":
            raw_pts = args.get("points") or []
            pts: list[tuple[int, int]] = []
            for pt in raw_pts:
                if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                    pts.append(self.mapper.to_screen(float(pt[0]), float(pt[1])))
                elif isinstance(pt, dict) and "x" in pt and "y" in pt:
                    pts.append(self.mapper.to_screen(float(pt["x"]), float(pt["y"])))
            if len(pts) < 2:
                return {"status": "error", "error": "draw_path requires at least 2 points"}
            if bool(args.get("closed", False)) and pts[0] != pts[-1]:
                pts.append(pts[0])
            dur_ms = max(180, min(5000, int(args.get("duration_ms", len(pts) * 150))))
            if not self.dry_run:
                cmds = [f"input motionevent DOWN {pts[0][0]} {pts[0][1]}"]
                for i in range(len(pts) - 1):
                    ax, ay = pts[i]
                    bx, by = pts[i + 1]
                    steps = max(2, min(8, int(math.hypot(bx - ax, by - ay) // 45) + 1))
                    for s in range(1, steps + 1):
                        mx, my = round(ax + (bx - ax) * (s / steps)), round(ay + (by - ay) * (s / steps))
                        cmds.append(f"input motionevent MOVE {mx} {my}")
                cmds.append(f"input motionevent UP {pts[-1][0]} {pts[-1][1]}")
                rc, _ = self._shell(" && ".join(cmds), timeout=8.0)
                if rc != 0:
                    seg_dur = max(80, dur_ms // max(1, len(pts) - 1))
                    for i in range(len(pts) - 1):
                        self._shell(f"input swipe {pts[i][0]} {pts[i][1]} {pts[i + 1][0]} {pts[i + 1][1]} {seg_dur}")
            return {"status": "ok", "dry_run": self.dry_run, "vertices": len(pts)}

        if name == "scroll":
            nx = float(args.get("x", 500.0))
            ny = float(args.get("y", 550.0))
            dy = int(args.get("dy", -5))
            dx = int(args.get("dx", 0))
            span_y = min(320.0, max(140.0, abs(dy) * 42.0))
            if dy != 0:
                # Negative dy = scroll down page -> finger swipes UP from lower y to higher y
                y_start = min(920.0, ny + span_y * 0.5) if dy < 0 else max(120.0, ny - span_y * 0.5)
                y_end = max(120.0, ny - span_y * 0.5) if dy < 0 else min(920.0, ny + span_y * 0.5)
                x_start, x_end = nx, nx
            else:
                span_x = min(340.0, max(160.0, abs(dx) * 45.0))
                x_start = min(900.0, nx + span_x * 0.5) if dx < 0 else max(100.0, nx - span_x * 0.5)
                x_end = max(100.0, nx - span_x * 0.5) if dx < 0 else min(900.0, nx + span_x * 0.5)
                y_start, y_end = ny, ny
            px1, py1 = self.mapper.to_screen(x_start, y_start)
            px2, py2 = self.mapper.to_screen(x_end, y_end)
            if not self.dry_run:
                err = self._shell_input_checked(f"input swipe {px1} {py1} {px2} {py2} 260")
                if err is not None:
                    return err
            return {"status": "ok", "dry_run": self.dry_run, "swipe": [[px1, py1], [px2, py2]]}

        if name == "type_text":
            if args.get("x") is not None and args.get("y") is not None:
                px, py = self.mapper.to_screen(float(args["x"]), float(args["y"]))
                self.emit_overlay(OverlayEvent("phone_ripple", {"x": float(args["x"]), "y": float(args["y"]), "label": "focus & type"}))
                if not self.dry_run:
                    err = self._shell_input_checked(f"input tap {px} {py}")
                    if err is not None:
                        return err
                    time.sleep(0.14)
            text = str(args.get("text", ""))
            clear_first = bool(args.get("clear_first", False))
            press_enter = bool(args.get("press_enter", False))
            if not self.dry_run:
                if clear_first:
                    rc, _ = self._shell("input keycombination 113 29 && input keyevent 67")
                    if rc != 0:
                        self._shell("input keyevent 123 && " + " && ".join(["input keyevent 67"] * 18))
                is_pure_ascii = all(32 <= ord(c) <= 126 for c in text)
                if text:
                    if is_pure_ascii:
                        err = self._shell_input_checked(f"input text {format_adb_ascii_text(text)}")
                        if err is not None:
                            return err
                    else:
                        # Unicode / Chinese CJK input via Android Clipboard Paste + ADBKeyboard fallback
                        rc, out = self._shell(f"cmd clipboard set-text {shlex.quote(text)} && input keyevent 279")
                        if "securityexception" in out.lower() or "inject_events" in out.lower():
                            err = self._shell_input_checked("input keyevent 0")
                            if err is not None:
                                return err
                        if rc != 0:
                            b64 = base64.b64encode(text.encode("utf-8")).decode("ascii")
                            self._shell(f"am broadcast -a ADB_INPUT_B64 --es msg {shlex.quote(b64)}")
                if press_enter:
                    err = self._shell_input_checked("input keyevent 66")
                    if err is not None:
                        return err
            return {"status": "ok", "dry_run": self.dry_run, "typed_chars": len(text)}

        if name in ("mobile_nav", "hotkey", "hold_key"):
            if name == "mobile_nav":
                btn = str(args.get("button", "home")).lower().strip()
            else:
                keys = [str(k).lower().strip() for k in (args.get("keys") or []) if str(k).strip()]
                btn = "+".join(keys) if len(keys) > 1 else (keys[0] if keys else "enter")
            if not self.dry_run:
                if btn in ("notifications", "notification", "通知栏"):
                    self._shell("cmd statusbar expand-notifications")
                elif btn in ("ctrl+v", "cmd+v"):
                    self._shell("input keyevent 279")
                elif btn in ("ctrl+c", "cmd+c"):
                    self._shell("input keyevent 278")
                elif btn in ("ctrl+a", "cmd+a"):
                    self._shell("input keycombination 113 29")
                else:
                    kc = ANDROID_KEYEVENTS.get(btn, ANDROID_KEYEVENTS.get(btn.split("+")[-1], 66))
                    err = self._shell_input_checked(f"input keyevent {kc}")
                    if err is not None:
                        return err
            return {"status": "ok", "dry_run": self.dry_run, "button": btn}

        if name == "open_url":
            raw = str(args.get("url", "")).strip()
            if not raw:
                return {"status": "error", "error": "Empty url"}
            if raw.startswith(("http://", "https://")):
                url = raw
            elif "." in raw and " " not in raw and not any("\u4e00" <= c <= "\u9fff" for c in raw):
                url = f"https://{raw}"
            else:
                url = f"https://www.bing.com/search?q={urllib.parse.quote_plus(raw)}"
            if not self.dry_run:
                self._shell(f"am start -a android.intent.action.VIEW -d {shlex.quote(url)}")
                time.sleep(0.5)
            return {"status": "ok", "dry_run": self.dry_run, "url": url}

        if name == "launch_app":
            raw_app = str(args.get("app", "")).strip()
            key = raw_app.lower()
            if not raw_app:
                return {"status": "error", "error": "Empty app"}
            if key in ("browser", "web", "浏览器"):
                if not self.dry_run:
                    self._shell("am start -a android.intent.action.VIEW -d https://www.bing.com")
                return {"status": "ok", "dry_run": self.dry_run, "app": raw_app, "launched": "browser"}
            candidates: list[str] = list(ANDROID_OEM_APP_CANDIDATES.get(key, []))
            single_pkg = ANDROID_APP_PACKAGES.get(key, raw_app if "." in raw_app else "")
            if single_pkg and single_pkg not in candidates:
                candidates.append(single_pkg)
            if not candidates:
                return {"status": "error", "error": f"Unknown Android app alias {raw_app!r}; pass package name or tap icon on phone."}
            if self.dry_run:
                return {"status": "ok", "dry_run": True, "app": raw_app, "package": candidates[0]}
            for pkg in candidates:
                rc, out = self._shell(f"monkey -p {shlex.quote(pkg)} -c android.intent.category.LAUNCHER 1")
                if rc == 0 and "no activities found" not in out.lower():
                    time.sleep(0.55)
                    return {"status": "ok", "dry_run": False, "app": raw_app, "package": pkg}
            return {"status": "error", "error": f"None of candidate packages {candidates} installed on Android phone."}

        if name == "wait":
            ms = max(50, min(5000, int(args.get("ms", 800))))
            deadline = time.monotonic() + ms / 1000.0
            while time.monotonic() < deadline:
                aborted, why = self.guard.should_abort(epoch)
                if aborted:
                    return {"status": "interrupted", "reason": why}
                time.sleep(min(0.03, max(0.0, deadline - time.monotonic())))
            return {"status": "ok", "waited_ms": ms}

        return {"status": "error", "error": f"Unsupported Android tool: {name}"}
