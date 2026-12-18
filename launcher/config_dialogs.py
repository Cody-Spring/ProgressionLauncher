"""Config preset switching, recovery and per-value Ferny update review."""
from __future__ import annotations

import re
import sys
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from tkinter import ttk, messagebox, simpledialog

from .config_merge import display_value
from .config_presets import BACKUP_LIMIT, CONFIG_ERRORS, FERNY_PRESET, Snapshot
from .ferny_configs import ConfigComparison, StockUpdate, compare_configs, installed_configs, stock_locations
from .system import open_folder
from .theme import Rim, UI_FONT, apply_window_title_bar
from .widgets import background_read


def _window(parent, title, width, height):
    win = tk.Toplevel(parent, bg=Rim.BG)
    win.withdraw()
    win.title(title)
    win.transient(parent)
    w = min(width, max(640, parent.winfo_screenwidth() - 60))
    h = min(height, max(460, parent.winfo_screenheight() - 100))
    x = max(0, parent.winfo_rootx() + (parent.winfo_width() - w) // 2)
    y = max(0, parent.winfo_rooty() + (parent.winfo_height() - h) // 2)
    win.geometry(f"{w}x{h}+{x}+{y}")
    win.minsize(min(w, 800), min(h, 500))
    win.bind("<Escape>", lambda e: win.destroy())
    return win


def _show(win):
    previous = win.grab_current()
    win.deiconify()
    apply_window_title_bar(win)
    if not win.winfo_viewable():
        win.wait_visibility()
    win.grab_set()
    win.wait_window()
    if previous and previous.winfo_exists():
        previous.grab_set()


def _write(win, message, action):
    """Keep Tk responsive, but prevent a second action or closing mid-write."""
    overlay = ttk.Frame(win)
    overlay.place(relwidth=1, relheight=1)
    center = ttk.Frame(overlay)
    center.place(relx=.5, rely=.5, anchor="center")
    ttk.Label(center, text=message, style="Title.TLabel").pack()
    bar = ttk.Progressbar(center, mode="indeterminate", length=270)
    bar.pack(pady=14)
    bar.start(15)
    previous = win.grab_current()
    close = win.protocol("WM_DELETE_WINDOW")
    win.protocol("WM_DELETE_WINDOW", "bell")
    escape = win.bind("<Escape>")
    lock = win.bind("<Escape>", lambda e: "break")
    overlay.grab_set()
    overlay.focus_set()
    # These jobs must finish even if the main window closes during a write.
    worker = ThreadPoolExecutor(max_workers=1)
    future = worker.submit(action)
    done = tk.BooleanVar(win)
    def poll():
        if future.done():
            done.set(True)
        else:
            win.after(40, poll)
    try:
        win.after(40, poll)
        win.wait_variable(done)
        return future.result()
    finally:
        # Break the recursive callback's cycle here so its Tk variable is
        # released on the UI thread, even if the next comparison runs GC.
        del poll
        worker.shutdown(wait=True)
        bar.stop()
        overlay.destroy()
        if previous and previous.winfo_exists():
            previous.grab_set()
        win.protocol("WM_DELETE_WINDOW", close)
        win.unbind("<Escape>", lock)
        if escape:
            win.tk.call("bind", win._w, "<Escape>", escape)
        win.focus_set()


def _table(parent, columns):
    frame = ttk.Frame(parent)
    frame.pack(fill="both", expand=True)
    tree = ttk.Treeview(frame, columns=[k for k, _ in columns], show="headings", selectmode="browse", height=4)
    for key, width in columns:
        tree.heading(key, text=key, anchor="w")
        tree.column(key, width=width, minwidth=40)
    bar = ttk.Scrollbar(frame, command=tree.yview)
    tree.configure(yscrollcommand=bar.set)
    bar.pack(side="right", fill="y")
    tree.pack(fill="both", expand=True)
    tree.tag_configure("risk", foreground=Rim.GOLD)
    return tree


def _short(value, limit=60):
    s = display_value(value).replace("\n", " ")
    return s if len(s) <= limit else s[:limit - 1] + "…"


def _title(name, result):
    match = re.match(r"Mod_(\d+)_(.*)\.xml$", name)
    if not match:
        return name
    item, handle = match.groups()
    return result.display_mod_name(item) if item in result.required or item in result.item_paths else handle


class ConfigReviewDialog:
    def __init__(self, parent, plan, result, launching=False):
        self.plan, self.applied = plan, False
        self.comparing = isinstance(plan, ConfigComparison)
        self.win = _window(parent, "Reconcile settings" if self.comparing else "Review Ferny’s configs", 1120, 690)
        body = ttk.Frame(self.win, padding=16)
        body.pack(fill="both", expand=True)
        source = (f"v{plan.stock.identity[1]}" if self.comparing else
                  (f"v{plan.previous} → " if plan.previous else "") + f"v{plan.identity[1]}")
        ttk.Label(body, text=f"Ferny’s configs   {source}     ·     {plan.before.name}", style="Title.TLabel").pack(
            anchor="w", pady=(0, 12 if self.comparing else 0))
        if not self.comparing:
            text = "Merge keeps your conflicting values and applies the rest. Settings Ferny didn’t change stay yours."
            if not plan.reviews:
                text = "Your settings already match the changes. Apply to prevent Auto Mod Config from importing again."
            elif plan.unknown:
                text = "No previous release saved. Unknown differences stay yours unless you choose Ferny’s value."
            ttk.Label(body, text=text, foreground=Rim.MUTED).pack(anchor="w", pady=(5, 12))
        footer = ttk.Frame(body)
        footer.pack(side="bottom", fill="x", pady=(12, 0))
        self.apply_button = ttk.Button(footer, text="Apply and play" if launching else "Apply choices",
                                       style="Accent.TButton", command=self.apply)
        self.apply_button.pack(side="right")
        ttk.Button(footer, text="Cancel", command=self.win.destroy).pack(side="right", padx=8)
        self.summary = ttk.Label(footer)
        self.summary.pack(side="left")
        self.files = sorted(plan.reviews, key=lambda f: (not any(c.risk for c in f.changes),
                                                         _title(f.name, result).casefold()))
        self.titles = [_title(f.name, result) for f in self.files]
        self.current = None
        self.search = tk.StringVar(self.win)
        self.only_risk = tk.BooleanVar(self.win)
        risk = 0 if self.comparing else plan.conflicts + plan.unknown
        toolbar = ttk.Frame(body)
        toolbar.pack(fill="x", pady=(0, 8))
        ttk.Label(toolbar, text="Find mod or setting").pack(side="left")
        ttk.Entry(toolbar, textvariable=self.search, width=23).pack(side="left", padx=8)
        self.search.trace_add("write", lambda *_: self.filter())
        if risk:
            ttk.Checkbutton(toolbar, text=f"Needs attention ({risk})",
                            variable=self.only_risk, command=self.filter).pack(side="left")
        ttk.Button(toolbar, text="Keep all mine", command=lambda: self.choose(False, True),
                   style="Row.TButton").pack(side="right")
        ttk.Button(toolbar, text="Use all Ferny’s changes", command=lambda: self.choose(True, True),
                   style="Row.TButton").pack(side="right", padx=(6, 6))
        if not self.comparing:
            ttk.Button(toolbar, text="Merge all", command=lambda: self.choose(None, True),
                       style="Row.TButton").pack(side="right", padx=6)
        split = ttk.Panedwindow(body, orient="horizontal")
        split.pack(fill="both", expand=True)
        left, right = ttk.Frame(split), ttk.Frame(split, padding=(8, 0, 0, 0))
        split.add(left, weight=1)
        split.add(right, weight=3)
        self.mods = _table(left, [("Mod or file", 185), ("Risk", 45), ("Choice", 66)])
        if self.comparing:
            self.mods.heading("Risk", text="Diffs")
        self.mods.bind("<<TreeviewSelect>>", self.select)
        self.file_label = ttk.Label(right, width=1, foreground=Rim.GOLD)
        self.file_label.pack(fill="x", pady=(0, 8))
        buttons = ttk.Frame(right)
        buttons.pack(fill="x", pady=(0, 8))
        ttk.Label(buttons, text="This file").pack(side="left", padx=(0, 6))
        for text, mode in [("Merge", None), ("Keep mine", False), ("Use Ferny’s changes", True)]:
            if self.comparing and mode is None:
                continue
            ttk.Button(buttons, text=text, command=lambda x=mode: self.choose(x),
                       style="Row.TButton").pack(side="left", padx=3)
        details = ttk.Frame(right)
        details.pack(side="bottom", fill="x", pady=(8, 0))
        ttk.Button(details, text="Switch selected value", command=self.toggle, style="RowAccent.TButton").pack(anchor="e")
        self.detail = tk.Text(details, height=5, width=1, bg=Rim.PANEL, fg=Rim.BODY, relief="flat",
                              font=(UI_FONT, 10), padx=8, pady=6, wrap="word")
        scroll = ttk.Scrollbar(details, command=self.detail.yview)
        self.detail.configure(yscrollcommand=scroll.set, state="disabled")
        scroll.pack(side="right", fill="y", pady=(6, 0))
        self.detail.pack(fill="x", pady=(6, 0))
        self.values = _table(right, [("Setting", 202), ("Previous", 90), ("Mine", 90), ("Ferny", 90),
                                     ("Risk", 82), ("Use", 70)])
        if self.comparing:
            self.values.configure(displaycolumns=("Setting", "Mine", "Ferny", "Use"))
        self.values.bind("<<TreeviewSelect>>", self.show_detail)
        self.values.bind("<Double-Button-1>", self.toggle)
        self.values.bind("<space>", self.toggle)
        self.filter()
        self.refresh_summary()

    def filter(self):
        self.mods.delete(*self.mods.get_children())
        query = self.search.get().casefold().strip()
        self.current = None
        for i, f in enumerate(self.files):
            if not any(self.matches(i, c, query) for c in f.changes):
                continue
            risk = sum(bool(c.risk) for c in f.changes)
            number = len(f.changes) if self.comparing else risk or ""
            self.mods.insert("", "end", iid=str(i), values=(self.titles[i], number, self.choice(f)),
                             tags=("risk",) if risk else ())
        rows = self.mods.get_children()
        if rows:
            self.mods.selection_set(rows[0])
        self.select()

    def matches(self, i, change, query):
        return ((change.risk or not self.only_risk.get()) and
                query in (self.files[i].name + " " + self.titles[i] + " " + change.label).casefold())

    @staticmethod
    def choice(f):
        if all(c.use_new for c in f.changes):
            return "Ferny"
        if not any(c.use_new for c in f.changes):
            return "Mine"
        return "Merge" if all(c.use_new == (not c.risk) for c in f.changes) else "Custom"

    def select(self, event=None):
        self.values.delete(*self.values.get_children())
        self.show_detail()
        selection = self.mods.selection()
        if not selection:
            self.file_label.configure(text="No matching settings")
            return
        self.current = self.files[int(selection[0])]
        self.file_label.configure(text=self.current.name)
        query = self.search.get().casefold().strip()
        for i, c in sorted(enumerate(self.current.changes), key=lambda row: not row[1].risk):
            if self.matches(int(selection[0]), c, query):
                self.values.insert("", "end", iid=str(i), tags=("risk",) if c.risk else (),
                                   values=(c.label, _short(c.old) if self.current.known else "Unknown",
                                           _short(c.mine), _short(c.new), c.risk, "Ferny" if c.use_new else "Mine"))
        if self.values.get_children():
            self.values.selection_set(self.values.get_children()[0])

    def show_detail(self, event=None):
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        if self.values.selection() and self.current:
            c = self.current.changes[int(self.values.selection()[0])]
            old = display_value(c.old) if self.current.known else "Unknown"
            previous = "" if self.comparing else f"Previous    {old}\n"
            self.detail.insert("end", f"{c.label}\n{previous}Mine           {display_value(c.mine)}\n"
                                      f"Ferny         {display_value(c.new)}")
        self.detail.configure(state="disabled")

    def toggle(self, event=None):
        if self.values.selection() and self.current:
            key = self.values.selection()[0]
            c = self.current.changes[int(key)]
            c.use_new = not c.use_new
            self.values.set(key, "Use", "Ferny" if c.use_new else "Mine")
            self.refresh_summary()

    def choose(self, mode, every=False):
        for f in self.files:
            if every or f is self.current:
                for c in f.changes:
                    c.use_new = not c.risk if mode is None else mode
        self.refresh_summary()
        self.select()

    def refresh_summary(self):
        for key in self.mods.get_children():
            self.mods.set(key, "Choice", self.choice(self.files[int(key)]))
        updates = [c for f in self.files for c in f.changes if c.use_new]
        if self.comparing:
            fork = self.plan.before.builtin and len(updates) < self.plan.count
            self.apply_button.configure(state="normal" if updates else "disabled",
                                        text="Save as new…" if fork else "Apply choices")
            note = ("A custom mix needs a personal preset." if fork else
                    "A backup will be saved before applying.")
            self.summary.configure(text=f"{len(updates)} of {self.plan.count} differences will use Ferny’s values\n{note}")
            return
        overwrite = sum(bool(c.risk) for c in updates)
        self.summary.configure(text=f"{len(updates)} changes   ·   {overwrite} personal or unknown values replaced\n"
                                    "A backup will be saved before applying.", foreground=Rim.GOLD if overwrite else Rim.BODY)

    def apply(self):
        try:
            action = self.plan.apply
            if self.comparing and self.plan.before.builtin and self.plan.selected < self.plan.count:
                name = simpledialog.askstring("New preset", "Name your personal mix. Ferny’s preset stays unchanged.",
                                              parent=self.win)
                if name is None:
                    return
                action = lambda: self.plan.apply(name)
            _write(self.win, "Backing up and applying settings…", action)
        except CONFIG_ERRORS as exc:
            messagebox.showerror("Couldn’t apply configs", str(exc), parent=self.win)
            return
        self.applied = True
        self.win.destroy()

    def show(self):
        _show(self.win)
        return self.applied


class BackupDialog:
    def __init__(self, manager):
        self.manager = manager
        self.store = manager.store
        self.win = _window(manager.win, "Config backups", 790, 500)
        body = ttk.Frame(self.win, padding=18)
        body.pack(fill="both", expand=True)
        top = ttk.Frame(body)
        top.pack(fill="x")
        ttk.Label(top, text="Config backups", style="Title.TLabel").pack(side="left")
        ttk.Button(top, text="Back up now", style="CompactAccent.TButton", command=self.create).pack(side="right")
        text = f"The latest {BACKUP_LIMIT} backups are kept across all presets, including manual backups."
        if manager.builtin:
            text += "\nSwitch to a personal preset before restoring a backup."
        else:
            text += f"\nRestore a backup into {manager.active}. Your current settings will be backed up first."
        ttk.Label(body, text=text, wraplength=710, foreground=Rim.MUTED).pack(anchor="w", pady=(4, 12))
        footer = ttk.Frame(body)
        footer.pack(side="bottom", fill="x", pady=(12, 0))
        self.restore = ttk.Button(footer, text="Restore backup…", command=self.restore_selected, state="disabled")
        self.restore.pack(side="left")
        ttk.Button(footer, text="Open folder", command=self.folder).pack(side="left", padx=6)
        ttk.Button(footer, text="Done", command=self.win.destroy).pack(side="right")
        self.note = ttk.Label(footer, foreground=Rim.GOLD)
        self.note.pack(side="left")
        self.history = _table(body, [("Saved", 190), ("Preset", 200), ("Reason", 160)])
        self.history.bind("<<TreeviewSelect>>", lambda e: self.restore.configure(
            state="normal" if self.history.selection() and not manager.builtin else "disabled"))
        self.refresh()

    def folder(self):
        try:
            folder = self.store.home / "backups"
            folder.mkdir(exist_ok=True, parents=True)
            open_folder(folder)
        except OSError as exc:
            messagebox.showerror("Config backups", str(exc), parent=self.win)

    def refresh(self):
        self.history.delete(*self.history.get_children())
        self.paths = self.store.backups()
        self.restore.configure(state="disabled")
        self.note.configure(text="" if self.paths else "No backups yet")
        for i, path in enumerate(self.paths):
            stamp, _, reason = path.stem.partition(" - ")
            date = f"{stamp[:13]}:{stamp[13:15]}:{stamp[15:17]}"
            try:
                label = Snapshot.label(path)
            except CONFIG_ERRORS:
                label = "Unreadable backup"
            self.history.insert("", "end", iid=str(i), values=(date, label, reason))

    def create(self):
        try:
            _write(self.win, "Backing up settings…", self.store.backup)
            self.refresh()
            self.note.configure(text="Backup saved")
        except CONFIG_ERRORS as exc:
            messagebox.showerror("Config backups", str(exc), parent=self.win)

    def restore_selected(self):
        path = self.paths[int(self.history.selection()[0])]
        if messagebox.askyesno("Restore mod configs", f"Restore these settings into {self.manager.active}?\n\n"
                               "Your current settings will be backed up first.", parent=self.win):
            try:
                _write(self.win, "Restoring settings…", lambda: self.store.restore(path))
                self.refresh()
                self.note.configure(text="Backup restored")
            except CONFIG_ERRORS as exc:
                messagebox.showerror("Config backups", str(exc), parent=self.win)


class ConfigManager:
    def __init__(self, parent, store, check, result):
        self.store, self.check, self.result = store, check, result
        self.win = _window(parent, "Manage Configs", 900, 570)
        body = ttk.Frame(self.win, padding=18)
        body.pack(fill="both", expand=True)
        top = ttk.Frame(body)
        top.pack(fill="x", pady=(0, 12))
        self.title = ttk.Label(top, style="Title.TLabel")
        self.title.pack(side="left")
        ttk.Button(top, text="Backups", command=self.backups).pack(side="right")
        ttk.Button(top, text="Save as new…", command=self.save_as).pack(side="right", padx=8)
        bottom = ttk.Frame(body)
        bottom.pack(side="bottom", fill="x", pady=(12, 0))
        actions = ttk.Frame(bottom)
        actions.pack(fill="x")
        self.switch = ttk.Button(actions, text="Switch preset", style="CompactAccent.TButton", command=self.switch_selected)
        self.switch.pack(side="right")
        self.hint = ttk.Label(actions, foreground=Rim.MUTED, wraplength=620)
        self.hint.pack(side="left")
        ttk.Separator(bottom).pack(fill="x", pady=14)
        compare = ttk.Frame(bottom)
        compare.pack(fill="x")
        self.compare = ttk.Button(compare, text="Reconcile…", command=self.reconcile, style="CompactAccent.TButton")
        self.compare.pack(side="right")
        self.difference = ttk.Label(compare, wraplength=625, font=(UI_FONT, 10, "bold"))
        self.difference.pack(side="left")
        status = ttk.Frame(bottom)
        status.pack(fill="x", pady=(6, 0))
        self.review = ttk.Button(status, text="Review update", command=self.open_review, style="PackFound.TButton")
        self.status = ttk.Label(status, wraplength=625)
        self.status.pack(side="left")
        footer = ttk.Frame(bottom)
        footer.pack(fill="x", pady=(12, 0))
        ttk.Button(footer, text="Done", command=self.win.destroy).pack(side="right")
        self.note = ttk.Label(footer, foreground=Rim.GOLD)
        self.note.pack(side="left")
        self.presets = _table(body, [("Preset", 230), ("Status", 80), ("Type", 100),
                                    ("Ferny version", 124), ("Last saved", 180)])
        self.presets.tag_configure("active", foreground="#81cfc0", font=(UI_FONT, 10, "bold"))
        self.bind_presets()
        self.compare_timer = None
        self.win.bind("<Destroy>", self.cancel_comparison)
        self.refresh()

    def bind_presets(self):
        self.presets.bind("<<TreeviewSelect>>", self.selected)
        self.presets.bind("<Return>", lambda e: self.switch_selected())
        self.preset_menu = tk.Menu(self.presets, tearoff=False, bg=Rim.TOOLTIP, fg=Rim.TEXT,
                                   activebackground=Rim.SELECT, activeforeground=Rim.TEXT,
                                   disabledforeground=Rim.DIM, font=(UI_FONT, 10))
        self.presets.bind("<Button-3>", self.show_preset_menu)
        if sys.platform == "darwin":
            self.presets.bind("<Control-Button-1>", self.show_preset_menu)
            self.presets.bind("<Button-2>", self.show_preset_menu)

    def show_preset_menu(self, event):
        name = self.presets.identify_row(event.y)
        if not name or not getattr(self, "ready", True) or getattr(self.win, "_busy", False):
            return "break"
        self.presets.selection_set(name)
        self.presets.focus(name)
        self.selected()
        active = name == self.active
        built_in = name == FERNY_PRESET
        menu = self.preset_menu
        menu.delete(0, "end")
        if not active:
            menu.add_command(label="Switch to this preset", state=self.switch.cget("state"),
                             command=lambda: self.run(lambda: self.store.switch(name, self.result), "Preset switched"))
        if not built_in:
            menu.add_command(label="Rename…", command=lambda: self.name_preset(name))
        if active or not built_in:
            menu.add_command(label="Duplicate…", command=lambda: self.name_preset(name, duplicate=True))
            menu.add_separator()
            menu.add_command(label="Reconcile with Ferny’s Configs…",
                             state="normal" if installed_configs(self.result) else "disabled",
                             command=lambda: self.compare_preset(name))
            menu.add_command(label="Back up this preset", command=lambda: self.run(
                lambda: self.store.backup(name), "Backup saved"))
        if active and self.review.winfo_manager():
            menu.add_command(label=self.review.cget("text"), command=self.open_review)
        if not active and not built_in:
            menu.add_separator()
            menu.add_command(label="Delete preset…", command=lambda: self.delete_preset(name))
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
        return "break"

    def name_preset(self, name, duplicate=False):
        action = "Duplicate" if duplicate else "Rename"
        new_name = simpledialog.askstring(f"{action} preset", f"New name for {name}",
                                          initialvalue=f"{name} copy" if duplicate else name, parent=self.win)
        if new_name is None or (not duplicate and new_name.strip() == name):
            return
        if duplicate:
            self.run(lambda: self.store.duplicate(name, new_name), "Preset duplicated")
        else:
            self.run(lambda: self.store.rename(name, new_name), "Preset renamed")

    def delete_preset(self, name):
        if messagebox.askyesno("Delete preset", f"Delete {name}? A backup will be saved first.",
                               parent=self.win, default="no"):
            self.run(lambda: self.store.delete_preset(name), "Preset deleted")

    def compare_preset(self, name):
        try:
            comparison = _write(self.win, "Comparing settings…",
                                lambda: compare_configs(self.store, self.result, name))
            if not comparison.count:
                messagebox.showinfo("Reconcile settings", f"No shared settings differ for {name}.", parent=self.win)
                return
            applied = ConfigReviewDialog(self.win, comparison, self.result).show()
            self.refresh()
            self.note.configure(text="Choices applied" if applied else "")
        except CONFIG_ERRORS as exc:
            messagebox.showerror("Reconcile settings", str(exc), parent=self.win)

    def cancel_comparison(self, event=None):
        if self.compare_timer and (event is None or event.widget is self.win):
            self.win.after_cancel(self.compare_timer)
            self.compare_timer = None

    def backups(self):
        try:
            dialog = BackupDialog(self)
            _show(dialog.win)
            self.refresh()
        except CONFIG_ERRORS as exc:
            messagebox.showerror("Config backups", str(exc), parent=self.win)

    def selected(self, event=None):
        selection = self.presets.selection()
        if not selection:
            self.switch.configure(state="disabled")
            return
        name = selection[0]
        enabled = name != self.active
        if name == FERNY_PRESET:
            hint = ("Play Now restores Ferny’s latest installed settings and backs up edits.\n"
                    "Use Save as new to keep a personal copy.")
            try:
                stock_locations(self.result)
            except CONFIG_ERRORS as exc:
                enabled = False
                hint = str(exc)
        elif enabled:
            hint = f"Switch to {name}. Your current settings will be backed up first."
        else:
            hint = ""
        self.hint.configure(text=hint)
        self.switch.configure(state="normal" if enabled else "disabled")

    def switch_selected(self):
        if self.switch.instate(["disabled"]) or not self.presets.selection():
            return
        name = self.presets.selection()[0]
        self.run(lambda: self.store.switch(name, self.result), "Preset switched")

    def refresh(self):
        self.cancel_comparison()
        state = self.store.current()
        self.populate(state, self.store.preset_rows(state))
        try:
            plan = self.check()
        except CONFIG_ERRORS as exc:
            self.difference.configure(text="Comparison unavailable", foreground=Rim.MUTED)
            self.status.configure(text=str(exc), foreground=Rim.GOLD)
            return
        self.show_plan(plan)

    def populate(self, state, rows):
        self.active, self.builtin = state.name, state.builtin
        self.title.configure(text=f"Active preset    {self.active}")
        self.presets.delete(*self.presets.get_children())
        for row in rows:
            self.presets.insert("", "end", iid=row[0], values=row, tags=("active",) if row[1] else ())
        self.presets.selection_set(self.active)
        self.presets.see(self.active)
        self.selected()
        self.review.pack_forget()
        self.compare.configure(state="disabled")
        self.comparison = None
        self.comparison_read = None

    def show_plan(self, plan):
        self.status.configure(text=config_status(plan) if plan else "", foreground=Rim.MUTED)
        if plan and plan.required:
            self.review.configure(text="Restore defaults" if self.builtin else "Review update")
            self.review.pack(side="right")
        if not installed_configs(self.result):
            self.difference.configure(text="Install Ferny’s Mod Configs to compare settings.", foreground=Rim.MUTED)
            return
        self.difference.configure(text="Comparing active settings with Ferny’s configs…", foreground=Rim.MUTED)
        future = self.comparison_read = background_read(compare_configs, self.store, self.result)
        self.compare_timer = self.win.after(40, self.compared, future)

    def compared(self, future):
        self.compare_timer = None
        if future is not self.comparison_read:
            return
        if not future.done():
            self.compare_timer = self.win.after(50, self.compared, future)
            return
        try:
            self.comparison = future.result()
            version = "v" + self.comparison.stock.identity[1]
            self.presets.set(FERNY_PRESET, "Ferny version", version)
            count = self.comparison.count
            files = len(self.comparison.reviews)
            if count:
                message = (f"{count:,} {'setting differs' if count == 1 else 'settings differ'} from Ferny {version}"
                           f"   ·   {files} {'file' if files == 1 else 'files'}")
                self.compare.configure(state="normal")
            else:
                message = f"No differences in shared settings with Ferny {version}"
            self.difference.configure(text=message, foreground=Rim.GOLD if count else "#81cfc0")
        except CONFIG_ERRORS as exc:
            self.difference.configure(text=f"Couldn’t compare settings. {exc}", foreground=Rim.GOLD)

    def reconcile(self):
        if self.comparison and self.comparison.count:
            applied = ConfigReviewDialog(self.win, self.comparison, self.result).show()
            self.refresh()
            self.note.configure(text="Choices applied" if applied else "")

    def run(self, action, message):
        try:
            _write(self.win, "Saving mod settings…", action)
            self.refresh()
            self.note.configure(text=message)
        except CONFIG_ERRORS as exc:
            messagebox.showerror("Configs", str(exc), parent=self.win)

    def open_review(self):
        if self.builtin:
            self.run(lambda: self.store.switch(FERNY_PRESET, self.result), "Defaults restored")
            return
        try:
            plan = self.check()
            if plan and plan.required:
                ConfigReviewDialog(self.win, plan, self.result).show()
            self.refresh()
            self.note.configure(text="")
        except CONFIG_ERRORS as exc:
            messagebox.showerror("Configs", str(exc), parent=self.win)

    def save_as(self):
        name = simpledialog.askstring("New preset", "Name your copy of the current settings.\n"
                                      "It will become the active preset.", parent=self.win)
        if name is not None:
            self.run(lambda: self.store.save_as(name), "Preset created")

    def show(self):
        _show(self.win)


class ConfigSidebar(ConfigManager):
    """Compact view of the same presets and actions as the manager window."""
    def __init__(self, app, panel):
        self.win = app
        self.active, self.builtin = "", False
        self.store = self.result = self.comparison = self.comparison_read = self.compare_timer = None
        self.ready = self.has_source = False
        ttk.Label(panel, text="MANAGE CONFIGS", style="PanelMuted.TLabel").pack(anchor="w")
        self.title = ttk.Label(panel, style="PanelTitle.TLabel", width=1)
        self.title.pack(fill="x", pady=(4, 10))
        actions = tk.Frame(panel, bg=Rim.PANEL)
        actions.pack(fill="x", pady=(0, 12))
        self.save = ttk.Button(actions, text="Save as new…", command=self.save_as, style="Row.TButton")
        self.save.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.history_button = ttk.Button(actions, text="Backups", command=self.backups, style="Row.TButton")
        self.history_button.pack(side="left", fill="x", expand=True)
        bottom = tk.Frame(panel, bg=Rim.PANEL)
        bottom.pack(side="bottom", fill="x", pady=(8, 0))
        self.hint = ttk.Label(bottom, style="PanelMuted.TLabel", wraplength=252)
        self.hint.pack(fill="x")
        self.switch = ttk.Button(bottom, text="Switch preset", style="RowAccent.TButton", command=self.switch_selected)
        self.switch.pack(fill="x", pady=(6, 10))
        ttk.Separator(bottom).pack(fill="x")
        self.difference = ttk.Label(bottom, text="Checking settings…", style="Panel.TLabel", wraplength=252)
        self.difference.pack(fill="x", pady=(10, 4))
        self.status = ttk.Label(bottom, style="PanelMuted.TLabel", wraplength=252)
        self.status.pack(fill="x")
        buttons = tk.Frame(bottom, bg=Rim.PANEL)
        buttons.pack(fill="x", pady=(6, 0))
        self.compare = ttk.Button(buttons, text="Reconcile…", style="Row.TButton", command=self.reconcile)
        self.compare.pack(side="left", expand=True, fill="x")
        self.review = ttk.Button(buttons, style="RowAccent.TButton", command=self.open_review)
        self.note = ttk.Label(bottom, foreground=Rim.GOLD, style="Panel.TLabel")
        self.note.pack(fill="x")
        self.presets = _table(panel, [("Preset", 140), ("Status", 54), ("Type", 50),
                                      ("Ferny version", 50), ("Last saved", 80)])
        self.presets.configure(displaycolumns=("Preset", "Status", "Ferny version"))
        self.presets.heading("Ferny version", text="Ver.")
        self.presets.tag_configure("active", foreground="#81cfc0")
        self.bind_presets()
        self.set_busy(True)

    def selected(self, event=None):
        selected = self.presets.selection()
        name = selected[0] if selected else ""
        enabled = self.ready and not self.win._busy and name and name != self.active
        if name == FERNY_PRESET:
            enabled = enabled and self.has_source
            hint = "Play Now restores Ferny’s defaults." if self.has_source else "Preset not installed."
        elif name and name != self.active:
            hint = "Switching backs up your current settings."
        else:
            hint = "Select a preset to switch."
        self.hint.configure(text=hint if self.ready else "")
        self.switch.configure(state="normal" if enabled else "disabled")

    def set_busy(self, busy):
        for button in (self.save, self.history_button, self.review):
            button.configure(state="disabled" if busy or not self.ready else "normal")
        can_compare = not busy and self.ready and self.comparison and self.comparison.count
        self.compare.configure(state="normal" if can_compare else "disabled")
        self.selected()
        if busy:
            self.switch.configure(state="disabled")

    def refresh(self):
        self.win.refresh_config_panel()

    def unavailable(self, message):
        self.cancel_comparison()
        self.comparison = self.comparison_read = None
        self.ready = self.has_source = False
        self.presets.delete(*self.presets.get_children())
        self.title.configure(text="No presets loaded")
        self.review.pack_forget()
        self.status.configure(text="")
        self.difference.configure(text=message, foreground=Rim.MUTED)
        self.set_busy(True)

    def update_panel(self, store, result, check, state, rows, plan):
        self.cancel_comparison()
        self.store, self.result, self.check = store, result, check
        self.ready = True
        self.has_source = bool(installed_configs(result))
        self.populate(state, rows)
        self.title.configure(text=self.active)
        self.show_plan(plan)
        if not self.has_source:
            self.compare.pack_forget()
        elif not self.compare.winfo_manager():
            self.compare.pack(side="left", expand=True, fill="x")
        if not plan or not plan.required:
            self.status.configure(text="")
        elif isinstance(plan, StockUpdate):
            self.status.configure(text="Play Now restores installed defaults.")
        else:
            noun = "conflict" if plan.conflicts == 1 else "conflicts"
            self.status.configure(text=f"Update available   ·   {plan.conflicts} {noun}")
        if plan and plan.required:
            self.review.pack_configure(padx=(6, 0))
        self.set_busy(self.win._busy)

    def compared(self, future):
        super().compared(future)
        self.set_busy(self.win._busy)


def config_status(plan):
    if isinstance(plan, StockUpdate):
        label = f"Ferny’s configs v{plan.identity[1]}"
        if not plan.required:
            return label + "   ·   Matches installed release"
        if (plan.before.pending_id or plan.before.played_id) != plan.identity:
            return label + " available   ·   Updates automatically on Play Now"
        return label + "   ·   Play Now will back up edits and reset to the installed release"
    if plan is None:
        return "Activate Ferny’s Mod Configs and Auto Mod Config to check for updates."
    label = f"Ferny’s configs v{plan.identity[1]}"
    if not plan.required:
        return label + ("   ·   Ready for next launch" if plan.before.pending_id else "   ·   Up to date")
    if plan.conflicts:
        noun = "setting" if plan.conflicts == 1 else "settings"
        return f"{label} available   ·   {plan.conflicts} conflicting {noun}   ·   Merge keeps yours"
    if plan.unknown:
        noun = "difference" if plan.unknown == 1 else "differences"
        return f"{label} available   ·   {plan.unknown} {noun} without a previous version"
    if not plan.reviews:
        return f"{label}   ·   Confirm version to skip repeat import"
    noun = "file" if len(plan.reviews) == 1 else "files"
    return f"{label} available   ·   {len(plan.reviews)} {noun} to review   ·   No conflicts"
