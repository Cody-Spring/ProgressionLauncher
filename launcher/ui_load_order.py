"""Rendering scan results into rows, folder watching, pins/disables/resets, Import list (save or export file), Export list, undo, save/write ModsConfig."""
from __future__ import annotations

import datetime as _dt
import os
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from .errors import user_error_message

from .config import AUTO_FOLDER_WATCH, DLC_PACKAGES, FOLDER_WATCH_INTERVAL_MS
from .models import ModRow, ScanResult, SortResult
from .workshop_api import load_collection_cache
from .homebrew import annotate_homebrew, compose_pack, load_homebrew_packs
from .mod_state import (
    MOD_CHOICE_LABELS,
    cached_cosmetic_ids,
    commit_mod_choices,
    effective_mod_choices,
    latest_undoable_change,
    load_always_enabled_ids,
    load_disabled_ids,
    load_mod_choices,
    mod_item_sort_key,
    mod_override,
    set_mod_choice,
)
from .saves import (
    SaveModList,
    list_saves,
    mod_lists_folder,
    plan_save_mod_list,
    read_mod_list_export,
    read_save_mod_list,
    rimworld_saves_folder,
    write_mod_list_export,
)
from .system import STEAM_PACKAGE_POSTFIX
from .save_dialogs import SavePickerDialog, SaveReviewDialog
from .scanning import extra_mod_label, fetch_required_items, scan_with_required
from .steamcmd import SetupCancelled, download_target_ids
from .mods_config import write_mods_config
from .sorting import active_mod_item_ids, build_vanilla_sorted_active_list, get_or_build_sort_result
from .theme import UI_FONT, Rim, spinner_frames
from .steam_downloads import workshop_titles
from .widgets import background_read, mod_folder_snapshot, on_ui

LUDEON_TITLES = {
    "ludeon.rimworld": "RimWorld",
    "ludeon.rimworld.royalty": "Royalty",
    "ludeon.rimworld.ideology": "Ideology",
    "ludeon.rimworld.biotech": "Biotech",
    "ludeon.rimworld.anomaly": "Anomaly",
    "ludeon.rimworld.odyssey": "Odyssey",
}


class LoadOrderMixin:
    def refresh_mod_lists(self) -> None:
        """Rescan the mod folders, for mods downloaded outside the launcher or a Steam download that just finished."""
        if self._busy:
            return
        self.progress("Refreshing the mod lists from your mod folders.")
        self.load_installed_on_startup()

    def watched_mod_folders(self) -> list[str]:
        return [path for path in (self.workshop_path.get().strip(), self.local_mods_path.get().strip()) if path]

    def watch_mod_folders(self) -> None:
        """Poll in the background. Confirm a change twice before refreshing the lists."""
        self.folder_watch_timer = None
        if self.folder_read is None and not self._busy and self.watched_result is not None:
            paths = self.watched_mod_folders()
            self.folder_read = (paths, self.watched_result, background_read(mod_folder_snapshot, paths))
        if self.folder_read is not None:
            paths, result, future = self.folder_read
            if not future.done():
                self.folder_watch_timer = self.after(50, self.watch_mod_folders)
                return
            self.folder_read = None
            if not self._busy and result is self.watched_result and paths == self.watched_mod_folders():
                current = future.result()
                if self.folder_snapshot is None:
                    self.folder_snapshot = current
                elif current == self.folder_snapshot:
                    self.folder_change_seen = None
                elif current != self.folder_change_seen:
                    self.folder_change_seen = current
                else:
                    added = len(current - self.folder_snapshot)
                    removed = len(self.folder_snapshot - current)
                    changes = [f"{count} {word}" for count, word in ((added, "added"), (removed, "removed")) if count]
                    self.progress(f"Mod folders changed ({', '.join(changes)}). Refreshing the lists.")
                    self.folder_snapshot = current
                    self.folder_change_seen = None
                    self.load_installed_on_startup()
        if AUTO_FOLDER_WATCH:
            self.folder_watch_timer = self.after(FOLDER_WATCH_INTERVAL_MS, self.watch_mod_folders)

    def load_installed_on_startup(self) -> None:
        workshop = Path(self.workshop_path.get().strip())
        local_mods = Path(self.local_mods_path.get().strip())
        config = Path(self.mods_config_path.get())
        exclude_cosmetics = self.exclude_cosmetics.get()
        excluded_dlcs = self.selected_excluded_dlcs()
        revision = self.scan_revision

        def worker() -> None:
            first_launch = False
            try:
                packs = load_homebrew_packs()
                progression = load_collection_cache()
                if not progression:  # First launch: no saved list of the pack's mods yet, so get it from Steam once.
                    first_launch = True
                    self.after(0, self.show_first_launch_notice)
                    self.after(0, self.busy_message.set, "First launch: getting the Progression mod list from Steam…")
                    try:
                        progression = fetch_required_items(self.progress)
                    except Exception as exc:  # Offline or Steam unavailable: the notice offers Try again.
                        if self.app_closing:
                            return
                        self.progress(f"Couldn't get the Progression mod list from Steam: {exc}")
                        self.after(0, self.show_first_launch_notice, True)
                        self.after(0, self.library_summary.set, "Couldn't reach Steam · Check your connection and try again")
                        self.after(0, self.apply_mod_filters)
                        return
                    if self.app_closing:
                        return
                    self.progress(f"Saved the Progression mod list ({len(progression):,} mods) on this computer. "
                                  "Future launches start from this list.")
                    self.after(0, self.busy_message.set, "Checking installed mods...")
                required, removed = compose_pack(progression, packs)
                if not required:
                    self.after(0, self.hide_first_launch_notice)
                    self.after(0, self.library_summary.set, "Look for Progression updates to load your mods")
                    self.after(0, self.apply_mod_filters)
                    return
                result = scan_with_required(required, workshop, local_mods, config, self.progress,
                                            exclude_cosmetics=exclude_cosmetics, excluded_dlcs=excluded_dlcs,
                                            defer_titles=True)
                annotate_homebrew(result, removed, packs)
                sort_result = get_or_build_sort_result(result, self.progress)
                def publish():
                    if revision == self.scan_revision:
                        self.render_result(result, sort_result)
                    else:
                        self.refresh_lists_when_idle()
                if self.app_closing:
                    return
                self.after(0, publish)
                if first_launch:
                    self.progress("First-launch setup is done. Your installed mods are checked against the Progression mod list.")
                else:
                    self.progress("Loaded your installed mods using your saved Progression mod list. "
                                  "Look for Progression updates checks Steam for changes.")
            except (RuntimeError, OSError) as exc:
                if self.app_closing:
                    return
                self.progress(f"Could not load installed mods: {exc}")
                self.after(0, self.hide_first_launch_notice)
                self.after(0, self.library_summary.set, "Library unavailable · Check Settings › File Locations")
                self.after(0, self.apply_mod_filters)

        self.run_busy_worker("Checking installed mods...", worker)

    FIRST_LAUNCH_TITLE = "Getting the Progression mod list"
    FIRST_LAUNCH_TEXT = (
        "This is your first launch, so the launcher is asking Steam which mods are in the Progression pack "
        "and saving that list on this computer. Only the list is fetched here, not the mods themselves.\n\n"
        "This takes a few seconds and only happens once. Next time the launcher starts from the saved list, "
        "so it opens much faster."
    )
    FIRST_LAUNCH_FAILED_TITLE = "Couldn't reach Steam"
    FIRST_LAUNCH_FAILED_TEXT = (
        "Before it can show your mods, the launcher needs to get the list of mods in the Progression pack "
        "from Steam. It only has to do this once.\n\n"
        "Check your internet connection, then try again."
    )

    def show_first_launch_notice(self, failed: bool = False) -> None:
        """A card over the empty mod lists while the first launch gets the Progression mod list from Steam."""
        notice = getattr(self, "first_launch_notice", None)
        if notice is None:
            notice = tk.Frame(self.mod_table_frame, bg=Rim.PANEL_HEADER, padx=32, pady=24,
                              highlightthickness=1, highlightbackground=Rim.PANEL_EDGE)
            notice.columnconfigure(0, weight=1)
            try:
                self.first_launch_spinner = spinner_frames(self, size=34, color=Rim.GOLD, background=Rim.PANEL_HEADER)
            except tk.TclError:
                self.first_launch_spinner = []
            self.first_launch_spinner_label = tk.Label(notice, bg=Rim.PANEL_HEADER, bd=0)
            self.first_launch_spinner_label.grid(row=0, column=0, pady=(0, 12))
            self.first_launch_title = tk.Label(notice, bg=Rim.PANEL_HEADER, fg=Rim.TEXT, font=(UI_FONT, 15, "bold"))
            self.first_launch_title.grid(row=1, column=0)
            self.first_launch_text = tk.Label(notice, bg=Rim.PANEL_HEADER, fg=Rim.BODY, font=(UI_FONT, 11),
                                              wraplength=430, justify="center")
            self.first_launch_text.grid(row=2, column=0, pady=(8, 0))
            self.first_launch_retry = ttk.Button(notice, text="Try again", style="Accent.TButton",
                                                 command=self.load_installed_on_startup)
            self.first_launch_retry.grid(row=3, column=0, pady=(16, 0))
            self.first_launch_notice = notice
            self.first_launch_spinning = False
        self.first_launch_title.configure(text=self.FIRST_LAUNCH_FAILED_TITLE if failed else self.FIRST_LAUNCH_TITLE)
        self.first_launch_text.configure(text=self.FIRST_LAUNCH_FAILED_TEXT if failed else self.FIRST_LAUNCH_TEXT)
        if failed or not self.first_launch_spinner:
            self.first_launch_spinner_label.grid_remove()
            self.first_launch_spinning = False
        else:
            self.first_launch_spinner_label.grid()
            if not self.first_launch_spinning:
                self.first_launch_spinning = True
                self.first_launch_spinner_index = 0
                self.first_launch_spinner_label.configure(image=self.first_launch_spinner[0])
                self.after(80, self.animate_first_launch_spinner)
        if failed:
            self.first_launch_retry.grid()
        else:
            self.first_launch_retry.grid_remove()
        notice.place(relx=0.5, rely=0.42, anchor="center")
        notice.lift()

    def animate_first_launch_spinner(self) -> None:
        if not getattr(self, "first_launch_spinning", False):
            return
        self.first_launch_spinner_index = (self.first_launch_spinner_index + 1) % len(self.first_launch_spinner)
        self.first_launch_spinner_label.configure(image=self.first_launch_spinner[self.first_launch_spinner_index])
        self.after(80, self.animate_first_launch_spinner)

    def hide_first_launch_notice(self) -> None:
        notice = getattr(self, "first_launch_notice", None)
        if notice is not None:
            self.first_launch_spinning = False
            notice.place_forget()

    def build_load_order_rows(
        self,
        result: ScanResult,
        sort_result: SortResult | None = None,
    ) -> list[ModRow]:
        sort_result = sort_result or get_or_build_sort_result(result, self.progress)
        active_item_ids = active_mod_item_ids(result)
        package_to_item: dict[str, str] = {}
        for item_id in active_item_ids:
            package_id = result.installed_package_ids.get(item_id, "").lower()
            if package_id and package_id not in package_to_item:
                package_to_item[package_id] = item_id

        rows: list[ModRow] = []
        for position, package_id in enumerate(sort_result.package_ids, start=1):
            package_id = package_id.lower()
            item_id = package_to_item.get(package_id)
            if item_id:
                item = result.required.get(item_id)
                title = result.display_mod_name(item_id)
                if item_id in result.local_steamcmd_ids or item_id in result.adopted_local_ids or not item_id.isdigit():
                    source = "Local"
                elif item:
                    source = item.collection
                else:
                    source = "Workshop"
                label = f"{item_id}  {title}  [{package_id}]"
            else:
                source = "Game"
                title = LUDEON_TITLES.get(package_id, package_id)
                label = f"{title}  [{package_id}]"
            rows.append((str(position), source, label, item_id))

        self.progress(
            f"Load-order preview: {len(rows)} active entries, "
            f"{sort_result.dependency_edges} dependency and "
            f"{sort_result.load_rule_edges} load-order rules."
        )
        return rows

    def render_result(
        self,
        result: ScanResult,
        sort_result: SortResult | None = None,
    ) -> None:
        if self.app_closing:
            return
        self.current_result = result
        self.hide_first_launch_notice()
        self.refresh_local_update_buttons(result)
        if self.download_tracker is None:
            self.download_marks = {}  # The fresh scan shows what arrived.
        result.always_enabled_ids.difference_update(result.dlc_exclusions)
        result.disabled_ids.update(result.dlc_exclusions)
        # Reflect explicit pin/disable changes immediately, including missing rows.
        enabled = set(result.required_order) - (result.disabled_ids - result.always_enabled_ids)
        result.missing_ids = [item for item in result.required_order if item in enabled and item not in result.installed_ids]
        ready = set(result.ready_ids)
        result.unregistered_ids = [item for item in result.required_order if item in enabled and item in result.installed_ids and item not in ready]
        # Interactive edits preview the current scan, including both copies of
        # dual-source mods. Never persist a preview as a validated disk sort.
        sort_result = sort_result or build_vanilla_sorted_active_list(result, known=result.preview_metadata)
        self.current_sort_result = sort_result
        self.refresh_configs(result, sort_result)
        if self.watched_result is not result:
            # A new scan may replace a preview on disk. Keep the current
            # thumbnail during moves, undo and other edits to the same scan.
            self.schedule_mod_preview(None)
            self.watched_result = result
            self.folder_snapshot = result.folder_snapshot
            self.folder_change_seen = None
            self.load_broken_titles(result)
        pinned_installed = result.always_enabled_ids & result.installed_ids
        disabled_installed_ids = result.disabled_ids & result.installed_ids
        disabled_extra_ids = [item_id for item_id in result.extra_ids if item_id not in result.always_enabled_ids]
        self.progress(
            f"Ready: {len(result.ready_ids)} loadable, {len(result.missing_ids)} missing, "
            f"{len(result.unregistered_ids)} need SteamCMD local download, "
            f"{len(disabled_installed_ids | set(disabled_extra_ids))} disabled, "
            f"{len(pinned_installed)} always enabled, {len(result.dlc_exclusions)} DLC excluded."
        )
        ready_package_ids = {
            result.installed_package_ids[item_id]
            for item_id in result.ready_ids
            if item_id in result.installed_package_ids
            and (item_id not in result.disabled_ids or item_id in result.always_enabled_ids)
        }
        self.progress(f"ModsConfig writer can activate {len(ready_package_ids)} unique Progression package IDs.")
        rows: list[ModRow] = []
        for item_id, dlcs in sorted(result.dlc_exclusions.items(), key=lambda item: mod_item_sort_key(item[0])):
            item = result.dlc_excluded_items.get(item_id)
            label = f"{item_id}  {result.display_mod_name(item_id)}" if item else extra_mod_label(result, item_id)
            reason = ", ".join(DLC_PACKAGES[dlc] for dlc in dlcs)
            source = item.collection if item else "Local" if not item_id.isdigit() else "Workshop"
            rows.append(("DLC excluded", source, f"{label} — requires {reason} (directly or through a dependency)", item_id))
        for item_id in result.required_order:
            if item_id in result.disabled_ids and item_id not in result.installed_ids and item_id not in result.always_enabled_ids:
                item = result.required[item_id]
                state = "Moved Inactive" if item_id in result.moved_inactive_ids else "Always Disabled"
                rows.append((state, item.collection, f"{item_id}  {item.title or 'Unavailable Workshop item'}", item_id))
        for item_id in result.missing_ids:
            item = result.required[item_id]
            rows.append(("Missing", item.collection, f"{item_id}  {item.title}", item_id))
        for item_id in result.unregistered_ids:
            item = result.required[item_id]
            rows.append(("Needs SteamCMD", item.collection, f"{item_id}  {item.title}", item_id))
        for item_id in result.extra_ids:
            if item_id in result.dlc_exclusions:
                continue
            if item_id in result.moved_active_ids:
                state = "Moved Active"
            elif item_id in result.always_enabled_ids:
                state = "Always Enabled"
            elif item_id in result.disabled_ids:
                state = "Always Disabled"
            else:
                state = "Disabled"
            source = "Local" if item_id in result.local_steamcmd_ids or item_id in result.adopted_local_ids or not item_id.isdigit() else "Workshop"
            label = extra_mod_label(result, item_id)
            rows.append((state, source, label, item_id))
        # Saved choices can outlive a removed local mod. Keep those entries accessible so
        # the user can reset or unpin them instead of being blocked by an invisible choice.
        orphaned = result.always_enabled_ids - result.installed_ids - set(result.required)
        for item_id in sorted(orphaned, key=mod_item_sort_key):
            rows.append(("Missing choice", "Workshop" if item_id.isdigit() else "Local",
                         result.display_mod_name(item_id), item_id))
        # Subscribed mods outside the pack that Steam left empty: listed so you can re-subscribe.
        for item_id in sorted(result.broken_subscription_ids - set(result.required) - set(result.dlc_excluded_items)
                              - result.installed_ids, key=mod_item_sort_key):
            title = result.broken_titles.get(item_id) or "Workshop mod"
            rows.append(("Needs re-subscribe", "Workshop", f"{item_id}  {title}", item_id))
        for item_id in result.ready_ids:
            item = result.required[item_id]
            source = "Local" if item_id in result.local_steamcmd_ids or item_id in result.adopted_local_ids or not item_id.isdigit() else item.collection
            if item_id in result.always_enabled_ids:
                state = "Always Enabled"
            elif item_id in result.moved_inactive_ids and item_id in result.disabled_ids:
                state = "Moved Inactive"
            elif item_id in result.disabled_ids:
                state = "Always Disabled"
            else:
                state = "Enabled"
            rows.append((state, source, f"{item_id}  {result.display_mod_name(item_id)}", item_id))
        self.load_order_rows = self.build_load_order_rows(result, sort_result)
        self.set_mod_rows(rows)
        self.update_reset_pack_button()
        self.update_pending_badge()
        self.refresh_pack_update_state()
        self.update_play_status()

    def load_broken_titles(self, result: ScanResult) -> None:
        """A slow Workshop title lookup should never delay browsing or launching."""
        wanted = result.broken_subscription_ids - result.required.keys() - result.broken_titles.keys()
        if not wanted:
            return
        future = background_read(workshop_titles, sorted(wanted))

        def finish():
            if self.app_closing or self.current_result is not result:
                return
            if not future.done():
                self.after(100, finish)
                return
            titles = future.result()
            if any(titles.values()):
                result.broken_titles.update(titles)
                self.set_mod_rows([
                    (state, source, f"{item}  {titles[item]}", item)
                    if state == "Needs re-subscribe" and titles.get(item) else (state, source, label, item)
                    for state, source, label, item in self.current_rows
                ])
        self.after(100, finish)

    def always_enable_selected(self, selected: set[str] | None = None, action: str = "Enable / pin") -> None:
        selected = set(selected) if selected is not None else self.selected_item_ids()
        if not selected:
            messagebox.showinfo("Select mods", "Select one or more mods in the table first.")
            return
        if self.current_result:
            blocked = selected & set(self.current_result.dlc_exclusions)
            selected.difference_update(blocked)
            if blocked:
                self.progress("DLC-excluded mods stay skipped. Uncheck their Skip DLC option before enabling them.")
            if not selected:
                messagebox.showinfo("DLC excluded", "Uncheck the corresponding Skip DLC option before enabling this mod. Saved pins are remembered.")
                return
        if self.exclude_cosmetics.get():
            cosmetic_selected = selected & cached_cosmetic_ids()
            selected.difference_update(cosmetic_selected)
            if cosmetic_selected:
                self.progress(
                    f"Skipped {len(cosmetic_selected)} cosmetic mod(s) because Cosmetics exclusion is enabled."
                )
            if not selected:
                messagebox.showinfo(
                    "Cosmetics excluded",
                    "Turn off Exclude Cosmetics pack before marking cosmetic mods as Always Enabled.",
                )
                return
        self.change_mod_overrides(selected, "pinned", action)

    def selected_choice_ids(self, *, pack: bool) -> set[str]:
        """Selected mods, only the pack ones or only the extras."""
        result = self.current_result
        if not result:
            return set()
        ids = self.selected_item_ids()
        in_pack = ids & set(result.required)
        return in_pack if pack else ids - in_pack - set(result.dlc_exclusions)

    def disable_selected(self) -> None:
        """Right-click > Disable: the pack mod stays in Progression but does not load, even after a reset."""
        selected = self.selected_choice_ids(pack=True) or self.selected_item_ids()
        if not selected:
            messagebox.showinfo("Select mods", "Select one or more mods in the table first.")
            return
        self.change_mod_overrides(selected, "disabled", "Disable")

    def enable_selected(self) -> None:
        selected = self.selected_choice_ids(pack=True) & load_disabled_ids()
        if selected:
            self.change_mod_overrides(selected, "default", "Enable")

    def pin_selected(self) -> None:
        """Right-click > Pin to always include: an extra mod that keeps loading after Reset to Progression."""
        selected = self.selected_choice_ids(pack=False)
        if selected:
            self.always_enable_selected(selected, action="Pin to always include")

    def unpin_selected(self) -> None:
        selected = self.selected_choice_ids(pack=False) & load_always_enabled_ids()
        if selected:
            self.change_mod_overrides(selected, "default", "Unpin")

    def moved_mod_count(self) -> int:
        result = self.current_result
        return len(result.moved_active_ids | result.moved_inactive_ids) if result else 0

    def reset_pack_tooltip(self) -> str:
        moved = self.moved_mod_count()
        if not moved:
            return ("Active Mods match Progression.\nMods you move between Active and Inactive can be put back here. "
                    "Pins and Right-click > Disable are kept.")
        return (f"Put {moved:,} moved mod{'s' if moved != 1 else ''} back where Progression has them.\n"
                "Mods you pinned to always include, and mods you disabled, stay as they are. Ctrl+Z undoes it.")

    def update_reset_pack_button(self) -> None:
        """Reset to Progression shows only while some mods are moved, so it never sits there doing nothing."""
        if not hasattr(self, "reset_pack_button"):
            return
        moved = bool(self.moved_mod_count())
        self.reset_pack_button.configure(state="normal" if moved and not self._busy else "disabled")
        shown = bool(self.reset_pack_button.winfo_manager())
        if moved != shown:
            if moved:
                self.reset_pack_button.pack(side="left", padx=(10, 0), after=self.reset_pack_anchor)
            else:
                self.reset_pack_button.pack_forget()
            self.list_chip_layout.pop("active", None)
            self.layout_list_chips("active")

    def reset_to_progression(self) -> None:
        """Put moved mods back where Progression has them. Pins and disables stay."""
        try:
            choices = load_mod_choices()
        except OSError as exc:
            self.progress(f"Could not read saved mod choices: {exc}")
            return
        moved = choices["active"] | choices["inactive"]
        if not moved:
            self.progress("Active Mods already match Progression and your pins and disables.")
            return
        if self.change_mod_overrides(moved, "default", "Reset to Progression"):
            self.progress(f"Reset to Progression: moved {len(moved)} mod(s) back. Pins and disables were kept. Ctrl+Z undoes this.")

    def show_import_list_menu(self) -> None:
        """Bottom bar > Import list...: a small menu under the button with From save and From export file."""
        button = self.import_list_button
        try:
            self.import_list_menu.tk_popup(button.winfo_rootx(), button.winfo_rooty() + button.winfo_height())
        finally:
            self.import_list_menu.grab_release()

    def import_list_ready(self, title: str) -> tuple[ScanResult, dict[str, set[str]]] | None:
        """The scan result and saved mod choices an import works from, or None (and a message) when it can't start."""
        if self._busy:
            self.progress("Wait for the current operation before importing a mod list.")
            return None
        result = self.current_result
        if not result:
            messagebox.showinfo("Scan first", "Wait for the mod lists to load, then try again.", parent=self)
            return None
        try:
            return result, load_mod_choices()
        except (OSError, ValueError) as exc:
            self.progress(f"{title}: {exc}")
            messagebox.showerror(title, user_error_message(exc), parent=self)
            return None

    def load_list_from_save(self) -> None:
        """Import list... > From save: pick a save in the launcher's save picker, review the changes, then
        Active Mods hold the mods that save was played with. Pack mods it didn't use move to Inactive, extras it
        used move to Active, and mods it used that you don't have can be subscribed. One Ctrl+Z undoes it."""
        title = "Import list from save"
        ready = self.import_list_ready(title)
        if not ready:
            return
        result, choices = ready
        folder = rimworld_saves_folder(Path(self.mods_config_path.get().strip() or result.mods_config_path))
        game_version = result.game_version or ""
        counts = {}
        def differences(mods):
            # Autosaves from one colony often have identical lists.
            key = mods.package_ids, tuple(sorted(mods.steam_ids.items()))
            if key not in counts:
                counts[key] = plan_save_mod_list(result, mods, choices, include_dlc_notes=False).change_count
            return counts[key]

        picker = SavePickerDialog(self, folder, background_read(list_saves, folder), differences, game_version)
        self.wait_window(picker)
        if not picker.result:
            return
        path = picker.result
        try:
            save = read_save_mod_list(path)
        except (OSError, ValueError) as exc:
            self.progress(f"{title}: {exc}")
            messagebox.showerror(title, user_error_message(exc), parent=self)
            return
        self.apply_imported_list(result, save, choices, path.stem, title, "save", game_version)

    def load_list_from_export(self) -> None:
        """Import list... > From export file: open a file from Export list, review the changes the same way
        as a save, then Active Mods hold the mods in that file."""
        title = "Import list from export file"
        ready = self.import_list_ready(title)
        if not ready:
            return
        result, choices = ready
        folder = mod_lists_folder()
        chosen = filedialog.askopenfilename(
            parent=self, title=title, initialdir=str(folder) if folder.is_dir() else None,
            filetypes=[("Mod list", "*.json"), ("All files", "*.*")])
        if not chosen:
            return
        path = Path(chosen)
        try:
            mods = read_mod_list_export(path)
        except (OSError, ValueError) as exc:
            self.progress(f"{title}: {exc}")
            messagebox.showerror(title, user_error_message(exc), parent=self)
            return
        self.apply_imported_list(result, mods, choices, path.stem, title, "list", result.game_version or "")

    def apply_imported_list(self, result: ScanResult, mods: SaveModList, choices: dict[str, set[str]], name: str,
                            title: str, source: str, game_version: str) -> None:
        """Plan the soft list moves, show the review, then make them (and subscribe) as one Ctrl+Z step."""
        plan = plan_save_mod_list(result, mods, choices)
        self.save_mod_titles.update(plan.to_subscribe)

        def plural(count: int, word: str = "mod") -> str:
            return f"{count:,} {word}{'s' if count != 1 else ''}"

        if not plan.targets and not plan.to_subscribe:
            # Nothing to change: say so in the status line instead of a popup.
            message = f"Active Mods already match {name}."
            if plan.not_found:
                message += f" {plural(len(plan.not_found))} it used can't be found: {', '.join(plan.not_found[:6])}" + (
                    f" and {len(plan.not_found) - 6} more" if len(plan.not_found) > 6 else "") + "."
            self.progress(f"{title}: {message}")
            return

        review = SaveReviewDialog(self, name, plan, choices, save_version=mods.game_version, game_version=game_version,
                                  title=title, source=source)
        self.wait_window(review)
        if review.result is None:
            return
        targets, subscribe = review.result
        targets = dict(targets)
        targets.update(dict.fromkeys(subscribe, "active"))
        if not targets:
            return
        if not self.change_mod_overrides(targets, None, f"Load list from {name}"):
            return
        moved_on = sum(1 for item_id in targets if item_id in plan.turn_on)
        moved_off = sum(1 for item_id in targets if item_id in plan.turn_off)
        replaced = sum(1 for item_id in plan.overridden if item_id in targets)
        skipped = len(plan.turn_on) + len(plan.turn_off) + len(plan.to_subscribe) - moved_on - moved_off - len(subscribe)
        summary = (f"Loaded the mod list from {name}: {plural(moved_on)} moved to Active, "
                   f"{plural(moved_off)} moved to Inactive")
        if replaced:
            summary += f", {replaced} pin(s) or disable(s) replaced"
        if skipped:
            summary += f", {plural(skipped, 'change')} skipped"
        self.progress(summary + ". Ctrl+Z undoes this.")
        if subscribe:
            self.run_steam_subscription("subscribe", subscribe)

    def reset_selected(self) -> None:
        selected = self.selected_item_ids()
        if not selected:
            messagebox.showinfo("Select mods", "Select one or more mods in the table first.")
            return
        self.change_mod_overrides(selected, "default", "Use pack default")

    def mod_change_name(self, item_id: str) -> str:
        if self.current_result:
            name = self.current_result.display_mod_name(item_id)
            if not name.startswith('Unknown local mod') and not name.startswith('Workshop mod '):
                return name
            return getattr(self, "save_mod_titles", {}).get(item_id) or name
        return getattr(self, "save_mod_titles", {}).get(item_id) or item_id

    def refresh_mod_overrides(self) -> None:
        if self.current_result:
            choices = load_mod_choices()
            result = self.current_result
            result.always_enabled_ids, result.disabled_ids = effective_mod_choices(choices)
            result.moved_active_ids, result.moved_inactive_ids = choices["active"], choices["inactive"]
            self.render_result(result)

    def change_mod_overrides(self, selected: set[str] | dict[str, str], mode: str | None, action: str, *, allow_busy=False) -> bool:
        """Save one choice for each selected mod: a single mode for a set, or item ID -> mode for a dict.

        All of it is one history entry, so one Ctrl+Z undoes it."""
        if self._busy and not allow_busy:
            self.progress("Wait for the current operation before changing mods.")
            return False
        labels = MOD_CHOICE_LABELS
        targets = dict(selected) if isinstance(selected, dict) else dict.fromkeys(selected, mode)
        try:
            choices = load_mod_choices()
            changes = []
            unchanged = []
            for item_id in sorted(targets, key=mod_item_sort_key):
                after = targets[item_id]
                before = mod_override(item_id, choices)
                name = self.mod_change_name(item_id)
                if before == after:
                    unchanged.append(f"Manual: {name} ({item_id}) — already {labels[after]} [{action}].")
                    continue
                changes.append({"item_id": item_id, "name": name, "before": before, "after": after})
                set_mod_choice(choices, item_id, after)
            self.progress_batch(unchanged)
            if not changes: return True
            event = {"id": str(time.time_ns()), "time": _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                     "kind": "mods", "action": action, "mods": changes}
            commit_mod_choices(choices, event)
            self.progress_batch([
                f"Manual: {change['name']} ({change['item_id']}) — {labels[change['before']]} → {labels[change['after']]} [{action}]."
                for change in changes
            ])
            self.refresh_mod_overrides()
            return True
        except (OSError, ValueError) as exc:
            self.progress(f"Could not save manual mod change: {exc}")
            messagebox.showerror("Mod change was not saved", user_error_message(exc))
            return False

    def undo_shortcut(self, _event=None):
        if isinstance(self.focus_get(), (ttk.Entry, tk.Entry, tk.Text)):
            return None
        self.undo_last_mod_change()
        return "break"

    def undo_last_mod_change(self) -> None:
        if self._busy: return
        labels = MOD_CHOICE_LABELS
        try:
            event = latest_undoable_change()
            if not event: return
            choices = load_mod_choices()
            if any(mod_override(change["item_id"], choices) != change["after"] for change in event["mods"]):
                self.progress("Undo skipped: saved choices changed since that action; nothing was overwritten.")
                return
            for change in event["mods"]:
                set_mod_choice(choices, change["item_id"], change["before"])
            undo = {"id": str(time.time_ns()), "time": _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                    "kind": "undo", "target": event["id"], "action": "Undo " + event["action"], "mods": event["mods"]}
            commit_mod_choices(choices, undo)
            self.progress_batch([
                f"Undo: {change['name']} ({change['item_id']}) — {labels[change['after']]} → {labels[change['before']]}."
                for change in event["mods"]
            ])
            self.refresh_mod_overrides()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.progress(f"Undo failed: {exc}")
            messagebox.showerror("Could not undo mod change", user_error_message(exc))

    def download_missing(self) -> None:
        result = self.current_result
        if not result:
            messagebox.showinfo("Scan first", "Run a scan before downloading missing mods.")
            return
        targets = download_target_ids(result)
        if not targets:
            messagebox.showinfo("Nothing to download", "All required mods are already loadable.")
            return
        if not self.steam_actions_open():
            self.progress("Wait for the current launcher operation to finish.")
            return
        if not messagebox.askyesno(
            "Download missing mods",
            f"Ask SteamCMD to download or validate {len(targets)} item(s) into RimWorld's local Mods folder? "
            "Progression Launcher will link SteamCMD's RimWorld content folder to the Local Mods path first.",
        ):
            return
        self.queue_steam_job("download", targets)

    def download_missing_now(self) -> None:
        """From the Steam queue: SteamCMD downloads every mod still missing when this batch starts."""
        result = self.current_result
        if not result or not download_target_ids(result):
            return
        steamcmd = on_ui(self, self.steamcmd_path.get).strip()
        old_env = os.environ.get("STEAMCMD")
        try:
            if steamcmd:
                os.environ["STEAMCMD"] = steamcmd
            snapshot = dict(load_collection_cache())
            snapshot.update(result.required)
            fresh_result = self.download_with_unavailable_review(result, snapshot)
            sort_result = get_or_build_sort_result(fresh_result, self.progress)
            if on_ui(self, self.auto_activate_after_download.get):
                if fresh_result.missing_ids:
                    self.progress(f"Auto-activate skipped: {len(fresh_result.missing_ids)} mods are still missing.")
                elif fresh_result.unregistered_ids:
                    self.progress(
                        f"Auto-activate skipped: {len(fresh_result.unregistered_ids)} mods still need SteamCMD local download."
                    )
                else:
                    write_mods_config(fresh_result, self.progress, sort_result)
            self.after(0, lambda: self.render_result(fresh_result, sort_result))
        except SetupCancelled as exc:
            self.progress(str(exc))
        except (RuntimeError, OSError) as exc:
            self.progress(f"Download failed: {exc}")
            self.steam_failures.append(f"Download Local Copy: {exc}")
        finally:
            if old_env is None:
                os.environ.pop("STEAMCMD", None)
            else:
                os.environ["STEAMCMD"] = old_env

    def active_list_entries(self, result: ScanResult, sort_result: SortResult) -> list[tuple[str, str, str]]:
        """The Active list in load order as (package ID, Workshop ID or "", name), DLC included."""
        package_to_item: dict[str, str] = {}
        for item_id in active_mod_item_ids(result):
            package_id = result.installed_package_ids.get(item_id, "").lower()
            if package_id and package_id not in package_to_item:
                package_to_item[package_id] = item_id
        entries: list[tuple[str, str, str]] = []
        for package_id in sort_result.package_ids:
            package_id = package_id.lower()
            if package_id.endswith(STEAM_PACKAGE_POSTFIX):
                package_id = package_id[: -len(STEAM_PACKAGE_POSTFIX)]
            item_id = package_to_item.get(package_id, "")
            name = self.mod_change_name(item_id) if item_id else LUDEON_TITLES.get(package_id, package_id)
            entries.append((package_id, item_id if item_id.isdigit() else "", name))
        return entries

    def export_current_list(self) -> None:
        """Bottom bar > Export list: write the Active list to a file (by default in the launcher's Mod lists
        folder) that Import list... > From export file can load back. ModsConfig.xml isn't touched."""
        title = "Export list"
        result = self.current_result
        if not result or self._busy:
            if not result:
                messagebox.showinfo("Scan first", "Wait for the mod lists to load, then try again.", parent=self)
            return
        folder = mod_lists_folder()
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        chosen = filedialog.asksaveasfilename(
            parent=self, title=title, initialdir=str(folder) if folder.is_dir() else None,
            initialfile=f"Mod list {_dt.date.today():%Y-%m-%d}.json", defaultextension=".json",
            filetypes=[("Mod list", "*.json"), ("All files", "*.*")])
        if not chosen:
            return
        path = Path(chosen)
        try:
            sort_result = (self.current_sort_result if self.current_sort_result is not None
                           else get_or_build_sort_result(result, self.progress))
            entries = self.active_list_entries(result, sort_result)
            write_mod_list_export(path, entries, result.game_version or "")
        except (RuntimeError, OSError, ValueError) as exc:
            self.progress(f"{title} failed: {exc}")
            messagebox.showerror(title, user_error_message(exc), parent=self)
            return
        count = sum(1 for package_id, _steam, _name in entries if not package_id.startswith("ludeon.rimworld"))
        self.progress(f"Saved the Active list ({count:,} mods) to {path}. Import list... > From export file loads it back.")

    def save_mod_list(self) -> None:
        self.write_config()

    def write_config(self) -> None:
        if self._busy or not self.update_pending_badge():
            return
        result, sort_result = self.current_result, self.current_sort_result
        revision = self.scan_revision
        cosmetics = self.exclude_cosmetics.get()
        dlcs = self.selected_excluded_dlcs()
        paths = tuple(Path(v.get().strip()) for v in (self.workshop_path, self.local_mods_path, self.mods_config_path))

        def worker() -> None:
            try:
                if paths != (result.workshop_path, result.local_mods_path, result.mods_config_path):
                    raise RuntimeError("File locations changed. Refresh your mod lists before saving.")
                # Recheck local state without fetching or applying pending pack updates.
                fresh = scan_with_required(result.scan_items, *paths, self.progress, exclude_cosmetics=cosmetics,
                                           excluded_dlcs=dlcs, defer_titles=True)
                fresh.homebrew_titles = result.homebrew_titles
                fresh.homebrew_removed = result.homebrew_removed
                fresh.pack_name = result.pack_name
                checked = get_or_build_sort_result(fresh, self.progress)
                if self.app_closing:
                    return
                if revision != self.scan_revision:
                    raise RuntimeError("File locations or filters changed. Refresh your mod lists before saving.")
                if (checked.package_ids != sort_result.package_ids or fresh.mod_sources != result.mod_sources
                        or fresh.unregistered_ids != result.unregistered_ids or fresh.missing_ids != result.missing_ids):
                    self.after(0, lambda: self.render_result(fresh, checked))
                    raise RuntimeError("Your installed mods or load order changed. Review the refreshed lists and save again.")
                if fresh.unregistered_ids:
                    raise RuntimeError(
                        f"{len(result.unregistered_ids)} mods are present only as non-loadable Workshop folders. "
                        "Click Download Local Copy by Missing Mods so SteamCMD installs them into the Local Mods folder, then activate again."
                    )
                path = write_mods_config(fresh, self.progress, checked)
                self.progress(f"Saved the Active list to {path}")
            except (RuntimeError, OSError) as exc:
                self.progress(f"Write failed: {exc}")
                error = user_error_message(exc)
                self.after(0, lambda: messagebox.showerror("Write failed", error))

        self.run_busy_worker("Writing mod config...", worker)
