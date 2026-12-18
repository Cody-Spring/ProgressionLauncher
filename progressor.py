"""Progression Launcher entry point (PyInstaller builds this file).

The code lives in the launcher/ package; launcher/CLAUDE.md says which module owns what.
This module also re-exports every launcher name, so `progressor.X` keeps working.
Setting `progressor.X = value` (or unittest.mock.patch.object(progressor, "X", ...))
updates X in every launcher module that uses it, so tests can patch one place.
"""
from __future__ import annotations

import sys
import types
from pathlib import Path

_ROOT = str(Path(__file__).resolve().parent)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from launcher import (
    config,
    updater,
    system,
    models,
    steam_paths,
    workshop_api,
    homebrew,
    theme,
    mod_state,
    saves,
    scanning,
    steam_ugc,
    steam_downloads,
    steamcmd,
    fast_subscribe,
    mods_config,
    config_merge,
    config_presets,
    ferny_configs,
    config_dialogs,
    ui_configs,
    sorting,
    widgets,
    dialogs,
    save_dialogs,
    mod_list_view,
    ui_layout,
    ui_mod_lists,
    ui_details,
    ui_settings,
    ui_steam,
    ui_tasks,
    ui_pack_updates,
    ui_load_order,
    app,
)
from launcher.app import main

if __name__ == "__main__":
    raise SystemExit(main())

_MODULES = [config, updater, system, models, steam_paths, workshop_api, homebrew, theme, mod_state, saves, scanning, steam_ugc, steam_downloads, steamcmd, mods_config, sorting, widgets, dialogs, save_dialogs, mod_list_view, ui_layout, ui_mod_lists, ui_details, ui_settings, ui_steam, ui_tasks, ui_pack_updates, ui_load_order, app]
_MODULES.extend([fast_subscribe, config_merge, config_presets, ferny_configs, config_dialogs, ui_configs])
_MISSING = object()


def _owner(name: str, value: object) -> types.ModuleType:
    """The module that defines name (where internal code reads and rebinds it)."""
    defined_in = getattr(value, "__module__", None) if not isinstance(value, types.ModuleType) else None
    holders = [module for module in _MODULES if name in vars(module)]
    for module in holders:
        if module.__name__ == defined_in:
            return module
    return holders[0]


_OWNERS: dict[str, types.ModuleType] = {}
for _module in _MODULES:
    for _name, _value in vars(_module).items():
        if _name.startswith("__") or _name in _OWNERS:
            continue
        _OWNERS[_name] = _owner(_name, _value)
        globals()[_name] = _value


class _LauncherFacade(types.ModuleType):
    def __getattribute__(self, name: str):
        owners = types.ModuleType.__getattribute__(self, "__dict__").get("_OWNERS")
        if owners and name in owners:
            return getattr(owners[name], name)
        return types.ModuleType.__getattribute__(self, name)

    def __setattr__(self, name: str, value) -> None:
        types.ModuleType.__setattr__(self, name, value)
        for module in _MODULES:
            if name in vars(module):
                setattr(module, name, value)


def _this_module() -> types.ModuleType | None:
    module = sys.modules.get(__name__)
    if module is not None and vars(module) is globals():
        return module
    import gc  # Tests may load this file without registering it in sys.modules.

    for referrer in gc.get_referrers(globals()):
        if isinstance(referrer, types.ModuleType) and vars(referrer) is globals():
            return referrer
    return None


_this = _this_module()
if _this is not None:
    _this.__class__ = _LauncherFacade
del _this, _module, _name, _value
