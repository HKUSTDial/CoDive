"""Generate multi-resolution Apple-minimalist branded Windows icon (`assets/codive.ico`)."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter


def generate_codive_ico(out_path: Path) -> Path:
    size = 1024
    y, x = np.ogrid[:size, :size]
    cx, cy = size / 2.0, size / 2.0
    nx = (x - cx) / (size / 2.0)
    ny = (y - cy) / (size / 2.0)
    r_dist = np.sqrt(nx * nx + ny * ny)

    # Radial dark obsidian + subtle indigo/cyan inner glow background
    bg = np.zeros((size, size, 4), dtype=np.uint8)
    glow = np.clip(1.0 - r_dist * 0.95, 0.0, 1.0) ** 1.8
    bg[..., 0] = np.clip(14 + glow * 20, 0, 255).astype(np.uint8)
    bg[..., 1] = np.clip(18 + glow * 34, 0, 255).astype(np.uint8)
    bg[..., 2] = np.clip(28 + glow * 68, 0, 255).astype(np.uint8)
    bg[..., 3] = 255

    base = Image.fromarray(bg, mode="RGBA")

    # Apply rounded squircle alpha mask with transparent outer margin
    mask = Image.new("L", (size, size), 0)
    mdraw = ImageDraw.Draw(mask)
    pad = 56
    mdraw.rounded_rectangle((pad, pad, size - pad, size - pad), radius=220, fill=255)
    base.putalpha(mask)

    # Outer frosted glass rim + soft inner indigo halo
    rim_layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    rdraw = ImageDraw.Draw(rim_layer)
    rdraw.rounded_rectangle(
        (pad + 2, pad + 2, size - pad - 2, size - pad - 2),
        radius=218,
        outline=(100, 210, 255, 115),
        width=10,
    )

    # Soft ambient bloom behind the 4-point star
    bloom = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    bdraw = ImageDraw.Draw(bloom)
    bdraw.ellipse((250, 250, 774, 774), fill=(10, 132, 255, 120))
    bdraw.ellipse((320, 300, 724, 704), fill=(94, 92, 230, 135))
    bloom = bloom.filter(ImageFilter.GaussianBlur(radius=68))

    # Crisp 4-point curved CoDive star (`✦`) + accent sparkle
    star_layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(star_layer)

    def _four_point_star_poly(center_x: float, center_y: float, outer_r: float, inner_r: float, steps: int = 96) -> list[tuple[float, float]]:
        pts: list[tuple[float, float]] = []
        for i in range(steps):
            theta = (2.0 * math.pi * i) / steps
            c4 = abs(math.cos(theta)) ** 0.55
            s4 = abs(math.sin(theta)) ** 0.55
            # Smooth astroid-like 4-point star curve
            weight = max(abs(math.cos(2.0 * theta)), 0.0)
            rad = inner_r + (outer_r - inner_r) * (abs(math.cos(2.0 * theta)) ** 2.6)
            # Emphasize cardinal N/E/S/W spikes cleanly
            spike = (abs(math.cos(theta)) ** 7.0) + (abs(math.sin(theta)) ** 7.0)
            rad = inner_r + (outer_r - inner_r) * min(1.0, spike * 1.04)
            pts.append((center_x + rad * math.cos(theta), center_y + rad * math.sin(theta)))
        return pts

    outer_pts = _four_point_star_poly(cx, cy + 12, outer_r=315.0, inner_r=78.0, steps=160)
    core_pts = _four_point_star_poly(cx, cy + 12, outer_r=230.0, inner_r=52.0, steps=160)
    spark_pts = _four_point_star_poly(cx + 215, cy - 205, outer_r=74.0, inner_r=20.0, steps=80)

    sdraw.polygon(outer_pts, fill=(56, 189, 248, 255))
    sdraw.polygon(core_pts, fill=(240, 249, 255, 250))
    sdraw.polygon(spark_pts, fill=(167, 139, 250, 245))

    composed = Image.alpha_composite(base, bloom)
    composed = Image.alpha_composite(composed, star_layer)
    composed = Image.alpha_composite(composed, rim_layer)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    master_256 = composed.resize((256, 256), Image.Resampling.LANCZOS)
    master_256.save(
        out_path,
        format="ICO",
        sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)],
    )
    return out_path


if __name__ == "__main__":
    target = Path(__file__).resolve().parent.parent / "assets" / "codive.ico"
    generate_codive_ico(target)
    print(f"Generated branded icon: {target} ({target.stat().st_size} bytes)")
