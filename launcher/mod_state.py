"""Per-user mod choices on disk: settings.json, pins, disables, list moves, sources, undo history, activity log."""
from __future__ import annotations

import datetime as _dt
import difflib
import json
import re
from pathlib import Path

from .config import DEFAULT_STEAMCMD_WORKERS, MAX_STEAMCMD_WORKERS
from .system import (
    ACTION_HISTORY_PATH,
    ACTIVITY_LOG_PATH,
    ALWAYS_ENABLED_PATH,
    DISABLED_MODS_PATH,
    MOD_SOURCES_PATH,
    SETTINGS_PATH,
    STEAM_PACKAGE_POSTFIX,
    _ACTIVITY_LOCK,
)


def valid_mod_item_id(item_id: str) -> bool:
    """Workshop ID or a stable local-package key, safe as a snapshot folder name."""
    return bool(re.fullmatch(r"[0-9]+|local\.[0-9a-f]{16}", item_id))


def mod_item_sort_key(item_id: str) -> tuple[int, int | str]:
    return (0, int(item_id)) if item_id.isdigit() else (1, item_id)


def load_always_enabled_ids() -> set[str]:
    if not ALWAYS_ENABLED_PATH.exists():
        return set()
    try:
        payload = json.loads(ALWAYS_ENABLED_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return set()
    ids = payload.get("item_ids", [])
    return {str(item_id) for item_id in ids if valid_mod_item_id(str(item_id))}


def save_always_enabled_ids(item_ids: set[str]) -> None:
    ALWAYS_ENABLED_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {"item_ids": sorted(item_ids, key=mod_item_sort_key)}
    ALWAYS_ENABLED_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def load_mod_source_choices() -> dict[str, str]:
    """Package ID -> "steam" or "local" for mods installed in both places."""
    try:
        payload = json.loads(MOD_SOURCES_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    choices = payload.get("packages", {}) if isinstance(payload, dict) else {}
    if not isinstance(choices, dict):
        return {}
    return {str(key).lower(): value for key, value in choices.items() if value in {"steam", "local"}}


def save_mod_source_choices(choices: dict[str, str]) -> None:
    MOD_SOURCES_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {"packages": {key: choices[key] for key in sorted(choices)}}
    MOD_SOURCES_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def apply_mod_source_choice(result: ScanResult, item_id: str, source: str) -> None:
    """Point a dual-source mod at its Workshop or local copy."""
    workshop_copy, local_copy = result.dual_source_paths[item_id]
    result.item_paths[item_id] = workshop_copy if source == "steam" else local_copy
    result.mod_sources[item_id] = source


def mod_source(result: ScanResult, item_id: str | None) -> str | None:
    """Where the copy in use comes from: "steam", "local", or None for game content."""
    if not item_id:
        return None
    if item_id in result.mod_sources:
        return result.mod_sources[item_id]
    if item_id in result.local_steamcmd_ids or not item_id.isdigit():
        return "local"
    return "steam"


def config_package_ids(result: ScanResult, package_ids: list[str]) -> list[str]:
    """Translate the prepared list to RimWorld IDs using the current copy choices."""
    steam_packages = {result.installed_package_ids[item].lower()
                      for item, source in result.mod_sources.items()
                      if source == "steam" and item in result.installed_package_ids}
    return [package.lower() + STEAM_PACKAGE_POSTFIX if package.lower() in steam_packages else package
            for package in package_ids]


def load_disabled_ids() -> set[str]:
    if not DISABLED_MODS_PATH.exists():
        return set()
    try:
        payload = json.loads(DISABLED_MODS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return set()
    ids = payload.get("item_ids", [])
    return {str(item_id) for item_id in ids if valid_mod_item_id(str(item_id))}


def save_disabled_ids(item_ids: set[str]) -> None:
    DISABLED_MODS_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {"item_ids": sorted(item_ids, key=mod_item_sort_key)}
    DISABLED_MODS_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def list_moves_path() -> Path:
    """Soft Active/Inactive moves, kept beside disabled_mods.json so they always travel together."""
    return DISABLED_MODS_PATH.with_name("list_moves.json")


def load_list_moves() -> tuple[set[str], set[str]]:
    """Mods the user moved between Active and Inactive without pinning or disabling them.

    A move is soft: "Reset to Progression" clears it, while pins and disables stay."""
    try:
        payload = json.loads(list_moves_path().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return set(), set()
    if not isinstance(payload, dict):
        return set(), set()
    def ids(key: str) -> set[str]:
        values = payload.get(key, [])
        return {str(item) for item in values if valid_mod_item_id(str(item))} if isinstance(values, list) else set()
    active, inactive = ids("active"), ids("inactive")
    return active, inactive - active


def save_list_moves(active: set[str], inactive: set[str]) -> None:
    path = list_moves_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"active": sorted(active, key=mod_item_sort_key), "inactive": sorted(inactive, key=mod_item_sort_key)}
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


MOD_CHOICE_STATES = ("pinned", "disabled", "active", "inactive", "default")
MOD_CHOICE_LABELS = {"pinned": "Pinned", "disabled": "Disabled", "active": "Moved to Active",
                     "inactive": "Moved to Inactive", "default": "Pack default"}


def load_mod_choices() -> dict[str, set[str]]:
    """Every saved choice: pins and disables (permanent) and list moves (soft)."""
    active, inactive = load_list_moves()
    return {"pinned": load_always_enabled_ids(), "disabled": load_disabled_ids(), "active": active, "inactive": inactive}


def effective_mod_choices(choices: dict[str, set[str]]) -> tuple[set[str], set[str]]:
    """(kept on, kept off) for the scan: pins and Active moves load; disables and Inactive moves do not."""
    enabled = set(choices["pinned"]) | set(choices["active"])
    return enabled, (set(choices["disabled"]) | set(choices["inactive"])) - enabled


def set_mod_choice(choices: dict[str, set[str]], item_id: str, state: str) -> None:
    for key in ("pinned", "disabled", "active", "inactive"):
        choices[key].discard(item_id)
    if state != "default":
        choices[state].add(item_id)


def load_action_history() -> list[dict]:
    if not ACTION_HISTORY_PATH.is_file():
        return []
    payload = json.loads(ACTION_HISTORY_PATH.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("entries"), list):
        raise ValueError("Mod change history is unreadable. Preserve the activity folder before repairing it.")
    for entry in payload["entries"]:
        if (not isinstance(entry, dict) or entry.get("kind") not in {"mods", "undo"}
                or not isinstance(entry.get("id"), str) or not isinstance(entry.get("action"), str)
                or not isinstance(entry.get("mods"), list) or not entry["mods"]):
            raise ValueError("Mod change history contains an invalid entry; it has been preserved.")
        for change in entry["mods"]:
            if (not isinstance(change, dict) or not valid_mod_item_id(str(change.get("item_id", "")))
                    or not isinstance(change.get("name"), str)
                    or change.get("before") not in MOD_CHOICE_STATES
                    or change.get("after") not in MOD_CHOICE_STATES):
                raise ValueError("Mod change history contains an invalid mod; it has been preserved.")
    return payload["entries"]


def remembered_mod_names() -> dict[str, str]:
    """Recover names for choices whose mod folders are no longer present."""
    try:
        history = load_action_history()
    except (OSError, ValueError, TypeError, AttributeError):
        return {}
    names = {}
    for event in history:
        for change in event['mods']:
            name, item_id = change['name'].strip(), change['item_id']
            if name and name != item_id and not name.startswith('local.'):
                names[item_id] = name
    return names


def mod_override(item_id: str, choices: dict[str, set[str]]) -> str:
    return next((state for state in MOD_CHOICE_STATES[:-1] if item_id in choices[state]), "default")


def latest_undoable_change() -> dict | None:
    history = load_action_history()
    undone = {entry.get("target") for entry in history if entry.get("kind") == "undo"}
    return next((entry for entry in reversed(history) if entry.get("kind") == "mods" and entry.get("id") not in undone), None)


def commit_mod_choices(choices: dict[str, set[str]], event: dict) -> None:
    """Keep the journal and the choice files together, rolling back on failure."""
    with _ACTIVITY_LOCK:
        history = load_action_history()
        payload = {"version": 1, "entries": [*history, event][-500:]}
        paths = (ALWAYS_ENABLED_PATH, DISABLED_MODS_PATH, list_moves_path(), ACTION_HISTORY_PATH)
        before = {path: path.read_bytes() if path.exists() else None for path in paths}
        temporary = ACTION_HISTORY_PATH.with_suffix(".tmp")
        try:
            ACTION_HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
            save_always_enabled_ids(choices["pinned"])
            save_disabled_ids(choices["disabled"])
            save_list_moves(choices["active"], choices["inactive"])
            temporary.replace(ACTION_HISTORY_PATH)
        except OSError:
            for path, data in before.items():
                if data is None:
                    path.unlink(missing_ok=True)
                else:
                    path.write_bytes(data)
            raise
        finally:
            temporary.unlink(missing_ok=True)


def append_activity_log(message: str) -> str:
    return append_activity_lines([message])


def append_activity_lines(messages: list[str]) -> str:
    """Persist a batch in order with one rotation check and one open."""
    stamp = _dt.datetime.now().astimezone().isoformat(timespec="seconds")
    line = "".join(f"{stamp}  {message}\n" for message in messages)
    with _ACTIVITY_LOCK:
        ACTIVITY_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        if ACTIVITY_LOG_PATH.exists() and ACTIVITY_LOG_PATH.stat().st_size > 2_000_000:
            ACTIVITY_LOG_PATH.replace(ACTIVITY_LOG_PATH.with_suffix(".previous.log"))
        with ACTIVITY_LOG_PATH.open("a", encoding="utf-8") as handle:
            handle.write(line)
    return line


def load_settings() -> dict[str, object]:
    if not SETTINGS_PATH.exists():
        return {}
    try:
        payload = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(payload, dict):
        return {}
    settings: dict[str, object] = {}
    for key in {
        "workshop_path",
        "local_mods_path",
        "mods_config_path",
        "steamcmd_path",
        "rimworld_path",
    }:
        value = payload.get(key)
        if value:
            settings[key] = str(value)
    settings["exclude_cosmetics"] = payload.get("exclude_cosmetics") is True
    settings["show_game_filter"] = payload.get("show_game_filter") is True
    settings["excluded_dlcs"] = sorted(normalize_excluded_dlcs(payload.get("excluded_dlcs", [])))
    settings["auto_update_on_launch"] = payload.get("auto_update_on_launch") is True
    settings["fast_subscribe"] = payload.get("fast_subscribe") is True
    workers = payload.get("steamcmd_workers")
    settings["steamcmd_workers"] = (min(max(workers, 1), MAX_STEAMCMD_WORKERS)
                                    if isinstance(workers, int) and not isinstance(workers, bool) else DEFAULT_STEAMCMD_WORKERS)
    settings["check_pack_on_launch"] = payload.get("check_pack_on_launch") is not False
    settings["details_side"] = "left" if payload.get("details_side") == "left" else "right"
    settings["config_layout"] = "panel" if payload.get("config_layout") == "panel" else "popup"
    settings["config_panel_open"] = payload.get("config_panel_open") is not False
    panel = payload.get("details_panel")
    settings["details_panel"] = panel if panel in ("auto", "open", "closed") else "auto"
    action = payload.get("missing_mods_action")
    settings["missing_mods_action"] = action if action in MISSING_MOD_ACTIONS else "ask"
    settings["confirm_removal"] = payload.get("confirm_removal") is not False
    size = payload.get("review_window_size")
    if isinstance(size, str) and re.fullmatch(r"\d{2,5}x\d{2,5}", size):
        settings["review_window_size"] = size
    return settings


def save_settings(settings: dict[str, object]) -> None:
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_PATH.write_text(json.dumps(settings, indent=2), encoding="utf-8")


def cached_cosmetic_ids() -> set[str]:
    return {
        item_id
        for item_id, item in load_collection_cache().items()
        if item.collection == "Cosmetics"
    }


def fuzzy_mod_matches(query: str, entries):
    """Match typos only after exact search misses. Score shared words once per query."""
    if len(query) < 3:
        return set()
    word_count = len(query.split())
    scores = {}
    def similar(candidate):
        if candidate not in scores:
            # Even a perfect alignment of the shorter string cannot exceed this bound.
            possible = 2 * min(len(query), len(candidate)) >= 0.72 * (len(query) + len(candidate))
            if possible:
                matcher = difflib.SequenceMatcher(None, query, candidate)
                possible = matcher.quick_ratio() >= 0.72 and matcher.ratio() >= 0.72
            scores[candidate] = possible
        return scores[candidate]

    matches = set()
    for entry in entries:
        if similar(entry.search_text) or any(similar(word) for word in entry.words):
            matches.add(entry.iid)
        elif word_count > 1 and any(similar(" ".join(entry.words[i:i + word_count])) for i in range(len(entry.words))):
            matches.add(entry.iid)
    return matches


# Imported last: these modules import this one too.
from .models import ScanResult
from .workshop_api import load_collection_cache
from .scanning import normalize_excluded_dlcs
from .dialogs import MISSING_MOD_ACTIONS
