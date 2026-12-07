# launcher/ code map

Read the module you need, not the package. Each file's first line says what it owns. Find a method: `grep -n "def <name>" launcher/*.py`.

Logic (no Tk):
- `config.py`: `APP_VERSION`, collection ids, `WORKSHOP_REPLACEMENTS`, `MERGED_WORKSHOP_ITEMS`, DLC ids, URLs, `app_data_dir()`, `AUTO_PACK_CHECK`/`AUTO_FOLDER_WATCH`
- `system.py`: `REPO_ROOT`, `asset_path()`, data-file paths (`SETTINGS_PATH`, `CACHE_PATH`, `DISABLED_MODS_PATH`...), `open_folder`, single-instance guard
- `updater.py`: launcher self-update (`select_update`, `stage_windows_update`, hand-off script)
- `models.py`: `WorkshopItem`, `ScanResult`, `ModMetadata`, `SortResult`
- `steam_paths.py`: Steam, its libraries, Workshop/Mods/ModsConfig paths, SteamCMD install
- `workshop_api.py`: Steam Web API, Progression collections, `collection_cache.json`
- `homebrew.py`: Homebrew Packs (`compose_pack`), `pack_changes`/`effective_pack_changes`
- `mod_state.py`: `settings.json`, pins/disables, soft list moves, `mod_sources.json`, undo history, activity log
- `saves.py`: import list from save/export file (`list_saves`, `read_save_mod_list`, `read_mod_list_export`, `write_mod_list_export`, `mod_lists_folder`, `plan_save_mod_list`)
- `scanning.py`: folder scans, About.xml metadata cache, DLC filtering, replacements, `scan_with_required`
- `steam_ugc.py`: `--steam-ugc` helper process (subscribe/unsubscribe via steam_api), Unsubscribe and Delete
- `steam_downloads.py`: acf manifests, broken subscriptions, re-subscribe, `SteamDownloadTracker` (workshop_log/content_log)
- `steamcmd.py`: SteamCMD downloads, reusing Workshop copies, outdated checks
- `mods_config.py`: read/write `ModsConfig.xml`, `prepare_live_launch_config`
- `sorting.py`: load-order sort, Load them last, sort cache

UI:
- `theme.py`: `Rim` colours, `UI_FONT`, title-bar painting, drawn images/glyphs/spinners
- `widgets.py`: tooltips, `IconButton`, `ProgressButton`, `SettingsTabs`, `PackStatusLine`, thumbnails
- `dialogs.py`: remove confirm, missing/unavailable mods, `PackUpdateDialog` (update review)
- `save_dialogs.py`: `SavePickerDialog` (save list, badges, search), `SaveReviewDialog` (checkbox review)
- `mod_list_view.py`: `ModListView`, canvas list for Active/Inactive/Missing
- `app.py`: `ProgressorApp` (`__init__`, styles, close), `main()`
- `ui_layout.py`: `_build_ui`, panes, details side, header, PLAY NOW area
- `ui_mod_lists.py`: filling lists, filter chips, search, selection
- `ui_details.py`: MOD DETAILS panel
- `ui_settings.py`: Settings tabs, path pickers, option handlers
- `ui_steam.py`: right-click menu, Steam actions, Steam job queue, download tracking UI
- `ui_tasks.py`: busy overlay/workers, scans, launcher update UI, PLAY NOW, missing-mod prompts
- `ui_pack_updates.py`: Progression/Homebrew update button, applying changes
- `ui_load_order.py`: rendering scan results, folder watch, pins/disables/resets, Import list, Export list, undo, save

`ProgressorApp` is split into mixins, one per `ui_*.py`; every method is still `self.<name>`.

Imports between modules are explicit. Some sit at the bottom of a file ("Imported last") to break cycles; put a new cross-module import there when the other module imports this one.
