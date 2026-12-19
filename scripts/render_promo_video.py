"""Fast batched 1080p 24fps Hybrid Storybook + Real-Desktop Demo Video & GIF renderer."""

from __future__ import annotations

import base64
import io
import json
import subprocess
import sys
import time
from pathlib import Path

import imageio_ffmpeg
from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
BUILD_DIR = ROOT / "assets" / "_build_audio"
ASSETS_DIR = ROOT / "assets"
STAGE_HTML = ROOT / "scripts" / "hybrid_stage.html"
FPS = 24
BATCH_SIZE = 12


def render(preview_only: bool = False) -> None:
    meta = json.loads((BUILD_DIR / "hybrid_timeline.json").read_text(encoding="utf-8"))
    demo_frames = json.loads((BUILD_DIR / "real_demos" / "demo_frames.json").read_text(encoding="utf-8"))
    total_dur = float(meta["total_duration"])
    wav_path = Path(meta["wav_path"])
    out_mp4 = ASSETS_DIR / "nano-skydive-promo.mp4"
    out_gif = ASSETS_DIR / "nano-skydive-preview.gif"
    keyframes_dir = BUILD_DIR / "keyframes_hybrid"
    keyframes_dir.mkdir(parents=True, exist_ok=True)

    # Sample 6 key moments across Intro + Demo 1 + Demo 2 + Demo 3 (Barge-In) + Demo 3 (Collab) + Finale
    sample_points: list[tuple[str, float]] = []
    for b in meta["beats"]:
        if (b["scene"], b["step"]) in {
            ("intro_pillars", 0),
            ("demo1_act", 1),
            ("demo2_teach", 1),
            ("demo3_interrupt", 2),
            ("demo3_interrupt", 3),
            ("finale", 0),
        }:
            t_p = b["start"] + b["duration"] * (0.78 if b["scene"] == "demo1_act" else 0.62)
            sample_points.append((f"{b['scene']}_s{b['step']}", t_p))

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        context = browser.new_context(viewport={"width": 1920, "height": 1080}, device_scale_factor=1)
        page = context.new_page()
        page.goto(STAGE_HTML.as_uri(), wait_until="load")
        page.evaluate("async ([tl, df]) => { window.TIMELINE = tl; await window.loadDemoFrames(df); window.setTime(0); }", [meta, demo_frames])

        thumbs: list[Image.Image] = []
        for idx, (tag, t_peak) in enumerate(sample_points):
            b64 = page.evaluate(
                "(t) => { window.setTime(t); return document.getElementById('stage').toDataURL('image/png').slice(22); }",
                t_peak,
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
            browser.close()
            return

        total_frames = int(round(total_dur * FPS))
        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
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
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        assert proc.stdin is not None

        for start_f in range(0, total_frames, BATCH_SIZE):
            batch_ts = [f / FPS for f in range(start_f, min(total_frames, start_f + BATCH_SIZE))]
            b64_list: list[str] = page.evaluate(
                """(ts) => {
                    const c = document.getElementById('stage');
                    return ts.map(t => { window.setTime(t); return c.toDataURL('image/jpeg', 0.92).slice(23); });
                }""",
                batch_ts,
            )
            for b64_jpg in b64_list:
                proc.stdin.write(base64.b64decode(b64_jpg))
            done_f = start_f + len(batch_ts)
            if done_f % 360 < BATCH_SIZE or done_f == total_frames:
                el = time.monotonic() - t0
                print(f"  -> Frame {done_f}/{total_frames} ({done_f * 100 // total_frames}%) | {done_f / max(0.01, el):.1f} fps", flush=True)

        browser.close()

    proc.stdin.close()
    stderr_out = proc.stderr.read() if proc.stderr else b""
    if proc.wait() != 0:
        raise RuntimeError(f"FFmpeg error: {stderr_out.decode('utf-8', errors='replace')[-800:]}")

    print(f"[Render] MP4 complete in {time.monotonic() - t0:.1f}s -> {out_mp4} ({out_mp4.stat().st_size / 1048576:.2f} MB)")

    gif_filter = (
        "select='not(mod(n\\,9))',setpts=N/(10*TB),scale=780:-1:flags=lanczos,"
        "split[s0][s1];[s0]palettegen=max_colors=80[p];[s1][p]paletteuse=dither=bayer:bayer_scale=3"
    )
    subprocess.run([ffmpeg_exe, "-y", "-i", str(out_mp4), "-vf", gif_filter, "-r", "10", str(out_gif)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print(f"[Render] GIF complete -> {out_gif} ({out_gif.stat().st_size / 1048576:.2f} MB)")


if __name__ == "__main__":
    render(preview_only="--preview-only" in sys.argv)
