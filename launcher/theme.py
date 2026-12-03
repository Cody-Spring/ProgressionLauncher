"""RimWorld-style theme colours, fonts, title bar painting and drawn images (Canvas2D, glyphs)."""
from __future__ import annotations

import base64
import sys
import tkinter as tk

from .system import asset_path


# ---------------------------------------------------------------------------
# RimWorld-style theme. Colours are sampled from RimWorld's own windows: a navy
# window, slate buttons with a thin grey edge and small rounded corners, dark
# text fields that light up cyan when focused, and a thin gold scroll thumb.
# Rounded shapes are drawn into small anti-aliased PNG images at startup and
# stretched by ttk. The logo and shared glyphs ship at their display sizes.
# ---------------------------------------------------------------------------
UI_FONT = "Arial" if sys.platform == "win32" else ("Helvetica" if sys.platform == "darwin" else "DejaVu Sans")


class Rim:
    BG = "#141f2f"             # window background
    PANEL = "#101926"          # list and details panels
    PANEL_EDGE = "#323c48"
    PANEL_HEADER = "#1b2635"
    ROW_ALT = "#131d2b"
    SELECT = "#2b3f57"
    SELECT_EDGE = "#6d8aa6"
    BUTTON = "#333c45"
    BUTTON_EDGE = "#818389"
    BUTTON_HOVER = "#3e4852"
    BUTTON_HOVER_EDGE = "#b2b8bc"
    BUTTON_PRESSED = "#283038"
    BUTTON_DISABLED = "#232a32"
    BUTTON_DISABLED_EDGE = "#4a5058"
    ACCENT = "#24505a"
    ACCENT_EDGE = "#67b5bf"
    ACCENT_HOVER = "#2c606b"
    FOUND = "#6e5320"
    FOUND_EDGE = "#e0ad55"
    FOUND_HOVER = "#82632a"
    DANGER = "#3a2629"         # Unsubscribe and Delete: slate-red, quieter than the accent
    DANGER_EDGE = "#a35a55"
    DANGER_HOVER = "#4a2d30"
    DANGER_HOVER_EDGE = "#e88b80"
    FIELD = "#282b32"
    FIELD_EDGE = "#545961"
    FOCUS = "#aef4ff"
    SCROLL_TRACK = "#151a23"
    SCROLL_THUMB = "#a17d3e"
    SCROLL_THUMB_HOVER = "#c29a55"
    CYAN = "#33ccd9"
    GOLD = "#f2b35d"
    TEXT = "#ffffff"
    BODY = "#dde2e6"
    MUTED = "#8f979f"
    DIM = "#6a727a"
    TOOLTIP = "#1b2433"
    TOOLTIP_EDGE = "#6a7079"
    LOG = "#0c131d"
    RADIUS = 3


def _hex_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def apply_window_title_bar(window) -> bool:
    """Paint a window's Windows title bar navy with white text, like the rest of the launcher.

    Windows 11 takes the exact caption colour; Windows 10 (build 1809+) gets its dark title bar.
    Other systems, and windows without a title bar, are left alone."""
    if sys.platform != "win32":
        return False
    try:
        if window.wm_overrideredirect():
            return False
        import ctypes
        user32, dwmapi = ctypes.windll.user32, ctypes.windll.dwmapi
        hwnd = user32.GetParent(window.winfo_id()) or window.winfo_id()

        def set_attribute(attribute: int, value: int) -> bool:
            data = ctypes.c_int(value)
            return dwmapi.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(data), ctypes.sizeof(data)) == 0

        def colorref(color: str) -> int:
            r, g, b = _hex_rgb(color)
            return r | (g << 8) | (b << 16)

        # DWMWA_USE_IMMERSIVE_DARK_MODE is 20, or 19 on Windows 10 builds before 20H1.
        dark = set_attribute(20, 1) or set_attribute(19, 1)
        caption = set_attribute(35, colorref(Rim.BG))          # DWMWA_CAPTION_COLOR (Windows 11)
        set_attribute(36, colorref(Rim.TEXT))                  # DWMWA_TEXT_COLOR
        set_attribute(34, colorref(Rim.PANEL_EDGE))            # DWMWA_BORDER_COLOR
        if dark and not caption:
            # Windows 10 repaints the frame only when told it changed. Windows 11 needs no nudge, and a nudge
            # there can undo a position a dialog has just been given.
            user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020)
        return bool(dark or caption)
    except (OSError, AttributeError, ValueError, tk.TclError):
        return False


def png_rgba(width: int, height: int, pixels: list[tuple[int, int, int, int]]) -> bytes:
    """Encode RGBA pixels (row by row) as a PNG without any image library."""
    import struct
    import zlib

    raw = bytearray()
    for y in range(height):
        raw.append(0)
        for r, g, b, a in pixels[y * width:(y + 1) * width]:
            raw += bytes((r, g, b, a))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b"")


class Canvas2D:
    """A tiny anti-aliased rasteriser: rounded boxes, circles and thick lines, composited over transparency."""

    def __init__(self, width: int, height: int) -> None:
        self.width, self.height = width, height
        self.pixels = [(0.0, 0.0, 0.0, 0.0)] * (width * height)

    def _blend(self, index: int, color: tuple[int, int, int], alpha: float) -> None:
        if alpha <= 0:
            return
        r, g, b, a = self.pixels[index]
        out = alpha + a * (1 - alpha)
        if out <= 0:
            return
        mix = [(color[c] * alpha + (r, g, b)[c] * a * (1 - alpha)) / out for c in range(3)]
        self.pixels[index] = (mix[0], mix[1], mix[2], out)

    def _shape(self, distance, color: str, opacity: float = 1.0) -> None:
        rgb = _hex_rgb(color)
        for y in range(self.height):
            for x in range(self.width):
                coverage = max(0.0, min(1.0, 0.5 - distance(x + 0.5, y + 0.5)))
                if coverage:
                    self._blend(y * self.width + x, rgb, coverage * opacity)

    def rounded_rect(self, x0: float, y0: float, x1: float, y1: float, radius: float, fill: str,
                     edge: str | None = None, edge_width: float = 1.0, opacity: float = 1.0) -> None:
        cx, cy, hw, hh = (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2, (y1 - y0) / 2

        def distance(px: float, py: float, inset: float = 0.0) -> float:
            r = max(0.0, radius - inset)
            qx = abs(px - cx) - (hw - inset - r)
            qy = abs(py - cy) - (hh - inset - r)
            outside = ((max(qx, 0.0) ** 2 + max(qy, 0.0) ** 2) ** 0.5)
            return outside + min(max(qx, qy), 0.0) - r

        if edge:
            self._shape(distance, edge, opacity)
            self._shape(lambda px, py: distance(px, py, edge_width), fill, opacity)
        else:
            self._shape(distance, fill, opacity)

    def circle(self, cx: float, cy: float, radius: float, fill: str, edge: str | None = None, edge_width: float = 1.0) -> None:
        def distance(px: float, py: float, inset: float = 0.0) -> float:
            return ((px - cx) ** 2 + (py - cy) ** 2) ** 0.5 - (radius - inset)

        if edge:
            self._shape(distance, edge)
            self._shape(lambda px, py: distance(px, py, edge_width), fill)
        else:
            self._shape(distance, fill)

    def line(self, points: list[tuple[float, float]], width: float, color: str) -> None:
        segments = list(zip(points, points[1:]))

        def distance(px: float, py: float) -> float:
            best = 1e9
            for (ax, ay), (bx, by) in segments:
                dx, dy = bx - ax, by - ay
                length = dx * dx + dy * dy
                t = 0.0 if not length else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length))
                best = min(best, ((px - ax - t * dx) ** 2 + (py - ay - t * dy) ** 2) ** 0.5)
            return best - width / 2

        self._shape(distance, color)

    def photo(self, master) -> tk.PhotoImage:
        pixels = [(round(r), round(g), round(b), round(a * 255)) for r, g, b, a in self.pixels]
        data = base64.b64encode(png_rgba(self.width, self.height, pixels)).decode("ascii")
        return tk.PhotoImage(master=master, data=data, format="png")


def ui_glyph(widget, name: str) -> tk.PhotoImage:
    # A Tk image belongs to one interpreter. Rows, filter chips and legends share it.
    root = widget._root()
    images = root.__dict__.setdefault("_glyph_images", {})
    if name not in images:
        images[name] = tk.PhotoImage(master=root, file=str(asset_path(f"assets/{name}.png")))
    return images[name]


def rim_box_image(master, fill: str, edge: str | None, *, size: int = 16, radius: float = Rim.RADIUS,
                  edge_width: float = 1.0) -> tk.PhotoImage:
    """A small rounded box for nine-slice stretching."""
    canvas = Canvas2D(size, size)
    canvas.rounded_rect(0, 0, size, size, radius, fill, edge, edge_width)
    return canvas.photo(master)


def stretch_skin(master, source, width: int, height: int) -> tk.PhotoImage:
    """Extend the uniform middle row and column in Tk, preserving the corner pixels."""
    sw, sh = source.width(), source.height()
    def spans(src, dst):
        if src == dst:
            return [(0, src, 0, dst)]
        cap = min(src // 2, dst // 2)
        return [(0, cap, 0, cap), (src // 2, src // 2 + 1, cap, dst - cap),
                (src - cap, src, dst - cap, dst)]
    image = tk.PhotoImage(master=master, width=width, height=height)
    for x0, x1, left, right in spans(sw, width):
        for y0, y1, top, bottom in spans(sh, height):
            if right > left and bottom > top:
                image.tk.call(image, "copy", source, "-from", x0, y0, x1, y1, "-to", left, top, right, bottom)
    return image


def rim_shape_image(master, width: int, height: int, fill: str, edge: str | None = None, *,
                    radius: float = Rim.RADIUS, edge_width: float = 1.0) -> tk.PhotoImage:
    """Cache each control's backgrounds at its current size and share the corner skins."""
    owner = master.winfo_toplevel()
    if getattr(master, "_rim_size", None) != (width, height):
        master._rim_size = (width, height)
        master._rim_shape_images = {}
    cache = master._rim_shape_images
    key = (fill, edge, radius, edge_width)
    image = cache.get(key)
    if image is None:
        skins = owner.__dict__.setdefault("_rim_box_skins", {})
        if key not in skins:
            skins[key] = rim_box_image(owner, fill, edge, radius=radius, edge_width=edge_width)
        image = stretch_skin(owner, skins[key], max(1, width), max(1, height))
        cache[key] = image
    return image


def spinner_frames(master, *, size: int = 18, color: str = Rim.TEXT, background: str = Rim.BUTTON, count: int = 12) -> list:
    """Draw a ring of fading dots as PhotoImage frames, blended onto the button background."""
    import math

    fg, bg = _hex_rgb(color), _hex_rgb(background)
    dots, ring, dot_radius = 8, size * 0.34, size * 0.11
    centre = (size - 1) / 2
    # All frames use the same dot positions. Only their brightness changes.
    coverage = [[] for _ in range(size * size)]
    for dot in range(dots):
        angle = 2 * math.pi * dot / dots - math.pi / 2
        cx, cy = centre + ring * math.cos(angle), centre + ring * math.sin(angle)
        for y in range(max(0, int(cy - dot_radius - 1)), min(size, math.ceil(cy + dot_radius + 1))):
            for x in range(max(0, int(cx - dot_radius - 1)), min(size, math.ceil(cx + dot_radius + 1))):
                alpha = min(1.0, dot_radius + 0.5 - math.hypot(x - cx, y - cy))
                if alpha > 0:
                    coverage[y * size + x].append((dot, alpha))
    frames = []
    for frame in range(count):
        head = frame * dots / count
        strength = [1 - 0.8 * ((head - dot) % dots) / dots for dot in range(dots)]
        pixels = bytearray(bytes(bg) * (size * size))
        for index, contributions in enumerate(coverage):
            if contributions:
                blend = max(alpha * strength[dot] for dot, alpha in contributions)
                pixels[3*index:3*index+3] = bytes(round(b + (f - b) * blend) for b, f in zip(bg, fg))
        ppm = f"P6\n{size} {size}\n255\n".encode("ascii") + pixels
        frames.append(tk.PhotoImage(master=master, data=ppm, format="PPM"))
    return frames
