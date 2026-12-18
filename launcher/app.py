"""ProgressorApp (the main Tk window: __init__, styles, close) and main(). Feature methods live in the ui_* mixins."""
from __future__ import annotations

import os
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import BooleanVar, messagebox, ttk

from .config import (
    APP_NAME,
    APP_VERSION,
    AUTO_FOLDER_WATCH,
    AUTO_PACK_CHECK,
    DEFAULT_STEAMCMD_WORKERS,
    DLC_PACKAGES,
    FOLDER_WATCH_INTERVAL_MS,
    UPDATE_READY_ENV,
)
from .updater import LauncherUpdate, confirm_launcher_startup
from .system import (
    CACHE_PATH,
    acquire_single_instance,
    asset_path,
    release_single_instance,
    show_single_instance_warning,
    use_system_certificates,
)
from .models import ModRow, ScanResult, SortResult, WorkshopItem
from .steam_paths import (
    default_mods_config_path,
    default_workshop_path,
    find_steamcmd,
    mods_for_executable,
    resolved_executable_path,
    startup_local_mods_path,
)
from .theme import (
    Canvas2D,
    Rim,
    UI_FONT,
    apply_window_title_bar,
    rim_box_image,
    stretch_skin,
    ui_glyph,
)
from .mod_state import load_settings
from .scanning import normalize_excluded_dlcs
from .steam_ugc import STEAM_UGC_ARG, run_steam_ugc_helper
from .steam_downloads import SteamDownloadTracker
from .dialogs import MISSING_MOD_ACTIONS, SteamJob
from .ui_layout import LayoutMixin
from .ui_configs import ConfigMixin
from .ui_mod_lists import ModListsMixin
from .ui_details import DetailsMixin
from .ui_settings import SettingsMixin
from .ui_steam import SteamActionsMixin
from .ui_tasks import TasksMixin
from .ui_pack_updates import PackUpdatesMixin
from .ui_load_order import LoadOrderMixin


class ProgressorApp(LayoutMixin, ConfigMixin, ModListsMixin, DetailsMixin, SettingsMixin, SteamActionsMixin, TasksMixin, PackUpdatesMixin, LoadOrderMixin, tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(APP_NAME)
        if sys.platform == "win32":
            self.iconbitmap(default=str(asset_path("assets/launcher.ico")))
        elif sys.platform != "darwin" or not getattr(sys, "frozen", False):
            self.iconphoto(True, ui_glyph(self, "launcher"))
        width = min(1440, max(960, self.winfo_screenwidth() - 96))
        height = min(840, max(580, self.winfo_screenheight() - 100))
        self.geometry(f"{width}x{height}")
        self.minsize(960, 580)
        self.configure(bg=Rim.BG)

        saved_settings = load_settings()
        self.workshop_path = tk.StringVar(
            value=str(saved_settings.get("workshop_path") or default_workshop_path())
        )
        self.rimworld_path = tk.StringVar(value=saved_settings.get("rimworld_path", ""))
        local = saved_settings.get("local_mods_path")
        if self.rimworld_path.get() and (not local or not Path(local).is_dir()):
            local = mods_for_executable(Path(self.rimworld_path.get()))
        else:
            local = startup_local_mods_path(local, Path(self.workshop_path.get()))
        self.local_mods_path = tk.StringVar(value=str(local))
        self.mods_config_path = tk.StringVar(
            value=str(saved_settings.get("mods_config_path") or default_mods_config_path())
        )
        configured_steamcmd = resolved_executable_path(saved_settings.get("steamcmd_path"))
        detected_steamcmd = configured_steamcmd or find_steamcmd()
        self.steamcmd_path = tk.StringVar(
            value=str(detected_steamcmd or "")
        )
        self.auto_activate_after_download = BooleanVar(value=True)
        self.auto_update_on_launch = BooleanVar(
            value=saved_settings.get("auto_update_on_launch") is True
        )
        self.fast_subscribe = tk.BooleanVar(value=saved_settings.get("fast_subscribe", False))
        self.importing_workshop = False
        self.steamcmd_workers = tk.IntVar(value=int(saved_settings.get("steamcmd_workers", DEFAULT_STEAMCMD_WORKERS)))
        # Set while SteamCMD downloads run: Stop downloads sets it (see TasksMixin.stoppable_downloads).
        self.steamcmd_stop: threading.Event | None = None
        self.close_after_downloads = False
        self.exclude_cosmetics = BooleanVar(value=saved_settings.get("exclude_cosmetics") is True)
        self.show_game_filter = BooleanVar(value=saved_settings.get("show_game_filter") is True)
        self.check_pack_on_launch = BooleanVar(value=saved_settings.get("check_pack_on_launch") is not False)
        self.details_side = tk.StringVar(value="left" if saved_settings.get("details_side") == "left" else "right")
        self.config_layout = tk.StringVar(value=saved_settings.get("config_layout", "popup"))
        self.config_panel_open = BooleanVar(value=saved_settings.get("config_panel_open", True))
        # auto: collapsed at start and opens when you click a mod. open / closed: what you last chose with the handle.
        saved_panel = saved_settings.get("details_panel")
        self.details_panel = tk.StringVar(value=saved_panel if saved_panel in ("auto", "open", "closed") else "auto")
        saved_action = saved_settings.get("missing_mods_action")
        self.missing_mods_action = tk.StringVar(value=saved_action if saved_action in MISSING_MOD_ACTIONS else "ask")
        self.confirm_removal = BooleanVar(value=saved_settings.get("confirm_removal") is not False)
        saved_dlc_exclusions = normalize_excluded_dlcs(saved_settings.get("excluded_dlcs", []))
        self.dlc_choices = {package: BooleanVar(value=package in saved_dlc_exclusions) for package in DLC_PACKAGES}
        self.dlc_checkbuttons = []
        self.current_result: ScanResult | None = None
        self._busy = False
        self.launcher_update: LauncherUpdate | None = None
        self.update_in_progress = False
        self.update_label = tk.StringVar(value="")
        self.current_sort_result: SortResult | None = None
        self.current_rows: list[ModRow] = []
        self.load_order_rows: list[ModRow] = []
        self.library_entries = ([], [], [])
        self.search_matches = {}
        self.last_library_filter = None
        self.mod_search = tk.StringVar(value="")
        self.list_filters: dict[str, set[str]] = {"active": set(), "inactive": set(), "missing": set()}
        self.busy_message = tk.StringVar(value="")
        self.row_item_ids: dict[str, str] = {}
        self.logo_image: tk.PhotoImage | None = None
        self.mod_context_menu: tk.Menu | None = None
        self.mod_search_after_id: str | None = None
        self.main_pane: ttk.PanedWindow | None = None
        self.mod_table_frame: ttk.Frame | None = None
        self.row_records = {}
        self.selected_tree = None
        self.log_visible = False
        self._activity_lock = threading.Lock()
        self._activity_lines = []
        self._activity_scheduled = False
        self.inactive_sort_column = "attention"
        self.inactive_sort_reverse = False
        self.library_summary = tk.StringVar(value="Loading your mod library…")
        self.active_count = tk.StringVar(value="Active")
        self.inactive_count = tk.StringVar(value="Inactive Mods")
        self.missing_count = tk.StringVar(value="Missing Mods")
        self.detail_title = tk.StringVar(value="Select a mod")
        self.detail_subtitle = tk.StringVar(value="Details, requirements and actions")
        self.pack_check_running = False
        self.pending_pack_items: dict[str, WorkshopItem] | None = None
        # Fresh contents of your homebrew collections from the last check: collection ID -> (title, items).
        self.pending_homebrew: dict[str, tuple[str, dict[str, WorkshopItem]]] = {}
        # Mods subscribed again after a removal: the empty-folder sweep leaves them to Steam.
        self.sweep_skip: set[str] = set()
        # Steam and SteamCMD actions clicked while one is running wait here (see queue_steam_job).
        self.steam_queue: list[SteamJob] = []
        self.steam_running: SteamJob | None = None
        self.steam_runner_active = False
        self.steam_lock = threading.Lock()
        self.steam_failures: list[str] = []
        self.steam_subscribed_done: list[str] = []
        self.steam_removed: list[str] = []
        self.steam_pending: list[str] = []  # Unsubscribed, waiting for Steam to let go (see watch_pending_removals).
        self.pending_removals: dict[str, float] = {}
        self.pending_removal_check_scheduled = False
        # Subscribed mods Steam is still downloading (see follow_steam_downloads).
        self.download_tracker: SteamDownloadTracker | None = None
        self.download_marks: dict[str, str] = {}
        self.download_summary = ""
        self.download_reported: set[str] = set()
        self.app_closing = False
        self.save_mod_titles: dict[str, str] = {}  # Names of mods a loaded save used that are not installed.
        self.pack_button_state = "idle"
        self.pack_spinner: list = []
        self.pack_spinner_index = 0

        self.scan_revision = 0
        def settings_changed(*_):
            self.scan_revision += 1
        for variable in (self.workshop_path, self.local_mods_path, self.mods_config_path, self.rimworld_path,
                         self.exclude_cosmetics, *self.dlc_choices.values()):
            variable.trace_add("write", settings_changed)
        self._build_ui()
        self.mods_config_path.trace_add("write", lambda *_: self.refresh_config_panel())
        # Every window with a title bar (this one, Settings, dialogs) gets the navy title bar.
        for window_class in ("Tk", "Toplevel"):
            self.bind_class(window_class, "<Map>", self.window_mapped, add="+")
        self.protocol("WM_DELETE_WINDOW", self.close_app)
        self.setup_mac_app_menu()
        if self.finish_import_button.winfo_manager():
            self.after_idle(lambda: messagebox.showwarning(
                "Unfinished Steam import",
                "Open Steam and sign in to the original account. Choose Settings > Advanced > Finish import "
                "to check the interrupted subscriptions.", parent=self))
        self.after(1, self.load_installed_on_startup)
        self.folder_snapshot: frozenset | None = None
        self.folder_change_seen: frozenset | None = None
        self.folder_read = None
        self.watched_result = None
        self.folder_watch_timer = None
        if AUTO_FOLDER_WATCH:
            self.folder_watch_timer = self.after(FOLDER_WATCH_INTERVAL_MS, self.watch_mod_folders)
        # On first run the startup load fetches the live pack itself, so there's nothing to compare yet.
        if AUTO_PACK_CHECK and self.check_pack_on_launch.get() and CACHE_PATH.exists():
            self.after(400, self.start_pack_update_check)
        if getattr(sys, "frozen", False):
            self.after(600, self.start_update_check)

    def window_mapped(self, event) -> None:
        """Give each new window the navy title bar once, after Tk has finished placing it."""
        window = event.widget
        if isinstance(window, (tk.Tk, tk.Toplevel)) and not getattr(window, "_rim_title_bar", False):
            window._rim_title_bar = True
            window.after_idle(apply_window_title_bar, window)

    def _configure_styles(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        self.configure(bg=Rim.BG)
        images = self._theme_images = {}

        def box(name, fill, edge, *, radius=Rim.RADIUS):
            small = rim_box_image(self, fill, edge, radius=radius)
            images[name] = stretch_skin(self, small, 192, 40)
            return images[name]

        def element(name, states, border, **options):
            default, *rest = states
            style.element_create(name, "image", default, *rest, border=border, sticky="nsew", **options)

        # Buttons: slate fill, thin grey edge, small rounded corners. Hover brightens the edge like RimWorld.
        for key, fill, edge, hover, hover_edge in (
            ("Button", Rim.BUTTON, Rim.BUTTON_EDGE, Rim.BUTTON_HOVER, Rim.BUTTON_HOVER_EDGE),
            ("Accent", Rim.ACCENT, Rim.ACCENT_EDGE, Rim.ACCENT_HOVER, Rim.FOCUS),
            ("Found", Rim.FOUND, Rim.FOUND_EDGE, Rim.FOUND_HOVER, "#ffd58a"),
            ("Update", "#2365dc", "#8bb7ff", "#2870f3", "#d4e1ff"),
            ("Danger", Rim.DANGER, Rim.DANGER_EDGE, Rim.DANGER_HOVER, Rim.DANGER_HOVER_EDGE),
        ):
            element(f"Rim.{key}.border", (
                box(f"{key}.normal", fill, edge),
                ("disabled", box(f"{key}.disabled", Rim.BUTTON_DISABLED, Rim.BUTTON_DISABLED_EDGE)),
                ("pressed", box(f"{key}.pressed", Rim.BUTTON_PRESSED, hover_edge)),
                ("active", box(f"{key}.hover", hover, hover_edge)),
                ("focus", box(f"{key}.focus", fill, Rim.FOCUS)),
            ), border=Rim.RADIUS + 2, width=16, height=16)
            layout = [(f"Rim.{key}.border", {"sticky": "nsew", "children": [
                ("Button.padding", {"sticky": "nsew", "children": [("Button.label", {"sticky": "nsew"})]})]})]
            for name in {"Button": ("TButton",), "Accent": ("Accent.TButton", "CompactAccent.TButton", "PanelAccent.TButton", "RowAccent.TButton"),
                         "Found": ("PackFound.TButton",), "Update": ("LauncherUpdate.TButton",),
                         "Danger": ("PanelDanger.TButton",)}[key]:
                style.layout(name, layout)

        # Text fields: dark fill, grey edge, cyan edge while typing.
        element("Rim.Field.border", (
            box("Field.normal", Rim.FIELD, Rim.FIELD_EDGE, radius=2),
            ("disabled", box("Field.disabled", Rim.BUTTON_DISABLED, Rim.BUTTON_DISABLED_EDGE, radius=2)),
            ("focus", box("Field.focus", Rim.FIELD, Rim.FOCUS, radius=2)),
        ), border=4, width=16, height=16)
        style.layout("TEntry", [("Rim.Field.border", {"sticky": "nsew", "children": [
            ("Entry.padding", {"sticky": "nsew", "children": [("Entry.textarea", {"sticky": "nsew"})]})]})])
        arrow = Canvas2D(20, 14)
        arrow.line([(6, 5), (10, 9), (14, 5)], 1.8, Rim.MUTED)
        images["Combo.arrow"] = arrow.photo(self)
        style.element_create("Rim.Combobox.downarrow", "image", images["Combo.arrow"], sticky="")
        style.layout("TCombobox", [("Rim.Field.border", {"sticky": "nsew", "children": [
            ("Rim.Combobox.downarrow", {"side": "right", "sticky": "ns"}),
            ("Combobox.padding", {"sticky": "nsew", "children": [("Combobox.textarea", {"sticky": "nsew"})]})]})])

        # The platform fills large panels in one pass. An image element tiles its
        # center across the entire panel, even when children cover most of it.
        style.layout("Panel.TFrame", style.layout("TFrame"))

        # The trough spans the full viewport and is painted on every scroll.
        # Clam fills it directly and keeps the thumb's hit area usable.
        style.layout("Vertical.TScrollbar", [("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [
            ("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nsew"})]})])
        style.configure("Vertical.TScrollbar", arrowsize=12, gripcount=0, background=Rim.SCROLL_THUMB,
                        troughcolor=Rim.SCROLL_TRACK, bordercolor=Rim.PANEL,
                        lightcolor=Rim.SCROLL_THUMB, darkcolor=Rim.SCROLL_THUMB)
        for option in ("background", "lightcolor", "darkcolor"):
            style.map("Vertical.TScrollbar", **{option: [("pressed", Rim.SCROLL_THUMB_HOVER),
                                                        ("active", Rim.SCROLL_THUMB_HOVER)]})

        # Check boxes and radio buttons, drawn the way RimWorld draws them: a green tick or a red cross.
        def check_image(on: bool, disabled: bool) -> tk.PhotoImage:
            canvas = Canvas2D(26, 18)
            canvas.rounded_rect(1, 1, 18, 18, 3, Rim.BUTTON_DISABLED if disabled else Rim.FIELD,
                                Rim.BUTTON_DISABLED_EDGE if disabled else Rim.BUTTON_EDGE)
            if on:
                canvas.line([(5, 9.5), (8.3, 13), (14.2, 5.6)], 2.6, "#4f7a45" if disabled else "#5fd35a")
            else:
                color = "#6a4744" if disabled else "#d2483f"
                canvas.line([(6, 6), (13, 13)], 2.2, color)
                canvas.line([(13, 6), (6, 13)], 2.2, color)
            return canvas.photo(self)

        def radio_image(on: bool, disabled: bool) -> tk.PhotoImage:
            canvas = Canvas2D(26, 18)
            canvas.circle(9.5, 9.5, 8, Rim.BUTTON_DISABLED if disabled else Rim.FIELD,
                          Rim.BUTTON_DISABLED_EDGE if disabled else Rim.BUTTON_EDGE)
            if on:
                canvas.circle(9.5, 9.5, 4, Rim.DIM if disabled else Rim.FOCUS)
            return canvas.photo(self)

        for key, draw in (("Check", check_image), ("Radio", radio_image)):
            for on in (True, False):
                for disabled in (True, False):
                    images[f"{key}.{on}.{disabled}"] = draw(on, disabled)
            element(f"Rim.{key}.indicator", (
                images[f"{key}.False.False"],
                ("selected disabled", images[f"{key}.True.True"]),
                ("disabled", images[f"{key}.False.True"]),
                ("selected", images[f"{key}.True.False"]),
            ), border=0)
            widget = "Checkbutton" if key == "Check" else "Radiobutton"
            style.layout(f"T{widget}", [(f"{widget}.padding", {"sticky": "nsew", "children": [
                (f"Rim.{key}.indicator", {"side": "left", "sticky": ""}),
                (f"{widget}.focus", {"side": "left", "sticky": "w", "children": [(f"{widget}.label", {"sticky": "nsew"})]})]})])

        base_font = (UI_FONT, 10)
        style.configure(".", background=Rim.BG, foreground=Rim.BODY, fieldbackground=Rim.FIELD, font=base_font,
                        selectbackground=Rim.SELECT, selectforeground=Rim.TEXT, insertcolor=Rim.TEXT,
                        bordercolor=Rim.PANEL_EDGE, lightcolor=Rim.BG, darkcolor=Rim.BG, troughcolor=Rim.SCROLL_TRACK)
        style.configure("TFrame", background=Rim.BG)
        style.configure("Panel.TFrame", background=Rim.PANEL, bordercolor=Rim.PANEL_EDGE,
                        lightcolor=Rim.PANEL_EDGE, darkcolor=Rim.PANEL_EDGE, relief="solid", borderwidth=1)
        style.configure("TLabel", background=Rim.BG, foreground=Rim.BODY)
        style.configure("TLabelframe", background=Rim.PANEL, padding=12)
        style.configure("TLabelframe.Label", background=Rim.BG, foreground=Rim.GOLD, font=(UI_FONT, 10, "bold"))
        style.configure("TButton", foreground=Rim.TEXT, padding=(12, 6), anchor="center", font=base_font, width=-6)
        style.map("TButton", foreground=[("disabled", Rim.DIM), ("active", Rim.TEXT)])
        for name in ("Accent.TButton", "CompactAccent.TButton", "PackFound.TButton", "LauncherUpdate.TButton"):
            style.map(name, foreground=[("disabled", Rim.DIM), ("!disabled", Rim.TEXT)])
        style.configure("LauncherUpdate.TButton", font=(UI_FONT, 11, "bold"), padding=(14, 8))
        style.configure("Accent.TButton", foreground=Rim.TEXT)
        style.configure("Compact.TButton", padding=(8, 6))
        style.configure("Small.TButton", padding=(8, 2), font=(UI_FONT, 9))
        style.configure("Row.TButton", padding=(9, 3), font=(UI_FONT, 9))
        style.configure("RowAccent.TButton", padding=(9, 3), font=(UI_FONT, 9))
        style.map("RowAccent.TButton", foreground=[("disabled", Rim.DIM), ("!disabled", Rim.TEXT)])
        style.configure("Row.TLabel", background=Rim.PANEL, foreground=Rim.TEXT, font=(UI_FONT, 10))
        style.configure("RowNote.TLabel", background=Rim.PANEL, foreground=Rim.MUTED, font=(UI_FONT, 9))
        style.configure("RowHead.TLabel", background=Rim.PANEL, foreground=Rim.GOLD, font=(UI_FONT, 9, "bold"))
        style.configure("RowGroup.TLabel", background=Rim.PANEL, foreground=Rim.TEXT, font=(UI_FONT, 11, "bold"))
        style.configure("CompactAccent.TButton", padding=(9, 6))
        style.configure("PackFound.TButton", padding=(8, 6))
        style.configure("PackCheck.TButton", padding=(9, 6))
        style.configure("Big.TButton", padding=(18, 8), font=(UI_FONT, 11, "bold"))
        style.configure("TCheckbutton", background=Rim.BG, foreground=Rim.BODY, padding=(0, 2))
        style.configure("TRadiobutton", background=Rim.BG, foreground=Rim.BODY, padding=(0, 2))
        for name in ("TCheckbutton", "TRadiobutton"):
            style.map(name, background=[("active", Rim.BG)], foreground=[("disabled", Rim.DIM), ("active", Rim.TEXT)])
        style.configure("TEntry", foreground=Rim.TEXT, padding=(7, 5))
        style.configure("TCombobox", foreground=Rim.TEXT, padding=(7, 4), background=Rim.FIELD, arrowcolor=Rim.MUTED,
                        bordercolor=Rim.FIELD, lightcolor=Rim.FIELD, darkcolor=Rim.FIELD, arrowsize=13)
        style.map("TCombobox", foreground=[("readonly", Rim.TEXT)], fieldbackground=[("readonly", Rim.FIELD)],
                  selectbackground=[("readonly", Rim.FIELD)], selectforeground=[("readonly", Rim.TEXT)],
                  background=[("active", Rim.FIELD), ("pressed", Rim.FIELD)], arrowcolor=[("active", Rim.TEXT)])
        self.option_add("*TCombobox*Listbox.background", Rim.PANEL)
        self.option_add("*TCombobox*Listbox.foreground", Rim.BODY)
        self.option_add("*TCombobox*Listbox.selectBackground", Rim.SELECT)
        self.option_add("*TCombobox*Listbox.selectForeground", Rim.TEXT)
        self.option_add("*TCombobox*Listbox.font", base_font)
        style.configure("Treeview", background=Rim.PANEL, foreground=Rim.BODY, fieldbackground=Rim.PANEL, bordercolor=Rim.PANEL_EDGE,
                        lightcolor=Rim.PANEL, darkcolor=Rim.PANEL, borderwidth=0, rowheight=30)
        style.configure("Treeview.Heading", background=Rim.PANEL_HEADER, foreground=Rim.MUTED, padding=(8, 8), relief="flat",
                        font=(UI_FONT, 9, "bold"))
        style.map("Treeview", background=[("selected", Rim.SELECT)], foreground=[("selected", Rim.TEXT)])
        style.configure("Section.TLabel", foreground=Rim.MUTED, font=(UI_FONT, 9, "bold"))
        style.configure("TPanedwindow", background=Rim.BG)
        style.configure("Sash", sashthickness=8, gripcount=0, background=Rim.BG, lightcolor=Rim.BG, bordercolor=Rim.BG)
        style.configure("Muted.TLabel", foreground=Rim.MUTED)
        style.configure("Title.TLabel", font=(UI_FONT, 13), foreground=Rim.TEXT)
        style.configure("Panel.TLabel", background=Rim.PANEL, foreground=Rim.BODY)
        style.configure("PanelMuted.TLabel", background=Rim.PANEL, foreground=Rim.MUTED)
        style.configure("PanelTitle.TLabel", background=Rim.PANEL, foreground=Rim.TEXT, font=(UI_FONT, 13))
        style.configure("PanelDanger.TButton", foreground="#f3d6d2")
        style.configure("TScrollbar", troughcolor=Rim.SCROLL_TRACK)
        style.configure("Panel.TCheckbutton", background=Rim.PANEL)
        style.configure("Panel.TCombobox", foreground=Rim.TEXT, padding=(7, 3), arrowsize=13)
        # Rounded images leave their corners to the widget background, which clam would otherwise turn light grey
        # for disabled or hovered widgets. Pin it to the colour each widget sits on.
        every_state = ("disabled", "active", "pressed", "focus", "readonly", "selected", "alternate", "!disabled")
        for name, color in (("TButton", Rim.BG), ("Accent.TButton", Rim.BG), ("CompactAccent.TButton", Rim.BG),
                            ("PackFound.TButton", Rim.BG), ("LauncherUpdate.TButton", "#17345c"), ("Big.TButton", Rim.BG),
                            ("Panel.TButton", Rim.PANEL), ("PanelAccent.TButton", Rim.PANEL), ("PanelDanger.TButton", Rim.PANEL), ("TEntry", Rim.BG),
                            ("Row.TButton", Rim.PANEL), ("RowAccent.TButton", Rim.PANEL),
                            ("TCombobox", Rim.BG), ("TCheckbutton", Rim.BG), ("TRadiobutton", Rim.BG),
                            ("Panel.TCheckbutton", Rim.PANEL)):
            style.configure(name, background=color)
            style.map(name, background=[(state, color) for state in every_state])
        for name, color in (("TCombobox", Rim.BG), ("Panel.TCombobox", Rim.PANEL)):
            style.map(name, fieldbackground=[("readonly", Rim.FIELD)], foreground=[("readonly", Rim.TEXT)],
                      selectbackground=[("readonly", Rim.FIELD)], selectforeground=[("readonly", Rim.TEXT)],
                      background=[(state, color) for state in every_state])

    def setup_mac_app_menu(self) -> None:
        """macOS: the app menu's About and Settings… (Cmd+,) items, Quit (Cmd+Q) through close_app so
        settings are saved, and Cmd+W / Cmd+M for the front window."""
        if sys.platform != "darwin":
            return
        try:
            self.createcommand("tkAboutDialog", self.show_about)
            self.createcommand("::tk::mac::ShowPreferences", lambda *_args: self.show_settings())
            self.createcommand("::tk::mac::Quit", self.close_app)
        except tk.TclError:
            return
        self.bind_all("<Command-w>", self.close_front_window, add="+")
        self.bind_all("<Command-m>", lambda _event: (self.iconify(), "break")[1], add="+")

    def show_about(self) -> None:
        messagebox.showinfo(
            f"About {APP_NAME}",
            f"{APP_NAME}\nVersion {APP_VERSION}\n\nThe launcher for the Progression RimWorld modpack.",
            parent=self,
        )

    def close_front_window(self, event=None) -> str:
        """Cmd+W closes a dialog the way its close button does, and minimizes the main window
        (Cmd+Q quits), so a stray Cmd+W never drops running Steam work."""
        widget = getattr(event, "widget", None)
        window = widget.winfo_toplevel() if isinstance(widget, tk.Misc) else self
        if window is self:
            self.iconify()
            return "break"
        handler = window.protocol("WM_DELETE_WINDOW")
        if handler:
            self.tk.call(handler)
        else:
            window.destroy()
        return "break"

    def destroy(self) -> None:
        self.app_closing = True
        if getattr(self, "config_timer", None) is not None:
            self.after_cancel(self.config_timer)
            self.config_timer = None
        if getattr(self, "folder_watch_timer", None) is not None:
            self.after_cancel(self.folder_watch_timer)
            self.folder_watch_timer = None
        super().destroy()

    def close_app(self) -> None:
        if self.importing_workshop:
            messagebox.showinfo("Finishing Steam subscriptions", "Wait for Steam to reopen and the import to finish before quitting.", parent=self)
            return
        if self.update_in_progress:
            return
        if self.steamcmd_stop is not None:
            # SteamCMD would keep running on its own after the launcher closes, so stop it first.
            if not self.close_after_downloads:
                if not messagebox.askyesno("SteamCMD is downloading",
                                           "Stop the downloads and quit? Completed mods are saved first, "
                                           "so this may take a while.",
                                           icon="warning", parent=self):
                    return
                self.close_after_downloads = True
                self.stop_downloads()
            return  # stoppable_downloads quits once SteamCMD has stopped.
        if self.close_after_downloads:
            with self.steam_lock:
                self.steam_queue.clear()
        elif self.steam_running is not None or self.steam_queue:
            queued = self.queued_steam_count()
            waiting = f" and {queued} more {'are' if queued != 1 else 'is'} queued" if queued else ""
            if not messagebox.askyesno("Steam actions still running",
                                       f"A Steam action is still running{waiting}. Quit anyway? Queued actions won't run.",
                                       icon="warning", parent=self):
                return
            with self.steam_lock:
                self.steam_queue.clear()
        self.app_closing = True  # Steam keeps downloading on its own; there's no need to wait for it.
        self.save_configured_paths()
        self.destroy()


def main() -> int:
    use_system_certificates()
    if len(sys.argv) > 1 and sys.argv[1] == STEAM_UGC_ARG:
        return run_steam_ugc_helper(sys.argv[2:])
    update_marker = os.environ.pop(UPDATE_READY_ENV, "")
    if sys.platform not in {"win32", "darwin", "linux"}:
        print("Progression Launcher supports Windows, macOS and Linux. Other OSes may need manual setup.")
    acquired, existing_processes = acquire_single_instance()
    if not acquired:
        show_single_instance_warning(existing_processes)
        return 1
    try:
        app = ProgressorApp()
        if update_marker:
            def confirm_window(event) -> None:
                if event.widget is app:
                    app.after_idle(confirm_launcher_startup, Path(update_marker))

            app.bind("<Map>", confirm_window, add="+")
        app.mainloop()
        return 0
    finally:
        release_single_instance()
