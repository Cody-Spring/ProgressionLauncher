"""Toplevel dialogs: unavailable mods, remove confirm, missing mods, Progression/Homebrew update review."""
from __future__ import annotations

import queue
import sys
import time
import tkinter as tk
from dataclasses import dataclass, field
from pathlib import Path
from tkinter import BooleanVar, messagebox, ttk

from .theme import Rim, ui_glyph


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
        ttk.Label(self, text="Known replacements have already been applied. You can skip the entries below to continue.\nExisting saves may depend on them. This choice is saved and can be undone with the undo arrow.", wraplength=700).grid(row=1, column=0, sticky="w", padx=20, pady=(0, 12))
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
        self.widgets: dict[str, object] = {}

    @property
    def item_id(self) -> str:
        return self.item.item_id

    @property
    def name(self) -> str:
        return self.item.title or f"Workshop item {self.item.item_id}"


class PackUpdateDialog(tk.Toplevel):
    """Review a Progression update one mod at a time.

    Each added mod can be subscribed on Steam or downloaded as a local copy, and each removed mod
    unsubscribed and deleted, right here, with a spinner while it works and a tick when it is done.
    Nothing changes in the mod lists until Apply update, so a save in progress keeps its load order.
    """

    SPIN_MS = 70
    POLL_MS = 1500
    STEAM_WAIT_SECONDS = 20 * 60
    # Each section lists this many rows (the ones with something to do first). Apply all changes
    # still covers the rest, so a pack switch with hundreds of mods stays quick to open.
    MAX_ROWS = 40
    # Removing this many installed mods at once asks first.
    CONFIRM_REMOVALS = 10

    def __init__(self, app, added: list["WorkshopItem"], removed: list["WorkshopItem"], *, applied: bool = False,
                 sources: dict[str, str] | None = None, groups: dict[str, str] | None = None,
                 heading: str | None = None) -> None:
        super().__init__(app)
        self.app = app
        self.applied = applied
        self.custom_heading = heading
        # Section titles: Progression first, then each homebrew pack in the order given.
        self.groups = {"progression": "PROGRESSION", **(groups or {})}
        self.auto_apply = False
        self.spin_angle = 0
        self.spin_after: str | None = None
        self.jobs: "queue.Queue[tuple[str, PackUpdateRow]]" = queue.Queue()
        self.queue_running = False
        result = app.current_result
        self.installed = set(result.installed_ids) if result is not None else set()
        self.pinned = load_always_enabled_ids()
        self.rows = [PackUpdateRow(item, "removed") for item in removed] + [PackUpdateRow(item, "added") for item in added]
        for row in self.rows:
            row.source = (sources or {}).get(row.item_id, "progression")
            if row.source not in self.groups:
                self.groups[row.source] = "HOMEBREW"
            self.classify(row)
        self.hidden_labels: list[tuple[ttk.Label, list[PackUpdateRow]]] = []

        only_homebrew = bool(self.rows) and all(row.source != "progression" for row in self.rows)
        self.title("Homebrew packs" if only_homebrew else "Progression updated" if applied else "Progression update")
        self.configure(bg=Rim.BG)
        self.transient(app)
        self.minsize(560, 360)
        body = ttk.Frame(self, padding=(20, 18, 20, 16))
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(2, weight=1)

        top = ttk.Frame(body)
        top.grid(row=0, column=0, sticky="ew")
        top.columnconfigure(0, weight=1)
        self.heading = ttk.Label(top, style="Title.TLabel")
        self.heading.grid(row=0, column=0, sticky="w")
        self.summary = ttk.Label(top, style="Muted.TLabel")
        self.summary.grid(row=1, column=0, sticky="w", pady=(2, 0))
        self.apply_all_button = ttk.Button(top, text="Apply all changes", style="Accent.TButton", command=self.apply_all)
        self.apply_all_button.grid(row=0, column=1, rowspan=2, sticky="e", padx=(12, 0))
        HoverTooltip(self.apply_all_button, self.apply_all_tooltip)

        # The rows scroll inside a panel; the buttons stay put above and below.
        panel = ttk.Frame(body, style="Panel.TFrame", padding=1)
        panel.grid(row=2, column=0, sticky="nsew", pady=(12, 0))
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(panel, bg=Rim.PANEL, highlightthickness=0, bd=0, width=660)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(panel, orient="vertical", command=self.canvas.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.canvas.configure(yscrollcommand=scroll.set)
        self.list_frame = tk.Frame(self.canvas, bg=Rim.PANEL)
        self.list_window = self.canvas.create_window(0, 0, anchor="nw", window=self.list_frame)
        self.list_frame.bind("<Configure>", lambda _event: self.fit_list())
        self.canvas.bind("<Configure>", self.canvas_resized)
        for widget in (self.canvas, self.list_frame):
            widget.bind("<MouseWheel>", self.wheel)
            widget.bind("<Button-4>", lambda _event: self.canvas.yview_scroll(-3, "units"))
            widget.bind("<Button-5>", lambda _event: self.canvas.yview_scroll(3, "units"))
        self.list_frame.columnconfigure(1, weight=1)
        self.build_rows()

        self.note = ttk.Label(body, style="Muted.TLabel", wraplength=660, justify="left")
        self.note.grid(row=3, column=0, sticky="ew", pady=(12, 0))
        footer = ttk.Frame(body)
        footer.grid(row=4, column=0, sticky="ew", pady=(12, 0))
        self.auto_check = ttk.Checkbutton(footer, text="Check for updates when the launcher opens",
                                          variable=app.check_pack_on_launch, command=app.save_configured_paths)
        if not heading:  # A homebrew change made in Settings isn't an update check.
            self.auto_check.pack(side="left")
        self.apply_button = ttk.Button(footer, text="Apply update", style="Accent.TButton", command=self.apply_update)
        self.apply_button.pack(side="right")
        HoverTooltip(self.apply_button, lambda: "Switch your mod lists to the new Progression. Added mods you haven't "
                                                "got yet wait under Missing Mods; removed mods stop loading unless you pinned them.")
        self.later_button = ttk.Button(footer, text="Not now", command=self.close)
        self.later_button.pack(side="right", padx=(0, 8))
        HoverTooltip(self.later_button, lambda: "Keep your current mod lists and load order. Anything you got here waits as an "
                                                "inactive mod. The gold button stays so you can review the update later.")
        self.bind("<Escape>", lambda _event: self.close())
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.refresh_header()
        self.update_idletasks()
        height = min(self.list_frame.winfo_reqheight() + 2, 420)
        self.canvas.configure(height=max(150, height))
        self.update_idletasks()
        try:
            x = app.winfo_rootx() + max(0, (app.winfo_width() - self.winfo_reqwidth()) // 2)
            y = app.winfo_rooty() + max(0, (app.winfo_height() - self.winfo_reqheight()) // 3)
            self.geometry(f"+{x}+{y}")
        except tk.TclError:
            pass
        self.focus_set()

    # --- rows ---------------------------------------------------------------------
    def classify(self, row: PackUpdateRow) -> None:
        """Work out what a row can do. Mods with nothing to do start ticked off."""
        if row.kind == "added":
            if row.item_id in self.installed or self.app.is_steam_subscribed(row.item_id):
                row.state, row.message = "none", "Already installed"
        else:
            if not self.app.removal_folders(row.item_id):
                row.state, row.message = "none", "Not installed · nothing to remove"

    def build_rows(self) -> None:
        """Rows grouped by what caused them: Progression, then each homebrew pack. With only Progression
        changes the list looks as it always did."""
        self.building = True
        self.wrap_timer = None
        self.row_wrap_width = None
        frame = self.list_frame
        line = 0
        sections = [source for source in self.groups if any(row.source == source for row in self.rows)]
        grouped = sections != ["progression"]
        for source in sections:
            if grouped:
                group = ttk.Label(frame, text=self.groups[source], style="RowGroup.TLabel")
                group.grid(row=line, column=0, columnspan=3, sticky="w", padx=14, pady=(16 if line else 12, 0))
                group.bind("<MouseWheel>", self.wheel, add="+")
                line += 1
            labels = (("removed", "REMOVED FROM PROGRESSION"), ("added", "ADDED TO PROGRESSION")) if source == "progression" \
                else (("removed", "LEAVING YOUR LIST"), ("added", "JOINING YOUR LIST"))
            for kind, label in labels:
                rows = [row for row in self.rows if row.kind == kind and row.source == source]
                if not rows:
                    continue
                head = ttk.Label(frame, text=f"{label} · {len(rows)}", style="RowHead.TLabel")
                head.grid(row=line, column=0, columnspan=3, sticky="w", padx=14, pady=(12 if line else 10, 4))
                line += 1
                rows.sort(key=lambda row: row.state == "none")
                shown, hidden = rows[:self.MAX_ROWS], rows[self.MAX_ROWS:]
                line = self.build_row_widgets(frame, shown, line)
                if hidden:
                    more = ttk.Label(frame, style="RowNote.TLabel")
                    more.grid(row=line, column=1, columnspan=2, sticky="w", pady=(4, 8))
                    more.bind("<MouseWheel>", self.wheel, add="+")
                    self.hidden_labels.append((more, hidden))
                    line += 1
        if not self.rows:
            ttk.Label(frame, text="Nothing changed.", style="RowNote.TLabel").grid(row=0, column=0, padx=14, pady=14)
        self.building = False
        self.schedule_wrap_rows()

    def build_row_widgets(self, frame, rows: list[PackUpdateRow], line: int) -> int:
        for row in rows:
            icon = tk.Canvas(frame, width=22, height=22, bg=Rim.PANEL, highlightthickness=0, bd=0)
            icon.grid(row=line, column=0, sticky="n", padx=(14, 8), pady=(7, 0))
            text = tk.Frame(frame, bg=Rim.PANEL)
            text.grid(row=line, column=1, sticky="ew", pady=5)
            name = ttk.Label(text, text=row.name, style="Row.TLabel")
            name.pack(anchor="w")
            note = ttk.Label(text, style="RowNote.TLabel")
            note.pack(anchor="w")
            actions = tk.Frame(frame, bg=Rim.PANEL)
            actions.grid(row=line, column=2, sticky="e", padx=(8, 14))
            row.widgets = {"icon": icon, "note": note, "actions": actions, "name": name}
            for widget in (icon, text, name, note, actions):
                widget.bind("<MouseWheel>", self.wheel, add="+")
            self.draw_row(row)
            line += 1
        return line

    def row_note(self, row: PackUpdateRow) -> str:
        parts = [row.item.collection] if row.item.collection else []
        if row.kind == "removed" and row.item_id in self.pinned and row.state == "todo":
            parts.append("Pinned to always include, so it keeps loading after the update")
        if row.message:
            parts.append(row.message)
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
                subscribed = self.app.is_steam_subscribed(row.item_id)
                label = "Unsubscribe and Delete" if subscribed else "Delete"
                remove = ttk.Button(actions, text=label, style="Row.TButton", command=lambda r=row: self.start(r, "remove"))
                remove.pack(side="left")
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

    # --- header, footer -----------------------------------------------------------
    def actionable(self, row: PackUpdateRow) -> bool:
        """Rows that Apply all changes would act on. A removed mod you pinned is kept."""
        if row.state not in ("todo", "failed"):
            return False
        return row.kind == "added" or row.item_id not in self.pinned

    def apply_all_tooltip(self) -> str:
        added = sum(1 for row in self.rows if row.kind == "added" and self.actionable(row))
        removed = sum(1 for row in self.rows if row.kind == "removed" and self.actionable(row))
        steps = []
        if added:
            steps.append(f"subscribe to {added} added mod{'s' if added != 1 else ''}")
        if removed:
            steps.append(f"unsubscribe from and delete {removed} removed mod{'s' if removed != 1 else ''}")
        lead = (" and ".join(steps).capitalize() + ", then apply" if steps else "Apply") + " the update."
        return lead + " Pinned mods are kept."

    def working(self) -> bool:
        return any(row.state == "working" for row in self.rows)

    def refresh_header(self) -> None:
        added = sum(1 for row in self.rows if row.kind == "added")
        removed = len(self.rows) - added
        homebrew = any(row.source != "progression" for row in self.rows)
        if self.custom_heading:
            self.heading.configure(text=self.custom_heading)
        elif self.applied:
            self.heading.configure(text="Progression is up to date")
        elif homebrew and all(row.source != "progression" for row in self.rows):
            self.heading.configure(text="Your homebrew packs changed on Steam")
        elif homebrew:
            self.heading.configure(text="Progression and your homebrew packs changed on Steam")
        else:
            self.heading.configure(text="Progression has changed on Steam")
        for label, hidden in self.hidden_labels:
            done = sum(1 for row in hidden if row.state == "done")
            text = f"…and {len(hidden):,} more. Apply all changes includes them."
            if done:
                text += f" {done:,} done."
            label.configure(text=text)
        parts = [f"{removed} mod{'s' if removed != 1 else ''} removed", f"{added} mod{'s' if added != 1 else ''} added"]
        done = sum(1 for row in self.rows if row.state == "done")
        busy = sum(1 for row in self.rows if row.state == "working")
        if busy:
            parts.append(f"working on {busy}")
        elif done:
            parts.append(f"{done} done")
        self.summary.configure(text=" · ".join(parts))
        pending = any(self.actionable(row) for row in self.rows)
        self.apply_all_button.configure(state="normal" if (pending or not self.applied) and not self.auto_apply else "disabled")
        if self.applied:
            self.apply_all_button.configure(text="Do all changes")
            self.note.configure(text=("Your mod lists already include this change." if self.custom_heading else
                                      "Your mod lists now follow the new Progression.") +
                                " You can still get added mods or remove removed ones here; the lists update as each one finishes.")
            self.apply_button.configure(text="Done", command=self.close)
            self.later_button.pack_forget()
        else:
            self.note.configure(text="Nothing in your mod lists changes until you apply the update, so a save in progress "
                                     "keeps its load order. Mods you get here wait as inactive mods until then."
                                     + (" Apply update applies every section." if homebrew else ""))

    # --- jobs ---------------------------------------------------------------------
    def start(self, row: PackUpdateRow, action: str) -> None:
        if row.state == "working":
            return
        row.state, row.message, row.action = "working", {"subscribe": "Subscribing on Steam…",
                                                           "download": "Downloading with SteamCMD…",
                                                           "remove": "Removing…"}[action], action
        self.draw_row(row)
        self.refresh_header()
        self.spin()
        self.jobs.put((action, row))
        if not self.queue_running:
            self.queue_running = True
            self.app.run_worker(self.run_jobs)

    def apply_all(self) -> None:
        rows = [row for row in self.rows if self.actionable(row)]
        removals = sum(1 for row in rows if row.kind == "removed")
        if removals >= self.CONFIRM_REMOVALS and not messagebox.askyesno(
                "Remove mods", f"This unsubscribes from and deletes {removals} mods on this PC. Continue?", parent=self):
            return
        if not self.applied:
            self.auto_apply = True
        for row in rows:
            self.start(row, "subscribe" if row.kind == "added" else "remove")
        self.refresh_header()
        self.check_finished()

    def run_jobs(self) -> None:
        """Worker thread: run queued jobs in order. Neighbouring Steam jobs share one Steam request."""
        try:
            while True:
                try:
                    action, row = self.jobs.get_nowait()
                except queue.Empty:
                    return
                batch = [row]
                if action in ("subscribe", "remove"):
                    while True:
                        try:
                            next_action, next_row = self.jobs.get_nowait()
                        except queue.Empty:
                            break
                        if next_action == action:
                            batch.append(next_row)
                        else:
                            self.jobs.put((next_action, next_row))
                            break
                try:
                    if action == "subscribe":
                        self.job_subscribe(batch)
                    elif action == "remove":
                        self.job_remove(batch)
                    else:
                        self.job_download(row)
                except Exception as exc:  # Report any failure on its rows instead of losing the thread.
                    for item in batch:
                        self.finish(item, "failed", str(exc) or type(exc).__name__)
        finally:
            self.queue_running = False
            if not self.jobs.empty():
                self.queue_running = True
                self.app.run_worker(self.run_jobs)

    def game_root(self) -> Path:
        return rimworld_game_root_from_mods_path(Path(self.app.local_mods_path.get()))

    def job_subscribe(self, rows: list[PackUpdateRow]) -> None:
        ids = [row.item_id for row in rows]
        report = steam_ugc_request(self.game_root(), "subscribe", ids)
        results = report.get("results", {})
        for row in rows:
            entry = results.get(row.item_id, {})
            if entry.get("result") == STEAM_RESULT_OK:
                self.app.progress(f"Subscribed to {row.name} ({row.item_id}) on Steam from the Progression update.")
                self.later(lambda r=row: self.wait_for_steam(r, time.monotonic()))
            else:
                self.finish(row, "failed", "Steam couldn't subscribe: " + (entry.get("error") or f"Steam result {entry.get('result', 0)}"))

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
                    failed[item_id] = "Steam couldn't unsubscribe: " + (entry.get("error") or f"Steam result {entry.get('result', 0)}")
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
            self.app.progress(f"Downloaded {row.name} ({row.item_id}) to the local Mods folder from the Progression update.")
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
        """Once nothing is running: refresh the lists, and finish Apply all changes."""
        if self.working():
            return
        if any(row.done_action for row in self.rows) and not self.auto_apply:
            self.app.refresh_mod_lists()
        if self.auto_apply:
            self.auto_apply = False
            self.apply_update(close=False)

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
            self.app.progress("The Progression update window closed while mods were still downloading. "
                              "They keep going, and the lists update when they arrive.")
        try:
            self.destroy()
        except tk.TclError:
            pass


# Imported last: these modules import this one too.
from .models import WorkshopItem
from .mod_state import load_always_enabled_ids
from .scanning import read_package_id
from .steam_ugc import (
    STEAM_REMOVAL_WAIT_SECONDS,
    STEAM_RESULT_OK,
    removal_summary,
    remove_unsubscribed_mod,
    rimworld_game_root_from_mods_path,
    steam_ugc_request,
    unsubscribe_and_confirm,
)
from .steamcmd import run_steamcmd_downloads
from .widgets import HoverTooltip
