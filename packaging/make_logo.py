"""Renders the LayerForge logo (the single source of every logo file).

The mark is a small shadow box built the way LayerForge builds pictures: a dark front plate with a
flame-shaped cutout, and behind it a red and an orange sheet with smaller flame cutouts and a yellow
back sheet.  Each cutout reveals the next sheet, so the nested flame ("forge") is made of layers
("layer").  Every sheet is one connected piece reaching the edge, like a real LayerForge sheet.

    python packaging/make_logo.py            writes the files below
    python packaging/make_logo.py PREVIEW    also writes a 1024 px preview and a size sheet to PREVIEW

Outputs: src/layerforge_l1/app/static/logo.png (256 px: browser icon, page header, launcher window)
and packaging/LayerForge.ico (16-256 px: the executable and the development shortcut), copied as
static/logo.ico (the launcher window's title bar and taskbar icon, also in the packaged build).
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
S = 2048  # working resolution; every output is downsampled from it

PLATE_TOP, PLATE_BOTTOM = (40, 46, 66), (20, 23, 35)
SHEETS = [  # back to front after the back sheet: (color, cutout scale)
    ((255, 143, 43), 0.50),   # orange
    ((228, 64, 47), 0.74),    # red
]
BACK_CENTER, BACK_EDGE = (255, 226, 110), (255, 178, 45)

# The flame outline in unit coordinates (y down): a tall tongue curling right, with a lick on the left.
FLAME = [(0.50, 0.88),
         ((0.29, 0.88), (0.19, 0.73), (0.22, 0.58)),
         ((0.24, 0.47), (0.31, 0.40), (0.33, 0.29)),
         ((0.40, 0.36), (0.43, 0.42), (0.45, 0.45)),
         ((0.45, 0.31), (0.53, 0.20), (0.62, 0.09)),
         ((0.76, 0.24), (0.83, 0.41), (0.80, 0.59)),
         ((0.78, 0.77), (0.66, 0.88), (0.50, 0.88))]


def _cubic(p0, c1, c2, p1, n=120):
    for i in range(n):
        t = i / n
        a, b, c, d = (1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t * t * (1 - t), t ** 3
        yield (a * p0[0] + b * c1[0] + c * c2[0] + d * p1[0], a * p0[1] + b * c1[1] + c * c2[1] + d * p1[1])


def flame(scale: float) -> list[tuple[float, float]]:
    """The flame outline in pixels, scaled about a point just above its base (nested cutouts)."""

    points, start = [], FLAME[0]
    for c1, c2, end in FLAME[1:]:
        points += list(_cubic(start, c1, c2, end))
        start = end
    fit, cx, cy = 0.95, 0.5, 0.52  # place the outer flame inside the tile
    points = [(cx + (x - 0.5) * fit, cy + (y - 0.49) * fit) for x, y in points]
    ax, ay = 0.5, max(y for _, y in points) - 0.07  # anchor: the nested flames sit on a common base
    return [((ax + (x - ax) * scale) * S, (ay + (y - ay) * scale) * S) for x, y in points]


def _mask(draw_fn) -> Image.Image:
    m = Image.new("L", (S, S), 0)
    draw_fn(ImageDraw.Draw(m))
    return m


def _shift(mask: Image.Image, dx: float, dy: float) -> Image.Image:
    return ImageChops.offset(mask, int(dx), int(dy))


def _fill(color, mask: Image.Image, base: Image.Image) -> None:
    base.paste(Image.new("RGBA", (S, S), color + (255,)), (0, 0), mask)


def render() -> Image.Image:
    pad, radius = 0.03 * S, 0.23 * S
    tile = _mask(lambda d: d.rounded_rectangle((pad, pad, S - pad, S - pad), radius, fill=255))
    image = Image.new("RGBA", (S, S), (0, 0, 0, 0))

    # Back sheet: a warm radial glow behind the flame's core.
    cx, cy = flame(0.5)[0][0], 0.62 * S
    glow = Image.radial_gradient("L").resize((int(1.3 * S), int(1.3 * S)))
    glow = glow.crop((int(0.65 * S - cx), int(0.65 * S - cy), int(0.65 * S - cx) + S, int(0.65 * S - cy) + S))
    back = Image.composite(Image.new("RGBA", (S, S), BACK_EDGE + (255,)),
                           Image.new("RGBA", (S, S), BACK_CENTER + (255,)), glow)
    image.paste(back, (0, 0), tile)

    def sheet(color, scale, plate=False):
        hole = _mask(lambda d: d.polygon(flame(scale), fill=255))
        mask = ImageChops.subtract(tile, hole)
        shadow = _shift(mask, 0.010 * S, 0.018 * S).filter(ImageFilter.GaussianBlur(0.016 * S))
        shadow = ImageChops.multiply(shadow, tile).point(lambda v: int(v * 0.55))
        image.alpha_composite(Image.merge("RGBA", (*(Image.new("L", (S, S), 0),) * 3, shadow)))
        edge = ImageChops.multiply(_shift(mask, 0.004 * S, 0.007 * S), tile)  # the sheet's thickness
        dark = tuple(int(c * 0.62) for c in (PLATE_BOTTOM if plate else color))
        _fill(dark, edge, image)
        if plate:  # a subtle top-to-bottom sheen on the front plate
            grad = Image.linear_gradient("L").resize((S, S))
            face = Image.composite(Image.new("RGBA", (S, S), PLATE_BOTTOM + (255,)),
                                   Image.new("RGBA", (S, S), PLATE_TOP + (255,)), grad)
            image.paste(face, (0, 0), mask)
        else:
            _fill(color, mask, image)

    for color, scale in SHEETS:
        sheet(color, scale)
    sheet(None, 1.0, plate=True)
    return image


def main() -> None:
    big = render()
    png = big.resize((256, 256), Image.LANCZOS)
    png.save(ROOT / "src" / "layerforge_l1" / "app" / "static" / "logo.png", optimize=True)
    sizes = [16, 24, 32, 48, 64, 128, 256]
    for ico in (ROOT / "packaging" / "LayerForge.ico", ROOT / "src" / "layerforge_l1" / "app" / "static" / "logo.ico"):
        big.resize((256, 256), Image.LANCZOS).save(ico, sizes=[(s, s) for s in sizes])
    if len(sys.argv) > 1:
        out = Path(sys.argv[1])
        out.mkdir(parents=True, exist_ok=True)
        big.resize((1024, 1024), Image.LANCZOS).save(out / "logo_1024.png")
        sheet = Image.new("RGBA", (sum(sizes) + 20 * len(sizes) + 20, 300), (245, 245, 245, 255))
        dark = Image.new("RGBA", sheet.size, (30, 30, 30, 255))
        x = 20
        for s in sizes:
            icon = big.resize((s, s), Image.LANCZOS)
            sheet.alpha_composite(icon, (x, 20))
            dark.alpha_composite(icon, (x, 20))
            x += s + 20
        both = Image.new("RGBA", (sheet.width, 600))
        both.paste(sheet, (0, 0))
        both.paste(dark, (0, 300))
        both.save(out / "logo_sizes.png")


if __name__ == "__main__":
    main()
