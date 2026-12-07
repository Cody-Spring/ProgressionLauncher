"""MOD DETAILS panel: preview, pills, dependency status, source toggle, activity log view."""
from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import messagebox
from .errors import user_error_message

from .config import DLC_PACKAGES, DLC_REQUIREMENT_CORRECTIONS
from .system import ACTIVITY_LOG_PATH, open_folder
from .theme import Rim, UI_FONT, rim_shape_image, ui_glyph
from .mod_state import apply_mod_source_choice, load_mod_source_choices, save_mod_source_choices
from .scanning import dependencies_for_version, read_about_details, scan_game_version
from .widgets import DetailWriter, background_read, read_mod_thumbnail
from .mod_list_view import ModListView
from .mods_config import installed_expansions


class DetailsMixin:
    def toggle_details(self) -> str:
        """The handle: your choice sticks, so a closed panel stays closed until you open it again."""
        self.set_details_visible(not self.details_visible)
        self.details_panel.set("open" if self.details_visible else "closed")
        self.save_configured_paths()
        return "break"

    def set_details_visible(self, visible: bool) -> None:
        if visible == self.details_visible:
            return
        self.details_visible = visible
        if not visible:
            self.schedule_mod_preview(None)
        self.layout_main_panes()
        if visible:
            self.mod_selection_changed(self.selected_tree)

    def mod_row_clicked(self, _event=None) -> None:
        """MOD DETAILS starts collapsed and opens the first time you click a mod, unless you closed it yourself."""
        if not self.details_visible and self.details_panel.get() == "auto":
            self.set_details_visible(True)

    def schedule_mod_preview(self, path: Path | None) -> None:
        if path == self.preview_path:
            return
        self.preview_path = path
        if self.preview_timer is not None:
            self.after_cancel(self.preview_timer)
            self.preview_timer = None
        if getattr(self.detail_preview, "image", None) is not None:
            self.detail_preview.configure(image="")
            self.detail_preview.image = None
            self.detail_preview.grid_remove()
        self.detail_placeholder.grid_remove()
        if path is not None:
            self.preview_timer = self.after(85, self.show_mod_preview)

    def show_mod_preview(self) -> None:
        """Only the settled selection may publish an image. Keep at most one decode in flight."""
        self.preview_timer = None
        path = self.preview_path
        if path is None:
            return
        if self.preview_read is not None:
            previous, future = self.preview_read
            if future.done() and previous != path:
                self.preview_read = None
        if self.preview_read is None:
            self.preview_read = (path, background_read(read_mod_thumbnail, path, frozenset(self.preview_cache)))
        _, future = self.preview_read
        if not future.done():
            self.preview_timer = self.after(16, self.show_mod_preview)
            return
        previous, _ = self.preview_read
        self.preview_read = None
        if previous != path:
            self.preview_timer = self.after_idle(self.show_mod_preview)
            return
        key, data = future.result()
        if key is None:
            self.detail_placeholder.grid()
            return
        if key not in self.preview_cache:
            image = None
            try:
                if isinstance(data, bytes):
                    image = tk.PhotoImage(master=self, data=data, format="PPM" if data.startswith(b"P6") else "png")
                elif isinstance(data, Path):
                    full = tk.PhotoImage(master=self, file=str(data))
                    factor = max(1, -(-full.width() // 250), -(-full.height() // 170))
                    image = full.subsample(factor, factor) if factor > 1 else full
            except tk.TclError:
                pass
            if len(self.preview_cache) >= 60:
                self.preview_cache.pop(next(iter(self.preview_cache)))
            self.preview_cache[key] = image
        image = self.preview_cache[key]
        if image is not None:
            self.detail_preview.configure(image=image)
            self.detail_preview.image = image
            self.detail_preview.grid()
        else:
            self.detail_placeholder.grid()

    def toggle_mod_source(self, iid: str) -> None:
        result = self.current_result
        item_id = self.row_item_ids.get(iid)
        if not result or not item_id:
            return
        item_id = result.replaced_items.get(item_id, item_id)
        if item_id not in result.dual_source_paths:
            return
        if self._busy:
            self.progress("Wait for the current operation before switching mod copies.")
            return
        source = "local" if result.mod_sources.get(item_id) == "steam" else "steam"
        package = result.installed_package_ids.get(item_id, "").lower()
        try:
            choices = load_mod_source_choices()
            choices[package] = source
            save_mod_source_choices(choices)
        except OSError as exc:
            self.progress(f"Could not save mod copy choice: {exc}")
            self.progress(f"Mod copy choice was not saved: {exc}")
            messagebox.showerror("Mod copy choice was not saved", user_error_message(exc))
            return
        apply_mod_source_choice(result, item_id, source)
        label = {"steam": "Steam Workshop", "local": "local folder"}[source]
        self.progress(f"Manual: {self.mod_change_name(item_id)} ({item_id}) — now uses the {label} copy. Save or Play Now writes it to ModsConfig.xml.")
        self.render_result(result)

    def mod_selection_changed(self, tree) -> None:
        if tree is None: return
        selection = tree.selection()
        if not selection and tree is not self.selected_tree: return
        if selection:
            self.selected_tree = tree
            for other in self.list_trees:
                if other is not tree and other._selection:
                    other.selection_remove(other.selection())
        selected = self.selected_item_ids()
        self.workshop_button.configure(state="normal" if self.selected_workshop_item_id() else "disabled")
        self.update_subscribe_button()
        item_id = self.row_item_ids.get(selection[0]) if selection else None
        provider_id = self.current_result.replaced_items.get(item_id, item_id) if self.current_result else item_id
        path = self.current_result.item_paths.get(provider_id) if self.current_result and provider_id else None
        folder_exists = bool(path)  # A scan supplied this path. Opening the folder rechecks it.
        self.folder_button.configure(state="normal" if folder_exists else "disabled")
        self.subscribe_button.configure(style="PanelDanger.TButton" if self.subscribe_button.cget("text") == "Unsubscribe and Delete" else "PanelAccent.TButton")
        if not self.details_visible:
            return
        self.schedule_mod_preview(path if folder_exists else None)
        row = self.row_records.get(selection[0]) if selection else None
        writer = DetailWriter(self.detail_text)
        self.detail_links = writer.links
        if not row:
            self.detail_title.set("Select a mod")
            self.detail_subtitle.set("Inspect its status and requirements")
            self.detail_pills = None
            writer.paragraph("Double-click an installed mod to enable or disable it. Shift-click selects a range.\n\n"
                             "Click a stacked source icon to switch between Workshop and local copies.")
            writer.finish()
            self.draw_detail_pills()
            return
        result = self.current_result
        self.detail_title.set(self.mod_row_name(row))
        status_text = tree.item(selection[0], "status_text") if tree.exists(selection[0]) else ""
        symbol = tree.item(selection[0], "status") if tree.exists(selection[0]) else None
        source = tree.item(selection[0], "source") if tree.exists(selection[0]) else None
        parts = [part for part in (status_text or row[0]).split(" · ") if part]
        source_label = {"steam": "Workshop", "local": "Local", "steam-missing": "Workshop"}.get(source or "", "Game" if not item_id else "")
        self.detail_pills = (symbol or "check", parts[0] if parts else row[0], source or ("game" if not item_id else ""), source_label)
        about = read_about_details(path) if path else {}
        byline = []
        if about.get("authors"):
            byline.append("by " + ", ".join(about["authors"][:3]) + (" and others" if len(about["authors"]) > 3 else ""))
        if about.get("versions"):
            byline.append("RimWorld " + ", ".join(v.lstrip("v") for v in about["versions"][-4:]))
        byline.extend(parts[1:])
        if len(selected) > 1:
            byline.append(f"{len(selected)} selected")
        self.detail_subtitle.set(" · ".join(byline))
        explanations = {
            "Missing": "In Progression, but not installed. Use Subscribe on Steam or Download Local Copy in Missing Mods to get it.",
            "Needs SteamCMD": "Steam has not made this copy loadable. A local download is needed.",
            "Enabled": "Included in the live pack and ready for the next launch.",
            "Always Enabled": "Pinned to always include. It keeps loading even when you reset to Progression. Right-click > Unpin to stop.",
            "Moved Active": "Not in Progression, but you moved it to Active, so it loads. Reset to Progression moves it back. Right-click > Pin to always include to keep it.",
            "Moved Inactive": "In Progression, but you moved it to Inactive, so it will not load. Double-click it, or use Reset to Progression, to load it again.",
            "Always Disabled": "Included in Progression, but you disabled it, so it will not load, even after Reset to Progression. Right-click > Enable to load it again.",
            "Disabled": "Installed, but not in Progression, so it will not load. Double-click it to add it, or right-click > Pin to always include.",
            "DLC excluded": "Skipped by your DLC choices, including dependent mods. Clear its Skip DLC option to include it.",
            "Included in ReGrowth 2": "The standalone mod is already included in the installed ReGrowth 2 copy. No separate download is needed.",
            "Replaced": "This retired Workshop upload is supplied by a corresponding edition in the live pack. Mod actions apply to that edition.",
        }
        explanation = explanations.get(row[0], "Official game content is kept in dependency order.")
        if result and provider_id in result.broken_subscription_ids and provider_id not in result.installed_ids:
            explanation = ("You're subscribed, but Steam's copy of this mod has no files. Steam still lists it as "
                           "installed, so it won't download it again by itself. Use Re-subscribe on Steam to fix it, "
                           "or Download Local Copy.")
        writer.paragraph(explanation)
        if result and provider_id:
            entry = result.required.get(provider_id) or result.dlc_excluded_items.get(provider_id)
            if entry and entry.homebrew:
                writer.note(f"From {result.homebrew_titles.get(entry.homebrew, 'your homebrew pack')}", "homebrew")
            elif provider_id in result.homebrew_removed and provider_id not in result.required:
                title = result.homebrew_titles.get(result.homebrew_removed[provider_id], "your homebrew pack")
                writer.note(f"Taken out by {title} (Remove from Progression)", "homebrew")
        if result and item_id in result.dlc_exclusions:
            writer.note("Excluded DLC: " + ", ".join(DLC_PACKAGES[p] for p in result.dlc_exclusions[item_id]), "warn")
        metadata = result.metadata_for_display(provider_id) if result and path else None
        if metadata:
            deps = dependencies_for_version(metadata, result.game_version or scan_game_version(result.local_mods_path, result.mods_config_path))
            if metadata.package_id in DLC_REQUIREMENT_CORRECTIONS:
                deps.add(DLC_REQUIREMENT_CORRECTIONS[metadata.package_id][1])
            if deps:
                writer.heading("Requires")
                statuses = (self.dependency_status(package) for package in deps)
                for name, kind, target in sorted(statuses, key=lambda status: status[0].casefold()):
                    writer.chip(name, kind, (lambda target=target, name=name: self.jump_to_mod(target, name)) if target else None)
                writer.end_chips()
        if item_id or path:
            writer.heading("Info")
            if item_id:
                writer.field("ID", item_id, copy=item_id)
            if provider_id and provider_id != item_id:
                writer.field("Replacement", provider_id, copy=provider_id)
            if metadata:
                writer.field("Package", metadata.package_id, copy=metadata.package_id)
            if path:
                writer.field("Location", self.short_mod_location(path, source), copy=str(path), open_command=self.open_selected_mod_folder)
        if about.get("description"):
            writer.heading("About")
            writer.paragraph(str(about["description"]), "description")
        writer.finish()
        self.draw_detail_pills()

    def configure_detail_tags(self) -> None:
        text = self.detail_text
        text.tag_configure("body", foreground=Rim.BODY, spacing3=2)
        text.tag_configure("description", foreground="#b9c1c8", font=(UI_FONT, 9), spacing1=1, spacing3=3)
        text.tag_configure("heading", foreground=Rim.DIM, font=(UI_FONT, 8, "bold"), spacing1=14, spacing3=5)
        text.tag_configure("key", foreground=Rim.MUTED, font=(UI_FONT, 9))
        text.tag_configure("value", foreground=Rim.BODY, font=(UI_FONT, 9), lmargin2=84)
        text.tag_configure("copy", foreground=Rim.DIM, font=(UI_FONT, 9))
        text.tag_configure("copy-hover", foreground=Rim.FOCUS)
        text.tag_configure("open", underline=False)
        text.tag_configure("note-homebrew", foreground="#c7a2ff", spacing1=6, font=(UI_FONT, 9))
        text.tag_configure("note-warn", foreground=Rim.GOLD, spacing1=6, font=(UI_FONT, 9))
        text.tag_configure("chips", spacing1=2, spacing3=2, lmargin1=0, lmargin2=0)
        for kind, (fg, bg) in self.DEPENDENCY_COLORS.items():
            text.tag_configure(f"chip-{kind}", foreground=fg, background=bg, font=(UI_FONT, 9))
        text.tag_configure("link-hover", underline=True)
        text.tag_bind("link", "<Enter>", lambda _event: text.configure(cursor="hand2"))
        text.tag_bind("link", "<Leave>", lambda _event: text.configure(cursor="arrow"))
        text.tag_bind("link", "<Button-1>", self.detail_link_clicked)

    def detail_link_clicked(self, event) -> str:
        index = self.detail_text.index(f"@{event.x},{event.y}")
        for tag in self.detail_text.tag_names(index):
            command = self.detail_links.get(tag)
            if command:
                command()
                break
        return "break"

    # Dependency chips: (text colour, fill).
    DEPENDENCY_COLORS = {"ok": ("#8fe08a", "#1b3022"), "inactive": (Rim.GOLD, "#3a2f1a"),
                         "missing": ("#ff9d6b", "#3d2419"), "game": ("#8ec0ff", "#1a2a45")}
    # Status pill colours by list symbol: (text, fill, edge).
    STATUS_PILL_COLORS = {"check": ("#8fe08a", "#1b3022", "#3f7a45"), "homebrew": ("#d2b4ff", "#2b2240", "#6f58a3"),
                          "caution": (Rim.GOLD, "#3a2f1a", "#8a6a35"), "unpacked": (Rim.MUTED, "#232a32", Rim.BUTTON_DISABLED_EDGE),
                          "disabled": (Rim.MUTED, "#232a32", Rim.BUTTON_DISABLED_EDGE), "missing": ("#ff9d6b", "#3d2419", "#94523a"),
                          "resubscribe": ("#ff9d6b", "#3d2419", "#94523a"), "game": ("#8ec0ff", "#1a2a45", "#46689c")}

    def draw_detail_pills(self) -> None:
        """Status pill ("✓ In Progression") and source pill ("Workshop"), drawn like the filter chips."""
        pills = getattr(self, "detail_pills", None)
        for canvas in (self.detail_status_pill, self.detail_source_pill):
            canvas.delete("all")
            canvas.pack_forget()
        if not pills:
            self.detail_badges.grid_remove()
            return
        self.detail_badges.grid()
        symbol, label, source, source_label = pills
        font = self.detail_pill_font
        room = max(120, int(self.inspector.cget("width")) - 28)
        fg, fill, edge = self.STATUS_PILL_COLORS.get(symbol, self.STATUS_PILL_COLORS["check"])
        width = min(room, 30 + font.measure(label) + 10)
        canvas = self.detail_status_pill
        canvas.configure(width=width)
        canvas.create_image(0, 0, anchor="nw", image=rim_shape_image(canvas, width, 22, fill, edge, radius=4))
        ModListView.draw_status(canvas, symbol, 4, 11)
        canvas.create_text(26, 11, text=label, anchor="w", fill=fg, font=font)
        canvas.pack(side="left")
        if source_label and room - width > 60:
            glyph = source if source in ("steam", "local", "game") else "steam" if source == "steam-missing" else ""
            canvas = self.detail_source_pill
            source_width = (28 if glyph else 10) + font.measure(source_label) + 10
            canvas.configure(width=source_width)
            canvas.create_image(0, 0, anchor="nw", image=rim_shape_image(canvas, source_width, 22, Rim.BUTTON, Rim.BUTTON_DISABLED_EDGE, radius=4))
            if glyph:
                canvas.create_image(4, 11, anchor="w", image=ui_glyph(canvas, glyph))
            canvas.create_text(28 if glyph else 10, 11, text=source_label, anchor="w", fill=Rim.BODY, font=font)
            canvas.pack(side="left", padx=(6, 0))

    def dependency_status(self, package: str) -> tuple[str, str, str | None]:
        """(display name, ok/inactive/missing/game, item ID to jump to) for a required package ID."""
        package = package.lower()
        result = self.current_result
        if package in DLC_PACKAGES or package == "ludeon.rimworld":
            name = DLC_PACKAGES.get(package, "RimWorld")
            if package == "ludeon.rimworld" or (self.current_sort_result and package in self.current_sort_result.package_ids):
                return name, "game", None
            return name, "inactive" if result and package in installed_expansions(result.local_mods_path) else "missing", None
        by_package = getattr(self, "_detail_package_index", None)
        if result is None:
            return package, "missing", None
        if by_package is None or by_package[0] is not result:
            index = {}
            for item, pid in result.installed_package_ids.items():
                index.setdefault(pid.lower(), item)
            by_package = self._detail_package_index = (result, index)
        item_id = by_package[1].get(package)
        if not item_id:
            return package, "missing", None
        metadata = result.metadata_for_display(item_id)
        name = metadata.name if metadata else package
        cached = getattr(self, "_detail_active_index", None)
        if cached is None or cached[0] is not self.load_order_rows or cached[1] is not result:
            active_ids = {row[3] for row in self.load_order_rows if row[3]}
            active_providers = {new for old, new in result.replaced_items.items() if old in active_ids}
            active_ids.update(active_providers)
            cached = self._detail_active_index = (self.load_order_rows, result, active_ids)
        active = item_id in cached[2]
        return name, "ok" if active else "inactive", item_id

    def jump_to_mod(self, item_id: str, name: str) -> None:
        """Select a mod in whichever list shows it, clearing filters or search that hide it."""
        candidates = [item_id] + [old for old, new in (self.current_result.replaced_items.items() if self.current_result else ()) if new == item_id]
        for attempt in range(2):
            for tree, kind in zip(self.list_trees, ("active", "inactive", "missing")):
                for candidate in candidates:
                    iid = f"{kind}:{candidate}"
                    if tree.exists(iid):
                        tree.selection_set(iid)
                        tree.see(iid)
                        self.mod_selection_changed(tree)
                        return
            if attempt == 0:
                self.clear_mod_filters()
                if self.mod_search.get():
                    self.mod_search.set("")
                    self.apply_mod_filters()
        self.progress(f"{name} is installed but isn't shown in the lists.")

    def short_mod_location(self, path: Path, source: str | None) -> str:
        """A short location; the copy button copies the full path."""
        parent = path.parent.name
        if source in ("steam", "steam-missing") or parent.isdigit() or parent == "294100":
            return f"Workshop › {path.name}"
        if parent.casefold() == "mods":
            return f"Mods folder › {path.name}"
        return f"{parent} › {path.name}" if parent else str(path)

    def open_selected_mod_folder(self) -> None:
        selection = self.selected_tree.selection() if self.selected_tree else ()
        if self.current_result and selection:
            item_id = self.row_item_ids.get(selection[0])
            item_id = self.current_result.replaced_items.get(item_id, item_id)
            path = self.current_result.item_paths.get(item_id)
            if path and path.is_dir():
                try:
                    open_folder(path)
                    self.progress(f"Opened mod folder: {self.mod_change_name(item_id)} — {path}.")
                except OSError as exc:
                    self.progress(f"Could not open folder: {exc}")
                    messagebox.showerror("Could not open folder", user_error_message(exc))

    def toggle_activity(self) -> None:
        self.log_visible = not self.log_visible
        if self.log_visible: self.log_frame.grid(row=6, column=0, sticky="ew")
        else: self.log_frame.grid_remove()
        if self.log_button is not None and self.log_button.winfo_exists():
            self.log_button.configure(text="Hide activity" if self.log_visible else "Show activity")

    def show_activity(self) -> None:
        if not self.log_visible:
            self.toggle_activity()

    def open_activity_logs(self) -> None:
        try:
            ACTIVITY_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            open_folder(ACTIVITY_LOG_PATH.parent)
            self.progress("Opened the saved activity logs folder.")
        except OSError as exc:
            self.progress(f"Could not open activity logs: {exc}")
            messagebox.showerror("Could not open activity logs", user_error_message(exc))
