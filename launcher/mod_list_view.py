"""ModListView: the canvas list widget used for Active, Inactive and Missing."""
from __future__ import annotations

import sys
import tkinter as tk
import tkinter.font as tkfont

from .theme import Rim, UI_FONT, ui_glyph
from .widgets import blend_color


class ModListView(tk.Frame):
    """A mod list drawn on a canvas, so consecutive rows can share one zone overlay.

    It keeps the small part of the ttk.Treeview API the launcher uses (rows by iid,
    values, tags, selection, yview), and adds a category per row (pack, extra or
    game) and a source icon (Steam Workshop or local folder) per row.
    """

    ROW_HEIGHT = 30
    HEADER_HEIGHT = 32
    ICON_SLOT = 28
    STATUS_SLOT = 24
    BACKGROUND = Rim.PANEL
    HEADER_BACKGROUND = Rim.PANEL_HEADER
    STATUS_LABELS = {"check": "In Progression", "caution": "Not in Progression", "disabled": "Disabled",
                     "homebrew": "Homebrew", "unpacked": "Removed by homebrew",
                     "missing": "Missing", "resubscribe": "Needs re-subscribe", "game": "Game / DLC",
                     "waiting": "Queued", "local": "Local Mods"}

    def __init__(self, parent, columns, headings, widths, stretch="title", *, source_command=None,
                 empty_text="Nothing to show", min_rows: int | None = None, show_header: bool = True) -> None:
        super().__init__(parent, bg=self.BACKGROUND, highlightthickness=0, bd=0)
        self.columns = tuple(columns)
        self.headings = dict(headings)
        self.heading_commands: dict[str, object] = {}
        self.widths = dict(widths)
        self.stretch = stretch
        self.source_command = source_command
        self.default_empty_text = empty_text
        self.empty_text = "Loading library…"
        self.min_rows = min_rows
        self._rows: dict[str, dict] = {}
        self._order: list[str] = []
        self._index: dict[str, int] = {}
        self._selection: list[str] = []
        self._anchor: str | None = None
        self._focus: str | None = None
        self._top = 0
        self._tags: dict[str, dict[str, str]] = {}
        self._yscrollcommand = None
        self._redraw_timer = None
        self._painted = {}
        self._painted_top = 0
        self._resize_items = {}
        self._empty_item = None
        self._scrollbar_range = None
        self._source_cursor = False
        self._tooltip_timer = None
        self._natural_widths = {}
        self._text_cache: dict[tuple[str, int, str], str] = {}
        self._tooltip: tk.Toplevel | None = None
        self._tooltip_key: tuple[str, str] | None = None
        self.drop_command = None
        self._press: tuple[int, int] | None = None
        self._dragging = False
        self._drag_label: tk.Toplevel | None = None
        self._pending_single: str | None = None
        self._clicked_row: str | None = None
        self.font = tkfont.Font(family=UI_FONT, size=10)
        self.header_font = tkfont.Font(family=UI_FONT, size=9, weight="bold")

        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        self.header = tk.Canvas(self, width=120, height=self.HEADER_HEIGHT, bg=self.HEADER_BACKGROUND, highlightthickness=0, bd=0)
        if show_header:
            self.header.grid(row=0, column=0, sticky="ew")
        self.body = tk.Canvas(self, width=120, height=120, bg=self.BACKGROUND, highlightthickness=1,
                              highlightbackground=self.BACKGROUND, highlightcolor=Rim.SELECT_EDGE, bd=0, takefocus=1)
        self.body.grid(row=1, column=0, sticky="nsew")
        if min_rows is not None:
            self.body.configure(height=self.ROW_HEIGHT * max(1, min_rows))

        self.header.bind("<Configure>", lambda _e: self._draw_header())
        self.header.bind("<Button-1>", self._header_click)
        self.body.bind("<Configure>", lambda _e: self._schedule_redraw())
        self.body.bind("<Button-1>", self._click)
        self.body.bind("<Shift-Button-1>", lambda e: self._click(e, extend=True))
        self.body.bind("<Command-Button-1>" if sys.platform == "darwin" else "<Control-Button-1>",
                       lambda e: self._click(e, toggle=True))
        self.body.bind("<Motion>", self._motion)
        self.body.bind("<B1-Motion>", self._drag_motion)
        self.body.bind("<ButtonRelease-1>", self._drag_release)
        self.body.bind("<Leave>", lambda _e: self._hide_tooltip())
        self.body.bind("<MouseWheel>", self._wheel)
        self.body.bind("<Button-4>", lambda _e: self.yview("scroll", -3, "units"))
        self.body.bind("<Button-5>", lambda _e: self.yview("scroll", 3, "units"))
        self.body.bind("<Home>", lambda e: self._step(-len(self._order), e))
        self.body.bind("<End>", lambda e: self._step(len(self._order), e))
        self.body.bind("<Prior>", lambda e: self._step(-max(1, self.body.winfo_height() // self.ROW_HEIGHT), e))
        self.body.bind("<Next>", lambda e: self._step(max(1, self.body.winfo_height() // self.ROW_HEIGHT), e))
        self.body.bind("<Up>", lambda e: self._step(-1, e))
        self.body.bind("<Down>", lambda e: self._step(1, e))
        self.body.bind("<Shift-Up>", lambda e: self._step(-1, e, extend=True))
        self.body.bind("<Shift-Down>", lambda e: self._step(1, e, extend=True))

    # --- Treeview-compatible API -------------------------------------------------
    def bind(self, sequence=None, func=None, add=None):
        return self.body.bind(sequence, func, add)

    def configure(self, cnf=None, **kwargs):
        if isinstance(cnf, dict):
            kwargs = {**cnf, **kwargs}
            cnf = None
        if "yscrollcommand" in kwargs:
            self._yscrollcommand = kwargs.pop("yscrollcommand")
            self._scrollbar_range = None
            self._update_scrollbar()
        kwargs.pop("xscrollcommand", None)
        if kwargs or cnf is not None:
            return super().configure(cnf, **kwargs)
        return None

    config = configure

    def heading(self, column, text=None, command=None, **_kwargs):
        if text is not None:
            self.headings[column] = text
        if command is not None:
            self.heading_commands[column] = command
        self._draw_header()

    def column(self, column, width=None, **_kwargs):
        if width is not None:
            self.widths[column] = width
            self.invalidate_paint()

    def tag_configure(self, tag, **kwargs):
        self._tags.setdefault(tag, {}).update(kwargs)
        self.invalidate_paint()

    def invalidate_paint(self):
        self.body.delete("all")
        self._empty_item = None
        self._painted.clear()
        self._resize_items.clear()
        self._schedule_redraw()

    def replace_rows(self, rows):
        """Commit the visible rows in display order with one index rebuild and repaint."""
        first = self.identify_row(0)
        offset = self._top % self.ROW_HEIGHT
        self._rows = rows
        self._order = list(rows)
        self._index = {iid: index for index, iid in enumerate(rows)}
        if self._top and first in self._index:
            self._top = self._index[first] * self.ROW_HEIGHT + offset
        self._selection = [iid for iid in self._selection if iid in rows]
        if self._focus not in rows:
            self._focus = None
        if self._anchor not in rows:
            self._anchor = None
        self._hide_tooltip()
        self._schedule_redraw()

    def item(self, iid, option):
        return self._rows[iid].get(option)

    def exists(self, iid) -> bool:
        return iid in self._rows

    def get_children(self, _item="") -> tuple[str, ...]:
        return tuple(self._order)

    def selection(self) -> tuple[str, ...]:
        return tuple(sorted(self._selection, key=self._index.__getitem__))

    def selection_set(self, *items):
        self._selection = [iid for iid in self._flatten(items) if iid in self._rows]
        if self._selection:
            self._anchor = self._focus = self._selection[0]
        self._schedule_redraw()

    def selection_remove(self, *items):
        removed = set(self._flatten(items))
        self._selection = [iid for iid in self._selection if iid not in removed]
        self._schedule_redraw()

    def focus(self, iid=None):
        if iid is None:
            return self._focus or ""
        self._focus = iid
        return None

    def focus_set(self):
        self.body.focus_set()

    def identify_row(self, y) -> str:
        index = int((y + self._top) // self.ROW_HEIGHT)
        return self._order[index] if 0 <= index < len(self._order) and y >= 0 else ""

    def see(self, iid):
        index = self._index.get(iid)
        if index is None:
            return
        height = max(1, self.body.winfo_height())
        y = index * self.ROW_HEIGHT
        if y < self._top:
            self._set_top(y)
        elif y + self.ROW_HEIGHT > self._top + height:
            self._set_top(y + self.ROW_HEIGHT - height)

    def yview(self, *args):
        height = max(1, self.body.winfo_height())
        total = max(1, len(self._order) * self.ROW_HEIGHT)
        if not args:
            return (self._top / total, min(1.0, (self._top + height) / total))
        if args[0] == "moveto":
            self._set_top(float(args[1]) * total)
        elif args[0] == "scroll":
            step = self.ROW_HEIGHT if args[2] == "units" else max(self.ROW_HEIGHT, height - self.ROW_HEIGHT)
            self._set_top(self._top + int(args[1]) * step)
        return None

    def yview_moveto(self, fraction):
        self.yview("moveto", fraction)

    # --- sizing ----------------------------------------------------------------
    def fit_rows(self, row_count: int, max_rows: int) -> None:
        """Ask for just enough height for the rows, up to max_rows."""
        rows = max(1, min(row_count, max_rows))
        height = rows * self.ROW_HEIGHT + 4
        if int(self.body.cget("height")) != height:
            self.body.configure(height=height)

    # --- internals ---------------------------------------------------------------
    @staticmethod
    def _flatten(items) -> list[str]:
        flat: list[str] = []
        for item in items:
            if isinstance(item, (list, tuple)):
                flat.extend(item)
            elif isinstance(item, str):
                flat.append(item)
        return flat

    def _schedule_redraw(self):
        if self._redraw_timer is None:
            self._redraw_timer = self.after_idle(self._redraw)

    def destroy(self):
        if self._redraw_timer is not None:
            self.after_cancel(self._redraw_timer)
            self._redraw_timer = None
        self._hide_tooltip()
        super().destroy()

    def _set_top(self, top):
        height = max(1, self.body.winfo_height())
        total = len(self._order) * self.ROW_HEIGHT
        top = int(max(0, min(top, total - height)))
        if top != self._top:
            self._top = top
            self._hide_tooltip()
            self._schedule_redraw()
        else:
            self._update_scrollbar()

    def _update_scrollbar(self):
        if self._yscrollcommand:
            first, last = self.yview()
            if self._scrollbar_range != (first, last):
                self._scrollbar_range = (first, last)
                self._yscrollcommand(first, last)

    def _layout(self, width: int) -> dict[str, tuple[int, int]]:
        left, right = 12, width - 10
        fixed = sum(self.widths.get(column, 80) for column in self.columns if column != self.stretch)
        stretch_width = max(80, right - left - fixed)
        spans, x = {}, left
        for column in self.columns:
            span = stretch_width if column == self.stretch else self.widths.get(column, 80)
            spans[column] = (x, x + span)
            x += span
        return spans

    def _fit_text(self, text: str, width: int, font) -> str:
        key = (text, width, str(font))
        cached = self._text_cache.get(key)
        if cached is not None:
            return cached
        fitted = text
        if width <= 8:
            fitted = ""
        else:
            measure_key = (text, str(font))
            natural = self._natural_widths.get(measure_key)
            if natural is None:
                natural = font.measure(text)
                if len(self._natural_widths) >= 6000:
                    self._natural_widths.clear()
                self._natural_widths[measure_key] = natural
            if natural <= width:
                return text
        if fitted:
            low, high = 0, len(text)
            while low < high:
                mid = (low + high + 1) // 2
                if font.measure(text[:mid] + "…") <= width: low = mid
                else: high = mid - 1
            fitted = text[:low].rstrip() + "…"
        if len(self._text_cache) > 6000: self._text_cache.clear()
        self._text_cache[key] = fitted
        return fitted

    def _draw_header(self):
        canvas = self.header
        canvas.delete("all")
        width = max(1, canvas.winfo_width())
        for column, (x0, x1) in self._layout(width).items():
            text_x = x0 + (self.STATUS_SLOT + self.ICON_SLOT if column == self.stretch else 0)
            label = self._fit_text(self.headings.get(column, column), x1 - text_x - 6, self.header_font)
            canvas.create_text(text_x, self.HEADER_HEIGHT // 2, text=label, anchor="w", fill=Rim.MUTED, font=self.header_font)

    def _header_click(self, event):
        for column, (x0, x1) in self._layout(max(1, self.header.winfo_width())).items():
            if x0 <= event.x < x1 and column in self.heading_commands:
                self.heading_commands[column]()
                return

    def _redraw(self):
        self._redraw_timer = None
        if not self.winfo_exists():
            return
        canvas = self.body
        width, height = max(1, canvas.winfo_width()), max(1, canvas.winfo_height())
        total = len(self._order) * self.ROW_HEIGHT
        self._top = int(max(0, min(self._top, total - height)))
        self._update_scrollbar()
        first = self._top // self.ROW_HEIGHT
        last = min(len(self._order), (self._top + height) // self.ROW_HEIGHT + 1)
        for index in self._painted.keys() - range(first, last):
            canvas.delete(f"row{index}")
            del self._painted[index]
            self._resize_items.pop(index, None)
        if not self._order:
            if self._empty_item is None:
                self._empty_item = canvas.create_text(0, 0, fill=Rim.DIM, font=self.font)
            canvas.coords(self._empty_item, width // 2, min(height, self.ROW_HEIGHT) // 2 + 2)
            canvas.itemconfigure(self._empty_item, text=self.empty_text)
            return
        if self._empty_item is not None:
            canvas.delete(self._empty_item)
            self._empty_item = None
        if self._painted_top != self._top:
            canvas.move("all", 0, self._painted_top - self._top)
            self._painted_top = self._top
        selected = set(self._selection)
        left, right = 4, width - 5
        spans = self._layout(width)
        for index in range(first, last):
            iid = self._order[index]
            row = self._rows[iid]
            tag = f"row{index}"
            # Queue updates mutate status in place. Keep its value in the
            # paint key so the visible icon is invalidated independently.
            appearance = (row, iid in selected, row.get("status"), width)
            if self._painted.get(index) == appearance:
                continue
            if (index in self._resize_items and self.columns[-1] == self.stretch
                    and self._painted[index][:-1] == appearance[:-1]):
                # Only the trailing title and the right edge can change when the viewport widens.
                background, title_item, old_title = self._resize_items[index]
                if background:
                    y = index * self.ROW_HEIGHT - self._top
                    inset = 2 if iid in selected else 0
                    canvas.coords(background, left, y + inset, right, y + self.ROW_HEIGHT - inset)
                x0, x1 = spans[self.stretch]
                title = self._fit_text(str(row["values"][-1]), x1 - x0 - self.STATUS_SLOT - self.ICON_SLOT - 8, self.font)
                if title != old_title:
                    canvas.itemconfigure(title_item, text=title)
                    self._resize_items[index] = background, title_item, title
                self._painted[index] = appearance
                continue
            if index in self._painted:
                canvas.delete(tag)
                self._resize_items.pop(index, None)
            self._painted[index] = appearance
            y = index * self.ROW_HEIGHT - self._top
            mid = y + self.ROW_HEIGHT // 2
            background = None
            if iid in selected:
                background = canvas.create_rectangle(left, y + 2, right, y + self.ROW_HEIGHT - 2, tags=tag, fill=Rim.SELECT,
                                                     outline="#e05252" if row.get("dependency_issues") else Rim.SELECT_EDGE,
                                                     width=2 if row.get("dependency_issues") else 1)
            elif row.get("dependency_issues"):
                background = canvas.create_rectangle(left, y + 1, right, y + self.ROW_HEIGHT - 1, tags=tag,
                                                     fill=Rim.ROW_ALT if index % 2 else "", outline="#e05252", width=2)
            elif index % 2:
                background = canvas.create_rectangle(left, y, right, y + self.ROW_HEIGHT, tags=tag, fill=Rim.ROW_ALT, outline="")
            foreground = "#ffffff" if iid in selected else Rim.BODY
            for style_tag in row["tags"]:
                if iid not in selected:
                    foreground = self._tags.get(style_tag, {}).get("foreground", foreground)
            for column, value in zip(self.columns, row["values"]):
                x0, x1 = spans[column]
                if column == self.stretch:
                    self.draw_status(canvas, row.get("status"), x0 + 2, mid, tag)
                    x0 += self.STATUS_SLOT
                    self._draw_source(canvas, x0 + 2, mid, row.get("source"), row.get("dual"), tag)
                    x0 += self.ICON_SLOT
                text = self._fit_text(str(value), x1 - x0 - 8, self.font)
                fill = foreground if column == self.stretch or iid in selected else blend_color(foreground, self.BACKGROUND, 0.18)
                item = canvas.create_text(x0, mid, text=text, anchor="w", tags=tag, fill=fill, font=self.font)
                if column == self.stretch:
                    self._resize_items[index] = background, item, text

    @staticmethod
    def draw_status(canvas, status, x, cy, tag=()):
        if status in ModListView.STATUS_LABELS:
            canvas.create_image(x + 8, cy, image=ui_glyph(canvas, status), tags=tag)

    @staticmethod
    def _draw_source(canvas, x, cy, source, dual, tag=()):
        if source:
            name = source + "-dual" if dual else source
            canvas.create_image(x - 2, cy, anchor="w", image=ui_glyph(canvas, name), tags=tag)

    def _hit(self, event) -> tuple[str, str] | None:
        """Which icon is under the pointer: ("status", iid) or ("source", iid)."""
        iid = self.identify_row(event.y)
        if not iid:
            return None
        x0 = self._layout(max(1, self.body.winfo_width()))[self.stretch][0]
        if x0 - 2 <= event.x < x0 + self.STATUS_SLOT and self._rows[iid].get("status_text"):
            return ("status", iid)
        source_x = x0 + self.STATUS_SLOT
        if source_x - 2 <= event.x <= source_x + self.ICON_SLOT and self._rows[iid].get("dual"):
            return ("source", iid)
        return None

    def _source_hit(self, event) -> str | None:
        hit = self._hit(event)
        return hit[1] if hit and hit[0] == "source" else None

    def _motion(self, event):
        hit = self._hit(event)
        source = bool(hit and hit[0] == "source")
        if source != self._source_cursor:
            self._source_cursor = source
            self.body.configure(cursor="hand2" if source else "")
        if hit != self._tooltip_key:
            self._hide_tooltip()
            if hit:
                self._tooltip_key = hit
                self._tooltip_timer = self.after(350, self._show_tooltip, hit, event.x_root, event.y_root)

    def _show_tooltip(self, hit, x, y):
        self._tooltip_timer = None
        kind, iid = hit
        text = self._rows[iid].get("status_text" if kind == "status" else "tooltip")
        if not text:
            return
        self._tooltip_key = hit
        self._tooltip = tk.Toplevel(self)
        self._tooltip.wm_overrideredirect(True)
        self._tooltip.wm_geometry(f"+{x + 14}+{y + 12}")
        tk.Label(self._tooltip, text=text, justify="left", bg=Rim.TOOLTIP, fg=Rim.TEXT, relief="flat",
                 borderwidth=0, highlightthickness=1, highlightbackground=Rim.TOOLTIP_EDGE, padx=10, pady=6, font=(UI_FONT, 10)).pack()

    def _hide_tooltip(self):
        if self._tooltip_timer is not None:
            self.after_cancel(self._tooltip_timer)
            self._tooltip_timer = None
        if self._tooltip is not None:
            self._tooltip.destroy()
        self._tooltip = None
        self._tooltip_key = None

    def _click(self, event, extend=False, toggle=False):
        self.body.focus_set()
        source_iid = None if (extend or toggle) else self._source_hit(event)
        if source_iid and self.source_command:
            self._hide_tooltip()
            self.source_command(source_iid)
            return "break"
        iid = self.identify_row(event.y)
        if not iid:
            return "break"
        if extend and self._anchor in self._index:
            a, b = sorted((self._index[self._anchor], self._index[iid]))
            self._selection = self._order[a:b + 1]
        elif toggle:
            if iid in self._selection: self._selection.remove(iid)
            else: self._selection.append(iid)
            self._anchor = iid
        elif iid in self._selection and len(self._selection) > 1:
            # Keep a multi-selection so it can be dragged; a plain click narrows it on release.
            self._pending_single = iid
        else:
            self._selection = [iid]
            self._anchor = iid
        self._press = (event.x_root, event.y_root)
        self._dragging = False
        self._clicked_row = iid
        self._focus = iid
        self._schedule_redraw()
        self.body.event_generate("<<TreeviewSelect>>")
        return "break"

    def _drag_motion(self, event):
        if not self._press or not self._selection or self.drop_command is None:
            return
        if not self._dragging and abs(event.x_root - self._press[0]) + abs(event.y_root - self._press[1]) < 8:
            return
        if not self._dragging:
            self._dragging = True
            self._hide_tooltip()
            self._drag_label = tk.Toplevel(self)
            self._drag_label.wm_overrideredirect(True)
            count = len(self._selection)
            tk.Label(self._drag_label, text=f"Move {count} mod{'s' if count != 1 else ''}", bg=Rim.SELECT, fg=Rim.TEXT, highlightthickness=1, highlightbackground=Rim.FOCUS,
                     padx=10, pady=4, font=(UI_FONT, 10)).pack()
            self.body.configure(cursor="fleur")
        if self._drag_label is not None:
            self._drag_label.wm_geometry(f"+{event.x_root + 14}+{event.y_root + 10}")

    def _drag_release(self, event):
        dragging, self._dragging, self._press = self._dragging, False, None
        if self._drag_label is not None:
            self._drag_label.destroy()
            self._drag_label = None
        self.body.configure(cursor="")
        self._source_cursor = False
        if dragging:
            self._pending_single = None
            self._clicked_row = None
            target = self.winfo_containing(event.x_root, event.y_root)
            while target is not None and not isinstance(target, ModListView):
                target = target.master
            if target is not None and target is not self and self.drop_command:
                self.drop_command(self, target)
            return "break"
        if self._pending_single:
            self._selection = [self._pending_single]
            self._anchor = self._pending_single
            self._pending_single = None
            self._schedule_redraw()
            self.body.event_generate("<<TreeviewSelect>>")
        clicked, self._clicked_row = self._clicked_row, None
        if clicked:
            self.body.event_generate("<<ModClicked>>")
        return None

    def _step(self, delta, _event, extend=False):
        if not self._order:
            return "break"
        current = self._index.get(self._focus, -1 if delta > 0 else len(self._order))
        index = max(0, min(len(self._order) - 1, current + delta))
        iid = self._order[index]
        if extend and self._anchor in self._index:
            a, b = sorted((self._index[self._anchor], index))
            self._selection = self._order[a:b + 1]
        else:
            self._selection = [iid]
            self._anchor = iid
        self._focus = iid
        self.see(iid)
        self._schedule_redraw()
        self.body.event_generate("<<TreeviewSelect>>")
        return "break"

    def _wheel(self, event):
        delta = event.delta
        if not delta:
            return "break"
        if sys.platform == "darwin":
            units = -delta
        else:
            units = -int(delta / 120) * 3 if abs(delta) >= 120 else (-1 if delta > 0 else 1)
        self.yview("scroll", units, "units")
        return "break"
