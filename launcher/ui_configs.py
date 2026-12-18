"""Config entry points for the main window and the Play Now worker."""
from __future__ import annotations

import threading
from pathlib import Path
from tkinter import messagebox

from .config import AUTO_FOLDER_WATCH
from .config_presets import ConfigStore, CONFIG_ERRORS
from .ferny_configs import active_configs, inspect_ferny, installed_configs, inspect_stock, StockUpdate
from .config_dialogs import ConfigManager, ConfigReviewDialog, config_status
from .sorting import get_or_build_sort_result
from .steamcmd import SetupCancelled
from .widgets import background_read


def check_configs(store, result, sort):
    locations = installed_configs(result)
    if not locations:
        return None
    if store.current().builtin:
        return inspect_stock(store, result)
    if not locations[1]:
        return None
    locations = active_configs(result, sort)
    return inspect_ferny(store, *locations) if locations else None


def review_before_launch(app, result):
    if result is None:
        return
    try:
        store = ConfigStore(result.mods_config_path.parent)
        locations = installed_configs(result)
        if not locations:
            if store.current().builtin:
                app.progress("Ferny’s Mod Configs is unavailable. Keeping the current settings for this launch.")
            return
        if store.current().builtin:
            plan = inspect_stock(store, result)
            if plan.required:
                app.progress(f"Restoring Ferny’s published configs v{plan.identity[1]} and backing up current settings…")
                plan.apply()
            return
        if not locations[1]:
            return
        sort = get_or_build_sort_result(result)
        plan = check_configs(store, result, sort)
        if not plan or not plan.required:
            return
        done = threading.Event()
        accepted = False

        def ask():
            nonlocal accepted
            try:
                accepted = ConfigReviewDialog(app, plan, result, launching=True).show()
            finally:
                done.set()

        app.after(0, ask)
        done.wait()
        if not accepted:
            raise SetupCancelled("Play Now cancelled. Ferny’s settings were left unchanged.")
        refreshed = check_configs(store, result, sort)
        if not refreshed or refreshed.required:
            raise RuntimeError("Ferny’s settings changed again. Review them before playing.")
    except SetupCancelled:
        raise
    except CONFIG_ERRORS as exc:
        raise RuntimeError(f"Couldn’t verify mod settings. {exc}") from exc


class ConfigMixin:
    def config_panel_visible(self):
        return (self.config_layout.get() == "panel" and self.config_panel_open.get()
                and not (self.compact_panels and self.panel_focus == "details" and self.details_visible))

    def refresh_config_panel(self):
        if self.config_panel_visible():
            self.refresh_configs(self.current_result, self.current_sort_result)
        else:
            self.config_sidebar.cancel_comparison()
            self.config_sidebar.comparison = self.config_sidebar.comparison_read = None

    def refresh_configs(self, result, sort):
        if getattr(self, "config_timer", None) is not None:
            self.after_cancel(self.config_timer)
            self.config_timer = None
        self.config_banner.grid_remove()
        self.config_read = None
        path = Path(self.mods_config_path.get().strip())
        if not path.is_absolute() or not path.parent.is_dir():
            self.config_sidebar.unavailable("Start RimWorld once to create its Config folder, or check File Locations.")
            return
        store = ConfigStore(path.parent)
        if result and result.mods_config_path.parent.resolve() != store.folder:
            result = sort = None
        panel = self.config_panel_visible()
        if panel:
            self.config_sidebar.ready = False
            self.config_sidebar.set_busy(True)

        def signature():
            # Steam can replace a preset without changing the set of mod folders.
            locations = installed_configs(result)
            if not locations:
                return None
            folder, marker = locations
            paths = [folder / "Defs" / "Preset.xml"]
            if marker:
                paths.append(store.folder / marker)
            return tuple(p.stat().st_mtime_ns if p.exists() else None for p in paths)

        def read():
            previous = signature()
            plan = check_configs(store, result, sort)
            state = store.current()
            rows = list(store.preset_rows(state)) if panel else []
            return state, previous, plan, rows

        def poll(previous):
            self.config_timer = None
            try:
                if not self._busy and signature() != previous:
                    self.refresh_configs(result, sort)
                    return
            except CONFIG_ERRORS:
                self.refresh_configs(result, sort)
                return
            self.config_timer = self.after(20000, poll, previous)

        future = self.config_read = background_read(read)
        def finish():
            if future is not self.config_read:
                return
            if not future.done():
                self.after(60, finish)
                return
            try:
                state, previous, plan, rows = future.result()
                if AUTO_FOLDER_WATCH and result:
                    self.config_timer = self.after(20000, poll, previous)
                self.active_config_name = state.name
                if panel and self.config_panel_visible():
                    self.config_sidebar.update_panel(store, result, lambda: check_configs(store, result, sort),
                                                     state, rows, plan)
                if not plan or not plan.required:
                    return
                self.config_notice.configure(text=config_status(plan))
                stock = isinstance(plan, StockUpdate)
                warning = not stock and (plan.conflicts or plan.unknown)
                self.config_review_button.configure(text="Manage Configs" if stock else "Review configs",
                                                    command=self.show_configs if stock else lambda: self.show_configs(review=True),
                                                    style="PackFound.TButton" if warning else "CompactAccent.TButton")
            except CONFIG_ERRORS as exc:
                self.config_sidebar.unavailable(str(exc))
                self.config_notice.configure(text=f"Couldn’t check configs. {exc}")
                self.config_review_button.configure(text="Manage Configs", command=self.show_configs)
            self.config_banner.grid()
        self.after(60, finish)

    def show_configs(self, review=False):
        if self._busy:
            return
        if not review and self.config_layout.get() == "panel":
            if not self.config_panel_visible():
                self.toggle_config_panel()
            else:
                self.refresh_config_panel()
            return
        try:
            path = self.mods_config_path.get().strip()
            if not path or not Path(path).is_absolute() or not Path(path).parent.is_dir():
                messagebox.showinfo("Manage Configs", "Start RimWorld once to create its Config folder, "
                                    "or check the ModsConfig.xml path in Settings › File Locations.", parent=self)
                return
            store = ConfigStore(Path(path).parent)
            result, sort = self.current_result, self.current_sort_result
            def check():
                if result and result.mods_config_path.parent.resolve() != store.folder:
                    raise ValueError("Refresh the mod lists after changing File Locations.")
                return check_configs(store, result, sort)
            if review:
                plan = check()
                if plan and plan.required and not isinstance(plan, StockUpdate):
                    ConfigReviewDialog(self, plan, result).show()
            else:
                ConfigManager(self, store, check, result).show()
            if result:
                self.refresh_configs(result, sort)
            else:
                self.active_config_name = store.current().name
        except CONFIG_ERRORS as exc:
            messagebox.showerror("Mod configs", str(exc), parent=self)
