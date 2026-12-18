"""Progression/Homebrew update check button and applying pack changes."""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk
from .errors import user_error_message

from .config import HOMEBREW_BUTTON_FOUND_TEXT, PACK_BUTTON_FOUND_TEXT, PACK_BUTTON_IDLE_TEXT
from .models import WorkshopItem
from .workshop_api import load_collection_cache, save_collection_cache
from .homebrew import (
    effective_pack_changes,
    checked_homebrew_collection,
    homebrew_group_titles,
    load_homebrew_packs,
    save_homebrew_packs,
    updated_homebrew_packs,
)
from .theme import spinner_frames
from .scanning import fetch_required_items
from .sorting import get_or_build_sort_result
from .dialogs import PackUpdateDialog


class PackUpdatesMixin:
    def pack_update_tooltip(self) -> str:
        if self.pack_button_state == "checking":
            return "Checking Steam for changes to Progression and your homebrew packs…"
        if self.pack_button_state == "found":
            return "Changes are waiting on Steam. Click to review each added and removed mod, then apply the update when you're ready."
        return ("Check Steam for changes to Progression and your homebrew packs. "
                "Nothing in your mod lists changes until you apply an update.")

    def set_pack_button_state(self, state: str, *, homebrew_only: bool = False) -> None:
        self.pack_button_state = state
        button = self.pack_update_button
        if state == "checking":
            if not self.pack_spinner:
                try:
                    self.pack_spinner = spinner_frames(self)
                except tk.TclError:
                    self.pack_spinner = []
            width = button.winfo_reqwidth()
            if self.pack_spinner:
                side = max(7, (width - self.pack_spinner[0].width()) // 2 - 2)
                ttk.Style(self).configure("PackCheck.TButton", padding=(side, 6))
                button.configure(text="", image=self.pack_spinner[0], compound="image", style="PackCheck.TButton")
            else:
                button.configure(text="Checking…", style="Compact.TButton")
            self.pack_spinner_index = 0
            self.after(80, self.animate_pack_spinner)
        elif state == "found":
            button.configure(text=HOMEBREW_BUTTON_FOUND_TEXT if homebrew_only else PACK_BUTTON_FOUND_TEXT,
                             image="", compound="none", style="PackFound.TButton")
        else:
            button.configure(text=PACK_BUTTON_IDLE_TEXT, image="", compound="none", style="Compact.TButton")

    def animate_pack_spinner(self) -> None:
        if self.pack_button_state != "checking" or not self.pack_spinner:
            return
        self.pack_spinner_index = (self.pack_spinner_index + 1) % len(self.pack_spinner)
        self.pack_update_button.configure(image=self.pack_spinner[self.pack_spinner_index])
        self.after(80, self.animate_pack_spinner)

    def start_pack_update_check(self, interactive: bool = False) -> None:
        """Ask Steam for the current Progression collections and your homebrew collections. Started from the
        button (interactive), the review opens straight away when something changed."""
        if self.pack_check_running:
            return
        self.pack_check_running = True
        self.set_pack_button_state("checking")

        def worker() -> None:
            try:
                fresh = fetch_required_items(lambda _message: None, save_cache=False, fallback_to_cache=False)
            except Exception as exc:  # Offline or Steam unavailable: keep the saved list.
                if getattr(self, "app_closing", False):
                    return
                self.progress(f"Could not check Progression for updates: {exc}")
                error = user_error_message(exc)
                self.after(0, lambda: self.finish_pack_update_check(None, error, interactive))
                return
            homebrew: dict[str, tuple[str, dict[str, WorkshopItem]]] = {}
            for pack in load_homebrew_packs():
                if getattr(self, "app_closing", False):
                    return
                try:
                    homebrew[pack.collection_id] = checked_homebrew_collection(pack, self.progress)
                except Exception as exc:  # One unreachable collection doesn't hide the others.
                    self.progress(f"Couldn't check homebrew pack {pack.title} for updates: {exc}")
            if not getattr(self, "app_closing", False):
                self.after(0, lambda: self.finish_pack_update_check(fresh, None, interactive, homebrew=homebrew))

        self.run_worker(worker)

    def pending_changes(self) -> tuple[list[WorkshopItem], list[WorkshopItem], dict[str, str]]:
        """What applying the pending update would change: (added, removed, source per mod)."""
        cached = load_collection_cache()
        packs = load_homebrew_packs()
        fresh = self.pending_pack_items if self.pending_pack_items is not None else cached
        return effective_pack_changes(cached, fresh, packs, updated_homebrew_packs(packs, self.pending_homebrew))

    def finish_pack_update_check(self, fresh: dict[str, WorkshopItem] | None, error: str | None,
                                 interactive: bool = False, *, homebrew=None) -> None:
        self.pack_check_running = False
        if fresh is None:
            self.progress(f"Could not check Progression for updates: {error}")
            self.set_pack_button_state("idle")
            if interactive:
                messagebox.showwarning("Progression update", f"Couldn't reach Steam to check for updates.\n\n{error}", parent=self)
            return
        cached = load_collection_cache()
        packs = load_homebrew_packs()
        fresh_packs = updated_homebrew_packs(packs, homebrew or {})
        added, removed, sources = effective_pack_changes(cached, fresh, packs, fresh_packs)
        if added or removed:
            self.pending_pack_items = fresh
            self.pending_homebrew = dict(homebrew or {})
            homebrew_only = all(source != "progression" for source in sources.values())
            self.set_pack_button_state("found", homebrew_only=homebrew_only)
            what = "Homebrew pack" if homebrew_only else "Progression"
            self.progress(f"{what} updates found: {len(added)} added, {len(removed)} removed. Click the gold button to review them.")
            if interactive:
                self.show_pack_changes_dialog(added, removed, applied=False, sources=sources)
            return
        self.pending_pack_items = None
        self.pending_homebrew = {}
        if not self._busy:
            # Nothing in your list changes (titles, or changes your homebrew packs already cover): keep them.
            try:
                if list(fresh.values()) != list(cached.values()):
                    save_collection_cache(fresh)
                if homebrew:
                    save_homebrew_packs(fresh_packs)
            except OSError:
                pass
        self.set_pack_button_state("idle")
        self.progress("Progression is up to date." if not packs else "Progression and your homebrew packs are up to date.")
        if interactive:
            self.pack_update_button.configure(text="Progression is up to date ✓")
            self.after(3000, lambda: self.pack_button_state == "idle" and self.set_pack_button_state("idle"))

    def pack_update_button_clicked(self) -> None:
        if self.pack_check_running:
            return
        if self.pending_pack_items is not None:
            added, removed, sources = self.pending_changes()
            if added or removed:
                self.show_pack_changes_dialog(added, removed, applied=False, sources=sources)
                return
            self.pending_pack_items = None
            self.pending_homebrew = {}
            self.set_pack_button_state("idle")
        # Checking never changes your lists; the review lets you choose what to do with each change.
        self.start_pack_update_check(interactive=True)

    def refresh_pack_update_state(self) -> None:
        """Clear the found state once another scan already saved the new pack list."""
        if self.pending_pack_items is None or self.pack_button_state != "found":
            return
        added, removed, _sources = self.pending_changes()
        if not added and not removed:
            self.pending_pack_items = None
            self.pending_homebrew = {}
            self.set_pack_button_state("idle")

    def apply_pack_updates(self) -> None:
        fresh = self.pending_pack_items
        if fresh is None:
            return
        if self._busy:
            messagebox.showinfo("Launcher busy", "Wait for the current launcher operation to finish, then apply the Progression update.")
            return
        homebrew = self.pending_homebrew

        def worker() -> None:
            try:
                save_collection_cache(fresh)
                if homebrew:
                    save_homebrew_packs(updated_homebrew_packs(load_homebrew_packs(), homebrew))
                result = self.scan_paths_with_required(dict(fresh), self.progress)
                sort_result = get_or_build_sort_result(result, self.progress)
                self.after(0, lambda: self.render_result(result, sort_result))
                self.after(0, self.refresh_homebrew_tab)
                self.progress("Applied the update. New mods are listed under Missing Mods.")
            except (RuntimeError, OSError) as exc:
                self.progress(f"Could not apply the Progression update: {exc}")
                error = user_error_message(exc)
                self.after(0, lambda: messagebox.showerror("Update failed", error))

        self.pending_pack_items = None
        self.pending_homebrew = {}
        self.set_pack_button_state("idle")
        self.run_busy_worker("Applying Progression update...", worker)

    def show_pack_changes_dialog(self, added: list[WorkshopItem], removed: list[WorkshopItem], *, applied: bool,
                                 sources: dict[str, str] | None = None, groups: dict[str, str] | None = None,
                                 heading: str | None = None) -> tk.Toplevel:
        """Review changes one mod at a time (see PackUpdateDialog), grouped by Progression and each homebrew pack."""
        existing = getattr(self, "pack_changes_dialog", None)
        try:
            if existing is not None and existing.winfo_exists():
                if existing.working():
                    existing.deiconify()
                    existing.lift()
                    existing.focus_set()
                    return existing
                existing.destroy()
        except tk.TclError:
            pass
        titles = homebrew_group_titles(load_homebrew_packs())
        titles.update(groups or {})
        dialog = PackUpdateDialog(self, added, removed, applied=applied, sources=sources, groups=titles, heading=heading)
        self.pack_changes_dialog = dialog
        return dialog
