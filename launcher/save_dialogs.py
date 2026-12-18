"""Import list from save (and from an export file) dialogs: the save picker (newest first, with match badges and search) and the change review."""
from __future__ import annotations

import sys
import time
import tkinter as tk
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from tkinter import BooleanVar, filedialog, ttk
from typing import Callable
from urllib.parse import quote_plus

from .config import WORKSHOP_SEARCH_URL, WORKSHOP_URL
from .theme import UI_FONT, Rim, ui_glyph

ERROR_RED = "#f08a7e"


def plural(count: int, word: str = "mod") -> str:
    return f"{count:,} {word}{'s' if count != 1 else ''}"


class ScrollPanel(ttk.Frame):
    """A panel whose rows scroll with the mouse wheel; rows go in .rows."""

    def __init__(self, parent, *, width: int) -> None:
        super().__init__(parent, style="Panel.TFrame", padding=1)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(self, bg=Rim.PANEL, highlightthickness=0, bd=0, width=width)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.canvas.configure(yscrollcommand=scroll.set)
        self.rows = tk.Frame(self.canvas, bg=Rim.PANEL)
        self.rows.columnconfigure(0, weight=1)
        self.window = self.canvas.create_window(0, 0, anchor="nw", window=self.rows)
        self.rows.bind("<Configure>", lambda _event: self.fit())
        self.canvas.bind("<Configure>", lambda event: self.canvas.itemconfigure(self.window, width=event.width))
        self.bind_wheel(self.canvas)
        self.bind_wheel(self.rows)

    def fit(self) -> None:
        self.canvas.configure(scrollregion=(0, 0, self.rows.winfo_reqwidth(), self.rows.winfo_reqheight()))

    def bind_wheel(self, widget) -> None:
        widget.bind("<MouseWheel>", self.wheel, add="+")
        widget.bind("<Button-4>", lambda _event: self.canvas.yview_scroll(-3, "units"), add="+")
        widget.bind("<Button-5>", lambda _event: self.canvas.yview_scroll(3, "units"), add="+")

    def bind_wheel_tree(self, widget) -> None:
        self.bind_wheel(widget)
        for child in widget.winfo_children():
            self.bind_wheel_tree(child)

    def wheel(self, event) -> str:
        delta = event.delta
        units = -delta if sys.platform == "darwin" else -int(delta / 120) * 3 if abs(delta) >= 120 else (-1 if delta > 0 else 1)
        self.canvas.yview_scroll(units, "units")
        return "break"

    def size_to_rows(self, low: int, high: int) -> None:
        self.update_idletasks()
        self.canvas.configure(height=max(low, min(self.rows.winfo_reqheight() + 2, high)))

    def see(self, widget) -> None:
        """Scroll just enough to show a row."""
        self.update_idletasks()
        total = max(1, self.rows.winfo_reqheight())
        top, bottom = widget.winfo_y(), widget.winfo_y() + widget.winfo_height()
        view_top, view_bottom = (fraction * total for fraction in self.canvas.yview())
        if top < view_top:
            self.canvas.yview_moveto(top / total)
        elif bottom > view_bottom:
            self.canvas.yview_moveto((bottom - (view_bottom - view_top)) / total)


def add_search_box(parent, variable: tk.StringVar, hint: str, width: int = 28) -> ttk.Entry:
    """An entry with grey hint text that hides while you type, like the pack update review's search."""
    entry = ttk.Entry(parent, textvariable=variable, width=width)
    label = tk.Label(parent, text=hint, bg=Rim.FIELD, fg=Rim.MUTED, bd=0, font=(UI_FONT, 10))

    def refresh(*_args) -> None:
        if variable.get():
            label.place_forget()
        else:
            label.place(in_=entry, x=8, rely=0.5, anchor="w")

    label.bind("<Button-1>", lambda _event: entry.focus_set())
    variable.trace_add("write", refresh)
    entry.after_idle(refresh)
    return entry


def place_over(dialog: tk.Toplevel, app) -> None:
    dialog.update_idletasks()
    try:
        x = app.winfo_rootx() + max(0, (app.winfo_width() - dialog.winfo_reqwidth()) // 2)
        y = app.winfo_rooty() + max(0, (app.winfo_height() - dialog.winfo_reqheight()) // 3)
        dialog.geometry(f"+{x}+{y}")
    except tk.TclError:
        pass


class SavePickerDialog(tk.Toplevel):
    """Pick a save to load the mod list from. Newest first, each with when it was played, its RimWorld version,
    how many mods it used and a badge saying whether it matches your Active Mods. .result is the chosen path."""

    def __init__(self, app, folder: Path, saves: list["SaveFile"], differences: Callable[["SaveModList"], int | None],
                 game_version: str = "") -> None:
        super().__init__(app)
        self.app = app
        self.folder = folder
        self.result: Path | None = None
        self.load_future = saves if hasattr(saves, "done") else None
        saves = [] if self.load_future else saves
        self.entries = saves
        self.rows: list[dict] = []
        self.selected: dict | None = None
        self.search = tk.StringVar()
        self.title("Import list from save")
        self.configure(bg=Rim.BG)
        self.transient(app)
        self.minsize(560, 360)
        body = ttk.Frame(self, padding=(20, 18, 20, 16))
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(2, weight=1)

        ttk.Label(body, text="Pick a save", style="Title.TLabel").grid(row=0, column=0, sticky="w")
        where = f"{plural(len(saves), 'save')} in {folder}" if saves else f"No saves found in {folder}."
        self.where_label = ttk.Label(body, text="Loading saves..." if self.load_future else where, style="Muted.TLabel", wraplength=380, justify="left")
        self.where_label.grid(
            row=1, column=0, sticky="nw", pady=(2, 10))
        bar = ttk.Frame(body)
        bar.grid(row=1, column=0, sticky="se", pady=(2, 10))
        self.search_entry = add_search_box(bar, self.search, "Search saves", width=24)
        self.search_entry.pack(side="right")
        self.search.trace_add("write", lambda *_args: self.apply_search())

        self.panel = ScrollPanel(body, width=640)
        self.panel.grid(row=2, column=0, sticky="nsew")
        for entry in saves:
            self.add_row(entry, differences, game_version)
        self.empty = tk.Label(self.panel.rows, bg=Rim.PANEL, fg=Rim.MUTED, font=(UI_FONT, 10), justify="left",
                              text="No saves here. Use Browse to pick one from another folder." if not saves
                              else "No saves match your search.")
        if not saves:
            if self.load_future:
                self.empty.configure(text="Loading saves...")
            self.empty.grid(row=0, column=0, sticky="w", padx=14, pady=14)
        self.panel.size_to_rows(150, 440)

        footer = ttk.Frame(body)
        footer.grid(row=3, column=0, sticky="ew", pady=(12, 0))
        browse = ttk.Button(footer, text="Browse…", command=self.browse)
        browse.pack(side="left")
        HoverTooltip(browse, lambda: "Pick a save file from another folder.")
        self.next_button = ttk.Button(footer, text="Review changes", style="Accent.TButton", command=self.choose)
        self.next_button.pack(side="right")
        ttk.Button(footer, text="Cancel", command=self.destroy).pack(side="right", padx=(0, 8))

        self.bind("<Escape>", lambda _event: self.destroy())
        self.bind("<Return>", lambda _event: self.choose())
        self.bind("<Up>", lambda _event: self.move(-1))
        self.bind("<Down>", lambda _event: self.move(1))
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        readable = [row for row in self.rows if row["entry"].mods is not None]
        self.select(readable[0] if readable else None)
        place_over(self, app)
        (self.search_entry if saves or self.load_future else browse).focus_set()
        try:
            self.grab_set()
        except tk.TclError:
            pass
        if self.load_future:
            self.after(20, lambda: self.finish_loading(differences, game_version))

    def finish_loading(self, differences, game_version: str) -> None:
        if not self.load_future.done():
            self.after(20, lambda: self.finish_loading(differences, game_version))
            return
        try:
            saves = self.load_future.result()
        except Exception:
            self.where_label.configure(text="Could not load saves. Use Browse to pick a save.")
            self.empty.configure(text="Could not load saves.")
            self.load_future = None
            return
        self.entries = saves
        self.where_label.configure(text=f"{plural(len(saves), 'save')} in {self.folder}" if saves else f"No saves found in {self.folder}.")
        self.empty.configure(text="No saves match your search." if saves else "No saves here. Use Browse to pick one from another folder.")
        self.add_loaded_rows(0, differences, game_version)

    def add_loaded_rows(self, start: int, differences, game_version: str) -> None:
        # Bound each slice by elapsed time as well as row count. Adding a
        # batch should not re-grid older rows or reset the user's scroll.
        deadline = time.perf_counter() + 0.008
        query = self.search.get().strip().casefold()
        end = start
        first_readable = None
        for entry in self.entries[start:start + 20]:
            self.add_row(entry, differences, game_version)
            end += 1
            row = self.rows[-1]
            if query and query not in entry.path.stem.casefold():
                row["visible"] = False
                row["frame"].grid_remove()
            else:
                self.empty.grid_remove()
                if first_readable is None and entry.mods is not None:
                    first_readable = row
            if time.perf_counter() >= deadline:
                break
        if self.selected is None and first_readable is not None:
            self.select(first_readable)
        if end < len(self.entries):
            self.after(1, lambda: self.add_loaded_rows(end, differences, game_version))
        else:
            self.load_future = None
            self.panel.size_to_rows(150, 440)

    def add_row(self, entry: "SaveFile", differences, game_version: str) -> None:
        line = len(self.rows)
        frame = tk.Frame(self.panel.rows, bg=Rim.PANEL, cursor="hand2")
        frame.grid(row=line, column=0, sticky="ew")
        frame.columnconfigure(0, weight=1)
        name = tk.Label(frame, text=entry.path.stem, bg=Rim.PANEL, fg=Rim.TEXT, font=(UI_FONT, 10, "bold"), anchor="w")
        name.grid(row=0, column=0, sticky="w", padx=(14, 8), pady=(7, 0))
        parts = [played_text(entry.modified)]
        old = False
        if entry.mods is not None:
            if entry.mods.game_version:
                parts.append(f"RimWorld {entry.mods.game_version.split(' ')[0]}")
                old = version_mismatch(entry.mods.game_version, game_version)
            parts.append(plural(sum(1 for package in entry.mods.package_ids if not package.startswith("ludeon.rimworld"))))
        note = tk.Label(frame, text=" · ".join(parts), bg=Rim.PANEL, fg=Rim.GOLD if old else Rim.MUTED,
                        font=(UI_FONT, 9), anchor="w")
        note.grid(row=1, column=0, sticky="w", padx=(14, 8), pady=(0, 7))
        if entry.mods is None:
            badge_text, badge_color, tip = "Can't read", ERROR_RED, entry.error or "This file isn't a readable RimWorld save."
        else:
            try:
                count = differences(entry.mods)
            except Exception:  # A badge is only a hint; never stop the picker over one.
                count = None
            if count is None:
                badge_text, badge_color, tip = "", Rim.MUTED, ""
            elif count == 0:
                badge_text, badge_color, tip = "Matches your list", Rim.CYAN, "Active Mods already hold exactly this save's mods."
            else:
                badge_text, badge_color = plural(count, "difference"), Rim.GOLD
                tip = f"Loading this save's list changes {plural(count)}."
            if old:
                tip = (tip + "\n\n" if tip else "") + f"Saved on a different RimWorld version than yours ({game_version.split(' ')[0]})."
        badge = tk.Label(frame, text=badge_text, bg=Rim.PANEL, fg=badge_color, font=(UI_FONT, 9, "bold"))
        badge.grid(row=0, column=1, rowspan=2, sticky="e", padx=(8, 14))
        if tip:
            HoverTooltip(badge, lambda text=tip: text)
        row = {"entry": entry, "frame": frame, "labels": (name, note, badge), "visible": True}
        self.rows.append(row)
        for widget in (frame, name, note, badge):
            widget.bind("<Button-1>", lambda _event, r=row: self.select(r))
            widget.bind("<Double-Button-1>", lambda _event, r=row: (self.select(r), self.choose()))
            self.panel.bind_wheel(widget)

    def select(self, row: dict | None) -> None:
        if self.selected is not None:
            self.paint(self.selected, Rim.PANEL)
        self.selected = row
        if row is not None:
            self.paint(row, Rim.SELECT)
            self.panel.see(row["frame"])
        readable = row is not None and row["entry"].mods is not None
        self.next_button.state(["!disabled"] if readable else ["disabled"])

    @staticmethod
    def paint(row: dict, color: str) -> None:
        row["frame"].configure(bg=color)
        for label in row["labels"]:
            label.configure(bg=color)

    def move(self, step: int) -> str:
        shown = [row for row in self.rows if row["visible"]]
        if not shown:
            return "break"
        index = shown.index(self.selected) + step if self.selected in shown else (0 if step > 0 else len(shown) - 1)
        self.select(shown[max(0, min(index, len(shown) - 1))])
        return "break"

    def apply_search(self) -> None:
        text = self.search.get().strip().casefold()
        shown = 0
        for row in self.rows:
            visible = not text or text in row["entry"].path.stem.casefold()
            if row["visible"] != visible:
                row["visible"] = visible
                if visible:
                    row["frame"].grid()
                else:
                    row["frame"].grid_remove()
            shown += visible
        if shown:
            self.empty.grid_remove()
        else:
            self.empty.grid(row=len(self.rows), column=0, sticky="w", padx=14, pady=14)
        if self.selected is None or not self.selected["visible"]:
            self.select(next((row for row in self.rows if row["visible"] and row["entry"].mods is not None), None))
        self.panel.canvas.yview_moveto(0)

    def choose(self) -> None:
        if self.selected is None or self.selected["entry"].mods is None:
            return
        self.result = self.selected["entry"].path
        self.destroy()

    def browse(self) -> None:
        chosen = filedialog.askopenfilename(
            parent=self, title="Import list from save",
            initialdir=str(self.folder if self.folder.is_dir() else Path.home()),
            filetypes=[("RimWorld saves", "*.rws"), ("All files", "*.*")],
        )
        if chosen:
            self.result = Path(chosen)
            self.destroy()


@dataclass
class SaveChangeRow:
    item_id: str                           # Workshop or folder item ID; for "missing", the mod's name.
    name: str
    kind: str                              # "on", "off", "subscribe" or "missing"
    note: str = ""
    warn: bool = False                     # The note is about your pin or disable: shown in gold.
    glyph: str = ""
    checked: BooleanVar | None = None
    widgets: dict | None = None


class SaveReviewDialog(tk.Toplevel):
    """Review what Import list changes before it happens. Every change has a checkbox, so you can keep a
    mod as it is; the Steam subscriptions are part of the same list. .result is None when cancelled, otherwise
    (targets, subscribe): the soft list moves to make and the Workshop IDs to subscribe to."""

    SECTIONS = (
        ("on", "MOVE TO ACTIVE", "added"),
        ("off", "MOVE TO INACTIVE", "removed"),
        ("subscribe", "SUBSCRIBE ON STEAM", "steam"),
        ("missing", "CAN'T BE FOUND", "caution"),
    )
    # Sections longer than this start folded, so a big list doesn't bury the others.
    FOLD_ROWS = 25

    def __init__(self, app, save_name: str, plan: "SaveListPlan", choices: dict[str, set[str]], *,
                 save_version: str = "", game_version: str = "", title: str = "Import list from save",
                 source: str = "save") -> None:
        super().__init__(app)
        self.app = app
        self.plan = plan
        self.save_name = save_name
        self.source = source  # "save" or "list": how the text names what the mods come from.
        self.result: tuple[dict[str, str], list[str]] | None = None
        self.keep_choices = BooleanVar(value=False)
        self.rows: list[SaveChangeRow] = []
        for item_id in plan.turn_on:
            self.rows.append(self.make_row(item_id, "on", choices))
        for item_id in plan.turn_off:
            self.rows.append(self.make_row(item_id, "off", choices))
        for item_id, name in plan.to_subscribe.items():
            self.rows.append(SaveChangeRow(item_id, name, "subscribe", "Not installed · joins Active Mods once Steam "
                                           "has downloaded it", glyph="steam", checked=BooleanVar(value=True)))
        for name in plan.not_found:
            self.rows.append(SaveChangeRow(name, name, "missing", "Not installed and not from the Workshop", glyph="caution"))
        self.sections: list[dict] = []

        self.title(title)
        self.configure(bg=Rim.BG)
        self.transient(app)
        self.minsize(600, 380)
        body = ttk.Frame(self, padding=(20, 18, 20, 16))
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(3, weight=1)

        top = ttk.Frame(body)
        top.grid(row=0, column=0, sticky="ew")
        top.columnconfigure(0, weight=1)
        ttk.Label(top, text=f"Load mods from {save_name}", style="Title.TLabel").grid(row=0, column=0, sticky="w")
        self.summary = ttk.Label(top, style="Muted.TLabel")
        self.summary.grid(row=1, column=0, sticky="w", pady=(2, 0))

        # Things to know that aren't per-mod changes: another RimWorld version, and DLC differences.
        notices = ttk.Frame(body)
        notices.grid(row=1, column=0, sticky="ew")
        notices.columnconfigure(0, weight=1)
        line = 0
        if version_mismatch(save_version, game_version):
            played = "This save was played on" if source == "save" else "This list was saved on"
            ttk.Label(notices, text=f"{played} RimWorld {save_version.split(' ')[0]}, and you have "
                                    f"{game_version.split(' ')[0]}. Its mods may not all work on your version.",
                      style="Muted.TLabel", foreground=Rim.GOLD, wraplength=620, justify="left").grid(
                row=line, column=0, sticky="w", pady=(10, 0))
            line += 1
        dlc_lines = self.dlc_lines()
        if dlc_lines:
            dlc = ttk.Label(notices, text="\n".join(dlc_lines), style="Muted.TLabel", wraplength=520, justify="left")
            dlc.grid(row=line, column=0, sticky="w", pady=(10, 0))
            settings = ttk.Button(notices, text="DLC settings", style="Small.TButton", command=self.open_dlc_settings)
            settings.grid(row=line, column=1, sticky="ne", padx=(12, 0), pady=(10, 0))
            HoverTooltip(settings, lambda: "Open Settings > Advanced, where Skip DLC is.")
            line += 1

        self.panel = ScrollPanel(body, width=680)
        self.panel.grid(row=3, column=0, sticky="nsew", pady=(12, 0))
        self.build_sections()
        self.panel.size_to_rows(180, 480)

        ttk.Label(body, text="The launcher sorts the load order as usual. Ctrl+Z or Reset to Progression puts your "
                             "list back.", style="Muted.TLabel", wraplength=660, justify="left").grid(
            row=4, column=0, sticky="w", pady=(10, 0))
        footer = ttk.Frame(body)
        footer.grid(row=5, column=0, sticky="ew", pady=(12, 0))
        if plan.overridden:
            keep = ttk.Checkbutton(footer, text="Keep my pins and disables", variable=self.keep_choices,
                                   command=self.keep_changed)
            keep.pack(side="left")
            HoverTooltip(keep, lambda: "Leave the mods you pinned or disabled as they are, even where the " + self.source + " disagrees.")
        self.apply_button = ttk.Button(footer, text="Load list", style="Accent.TButton", command=self.apply)
        self.apply_button.pack(side="right")
        ttk.Button(footer, text="Cancel", command=self.destroy).pack(side="right", padx=(0, 8))
        self.bind("<Escape>", lambda _event: self.destroy())
        self.bind("<Return>", lambda _event: self.apply())
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.refresh()
        place_over(self, app)
        self.apply_button.focus_set()
        try:
            self.grab_set()
        except tk.TclError:
            pass

    # --- rows ---------------------------------------------------------------------
    def make_row(self, item_id: str, kind: str, choices: dict[str, set[str]]) -> SaveChangeRow:
        name = self.app.mod_change_name(item_id)
        state = mod_override(item_id, choices)
        note, warn, glyph = "", False, "added" if kind == "on" else "removed"
        if item_id in self.plan.overridden:
            warn = True
            if state == "pinned":
                note = "You pinned it · this unpins it"
            else:
                note, glyph = "You disabled it · this turns it back on", "disabled"
        result = self.app.current_result
        if not note:
            in_pack = result is not None and item_id in result.required
            installed = result is not None and item_id in result.installed_ids
            note = ("In Progression" if in_pack else "Not in Progression") + ("" if installed else " · not downloaded yet")
        return SaveChangeRow(item_id, name, kind, note, warn, glyph, BooleanVar(value=True))

    def build_sections(self) -> None:
        frame = self.panel.rows
        line = 0
        for kind, title, _glyph in self.SECTIONS:
            rows = sorted((row for row in self.rows if row.kind == kind), key=lambda row: row.name.lower())
            if not rows:
                continue
            head = tk.Frame(frame, bg=Rim.PANEL)
            head.grid(row=line, column=0, sticky="ew", padx=(10, 14), pady=(12 if line else 10, 2))
            section = {"kind": kind, "title": title, "rows": rows, "built": False, "open": len(rows) <= self.FOLD_ROWS,
                       "all": BooleanVar(value=True), "check": None}
            if kind != "missing":
                check = ttk.Checkbutton(head, variable=section["all"], style="Panel.TCheckbutton",
                                        command=lambda s=section: self.section_toggled(s))
                check.pack(side="left")
                HoverTooltip(check, lambda: "Tick or untick every mod in this part of the list.")
                section["check"] = check
            label = ttk.Label(head, style="RowHead.TLabel", cursor="hand2")
            label.pack(side="left", padx=(2 if kind != "missing" else 4, 0))
            label.bind("<Button-1>", lambda _event, s=section: self.fold(s))
            label.bind("<Enter>", lambda _event, l=label: l.configure(foreground=Rim.CYAN))
            label.bind("<Leave>", lambda _event, l=label: l.configure(foreground=Rim.GOLD))
            HoverTooltip(label, lambda: "Show or hide this part of the list.")
            section["label"] = label
            body = tk.Frame(frame, bg=Rim.PANEL)
            body.columnconfigure(2, weight=1)
            body.grid(row=line + 1, column=0, sticky="ew")
            section["body"] = body
            self.panel.bind_wheel_tree(head)
            self.panel.bind_wheel(body)
            self.sections.append(section)
            line += 2
            if section["open"]:
                self.build_rows(section)
            else:
                body.grid_remove()
        if not self.rows:
            tk.Label(frame, text="Nothing to change.", bg=Rim.PANEL, fg=Rim.MUTED,
                     font=(UI_FONT, 10)).grid(row=0, column=0, padx=14, pady=14)

    def build_rows(self, section: dict) -> None:
        """Rows are only built the first time a section opens, so a 300-mod change opens quickly."""
        section["built"] = True
        body = section["body"]
        for line, row in enumerate(section["rows"]):
            widgets: dict = {}
            if row.checked is not None:
                check = ttk.Checkbutton(body, variable=row.checked, style="Panel.TCheckbutton",
                                        command=lambda s=section: self.row_toggled(s))
                check.grid(row=line, column=0, sticky="n", padx=(10, 0), pady=(7, 0))
                widgets["check"] = check
            icon = tk.Canvas(body, width=22, height=22, bg=Rim.PANEL, highlightthickness=0, bd=0)
            icon.grid(row=line, column=1, sticky="n", padx=(6 if row.checked is not None else 14, 8), pady=(7, 0))
            icon.create_image(11, 11, image=ui_glyph(icon, row.glyph))
            text = tk.Frame(body, bg=Rim.PANEL)
            text.grid(row=line, column=2, sticky="ew", pady=5)
            name = ttk.Label(text, text=row.name, style="Row.TLabel")
            name.pack(anchor="w")
            if row.kind != "missing":
                name.configure(cursor="hand2")
                name.bind("<Button-1>", lambda _event, r=row: self.show_mod(r))
                name.bind("<Enter>", lambda _event, n=name: n.configure(foreground=Rim.CYAN))
                name.bind("<Leave>", lambda _event, n=name: n.configure(foreground=Rim.TEXT))
                HoverTooltip(name, lambda r=row: "Show it in the launcher's mod lists." if self.shows_in_lists(r)
                             else "Open its Workshop page.")
            note = ttk.Label(text, text=row.note, style="RowNote.TLabel", foreground=Rim.GOLD if row.warn else Rim.MUTED)
            note.pack(anchor="w")
            if row.kind == "missing":
                search = ttk.Button(body, text="Search Workshop", style="Row.TButton",
                                    command=lambda r=row: self.search_workshop(r))
                search.grid(row=line, column=3, sticky="e", padx=(8, 14))
                HoverTooltip(search, lambda: "Look for this mod by name on the Steam Workshop.")
                widgets["search"] = search
            widgets.update(icon=icon, text=text, name=name, note=note)
            row.widgets = widgets
            for widget in (icon, text, name, note):
                self.panel.bind_wheel(widget)

    def fold(self, section: dict, show: bool | None = None) -> None:
        show = not section["open"] if show is None else show
        section["open"] = show
        if show and not section["built"]:
            self.build_rows(section)
        if show:
            section["body"].grid()
        else:
            section["body"].grid_remove()
        self.refresh()

    def shows_in_lists(self, row: SaveChangeRow) -> bool:
        result = self.app.current_result
        return result is not None and (row.item_id in result.installed_ids or row.item_id in result.required)

    def show_mod(self, row: SaveChangeRow) -> None:
        if self.shows_in_lists(row):
            try:
                self.app.jump_to_mod(row.item_id, row.name)
                self.app.lift()
                self.lift()
            except tk.TclError:
                pass
        elif row.item_id.isdigit():
            webbrowser.open(WORKSHOP_URL.format(id=row.item_id))
            self.app.progress(f"Opened Workshop: {row.name} ({row.item_id}).")

    def search_workshop(self, row: SaveChangeRow) -> None:
        webbrowser.open(WORKSHOP_SEARCH_URL.format(query=quote_plus(row.name)))
        self.app.progress(f"Searching the Workshop for {row.name}.")

    def open_dlc_settings(self) -> None:
        try:
            self.app.show_settings(self.app.advanced_frame)
        except (AttributeError, tk.TclError):
            pass

    def dlc_lines(self) -> list[str]:
        plan = self.plan
        lines = []
        if plan.dlc_skipped:
            names = [self.app.mod_change_name(item_id) for item_id in plan.dlc_skipped]
            lines.append(f"Skipped by your Skip DLC settings: {', '.join(names)}.")
        if plan.dlc_added:
            lines.append(f"The {self.source} used {', '.join(plan.dlc_added)}, which you skip.")
        if plan.dlc_unused:
            lines.append(f"The {self.source} didn't use {', '.join(plan.dlc_unused)}. It still loads unless you skip it.")
        return lines

    # --- choices ------------------------------------------------------------------
    def section_toggled(self, section: dict) -> None:
        value = section["all"].get()
        for row in section["rows"]:
            row.checked.set(value)
        self.refresh()

    def row_toggled(self, section: dict) -> None:
        self.refresh()

    def keep_changed(self) -> None:
        """Keep my pins and disables unticks those mods (and ticks them again when you turn it off)."""
        keep = self.keep_choices.get()
        for row in self.rows:
            if row.item_id in self.plan.overridden and row.checked is not None:
                row.checked.set(not keep)
        self.refresh()

    def chosen(self, kind: str) -> list[SaveChangeRow]:
        return [row for row in self.rows if row.kind == kind and row.checked is not None and row.checked.get()]

    def refresh(self) -> None:
        """Counts in the summary and section headings follow the checkboxes."""
        on, off, subscribe = (len(self.chosen(kind)) for kind in ("on", "off", "subscribe"))
        missing = sum(1 for row in self.rows if row.kind == "missing")
        parts = [f"+{on:,} to Active" if on else "", f"−{off:,} to Inactive" if off else "",
                 f"{subscribe:,} to subscribe" if subscribe else "", f"{missing:,} can't be found" if missing else ""]
        parts = [part for part in parts if part]
        self.summary.configure(text=" · ".join(parts) if parts else "Nothing ticked: your list stays as it is.")
        for section in self.sections:
            rows = section["rows"]
            if section["check"] is not None:
                ticked = sum(1 for row in rows if row.checked.get())
                section["all"].set(ticked > 0)
                section["check"].state(["alternate"] if 0 < ticked < len(rows) else ["!alternate"])
                count = f"{ticked:,} of {len(rows):,}" if ticked != len(rows) else f"{len(rows):,}"
            else:
                count = f"{len(rows):,}"
            section["label"].configure(text=f"{section['title']} · {count}  {'▾' if section['open'] else '▸'}")
        self.apply_button.state(["!disabled"] if on or off or subscribe else ["disabled"])

    def apply(self) -> None:
        if self.apply_button.instate(["disabled"]):
            return
        targets = {row.item_id: self.plan.targets[row.item_id] for row in self.chosen("on") + self.chosen("off")}
        self.result = (targets, [row.item_id for row in self.chosen("subscribe")])
        self.destroy()


# Imported last: these modules import this one too.
from .mod_state import mod_override
from .saves import SaveFile, SaveListPlan, SaveModList, played_text, version_mismatch
from .widgets import HoverTooltip
