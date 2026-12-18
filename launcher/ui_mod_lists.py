"""Filling the Active/Inactive/Missing lists, filter chips, search and selection."""
from __future__ import annotations

import re
import tkinter as tk
from tkinter import ttk

from .models import ModRow, ScanResult
from .config import DLC_PACKAGES, DLC_REQUIREMENT_CORRECTIONS
from .mods_config import installed_expansions
from .scanning import dependencies_for_version
from .theme import Rim, rim_shape_image
from .mod_state import fuzzy_mod_matches, mod_source
from .widgets import HoverTooltip, LibraryEntry
from .mod_list_view import ModListView


class ModListsMixin:
    def set_mod_rows(self, rows: list[ModRow]) -> None:
        self.current_rows = rows
        self.index_mod_library()
        self.update_missing_section()
        self.update_missing_download_button()
        self.fit_missing_list()
        self.apply_mod_filters(refresh_details=True)

    @staticmethod
    def mod_row_name(row) -> str:
        label, item_id = row[2], row[3]
        if item_id and label.startswith(item_id):
            label = label[len(item_id):].strip()
        label = re.sub(r"\s+\[[^\]]+\]$", "", label)
        return label.split(" — requires ")[0].strip() or item_id or "Unnamed mod"

    def index_mod_library(self) -> None:
        """Build display and search data once per scan or override change."""
        by_item = {row[3]: row for row in self.current_rows if row[3]}
        active_ids = {row[3] for row in self.load_order_rows if row[3]}
        active_rows = [(row, by_item.get(row[3])) for row in self.load_order_rows]
        result = self.current_result
        # Count the pack's entries, including DLC exclusions, against the actual load order.
        pack_ids = (set(result.required) | set(result.dlc_excluded_items)) if result else set()
        pack_unloaded = len(pack_ids - active_ids)
        suppress_pack_issues = pack_unloaded <= 100
        installed = result.installed_ids if result else set()
        active_packages = {package.lower() for package in self.current_sort_result.package_ids} if result and self.current_sort_result else set()
        unregistered = set(result.unregistered_ids) if result else set()
        package_items = {package.lower(): item for item, package in result.installed_package_ids.items()
                         if package and item not in unregistered} if result else {}
        available_packages = set(package_items) | {"ludeon.rimworld"} | (set(installed_expansions(result.local_mods_path)) if result else set())
        available_packages.update(package for package in active_packages if package.startswith('ludeon.rimworld'))
        issues_by_item = {}
        if result:
            for item_id in result.item_paths:
                metadata = result.metadata_for_display(item_id)
                if not metadata:
                    continue
                dependencies = dependencies_for_version(metadata, result.game_version)
                if metadata.package_id in DLC_REQUIREMENT_CORRECTIONS:
                    dependencies.add(DLC_REQUIREMENT_CORRECTIONS[metadata.package_id][1])
                issues = []
                for package in sorted(dependencies):
                    package = package.lower()
                    if package == metadata.package_id.lower():
                        continue
                    state = 'missing' if package not in available_packages else (
                        'inactive' if metadata.package_id.lower() in active_packages and package not in active_packages else '')
                    if state:
                        dep_item = package_items.get(package)
                        name = DLC_PACKAGES.get(package) or (result.display_mod_name(dep_item) if dep_item else package)
                        issues.append((name, state))
                if issues:
                    issues_by_item[item_id] = issues
        def is_missing(row) -> bool:
            # Missing Mods lists only what the next launch needs and does not have, so its buttons always
            # have something to get. Pack mods you turned off, or skip for DLC, stay in Inactive even when
            # they are not installed.
            return row[0] in {"Missing", "Needs SteamCMD"}
        groups = [active_rows, [], []]
        for row in self.current_rows:
            if row[3] not in active_ids:
                groups[2 if is_missing(row) else 1].append((row, row))
        source_names = {"steam": "Steam Workshop", "local": "local folder"}

        def homebrew_title(collection_id: str) -> str:
            return (result.homebrew_titles.get(collection_id) if result else None) or "your homebrew pack"

        self.library_entries = ([], [], [])
        self.search_matches = {}
        self.item_displays = {}
        self.queue_marks = self.steam_queue_marks()
        for kind, candidates, entries in zip(("active", "inactive", "missing"), groups, self.library_entries):
            active = kind == "active"
            for row, info in candidates:
                info = info or row
                state, collection, label, item_id = info
                name = self.mod_row_name(row)
                values = (row[0], name) if active else (name,)
                iid = f"{kind}:{item_id or row[2]}"
                tags = []
                if active and not item_id:
                    category = "game"
                elif not item_id or item_id in pack_ids:
                    category = "pack"
                else:
                    category = "extra"
                if not item_id:
                    source = None
                elif item_id not in installed:
                    source = "steam-missing" if item_id.isdigit() else None
                else:
                    source = mod_source(result, item_id) if result else None
                dual = bool(result and item_id in result.dual_source_paths)
                entry = (result.required.get(item_id) or result.dlc_excluded_items.get(item_id)) if result and item_id else None
                homebrew_id = entry.homebrew if entry else ""
                removed_by = result.homebrew_removed.get(item_id, "") if result and item_id and category == "extra" else ""
                tooltip = ""
                if dual:
                    other = "local" if source == "steam" else "steam"
                    tooltip = f"Installed in both places. Using the {source_names[source]} copy.\nClick to use the {source_names[other]} copy instead."
                broken = bool(result and item_id and item_id in result.broken_subscription_ids and item_id not in installed)
                if broken:
                    symbol = "resubscribe"
                    lead = "In Progression" if category == "pack" else self.status_label("caution")
                    status_text = f"{lead} · Steam's copy is empty · Needs re-subscribe"
                elif state in {"Missing", "Needs SteamCMD"}:
                    symbol = "missing"
                    status_text = "Missing · Not installed yet" if state == "Missing" else "Needs download · Steam has not made this copy loadable"
                elif state == "Missing choice":
                    symbol = "missing"
                    status_text = "Missing · Restore the mod or right-click to clear its saved choice"
                elif state in {"Always Disabled", "DLC excluded"}:
                    symbol = "disabled"
                    if state == "DLC excluded":
                        status_text = "Skipped by your DLC choices"
                    else:
                        status_text = "Included, but disabled" if category == "pack" else "Not in Progression · Disabled"
                    if item_id and item_id not in installed:
                        status_text += " · Not installed"
                elif category == "game":
                    symbol, status_text = "game", "Game / DLC"
                elif category == "pack":
                    symbol = "homebrew" if homebrew_id else "check"
                    lead = f"Homebrew · {homebrew_title(homebrew_id)}" if homebrew_id else "In Progression"
                    status_text = lead + {"Moved Inactive": " · Moved to Inactive", "Always Enabled": " · Pinned"}.get(state, "")
                    if state == "Moved Inactive" and item_id and item_id not in installed:
                        status_text += " · Not installed"
                else:
                    symbol = "unpacked" if removed_by else "caution"
                    lead = f"Removed by {homebrew_title(removed_by)}" if removed_by else self.status_label("caution")
                    status_text = lead + {"Always Enabled": " · Pinned to always include",
                                          "Moved Active": " · Moved to Active"}.get(state, "")
                issues = (issues_by_item.get(item_id, ())
                          if active and not (suppress_pack_issues and item_id in pack_ids) else ())
                dependency_text = "\n".join(f"Requires {name} ({state})" for name, state in issues)
                if issues:
                    status_text += "\n" + dependency_text
                display = {"values": values, "category": category, "status": symbol, "status_text": status_text,
                           "source": source, "dual": dual, "tooltip": tooltip,
                           "has_local": bool(item_id in installed and (source == "local" or dual)),
                           "dependency_issues": bool(issues), "dependency_text": dependency_text}
                if item_id:
                    self.item_displays.setdefault(item_id, []).append((display, symbol, status_text))
                    if item_id in self.queue_marks:
                        self.set_queue_status(display, self.queue_marks[item_id])
                if state in {"Missing", "Needs SteamCMD", "Needs re-subscribe"}: tags.append("missing")
                elif state == "DLC excluded": tags.append("excluded")
                elif state == "Always Enabled": tags.append("pinned")
                elif not item_id: tags.append("game")
                display["tags"] = tuple(tags)
                package = result.installed_package_ids.get(item_id, "") if result else ""
                fields = (state, collection, label, item_id or "", package)
                search_text = " ".join(" ".join(fields).casefold().split())
                if name.casefold() not in search_text:
                    search_text += " " + name.casefold()
                entries.append(LibraryEntry(iid, info, display, search_text, tuple(re.findall(r"[a-z0-9]+", search_text))))
        self.sort_library_entries()

    def sort_library_entries(self):
        def sort_key(entry):
            name = entry.display["values"][-1].casefold()
            if self.inactive_sort_column in ("state", "pack"):
                field = 0 if self.inactive_sort_column == "state" else 1
                return entry.record[field].casefold(), name
            return name
        for entries in self.library_entries[1:]:
            entries.sort(key=sort_key, reverse=self.inactive_sort_reverse)

    def apply_mod_filters(self, *, refresh_details=False) -> None:
        if self.mod_search_after_id is not None:
            self.after_cancel(self.mod_search_after_id)
            self.mod_search_after_id = None
        selected = self.selected_item_ids()
        previous_tree = self.selected_tree
        previous_selection = set(previous_tree.selection()) if previous_tree else set()
        self.row_item_ids.clear()
        self.row_records.clear()
        tokens = self.mod_search.get().casefold().split()
        list_kinds = ("active", "inactive", "missing")
        filter_key = (tuple(tokens), tuple(frozenset(self.list_filters[kind]) for kind in list_kinds))
        filter_changed = self.last_library_filter != filter_key
        self.last_library_filter = filter_key
        any_chip = any(self.list_filters.values())
        filtered = bool(tokens or any_chip)
        eligible = self.library_entries
        approximate = False
        if tokens:
            search_key = tuple(tokens)
            if search_key not in self.search_matches:
                matches = {entry.iid for group in eligible for entry in group
                           if all(token in entry.search_text for token in tokens)}
                if not matches:
                    matches = fuzzy_mod_matches(" ".join(tokens), (entry for group in eligible for entry in group))
                    approximate = bool(matches)
                if len(self.search_matches) >= 12:
                    self.search_matches.pop(next(iter(self.search_matches)))
                self.search_matches[search_key] = matches, approximate
            matches, approximate = self.search_matches[search_key]
            eligible = [[entry for entry in group if entry.iid in matches] for group in eligible]
        # Each list's chips count what the search leaves, then narrow only their own list.
        for kind, group in zip(list_kinds, eligible):
            counts: dict[str, int] = {}
            for entry in group:
                counts[entry.display["status"]] = counts.get(entry.display["status"], 0) + 1
                if entry.display.get("has_local"):
                    counts["local"] = counts.get("local", 0) + 1
                if entry.display.get("dependency_issues"):
                    counts["dependency"] = counts.get("dependency", 0) + 1
            self.list_chip_counts[kind] = counts
            self.layout_list_chips(kind)
        if any_chip:
            filtered_groups = []
            for kind, group in zip(list_kinds, eligible):
                filters = self.list_filters[kind]
                statuses = filters - {"local", "dependency"}
                filtered_groups.append([entry for entry in group
                                        if (not statuses or entry.display["status"] in statuses)
                                        and ("local" not in filters or entry.display["has_local"])
                                        and ("dependency" not in filters or entry.display["dependency_issues"])])
            eligible = filtered_groups
        counts = (self.active_count, self.inactive_count, self.missing_count)
        titles = ("Active Mods", "Inactive Mods", "Missing Mods")
        for tree, entries, all_entries, count, title in zip(self.list_trees, eligible, self.library_entries, counts, titles):
            tree.empty_text = "No matching mods" if filtered and all_entries else tree.default_empty_text
            if not self.current_result and not self.current_rows:
                tree.empty_text = "Library has not been loaded"
            tree.replace_rows({entry.iid: entry.display for entry in entries})
            if filter_changed:
                tree.yview_moveto(0)
            restore = []
            for entry in entries:
                iid, info = entry.iid, entry.record
                self.row_records[iid] = info
                if info[3]:
                    self.row_item_ids[iid] = info[3]
                if info[3] in selected or (tree is previous_tree and iid in previous_selection):
                    restore.append(iid)
            if restore:
                if set(restore) != set(tree.selection()):
                    tree.selection_set(restore)
                if tree is not previous_tree and tree.body.winfo_ismapped():
                    tree.see(restore[0])
                    if previous_tree and self.focus_get() is previous_tree.body:
                        tree.focus_set()
                self.selected_tree = tree
            count.set(f"{title} · {len(entries):,}" + (f" / {len(all_entries):,}" if len(entries) != len(all_entries) else ""))
        if filtered:
            self.clear_filters_button.grid()
        else:
            self.clear_filters_button.grid_remove()
        if refresh_details or self.selected_tree is not previous_tree or previous_selection != set(self.selected_tree.selection()):
            self.mod_selection_changed(self.selected_tree)

    def update_missing_download_button(self):
        result = self.current_result
        needs_download = bool(result and (result.missing_ids or result.unregistered_ids))
        idle = self.steam_actions_open()
        self.missing_download_button.configure(state="normal" if needs_download and idle else "disabled")
        # A missing ID was absent from both mod folders at scan time. The
        # actual subscription action rechecks Steam's folder before acting.
        pending = self.pending_subscription_ids()
        can_subscribe = result and any(item.isdigit() and item not in pending for item in result.missing_ids)
        self.missing_subscribe_button.configure(state="normal" if can_subscribe and idle else "disabled")

    def update_missing_section(self) -> None:
        """Missing Mods only shows when something from Progression is missing."""
        if self.library_entries[2]:
            self.missing_panel.grid()
        else:
            self.missing_panel.grid_remove()

    def pending_subscription_ids(self) -> set[str]:
        """A second click can arrive before Steam has created any Workshop folders."""
        with self.steam_lock:
            pending = {item_id for job in [self.steam_running, *self.steam_queue]
                       if job and job.kind == "subscribe" for item_id in job.item_ids}
        pending.update(self.steam_subscribed_done)
        pending.update(self.download_marks)
        return pending

    def missing_subscription_targets(self, result: ScanResult) -> list[str]:
        """Missing Workshop mods you are not subscribed to yet."""
        pending = self.pending_subscription_ids()
        return [item_id for item_id in dict.fromkeys(result.missing_ids)
                if item_id.isdigit() and item_id not in pending and not self.is_steam_subscribed(item_id)]

    def subscribe_missing(self) -> None:
        result = self.current_result
        targets = self.missing_subscription_targets(result) if result else []
        if not targets or not self.steam_actions_open():
            return
        self.run_steam_subscription("subscribe", targets)

    def sort_inactive_mods(self, column: str) -> None:
        self.inactive_sort_reverse = not self.inactive_sort_reverse if self.inactive_sort_column == column else False
        self.inactive_sort_column = column
        self.sort_library_entries()
        for key, label in (("title", "Mod name"),):
            for tree in (self.inactive_tree, self.missing_tree):
                tree.heading(key, text=label + ((" ▾" if self.inactive_sort_reverse else " ▴") if key == column else ""))
        self.apply_mod_filters()

    CHIP_SYMBOLS = ("dependency", "check", "homebrew", "caution", "unpacked", "disabled", "missing", "resubscribe", "game", "local")

    def build_list_chips(self, kind: str, title_row, title_label) -> None:
        """Filter chips for one list, at the right of its title. Only statuses the list contains get a chip."""
        holder = ttk.Frame(title_row)
        holder.pack(side="right")
        chips: dict[str, tk.Canvas] = {}
        for symbol in self.CHIP_SYMBOLS:
            chip = tk.Canvas(holder, width=40, height=26, bg=Rim.BG, highlightthickness=0, bd=0, cursor="hand2", takefocus=True)
            chip.symbol, chip.kind, chip.label, chip.hover = symbol, kind, self.status_label(symbol), False
            chip.count, chip.compact = 0, True
            chip.bind("<Enter>", lambda _event, c=chip: self.set_chip_hover(c, True), add="+")
            chip.bind("<Leave>", lambda _event, c=chip: self.set_chip_hover(c, False), add="+")
            chip.bind("<FocusIn>", lambda _event, c=chip: self.draw_chip(c))
            chip.bind("<FocusOut>", lambda _event, c=chip: self.draw_chip(c))
            for key in ("<Return>", "<space>", "<Button-1>"):
                chip.bind(key, lambda _event, c=chip: self.toggle_symbol_filter(c.symbol, c.kind))
            HoverTooltip(chip, lambda c=chip: (
                f"{c.label} · {c.count:,} in this list\n"
                + ("Click to stop filtering by it." if c.symbol in self.list_filters[c.kind]
                   else ("Click to show mods with missing or inactive requirements. Combines with other filters."
                         if c.symbol == "dependency" else "Click to show mods with a local copy, including those using Steam. Combines with status filters."
                         if c.symbol == "local" else "Click to show only these in this list. Pick more than one to combine them."))))
            chips[symbol] = chip
        self.list_chips[kind] = chips
        self.list_chip_rows[kind] = (title_row, title_label, holder)
        for widget in (title_row, title_label):
            widget.bind("<Configure>", lambda _event, key=kind: self.layout_list_chips(key), add="+")

    def status_label(self, symbol: str) -> str:
        """Chip and status names. With homebrew packs, "Not in Progression" becomes "Not in your pack"."""
        result = getattr(self, "current_result", None)
        if symbol == "dependency":
            return "Dependency issues"
        if symbol == "caution" and result is not None and result.pack_name != "Progression":
            return "Not in your pack"
        return ModListView.STATUS_LABELS[symbol]

    def chip_width(self, chip, compact: bool) -> int:
        count = f"{chip.count:,}"
        widths = self.chip_text_widths
        if len(widths) > 256:
            widths.clear()
        if count not in widths:
            widths[count] = self.chip_count_font.measure(count)
        if compact:
            return 38 + widths[count]
        if chip.label not in widths:
            widths[chip.label] = self.chip_font.measure(chip.label)
        return 43 + widths[chip.label] + widths[count]

    def layout_list_chips(self, kind: str) -> None:
        """Show the chips this list needs, with labels when they fit and counts only when they don't."""
        chips = self.list_chips.get(kind)
        if not chips:
            return
        title_row, title_label, holder = self.list_chip_rows[kind]
        counts, active = self.list_chip_counts.get(kind, {}), self.list_filters[kind]
        shown = [symbol for symbol in self.CHIP_SYMBOLS if (kind == "active" or symbol != "dependency")
                 and (counts.get(symbol) or symbol in active)]
        if len(shown) < 2 and not active:
            shown = []
        # Game rows still make the other filters useful even when their own chip is hidden.
        if "game" in shown and not self.show_game_filter.get():
            shown.remove("game")
        for symbol in shown:
            chips[symbol].count = counts.get(symbol, 0)
            chips[symbol].label = self.status_label(symbol)
        width = title_row.winfo_width()
        room = width - title_label.winfo_reqwidth() - 16
        compact_chips = sum(self.chip_width(chips[symbol], True) + 4 for symbol in shown)
        if kind == "active" and hasattr(self, "reset_pack_button") and self.reset_pack_button.winfo_manager():
            reset_compact = room <= 1 or room < self.reset_pack_full_width + 10 + compact_chips
            if reset_compact != self.reset_pack_compact:
                self.reset_pack_compact = reset_compact
                self.reset_pack_button.configure(text="Reset" if reset_compact else "Reset to Progression")
            room -= self.reset_pack_button.winfo_reqwidth() + 10
        full = sum(self.chip_width(chips[symbol], False) + 4 for symbol in shown)
        compact = room <= 1 or full > room  # compact until the row has a real width
        # Let the compact filters use their own line before any are clipped.
        below = bool(shown and width > 1 and compact_chips > room)
        layout = (tuple(shown), compact, below, tuple((chips[symbol].count, chips[symbol].label) for symbol in shown),
                  frozenset(active))
        if self.list_chip_layout.get(kind) == layout:
            return
        self.list_chip_layout[kind] = layout
        title_row.configure(height=max(30, title_label.winfo_reqheight()) + (30 if below else 0))
        if below:
            holder.pack(side="bottom", anchor="e", before=title_label)
        elif holder.pack_info()["side"] != "right":
            holder.pack_forget()
            holder.pack(side="right")
        for chip in chips.values():
            if chip.winfo_manager() and chip.symbol not in shown:
                chip.grid_remove()
        for symbol in shown:
            chip = chips[symbol]
            chip.compact = compact
            chip.configure(width=self.chip_width(chip, compact))
            if not chip.winfo_manager():
                chip.grid(row=0, column=self.CHIP_SYMBOLS.index(symbol), padx=(4, 0))
            self.draw_chip(chip)

    def toggle_symbol_filter(self, symbol: str, kind: str | None = None) -> str:
        """Filter one list by a status. Without a list, every list is filtered by it (or cleared of it)."""
        kinds = [kind] if kind else (["active"] if symbol == "dependency" else list(self.list_filters))
        turn_on = not all(symbol in self.list_filters[key] for key in kinds)
        for key in kinds:
            if turn_on:
                self.list_filters[key].add(symbol)
            else:
                self.list_filters[key].discard(symbol)
        self.list_chip_layout.clear()
        self.apply_mod_filters()
        return "break"

    def clear_mod_filters(self):
        for filters in self.list_filters.values():
            filters.clear()
        self.list_chip_layout.clear()
        self.clear_mod_search()

    def set_chip_hover(self, chip, hover: bool) -> None:
        chip.hover = hover
        self.draw_chip(chip)

    def draw_chip(self, chip) -> None:
        """A filter chip drawn as a RimWorld button: status symbol, label when there is room, and a count.
        An active filter gets the cyan edge."""
        active = chip.symbol in self.list_filters[chip.kind]
        if active:
            fill, edge = (Rim.ACCENT_HOVER if chip.hover else Rim.ACCENT), Rim.FOCUS
        elif chip.hover:
            fill, edge = Rim.BUTTON_HOVER, Rim.BUTTON_HOVER_EDGE
        else:
            fill, edge = Rim.BUTTON, Rim.FOCUS if chip.focus_get() is chip else Rim.BUTTON_EDGE
        width, height = int(chip.cget("width")), int(chip.cget("height"))
        chip.delete("all")
        chip.create_image(0, 0, anchor="nw", image=rim_shape_image(chip, width, height, fill, edge))
        if chip.symbol == "dependency":
            chip.create_oval(11, 5, 27, 21, fill="#cf4545", outline="#ef7474")
            chip.create_text(19, height // 2, text="!", fill="white", font=("Arial", 10, "bold"))
        else:
            ModListView.draw_status(chip, chip.symbol, 10, height // 2)
        x = 30
        if not chip.compact:
            chip.create_text(x, height // 2, text=chip.label, anchor="w", fill=Rim.TEXT, font=self.chip_font)
            x += self.chip_font.measure(chip.label) + 5
        chip.create_text(x, height // 2, text=f"{chip.count:,}", anchor="w",
                         fill=Rim.TEXT if chip.compact or active else Rim.MUTED, font=self.chip_count_font)

    def toggle_row_activity(self, tree, event) -> str:
        """Double-click moves a mod between Active and Inactive."""
        iid = tree.identify_row(event.y)
        if not iid:
            return "break"
        if iid not in tree.selection():
            tree.selection_set(iid)
        return self.toggle_selected_activity(tree)

    def drop_rows(self, source, target) -> None:
        """Dragging rows onto the other list moves them between Active and Inactive."""
        if {source, target} == {self.tree, self.inactive_tree}:
            self.toggle_selected_activity(source)

    def toggle_selected_activity(self, tree, _event=None) -> str:
        """Move the selected mods to the other list (Active <-> Inactive)."""
        result = self.current_result
        if not result or tree is self.missing_tree or not tree.selection():
            return "break"
        self.mod_selection_changed(tree)
        activate = tree is self.inactive_tree
        # Moving between lists is a soft choice: "Reset to Progression" undoes it. Pins and
        # Disable (right-click) are the permanent ones. A pack mod moved back to Active, or an
        # extra moved back to Inactive, simply follows Progression again.
        targets: dict[str, str] = {}
        for item_id in self.selected_item_ids():
            if item_id in result.dlc_exclusions:
                self.progress(f"{self.mod_change_name(item_id)} ({item_id}) is skipped by your DLC choices. Clear its Skip DLC option to include it.")
                continue
            in_pack = item_id in result.required
            if activate:
                targets[item_id] = "default" if in_pack else "active"
            elif in_pack:
                targets[item_id] = "inactive"
            else:
                targets[item_id] = "default"
        if targets:
            self.change_mod_overrides(targets, None, "Make active" if activate else "Make inactive")
        return "break"

    def focus_mod_search(self, _event=None):
        self.search_entry.focus_set()
        self.search_entry.selection_range(0, "end")
        return "break"

    def update_search_clear(self) -> None:
        if self.mod_search.get():
            self.search_clear.place(in_=self.search_entry, relx=1.0, x=-8, rely=0.5, anchor="e")
        else:
            self.search_clear.place_forget()

    def clear_mod_search(self) -> None:
        if self.mod_search_after_id is not None:
            self.after_cancel(self.mod_search_after_id)
            self.mod_search_after_id = None
        self.mod_search.set("")
        self.apply_mod_filters()

    def schedule_mod_search(self) -> None:
        self.update_search_clear()
        if self.mod_search_after_id is not None:
            self.after_cancel(self.mod_search_after_id)
        self.mod_search_after_id = self.after(32, self.apply_scheduled_mod_search)

    def apply_scheduled_mod_search(self) -> None:
        self.mod_search_after_id = None
        self.apply_mod_filters()

    def selected_item_ids(self) -> set[str]:
        tree = self.selected_tree or self.tree
        return {self.row_item_ids[item] for item in tree.selection() if item in self.row_item_ids}

    def selected_workshop_item_id(self) -> str | None:
        tree = self.selected_tree or self.tree
        for row_id in tree.selection():
            item_id = self.row_item_ids.get(row_id)
            if item_id and item_id.isdigit(): return item_id
        return None
