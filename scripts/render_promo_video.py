"""Deterministic 1080p 30fps headless Chrome -> FFmpeg H.264 MP4 + GitHub preview GIF renderer."""

from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

import imageio_ffmpeg
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
BUILD_DIR = ROOT / "assets" / "_build_audio"
ASSETS_DIR = ROOT / "assets"
STAGE_HTML = ROOT / "scripts" / "promo_stage.html"
FPS = 30


def render() -> None:
    meta = json.loads((BUILD_DIR / "timeline.json").read_text(encoding="utf-8"))
    total_dur = float(meta["total_duration"])
    wav_path = Path(meta["wav_path"])
    out_mp4 = ASSETS_DIR / "nano-skydive-promo.mp4"
    out_gif = ASSETS_DIR / "nano-skydive-preview.gif"
    keyframes_dir = BUILD_DIR / "keyframes"
    keyframes_dir.mkdir(parents=True, exist_ok=True)

    total_frames = int(round(total_dur * FPS))
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()

    # Hero frame indices (mid-scene peak of each of the 6 acts) for QA inspection
    hero_frames: dict[int, str] = {}
    for idx, sc in enumerate(meta["scenes"]):
        peak_t = sc["start"] + sc["duration"] * (0.72 if sc["id"] == "hook" else 0.58)
        hero_frames[min(total_frames - 1, int(round(peak_t * FPS)))] = f"act_{idx + 1}_{sc['id']}.png"

    cmd = [
        ffmpeg_exe,
        "-y",
        "-f",
        "image2pipe",
        "-vcodec",
        "mjpeg",
        "-r",
        str(FPS),
        "-i",
        "-",
        "-i",
        str(wav_path),
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-movflags",
        "+faststart",
        "-shortest",
        str(out_mp4),
    ]

    print(f"[Render] Encoding {total_frames} frames ({total_dur:.2f}s @ {FPS}fps, 1920x1080) -> {out_mp4.name}")
    t0 = time.monotonic()

    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdin is not None

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        context = browser.new_context(viewport={"width": 1920, "height": 1080}, device_scale_factor=1)
        page = context.new_page()
        page.goto(STAGE_HTML.as_uri(), wait_until="load")
        page.evaluate("(tl) => { window.TIMELINE = tl; window.setTime(0); }", meta)

        for f in range(total_frames):
            t_sec = f / FPS
            page.evaluate("(t) => window.setTime(t)", t_sec)
            jpg = page.screenshot(type="jpeg", quality=92)
            proc.stdin.write(jpg)

            if f in hero_frames:
                page.screenshot(path=str(keyframes_dir / hero_frames[f]), type="png")

            if f > 0 and f % 300 == 0:
                elapsed = time.monotonic() - t0
                fps_actual = f / max(0.01, elapsed)
                print(f"  -> Frame {f}/{total_frames} ({f * 100 // total_frames}%) | {fps_actual:.1f} render fps")

        browser.close()

    proc.stdin.close()
    stderr_bytes = proc.stderr.read() if proc.stderr else b""
    rc = proc.wait()
    if rc != 0:
        raise RuntimeError(f"FFmpeg failed ({rc}): {stderr_bytes.decode('utf-8', errors='replace')[-800:]}")

    elapsed_total = time.monotonic() - t0
    size_mb = out_mp4.stat().st_size / (1024 * 1024)
    print(f"[Render] MP4 complete in {elapsed_total:.1f}s -> {out_mp4} ({size_mb:.2f} MB)")

    # Generate a fast, high-clarity 840px README teaser GIF (accelerated 3x highlight reel)
    gif_filter = (
        "select='not(mod(n\\,6))',setpts=N/(12*TB),scale=840:-1:flags=lanczos,"
        "split[s0][s1];[s0]palettegen=max_colors=128[p];[s1][p]paletteuse=dither=bayer:bayer_scale=3"
    )
    subprocess.run(
        [
            ffmpeg_exe,
            "-y",
            "-i",
            str(out_mp4),
            "-vf",
            gif_filter,
            "-r",
            "12",
            str(out_gif),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    gif_mb = out_gif.stat().st_size / (1024 * 1024)
    print(f"[Render] README Preview GIF complete -> {out_gif} ({gif_mb:.2f} MB)")


if __name__ == "__main__":
    render()
