"""Small Tk widgets and helpers: tooltips, IconButton, ProgressButton, SettingsTabs, PackStatusLine, thumbnails."""
from __future__ import annotations

import concurrent.futures
import io
import os
import re
import threading
import tkinter as tk
import tkinter.font as tkfont
from dataclasses import dataclass, field
from pathlib import Path
from tkinter import ttk

try:
    from PIL import Image, PngImagePlugin
except ImportError:
    Image = None

from .system import mod_folder_key
from .theme import Rim, UI_FONT, rim_shape_image, ui_glyph


class DetailWriter:
    """Fills the MOD DETAILS text: paragraphs, small headings, label/value rows with a copy button,
    and dependency chips. Click targets are text tags; their commands are in `links`."""

    def __init__(self, text: tk.Text) -> None:
        self.text = text
        self.links: dict[str, object] = {}
        self.started = False
        self.in_chips = False
        text.configure(state="normal")
        text.delete("1.0", "end")

    def _link(self, command) -> str:
        tag = f"link{len(self.links)}"
        self.links[tag] = command
        return tag

    def _gap(self) -> None:
        if self.started:
            self.text.insert("end", "\n")
        self.started = True

    def paragraph(self, content: str, tag: str = "body") -> None:
        self._gap()
        self.text.insert("end", content, (tag,))

    def note(self, content: str, kind: str) -> None:
        self._gap()
        self.text.insert("end", content, (f"note-{kind}",))

    def heading(self, content: str) -> None:
        self._gap()
        self.text.insert("end", content.upper(), ("heading",))

    def field(self, key: str, value: str, *, copy: str | None = None, open_command=None) -> None:
        self._gap()
        self.text.insert("end", key, ("key",))
        self.text.insert("end", "\t")
        tags = ("value",) + (("link", self._link(open_command)) if open_command else ())
        self.text.insert("end", value, tags)
        if copy is not None:
            def copy_value(value=copy, key=key):
                self.text.clipboard_clear()
                self.text.clipboard_append(value)
                tooltip_flash(self.text, f"Copied {key.lower()}")
            self.text.insert("end", "\u00a0\u00a0⧉", ("copy", "link", self._link(copy_value)))

    def chip(self, label: str, kind: str, command=None) -> None:
        if not self.in_chips:
            self._gap()
            self.in_chips = True
        mark = {"ok": "✓", "inactive": "●", "missing": "✕", "game": "◆"}.get(kind, "")
        tags = ("chips", f"chip-{kind}") + (("link", self._link(command)) if command else ())
        self.text.insert("end", f" {mark} {label} ".replace(" ", "\u00a0"), tags)  # chips never break inside
        self.text.insert("end", "  ", ("chips",))

    def end_chips(self) -> None:
        self.in_chips = False

    def finish(self) -> None:
        self.text.configure(state="disabled")
        self.text.yview_moveto(0)


def tooltip_flash(widget, message: str, ms: int = 900) -> None:
    """A brief note by the pointer, e.g. after copying a value."""
    try:
        tip = tk.Toplevel(widget)
        tip.wm_overrideredirect(True)
        x, y = widget.winfo_pointerx() + 12, widget.winfo_pointery() + 10
        tip.wm_geometry(f"+{x}+{y}")
        tk.Label(tip, text=message, bg=Rim.TOOLTIP, fg=Rim.TEXT, bd=0, padx=8, pady=3, font=(UI_FONT, 9),
                 highlightthickness=1, highlightbackground=Rim.TOOLTIP_EDGE).pack()
        tip.after(ms, tip.destroy)
    except tk.TclError:
        pass


class HoverTooltip:
    def __init__(self, widget: tk.Widget, text_provider) -> None:
        self.widget = widget
        self.text_provider = text_provider
        self.window: tk.Toplevel | None = None
        self.timer = None
        widget.bind("<Enter>", self.schedule, add="+")
        widget.bind("<Leave>", self.hide, add="+")
        widget.bind("<ButtonPress>", self.hide, add="+")
        widget.bind("<Unmap>", self.hide, add="+")

    def schedule(self, _event=None):
        self.hide()
        self.timer = self.widget.after(400, self.show)

    def show(self, _event=None) -> None:
        self.timer = None
        if self.window is not None:
            return
        text = self.text_provider() if callable(self.text_provider) else str(self.text_provider)
        if not text:
            return
        x = self.widget.winfo_rootx()
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
        self.window = tk.Toplevel(self.widget)
        self.window.wm_overrideredirect(True)
        tk.Label(
            self.window,
            text=text,
            justify="left",
            wraplength=440,
            bg=Rim.TOOLTIP,
            fg=Rim.TEXT,
            relief="flat",
            borderwidth=0,
            highlightthickness=1,
            highlightbackground=Rim.TOOLTIP_EDGE,
            padx=10,
            pady=8,
            font=(UI_FONT, 10),
        ).pack()

        self.window.update_idletasks()
        x = min(x, self.widget.winfo_screenwidth() - self.window.winfo_reqwidth())
        if y + self.window.winfo_reqheight() > self.widget.winfo_screenheight():
            y = self.widget.winfo_rooty() - self.window.winfo_reqheight() - 4
        self.window.wm_geometry(f"+{max(0, x)}+{max(0, y)}")

    def hide(self, _event=None) -> None:
        if self.timer is not None:
            self.widget.after_cancel(self.timer)
            self.timer = None
        if self.window is not None:
            self.window.destroy()
            self.window = None


def window_frame_position(window) -> tuple[int, int]:
    """A toplevel's outer (frame) position, the same coordinates geometry("+x+y") sets."""
    match = re.search(r"([+-])(-?\d+)([+-])(-?\d+)$", window.geometry())
    if match:
        x, y = int(match.group(2)), int(match.group(4))
        if match.group(1) == "+" and match.group(3) == "+":
            return x, y
    return window.winfo_x(), window.winfo_y()


class SettingsTabs(ttk.Frame):
    """Tabs drawn as RimWorld buttons: the open one is teal. The pages share one spot, so the window
    keeps the size of the largest page instead of jumping as you switch."""

    def __init__(self, parent) -> None:
        super().__init__(parent)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        self.bar = ttk.Frame(self)
        self.bar.grid(row=0, column=0, sticky="w")
        self.pages: list[tk.Widget] = []
        self.buttons: dict[str, ttk.Button] = {}
        self.current: tk.Widget | None = None
        self.on_change = None

    def add(self, page, *, text: str) -> None:
        button = ttk.Button(self.bar, text=text, command=lambda: self.select(page))
        button.pack(side="left", padx=(0, 6))
        self.buttons[str(page)] = button
        self.pages.append(page)
        page.grid(in_=self, row=1, column=0, sticky="nsew")
        if self.current is None:
            self.select(page)
        else:
            page.lower(self.current)

    def select(self, page=None):
        """With a page, open it; without one, return the open page's name (like ttk.Notebook)."""
        if page is None:
            return str(self.current) if self.current is not None else ""
        page = self.nametowidget(str(page)) if isinstance(page, str) else page
        changed = page is not self.current
        self.current = page
        page.tkraise()
        for name, button in self.buttons.items():
            button.configure(style="Accent.TButton" if name == str(page) else "TButton")
        if changed and self.on_change is not None:
            self.on_change()

    def tab_names(self) -> list[str]:
        return [button.cget("text") for button in self.buttons.values()]


class IconButton(tk.Canvas):
    """The refresh icon on a RimWorld-style button."""
    WIDTH, HEIGHT = 34, 30

    def __init__(self, parent, command, *, enabled: bool = True):
        super().__init__(parent, width=self.WIDTH, height=self.HEIGHT, bg=Rim.BG, highlightthickness=0, bd=0, takefocus=True)
        self.command = command
        self.enabled = enabled
        self.hover = False
        self.bind("<Button-1>", self.invoke)
        self.bind("<Return>", self.invoke)
        self.bind("<space>", self.invoke)
        self.bind("<Enter>", lambda _event: self._set_hover(True))
        self.bind("<Leave>", lambda _event: self._set_hover(False))
        self.bind("<FocusIn>", lambda _event: self._draw())
        self.bind("<FocusOut>", lambda _event: self._draw())
        self.set_enabled(enabled)

    def _set_hover(self, hover: bool) -> None:
        self.hover = hover
        self._draw()

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = enabled
        self.configure(cursor="hand2" if enabled else "arrow")
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        if not self.enabled:
            fill, edge = Rim.BUTTON_DISABLED, Rim.BUTTON_DISABLED_EDGE
        elif self.hover:
            fill, edge = Rim.BUTTON_HOVER, Rim.BUTTON_HOVER_EDGE
        else:
            fill, edge = Rim.BUTTON, Rim.FOCUS if self.focus_get() is self else Rim.BUTTON_EDGE
        self.create_image(0, 0, anchor="nw", image=rim_shape_image(self, self.WIDTH, self.HEIGHT, fill, edge))
        self.create_image(self.WIDTH // 2, self.HEIGHT // 2, image=ui_glyph(self, "refresh" if self.enabled else "refresh-off"))

    def invoke(self, _event=None):
        if self.enabled:
            self.command()
        return "break"


class ProgressButton(tk.Canvas):
    def __init__(self, parent: tk.Widget, command) -> None:
        super().__init__(
            parent,
            height=42,
            bg=Rim.BG,
            takefocus=True,
            highlightthickness=0,
            borderwidth=0,
            cursor="hand2",
        )
        self.command = command
        self.button_text = "PLAY NOW"
        self.button_state = "normal"
        self.progress_mode = "idle"
        self.progress_fraction = 0.0
        self.animation_position = -0.25
        self.animation_id: str | None = None
        self.hover = False
        self.tone = "gold"
        self.base_item = self.create_image(0, 0, anchor="nw")
        self.bar_item = self.create_rectangle(0, 0, 1, 1, outline="")
        self.caption_item = self.create_text(0, 0, font=(UI_FONT, 14, "bold"))
        self.bind("<Enter>", lambda _event: self._set_hover(True))
        self.bind("<Leave>", lambda _event: self._set_hover(False))
        self.bind("<FocusIn>", lambda _event: self._draw())
        self.bind("<FocusOut>", lambda _event: self._draw())
        self.bind("<Button-1>", self._clicked)
        self.bind("<Return>", self._clicked)
        self.bind("<space>", self._clicked)
        self.bind("<Configure>", lambda _event: self._draw())

    def configure(self, cnf=None, **kwargs):
        if cnf:
            kwargs.update(cnf)
        text = kwargs.pop("text", None)
        state = kwargs.pop("state", None)
        if text is not None:
            self.button_text = str(text)
        if state is not None:
            self.button_state = str(state)
            super().configure(cursor="hand2" if self.button_state == "normal" else "arrow")
        if kwargs:
            super().configure(**kwargs)
        self._draw()

    config = configure

    def _clicked(self, _event=None) -> None:
        if self.button_state == "normal":
            self.command()

    def _set_hover(self, hover: bool) -> None:
        self.hover = hover
        self._draw()

    GOLD, GOLD_HOVER, GOLD_EDGE = "#e9a94f", "#f5bd66", "#ffdc9a"
    # (fill, hover, edge). Green: Progression is all there. Blue: all there, with your own
    # changes on top. Yellow: mods are missing. Gold: still checking.
    TONES = {
        "gold": (GOLD, GOLD_HOVER, GOLD_EDGE),
        "green": ("#5bbd57", "#70cf6b", "#aee9a8"),
        "blue": ("#5a92e6", "#71a6f0", "#b3cff8"),
        "yellow": ("#e8c33c", "#f3d35a", "#fbe7a0"),
    }

    def set_tone(self, tone: str) -> None:
        tone = tone if tone in self.TONES else "gold"
        if tone != self.tone:
            self.tone = tone
            self._draw()

    def start_indeterminate(self) -> None:
        self.stop_animation()
        self.progress_mode = "indeterminate"
        self.animation_position = -0.25
        self._animate()

    def set_progress(self, completed: int, total: int) -> None:
        self.stop_animation()
        self.progress_mode = "determinate"
        self.progress_fraction = min(max(completed / max(total, 1), 0.0), 1.0)
        self._draw()

    def reset(self) -> None:
        self.stop_animation()
        self.progress_mode = "idle"
        self.progress_fraction = 0.0
        self._draw()

    def stop_animation(self) -> None:
        if self.animation_id is not None:
            self.after_cancel(self.animation_id)
            self.animation_id = None

    def _animate(self) -> None:
        self.animation_position += 0.025
        if self.animation_position > 1.0:
            self.animation_position = -0.25
        self.draw_progress()
        self.animation_id = self.after(40, self._animate)

    def _draw(self) -> None:
        width, height = self.winfo_width(), self.winfo_height()
        busy = self.button_state != "normal"
        if width > 1 and height > 1:
            if busy:
                fill, edge = Rim.BUTTON, Rim.BUTTON_EDGE
            else:
                base, hover, tone_edge = self.TONES[self.tone]
                fill = hover if self.hover else base
                edge = Rim.FOCUS if self.focus_get() is self else tone_edge
            self.itemconfigure(self.base_item, image=rim_shape_image(self, width, height, fill, edge, radius=4, edge_width=1.5))
        self.coords(self.caption_item, width // 2, height // 2)
        self.itemconfigure(self.caption_item, text=self.button_text, fill=Rim.TEXT if busy else "#1c1a16")
        self.draw_progress()

    def draw_progress(self):
        width, height = self.winfo_width(), self.winfo_height()
        if self.progress_mode == "idle":
            self.itemconfigure(self.bar_item, state="hidden")
            return
        inner = max(0, width - 8)
        if self.progress_mode == "determinate":
            start, end, color = 4, 4 + inner * self.progress_fraction, Rim.CYAN
        else:
            segment = max(24, int(inner * 0.25))
            start = 4 + (inner + segment) * self.animation_position - segment
            end, color = min(start + segment, 4 + inner), Rim.CYAN
            start = max(start, 4)
        self.coords(self.bar_item, start, height - 8, max(start, end), height - 4)
        self.itemconfigure(self.bar_item, state="normal", fill=color)


def on_ui(app, callback):
    """Take a coherent snapshot of Tk state from a worker, or run directly on Tk."""
    if threading.current_thread() is threading.main_thread():
        return callback()
    result = concurrent.futures.Future()

    def run():
        try:
            result.set_result(callback())
        except Exception as exc:
            result.set_exception(exc)

    if not app.app_closing:
        app.after(0, run)
    while not app.app_closing:
        if concurrent.futures.wait([result], timeout=0.2).done:
            return result.result()
    from .steamcmd import SetupCancelled
    raise SetupCancelled("Launcher is closing.")


def background_read(fn, *args):
    """Run one blocking read without crossing Tk threads or holding up shutdown."""
    result = concurrent.futures.Future()

    def read():
        try:
            result.set_result(fn(*args))
        except Exception as exc:
            result.set_exception(exc)

    threading.Thread(target=read, daemon=True).start()
    return result


def read_mod_thumbnail(folder: Path, cached_keys: frozenset):
    about = folder / "About"
    for name in ("Preview.png", "preview.png", "Preview.PNG"):
        preview = about / name
        try:
            stat = preview.stat()
        except OSError:
            continue
        key = (preview, stat.st_mtime_ns, stat.st_size)
        if key in cached_keys:
            return key, None
        if Image is None:
            return key, preview  # Source installations with Tk alone.
        try:
            with PngImagePlugin.PngImageFile(preview) as image:
                # Limit peak memory even for a malformed or unusually large preview.
                if image.width * image.height > 32_000_000:
                    return key, None
                if image.mode not in ("RGB", "RGBA") or "transparency" in image.info:
                    image = image.convert("RGBA")
                image.thumbnail((250, 170), Image.Resampling.LANCZOS, reducing_gap=3)
                # Tk can display opaque RGB directly, with no second PNG encode/decode.
                if image.mode == "RGB":
                    header = f"P6\n{image.width} {image.height}\n255\n".encode("ascii")
                    return key, header + image.tobytes()
                with io.BytesIO() as output:
                    image.save(output, format="PNG", compress_level=1)
                    return key, output.getvalue()
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            return key, None
    return None, None


def mod_folder_snapshot(folders) -> frozenset[tuple[str, str]]:
    """The mod folder names inside each folder. A new or deleted mod shows up as a change."""
    names: set[tuple[str, str]] = set()
    for folder in folders:
        if not folder or not str(folder).strip():
            continue
        folder = mod_folder_key(folder)
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir():
                            names.add((str(folder), entry.name))
                    except OSError:
                        continue
        except OSError:
            continue
    return frozenset(names)


@dataclass
class PackStatus:
    """What PLAY NOW will launch, compared with Progression."""
    kind: str        # ready, extras, changed, download, loading
    headline: str
    details: list[str] = field(default_factory=list)


def pack_status(result: "ScanResult | None") -> PackStatus:
    if result is None or not result.required:
        return PackStatus("loading", "Checking your mods…", ["Your mod lists are still loading."])
    pack = set(result.required)
    dlc_skipped = set(result.dlc_exclusions)
    to_download = (set(result.missing_ids) | set(result.unregistered_ids)) & pack
    turned_off = ((set(result.disabled_ids) & pack) - set(result.always_enabled_ids)) - dlc_skipped
    extras = (set(result.always_enabled_ids) & set(result.installed_ids)) - pack
    loading = len(pack - dlc_skipped - turned_off - to_download)
    # Homebrew packs change what "the pack" is; plain Progression keeps its usual wording.
    name = getattr(result, "pack_name", "Progression") or "Progression"
    if name == "Progression":
        full, from_pack, pack_mods, outside = "Progression pack", "the Progression pack", "Progression mods", "aren't in Progression"
    else:
        full = name
        from_pack = "your pack" if name == "Progression + homebrew" else name
        pack_mods, outside = "mods from your pack", "aren't in your pack"

    def mods(count: int) -> str:
        return f"{count} mod{'s' if count != 1 else ''}"

    def are(count: int) -> str:
        return "is" if count == 1 else "are"

    missing, inactive, additional = len(to_download), len(turned_off), len(extras)
    extra_text = f"{additional} additional {'mod is' if additional == 1 else 'mods are'} Active"
    if missing or inactive:
        lead = missing or inactive
        parts = [f"{mods(lead)} from {from_pack} {are(lead)} {'missing' if missing else 'inactive'}"]
        if missing and inactive:
            parts.append(f"{inactive} {are(inactive)} inactive")
        if extras:
            parts.append("and " + extra_text)
        headline = ", ".join(parts) + "."
        kind = "download" if missing else "changed"
    elif extras:
        kind, headline = "extras", f"{full} fully installed, plus {extra_text}."
    else:
        kind, headline = "ready", f"{full} fully installed!"

    details = [f"{loading} of {len(pack)} {pack_mods} will load."]
    if to_download:
        details.append(f"{mods(len(to_download))} still need downloading. Use the buttons by Missing Mods, or PLAY NOW, to get them.")
    if turned_off:
        details.append(f"{mods(len(turned_off))} from {from_pack} {are(len(turned_off))} installed but inactive.")
    if extras:
        details.append(f"{mods(len(extras))} that {outside} {are(len(extras))} Active.")
    if dlc_skipped:
        details.append(f"{mods(len(dlc_skipped))} skipped because of your DLC choices.")
    if kind == "ready":
        details.insert(0, "Your active list matches Progression exactly." if name == "Progression"
                       else f"Your active list matches {from_pack} exactly.")
    return PackStatus(kind, headline, details)


class PackStatusLine(tk.Canvas):
    """The pack status under PLAY NOW: an icon and a right-aligned sentence, coloured by how the next launch
    compares with Progression. Long sentences wrap onto a second line."""

    # Same colours as PLAY NOW: green ready, blue your own changes on top, yellow missing.
    COLORS = {"ready": "#62d05b", "extras": "#71a6f0", "changed": "#71a6f0", "download": "#e8c33c", "loading": "#9aa5b1"}
    LINE_HEIGHT = 20
    HEIGHT = 22

    def __init__(self, parent: tk.Widget) -> None:
        super().__init__(parent, height=self.HEIGHT, width=1, bg=Rim.BG, highlightthickness=0, bd=0)
        self.status_kind = "loading"
        self.status_text = ""
        self.font = tkfont.Font(family=UI_FONT, size=10, weight="bold")
        self.bind("<Configure>", lambda _event: self._draw())

    def set_status(self, kind: str, text: str) -> None:
        if (kind, text) != (self.status_kind, self.status_text):
            self.status_kind, self.status_text = kind, text
            self._draw()

    def _draw_icon(self, x: float, cy: float) -> None:
        name = "check" if self.status_kind == "ready" else self.status_kind
        self.create_image(x + 6, cy, image=ui_glyph(self, name if self.status_kind in self.COLORS else "loading"))

    def wrap_lines(self, room: int) -> list[str]:
        """Split the sentence into at most two lines that fit, breaking after commas first."""
        text = self.status_text
        if self.font.measure(text) <= room:
            return [text]
        words = text.split(" ")
        best = None
        for index in range(1, len(words)):
            first, second = " ".join(words[:index]), " ".join(words[index:])
            if self.font.measure(first) > room:
                break
            if self.font.measure(second) <= room:
                score = (0 if first.endswith(",") else 1, abs(self.font.measure(first) - self.font.measure(second)))
                if best is None or score < best[0]:
                    best = (score, [first, second])
        if best:
            return best[1]
        lines = []
        for part in (" ".join(words[:max(1, len(words) // 2)]), " ".join(words[max(1, len(words) // 2):])):
            while part and self.font.measure(part) > room and len(part) > 4:
                part = part[:-2].rstrip() + "…"
            if part:
                lines.append(part)
        return lines

    def _draw(self) -> None:
        self.delete("all")
        if not self.status_text:
            return
        width = self.winfo_width()
        room = max(width - 24, 60)
        lines = self.wrap_lines(room)
        height = max(self.HEIGHT, self.LINE_HEIGHT * len(lines) + 2)
        if int(self.cget("height")) != height:
            self.configure(height=height)
        color = self.COLORS.get(self.status_kind, Rim.BODY) if self.status_kind != "loading" else "#c7d0d6"
        right = max(width, 1) - 1
        for row, line in enumerate(lines):
            cy = self.HEIGHT / 2 + row * self.LINE_HEIGHT
            self.create_text(right, cy, text=line, anchor="e", font=self.font, fill=color)
        self._draw_icon(right - self.font.measure(lines[0]) - 20, self.HEIGHT / 2)


def blend_color(base: str, overlay: str, amount: float) -> str:
    """Mix two #rrggbb colours; amount 0 keeps base, 1 gives overlay."""
    a = [int(base[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(overlay[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * amount):02x}" for x, y in zip(a, b))


@dataclass(slots=True)
class LibraryEntry:
    iid: str
    record: tuple
    display: dict
    search_text: str
    words: tuple[str, ...]


# Imported last: these modules import this one too.
from .models import ScanResult
