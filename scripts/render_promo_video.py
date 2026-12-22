"""Zero-Playwright 1080p 24fps Hybrid Storybook + Real Apple-Minimalist Demo Video & GIF renderer via Chrome CDP."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import socket
import subprocess
import sys
import tempfile
import shutil
import time
from pathlib import Path

import httpx
from PIL import Image
import websockets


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

from nano_skydive.background import find_local_chromium_binary

ROOT = Path(__file__).resolve().parent.parent
BUILD_DIR = ROOT / "assets" / "_build_audio"
ASSETS_DIR = ROOT / "assets"
STAGE_HTML = ROOT / "scripts" / "keynote_stage.html"
FPS = 24
BATCH_SIZE = 10


async def _render_async(preview_only: bool = False) -> None:
    meta = json.loads((BUILD_DIR / "hybrid_timeline.json").read_text(encoding="utf-8"))
    demo_frames = json.loads((BUILD_DIR / "real_demos" / "demo_frames.json").read_text(encoding="utf-8"))
    total_dur = float(meta["total_duration"])
    wav_path = Path(meta["wav_path"])
    out_mp4 = ASSETS_DIR / "codive-promo.mp4"
    out_gif = ASSETS_DIR / "codive-preview.gif"
    keyframes_dir = BUILD_DIR / "keyframes_hybrid"
    keyframes_dir.mkdir(parents=True, exist_ok=True)

    sample_points: list[tuple[str, float]] = []
    for b in meta["beats"]:
        if (b["scene"], b["step"]) in {
            ("intro_hook", 1),
            ("intro_pillars", 0),
            ("demo1_act", 1),
            ("demo3_interrupt", 2),
            ("rsi_curve", 0),
            ("finale", 0),
        }:
            t_p = b["start"] + b["duration"] * (0.78 if b["scene"] in ("demo1_act", "rsi_curve") else 0.62)
            sample_points.append((f"{b['scene']}_s{b['step']}", t_p))

    chrome_bin = find_local_chromium_binary()
    if not chrome_bin:
        raise RuntimeError("Local Chrome/Edge binary not found for 1080p video rendering.")

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    udir = tempfile.mkdtemp(prefix="skydive_vid_cdp_")

    proc_chrome = subprocess.Popen(
        [
            chrome_bin,
            "--headless=new",
            "--disable-gpu",
            f"--remote-debugging-port={port}",
            "--remote-allow-origins=*",
            f"--user-data-dir={udir}",
            "--window-size=1920,1080",
            "--force-device-scale-factor=1",
            "--no-first-run",
            "--no-default-browser-check",
            "--allow-file-access-from-files",
            STAGE_HTML.as_uri(),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    try:
        ws_url = ""
        async with httpx.AsyncClient(timeout=1.5) as client:
            for _ in range(45):
                try:
                    r = await client.get(f"http://127.0.0.1:{port}/json/list")
                    pages = [t for t in r.json() if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]
                    if pages:
                        ws_url = str(pages[0]["webSocketDebuggerUrl"])
                        break
                except Exception:
                    pass
                await asyncio.sleep(0.12)
        if not ws_url:
            raise RuntimeError("Failed to connect to headless Chrome CDP for video rendering.")

        async with websockets.connect(ws_url, max_size=64 * 1024 * 1024, compression=None) as ws:
            msg_id = 0

            async def cdp(method: str, params: dict | None = None) -> dict:
                nonlocal msg_id
                msg_id += 1
                my_id = msg_id
                await ws.send(json.dumps({"id": my_id, "method": method, "params": params or {}}))
                while True:
                    resp = json.loads(await ws.recv())
                    if resp.get("id") == my_id:
                        if "error" in resp:
                            raise RuntimeError(f"CDP {method}: {resp['error']}")
                        return resp.get("result") or {}

            async def eval_js(expr: str, await_promise: bool = False):
                res = await cdp(
                    "Runtime.evaluate",
                    {"expression": expr, "returnByValue": True, "awaitPromise": await_promise},
                )
                if "exceptionDetails" in res:
                    raise RuntimeError(f"JS error: {res['exceptionDetails']}")
                return (res.get("result") or {}).get("value")

            await cdp("Page.enable")
            await cdp("Emulation.setDeviceMetricsOverride", {"width": 1920, "height": 1080, "deviceScaleFactor": 1, "mobile": False})
            for _ in range(30):
                ready = await eval_js("typeof window.loadDemoFrames === 'function'")
                if ready:
                    break
                await asyncio.sleep(0.1)

            init_payload = json.dumps([meta, demo_frames])
            await eval_js(
                f"(async () => {{ const [tl, df] = {init_payload}; window.TIMELINE = tl; await window.loadDemoFrames(df); window.setTime(0); return true; }})()",
                await_promise=True,
            )

            thumbs: list[Image.Image] = []
            for idx, (tag, t_peak) in enumerate(sample_points):
                b64 = await eval_js(
                    f"(() => {{ window.setTime({t_peak}); return document.getElementById('stage').toDataURL('image/png').slice(22); }})()"
                )
                raw_png = base64.b64decode(b64)
                (keyframes_dir / f"hyb_{idx + 1:02d}_{tag}.png").write_bytes(raw_png)
                thumbs.append(Image.open(io.BytesIO(raw_png)).resize((640, 360), Image.Resampling.LANCZOS))

            sheet = Image.new("RGB", (640 * 3, 360 * 2), (234, 226, 207))
            for i, im in enumerate(thumbs[:6]):
                sheet.paste(im, ((i % 3) * 640, (i // 3) * 360))
            sheet_path = keyframes_dir / "hybrid_storyboard_3x2.jpg"
            sheet.save(sheet_path, quality=93)
            print(f"[QA] Saved 3x2 hybrid storyboard -> {sheet_path}")

            if preview_only:
                return

            total_frames = int(round(total_dur * FPS))
            ffmpeg_exe = _get_ffmpeg_exe()
            cmd = [
                ffmpeg_exe, "-y",
                "-f", "image2pipe", "-vcodec", "mjpeg", "-r", str(FPS), "-i", "-",
                "-i", str(wav_path),
                "-c:v", "libx264", "-preset", "medium", "-crf", "21", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-shortest",
                str(out_mp4),
            ]
            print(f"[Render] Encoding {total_frames} frames ({total_dur:.2f}s @ {FPS}fps, 1920x1080) -> {out_mp4.name}", flush=True)
            t0 = time.monotonic()
            proc_ff = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
            assert proc_ff.stdin is not None

            for start_f in range(0, total_frames, BATCH_SIZE):
                batch_ts = [round(f / FPS, 5) for f in range(start_f, min(total_frames, start_f + BATCH_SIZE))]
                b64_list: list[str] = await eval_js(
                    f"(() => {{ const c = document.getElementById('stage'); return {json.dumps(batch_ts)}.map(t => {{ window.setTime(t); return c.toDataURL('image/jpeg', 0.92).slice(23); }}); }})()"
                )
                for b64_jpg in b64_list:
                    proc_ff.stdin.write(base64.b64decode(b64_jpg))
                done_f = start_f + len(batch_ts)
                if done_f % 360 < BATCH_SIZE or done_f == total_frames:
                    el = time.monotonic() - t0
                    print(f"  -> Frame {done_f}/{total_frames} ({done_f * 100 // total_frames}%) | {done_f / max(0.01, el):.1f} fps", flush=True)

            proc_ff.stdin.close()
            stderr_out = proc_ff.stderr.read() if proc_ff.stderr else b""
            if proc_ff.wait() != 0:
                raise RuntimeError(f"FFmpeg error: {stderr_out.decode('utf-8', errors='replace')[-800:]}")

            print(f"[Render] MP4 complete in {time.monotonic() - t0:.1f}s -> {out_mp4} ({out_mp4.stat().st_size / 1048576:.2f} MB)")

            gif_filter = (
                "select='not(mod(n\\,8))',setpts=N/(11*TB),scale=840:-1:flags=lanczos,"
                "split[s0][s1];[s0]palettegen=max_colors=128:stats_mode=diff[p];[s1][p]paletteuse=dither=bayer:bayer_scale=4"
            )
            subprocess.run(
                [ffmpeg_exe, "-y", "-i", str(out_mp4), "-vf", gif_filter, "-r", "11", str(out_gif)],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            print(f"[Render] GIF complete -> {out_gif} ({out_gif.stat().st_size / 1048576:.2f} MB)")
    finally:
        proc_chrome.terminate()
        try:
            proc_chrome.wait(timeout=2.0)
        except Exception:
            proc_chrome.kill()
        shutil.rmtree(udir, ignore_errors=True)


def render(preview_only: bool = False) -> None:
    asyncio.run(_render_async(preview_only=preview_only))


if __name__ == "__main__":
    render(preview_only="--preview-only" in sys.argv)
