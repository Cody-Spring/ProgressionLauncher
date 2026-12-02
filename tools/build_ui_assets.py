"""Regenerate the launcher's small PNG assets from the original art (requires Pillow)."""
from pathlib import Path
from math import sin, cos, pi

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"
SIZE = 20
SCALE = 8


def glyph(name):
    image = Image.new("RGBA", (SIZE * SCALE, SIZE * SCALE))
    draw = ImageDraw.Draw(image)

    def coords(values):
        return tuple(round(value * SCALE) for value in values)

    def line(values, color, width=2):
        points = coords(values)
        draw.line(points, fill=color, width=round(width * SCALE), joint="curve")
        radius = width * SCALE / 2
        for x, y in (points[:2], points[-2:]):
            draw.ellipse((x-radius, y-radius, x+radius, y+radius), fill=color)

    def oval(box, fill=None, outline=None, width=1):
        draw.ellipse(coords(box), fill, outline, width=round(width * SCALE))

    def poly(points, fill):
        draw.polygon(coords(points), fill=fill)

    if name in ("check", "check-off"):
        line((3.2, 10, 7.7, 14.2, 16.8, 5.2), "#72da69" if name == "check" else "#8491a1", 2.7)
    elif name == "caution":
        poly((10, 1.7, 19, 17.8, 1, 17.8), "#efc94b")
        line((10, 7, 10, 11.7), "#332a16", 2)
        oval((9, 13.5, 11, 15.5), "#332a16")
    elif name in ("disabled", "unpacked"):
        color = "#acb6c1" if name == "disabled" else "#bb96f6"
        oval((2.5, 2.5, 17.5, 17.5), outline=color, width=1.8)
        line((5.2, 14.8, 14.8, 5.2) if name == "disabled" else (6, 10, 14, 10), color)
    elif name in ("missing", "download"):
        color = "#f5a367" if name == "missing" else "#e8c33c"
        line((10, 2.6, 10, 11.5), color, 2.5)
        poly((4.3, 9, 15.7, 9, 10, 15), color)
        line((3, 17.3, 17, 17.3), color, 1.8)
    elif name == "game":
        poly((10, 2, 18, 10, 10, 18, 2, 10), "#a4caff")
        poly((10, 3.8, 16.2, 10, 10, 16.2, 3.8, 10), "#609beb")
    elif name == "homebrew":
        points = []
        for index in range(10):
            angle = index * pi / 5 - pi / 2
            radius = 8.8 if index % 2 == 0 else 4
            points.extend((10 + radius*cos(angle), 10.4 + radius*sin(angle)))
        poly(points, "#c7a3ff")
    elif name in ("resubscribe", "refresh", "refresh-off"):
        color = {"refresh": "#f2f5f8", "refresh-off": "#8593a3", "resubscribe": "#f58778"}[name]
        draw.arc(coords((3, 3, 17, 17)), 0, 274, color, width=2*SCALE)
        poly((9.4, 0.5, 15, 4.1, 9.4, 8), color)
    elif name in ("extras", "changed", "loading", "waiting"):
        color = {"waiting": "#f2b35d", "loading": "#9aa5b1"}.get(name, "#71a6f0")
        oval((3, 3, 17, 17), outline=color, width=2)
        if name in ("extras", "changed"):
            line((6.5, 10, 13.5, 10), color)
            if name == "extras":
                line((10, 6.5, 10, 13.5), color)
        elif name == "waiting":
            line((10, 5.5, 10, 10, 13.5, 12), color)
    elif name in ("added", "removed", "failed"):
        color = "#7fd48f" if name == "added" else "#f08a7e"
        if name == "failed":
            line((5, 5, 15, 15), color, 2.4)
            line((15, 5, 5, 15), color, 2.4)
        else:
            line((4, 10, 16, 10), color, 2.4)
            if name == "added":
                line((10, 4, 10, 16), color, 2.4)
    elif name == "local":
        poly((1.5, 4, 7.8, 4, 9.8, 6.1, 18.5, 6.1, 18.5, 16.5, 1.5, 16.5), "#d49d32")
        draw.rounded_rectangle(coords((1.5, 7.5, 18.5, 16.5)), radius=SCALE, fill="#f2c350")
        line((3, 8, 17, 8), "#ffdb81", 0.8)
    elif name.startswith("steam"):
        oval((1.3, 1.3, 18.7, 18.7), "#213e57", "#81c6f3", 1.15)
        line((7.1, 13, 12.8, 7.7), "#e5f2ff", 3)
        oval((9.7, 4.2, 16.5, 11), "#213e57", "#e5f2ff", 1.55)
        oval((4.4, 10.7, 9.8, 16.1), "#213e57", "#e5f2ff", 1.3)
        line((2.1, 10.7, 7.2, 13.5), "#e5f2ff", 1.8)
        if name == "steam-missing":
            image.putalpha(image.getchannel("A").point(lambda alpha: round(alpha * .56)))
    return image


def launcher_icon():
    """Draw the Progression P on its navy tile at the largest native app-icon size."""
    size = 1024
    tile = Image.new("RGBA", (size, size))
    draw = ImageDraw.Draw(tile)
    draw.rounded_rectangle((48, 48, 975, 975), radius=190, fill="#121d2b", outline="#607487", width=15)
    draw.rounded_rectangle((76, 76, 947, 947), radius=164, fill="#1b2a3c")
    # Flat left stem, rounded bowl and square counter echo the wordmark.
    mask = Image.new("L", tile.size)
    shape = ImageDraw.Draw(mask)
    shape.rounded_rectangle((270, 230, 772, 613), radius=188, fill=255)
    shape.rectangle((270, 230, 505, 613), fill=255)
    shape.rounded_rectangle((270, 230, 406, 785), radius=28, fill=255)
    shape.rounded_rectangle((405, 355, 637, 488), radius=62, fill=0)
    shape.rectangle((405, 355, 507, 488), fill=0)
    ink = Image.new("RGB", tile.size)
    brush = ImageDraw.Draw(ink)
    for y in range(size):
        t = max(0, min(1, (y - 230) / 555))
        brush.line((0, y, size, y), fill=tuple(round(v - d*t) for v, d in ((252, 44), (225, 66), (152, 70))))
    tile.paste(ink, mask=mask)
    return tile


def prog_logo():
    """Cody's progLogo.png: the window and exe icon. Its white corners become transparent."""
    with Image.open(ASSETS / "progLogo.png") as source:
        logo = source.convert("RGBA")
    width, height = logo.size
    for corner in ((0, 0), (width - 1, 0), (0, height - 1), (width - 1, height - 1)):
        ImageDraw.floodfill(logo, corner, (0, 0, 0, 0), thresh=40)
    return logo


def main():
    ASSETS.mkdir(exist_ok=True)
    icon = launcher_icon()
    icon.save(ASSETS / "launcher.icns")
    logo = prog_logo()
    logo.save(ASSETS / "launcher.png", optimize=True)
    # The ICO keeps the logo's own pixels at 48 px and below, and scales up for the larger sizes.
    sizes = (16, 24, 32, 48, 64, 128, 256)
    frames = [logo.resize((s, s), Image.Resampling.LANCZOS) if s != logo.width else logo for s in sizes]
    frames[-1].save(ASSETS / "launcher.ico", sizes=[(s, s) for s in sizes], append_images=frames[:-1])
    with Image.open(ROOT / "progression_logo.png") as logo:
        logo.convert("RGBA").resize((258, 37), Image.Resampling.LANCZOS).save(ASSETS / "header.png", optimize=True)
    for name in ("check", "caution", "disabled", "missing", "game", "homebrew", "unpacked", "resubscribe",
                 "refresh", "refresh-off", "steam", "steam-missing", "local", "extras", "changed", "loading",
                 "waiting", "added", "removed", "failed", "check-off", "download"):
        glyph(name).resize((SIZE, SIZE), Image.Resampling.LANCZOS).save(ASSETS / f"{name}.png", optimize=True)
    for front, back in (("local", "steam"), ("steam", "local"), ("steam-missing", "local")):
        stack = Image.new("RGBA", (28*SCALE, 22*SCALE))
        behind = glyph(back).resize((15*SCALE, 15*SCALE), Image.Resampling.LANCZOS)
        behind.putalpha(behind.getchannel("A").point(lambda alpha: round(alpha * .62)))
        stack.alpha_composite(behind, (12*SCALE, 0))
        stack.alpha_composite(glyph(front).resize((18*SCALE, 18*SCALE), Image.Resampling.LANCZOS), (0, 4*SCALE))
        stack.resize((28, 22), Image.Resampling.LANCZOS).save(ASSETS / f"{front}-dual.png", optimize=True)


if __name__ == "__main__":
    main()

