"""Rendering scan results into rows, folder watching, pins/disables/resets, Load list from save, undo, sort, save/write ModsConfig."""
from __future__ import annotations

import datetime as _dt
import os
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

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
from .saves import plan_save_mod_list, read_save_mod_list, rimworld_saves_folder
from .scanning import extra_mod_label, scan_with_required
from .steamcmd import SetupCancelled, download_target_ids
from .mods_config import write_mods_config
from .sorting import (
    active_mod_item_ids,
    build_vanilla_sorted_active_list,
    get_or_build_sort_result,
    save_cached_sort_result,
)
from .widgets import background_read, mod_folder_snapshot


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
        if self.folder_read is None and not self._busy and self.watched_result is not None:
            paths = self.watched_mod_folders()
            self.folder_read = (paths, self.watched_result, background_read(mod_folder_snapshot, paths))
        if self.folder_read is not None:
            paths, result, future = self.folder_read
            if not future.done():
                self.after(50, self.watch_mod_folders)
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
            self.after(FOLDER_WATCH_INTERVAL_MS, self.watch_mod_folders)

    def load_installed_on_startup(self) -> None:
        workshop = Path(self.workshop_path.get().strip())
        local_mods = Path(self.local_mods_path.get().strip())
        config = Path(self.mods_config_path.get())
        exclude_cosmetics = self.exclude_cosmetics.get()
        excluded_dlcs = self.selected_excluded_dlcs()

        def worker() -> None:
            try:
                packs = load_homebrew_packs()
                required, removed = compose_pack(load_collection_cache(), packs)
                if not required:
                    self.after(0, self.library_summary.set, "Look for Progression updates to load your mods")
                    self.after(0, self.apply_mod_filters)
                    return
                result = scan_with_required(required, workshop, local_mods, config, self.progress, exclude_cosmetics=exclude_cosmetics, excluded_dlcs=excluded_dlcs)
                annotate_homebrew(result, removed, packs)
                sort_result = get_or_build_sort_result(result, self.progress)
                self.current_result = result
                self.after(0, lambda: self.render_result(result, sort_result))
                self.progress("Loaded installed mods from the saved pack list. Look for Progression updates checks the live collections.")
            except (RuntimeError, OSError) as exc:
                self.progress(f"Could not load installed mods: {exc}")
                self.after(0, self.library_summary.set, "Library unavailable · Check Settings › File Locations")
                self.after(0, self.apply_mod_filters)

        self.run_busy_worker("Checking installed mods...", worker)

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

        ludeon_titles = {
            "ludeon.rimworld": "RimWorld",
            "ludeon.rimworld.royalty": "Royalty",
            "ludeon.rimworld.ideology": "Ideology",
            "ludeon.rimworld.biotech": "Biotech",
            "ludeon.rimworld.anomaly": "Anomaly",
            "ludeon.rimworld.odyssey": "Odyssey",
        }
        rows: list[ModRow] = []
        for position, package_id in enumerate(sort_result.package_ids, start=1):
            package_id = package_id.lower()
            item_id = package_to_item.get(package_id)
            if item_id:
                item = result.required.get(item_id)
                if item and item.title:
                    title = item.title
                else:
                    metadata = result.metadata_for_display(item_id)
                    title = metadata.name if metadata else package_id
                if item_id in result.local_steamcmd_ids or not item_id.isdigit():
                    source = "Local"
                elif item:
                    source = item.collection
                else:
                    source = "Workshop"
                label = f"{item_id}  {title}  [{package_id}]"
            else:
                source = "Game"
                title = ludeon_titles.get(package_id, package_id)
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
        if self.download_tracker is None:
            self.download_marks = {}  # The fresh scan shows what arrived.
        result.always_enabled_ids.difference_update(result.dlc_exclusions)
        result.disabled_ids.update(result.dlc_exclusions)
        # Reflect explicit pin/disable changes immediately, including missing rows.
        enabled = set(result.required_order) - (result.disabled_ids - result.always_enabled_ids)
        result.missing_ids = [item for item in result.required_order if item in enabled and item not in result.installed_ids]
        ready = set(result.ready_ids)
        result.unregistered_ids = [item for item in result.required_order if item in enabled and item in result.installed_ids and item not in ready]
        sort_result = sort_result or get_or_build_sort_result(result, self.progress)
        self.current_sort_result = sort_result
        if self.watched_result is not result:
            self.watched_result = result
            self.folder_snapshot = result.folder_snapshot
            self.folder_change_seen = None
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
            label = f"{item_id}  {item.title}" if item and item.title else extra_mod_label(result, item_id)
            reason = ", ".join(DLC_PACKAGES[dlc] for dlc in dlcs)
            source = item.collection if item else "Local" if not item_id.isdigit() else "Workshop"
            rows.append(("DLC excluded", source, f"{label} — requires {reason} (directly or through a dependency)", item_id))
        # Retired uploads that a current edition (or ReGrowth 2) supplies are not listed:
        # the lists show only what is in the pack now, and the edition itself is listed.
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
            if item_id in result.dlc_exclusions or item_id in result.replaced_items:
                continue
            if item_id in result.moved_active_ids:
                state = "Moved Active"
            elif item_id in result.always_enabled_ids:
                state = "Always Enabled"
            elif item_id in result.disabled_ids:
                state = "Always Disabled"
            else:
                state = "Disabled"
            source = "Local" if item_id in result.local_steamcmd_ids or not item_id.isdigit() else "Workshop"
            label = extra_mod_label(result, item_id)
            rows.append((state, source, label, item_id))
        # Subscribed mods outside the pack that Steam left empty: listed so you can re-subscribe.
        for item_id in sorted(result.broken_subscription_ids - set(result.required) - set(result.dlc_excluded_items)
                              - set(result.replaced_items) - result.installed_ids, key=mod_item_sort_key):
            title = result.broken_titles.get(item_id) or "Workshop mod"
            rows.append(("Needs re-subscribe", "Workshop", f"{item_id}  {title}", item_id))
        for item_id in result.ready_ids:
            item = result.required[item_id]
            source = "Local" if item_id in result.local_steamcmd_ids or not item_id.isdigit() else item.collection
            if item_id in result.always_enabled_ids:
                state = "Always Enabled"
            elif item_id in result.moved_inactive_ids and item_id in result.disabled_ids:
                state = "Moved Inactive"
            elif item_id in result.disabled_ids:
                state = "Always Disabled"
            else:
                state = "Enabled"
            rows.append((state, source, f"{item_id}  {item.title}", item_id))
        self.load_order_rows = self.build_load_order_rows(result, sort_result)
        self.set_mod_rows(rows)
        self.update_reset_pack_button()
        self.update_pending_badge()
        self.refresh_pack_update_state()
        self.update_play_status()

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
        """Selected mods (editions for retired uploads), only the pack ones or only the extras."""
        result = self.current_result
        if not result:
            return set()
        ids = {result.replaced_items.get(item_id, item_id) for item_id in self.selected_item_ids()}
        in_pack = ids & set(result.required)
        return in_pack if pack else ids - in_pack - set(result.dlc_exclusions) - set(result.replaced_items)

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

    def load_list_from_save(self) -> None:
        """Bottom bar > Load list from save: pick a .rws save, then Active Mods hold exactly the mods
        that save was played with. Pack mods it didn't use move to Inactive, extras it used move to
        Active, and mods it used that you don't have can be subscribed. One Ctrl+Z undoes it."""
        if self._busy:
            self.progress("Wait for the current operation before loading a list from a save.")
            return
        result = self.current_result
        if not result:
            messagebox.showinfo("Scan first", "Wait for the mod lists to load, then try again.", parent=self)
            return
        saves = rimworld_saves_folder(Path(self.mods_config_path.get().strip() or result.mods_config_path))
        chosen = filedialog.askopenfilename(
            parent=self, title="Load list from save",
            initialdir=str(saves if saves.is_dir() else Path.home()),
            filetypes=[("RimWorld saves", "*.rws"), ("All files", "*.*")],
        )
        if not chosen:
            return
        path = Path(chosen)
        try:
            save = read_save_mod_list(path)
            choices = load_mod_choices()
        except (OSError, ValueError) as exc:
            self.progress(f"Load list from save: {exc}")
            messagebox.showerror("Load list from save", str(exc), parent=self)
            return
        plan = plan_save_mod_list(result, save, choices)
        self.save_mod_titles.update(plan.to_subscribe)
        name = path.stem

        def names(item_ids, limit=6) -> str:
            shown = [self.mod_change_name(item_id) for item_id in list(item_ids)[:limit]]
            more = len(item_ids) - len(shown)
            return ", ".join(shown) + (f" and {more} more" if more > 0 else "")

        def plural(count: int, word: str = "mod") -> str:
            return f"{count:,} {word}{'s' if count != 1 else ''}"

        notes: list[str] = []
        if plan.dlc_skipped:
            notes.append(f"Skipped by your Skip DLC settings: {names(plan.dlc_skipped)}.")
        if plan.dlc_added:
            notes.append(f"The save used {', '.join(plan.dlc_added)}, which you skip. Turn it back on in Settings if you need it.")
        if plan.dlc_unused:
            notes.append(f"The save didn't use {', '.join(plan.dlc_unused)}. The launcher still loads it unless you skip it in Settings.")
        if plan.not_found:
            notes.append(f"Not installed and not from the Workshop: {', '.join(plan.not_found[:6])}"
                         + (f" and {len(plan.not_found) - 6} more" if len(plan.not_found) > 6 else "") + ".")
        if not plan.targets and not plan.to_subscribe:
            message = f"Active Mods already match {name}."
            self.progress(f"Load list from save: {message}")
            messagebox.showinfo("Load list from save", "\n\n".join([message, *notes]), parent=self)
            return

        lines = [f"Make Active Mods match the {plural(plan.active_count + len(plan.to_subscribe))} {name} was saved with?"]
        if plan.turn_on:
            lines.append(f"Move to Active: {plural(len(plan.turn_on))} ({names(plan.turn_on)})")
        if plan.turn_off:
            lines.append(f"Move to Inactive: {plural(len(plan.turn_off))} ({names(plan.turn_off)})")
        if plan.overridden:
            lines.append(f"This changes {plural(len(plan.overridden))} you pinned or disabled: {names(plan.overridden)}.")
        if plan.to_subscribe:
            lines.append(f"Not installed: {plural(len(plan.to_subscribe))}. You can choose to subscribe on Steam next.")
        lines += notes
        lines.append("The launcher sorts the load order as usual. Ctrl+Z or Reset to Progression puts your list back.")
        if not messagebox.askyesno("Load list from save", "\n\n".join(lines), parent=self):
            return

        subscribe: list[str] = []
        if plan.to_subscribe:
            ids = list(plan.to_subscribe)
            if messagebox.askyesno(
                "Subscribe on Steam",
                f"{name} also used {plural(len(ids))} you don't have: {names(ids, 8)}.\n\n"
                "Subscribe to them on Steam? They join Active Mods once Steam has downloaded them.",
                parent=self,
            ):
                subscribe = ids
        targets = dict(plan.targets)
        targets.update(dict.fromkeys(subscribe, "active"))
        if targets and not self.change_mod_overrides(targets, None, f"Load list from {name}"):
            return
        summary = (f"Loaded the mod list from {name}: {plural(len(plan.turn_on))} moved to Active, "
                   f"{plural(len(plan.turn_off))} moved to Inactive")
        if plan.overridden:
            summary += f", {len(plan.overridden)} pin(s) or disable(s) replaced"
        self.progress(summary + ". Ctrl+Z undoes this.")
        for note in notes:
            self.progress(f"Load list from save: {note}")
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
            item = self.current_result.required.get(item_id) or self.current_result.dlc_excluded_items.get(item_id)
            if item and item.title: return item.title
            metadata = self.current_result.metadata_for_display(item_id)
            if metadata and metadata.name: return metadata.name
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
            for item_id in sorted(targets, key=mod_item_sort_key):
                after = targets[item_id]
                before = mod_override(item_id, choices)
                name = self.mod_change_name(item_id)
                if before == after:
                    self.progress(f"Manual: {name} ({item_id}) — already {labels[after]} [{action}].")
                    continue
                changes.append({"item_id": item_id, "name": name, "before": before, "after": after})
                set_mod_choice(choices, item_id, after)
            if not changes: return True
            event = {"id": str(time.time_ns()), "time": _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                     "kind": "mods", "action": action, "mods": changes}
            commit_mod_choices(choices, event)
            for change in changes:
                self.progress(f"Manual: {change['name']} ({change['item_id']}) — {labels[change['before']]} → {labels[change['after']]} [{action}].")
            self.refresh_mod_overrides()
            return True
        except (OSError, ValueError) as exc:
            self.progress(f"Could not save manual mod change: {exc}")
            messagebox.showerror("Mod change was not saved", str(exc))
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
            for change in event["mods"]:
                self.progress(f"Undo: {change['name']} ({change['item_id']}) — {labels[change['after']]} → {labels[change['before']] }.")
            self.refresh_mod_overrides()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.progress(f"Undo failed: {exc}")
            messagebox.showerror("Could not undo mod change", str(exc))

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
        steamcmd = self.steamcmd_path.get().strip()
        old_env = os.environ.get("STEAMCMD")
        try:
            if steamcmd:
                os.environ["STEAMCMD"] = steamcmd
            snapshot = dict(load_collection_cache())
            snapshot.update(result.required)
            fresh_result = self.download_with_unavailable_review(result, snapshot)
            sort_result = get_or_build_sort_result(fresh_result, self.progress)
            if self.auto_activate_after_download.get():
                if fresh_result.missing_ids:
                    self.progress(f"Auto-activate skipped: {len(fresh_result.missing_ids)} mods are still missing.")
                elif fresh_result.unregistered_ids:
                    self.progress(
                        f"Auto-activate skipped: {len(fresh_result.unregistered_ids)} mods still need SteamCMD local download."
                    )
                else:
                    write_mods_config(fresh_result, self.progress, sort_result)
            self.current_result = fresh_result
            self.current_sort_result = sort_result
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

    def sort_mod_list(self) -> None:
        """Sort the Active list again from scratch. It does not write ModsConfig.xml; Save does."""
        result = self.current_result
        if not result or self._busy:
            return

        def worker() -> None:
            try:
                before = self.current_sort_result.package_ids if self.current_sort_result else None
                sort_result = build_vanilla_sorted_active_list(result)
                save_cached_sort_result(result, sort_result)
                moved = "the order did not change" if before == sort_result.package_ids else "the order changed"
                self.progress(f"Sorted {len(sort_result.package_ids)} active mods by dependencies and load rules; {moved}. Save writes it to ModsConfig.xml.")
                if result is self.current_result:
                    self.current_sort_result = sort_result
                    self.after(0, lambda: self.render_result(result, sort_result))
            except (RuntimeError, OSError, ValueError) as exc:
                self.progress(f"Sort failed: {exc}")
                error = str(exc)
                self.after(0, lambda: messagebox.showerror("Sort failed", error))

        self.run_busy_worker("Sorting load order...", worker)

    def save_mod_list(self) -> None:
        self.write_config()

    def write_config(self) -> None:
        result = self.current_result
        if not result:
            messagebox.showinfo("Scan first", "Run a scan before writing ModsConfig.xml.")
            return
        if result.missing_ids:
            proceed = messagebox.askyesno(
                "Missing mods",
                f"{len(result.missing_ids)} required mods are missing. Write a config using only installed required mods?",
            )
            if not proceed:
                return

        def worker() -> None:
            try:
                if result.unregistered_ids:
                    raise RuntimeError(
                        f"{len(result.unregistered_ids)} mods are present only as non-loadable Workshop folders. "
                        "Click Download Local Copy by Missing Mods so SteamCMD installs them into the Local Mods folder, then activate again."
                    )
                sort_result = (
                    self.current_sort_result
                    if result is self.current_result and self.current_sort_result is not None
                    else get_or_build_sort_result(result, self.progress)
                )
                path = write_mods_config(result, self.progress, sort_result)
                self.after(0, lambda: self.render_result(result, sort_result))
                self.after(0, lambda: messagebox.showinfo("Mod list saved", f"Saved the Active list to {path}"))
            except (RuntimeError, OSError) as exc:
                self.progress(f"Write failed: {exc}")
                error = str(exc)
                self.after(0, lambda: messagebox.showerror("Write failed", error))

        self.run_busy_worker("Writing mod config...", worker)
