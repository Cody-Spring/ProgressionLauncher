"""Main window construction (_build_ui), pane layout, details-side placement and the header/PLAY area."""
from __future__ import annotations

import sys
import tkinter as tk
import tkinter.font as tkfont
from pathlib import Path
from tkinter import ttk

from .config import DLC_PACKAGES, MAX_STEAMCMD_WORKERS, PACK_BUTTON_IDLE_TEXT
from .system import ACTIVITY_LOG_PATH, asset_path
from .theme import Rim, UI_FONT, rim_shape_image, ui_glyph
from .mod_state import config_package_ids
from .mods_config import raw_active_mods
from .widgets import (
    HoverTooltip,
    IconButton,
    PackStatus,
    PackStatusLine,
    ProgressButton,
    SettingsTabs,
    pack_status,
)
from .mod_list_view import ModListView
from .config_dialogs import ConfigSidebar


class LayoutMixin:
    def _build_ui(self) -> None:
        self._configure_styles()
        self.columnconfigure(0, weight=1)
        self.rowconfigure(4, weight=1)

        header = ttk.Frame(self, padding=(20, 12, 20, 6))
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(2, weight=1)
        logo_path = asset_path("assets/header.png")
        if logo_path.exists():
            self.logo_image = tk.PhotoImage(master=self, file=str(logo_path))
            self.header_logo = tk.Label(header, image=self.logo_image, bg=Rim.BG, bd=0)
            self.header_logo.grid(row=0, column=0, rowspan=2, sticky="w")
            self.small_logo = self.logo_image.subsample(2)
        else:
            ttk.Label(header, text="PROGRESSION", font=(UI_FONT, 28, "bold"), foreground="#f2b35d").grid(row=0, column=0, rowspan=2, sticky="w")
        self.header = header
        header.bind("<Configure>", lambda _event: self.fit_header())
        self.header_buttons = header_buttons = ttk.Frame(header)
        header_buttons.grid(row=0, column=3, padx=(8, 12))
        header_buttons.bind("<Configure>", lambda _event: self.fit_header())
        # Shown only while SteamCMD downloads run (TasksMixin.stoppable_downloads).
        self.stop_downloads_button = ttk.Button(header_buttons, text="Stop downloads", command=self.stop_downloads,
                                                style="Compact.TButton", width=0)
        HoverTooltip(self.stop_downloads_button, lambda: "Stop the SteamCMD downloads. Mods already downloaded are kept; "
                                                         "completed mods are saved before stopping. "
                                                         "Start again any time to download the rest.")
        # Stop downloads takes this button's place while SteamCMD runs (it can't be used then anyway).
        self.local_updates_button = ttk.Button(header_buttons, text="Local mod updates",
                                               command=self.check_local_updates_clicked, style="Compact.TButton")
        HoverTooltip(self.local_updates_button, lambda: "Compare the mods in your local Mods folder with the Steam Workshop, "
                                                        "list the ones with newer versions and offer to download them with "
                                                        "SteamCMD.\nSteam updates the mods you subscribe to itself.")
        self.pack_update_button = ttk.Button(header_buttons, text=PACK_BUTTON_IDLE_TEXT, command=self.pack_update_button_clicked, style="Compact.TButton")
        self.pack_update_button.pack(side="left", padx=(0, 5))
        HoverTooltip(self.pack_update_button, self.pack_update_tooltip)
        self.settings_button = ttk.Button(header_buttons, text="Settings", command=self.show_settings, style="Compact.TButton", width=0)
        self.settings_button.pack(side="left")
        # Refresh rescans the mod folders, for mods downloaded outside the launcher or a Steam download that finished.
        self.refresh_button = IconButton(header_buttons, self.refresh_mod_lists)
        self.refresh_button.pack(side="left", padx=(5, 0))
        HoverTooltip(self.refresh_button, lambda: "Refresh the mod lists\nRescans your mod folders. New or removed mod folders are picked up automatically too.")
        self.play_button = ProgressButton(header, self.play_now)
        self.play_button.configure(width=self.PLAY_WIDTH)
        self.play_button.grid(row=0, column=4, sticky="e")
        self.play_status = pack_status(None)
        HoverTooltip(self.play_button, self.play_button_tooltip)
        # The pack status sits under PLAY NOW, right-aligned with it.
        self.summary_label = PackStatusLine(header)
        self.summary_label.grid(row=1, column=1, columnspan=4, sticky="new", pady=(6, 0))
        self.pack_status_line = self.summary_label
        HoverTooltip(self.summary_label, self.play_button_tooltip)
        self.library_summary.trace_add("write", lambda *_args: self.update_play_status())
        self.operation_label = ttk.Label(header, textvariable=self.busy_message, foreground="#f2b35d", width=1, anchor="e")
        self.operation_label.grid(row=1, column=1, columnspan=4, sticky="new", pady=(6, 0))
        self.operation_label.grid_remove()
        # The status and busy text share a row. Even a two-pixel change
        # here moves both panes and forces Tk to repaint the entire library.
        self.status_height = max(self.summary_label.HEIGHT, self.operation_label.winfo_reqheight()) + 6
        header.rowconfigure(1, minsize=self.status_height)

        self.update_banner = tk.Frame(header, bg="#17345c", highlightthickness=1,
                                      highlightbackground="#5997ef", highlightcolor="#5997ef")
        self.update_banner.grid(row=3, column=0, columnspan=5, sticky="ew", pady=(8, 3))
        self.update_banner.columnconfigure(0, weight=1)
        tk.Label(self.update_banner, textvariable=self.update_label, bg="#17345c", fg="#f0f6ff",
                 font=(UI_FONT, 12, "bold")).grid(row=0, column=0, sticky="w", padx=14, pady=8)
        self.update_button = ttk.Button(self.update_banner, command=self.choose_launcher_update,
                                        style="LauncherUpdate.TButton")
        self.update_button.grid(row=0, column=1, sticky="e", padx=(8, 10), pady=6)
        self.update_banner.grid_remove()
        self.config_banner = ttk.Frame(header)
        self.config_banner.grid(row=4, column=0, columnspan=5, sticky="ew", pady=(6, 0))
        self.config_review_button = ttk.Button(self.config_banner, text="Review configs",
                                               command=lambda: self.show_configs(review=True))
        self.config_review_button.pack(side="right")
        self.config_notice = ttk.Label(self.config_banner, width=1, anchor="e", foreground=Rim.GOLD)
        self.config_notice.pack(side="right", fill="x", expand=True, padx=10)
        self.config_banner.grid_remove()

        self.header_controls = ttk.Frame(self, padding=(20, 8, 20, 4))
        self.header_controls.grid(row=1, column=0, sticky="ew")
        self.header_controls.columnconfigure(0, weight=1)

        # Settings is one window with four tabs, built once and hidden, so the controls inside it
        # keep working while it is closed.
        self.settings_window = tk.Toplevel(self)
        self.settings_window.withdraw()
        self.settings_window.title("Settings")
        self.settings_window.configure(bg=Rim.BG)
        self.settings_window.transient(self)
        self.settings_window.resizable(False, False)
        self.settings_window.protocol("WM_DELETE_WINDOW", self.hide_settings)
        self.settings_window.bind("<Escape>", lambda _event: self.hide_settings())
        self.settings_body = ttk.Frame(self.settings_window, padding=(20, 18, 20, 16))
        self.settings_body.pack(fill="both", expand=True)
        self.settings_body.columnconfigure(0, weight=1)
        self.settings_built = False
        self.settings_tabs = SettingsTabs(self.settings_body)
        self.settings_tabs.grid(row=0, column=0, sticky="nsew")
        tab_padding = (2, 18, 2, 4)
        self.general_tab = ttk.Frame(self.settings_tabs, padding=tab_padding)
        self.locations_tab = ttk.Frame(self.settings_tabs, padding=tab_padding)
        self.homebrew_tab = ttk.Frame(self.settings_tabs, padding=tab_padding)
        self.advanced_frame = ttk.Frame(self.settings_tabs, padding=tab_padding)
        self.advanced_frame.columnconfigure(0, weight=1)
        for tab, label in ((self.general_tab, "General"), (self.locations_tab, "File Locations"),
                           (self.homebrew_tab, "Homebrew Packs"), (self.advanced_frame, "Advanced")):
            self.settings_tabs.add(tab, text=label)
        self.settings_tabs.on_change = self.settings_tab_changed

        self.locations_tab.columnconfigure(0, weight=1)
        ttk.Label(self.locations_tab, text="Play Now uses Steam by default. Browse for RimWorld to launch it directly "
                                           "and use its Mods folder. Auto Detect Paths restores Steam launch when installed.",
                  style="Muted.TLabel", wraplength=600, justify="left").grid(row=0, column=0, sticky="w", pady=(0, 12))
        paths = ttk.Frame(self.locations_tab)
        paths.grid(row=1, column=0, sticky="ew")
        paths.columnconfigure(1, weight=1)
        ttk.Label(paths, text="Steam Workshop Mods").grid(row=0, column=0, sticky="w", padx=(0, 8), pady=4)
        workshop_entry = ttk.Entry(paths, textvariable=self.workshop_path)
        workshop_entry.grid(row=0, column=1, sticky="ew", pady=4)
        workshop_entry.bind("<FocusOut>", lambda _event: self.save_configured_paths())
        ttk.Button(paths, text="Browse", command=self.choose_workshop).grid(row=0, column=2, padx=(8, 0), pady=4)
        ttk.Label(paths, text="ModsConfig").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=4)
        mods_config_entry = ttk.Entry(paths, textvariable=self.mods_config_path)
        mods_config_entry.grid(row=1, column=1, sticky="ew", pady=4)
        mods_config_entry.bind("<FocusOut>", lambda _event: self.save_configured_paths())
        ttk.Button(paths, text="Browse", command=self.choose_mods_config).grid(row=1, column=2, padx=(8, 0), pady=4)
        ttk.Label(paths, text="Local Mods").grid(row=2, column=0, sticky="w", padx=(0, 8), pady=4)
        local_mods_entry = ttk.Entry(paths, textvariable=self.local_mods_path)
        local_mods_entry.grid(row=2, column=1, sticky="ew", pady=4)
        local_mods_entry.bind("<FocusOut>", lambda _event: self.save_configured_paths())
        ttk.Button(paths, text="Browse", command=self.choose_local_mods).grid(row=2, column=2, padx=(8, 0), pady=4)
        ttk.Label(paths, text="SteamCMD").grid(row=3, column=0, sticky="w", padx=(0, 8), pady=4)
        steamcmd_entry = ttk.Entry(paths, textvariable=self.steamcmd_path)
        steamcmd_entry.grid(row=3, column=1, sticky="ew", pady=4)
        steamcmd_entry.bind("<FocusOut>", lambda _event: self.save_configured_paths())
        ttk.Button(paths, text="Browse", command=self.choose_steamcmd).grid(row=3, column=2, padx=(8, 0), pady=4)
        ttk.Label(paths, text="RimWorld executable").grid(row=4, column=0, sticky="w", padx=(0, 8), pady=4)
        ttk.Entry(paths, textvariable=self.rimworld_path, state="readonly").grid(row=4, column=1, sticky="ew", pady=4)
        ttk.Button(paths, text="Browse", command=self.choose_rimworld).grid(row=4, column=2, padx=(8, 0), pady=4)
        path_actions = ttk.Frame(paths)
        path_actions.grid(row=5, column=0, columnspan=3, sticky="e", pady=(10, 0))
        ttk.Button(path_actions, text="Install SteamCMD", command=self.install_steamcmd_for_user).pack(side="left")
        ttk.Button(path_actions, text="Auto Detect Paths", command=self.auto_detect_paths).pack(side="left", padx=(8, 0))
        options_row = ttk.Frame(self.advanced_frame)
        options_row.grid(row=0, column=0, sticky="w")
        ttk.Checkbutton(
            options_row,
            text="Auto-enable after download",
            variable=self.auto_activate_after_download,
        ).pack(side="left")
        ttk.Checkbutton(
            options_row,
            text="Auto-update on launch",
            variable=self.auto_update_on_launch,
            command=self.save_configured_paths,
        ).pack(side="left", padx=6)
        ttk.Checkbutton(
            options_row,
            text="Exclude Cosmetics pack",
            variable=self.exclude_cosmetics,
            command=self.cosmetics_setting_changed,
        ).pack(side="left", padx=6)
        dlc_options = ttk.Frame(self.advanced_frame)
        dlc_options.grid(row=1, column=0, sticky="w", pady=(8, 0))
        dlc_label = ttk.Label(dlc_options, text="Skip DLC:")
        dlc_label.pack(side="left", padx=(0, 4))
        HoverTooltip(dlc_label, lambda: "Checked DLC and mods that require it are excluded from the live profile, including pinned mods and their dependents. Your pins are remembered.")
        for package, label in DLC_PACKAGES.items():
            checkbox = ttk.Checkbutton(dlc_options, text=label, variable=self.dlc_choices[package], command=self.dlc_setting_changed)
            checkbox.pack(side="left", padx=3)
            self.dlc_checkbuttons.append(checkbox)
        steamcmd_options = ttk.Frame(self.advanced_frame)
        steamcmd_options.grid(row=2, column=0, sticky="w", pady=(10, 0))
        workers_label = ttk.Label(steamcmd_options, text="Parallel SteamCMD downloads:")
        workers_label.pack(side="left", padx=(0, 4))
        workers_box = ttk.Combobox(steamcmd_options, values=[str(count) for count in range(1, MAX_STEAMCMD_WORKERS + 1)],
                                   textvariable=self.steamcmd_workers, state="readonly", width=3)
        workers_box.pack(side="left")
        workers_box.bind("<<ComboboxSelected>>", lambda _event: self.save_configured_paths())
        workers_help = ("How many mods SteamCMD downloads at once. 1 downloads one mod at a time. "
                        "Each extra download runs its own copy of SteamCMD, set up once from Valve "
                        "in the launcher's data folder (about 160 MB each).")
        HoverTooltip(workers_label, lambda: workers_help)
        HoverTooltip(workers_box, lambda: workers_help)
        self.settings_local_updates_button = check_button = ttk.Button(
            steamcmd_options, text="Check local mods for updates", command=self.check_local_updates_clicked)
        HoverTooltip(check_button, lambda: "Compare the mods in your local Mods folder with the Steam Workshop and "
                                           "download newer versions with SteamCMD. Steam updates subscribed mods itself.")

        self.game_filter_checkbox = ttk.Checkbutton(
            self.advanced_frame, text="Show Game / DLC filter", variable=self.show_game_filter,
            command=self.game_filter_setting_changed)
        self.game_filter_checkbox.grid(row=3, column=0, sticky="w", pady=(8, 0))

        ttk.Checkbutton(
            self.advanced_frame, text="Offer fast Steam subscriptions (experimental)",
            variable=self.fast_subscribe, command=self.save_configured_paths,
        ).grid(row=4, column=0, sticky="w", pady=(10, 0))
        ttk.Label(self.advanced_frame, wraplength=590, justify="left",
                  text="Parallel downloads can greatly increase download speed for large batches. "
                       "Fast mode restarts Steam once after downloading. You can still subscribe normally."
                  ).grid(row=5, column=0, sticky="w", padx=(22, 0))

        self.finish_import_button = ttk.Button(self.advanced_frame, text="Finish import",
                                                command=self.recover_workshop_import)
        self.finish_import_button.grid(row=6, column=0, sticky="w", pady=(6, 0))
        self.update_import_recovery()

        self.workspace = ttk.Frame(self)
        self.workspace.grid(row=4, column=0, sticky="nsew", padx=20, pady=(8, 12))
        self.workspace.rowconfigure(0, weight=1)
        self.compact_panels = False
        self.panel_focus = "details"
        self.workspace.bind("<Configure>", lambda e: self.fit_panels(e.width))
        self.config_panel = ttk.Frame(self.workspace, style="Panel.TFrame", width=288, padding=(10, 12))
        self.config_panel.pack_propagate(False)
        self.config_sidebar = ConfigSidebar(self, self.config_panel)
        self.config_handle = self.panel_handle(self.workspace, self.toggle_config_panel,
            lambda: "Hide configs" if self.config_panel_visible() else "Show configs")
        main = ttk.Frame(self.workspace)
        self.main_pane = main
        main.rowconfigure(0, weight=1)

        inspector = ttk.Frame(main, width=self.DETAILS_WIDTH, style="Panel.TFrame", padding=(14, 12, 14, 14))
        inspector.grid_propagate(False)
        inspector.columnconfigure(0, weight=1)
        inspector.rowconfigure(5, weight=1)
        ttk.Label(inspector, text="MOD DETAILS", style="PanelMuted.TLabel").grid(row=0, column=0, sticky="w", pady=(0, 10))
        # The preview sits in a thin frame that spans the panel; narrow images are letterboxed on the darker fill.
        self.detail_preview = tk.Label(inspector, bg=Rim.LOG, bd=0, highlightthickness=1,
                                       highlightbackground=Rim.PANEL_EDGE, highlightcolor=Rim.PANEL_EDGE)
        self.detail_preview.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        self.detail_preview.grid_remove()
        self.detail_placeholder = tk.Label(inspector, text="No preview image", bg=Rim.LOG, fg=Rim.MUTED, bd=0, pady=6,
                                           font=(UI_FONT, 9), highlightthickness=1,
                                           highlightbackground=Rim.PANEL_EDGE, highlightcolor=Rim.PANEL_EDGE)
        self.detail_placeholder.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        self.detail_placeholder.grid_remove()
        self.preview_cache: dict[tuple[Path, int, int], tk.PhotoImage | None] = {}
        self.preview_timer = None
        self.preview_read = None
        self.preview_path = None
        self.detail_title_label = ttk.Label(inspector, textvariable=self.detail_title, style="PanelTitle.TLabel", wraplength=250)
        self.detail_title_label.grid(row=2, column=0, sticky="ew")
        # Status and source pills, then a muted "by Author · 1.5, 1.6" byline.
        badges = tk.Frame(inspector, bg=Rim.PANEL)
        badges.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        self.detail_badges = badges
        self.detail_status_pill = tk.Canvas(badges, height=22, width=10, bg=Rim.PANEL, highlightthickness=0, bd=0)
        self.detail_source_pill = tk.Canvas(badges, height=22, width=10, bg=Rim.PANEL, highlightthickness=0, bd=0)
        self.detail_pill_font = tkfont.Font(family=UI_FONT, size=9)
        self.detail_subtitle_label = ttk.Label(inspector, textvariable=self.detail_subtitle, style="PanelMuted.TLabel", wraplength=250)
        self.detail_subtitle_label.grid(row=4, column=0, sticky="ew", pady=(6, 10))
        body = tk.Frame(inspector, bg=Rim.PANEL)
        body.grid(row=5, column=0, sticky="nsew")
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)
        self.detail_text = tk.Text(body, wrap="word", width=27, height=10, bg=Rim.PANEL, fg="#b9c1c8", relief="flat", borderwidth=0,
                                   highlightthickness=0, font=(UI_FONT, 10), state="disabled", cursor="arrow",
                                   padx=0, pady=0, spacing1=1, spacing3=1, tabs=(84,), selectbackground=Rim.SELECT)
        self.detail_text.grid(row=0, column=0, sticky="nsew")
        self.detail_scroll = ttk.Scrollbar(body, orient="vertical", command=self.detail_text.yview)
        def detail_scrolled(first, last):
            self.detail_scroll.set(first, last)
            if float(first) <= 0 and float(last) >= 1:
                self.detail_scroll.grid_remove()
            else:
                self.detail_scroll.grid(row=0, column=1, sticky="ns", padx=(6, 0))
        self.detail_text.configure(yscrollcommand=detail_scrolled)
        self.configure_detail_tags()
        self.detail_links: dict[str, object] = {}
        links = tk.Frame(inspector, bg=Rim.PANEL)
        links.grid(row=6, column=0, sticky="ew", pady=(10, 0))
        links.columnconfigure((0, 1), weight=1, uniform="links")
        self.workshop_button = ttk.Button(links, text="Workshop ↗", command=self.open_selected_workshop_in_steam, state="disabled", style="Panel.TButton")
        self.workshop_button.grid(row=0, column=0, sticky="ew", padx=(0, 3))
        self.workshop_shift_click = False
        self.workshop_button.bind("<Button-1>", lambda event: setattr(self, "workshop_shift_click", bool(event.state & 0x0001)), add="+")
        HoverTooltip(self.workshop_button, lambda: "Open this mod's Workshop page in the Steam app.\nShift-click to open it in your browser instead.")
        self.folder_button = ttk.Button(links, text="Mod folder", command=self.open_selected_mod_folder, state="disabled", style="Panel.TButton")
        self.folder_button.grid(row=0, column=1, sticky="ew", padx=(3, 0))
        HoverTooltip(self.folder_button, lambda: "Open the mod's folder on this PC.")
        self.subscribe_button = ttk.Button(inspector, text="Subscribe on Steam", command=self.toggle_selected_subscription, state="disabled", style="PanelAccent.TButton")
        self.subscribe_button.grid(row=7, column=0, sticky="ew", pady=(6, 0))
        HoverTooltip(self.subscribe_button, self.subscribe_button_tooltip)
        self.inspector = inspector
        self.details_visible = self.details_panel.get() == "open"
        # A slim handle between the lists and the details panel. Click it to hide or show the panel.
        self.details_handle = self.panel_handle(main, self.toggle_details,
            lambda: "Hide mod details" if self.details_shown() else "Show mod details")
        main.bind("<Configure>", lambda event: self.fit_details_width(event.width))

        right = ttk.Frame(main)
        self.mod_table_frame = right
        right.columnconfigure(0, weight=1)
        right.rowconfigure(2, weight=1)
        filters = ttk.Frame(self.header_controls)
        filters.grid(row=0, column=0, sticky="ew")
        filters.columnconfigure(1, weight=1)
        ttk.Label(filters, text="Find mods", style="Muted.TLabel").grid(row=0, column=0, padx=(0, 8))
        self.search_entry = ttk.Entry(filters, textvariable=self.mod_search, width=12)
        self.search_entry.grid(row=0, column=1, sticky="ew")
        HoverTooltip(self.search_entry, lambda: "Find by name, Workshop ID or package ID")
        self.search_entry.bind("<Escape>", lambda _event: self.clear_mod_search())
        self.search_clear = tk.Label(filters, text="✕", bg=Rim.FIELD, fg=Rim.MUTED, cursor="hand2", font=(UI_FONT, 9))
        self.search_clear.bind("<Button-1>", lambda _event: self.clear_mod_search())
        self.mod_search.trace_add("write", lambda *_args: self.schedule_mod_search())
        self.bind("<Control-f>", self.focus_mod_search)
        if sys.platform == "darwin":
            self.bind("<Command-f>", self.focus_mod_search)
        # Each list has its own filter chips above it (built with the lists below). None selected shows everything.
        self.chip_font = tkfont.Font(family=UI_FONT, size=10)
        self.chip_count_font = tkfont.Font(family=UI_FONT, size=9)
        self.list_chips: dict[str, dict[str, tk.Canvas]] = {}
        self.list_chip_rows: dict[str, tuple] = {}
        self.list_chip_counts: dict[str, dict[str, int]] = {"active": {}, "inactive": {}, "missing": {}}
        self.list_chip_layout: dict[str, tuple] = {}
        self.chip_text_widths = {}

        self.clear_filters_button = ttk.Button(filters, text="Clear filters", style="Small.TButton", command=self.clear_mod_filters)
        self.clear_filters_button.grid(row=0, column=4, padx=(6, 0))
        self.clear_filters_button.grid_remove()
        lists = ttk.PanedWindow(right, orient="horizontal")
        lists.grid(row=2, column=0, sticky="nsew")
        self.list_trees = []
        # Inactive and Missing on the left, Active Mods on the right (Cody's 2026-12-02 layout).
        active_panel = ttk.Frame(lists, padding=(6, 0, 0, 0))
        side_column = ttk.Frame(lists, padding=(0, 0, 6, 0))
        side_column.columnconfigure(0, weight=1)
        side_column.rowconfigure(1, weight=1)
        missing_panel = ttk.Frame(side_column, padding=(0, 0, 0, 10))
        missing_panel.grid(row=0, column=0, sticky="ew")
        inactive_panel = ttk.Frame(side_column)
        inactive_panel.grid(row=1, column=0, sticky="nsew")
        self.missing_column = side_column
        headings = {"order": "#", "title": "Mod name"}
        widths = {"order": 44, "title": 260}
        for kind, panel, count, subtitle in (
            ("active", active_panel, self.active_count, "Loads next launch"),
            ("inactive", inactive_panel, self.inactive_count, "Installed, not loading"),
            ("missing", missing_panel, self.missing_count, "In the pack, not installed"),
        ):
            panel.columnconfigure(0, weight=1)
            panel.rowconfigure(2, weight=1)
            # Chips compact to the available space; their requested widths must not force
            # the other mod list narrower when a new filter appears.
            title_row = ttk.Frame(panel, height=30)
            title_row.pack_propagate(False)
            title_row.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))
            title_label = ttk.Label(title_row, textvariable=count, style="Title.TLabel")
            title_label.pack(side="left")
            HoverTooltip(title_label, lambda text=subtitle: text)
            if kind == "active":
                self.reset_pack_button = ttk.Button(title_row, text="Reset to Progression", style="Small.TButton",
                                                    command=self.reset_to_progression, state="disabled")
                self.reset_pack_full_width = self.reset_pack_button.winfo_reqwidth()
                self.reset_pack_compact = False
                self.reset_pack_anchor = title_label  # Packed beside the title only while mods are moved.
                HoverTooltip(self.reset_pack_button, self.reset_pack_tooltip)
            self.build_list_chips(kind, title_row, title_label)
            if kind == "missing":
                self.missing_panel = panel
                missing_actions = ttk.Frame(panel)
                missing_actions.grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 6))
                self.missing_subscribe_button = ttk.Button(missing_actions, text="Subscribe on Steam", style="Small.TButton",
                                                           command=self.subscribe_missing, state="disabled")
                self.missing_subscribe_button.pack(side="left", padx=(0, 6))
                HoverTooltip(self.missing_subscribe_button, lambda: "Subscribe to the missing mods through your running Steam app. Steam downloads them and the lists update when they arrive.")
                self.missing_download_button = ttk.Button(missing_actions, text="Download Local Copy", style="Small.TButton",
                                                          command=self.download_missing, state="disabled")
                self.missing_download_button.pack(side="left")
                self.missing_actions_width = (self.missing_subscribe_button.winfo_reqwidth() + 6
                                              + self.missing_download_button.winfo_reqwidth())
                missing_panel.bind("<Configure>", lambda event: self.fit_missing_actions(event.width))
                HoverTooltip(self.missing_download_button, lambda: "Download the missing mods with SteamCMD into RimWorld's Mods folder, without subscribing.")
            columns = ("order", "title") if kind == "active" else ("title",)
            frame = ttk.Frame(panel, style="Panel.TFrame", padding=3)
            frame.grid(row=2, column=0, columnspan=2, sticky="nsew")
            frame.columnconfigure(0, weight=1)
            frame.rowconfigure(0, weight=1)
            tree = ModListView(
                frame, columns, headings, widths, source_command=self.toggle_mod_source,
                empty_text={"active": "No active mods", "inactive": "No inactive mods", "missing": "Nothing missing · every pack mod is installed"}[kind],
                min_rows=1 if kind == "missing" else None, show_header=kind != "missing",
            )
            if kind != "active":
                for column in columns:
                    tree.heading(column, command=lambda key=column: self.sort_inactive_mods(key))
            tree.grid(row=0, column=0, sticky="nsew")
            scroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
            scroll.grid(row=0, column=1, sticky="ns", padx=(2, 0))
            tree.configure(yscrollcommand=scroll.set)
            for tag, color in (("missing", "#f0ad82"), ("excluded", "#99a3b5"), ("pinned", "#81cfc0"), ("game", "#c9d8f2")):
                tree.tag_configure(tag, foreground=color)
            tree.bind("<<TreeviewSelect>>", lambda event, target=tree: self.mod_selection_changed(target))
            tree.bind("<<ModClicked>>", self.mod_row_clicked)
            tree.bind("<Button-3>", lambda event, target=tree: self.show_mod_context_menu(event, target))
            if sys.platform == "darwin":
                tree.bind("<Control-Button-1>", lambda event, target=tree: self.show_mod_context_menu(event, target))
                tree.bind("<Button-2>", lambda event, target=tree: self.show_mod_context_menu(event, target))
            tree.bind("<Return>", lambda event, target=tree: self.toggle_selected_activity(target))
            tree.bind("<space>", lambda event, target=tree: self.toggle_selected_activity(target))
            tree.bind("<Double-Button-1>", lambda event, target=tree: self.toggle_row_activity(target, event))
            tree.drop_command = self.drop_rows
            self.list_trees.append(tree)
        lists.add(side_column, weight=1)
        lists.add(active_panel, weight=1)
        # A paned window divides only the space *left over* after its children
        # request widths. The Missing buttons otherwise crowd out Active Mods.
        def balance_lists(event):
            if event.width > 1:
                left = max(round(event.width * 0.46), self.missing_actions_width + 10)
                lists.sashpos(0, min(left, event.width // 2))

        resize_binding = lists.bind("<Configure>", balance_lists)
        def keep_user_split(event):
            if str(lists.identify(event.x, event.y)) == "0":
                lists.unbind("<Configure>", resize_binding)
                lists.unbind("<Button-1>", drag_binding)
        drag_binding = lists.bind("<Button-1>", keep_user_split)
        self.tree, self.inactive_tree, self.missing_tree = self.list_trees
        side_column.bind("<Configure>", lambda _event: self.fit_missing_list())
        bottom_bar = ttk.Frame(right)
        bottom_bar.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        self.config_button = ttk.Button(bottom_bar, text="Manage Configs", command=self.show_configs,
                                        style="Compact.TButton", width=0)
        HoverTooltip(self.config_button, lambda: f"Active preset · {getattr(self, 'active_config_name', 'Current Configs')}\n"
                     "Switch presets, manage backups and compare settings with Ferny’s configs.")
        # Save, Export list and Import list act on the lists, so they sit under them. Undo has no button; Ctrl+Z still works.
        self.bind("<Control-z>", self.undo_shortcut)
        if sys.platform == "darwin":
            self.bind("<Command-z>", self.undo_shortcut)
        self.save_button = ttk.Button(bottom_bar, text="Save", command=self.save_mod_list, style="CompactAccent.TButton",
                                      width=0, state="disabled")
        self.save_button.pack(side="right")
        HoverTooltip(self.save_button, lambda: "Save the Active list to RimWorld's ModsConfig.xml in this order. "
                     "Missing mods are left out.")
        self.export_list_button = ttk.Button(bottom_bar, text="Export list", command=self.export_current_list,
                                             style="Compact.TButton", width=0)
        self.export_list_button.pack(side="right", padx=(0, 6))
        HoverTooltip(self.export_list_button, lambda: "Save the Active list to a file you can import later with Import list... > "
                     "From export file,\nor share with someone else. It doesn't change ModsConfig.xml.")
        self.import_list_button = ttk.Button(bottom_bar, text="Import list...", command=self.show_import_list_menu,
                                             style="Compact.TButton", width=0)
        self.import_list_button.pack(side="right", padx=(0, 6))
        HoverTooltip(self.import_list_button, lambda: "Make Active Mods match a RimWorld save or a file from Export list. "
                     "The rest move to Inactive.\nYou review the changes first, mods you don't have can be subscribed, and Ctrl+Z undoes it.")
        self.pending_label = ttk.Label(bottom_bar, text="", foreground="#f2b35d")
        self.pending_label.pack(side="right", padx=(0, 10))
        HoverTooltip(self.pending_label, lambda: "The lists show your next launch. Save or Play Now writes them to RimWorld's ModsConfig.xml." if self.pending_label.cget("text") else "")
        legend = self.source_legend = ttk.Frame(bottom_bar)
        bottom_bar.bind("<Configure>", lambda _event: self.fit_bottom_bar())
        for kind, label in (("steam", "Steam Workshop"), ("local", "Local folder")):
            icon = tk.Canvas(legend, width=20, height=18, bg=Rim.BG, highlightthickness=0, bd=0)
            icon.create_image(10, 9, image=ui_glyph(icon, kind))
            icon.pack(side="left", padx=(0, 4))
            ttk.Label(legend, text=label, style="Muted.TLabel").pack(side="left", padx=(0, 12))
        self.selected_tree = self.tree
        self.apply_details_side(initial=True)

        self.log_button: ttk.Button | None = None
        self.log_frame = ttk.Frame(self, padding=(20, 0, 20, 12))
        self.log_frame.columnconfigure(0, weight=1)
        self.status = tk.Text(self.log_frame, height=6, wrap="word", state="disabled", bg=Rim.LOG, fg=Rim.MUTED, relief="flat", padx=12, pady=8, font=("Consolas", 9))
        self.status.grid(row=0, column=0, sticky="ew")
        log_scroll = ttk.Scrollbar(self.log_frame, orient="vertical", command=self.status.yview)
        log_scroll.grid(row=0, column=1, sticky="ns")
        self.status.configure(yscrollcommand=log_scroll.set)
        try:
            if ACTIVITY_LOG_PATH.is_file():
                recent = ACTIVITY_LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines()[-150:]
                self.status.configure(state="normal")
                self.status.insert("end", "\n".join(recent) + "\n")
                self.status.see("end")
                self.status.configure(state="disabled")
        except OSError:
            pass
        self.mod_context_menu = tk.Menu(self, tearoff=False, bg=Rim.TOOLTIP, fg=Rim.TEXT, activebackground=Rim.SELECT, activeforeground=Rim.TEXT,
                                        disabledforeground=Rim.DIM, font=(UI_FONT, 10), relief="flat", borderwidth=1,
                                        activeborderwidth=0)
        self.import_list_menu = tk.Menu(self, tearoff=False, bg=Rim.TOOLTIP, fg=Rim.TEXT, activebackground=Rim.SELECT, activeforeground=Rim.TEXT,
                                        disabledforeground=Rim.DIM, font=(UI_FONT, 10), relief="flat", borderwidth=1,
                                        activeborderwidth=0)
        self.import_list_menu.add_command(label="From save", command=self.load_list_from_save)
        self.import_list_menu.add_command(label="From export file", command=self.load_list_from_export)
        self.mod_selection_changed(self.selected_tree)
        self.progress("Ready. Mod lists preview your next live launch. Save writes the list without launching.")

    DETAILS_WIDTH = 290

    def fit_details_width(self, width: int) -> None:
        """The details panel is 290 px wide, narrower on small windows so the lists keep most of the room."""
        target = max(220, min(self.DETAILS_WIDTH, width // 4)) if width > 1 else self.DETAILS_WIDTH
        if int(self.inspector.cget("width")) != target:
            self.inspector.configure(width=target)
            for label in (self.detail_title_label, self.detail_subtitle_label):
                label.configure(wraplength=target - 32)
            self.draw_detail_pills()

    def main_layout(self) -> list:
        """The lists and details panel, left to right (the handle between them is left out)."""
        slaves = [w for w in self.main_pane.grid_slaves() if w is not self.details_handle]
        return sorted(slaves, key=lambda w: int(w.grid_info()["column"]))

    def layout_main_panes(self) -> None:
        left = self.details_side.get() == "left"
        for widget in (self.mod_table_frame, self.details_handle, self.inspector):
            widget.grid_forget()
        order = [self.mod_table_frame, self.details_handle] + ([self.inspector] if self.details_shown() else [])
        if left:
            order.reverse()
        for column in range(3):
            self.main_pane.columnconfigure(column, weight=0)
        for column, widget in enumerate(order):
            widget.grid(row=0, column=column, sticky="nsew")
            if widget is self.mod_table_frame:
                self.main_pane.columnconfigure(column, weight=1)
        self.draw_panel_handle(self.details_handle)
        self.layout_configs()

    def fit_panels(self, width):
        compact = width < 1160
        if self.compact_panels != compact:
            self.compact_panels = compact
            self.layout_main_panes()

    def details_shown(self):
        return self.details_visible and not (self.compact_panels and self.panel_focus == "configs"
                                             and self.config_layout.get() == "panel" and self.config_panel_open.get())

    def layout_configs(self):
        panel = self.config_layout.get() == "panel"
        was_visible = bool(self.config_panel.grid_info())
        self.config_button.pack_forget()
        if not panel:
            self.config_button.pack(side="left", before=self.save_button, padx=(0, 10))
        order = [self.main_pane]
        if panel:
            order.insert(0, self.config_handle)
            if self.config_panel_visible():
                order.insert(0, self.config_panel)
        if self.details_side.get() == "left":
            order.reverse()
        for widget in (self.config_panel, self.config_handle, self.main_pane):
            widget.grid_forget()
        for column in range(3):
            self.workspace.columnconfigure(column, weight=0)
        for column, widget in enumerate(order):
            widget.grid(row=0, column=column, sticky="nsew")
            if widget is self.main_pane:
                self.workspace.columnconfigure(column, weight=1)
        self.draw_panel_handle(self.config_handle)
        self.fit_bottom_bar()
        if was_visible != self.config_panel_visible():
            self.refresh_config_panel()

    def config_layout_changed(self):
        if self.config_layout.get() == "panel":
            self.config_panel_open.set(True)
            self.panel_focus = "configs"
        self.layout_main_panes()
        self.save_configured_paths()

    def toggle_config_panel(self):
        self.config_panel_open.set(not self.config_panel_visible())
        self.panel_focus = "configs"
        self.layout_main_panes()
        self.save_configured_paths()
        return "break"

    def panel_handle(self, parent, toggle, tooltip):
        canvas = tk.Canvas(parent, width=16, bg=Rim.BG, highlightthickness=0, bd=0, cursor="hand2", takefocus=True)
        canvas.hover = False
        def hover(value):
            canvas.hover = value
            self.draw_panel_handle(canvas)
        for key in ("<Button-1>", "<Return>", "<space>"):
            canvas.bind(key, lambda _event: toggle())
        for event in ("<Configure>", "<FocusIn>", "<FocusOut>"):
            canvas.bind(event, lambda _event: self.draw_panel_handle(canvas))
        canvas.bind("<Enter>", lambda _event: hover(True))
        canvas.bind("<Leave>", lambda _event: hover(False))
        HoverTooltip(canvas, tooltip)
        return canvas

    def draw_panel_handle(self, canvas) -> None:
        canvas.delete("all")
        width, height = canvas.winfo_width(), canvas.winfo_height()
        if width <= 1 or height <= 1:
            width, height = int(canvas.cget("width")), 200
        cx, cy = width / 2, height / 2
        hover = canvas.hover
        pill_width, pill_height = 12, 48
        fill, edge = (Rim.BUTTON_HOVER, Rim.BUTTON_HOVER_EDGE) if hover else (Rim.BUTTON, Rim.BUTTON_EDGE)
        if canvas.focus_get() is canvas:
            edge = Rim.FOCUS
        canvas.create_image(cx - pill_width / 2, cy - pill_height / 2, anchor="nw",
                            image=rim_shape_image(canvas, pill_width, pill_height, fill, edge))
        # The chevron points the way the panel moves when clicked.
        toward_panel = 1 if self.details_side.get() == "right" else -1
        visible = self.details_shown()
        if canvas is self.config_handle:
            toward_panel = -toward_panel
            visible = self.config_panel_visible()
        direction = toward_panel if visible else -toward_panel
        color = Rim.TEXT if hover else Rim.MUTED
        canvas.create_line(cx - 2 * direction, cy - 5, cx + 2 * direction, cy, cx - 2 * direction, cy + 5,
                           fill=color, width=2, capstyle="round", joinstyle="round")

    def apply_details_side(self, *, initial: bool = False) -> None:
        """Put the mod details panel on the side chosen in Settings."""
        self.layout_main_panes()

    def details_side_changed(self) -> None:
        self.apply_details_side()
        self.save_configured_paths()

    PLAY_WIDTH = 220
    PLAY_MIN_WIDTH = 170

    def fit_header(self) -> None:
        """Measure the controls directly so changing the logo cannot feed back into the calculation."""
        width = self.header.winfo_width()
        if width <= 1:
            return
        # Header padding, then the gap on each side of the action group.
        room = width - 40
        remaining = room - self.header_buttons.winfo_reqwidth() - 20
        stacked = remaining < self.PLAY_MIN_WIDTH
        if stacked != getattr(self, "_header_stacked", False):
            self._header_stacked = stacked
            if stacked:
                self.header_buttons.grid(row=2, column=0, columnspan=5, padx=0, pady=(5, 0), sticky="e")
            else:
                self.header_buttons.grid(row=0, column=3, columnspan=1, padx=(8, 12), pady=0, sticky="")
        if stacked:
            remaining = room
        if hasattr(self, "header_logo"):
            logo = self.logo_image if remaining >= self.logo_image.width() + self.PLAY_MIN_WIDTH else self.small_logo
            if self.header_logo.cget("image") != str(logo):
                self.header_logo.configure(image=logo)
            if logo.width() + self.PLAY_MIN_WIDTH <= remaining:
                if not self.header_logo.winfo_manager():
                    self.header_logo.grid()
                remaining -= logo.width()
            elif self.header_logo.winfo_manager():
                self.header_logo.grid_remove()
        target = max(self.PLAY_MIN_WIDTH, min(self.PLAY_WIDTH, remaining))
        if target != int(self.play_button.cget("width")):
            self.play_button.configure(width=target)

    def update_play_status(self) -> None:
        """Show under PLAY NOW how the next launch compares with Progression."""
        result = getattr(self, "current_result", None)
        self.play_status = pack_status(result)
        note = self.library_summary.get()
        if (result is None or not result.required) and note and not note.startswith("Loading"):
            self.play_status = PackStatus("loading", note, [note])
        self.pack_status_line.set_status(self.play_status.kind, self.play_status.headline)
        self.play_button.set_tone(self.PLAY_TONES.get(self.play_status.kind, "gold"))

    # Inactive pack mods ("changed") are your own change on top of a complete pack, like extras.
    PLAY_TONES = {"ready": "green", "extras": "blue", "changed": "blue", "download": "yellow"}

    def play_button_tooltip(self) -> str:
        if self._busy:
            return self.busy_message.get() or "Working…"
        lines = list(self.play_status.details)
        if self.pending_pack_items is not None:
            lines.append("A Progression update is available. Click the gold button to review it.")
        return "\n".join(lines)

    def fit_bottom_bar(self) -> None:
        """Keep the file actions and pending message readable before showing the legend."""
        width = self.pending_label.master.winfo_width()
        if width <= 1:
            return
        budget = width - sum(button.winfo_reqwidth() for button in
                             (self.save_button, self.export_list_button, self.import_list_button)) - 24
        if self.config_button.winfo_manager():
            budget -= self.config_button.winfo_reqwidth() + 10
        pending = self.pending_label
        separate = pending.winfo_reqwidth() > budget and bool(pending.cget("text"))
        if separate and pending.pack_info()["side"] != "top":
            pending.pack(side="top", anchor="e", pady=(0, 4), padx=0,
                         before=pending.master.pack_slaves()[0])
        elif not separate and pending.pack_info()["side"] == "top":
            pending.pack(side="right", anchor="center", pady=0, padx=(0, 10), after=self.import_list_button)
        show = self.source_legend.winfo_reqwidth() + (0 if separate else pending.winfo_reqwidth()) <= budget
        if show and not self.source_legend.winfo_manager():
            self.source_legend.pack(side="left")
        elif not show and self.source_legend.winfo_manager():
            self.source_legend.pack_forget()

    def update_pending_badge(self) -> bool:
        """Keep the badge and Save button in sync with the load order RimWorld will use."""
        result, sort_result = self.current_result, self.current_sort_result
        pending = False
        if result and sort_result and sort_result.package_ids:
            planned = [package.lower() for package in config_package_ids(result, sort_result.package_ids)]
            pending = planned != raw_active_mods(result.mods_config_path)
        label = "● Not saved yet" if pending else ""
        if pending and result.missing_ids:
            label += " · Installed mods only"
        self.pending_label.configure(text=label)
        self.fit_bottom_bar()
        self.save_button.configure(state="normal" if pending and not self._busy else "disabled")
        return pending

    def fit_missing_actions(self, width: int) -> None:
        compact = width < self.missing_actions_width
        if compact != getattr(self, "_missing_compact", False):
            self._missing_compact = compact
            self.missing_subscribe_button.configure(text="Subscribe" if compact else "Subscribe on Steam")
            self.missing_download_button.configure(text="Local copy" if compact else "Download Local Copy")

    def fit_missing_list(self) -> None:
        """Missing Mods shrinks to its rows, giving Inactive Mods the rest of the column."""
        column_height = self.missing_column.winfo_height()
        max_rows = max(2, int(column_height * 0.4 / ModListView.ROW_HEIGHT)) if column_height > 1 else 6
        self.missing_tree.fit_rows(len(self.library_entries[2]), max_rows)
