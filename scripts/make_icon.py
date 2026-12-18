#!/usr/bin/env python3
"""Generate assets/icon.ico and assets/icon.png (requires Pillow).

The icon is a blue rounded square with a white five-point star and a small
gold dot — the tool's visual identity in the window title bar and exe.
"""

from __future__ import annotations

import math
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(ROOT, "src", "achlocalizer", "assets")


def star_points(cx: float, cy: float, outer: float, inner: float, n: int = 5) -> list[tuple[float, float]]:
    points: list[tuple[float, float]] = []
    for i in range(n * 2):
        radius = outer if i % 2 == 0 else inner
        angle = -math.pi / 2 + i * math.pi / n
        points.append((cx + radius * math.cos(angle), cy + radius * math.sin(angle)))
    return points


def render(size: int):
    from PIL import Image, ImageDraw

    scale = 4
    s = size * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # vertical gradient inside a rounded square
    radius = int(s * 0.22)
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, s - 1, s - 1], radius=radius, fill=255)
    gradient = Image.new("RGBA", (s, s))
    gd = ImageDraw.Draw(gradient)
    top = (37, 99, 235)
    bottom = (23, 37, 84)
    for y in range(s):
        t = y / max(1, s - 1)
        color = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)) + (255,)
        gd.line([(0, y), (s, y)], fill=color)
    img.paste(gradient, (0, 0), mask)
    # subtle top highlight, alpha-composited so the blue stays visible
    overlay = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    ImageDraw.Draw(overlay).ellipse([-s * 0.25, -s * 0.55, s * 1.25, s * 0.45], fill=(255, 255, 255, 38))
    overlay.putalpha(Image.composite(overlay.getchannel("A"), Image.new("L", (s, s), 0), mask))
    img = Image.alpha_composite(img, overlay)
    draw = ImageDraw.Draw(img)

    # white star with slight golden outline accent
    cx, cy = s * 0.5, s * 0.53
    outer, inner = s * 0.30, s * 0.125
    pts = star_points(cx, cy, outer, inner)
    draw.polygon(pts, fill=(255, 255, 255, 255))
    pts2 = star_points(cx, cy, outer * 0.62, inner * 0.62)
    draw.polygon(pts2, fill=(147, 197, 253, 255))

    # small gold dot top-right
    r = s * 0.075
    gx, gy = s * 0.78, s * 0.22
    draw.ellipse([gx - r, gy - r, gx + r, gy + r], fill=(250, 204, 21, 255))
    draw.ellipse([gx - r * 0.55, gy - r * 0.55, gx + r * 0.55, gy + r * 0.55], fill=(254, 240, 138, 255))

    return img.resize((size, size), Image.Resampling.LANCZOS)


def render_ui_assets() -> None:
    """Small monochrome glyphs used by the Qt style sheet (check mark, chevrons)."""
    from PIL import Image, ImageDraw

    ui_dir = os.path.join(ASSETS, "ui")
    os.makedirs(ui_dir, exist_ok=True)
    scale = 8
    size = 16
    s = size * scale

    def canvas() -> tuple[Image.Image, ImageDraw.ImageDraw]:
        img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        return img, ImageDraw.Draw(img)

    def finish(img: Image.Image, name: str) -> None:
        out = img.resize((size, size), Image.Resampling.LANCZOS)
        out.save(os.path.join(ui_dir, name))

    # check mark (white, for the brand-green checkbox)
    img, d = canvas()
    d.line([(s * 0.20, s * 0.52), (s * 0.42, s * 0.74), (s * 0.82, s * 0.28)], fill=(255, 255, 255, 255), width=int(s * 0.14), joint="curve")
    finish(img, "check.png")

    # chevrons (down arrow) for light and dark controls
    for name, color in (("chevron_light.png", (108, 117, 125, 255)), ("chevron_dark.png", (206, 212, 218, 255))):
        img, d = canvas()
        d.line([(s * 0.22, s * 0.36), (s * 0.50, s * 0.66), (s * 0.78, s * 0.36)], fill=color, width=int(s * 0.13), joint="curve")
        finish(img, name)
    print(f"ui assets written to {ui_dir}")


def main() -> int:
    try:
        from PIL import Image
    except ImportError:
        print("Pillow не установлен — иконка не создана (pip install Pillow)")
        return 0
    os.makedirs(ASSETS, exist_ok=True)
    sizes = [16, 24, 32, 48, 64, 128, 256]
    images = [render(sz) for sz in sizes]
    png_path = os.path.join(ASSETS, "icon.png")
    images[-1].save(png_path)
    ico_path = os.path.join(ASSETS, "icon.ico")
    images[-1].save(ico_path, format="ICO", sizes=[(sz, sz) for sz in sizes])
    render_ui_assets()
    print(f"icon written: {ico_path} ({os.path.getsize(ico_path)} B), {png_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
