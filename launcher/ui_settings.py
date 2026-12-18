"""Settings window (General, File Locations, Homebrew Packs, Advanced) and path/option handlers."""
from __future__ import annotations

import datetime as _dt
import sys
import tkinter as tk
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import zipfile
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from .errors import user_error_message

from .config import (
    APP_VERSION,
    COLLECTIONS,
    DEFAULT_STEAMCMD_WORKERS,
    DLC_PACKAGES,
    MAX_STEAMCMD_WORKERS,
    WORKSHOP_URL,
)
from .steam_paths import (
    default_mods_config_path,
    default_rimworld_mods_path,
    default_workshop_path,
    find_steamcmd,
    install_steamcmd,
    mods_for_executable,
    resolved_executable_path,
    rimworld_executable,
    rimworld_executable_names,
    rimworld_mods_path_beside,
    steam_rimworld_executable,
)
from .system import rosetta_missing_message, steamcmd_needs_rosetta
from .workshop_api import load_collection_cache
from .homebrew import (
    HOMEBREW_MODES,
    HOMEBREW_MODE_HELP,
    HomebrewPack,
    effective_pack_changes,
    fetch_homebrew_collection,
    homebrew_group_titles,
    load_homebrew_packs,
    parse_collection_id,
    save_homebrew_packs,
)
from .theme import Rim
from .mod_state import load_always_enabled_ids, load_settings, save_settings
from .scanning import normalize_excluded_dlcs
from .widgets import HoverTooltip, window_frame_position
from .dialogs import MISSING_MOD_ACTIONS
from .mod_list_view import ModListView


class SettingsMixin:
    def show_settings(self, tab=None) -> tk.Toplevel:
        dialog = self.settings_window
        if not self.settings_built:
            self.build_settings()
        if tab is not None:
            self.settings_tabs.select(tab)
        if dialog.state() == "withdrawn":
            dialog.missing_choice.set(MISSING_MOD_ACTIONS.get(self.missing_mods_action.get(), "Ask me"))
            self.refresh_homebrew_tab()
            self.place_settings(center=True)
            dialog.deiconify()
        dialog.lift()
        dialog.focus_set()
        return dialog

    def hide_settings(self) -> None:
        self.save_configured_paths()
        self.settings_window.withdraw()

    def settings_tab_changed(self) -> None:
        if self.settings_window.state() != "withdrawn":
            self.place_settings()

    def place_settings(self, *, center: bool = False) -> None:
        """Center Settings over the launcher, and keep it on screen when a taller tab opens."""
        dialog = self.settings_window
        dialog.update_idletasks()
        try:
            width, height = dialog.winfo_reqwidth(), dialog.winfo_reqheight()
            if center or dialog.state() == "withdrawn":
                x = self.winfo_rootx() + max(0, (self.winfo_width() - width) // 2)
                y = self.winfo_rooty() + max(0, (self.winfo_height() - height) // 3)
                current = None
            else:
                # Where the window's frame is now. winfo_rootx/rooty give the inside corner, below the
                # title bar and inside the border, so moving to them shifted Settings on every tab change.
                current = window_frame_position(dialog)
                x, y = current
            x = max(0, min(x, dialog.winfo_screenwidth() - width))
            y = max(0, min(y, dialog.winfo_screenheight() - height - 60))
            if (x, y) != current:
                dialog.geometry(f"+{x}+{y}")
        except tk.TclError:
            pass

    def build_settings(self) -> None:
        dialog, body = self.settings_window, self.general_tab
        self.settings_built = True
        body.columnconfigure(3, weight=1)

        ttk.Label(body, text="UPDATES", style="Section.TLabel").grid(row=1, column=0, columnspan=3, sticky="w")
        ttk.Checkbutton(
            body, text="Check for Progression and homebrew pack updates when the launcher opens",
            variable=self.check_pack_on_launch, command=self.save_configured_paths,
        ).grid(row=2, column=0, columnspan=4, sticky="w", pady=(6, 2))
        ttk.Label(
            body, text="Look for Progression updates still checks whenever you click it.",
            style="Muted.TLabel", wraplength=420, justify="left",
        ).grid(row=3, column=0, columnspan=4, sticky="w", padx=(24, 0), pady=(0, 16))

        ttk.Label(body, text="PLAY NOW", style="Section.TLabel").grid(row=4, column=0, columnspan=3, sticky="w")
        ttk.Label(body, text="When mods are missing").grid(row=5, column=0, sticky="w", pady=(8, 16), padx=(0, 14))
        labels = list(MISSING_MOD_ACTIONS.values())
        missing_choice = tk.StringVar(value=MISSING_MOD_ACTIONS.get(self.missing_mods_action.get(), "Ask me"))
        missing_combo = ttk.Combobox(body, textvariable=missing_choice, values=labels, state="readonly", width=20)
        missing_combo.grid(row=5, column=1, columnspan=2, sticky="w", pady=(8, 16))

        def missing_choice_changed(_event=None) -> None:
            chosen = next((key for key, label in MISSING_MOD_ACTIONS.items() if label == missing_choice.get()), "ask")
            self.missing_mods_action.set(chosen)
            self.save_configured_paths()

        missing_combo.bind("<<ComboboxSelected>>", missing_choice_changed)
        dialog.missing_combo = missing_combo
        dialog.missing_choice = missing_choice

        ttk.Label(body, text="LAYOUT", style="Section.TLabel").grid(row=6, column=0, columnspan=3, sticky="w")
        ttk.Label(body, text="Mod details panel").grid(row=7, column=0, sticky="w", pady=(8, 16), padx=(0, 14))
        for column, (value, label) in enumerate((("left", "Left"), ("right", "Right")), start=1):
            ttk.Radiobutton(body, text=label, value=value, variable=self.details_side,
                            command=self.details_side_changed).grid(row=7, column=column, sticky="w", pady=(8, 16), padx=(0, 12))

        ttk.Label(body, text="Manage Configs").grid(row=8, column=0, sticky="w", pady=(0, 14))
        for column, (value, label) in enumerate((("panel", "Side panel"), ("popup", "Button and popup")), start=1):
            ttk.Radiobutton(body, text=label, value=value, variable=self.config_layout,
                            command=self.config_layout_changed).grid(row=8, column=column, sticky="w", pady=(0, 14), padx=(0, 12))

        ttk.Label(body, text="ACTIVITY", style="Section.TLabel").grid(row=9, column=0, columnspan=3, sticky="w")
        activity = ttk.Frame(body)
        activity.grid(row=10, column=0, columnspan=4, sticky="w", pady=(8, 0))
        self.log_button = ttk.Button(activity, text="Hide activity" if self.log_visible else "Show activity", command=self.toggle_activity)
        self.log_button.pack(side="left", padx=(0, 6))
        ttk.Button(activity, text="Open logs", command=self.open_activity_logs).pack(side="left")

        ttk.Label(body, text="STEAM", style="Section.TLabel").grid(row=11, column=0, columnspan=3, sticky="w", pady=(16, 0))
        ttk.Checkbutton(
            body, text="Ask before Unsubscribe and Delete",
            variable=self.confirm_removal, command=self.save_configured_paths,
        ).grid(row=12, column=0, columnspan=4, sticky="w", pady=(6, 0))

        self.build_homebrew_tab()

        bottom = ttk.Frame(self.settings_body)
        bottom.grid(row=1, column=0, sticky="ew", pady=(18, 0))
        # The version lives here only, not in the header or the window title.
        dialog.version_label = ttk.Label(bottom, text=f"Progression Launcher v{APP_VERSION}", style="Muted.TLabel")
        dialog.version_label.pack(side="left")
        ttk.Button(bottom, text="Done", command=self.hide_settings, style="Accent.TButton").pack(side="right")
        dialog.bind("<Return>", lambda _event: self.hide_settings()
                    if not isinstance(dialog.focus_get(), (ttk.Entry, tk.Entry, ttk.Combobox)) else None)

    # --- Homebrew packs ---------------------------------------------------------------
    def build_homebrew_tab(self) -> None:
        """Settings > Homebrew Packs: link Steam collections that replace, add to, or take mods out of Progression."""
        tab = self.homebrew_tab
        tab.columnconfigure(0, weight=1)
        ttk.Label(tab, text="Link a Steam Workshop collection to make Progression your own. Changes apply to your mod lists "
                            "straight away, and Look for Progression updates checks these collections too.",
                  style="Muted.TLabel", wraplength=600, justify="left").grid(row=0, column=0, sticky="w")

        ttk.Label(tab, text="LINK A COLLECTION", style="Section.TLabel").grid(row=1, column=0, sticky="w", pady=(16, 6))
        self.homebrew_link = tk.StringVar()
        entry_row = ttk.Frame(tab)
        entry_row.grid(row=2, column=0, sticky="ew")
        entry_row.columnconfigure(0, weight=1)
        self.homebrew_entry = ttk.Entry(entry_row, textvariable=self.homebrew_link)
        self.homebrew_entry.grid(row=0, column=0, sticky="ew")
        self.homebrew_entry.bind("<Return>", lambda _event: (self.link_homebrew_pack(), "break")[1])
        self.homebrew_placeholder = ttk.Label(entry_row, text="Paste a Steam collection link or ID", foreground=Rim.DIM,
                                              background=Rim.FIELD, cursor="xterm")
        self.homebrew_placeholder.bind("<Button-1>", lambda _event: self.homebrew_entry.focus_set())
        self.homebrew_link.trace_add("write", lambda *_args: self.update_homebrew_placeholder())
        self.homebrew_entry.bind("<FocusIn>", lambda _event: self.update_homebrew_placeholder(), add="+")
        self.homebrew_entry.bind("<FocusOut>", lambda _event: self.update_homebrew_placeholder(), add="+")
        self.homebrew_link_button = ttk.Button(entry_row, text="Link collection", style="Accent.TButton", command=self.link_homebrew_pack)
        self.homebrew_link_button.grid(row=0, column=1, padx=(8, 0))
        self.homebrew_mode = tk.StringVar(value="add")
        modes = ttk.Frame(tab)
        modes.grid(row=3, column=0, sticky="w", pady=(8, 0))
        for line, mode in enumerate(("replace", "add", "remove")):
            ttk.Radiobutton(modes, text=HOMEBREW_MODES[mode], value=mode, variable=self.homebrew_mode).grid(row=line, column=0, sticky="w", pady=1)
            ttk.Label(modes, text=HOMEBREW_MODE_HELP[mode], style="Muted.TLabel").grid(row=line, column=1, sticky="w", padx=(12, 0))
        self.homebrew_status = ttk.Label(tab, style="Muted.TLabel", wraplength=600, justify="left")
        self.homebrew_status.grid(row=4, column=0, sticky="w", pady=(8, 0))

        ttk.Label(tab, text="YOUR HOMEBREW PACKS", style="Section.TLabel").grid(row=5, column=0, sticky="w", pady=(18, 6))
        self.homebrew_list = ttk.Frame(tab, style="Panel.TFrame", padding=(12, 8, 12, 8))
        self.homebrew_list.grid(row=6, column=0, sticky="ew")
        self.homebrew_list.columnconfigure(2, weight=1)
        self.homebrew_note = ttk.Label(tab, style="Muted.TLabel", wraplength=600, justify="left")
        self.homebrew_note.grid(row=7, column=0, sticky="w", pady=(8, 0))
        self.homebrew_fetching = False
        self.update_homebrew_placeholder()
        self.refresh_homebrew_tab()

    def update_homebrew_placeholder(self) -> None:
        empty = not self.homebrew_link.get() and self.focus_get() is not self.homebrew_entry
        if empty:
            self.homebrew_placeholder.place(in_=self.homebrew_entry, x=9, rely=0.5, anchor="w")
        else:
            self.homebrew_placeholder.place_forget()

    def set_homebrew_status(self, text: str, *, error: bool = False) -> None:
        if getattr(self, "homebrew_status", None) is not None:
            self.homebrew_status.configure(text=text, foreground="#f08a7e" if error else Rim.MUTED)

    def refresh_homebrew_tab(self) -> None:
        frame = getattr(self, "homebrew_list", None)
        if frame is None:
            return
        for child in frame.winfo_children():
            child.destroy()
        packs = load_homebrew_packs()
        self.homebrew_rows = {}
        if not packs:
            ttk.Label(frame, text="No homebrew packs yet. Progression loads just as it is.", style="PanelMuted.TLabel").grid(
                row=0, column=0, columnspan=6, sticky="w", pady=6)
        # Packs whose fetched contents differ from what your lists use now.
        pending = {collection_id for collection_id, (_title, items) in self.pending_homebrew.items()
                   if {item_id for item_id, item in items.items() if not item.deleted}
                   != set(next((pack.live_ids for pack in packs if pack.collection_id == collection_id), []))}
        for line, pack in enumerate(packs):
            enabled = tk.BooleanVar(value=pack.enabled)
            check = ttk.Checkbutton(frame, variable=enabled, style="Panel.TCheckbutton",
                                    command=lambda p=pack, v=enabled: self.set_homebrew_enabled(p.collection_id, v.get()))
            check.grid(row=line, column=0, sticky="w", padx=(0, 4), pady=6)
            HoverTooltip(check, lambda: "Turn this pack on or off without unlinking it.")
            icon = tk.Canvas(frame, width=20, height=20, bg=Rim.PANEL, highlightthickness=0, bd=0)
            icon.grid(row=line, column=1, padx=(0, 8))
            ModListView.draw_status(icon, "unpacked" if pack.mode == "remove" else "homebrew", 2, 10)
            text = tk.Frame(frame, bg=Rim.PANEL)
            text.grid(row=line, column=2, sticky="ew")
            ttk.Label(text, text=pack.title, style="Panel.TLabel" if pack.enabled else "PanelMuted.TLabel").pack(anchor="w")
            live = len(pack.live_ids)
            parts = [f"{live:,} mod{'s' if live != 1 else ''}"]
            gone = len(pack.items) - live
            if gone:
                parts.append(f"{gone} deleted on Steam")
            if pack.checked_at:
                try:
                    parts.append("checked " + _dt.datetime.fromisoformat(pack.checked_at).strftime("%b %d, %I:%M %p").replace(" 0", " "))
                except ValueError:
                    pass
            if not pack.enabled:
                parts.append("off")
            note = ttk.Label(text, text=" · ".join(parts), style="PanelMuted.TLabel")
            note.pack(anchor="w")
            if pack.collection_id in pending:
                ttk.Label(text, text="Update waiting · click the gold button to review it", style="PanelMuted.TLabel",
                          foreground=Rim.GOLD).pack(anchor="w")
            mode = tk.StringVar(value=HOMEBREW_MODES[pack.mode])
            combo = ttk.Combobox(frame, textvariable=mode, values=list(HOMEBREW_MODES.values()), state="readonly", width=22,
                                 style="Panel.TCombobox")
            combo.grid(row=line, column=3, padx=(8, 0))
            combo.bind("<<ComboboxSelected>>", lambda _event, p=pack, v=mode: self.set_homebrew_mode(
                p.collection_id, next(key for key, label in HOMEBREW_MODES.items() if label == v.get())))
            steam = ttk.Button(frame, text="Steam ↗", style="Row.TButton",
                               command=lambda cid=pack.collection_id: webbrowser.open(WORKSHOP_URL.format(id=cid)))
            steam.grid(row=line, column=4, padx=(6, 0))
            HoverTooltip(steam, lambda: "Open the collection's Workshop page.")
            unlink = ttk.Button(frame, text="Unlink", style="Row.TButton",
                                command=lambda cid=pack.collection_id: self.unlink_homebrew_pack(cid))
            unlink.grid(row=line, column=5, padx=(6, 0))
            self.homebrew_rows[pack.collection_id] = {"check": check, "combo": combo, "unlink": unlink, "note": note}
        replace = [pack for pack in packs if pack.enabled and pack.mode == "replace"]
        if replace:
            names = ", ".join(pack.title for pack in replace)
            self.homebrew_note.configure(text=f"Replace is on ({names}), so Progression's own collections don't load. "
                                              "Add and Remove packs apply on top of it.")
        else:
            self.homebrew_note.configure(text="")
        if self.settings_window.state() != "withdrawn":
            self.place_settings()

    def link_homebrew_pack(self) -> None:
        if self.homebrew_fetching:
            return
        text = self.homebrew_link.get()
        collection_id = parse_collection_id(text)
        if not collection_id:
            self.set_homebrew_status("Paste a collection's Steam link (…/filedetails/?id=123…) or just its number.", error=True)
            return
        if collection_id in COLLECTIONS.values():
            self.set_homebrew_status("That's one of Progression's own collections, so it's already included.", error=True)
            return
        if any(pack.collection_id == collection_id for pack in load_homebrew_packs()):
            self.set_homebrew_status("That collection is already linked. Change how it's used in the list below.", error=True)
            return
        mode = self.homebrew_mode.get()
        self.homebrew_fetching = True
        self.homebrew_link_button.configure(state="disabled")
        self.set_homebrew_status("Getting the collection from Steam…")

        def worker() -> None:
            try:
                title, items = fetch_homebrew_collection(collection_id)
            except (RuntimeError, OSError, ValueError, urllib.error.URLError) as exc:
                error = str(getattr(exc, "reason", "") or exc) or type(exc).__name__
                self.after(0, lambda: self.finish_link_homebrew(collection_id, mode, None, None, error))
                return
            self.after(0, lambda: self.finish_link_homebrew(collection_id, mode, title, items, None))

        self.run_worker(worker)

    def finish_link_homebrew(self, collection_id: str, mode: str, title, items, error) -> None:
        self.homebrew_fetching = False
        self.homebrew_link_button.configure(state="normal")
        if error:
            self.set_homebrew_status(f"Couldn't link that collection: {error}", error=True)
            return
        packs = load_homebrew_packs()
        if any(pack.collection_id == collection_id for pack in packs):
            return
        pack = HomebrewPack(collection_id, title, mode, True, items, _dt.datetime.now().isoformat(timespec="seconds"))
        if self.change_homebrew_packs([*packs, pack], f"Linked homebrew pack {title} ({HOMEBREW_MODES[mode]})", heading=f"Linked {title}"):
            self.homebrew_link.set("")
            self.set_homebrew_status(f"Linked {title} · {len(pack.live_ids):,} mods · {HOMEBREW_MODES[mode]}.")

    def set_homebrew_mode(self, collection_id: str, mode: str) -> None:
        packs = load_homebrew_packs()
        changed = [HomebrewPack(p.collection_id, p.title, mode if p.collection_id == collection_id else p.mode, p.enabled, p.items, p.checked_at)
                   for p in packs]
        title = next((p.title for p in packs if p.collection_id == collection_id), collection_id)
        self.change_homebrew_packs(changed, f"Homebrew pack {title} now set to {HOMEBREW_MODES[mode]}", heading=f"{title}: {HOMEBREW_MODES[mode]}")

    def set_homebrew_enabled(self, collection_id: str, enabled: bool) -> None:
        packs = load_homebrew_packs()
        changed = [HomebrewPack(p.collection_id, p.title, p.mode, enabled if p.collection_id == collection_id else p.enabled, p.items, p.checked_at)
                   for p in packs]
        title = next((p.title for p in packs if p.collection_id == collection_id), collection_id)
        self.change_homebrew_packs(changed, f"Homebrew pack {title} turned {'on' if enabled else 'off'}",
                                   heading=f"{title} turned {'on' if enabled else 'off'}")

    def unlink_homebrew_pack(self, collection_id: str) -> None:
        packs = load_homebrew_packs()
        title = next((p.title for p in packs if p.collection_id == collection_id), collection_id)
        self.change_homebrew_packs([p for p in packs if p.collection_id != collection_id], f"Unlinked homebrew pack {title}",
                                   heading=f"Unlinked {title}", groups=homebrew_group_titles(packs))
        self.set_homebrew_status(f"Unlinked {title}. Link it again any time.")

    def change_homebrew_packs(self, new_packs: list[HomebrewPack], action: str, *, heading: str,
                              groups: dict[str, str] | None = None) -> bool:
        """Save the new homebrew setup, refresh the lists, and offer the per-mod actions for what changed."""
        old_packs = load_homebrew_packs()
        try:
            save_homebrew_packs(new_packs)
        except OSError as exc:
            self.set_homebrew_status(f"Couldn't save your homebrew packs: {exc}", error=True)
            return False
        progression = load_collection_cache()
        added, removed, sources = effective_pack_changes(progression, progression, old_packs, new_packs)
        self.progress(f"{action}: {len(added)} mod(s) join your list, {len(removed)} leave it.")
        self.refresh_homebrew_tab()
        self.refresh_lists_when_idle()
        installed = set(self.current_result.installed_ids) if self.current_result else set()
        pins = load_always_enabled_ids()
        needs_action = (any(item.item_id not in installed and not self.is_steam_subscribed(item.item_id) for item in added)
                        or any(item.item_id not in pins and self.removal_folders(item.item_id) for item in removed))
        # With nothing to download or delete, the lists already show the change, so no window opens.
        if needs_action:
            self.show_pack_changes_dialog(added, removed, applied=True, sources=sources, groups=groups, heading=heading)
        return True

    def refresh_lists_when_idle(self) -> None:
        if self._busy:
            self.after(700, self.refresh_lists_when_idle)
        else:
            self.refresh_mod_lists()

    def choose_workshop(self) -> None:
        path = filedialog.askdirectory(initialdir=self.workshop_path.get() or str(Path.home()))
        if path:
            self.workshop_path.set(str(Path(path)))
            self.save_configured_paths()

    def choose_mods_config(self) -> None:
        path = filedialog.askopenfilename(
            initialdir=str(Path(self.mods_config_path.get()).parent),
            filetypes=[("RimWorld config", "ModsConfig.xml"), ("XML files", "*.xml"), ("All files", "*.*")],
        )
        if path:
            self.mods_config_path.set(path)
            self.save_configured_paths()

    def choose_local_mods(self) -> None:
        path = filedialog.askdirectory(initialdir=self.local_mods_path.get() or str(Path.home()))
        if path:
            self.local_mods_path.set(str(Path(path)))
            self.save_configured_paths()

    def choose_rimworld(self, *, launching: bool = False) -> Path | None:
        parent = self if launching else self.settings_window
        previous = self.rimworld_path.get()
        folder = Path(previous or self.local_mods_path.get()).parent
        title = "Choose the RimWorld executable"
        if launching:
            title = ("RimWorld executable not found. Choose its new location" if previous else
                     "Steam install not found. Choose the RimWorld executable")
        pattern = "*.exe" if sys.platform == "win32" else "*.app" if sys.platform == "darwin" else "RimWorld*"
        while True:
            chosen = filedialog.askopenfilename(parent=parent, title=title,
                                                initialdir=str(folder if folder.is_dir() else Path.home()),
                                                filetypes=[("RimWorld", pattern), ("All files", "*")])
            if not chosen:
                return None
            binary = rimworld_executable(Path(chosen))
            if binary:
                break
            folder = Path(chosen).parent
            messagebox.showerror("Invalid RimWorld executable",
                                 f"Choose the game itself, such as {rimworld_executable_names()[0]}.", parent=parent)
        if str(binary) != previous:
            self.rimworld_path.set(str(binary))
            self.local_mods_path.set(str(mods_for_executable(binary)))
            self.save_configured_paths()
        return binary

    def choose_steamcmd(self) -> None:
        initial = self.steamcmd_path.get()
        initial_dir = str(Path(initial).parent) if initial else str(Path.home())
        steamcmd_pattern = "steamcmd.exe" if sys.platform == "win32" else "steamcmd*"
        path = filedialog.askopenfilename(
            initialdir=initial_dir,
            filetypes=[("SteamCMD", steamcmd_pattern), ("Executables", "*"), ("All files", "*.*")],
        )
        if path:
            resolved = resolved_executable_path(path)
            self.steamcmd_path.set(str(resolved) if resolved else path)
            self.save_configured_paths()

    def install_steamcmd_for_user(self) -> None:
        def worker() -> None:
            try:
                installed_path = install_steamcmd(self.progress)
                needs_rosetta = steamcmd_needs_rosetta()
                self.after(0, lambda: self.steamcmd_path.set(str(installed_path)))
                self.after(0, self.save_configured_paths)
                self.after(
                    0,
                    lambda: messagebox.showinfo(
                        "SteamCMD installed",
                        f"SteamCMD was installed and configured at:\n\n{installed_path}"
                        + (f"\n\n{rosetta_missing_message()}" if needs_rosetta else ""),
                    ),
                )
            except (RuntimeError, OSError, urllib.error.URLError, zipfile.BadZipFile) as exc:
                error = user_error_message(exc)
                self.progress(f"SteamCMD installation failed: {exc}")
                self.after(0, lambda: messagebox.showerror("SteamCMD installation failed", error))

        self.run_busy_worker("Downloading missing mods...", worker)

    def steamcmd_worker_setting(self) -> int:
        """The Parallel downloads box as a number from 1 to MAX_STEAMCMD_WORKERS (typing can leave anything there)."""
        try:
            value = int(self.steamcmd_workers.get())
        except (tk.TclError, ValueError):
            value = DEFAULT_STEAMCMD_WORKERS
        value = min(max(value, 1), MAX_STEAMCMD_WORKERS)
        self.steamcmd_workers.set(value)
        return value

    def save_configured_paths(self) -> None:
        steamcmd_text = self.steamcmd_path.get().strip()
        resolved_steamcmd = resolved_executable_path(steamcmd_text)
        if resolved_steamcmd:
            steamcmd_text = str(resolved_steamcmd)
            if self.steamcmd_path.get() != steamcmd_text:
                self.steamcmd_path.set(steamcmd_text)
        try:
            previous_settings = load_settings()
            current_settings = {
                "workshop_path": self.workshop_path.get().strip(),
                "rimworld_path": self.rimworld_path.get(),
                "local_mods_path": self.local_mods_path.get().strip(),
                "mods_config_path": self.mods_config_path.get().strip(),
                "steamcmd_path": steamcmd_text,
                "exclude_cosmetics": self.exclude_cosmetics.get(),
                "show_game_filter": self.show_game_filter.get(),
                "excluded_dlcs": sorted(self.selected_excluded_dlcs()),
                "auto_update_on_launch": self.auto_update_on_launch.get(),
                "fast_subscribe": self.fast_subscribe.get(),
                "steamcmd_workers": self.steamcmd_worker_setting(),
                "check_pack_on_launch": self.check_pack_on_launch.get(),
                "details_side": self.details_side.get(),
                "config_layout": self.config_layout.get(),
                "config_panel_open": self.config_panel_open.get(),
                "details_panel": self.details_panel.get(),
                "missing_mods_action": self.missing_mods_action.get(),
                "confirm_removal": self.confirm_removal.get(),
                # Saved by the update review itself; kept here so other settings don't drop it.
                "review_window_size": previous_settings.get("review_window_size", ""),
            }
            current_settings = {key: value for key, value in current_settings.items() if value != ""}
            if current_settings == previous_settings:
                return
            save_settings(current_settings)
            labels = {"workshop_path": "Workshop folder", "local_mods_path": "Local mods folder", "mods_config_path": "ModsConfig path",
                      "steamcmd_path": "SteamCMD path", "rimworld_path": "RimWorld executable",
                      "exclude_cosmetics": "Exclude Cosmetics", "excluded_dlcs": "Skip DLC", "auto_update_on_launch": "Auto-update on launch",
                      "fast_subscribe": "Fast Steam subscriptions (experimental)",
                      "steamcmd_workers": "Parallel SteamCMD downloads",
                      "show_game_filter": "Show Game / DLC filter",
                      "check_pack_on_launch": "Check Progression for updates on launch",
                      "details_side": "Mod details panel side",
                      "config_layout": "Manage Configs layout", "config_panel_open": "Config panel open",
                      "details_panel": "Mod details panel", "missing_mods_action": "When mods are missing at Play Now",
                      "confirm_removal": "Ask before Unsubscribe and Delete"}
            for key, label in labels.items():
                before, after = previous_settings.get(key), current_settings.get(key)
                if before != after:
                    def display(value):
                        if key == "excluded_dlcs": return ", ".join(DLC_PACKAGES.get(p, p) for p in (value or [])) or "None"
                        if isinstance(value, bool): return "On" if value else "Off"
                        if key == "missing_mods_action": return MISSING_MOD_ACTIONS.get(str(value), "Ask me")
                        if key == "details_panel": return {"auto": "Opens when you click a mod", "open": "Open", "closed": "Closed"}.get(str(value), "Opens when you click a mod")
                        return str(value or "Not set")
                    self.progress(f"Setting changed: {label} — {display(before)} → {display(after)}.")
        except OSError as exc:
            self.progress(f"Could not save paths: {exc}")

    def game_filter_setting_changed(self) -> None:
        self.save_configured_paths()
        if not self.show_game_filter.get():
            for filters in self.list_filters.values():
                filters.discard("game")
        self.apply_mod_filters()

    def cosmetics_setting_changed(self) -> None:
        self.save_configured_paths()
        state = "excluded" if self.exclude_cosmetics.get() else "included"
        self.progress(f"Cosmetics pack is now {state}.")
        if self.current_result is not None:
            self.start_scan()

    def selected_excluded_dlcs(self) -> set[str]:
        return {package for package, variable in self.dlc_choices.items() if variable.get()}

    def dlc_setting_changed(self) -> None:
        if getattr(self, "_busy", False):
            saved = normalize_excluded_dlcs(load_settings().get("excluded_dlcs", []))
            for package, variable in self.dlc_choices.items():
                variable.set(package in saved)
            self.progress("Wait for the current operation before changing DLC exclusions.")
            return
        self.save_configured_paths()
        self.load_installed_on_startup()

    def auto_detect_paths(self) -> None:
        self.workshop_path.set(str(default_workshop_path()))
        steam_game = steam_rimworld_executable()
        if steam_game:
            self.rimworld_path.set("")
            self.local_mods_path.set(str(mods_for_executable(steam_game)))
        elif not self.rimworld_path.get():
            self.local_mods_path.set(str(default_rimworld_mods_path()))
        self.mods_config_path.set(str(default_mods_config_path()))
        detected_steamcmd = find_steamcmd()
        self.steamcmd_path.set(str(detected_steamcmd) if detected_steamcmd else "")
        self.save_configured_paths()
        if detected_steamcmd:
            self.progress(f"Auto-detected SteamCMD at {detected_steamcmd}")
        else:
            self.progress(
                "SteamCMD was not found. Use Install SteamCMD for automatic setup, "
                "or select SteamCMD manually."
            )

    def auto_detect_invalid_paths(self) -> None:
        detected: list[str] = []
        workshop = Path(self.workshop_path.get().strip()) if self.workshop_path.get().strip() else None
        if workshop is None or not workshop.exists():
            self.workshop_path.set(str(default_workshop_path()))
            detected.append("Workshop")

        local_mods = Path(self.local_mods_path.get().strip()) if self.local_mods_path.get().strip() else None
        if local_mods is None or not local_mods.exists():
            workshop = Path(self.workshop_path.get().strip()) if self.workshop_path.get().strip() else None
            beside = rimworld_mods_path_beside(workshop) if workshop and workshop.exists() else None
            manual = self.rimworld_path.get()
            self.local_mods_path.set(str(mods_for_executable(Path(manual)) if manual else
                                         beside or default_rimworld_mods_path()))
            detected.append("Local Mods")

        mods_config = Path(self.mods_config_path.get().strip()) if self.mods_config_path.get().strip() else None
        if mods_config is None or not mods_config.parent.exists():
            self.mods_config_path.set(str(default_mods_config_path()))
            detected.append("ModsConfig")

        configured_steamcmd = resolved_executable_path(self.steamcmd_path.get())
        if configured_steamcmd:
            canonical_path = str(configured_steamcmd)
            if self.steamcmd_path.get() != canonical_path:
                self.steamcmd_path.set(canonical_path)
                detected.append("SteamCMD")
        else:
            detected_steamcmd = find_steamcmd()
            self.steamcmd_path.set(str(detected_steamcmd) if detected_steamcmd else "")
            if detected_steamcmd:
                detected.append("SteamCMD")

        if detected:
            self.save_configured_paths()
            self.progress(f"Play Now auto-detected invalid or missing paths: {', '.join(detected)}.")
