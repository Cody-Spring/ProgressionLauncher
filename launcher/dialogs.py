"""Toplevel dialogs: unavailable mods, remove confirm, missing mods, Progression/Homebrew update review."""
from __future__ import annotations

import queue
import sys
import time
import tkinter as tk
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path
from tkinter import BooleanVar, messagebox, ttk

from .config import WORKSHOP_URL
from .errors import steam_result_explanation, user_error_message
from .theme import UI_FONT, Rim, ui_glyph


class UnavailableModsDialog(tk.Toplevel):
    def __init__(self, parent, rows):
        super().__init__(parent)
        self.title("Unavailable Workshop items")
        self.transient(parent)
        self.configure(bg=Rim.BG)
        self.result = False
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        self.geometry("760x390")
        self.minsize(600, 340)
        ttk.Label(self, text="Some collection entries are unavailable", style="Title.TLabel").grid(row=0, column=0, sticky="w", padx=20, pady=(20, 10))
        ttk.Label(self, text="You can skip the entries below to continue.\nExisting saves may depend on them. This choice is saved and can be undone with the undo arrow.", wraplength=700).grid(row=1, column=0, sticky="w", padx=20, pady=(0, 12))
        table = ttk.Treeview(self, columns=("name", "id"), show="headings", height=5)
        table.heading("name", text="Unavailable mod", anchor="w")
        table.heading("id", text="Workshop ID", anchor="w")
        table.column("name", width=460)
        table.column("id", width=150, stretch=False)
        table.grid(row=2, column=0, sticky="nsew", padx=(20, 34))
        scroll = ttk.Scrollbar(self, orient="vertical", command=table.yview)
        scroll.grid(row=2, column=0, sticky="nse", padx=(0, 20))
        table.configure(yscrollcommand=scroll.set)
        for name, item_id in rows: table.insert("", "end", values=(name, item_id))
        buttons = ttk.Frame(self, padding=20)
        buttons.grid(row=3, column=0, sticky="ew")
        cancel = ttk.Button(buttons, text="Cancel setup", command=self.destroy)
        cancel.pack(side="left")
        ttk.Button(buttons, text="Skip listed mods and continue", command=self.accept, style="Accent.TButton").pack(side="right")
        self.bind("<Escape>", lambda _event: self.destroy())
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.grab_set()
        cancel.focus_set()

    def accept(self):
        self.result = True
        self.destroy()


MISSING_MOD_ACTIONS = {"ask": "Ask me", "subscribe": "Subscribe on Steam", "download": "Download local copy", "ignore": "Launch anyway"}


@dataclass
class SteamJob:
    """One batch of Steam or SteamCMD work: subscribe (re-subscribes mods Steam left empty), remove
    (Unsubscribe and Delete, or Delete for SteamCMD copies) or download (Download Local Copy)."""
    kind: str
    item_ids: list[str]
    subscribed: set[str] = field(default_factory=set)  # remove: the mods to unsubscribe from first


class SubscriptionDialog(tk.Toplevel):
    """Explicit per-batch choice. Enter defaults to a normal Steam subscription."""

    def __init__(self, parent, count):
        super().__init__(parent)
        self.title("Subscribe on Steam")
        self.transient(parent)
        self.resizable(False, False)
        self.result = None
        body = ttk.Frame(self, padding=20)
        body.pack()
        ttk.Label(body, text=f"Subscribe to {count} mod{'s' if count != 1 else ''} on Steam?",
                  font=(UI_FONT, 12, "bold")).pack(anchor="w")
        ttk.Label(body, text="Normal uses Steam’s download queue and keeps Steam open.\n\n"
                  "Fast uses parallel SteamCMD downloads. It can greatly increase download speed for "
                  "large batches. You’ll be asked to restart Steam once to import the files. "
                  "Both options use Steam for future updates.", wraplength=460,
                  justify="left").pack(anchor="w", pady=(10, 18))
        buttons = ttk.Frame(body)
        buttons.pack(fill="x")
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side="left")
        ttk.Button(buttons, text="Fast (experimental)", command=lambda: self.choose("fast")).pack(side="right")
        normal = ttk.Button(buttons, text="Subscribe normally", style="Accent.TButton",
                            command=lambda: self.choose("normal"))
        normal.pack(side="right", padx=8)
        self.bind("<Escape>", lambda _event: self.destroy())
        normal.bind("<Return>", lambda _event: self.choose("normal"))
        self.update_idletasks()
        x = parent.winfo_rootx() + (parent.winfo_width() - self.winfo_reqwidth()) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - self.winfo_reqheight()) // 2
        self.geometry(f"+{max(0, x)}+{max(0, y)}")
        self.grab_set()
        normal.focus_set()

    def choose(self, choice):
        self.result = choice
        self.destroy()


class RemoveConfirmDialog(tk.Toplevel):
    """Unsubscribe and Delete / Delete confirmation, with Don't ask again."""

    def __init__(self, parent, title: str, message: str, action: str):
        super().__init__(parent)
        self.title(title)
        self.transient(parent)
        self.configure(bg=Rim.BG)
        self.resizable(False, False)
        self.result = False
        self.dont_ask = BooleanVar(value=False)
        body = ttk.Frame(self, padding=20)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=message, wraplength=440, justify="left").pack(anchor="w")
        footer = ttk.Frame(body)
        footer.pack(fill="x", pady=(18, 0))
        ttk.Checkbutton(footer, text="Don't ask again", variable=self.dont_ask).pack(side="left")
        ttk.Button(footer, text="Cancel", command=self.destroy).pack(side="right")
        confirm = ttk.Button(footer, text=action, style="Accent.TButton", command=self.confirm)
        confirm.pack(side="right", padx=(0, 6))
        confirm.focus_set()
        self.bind("<Return>", lambda _event: self.confirm())
        self.bind("<Escape>", lambda _event: self.destroy())
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.update_idletasks()
        try:
            x = parent.winfo_rootx() + max(0, (parent.winfo_width() - self.winfo_reqwidth()) // 2)
            y = parent.winfo_rooty() + max(0, (parent.winfo_height() - self.winfo_reqheight()) // 3)
            self.geometry(f"+{x}+{y}")
        except tk.TclError:
            pass
        try:
            self.grab_set()
        except tk.TclError:
            pass

    def confirm(self) -> None:
        self.result = True
        self.destroy()


class MissingModsDialog(tk.Toplevel):
    """Asked by PLAY NOW when Progression mods are missing: subscribe, download a local copy, or launch without them."""

    def __init__(self, parent, names: list[str]):
        super().__init__(parent)
        self.title("Missing mods")
        self.transient(parent)
        self.configure(bg=Rim.BG)
        self.resizable(False, False)
        self.result: str | None = None
        self.dont_ask = BooleanVar(value=False)
        body = ttk.Frame(self, padding=20)
        body.pack(fill="both", expand=True)
        count = len(names)
        ttk.Label(body, text=f"{count} Progression mod{'s are' if count != 1 else ' is'} missing", style="Title.TLabel").pack(anchor="w")
        listed = "\n".join(f"• {name}" for name in names[:8])
        if count > 8:
            listed += f"\n…and {count - 8} more"
        ttk.Label(body, text=listed, style="Muted.TLabel", justify="left", wraplength=440).pack(anchor="w", pady=(10, 12))
        ttk.Label(body, text="How do you want to get them before RimWorld starts?", wraplength=440, justify="left").pack(anchor="w")
        choices = ttk.Frame(body)
        choices.pack(fill="x", pady=(12, 0))
        choices.columnconfigure(0, weight=1)
        for row, (action, label, note, style) in enumerate((
            ("subscribe", "Subscribe on Steam", "Steam downloads them, then RimWorld starts.", "Accent.TButton"),
            ("download", "Download Local Copy", "SteamCMD puts a copy in RimWorld's Mods folder.", "TButton"),
            ("ignore", "Launch anyway", "Start RimWorld without them. Mods that need them may not work.", "TButton"),
        )):
            button = ttk.Button(choices, text=label, style=style, command=lambda action=action: self.choose(action))
            button.grid(row=row, column=0, sticky="ew", pady=(0, 2))
            ttk.Label(choices, text=note, style="Muted.TLabel").grid(row=row, column=1, sticky="w", padx=(12, 0))
            if row == 0:
                button.focus_set()
        footer = ttk.Frame(body)
        footer.pack(fill="x", pady=(16, 0))
        ttk.Checkbutton(footer, text="Don't ask again", variable=self.dont_ask).pack(side="left")
        ttk.Button(footer, text="Cancel", command=self.destroy).pack(side="right")
        self.bind("<Escape>", lambda _event: self.destroy())
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.update_idletasks()
        try:
            x = parent.winfo_rootx() + max(0, (parent.winfo_width() - self.winfo_reqwidth()) // 2)
            y = parent.winfo_rooty() + max(0, (parent.winfo_height() - self.winfo_reqheight()) // 3)
            self.geometry(f"+{x}+{y}")
        except tk.TclError:
            pass
        try:
            self.grab_set()
        except tk.TclError:
            pass

    def choose(self, action: str) -> None:
        self.result = action
        self.destroy()


class PackUpdateRow:
    """One added or removed mod in the Progression update review."""

    def __init__(self, item: "WorkshopItem", kind: str) -> None:
        self.item, self.kind = item, kind
        self.state = "todo"          # todo, working, done, failed, waiting, none
        self.message = ""
        self.done_action = ""
        self.action = ""
        self.source = "progression"   # "progression" or the homebrew collection ID behind this change
        self.subscribed = False
        self.widgets: dict[str, object] = {}

    @property
    def item_id(self) -> str:
        return self.item.item_id

    @property
    def name(self) -> str:
        return self.item.title or f"Workshop item {self.item.item_id}"


class PackUpdateDialog(tk.Toplevel):
    """Review a Progression or homebrew pack change one mod at a time.

    Each added mod can be subscribed on Steam or downloaded as a local copy, and each removed mod
    unsubscribed and deleted, or just disabled, right here, with a spinner while it works and a tick when
    it is done. The bulk buttons at the top do one kind of change for every mod that needs it. Before
    Apply update nothing changes in the mod lists, so a save in progress keeps its load order.
    """

    SPIN_MS = 70
    POLL_MS = 1500
    STEAM_WAIT_SECONDS = 20 * 60
    # Steam jobs run in batches this big, so Stop can cancel the rest of a long bulk run.
    BATCH = 10
    # The search box shows once the list is longer than this.
    SEARCH_ROWS = 15
    ACTION_VERBS = {"remove": "Removing", "subscribe": "Subscribing", "download": "Downloading", "disable": "Disabling"}

    def __init__(self, app, added: list["WorkshopItem"], removed: list["WorkshopItem"], *, applied: bool = False,
                 sources: dict[str, str] | None = None, groups: dict[str, str] | None = None,
                 heading: str | None = None) -> None:
        super().__init__(app)
        self.app = app
        self.applied = applied
        self.custom_heading = heading
        # Section titles: Progression first, then each homebrew pack in the order given.
        self.groups = {"progression": "PROGRESSION", **(groups or {})}
        try:
            self.pack_names = {pack.collection_id: pack.title for pack in load_homebrew_packs()}
        except (OSError, ValueError):
            self.pack_names = {}
        self.spin_angle = 0
        self.spin_after: str | None = None
        self.jobs: "queue.Queue[tuple[str, PackUpdateRow]]" = queue.Queue()
        self.queue_running = False
        self.verifying_removals = False
        self.run_rows: list[PackUpdateRow] = []  # The rows started since the dialog was last idle.
        result = app.current_result
        self.installed = set(result.installed_ids) if result is not None else set()
        self.pinned = load_always_enabled_ids()
        self.rows = [PackUpdateRow(item, "removed") for item in removed] + [PackUpdateRow(item, "added") for item in added]
        for row in self.rows:
            row.source = (sources or {}).get(row.item_id, "progression")
            if row.source not in self.groups:
                self.groups[row.source] = "HOMEBREW"
            self.classify(row)
        self.sections: list[dict] = []
        self.search = tk.StringVar()

        only_homebrew = bool(self.rows) and all(row.source != "progression" for row in self.rows)
        self.title("Homebrew packs" if only_homebrew else "Progression updated" if applied else "Progression update")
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
        self.heading = ttk.Label(top, style="Title.TLabel")
        self.heading.grid(row=0, column=0, sticky="w")
        self.summary = ttk.Label(top, style="Muted.TLabel")
        self.summary.grid(row=1, column=0, sticky="w", pady=(2, 0))
        # A thin bar under the summary while a bulk job runs.
        self.progress_bar = tk.Canvas(top, height=4, bg=Rim.BG, highlightthickness=0, bd=0)
        self.progress_bar.bind("<Configure>", lambda _event: self.draw_progress())

        # Search on the left, the bulk buttons on the right. Each bulk button shows only when it has work.
        bar = ttk.Frame(body)
        bar.grid(row=1, column=0, sticky="ew", pady=(12, 0))
        self.search_entry = ttk.Entry(bar, textvariable=self.search, width=26)
        if len(self.rows) > self.SEARCH_ROWS:
            self.search_entry.pack(side="left")
            HoverTooltip(self.search_entry, lambda: "Type part of a mod's name to find it in the list.")
            self.search_hint = tk.Label(bar, text="Search mods", bg=Rim.FIELD, fg=Rim.MUTED, bd=0, font=(UI_FONT, 10))
            self.search_hint.place(in_=self.search_entry, x=8, rely=0.5, anchor="w")
            self.search_hint.bind("<Button-1>", lambda _event: self.search_entry.focus_set())
            self.search.trace_add("write", lambda *_args: self.search_changed())
        self.bulk_frame = ttk.Frame(bar)
        self.bulk_frame.pack(side="right")
        self.stop_button = ttk.Button(self.bulk_frame, text="Stop", command=self.stop)
        HoverTooltip(self.stop_button, lambda: "Cancel queued actions and stop any fast downloads before restarting Steam.")
        self.remove_all_button = ttk.Button(self.bulk_frame, style="Accent.TButton", command=self.remove_all)
        HoverTooltip(self.remove_all_button, self.remove_all_tooltip)
        self.subscribe_all_button = ttk.Button(self.bulk_frame, style="Accent.TButton", command=self.subscribe_all)
        HoverTooltip(self.subscribe_all_button, lambda: "Subscribe to every added mod with the Steam app you're signed "
                                                         "in to. Steam downloads them.")
        self.download_all_button = ttk.Button(self.bulk_frame, command=self.download_all)
        HoverTooltip(self.download_all_button, lambda: "Download a copy of every added mod with SteamCMD into RimWorld's "
                                                        "Mods folder, without subscribing.")
        self.bulk_buttons = (self.stop_button, self.remove_all_button, self.subscribe_all_button, self.download_all_button)
        self.bulk_shown: tuple = ()

        # The rows scroll inside a panel; the buttons stay put above and below.
        panel = ttk.Frame(body, style="Panel.TFrame", padding=1)
        panel.grid(row=3, column=0, sticky="nsew", pady=(10, 0))
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(panel, bg=Rim.PANEL, highlightthickness=0, bd=0, width=700)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(panel, orient="vertical", command=self.canvas.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.canvas.configure(yscrollcommand=scroll.set)
        self.list_frame = tk.Frame(self.canvas, bg=Rim.PANEL)
        self.list_window = self.canvas.create_window(0, 0, anchor="nw", window=self.list_frame)
        self.list_frame.bind("<Configure>", lambda _event: self.fit_list())
        self.canvas.bind("<Configure>", self.canvas_resized)
        for widget in (self.canvas, self.list_frame):
            self.bind_wheel(widget)
        self.list_frame.columnconfigure(0, weight=1)
        self.build_rows()

        self.note = ttk.Label(body, style="Muted.TLabel", wraplength=700, justify="left")
        self.note.grid(row=4, column=0, sticky="ew", pady=(12, 0))
        footer = ttk.Frame(body)
        footer.grid(row=5, column=0, sticky="ew", pady=(12, 0))
        self.auto_check = ttk.Checkbutton(footer, text="Check for updates when the launcher opens",
                                          variable=app.check_pack_on_launch, command=app.save_configured_paths)
        if not heading:  # A homebrew change made in Settings isn't an update check.
            self.auto_check.pack(side="left")
        self.apply_button = ttk.Button(footer, text="Apply update", style="Accent.TButton", command=self.apply_update)
        self.apply_button.pack(side="right")
        HoverTooltip(self.apply_button, lambda: "Switch your mod lists to the new pack. Added mods you haven't "
                                                "got yet wait under Missing Mods; removed mods stop loading unless you pinned them.")
        self.later_button = ttk.Button(footer, text="Not now", command=self.close)
        self.later_button.pack(side="right", padx=(0, 8))
        HoverTooltip(self.later_button, lambda: "Keep your current mod lists and load order. Anything you got here waits as an "
                                                "inactive mod. The gold button stays so you can review the update later.")
        self.bind("<Escape>", lambda _event: self.close())
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.refresh_header()
        self.update_idletasks()
        self.canvas.configure(height=max(180, min(self.list_frame.winfo_reqheight() + 2, 560)))
        self.update_idletasks()
        self.place_window()
        self.focus_set()

    def place_window(self) -> None:
        """Centre over the launcher, at the size you last gave this window."""
        size = str(load_settings().get("review_window_size") or "")
        try:
            width, height = (int(part) for part in size.split("x"))
        except ValueError:
            width, height = self.winfo_reqwidth(), self.winfo_reqheight()
        else:
            width, height = max(600, width), max(380, height)
        try:
            width = min(width, self.winfo_screenwidth() - 40)
            height = min(height, self.winfo_screenheight() - 80)
            x = self.app.winfo_rootx() + max(0, (self.app.winfo_width() - width) // 2)
            y = self.app.winfo_rooty() + max(0, (self.app.winfo_height() - height) // 3)
            self.geometry(f"{width}x{height}+{x}+{y}" if size else f"+{x}+{y}")
        except tk.TclError:
            pass

    def remember_size(self) -> None:
        try:
            size = f"{self.winfo_width()}x{self.winfo_height()}"
            if self.winfo_width() <= 1:
                return
            settings = load_settings()
            if settings.get("review_window_size") != size:
                settings["review_window_size"] = size
                save_settings(settings)
        except (tk.TclError, OSError):
            pass

    def bind_wheel(self, widget) -> None:
        widget.bind("<MouseWheel>", self.wheel, add="+")
        widget.bind("<Button-4>", lambda _event: self.canvas.yview_scroll(-3, "units"), add="+")
        widget.bind("<Button-5>", lambda _event: self.canvas.yview_scroll(3, "units"), add="+")

    # --- rows ---------------------------------------------------------------------
    def classify(self, row: PackUpdateRow) -> None:
        """Work out what a row can do. Mods with nothing to do start ticked off."""
        row.subscribed = self.app.is_steam_subscribed(row.item_id)
        if row.kind == "added":
            if row.item_id in self.installed or row.subscribed:
                row.state, row.message = "none", "Already installed"
        else:
            if not self.app.removal_folders(row.item_id):
                row.state, row.message = "none", "Not installed · nothing to remove"

    def build_rows(self) -> None:
        """Rows grouped by what caused them: Progression, then each homebrew pack. A pack title only shows
        when more than one pack changed; the window heading names a single one. Mods with nothing to do
        sit under a line at the bottom of their part of the list that folds them away. Every review
        starts with them unfolded; the folded state isn't remembered."""
        self.building = True
        self.wrap_timer = None
        self.row_wrap_width = None
        frame = self.list_frame
        line = 0
        sources = [source for source in self.groups if any(row.source == source for row in self.rows)]
        grouped = len(sources) > 1
        for source in sources:
            group = None
            if grouped:
                group = ttk.Label(frame, text=self.groups[source], style="RowGroup.TLabel")
                group.grid(row=line, column=0, sticky="w", padx=14, pady=(16 if line else 12, 0))
                self.bind_wheel(group)
                line += 1
            labels = (("removed", "REMOVED FROM PROGRESSION"), ("added", "ADDED TO PROGRESSION")) if source == "progression" \
                else (("removed", "LEAVING YOUR LIST"), ("added", "JOINING YOUR LIST"))
            for kind, label in labels:
                rows = [row for row in self.rows if row.kind == kind and row.source == source]
                if not rows:
                    continue
                head = ttk.Label(frame, text=f"{label} · {len(rows)}", style="RowHead.TLabel")
                head.grid(row=line, column=0, sticky="w", padx=14, pady=(12 if line else 10, 4))
                self.bind_wheel(head)
                section_frame = tk.Frame(frame, bg=Rim.PANEL)
                section_frame.grid(row=line + 1, column=0, sticky="ew")
                section_frame.columnconfigure(1, weight=1)
                self.bind_wheel(section_frame)
                line += 2
                todo = sorted((row for row in rows if row.state != "none"), key=lambda row: row.name.lower())
                idle = sorted((row for row in rows if row.state == "none"), key=lambda row: row.name.lower())
                section = {"source": source, "kind": kind, "group": group, "head": head, "frame": section_frame,
                           "rows": todo, "idle": idle, "toggle": None, "idle_frame": None, "open": False}
                self.build_row_widgets(section_frame, todo, 0)
                if idle:
                    toggle = ttk.Label(section_frame, style="RowNote.TLabel", cursor="hand2")
                    toggle.grid(row=len(todo), column=0, columnspan=3, sticky="w", padx=(14, 0), pady=(4, 8))
                    toggle.bind("<Button-1>", lambda _event, s=section: self.toggle_idle(s))
                    toggle.bind("<Enter>", lambda _event, t=toggle: t.configure(foreground=Rim.CYAN))
                    toggle.bind("<Leave>", lambda _event, t=toggle: t.configure(foreground=Rim.MUTED))
                    self.bind_wheel(toggle)
                    section["toggle"] = toggle
                self.sections.append(section)
                if idle:
                    self.toggle_idle(section, True)
                self.draw_toggle(section)
        if not self.rows:
            ttk.Label(frame, text="Nothing changed.", style="RowNote.TLabel").grid(row=0, column=0, padx=14, pady=14)
        self.building = False
        self.schedule_wrap_rows()

    def draw_toggle(self, section: dict) -> None:
        toggle = section["toggle"]
        if toggle is None:
            return
        count = len(section["idle"])
        what = "already installed" if section["kind"] == "added" else "not installed · nothing to remove"
        toggle.configure(text=f"{count:,} {what}  {'▾' if section['open'] else '▸'}")

    def toggle_idle(self, section: dict, show: bool | None = None) -> None:
        """Show or hide the mods with nothing to do. Their rows are only built the first time they show."""
        show = not section["open"] if show is None else show
        if show == section["open"]:
            return
        section["open"] = show
        if section["idle_frame"] is None:
            idle_frame = tk.Frame(section["frame"], bg=Rim.PANEL)
            idle_frame.columnconfigure(1, weight=1)
            self.bind_wheel(idle_frame)
            section["idle_frame"] = idle_frame
            self.build_row_widgets(idle_frame, section["idle"], 0)
            self.schedule_wrap_rows()
        if show:
            section["idle_frame"].grid(row=len(section["rows"]) + 1, column=0, columnspan=3, sticky="ew")
        else:
            section["idle_frame"].grid_remove()
        self.draw_toggle(section)
        if not self.building:
            self.apply_search()

    def build_row_widgets(self, frame, rows: list[PackUpdateRow], line: int) -> int:
        for row in rows:
            icon = tk.Canvas(frame, width=22, height=22, bg=Rim.PANEL, highlightthickness=0, bd=0)
            icon.grid(row=line, column=0, sticky="n", padx=(14, 8), pady=(7, 0))
            text = tk.Frame(frame, bg=Rim.PANEL)
            text.grid(row=line, column=1, sticky="ew", pady=5)
            name = ttk.Label(text, text=row.name, style="Row.TLabel", cursor="hand2")
            name.pack(anchor="w")
            name.bind("<Button-1>", lambda _event, r=row: self.show_mod(r))
            name.bind("<Enter>", lambda _event, n=name: n.configure(foreground=Rim.CYAN))
            name.bind("<Leave>", lambda _event, n=name: n.configure(foreground=Rim.TEXT))
            HoverTooltip(name, lambda r=row: "Show it in the launcher's mod lists." if self.shows_in_lists(r)
                         else "Open its Workshop page.")
            note = ttk.Label(text, style="RowNote.TLabel")
            note.pack(anchor="w")
            actions = tk.Frame(frame, bg=Rim.PANEL)
            actions.grid(row=line, column=2, sticky="e", padx=(8, 14))
            row.widgets = {"icon": icon, "text": text, "note": note, "actions": actions, "name": name}
            for widget in (icon, text, name, note, actions):
                self.bind_wheel(widget)
            self.draw_row(row)
            line += 1
        return line

    def shows_in_lists(self, row: PackUpdateRow) -> bool:
        result = self.app.current_result
        return result is not None and (row.item_id in result.installed_ids or row.item_id in result.required)

    def show_mod(self, row: PackUpdateRow) -> None:
        """Clicking a name selects the mod in the launcher, or opens its Workshop page if the lists don't have it."""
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

    def row_note(self, row: PackUpdateRow) -> str:
        """What you need to know about this mod now. The pack it came from is already in the heading."""
        parts = [row.item.collection] if row.item.collection and row.source == "progression" else []
        if row.message:
            parts.append(row.message)
        elif row.state in ("todo", "failed"):
            if row.kind == "removed":
                parts.append("Subscribed on Steam" if row.subscribed else "Local copy")
                if row.item_id in self.pinned:
                    parts.append("Pinned · keeps loading" if self.applied else "Pinned · keeps loading after the update")
            else:
                parts.append("Not installed")
        return " · ".join(parts)

    def draw_row(self, row: PackUpdateRow) -> None:
        if not row.widgets:
            return
        self.draw_icon(row)
        actions = row.widgets["actions"]
        for child in actions.winfo_children():
            child.destroy()
        if row.state in ("todo", "failed"):
            if row.kind == "added":
                subscribe = ttk.Button(actions, text="Subscribe", style="RowAccent.TButton",
                                       command=lambda r=row: self.start(r, "subscribe"))
                subscribe.pack(side="left")
                HoverTooltip(subscribe, lambda: "Subscribe with the Steam app you're signed in to. Steam downloads it.")
                local = ttk.Button(actions, text="Download to Local", style="Row.TButton",
                                   command=lambda r=row: self.start(r, "download"))
                local.pack(side="left", padx=(6, 0))
                HoverTooltip(local, lambda: "Download a copy with SteamCMD into RimWorld's Mods folder, without subscribing.")
            else:
                disable = ttk.Button(actions, text="Disable", style="Row.TButton", command=lambda r=row: self.disable(r))
                disable.pack(side="left")
                HoverTooltip(disable, lambda: "Keep its files but stop it loading: it moves to Inactive Mods "
                                              "(and is unpinned if you pinned it). Ctrl+Z in the launcher undoes it.")
                subscribed = row.subscribed
                label = "Unsubscribe and Delete" if subscribed else "Delete"
                remove = ttk.Button(actions, text=label, style="Row.TButton", command=lambda r=row: self.start(r, "remove"))
                remove.pack(side="left", padx=(6, 0))
                HoverTooltip(remove, lambda: "Unsubscribe on Steam and delete its files from this PC." if subscribed
                             else "Delete its files from this PC.")
        row.widgets["note"].configure(text=self.row_note(row),
                                      foreground={"failed": "#f08a7e", "waiting": Rim.GOLD}.get(row.state, Rim.MUTED))
        if not self.building:
            self.schedule_wrap_rows()

    def schedule_wrap_rows(self) -> None:
        if self.wrap_timer is None:
            self.wrap_timer = self.after_idle(self.wrap_rows)

    def wrap_rows(self) -> None:
        """Long notes (errors, pinned hints) wrap beside the buttons instead of running under them. The buttons
        share one grid column, so the widest row's buttons decide the room left for text."""
        self.wrap_timer = None
        width = self.canvas.winfo_width()
        if width <= 1:
            width = int(self.canvas.cget("width"))
        drawn = [row for row in self.rows if row.widgets]
        if not drawn:
            return
        widest = max(row.widgets["actions"].winfo_reqwidth() for row in drawn)
        wrap = max(180, width - widest - 84)
        if self.row_wrap_width != wrap:
            self.row_wrap_width = wrap
            for row in drawn:
                for key in ("note", "name"):
                    row.widgets[key].configure(wraplength=wrap)

    def draw_icon(self, row: PackUpdateRow) -> None:
        icon = row.widgets.get("icon")
        if icon is None:
            return
        icon.delete("all")
        if row.state == "working":
            icon.create_oval(4, 4, 18, 18, outline=Rim.BUTTON_EDGE, width=2)
            icon.create_arc(4, 4, 18, 18, start=-self.spin_angle, extent=100, style="arc", outline=Rim.CYAN, width=2.5)
        else:
            glyph = {"done": "check", "none": "check-off", "failed": "failed", "waiting": "waiting"}.get(row.state, row.kind)
            icon.create_image(11, 11, image=ui_glyph(icon, glyph))

    def wheel(self, event) -> str:
        delta = event.delta
        units = -delta if sys.platform == "darwin" else -int(delta / 120) * 3 if abs(delta) >= 120 else (-1 if delta > 0 else 1)
        self.canvas.yview_scroll(units, "units")
        return "break"

    def canvas_resized(self, event) -> None:
        self.canvas.itemconfigure(self.list_window, width=event.width)
        self.schedule_wrap_rows()

    def fit_list(self) -> None:
        self.canvas.configure(scrollregion=(0, 0, self.list_frame.winfo_reqwidth(), self.list_frame.winfo_reqheight()))

    # --- search -------------------------------------------------------------------
    def search_changed(self) -> None:
        text = self.search.get().strip()
        if text:
            self.search_hint.place_forget()
        else:
            self.search_hint.place(in_=self.search_entry, x=8, rely=0.5, anchor="w")
        self.apply_search()
        self.canvas.yview_moveto(0)

    def apply_search(self) -> None:
        """Hide rows whose name doesn't match, and any part of the list left empty."""
        text = self.search.get().strip().lower()
        matches = lambda row: not text or text in row.name.lower() or text == row.item_id
        for section in self.sections:
            visible = 0
            for row in section["rows"] + section["idle"]:
                if not row.widgets:
                    continue
                show = matches(row)
                for key in ("icon", "text", "actions"):
                    widget = row.widgets[key]
                    if show and not widget.winfo_manager():
                        widget.grid()
                    elif not show and widget.winfo_manager():
                        widget.grid_remove()
            visible = sum(1 for row in section["rows"] + section["idle"] if matches(row))
            for widget in (section["head"], section["frame"]):
                if visible and not widget.winfo_manager():
                    widget.grid()
                elif not visible and widget.winfo_manager():
                    widget.grid_remove()
        for group in {id(s["group"]): s["group"] for s in self.sections if s["group"] is not None}.values():
            shown = any(s["head"].winfo_manager() for s in self.sections if s["group"] is group)
            if shown and not group.winfo_manager():
                group.grid()
            elif not shown and group.winfo_manager():
                group.grid_remove()

    # --- header, bulk buttons, footer ---------------------------------------------
    def actionable(self, row: PackUpdateRow) -> bool:
        """Rows that a bulk button would act on. A removed mod you pinned is kept."""
        if row.state not in ("todo", "failed"):
            return False
        return row.kind == "added" or row.item_id not in self.pinned

    def bulk_rows(self, kind: str) -> list[PackUpdateRow]:
        return [row for row in self.rows if row.kind == kind and self.actionable(row)]

    def remove_all_tooltip(self) -> str:
        rows = self.bulk_rows("removed")
        subscribed = sum(1 for row in rows if row.subscribed)
        steps = []
        if subscribed:
            steps.append(f"Unsubscribe from {subscribed} mod{'s' if subscribed != 1 else ''} on Steam and delete {'their' if subscribed != 1 else 'its'} files")
        if len(rows) - subscribed:
            local = len(rows) - subscribed
            steps.append(f"delete {local} local cop{'ies' if local != 1 else 'y'}")
        lead = " and ".join(steps) + "." if steps else "Nothing to remove."
        return lead[0].upper() + lead[1:] + " Mods you pinned are kept."

    def working(self) -> bool:
        return any(row.state == "working" for row in self.rows)

    def single_pack_name(self) -> str:
        sources = {row.source for row in self.rows}
        if len(sources) == 1:
            source = next(iter(sources))
            if source != "progression":
                return self.pack_names.get(source, "")
        return ""

    def refresh_header(self) -> None:
        added = sum(1 for row in self.rows if row.kind == "added")
        removed = len(self.rows) - added
        homebrew = any(row.source != "progression" for row in self.rows)
        if self.custom_heading:
            self.heading.configure(text=self.custom_heading)
        elif self.applied:
            self.heading.configure(text="Progression is up to date")
        elif homebrew and all(row.source != "progression" for row in self.rows):
            name = self.single_pack_name()
            self.heading.configure(text=f"{name} changed on Steam" if name else "Your homebrew packs changed on Steam")
        elif homebrew:
            self.heading.configure(text="Progression and your homebrew packs changed on Steam")
        else:
            self.heading.configure(text="Progression has changed on Steam")
        if self.working():
            finished = sum(1 for row in self.run_rows if row.state != "working")
            actions = {row.action for row in self.run_rows}
            verb = self.ACTION_VERBS.get(next(iter(actions)), "Working") if len(actions) == 1 else "Working"
            self.summary.configure(text=f"{verb}… {finished:,} of {len(self.run_rows):,} done")
            if not self.progress_bar.winfo_manager():
                self.progress_bar.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        else:
            self.run_rows = []
            parts = [f"{count:,} mod{'s' if count != 1 else ''} {what}" for count, what in ((removed, "removed"), (added, "added")) if count]
            done = sum(1 for row in self.rows if row.state == "done")
            if done:
                parts.append(f"{done:,} done")
            self.summary.configure(text=" · ".join(parts) or "Nothing changed")
            if self.progress_bar.winfo_manager():
                self.progress_bar.grid_remove()
        self.draw_progress()
        self.update_bulk_buttons()
        if self.applied:
            self.note.configure(text="Your mod lists already include this change. Anything you do here updates them as it finishes.")
            self.apply_button.configure(text="Done", command=self.close)
            self.later_button.pack_forget()
        else:
            self.note.configure(text="Nothing in your mod lists changes until you click Apply update, so a save in progress "
                                     "keeps its load order. Mods you get here wait as inactive until then.")

    def draw_progress(self) -> None:
        bar = self.progress_bar
        bar.delete("all")
        width = bar.winfo_width()
        if width <= 1 or not self.run_rows:
            return
        finished = sum(1 for row in self.run_rows if row.state != "working")
        bar.create_rectangle(0, 0, width, 4, fill=Rim.PANEL, width=0)
        bar.create_rectangle(0, 0, max(4, int(width * finished / len(self.run_rows))), 4, fill=Rim.CYAN, width=0)

    def update_bulk_buttons(self) -> None:
        removable = self.bulk_rows("removed")
        addable = self.bulk_rows("added")
        if self.verifying_removals:
            self.remove_all_button.configure(text="Checking Steam...", state="disabled")
        elif removable:
            self.remove_all_button.configure(state="normal")
            what = "Unsubscribe and Delete removed" if any(row.subscribed for row in removable) else "Delete removed"
            self.remove_all_button.configure(text=f"{what} ({len(removable):,})")
        if addable:
            self.subscribe_all_button.configure(text=f"Subscribe to added ({len(addable):,})")
            self.download_all_button.configure(text=f"Download added locally ({len(addable):,})")
        shown = tuple(button for button, visible in ((self.stop_button, not self.jobs.empty() or self.app.steamcmd_stop is not None),
                                                     (self.remove_all_button, bool(removable)),
                                                     (self.subscribe_all_button, bool(addable)),
                                                     (self.download_all_button, bool(addable))) if visible)
        if shown != self.bulk_shown:
            self.bulk_shown = shown
            for button in self.bulk_buttons:
                button.pack_forget()
            for button in shown:
                button.pack(side="left", padx=(8, 0))

    # --- jobs ---------------------------------------------------------------------
    def start(self, row: PackUpdateRow, action: str, *, defer=False) -> None:
        if row.state == "working":
            return
        if not self.working():
            self.run_rows = []
        self.run_rows.append(row)
        row.state, row.message, row.action = "working", {"subscribe": "Waiting to subscribe…",
                                                           "download": "Waiting to download…",
                                                           "remove": "Waiting to remove…"}[action], action
        self.draw_row(row)
        self.spin()
        self.jobs.put((action, row))
        self.refresh_header()
        if not defer:
            self.start_queue()

    def start_queue(self):
        if not self.queue_running and not self.jobs.empty():
            self.queue_running = True
            self.app.run_worker(self.run_jobs)

    def start_all(self, rows: list[PackUpdateRow], action: str) -> None:
        for row in rows:
            self.start(row, action, defer=True)
        self.start_queue()
        self.refresh_header()

    def remove_all(self) -> None:
        if self.verifying_removals:
            return
        rows = self.bulk_rows("removed")
        if not rows:
            return
        if self.app.confirm_removal.get():
            subscribed = sum(1 for row in rows if row.subscribed)
            title = "Unsubscribe and Delete" if subscribed else "Delete"
            listed = "\n".join(f"• {row.name}" for row in rows[:8]) + (f"\n…and {len(rows) - 8:,} more" if len(rows) > 8 else "")
            what = (f"unsubscribe from {subscribed:,} on Steam and delete their files from this PC" if subscribed
                    else "delete their files from this PC")
            message = f"{title} {len(rows):,} mod{'s' if len(rows) != 1 else ''}? This will {what}.\n\n{listed}"
            if not self.app.ask_removal(title, message, parent=self):
                return
        # Verify the whole selection before queuing even the first unsubscribe.
        self.verifying_removals = True
        self.apply_button.state(["disabled"])
        self.update_bulk_buttons()
        selected = {row.item_id for row in rows}
        progression = {row.item_id for row in rows if row.source == "progression"}

        def verify() -> None:
            try:
                fresh = fetch_required_items(self.app.progress, refresh_titles=False, save_cache=False,
                                             fallback_to_cache=False, api_only=True)
                packs = active_homebrew_packs(load_homebrew_packs())
                updates = {pack.collection_id: checked_homebrew_collection(pack, self.app.progress) for pack in packs}
                required, _ = compose_pack(fresh, updated_homebrew_packs(packs, updates))
                conflict = bool(progression.intersection(fresh) or selected.intersection(required))
            except Exception as exc:
                error = user_error_message(exc)
                self.later(lambda: complete(error, False))
                return
            self.later(lambda: complete(None, conflict))

        def complete(error: str | None, conflict: bool) -> None:
            if not self.winfo_exists():
                return
            self.verifying_removals = False
            self.apply_button.state(["!disabled"])
            self.update_bulk_buttons()
            if error is not None or conflict:
                reason = ("Steam still lists one or more selected mods. Check for updates again." if conflict
                          else f"Could not verify the removals with Steam.\n\n{error}")
                messagebox.showwarning("Bulk removal cancelled", f"No mods were removed. {reason}", parent=self)
                if conflict and not self.applied:
                    self.app.pending_pack_items = None
                    self.app.pending_homebrew = {}
                    self.app.set_pack_button_state("idle")
                    self.close()
                return
            pinned = load_always_enabled_ids()
            self.start_all([row for row in rows if self.actionable(row) and row.item_id not in pinned], "remove")

        self.app.run_worker(verify)

    def subscribe_all(self) -> None:
        self.start_all(self.bulk_rows("added"), "subscribe")

    def download_all(self) -> None:
        self.start_all(self.bulk_rows("added"), "download")

    def stop(self) -> None:
        """Cancel queued actions and stop fast downloads before the import."""
        if self.app.steamcmd_stop is not None:
            self.app.stop_downloads()
        stopped = []
        while True:
            try:
                _action, row = self.jobs.get_nowait()
            except queue.Empty:
                break
            stopped.append(row)
        for row in stopped:
            row.state, row.message, row.action = "todo", "Stopped before it started", ""
            if row in self.run_rows:
                self.run_rows.remove(row)
            self.draw_row(row)
        if stopped:
            self.app.progress(f"Stopped {len(stopped):,} queued mod change{'s' if len(stopped) != 1 else ''} in the update review.")
        self.refresh_header()
        self.check_finished()

    def disable(self, row: PackUpdateRow) -> None:
        """Keep the files, stop the mod loading: a soft move to Inactive, which also clears a pin."""
        if row.state == "working":
            return
        if not self.app.change_mod_overrides({row.item_id}, "inactive", "Disable (update review)", allow_busy=True):
            return
        self.pinned.discard(row.item_id)
        row.state, row.message, row.done_action = "done", "Kept · inactive", "disable"
        self.draw_row(row)
        self.refresh_header()

    def mark_started(self, rows: list[PackUpdateRow], action: str) -> None:
        """From the worker: the queued rows it picked up now say what they're doing."""
        text = {"subscribe": "Subscribing on Steam…", "download": "Downloading with SteamCMD…", "remove": "Removing…"}[action]

        def apply() -> None:
            for row in rows:
                if row.state == "working" and row.message.startswith("Waiting to"):
                    row.message = text
                    try:
                        if self.winfo_exists():
                            self.draw_row(row)
                    except tk.TclError:
                        return
            try:
                if self.winfo_exists():
                    self.refresh_header()
            except tk.TclError:
                pass
        self.later(apply)

    def run_jobs(self) -> None:
        """Worker thread: run queued jobs in order. Neighbouring Steam jobs share one Steam request, up to BATCH."""
        try:
            while True:
                try:
                    action, row = self.jobs.get_nowait()
                except queue.Empty:
                    return
                batch = [row]
                if action in ("subscribe", "remove"):
                    combine = action == "subscribe" and self.app.fast_subscribe.get()
                    while combine or len(batch) < self.BATCH:
                        try:
                            next_action, next_row = self.jobs.get_nowait()
                        except queue.Empty:
                            break
                        if next_action == action:
                            batch.append(next_row)
                        else:
                            # Put it back at the front: the queue has no front, so requeue everything after it.
                            rest = [(next_action, next_row)]
                            while True:
                                try:
                                    rest.append(self.jobs.get_nowait())
                                except queue.Empty:
                                    break
                            for job in rest:
                                self.jobs.put(job)
                            break
                self.mark_started(batch, action)
                try:
                    if action == "subscribe":
                        self.job_subscribe(batch)
                    elif action == "remove":
                        self.job_remove(batch)
                    else:
                        self.job_download(row)
                except Exception as exc:  # Report any failure on its rows instead of losing the thread.
                    for item in batch:
                        self.finish(item, "failed", user_error_message(exc))
        finally:
            self.queue_running = False
            if not self.jobs.empty():
                self.queue_running = True
                self.app.run_worker(self.run_jobs)

    def game_root(self) -> Path:
        return rimworld_game_root_from_mods_path(Path(self.app.local_mods_path.get()))

    def job_subscribe(self, rows: list[PackUpdateRow]) -> None:
        ids = [row.item_id for row in rows]
        report = self.app.subscribe_batch(self.game_root(), ids, parent=self)
        results = report.get("results", {})
        for row in rows:
            entry = results.get(row.item_id, {})
            if entry.get("result") == STEAM_RESULT_OK:
                self.app.progress(f"Subscribed to {row.name} ({row.item_id}) on Steam from the pack update review.")
                self.later(lambda r=row: self.wait_for_steam(r, time.monotonic()))
            else:
                self.finish(row, "failed", "Steam couldn't subscribe: " + steam_result_explanation(entry))

    def wait_for_steam(self, row: PackUpdateRow, started: float) -> None:
        """Steam downloads in the background. The row ticks once the mod's About.xml arrives."""
        if not self.winfo_exists():
            return
        workshop = Path(self.app.workshop_path.get().strip() or ".")
        if (workshop / row.item_id / "About" / "About.xml").is_file():
            self.finish(row, "done", "Subscribed · downloaded by Steam", action="subscribe")
            return
        if time.monotonic() - started > self.STEAM_WAIT_SECONDS:
            self.finish(row, "waiting", "Subscribed · Steam is still downloading it")
            return
        row.message = "Subscribed · Steam is downloading…"
        self.draw_row(row)
        self.after(self.POLL_MS, lambda: self.wait_for_steam(row, started))

    def job_remove(self, rows: list[PackUpdateRow]) -> None:
        subscribed = [row.item_id for row in rows if self.app.is_steam_subscribed(row.item_id)]
        failed: dict[str, str] = {}
        if subscribed:
            report = unsubscribe_and_confirm(self.game_root(), subscribed)
            for item_id in subscribed:
                entry = report.get("results", {}).get(item_id, {})
                if entry.get("result") != STEAM_RESULT_OK:
                    failed[item_id] = "Steam couldn't unsubscribe: " + steam_result_explanation(entry)
        workshop_text = self.app.workshop_path.get().strip()
        workshop_root = Path(workshop_text) if workshop_text else None
        deadline = time.monotonic() + STEAM_REMOVAL_WAIT_SECONDS  # One wait for the whole batch.
        for row in rows:
            if row.item_id in failed:
                self.finish(row, "failed", failed[row.item_id] + ". Nothing was deleted.")
                continue

            def waiting(row=row) -> None:
                row.message = "Unsubscribed · waiting for Steam to remove its files…"
                self.later(lambda: self.winfo_exists() and self.draw_row(row))

            try:
                removed_by = remove_unsubscribed_mod(self.app.removal_folders(row.item_id), workshop_root,
                                                     row.item_id in subscribed, on_wait=waiting,
                                                     wait=max(0.0, deadline - time.monotonic()))
            except OSError as exc:
                self.finish(row, "failed", f"Couldn't delete its files: {exc}")
                continue
            how = "Unsubscribed and deleted" if row.item_id in subscribed else "Deleted"
            if removed_by == "pending":
                how = "Unsubscribed · Steam is finishing the removal"
                self.later(lambda item_id=row.item_id: self.app.watch_pending_removals([item_id]))
            self.app.progress(removal_summary(f"{row.name} ({row.item_id})", row.item_id in subscribed, removed_by))
            if row.item_id in subscribed:
                self.app.sweep_skip.discard(row.item_id)
                self.later(lambda item_id=row.item_id: self.app.sweep_removed_shells([item_id], time.monotonic()))
            self.finish(row, "done", how, action="remove")

    def job_download(self, row: PackUpdateRow) -> None:
        result = self.app.current_result
        if result is None:
            raise RuntimeError("Your mod lists haven't loaded yet. Try again in a moment.")
        run_steamcmd_downloads(result, self.app.progress, targets=[row.item_id])
        if read_package_id(Path(self.app.local_mods_path.get()) / row.item_id):
            self.app.progress(f"Downloaded {row.name} ({row.item_id}) to the local Mods folder from the pack update review.")
            self.finish(row, "done", "Downloaded to your Mods folder", action="download")
        else:
            self.finish(row, "failed", "SteamCMD finished but the mod isn't loadable. Show activity has the details.")

    def later(self, callback) -> None:
        try:
            self.app.after(0, callback)
        except (RuntimeError, tk.TclError):
            pass  # The launcher closed.

    def finish(self, row: PackUpdateRow, state: str, message: str, *, action: str = "") -> None:
        """From any thread: record a row's outcome and redraw it on the Tk thread."""
        def apply() -> None:
            row.state, row.message = state, message
            if action:
                row.done_action = action
            if state == "failed":
                row.subscribed = self.app.is_steam_subscribed(row.item_id)
            try:
                if self.winfo_exists():
                    self.draw_row(row)
                    self.refresh_header()
            except tk.TclError:
                return
            self.check_finished()
        self.later(apply)

    def spin(self) -> None:
        if self.spin_after is not None:
            return
        def step() -> None:
            self.spin_after = None
            try:
                if not self.winfo_exists():
                    return
            except tk.TclError:
                return
            spinning = [row for row in self.rows if row.state == "working"]
            if not spinning:
                return
            self.spin_angle = (self.spin_angle + 30) % 360
            for row in spinning:
                self.draw_icon(row)
            self.spin_after = self.after(self.SPIN_MS, step)
        self.spin_after = self.after(self.SPIN_MS, step)

    def check_finished(self) -> None:
        """Once nothing is running, refresh the lists so they show what changed."""
        if self.working():
            return
        if any(row.done_action in ("subscribe", "download", "remove") for row in self.rows):
            self.app.refresh_mod_lists()

    # --- apply / close ------------------------------------------------------------
    def apply_update(self, close: bool = True) -> None:
        if not self.applied:
            self.app.apply_pack_updates()
            self.applied = True
        self.refresh_header()
        if close and not self.working():
            self.close()

    def close(self) -> None:
        if self.working():
            # Downloads carry on; the lists update when they arrive.
            self.app.progress("The update review closed while mods were still being worked on. "
                              "They keep going, and the lists update when they finish.")
        self.remember_size()
        try:
            self.destroy()
        except tk.TclError:
            pass


# Imported last: these modules import this one too.
from .models import WorkshopItem
from .homebrew import (active_homebrew_packs, checked_homebrew_collection, compose_pack,
                       load_homebrew_packs, updated_homebrew_packs)
from .mod_state import load_always_enabled_ids, load_settings, save_settings
from .scanning import fetch_required_items, read_package_id
from .steam_ugc import (
    STEAM_REMOVAL_WAIT_SECONDS,
    STEAM_RESULT_OK,
    removal_summary,
    remove_unsubscribed_mod,
    rimworld_game_root_from_mods_path,
    unsubscribe_and_confirm,
)
from .steamcmd import run_steamcmd_downloads
from .widgets import HoverTooltip
