#!/usr/bin/env python3
"""Generate template/xe-serve-b580-icon.png (256x256) — dev tool (needs Pillow)."""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "template" / "xe-serve-b580-icon.png"
FONT_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def main() -> None:
    s = 4
    n = 256 * s
    # diagonal navy gradient
    grad = Image.new("RGB", (n, n))
    gp = grad.load()
    top, bottom = (16, 27, 46), (8, 13, 24)
    for y in range(n):
        for x in range(n):
            gp[x, y] = lerp(top, bottom, (x + y) / (2 * (n - 1)))
    mask = Image.new("L", (n, n), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, n - 1, n - 1], radius=int(48 * s), fill=255)
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    img.paste(grad, (0, 0), mask)

    # soft teal glow bottom-right (blended, clipped to the rounded tile)
    glow = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([int(120 * s), int(140 * s), int(330 * s), int(350 * s)], fill=(14, 165, 233, 46))
    glow.putalpha(Image.composite(glow.getchannel("A"), Image.new("L", (n, n), 0), mask))
    img = Image.alpha_composite(img, glow)

    d = ImageDraw.Draw(img)
    d.rounded_rectangle([3 * s, 3 * s, n - 3 * s, n - 3 * s], radius=int(46 * s),
                        outline=(40, 61, 92, 255), width=int(3 * s))

    f_big = ImageFont.truetype(FONT_BOLD, int(102 * s))
    f_serve = ImageFont.truetype(FONT, int(18 * s))
    f_tag = ImageFont.truetype(FONT, int(16 * s))
    f_pill = ImageFont.truetype(FONT_BOLD, int(34 * s))

    d.text((int(146 * s), int(26 * s)), "Qwen4", font=f_tag, fill=(125, 211, 252, 255))
    d.text((int(22 * s), int(34 * s)), "xe", font=f_big, fill=(241, 245, 249, 255))
    d.text((int(154 * s), int(116 * s)), "serve", font=f_serve, fill=(148, 163, 184, 255))
    d.rounded_rectangle([int(28 * s), int(152 * s), int(112 * s), int(160 * s)], radius=int(4 * s),
                        fill=(34, 211, 238, 255))

    # B580 pill, text centred inside
    tb = d.textbbox((0, 0), "B580", font=f_pill)
    tw, th = tb[2] - tb[0], tb[3] - tb[1]
    pad_x, pad_y = int(16 * s), int(10 * s)
    px0, py0 = int(28 * s), int(176 * s)
    px1, py1 = px0 + tw + 2 * pad_x, py0 + th + 2 * pad_y
    d.rounded_rectangle([px0, py0, px1, py1], radius=int(14 * s), fill=(14, 165, 233, 255))
    d.text((px0 + pad_x - tb[0], py0 + pad_y - tb[1]), "B580", font=f_pill, fill=(7, 17, 31, 255))

    out = img.resize((256, 256), Image.LANCZOS)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    out.save(OUT, "PNG")
    print(f"wrote {OUT} ({OUT.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
