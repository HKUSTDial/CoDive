"""Fast batched 1080p 24fps Canvas -> FFmpeg H.264 MP4 + README GIF & Storyboard QA renderer."""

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
STAGE_HTML = ROOT / "scripts" / "promo_stage.html"
FPS = 24
BATCH_SIZE = 12


def render(preview_only: bool = False) -> None:
    meta = json.loads((BUILD_DIR / "timeline.json").read_text(encoding="utf-8"))
    total_dur = float(meta["total_duration"])
    wav_path = Path(meta["wav_path"])
    out_mp4 = ASSETS_DIR / "nano-skydive-promo.mp4"
    out_gif = ASSETS_DIR / "nano-skydive-preview.gif"
    keyframes_dir = BUILD_DIR / "keyframes_en"
    keyframes_dir.mkdir(parents=True, exist_ok=True)

    # Pick representative peak timestamps across all 9 chapters
    sample_points: list[tuple[str, float]] = []
    for sc_name, sc_info in meta["scenes"].items():
        last_beat = sc_info["beats"][-1]
        t_peak = last_beat["start"] + last_beat["duration"] * 0.62
        sample_points.append((sc_name, t_peak))

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        context = browser.new_context(viewport={"width": 1920, "height": 1080}, device_scale_factor=1)
        page = context.new_page()
        page.goto(STAGE_HTML.as_uri(), wait_until="load")
        page.evaluate("(tl) => { window.TIMELINE = tl; window.setTime(0); }", meta)

        # Always generate the 3x3 QA storyboard sheet
        thumbs: list[Image.Image] = []
        for idx, (sc_name, t_peak) in enumerate(sample_points):
            b64 = page.evaluate(
                "(t) => { window.setTime(t); return document.getElementById('stage').toDataURL('image/png').slice(22); }",
                t_peak,
            )
            raw_png = base64.b64decode(b64)
            out_png = keyframes_dir / f"ch_{idx + 1:02d}_{sc_name}.png"
            out_png.write_bytes(raw_png)
            thumbs.append(Image.open(io.BytesIO(raw_png)).resize((640, 360), Image.Resampling.LANCZOS))

        sheet = Image.new("RGB", (640 * 3, 360 * 3), (234, 226, 207))
        for i, im in enumerate(thumbs[:9]):
            sheet.paste(im, ((i % 3) * 640, (i // 3) * 360))
        sheet_path = keyframes_dir / "storyboard_3x3.jpg"
        sheet.save(sheet_path, quality=93)
        print(f"[QA] Saved 3x3 storyboard -> {sheet_path}")

        if preview_only:
            browser.close()
            return

        total_frames = int(round(total_dur * FPS))
        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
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
            "medium",
            "-crf",
            "21",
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

        for start_f in range(0, total_frames, BATCH_SIZE):
            batch_ts = [f / FPS for f in range(start_f, min(total_frames, start_f + BATCH_SIZE))]
            b64_list: list[str] = page.evaluate(
                """(ts) => {
                    const c = document.getElementById('stage');
                    return ts.map(t => {
                        window.setTime(t);
                        return c.toDataURL('image/jpeg', 0.92).slice(23);
                    });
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
    rc = proc.wait()
    if rc != 0:
        raise RuntimeError(f"FFmpeg error ({rc}): {stderr_out.decode('utf-8', errors='replace')[-800:]}")

    mp4_mb = out_mp4.stat().st_size / (1024 * 1024)
    print(f"[Render] MP4 complete in {time.monotonic() - t0:.1f}s -> {out_mp4} ({mp4_mb:.2f} MB)")

    # Crisp 760px README preview GIF (hand-drawn parchment palette compresses super cleanly!)
    gif_filter = (
        "select='not(mod(n\\,10))',setpts=N/(10*TB),scale=760:-1:flags=lanczos,"
        "split[s0][s1];[s0]palettegen=max_colors=64[p];[s1][p]paletteuse=dither=bayer:bayer_scale=3"
    )
    subprocess.run(
        [ffmpeg_exe, "-y", "-i", str(out_mp4), "-vf", gif_filter, "-r", "10", str(out_gif)],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    gif_mb = out_gif.stat().st_size / (1024 * 1024)
    print(f"[Render] GIF complete -> {out_gif} ({gif_mb:.2f} MB)")


if __name__ == "__main__":
    render(preview_only="--preview-only" in sys.argv)
