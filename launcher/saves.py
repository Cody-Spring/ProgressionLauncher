"""Reading a RimWorld save's mod list, Export list / Import list from an export file, and planning the change."""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
import stat
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from .config import DLC_PACKAGES, app_data_dir
from .system import STEAM_PACKAGE_POSTFIX
from .models import ScanResult
from .mod_state import mod_override
from .mods_config import existing_ludeon_active_mods


@dataclass(frozen=True)
class SaveModList:
    """The mods a RimWorld save was played with, read from the save's <meta> header."""
    package_ids: tuple[str, ...]           # Lowercased, without RimWorld's "_steam" suffix, in load order.
    steam_ids: dict[str, str]              # Package ID -> Workshop ID, for mods that came from the Workshop.
    names: dict[str, str]                  # Package ID -> the name RimWorld showed.
    game_version: str = ""


def rimworld_saves_folder(mods_config_path: Path) -> Path:
    """Saves sits beside Config in RimWorld's user data folder."""
    return mods_config_path.parent.parent / "Saves"


@dataclass
class SaveFile:
    """One save in the picker: its file, when it was last played, and its mod list (or why it can't be read)."""
    path: Path
    modified: float
    mods: SaveModList | None
    error: str = ""


# Keep only the latest header for each save, including frequently rewritten autosaves.
_HEADER_CACHE: dict[Path, tuple[tuple[int, int], SaveModList]] = {}


def list_saves(folder: Path) -> list[SaveFile]:
    """Every .rws save in the folder, newest first, each with the mod list from its header."""
    try:
        with os.scandir(folder) as entries:
            paths = [entry for entry in entries if os.path.splitext(entry.name)[1].lower() == ".rws"]
    except OSError:
        return []
    saves: list[SaveFile] = []
    for entry in paths:
        path = Path(entry.path)
        try:
            info = entry.stat()
        except OSError:
            continue
        if not stat.S_ISREG(info.st_mode):
            continue
        signature = (info.st_mtime_ns, info.st_size)
        cached = _HEADER_CACHE.get(path)
        error = ""
        if cached is not None and cached[0] == signature:
            mods = cached[1]
        else:
            try:
                mods = read_save_mod_list(path)
                _HEADER_CACHE[path] = (signature, mods)
            except (OSError, ValueError) as exc:
                mods = None
                _HEADER_CACHE.pop(path, None)
                error = str(exc)
        saves.append(SaveFile(path, info.st_mtime, mods, error))
    saves.sort(key=lambda save: save.modified, reverse=True)
    return saves


def played_text(modified: float, now: float | None = None) -> str:
    """When a save was last written, the way people say it: "5 min ago", "Yesterday", "Mar 4, 2026"."""
    now = time.time() if now is None else now
    seconds = max(0.0, now - modified)
    if seconds < 60:
        return "Just now"
    if seconds < 3600:
        return f"{int(seconds // 60)} min ago"
    if seconds < 86400:
        hours = int(seconds // 3600)
        return f"{hours} hour{'s' if hours != 1 else ''} ago"
    then, today = time.localtime(modified), time.localtime(now)
    days = (time.mktime(today[:3] + (0, 0, 0, 0, 0, -1)) - time.mktime(then[:3] + (0, 0, 0, 0, 0, -1))) / 86400
    if round(days) <= 1:
        return "Yesterday"
    if round(days) < 7:
        return f"{round(days)} days ago"
    return f"{time.strftime('%b', then)} {then.tm_mday}, {then.tm_year}"


def major_version(version: str) -> str:
    """ "1.6.4633 rev1261" -> "1.6"; "" when there's no version."""
    match = re.match(r"\s*(\d+\.\d+)", version or "")
    return match.group(1) if match else ""


def version_mismatch(save_version: str, game_version: str) -> bool:
    """True when the save was played on a different RimWorld release (1.5 vs 1.6), not just another build."""
    save, game = major_version(save_version), major_version(game_version)
    return bool(save and game and save != game)


def read_save_mod_list(path: Path) -> SaveModList:
    """Read only the header of a .rws save (they can be tens of MB): stop as soon as <meta> ends."""
    meta = None
    try:
        with open(path, "rb") as handle:
            for _event, element in ET.iterparse(handle, events=("end",)):
                if element.tag == "meta":
                    meta = element
                    break
                if element.tag in ("game", "scenario"):
                    break  # Past the header without a <meta>.
    except ET.ParseError as exc:
        raise ValueError(f"{path.name} isn't a readable RimWorld save. Try another save or restore a backup.") from exc
    if meta is None or meta.find("modIds") is None:
        raise ValueError(f"{path.name} doesn't list the mods it was saved with.")

    def items(tag: str) -> list[str]:
        node = meta.find(tag)
        return [(li.text or "").strip() for li in node.findall("li")] if node is not None else []

    raw_ids, steam_ids, names = items("modIds"), items("modSteamIds"), items("modNames")
    packages: dict[str, None] = {}
    steam: dict[str, str] = {}
    titles: dict[str, str] = {}
    for index, raw in enumerate(raw_ids):
        package = raw.lower()
        if package.endswith(STEAM_PACKAGE_POSTFIX):
            package = package[: -len(STEAM_PACKAGE_POSTFIX)]
        if not package or package in packages:
            continue
        packages[package] = None
        if len(steam_ids) == len(raw_ids) and steam_ids[index].isdigit() and steam_ids[index].strip("0"):
            steam[package] = steam_ids[index]
        if len(names) == len(raw_ids) and names[index]:
            titles[package] = names[index]
    return SaveModList(tuple(packages), steam, titles, (meta.findtext("gameVersion") or "").strip())


@dataclass
class SaveListPlan:
    """What Load list from save changes so Active Mods hold exactly the save's mods."""
    targets: dict[str, str]                # Item ID -> new choice (see MOD_CHOICE_STATES).
    turn_on: list[str]
    turn_off: list[str]
    overridden: list[str]                  # Pins and disables the change replaces.
    active_count: int                      # Mods from the save that will be in Active Mods.
    to_subscribe: dict[str, str]           # Workshop ID -> name: in the save, not installed.
    not_found: list[str]                   # Names of mods in the save that aren't installed or on the Workshop.
    dlc_skipped: list[str]                 # Item IDs in the save that your DLC choices skip.
    dlc_added: list[str]                   # DLC names the save used that you've excluded.
    dlc_unused: list[str]                  # DLC names you load that the save didn't use.

    @property
    def change_count(self) -> int:
        """How many mods would change: the picker's "12 differences" badge."""
        return len(self.targets) + len(self.to_subscribe)


def plan_save_mod_list(result: ScanResult, save: SaveModList, choices: dict[str, set[str]]) -> SaveListPlan:
    """Match the save's mods to the mods you have, by package ID (Workshop ID breaks ties), and work
    out the soft list moves that make Active Mods hold those mods and nothing else.

    Moves are soft, like dragging mods between the lists: Reset to Progression puts them back and
    Ctrl+Z undoes the whole load. A pin or disable is replaced only where it disagrees with the save."""
    skipped = set(result.replaced_items) | set(result.merged_items)
    pack = [item for item in result.required_order if item not in skipped]
    extras = [item for item in result.extra_ids if item not in skipped and item not in result.required]
    candidates = [item for item in pack + extras if item not in result.dlc_exclusions]
    candidate_set = set(candidates)
    by_package: dict[str, list[str]] = {}
    for item_id in candidates:
        package = result.installed_package_ids.get(item_id, "").lower() if item_id in result.installed_ids else ""
        if package:
            by_package.setdefault(package, []).append(item_id)
    dlc_packages = {result.installed_package_ids.get(item, "").lower(): item for item in result.dlc_exclusions}

    wanted: set[str] = set()
    to_subscribe: dict[str, str] = {}
    not_found: list[str] = []
    dlc_skipped: list[str] = []
    for package in save.package_ids:
        if package.startswith("ludeon.rimworld"):
            continue
        steam = save.steam_ids.get(package, "")
        steam = result.replaced_items.get(steam, result.merged_items.get(steam, steam))
        options = by_package.get(package, [])
        if steam and steam in options:
            wanted.add(steam)
        elif options:
            wanted.add(next((item for item in options if item in result.required), options[0]))
        elif steam in candidate_set:
            wanted.add(steam)  # A pack mod that isn't downloaded yet: it shows in Missing Mods.
        elif steam in result.dlc_exclusions or package in dlc_packages:
            dlc_skipped.append(steam if steam in result.dlc_exclusions else dlc_packages[package])
        elif steam in choices["active"]:
            wanted.add(steam)  # Already subscribed from an earlier load; Steam is still downloading it.
        elif steam:
            to_subscribe[steam] = save.names.get(package) or package
        else:
            not_found.append(save.names.get(package) or package)

    targets: dict[str, str] = {}
    turn_on: list[str] = []
    turn_off: list[str] = []
    overridden: list[str] = []
    for item_id in candidates:
        in_pack = item_id in result.required
        state = mod_override(item_id, choices)
        on_now = state in ("pinned", "active") or (in_pack and state not in ("disabled", "inactive"))
        want = item_id in wanted
        if want == on_now:
            continue
        targets[item_id] = ("default" if in_pack else "active") if want else ("inactive" if in_pack else "default")
        (turn_on if want else turn_off).append(item_id)
        if state in ("pinned", "disabled"):
            overridden.append(item_id)

    save_dlcs = {package for package in save.package_ids if package in DLC_PACKAGES}
    loaded_dlcs = set(existing_ludeon_active_mods(result.mods_config_path, result.local_mods_path)) - set(result.excluded_dlcs)
    return SaveListPlan(
        targets, turn_on, turn_off, overridden, len(wanted), to_subscribe, not_found, dlc_skipped,
        dlc_added=[name for package, name in DLC_PACKAGES.items() if package in save_dlcs and package in result.excluded_dlcs],
        dlc_unused=[name for package, name in DLC_PACKAGES.items() if package in loaded_dlcs and package not in save_dlcs],
    )


MOD_LIST_FORMAT = "progression-launcher-mod-list"


def mod_lists_folder() -> Path:
    """Where Export list suggests saving, and where Import list > From export file opens: a Mod lists
    folder beside the launcher's settings."""
    return app_data_dir() / "Mod lists"


def write_mod_list_export(path: Path, mods: list[tuple[str, str, str]], game_version: str = "") -> None:
    """Export list: write the Active list in load order as JSON. mods holds
    (package ID, Workshop ID or "", name) per entry, DLC included."""
    data = {
        "format": MOD_LIST_FORMAT,
        "version": 1,
        "exported": _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "gameVersion": game_version,
        "mods": [{"packageId": package, "steamId": steam, "name": name} for package, steam, name in mods],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(temp, path)


def read_mod_list_export(path: Path) -> SaveModList:
    """Read a file from Export list in the same shape as a save's header, so the same plan and review apply."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError(f"{path.name} isn't a readable mod list. Choose a file created with Export list.") from exc
    if not isinstance(data, dict) or data.get("format") != MOD_LIST_FORMAT or not isinstance(data.get("mods"), list):
        raise ValueError(f"{path.name} isn't a mod list saved by the launcher's Export list.")
    packages: dict[str, None] = {}
    steam: dict[str, str] = {}
    titles: dict[str, str] = {}
    for entry in data["mods"]:
        if not isinstance(entry, dict):
            continue
        package = str(entry.get("packageId") or "").strip().lower()
        if package.endswith(STEAM_PACKAGE_POSTFIX):
            package = package[: -len(STEAM_PACKAGE_POSTFIX)]
        if not package or package in packages:
            continue
        packages[package] = None
        steam_id = str(entry.get("steamId") or "").strip()
        if steam_id.isdigit() and steam_id.strip("0"):
            steam[package] = steam_id
        name = str(entry.get("name") or "").strip()
        if name:
            titles[package] = name
    if not packages:
        raise ValueError(f"{path.name} doesn't list any mods.")
    return SaveModList(tuple(packages), steam, titles, str(data.get("gameVersion") or "").strip())
