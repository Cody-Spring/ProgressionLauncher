"""Reading and writing RimWorld's ModsConfig.xml and preparing a live launch."""
from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

from .config import DLC_PACKAGES
from .system import STEAM_PACKAGE_POSTFIX
from .steam_paths import rimworld_is_running


def installed_expansions(local_mods_path: Path) -> list[str]:
    """Expansion package IDs in RimWorld's Data folder (beside its Mods folder), in release order."""
    data = rimworld_game_root_from_mods_path(local_mods_path) / "Data"
    found: set[str] = set()
    try:
        folders = [folder for folder in data.iterdir() if folder.is_dir()]
    except OSError:
        return []
    for folder in folders:
        try:
            about = ET.parse(folder / "About" / "About.xml").getroot()
        except (OSError, ET.ParseError):
            continue
        found.add((about.findtext("packageId") or about.findtext("PackageId") or "").strip().lower())
    return [package for package in DLC_PACKAGES if package in found]


def existing_ludeon_active_mods(path: Path, local_mods_path: Path | None = None) -> list[str]:
    """Core and the expansions active in ModsConfig.xml. Before RimWorld's first run there is no
    ModsConfig.xml yet, and RimWorld turns on every installed expansion when it creates one, so the
    expansions in its Data folder count as active."""
    if not path.exists():
        return ["ludeon.rimworld", *(installed_expansions(local_mods_path) if local_mods_path else [])]
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError:
        return ["ludeon.rimworld"]
    active = root.find("activeMods")
    if active is None:
        return ["ludeon.rimworld"]
    package_ids = []
    for li in active.findall("li"):
        text = (li.text or "").strip().lower()
        if text.startswith("ludeon.rimworld") and text not in package_ids:
            package_ids.append(text)
    return package_ids or ["ludeon.rimworld"]


def raw_active_mods(path: Path) -> list[str]:
    """Active package IDs exactly as ModsConfig.xml lists them, lowercased."""
    try:
        active = ET.parse(path).getroot().find("activeMods")
    except (OSError, ET.ParseError):
        return []
    return [(li.text or "").strip().lower() for li in active.findall("li")] if active is not None else []


def existing_active_mods(path: Path) -> list[str]:
    if not path.exists():
        return []
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError:
        return []
    active = root.find("activeMods")
    if active is None:
        return []
    package_ids: dict[str, None] = {}
    for li in active.findall("li"):
        text = (li.text or "").strip().lower()
        if text.endswith(STEAM_PACKAGE_POSTFIX):
            text = text[: -len(STEAM_PACKAGE_POSTFIX)]
        if text:
            package_ids[text] = None
    return list(package_ids)


def existing_config_version(path: Path) -> str:
    if not path.exists():
        return "1.6"
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError:
        return "1.6"
    return (root.findtext("version") or "1.6").strip()


def existing_known_expansions(path: Path) -> list[str]:
    defaults = [
        "ludeon.rimworld.royalty",
        "ludeon.rimworld.ideology",
        "ludeon.rimworld.biotech",
        "ludeon.rimworld.anomaly",
        "ludeon.rimworld.odyssey",
    ]
    if not path.exists():
        return defaults
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError:
        return defaults
    known = root.find("knownExpansions")
    if known is None:
        return defaults
    package_ids = []
    for li in known.findall("li"):
        text = (li.text or "").strip().lower()
        if text and text not in package_ids:
            package_ids.append(text)
    for default in defaults:
        if default not in package_ids:
            package_ids.append(default)
    return package_ids


def write_mods_config(
    result: ScanResult,
    progress,
    sort_result: SortResult | None = None,
) -> Path:
    verify_merged_replacements(result)
    sort_result = sort_result or get_or_build_sort_result(result, progress)
    forbidden = result.excluded_dlcs | {
        result.installed_package_ids[item] for item in result.dlc_exclusions if item in result.installed_package_ids
    }
    if forbidden & set(sort_result.package_ids):
        raise RuntimeError("The prepared mod list includes DLC-excluded content. Scan and sort again before applying it.")
    if not sort_result.package_ids:
        raise RuntimeError("No installed Workshop package IDs were found. Download the missing mods first, then scan again.")

    root = ET.Element("ModsConfigData")
    version = ET.SubElement(root, "version")
    version.text = existing_config_version(result.mods_config_path)
    active_mods = ET.SubElement(root, "activeMods")
    for package_id in config_package_ids(result, sort_result.package_ids):
        ET.SubElement(active_mods, "li").text = package_id
    known_expansions = ET.SubElement(root, "knownExpansions")
    for dlc in existing_known_expansions(result.mods_config_path):
        li = ET.SubElement(known_expansions, "li")
        li.text = dlc

    tree = ET.ElementTree(root)
    ET.indent(tree, space="\t")
    config_bytes = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    try:
        unchanged = result.mods_config_path.read_bytes() == config_bytes
    except FileNotFoundError:
        unchanged = False
    if unchanged:
        progress("ModsConfig.xml already matches the prepared load order.")
        return result.mods_config_path
    progress("Backing up ModsConfig.xml...")
    result.mods_config_path.parent.mkdir(parents=True, exist_ok=True)
    backup_file(result.mods_config_path)
    result.mods_config_path.write_bytes(config_bytes)
    save_cached_sort_result(result, sort_result)
    progress(
        "Wrote "
        f"{len(sort_result.package_ids)} active mods using {sort_result.dependency_edges} dependency "
        f"and {sort_result.load_rule_edges} load-order rules."
    )
    if sort_result.broken_edges:
        progress(f"Sort note: broke {sort_result.broken_edges} conflicting/cyclic rules to finish the order.")
    return result.mods_config_path


def unloadable_kept_on_message(result: ScanResult, item_ids: set[str]) -> str:
    """Name each mod you chose to load that RimWorld can't load, and say why."""
    lines = []
    missing_names = False
    for item_id in sorted(item_ids, key=mod_item_sort_key):
        title = result.display_mod_name(item_id)
        if item_id.isdigit() and title != f"Workshop mod {item_id}":
            title = f"{title} ({item_id})"
        missing_names |= title.startswith("Unknown local mod")
        choice = "moved to Active" if item_id in result.moved_active_ids else "pinned to always load"
        if item_id not in result.installed_ids:
            reason = ("it isn't installed. Subscribe to it on Steam or download a local copy"
                      if item_id.isdigit() else "its local folder is missing. Restore or reinstall the mod")
        elif item_id in result.unregistered_ids:
            reason = "Steam hasn't registered its Workshop files. Subscribe again or download a local copy"
        else:
            reason = "its mod information is incomplete. Reinstall or repair the mod"
        lines.append(f"• {title}: {choice}, but {reason}.")
    unknown_note = ("\n\nThe launcher no longer has the name of an unknown local mod. "
                    "Its saved choice is still shown in Inactive Mods so you can clear it." if missing_names else "")
    return ("Cannot launch: these mods are set to load, but RimWorld can't load them:\n"
            + "\n".join(lines)
            + unknown_note
            + "\n\nRestore the mods, or find them in Inactive Mods and right-click them. "
              "Choose Reset to Progression default for moved mods, or Unpin for pinned mods. "
              "Then try Play Now again.")


def prepare_live_launch_config(result: ScanResult, progress, *, allow_missing: bool = False) -> SortResult:
    """Apply choices and verify the on-disk profile before any live Steam launch."""
    if rimworld_is_running():
        raise RuntimeError("Close RimWorld before applying the live mod profile.")
    unavailable = result.always_enabled_ids - result.installed_ids
    invalid = {
        item_id for item_id in result.always_enabled_ids
        if not result.installed_package_ids.get(item_id)
        or item_id in result.unregistered_ids
    }
    if unavailable or invalid:
        raise RuntimeError(unloadable_kept_on_message(result, unavailable | invalid))
    if (result.missing_ids or result.unregistered_ids) and not allow_missing:
        raise RuntimeError("Cannot launch: required mods are missing or not loadable. Use PLAY NOW to install them.")
    sort_result = get_or_build_sort_result(result, progress)
    pinned_packages = {
        result.installed_package_ids[item_id].lower()
        for item_id in result.always_enabled_ids
    }
    if not pinned_packages <= set(sort_result.package_ids):
        raise RuntimeError("Cannot launch: the prepared load order omitted an Always Enabled mod.")
    write_mods_config(result, progress, sort_result)
    active = set(existing_active_mods(result.mods_config_path))
    if active != set(sort_result.package_ids) or not pinned_packages <= active:
        raise RuntimeError("Cannot launch: ModsConfig.xml does not match the prepared active mod list.")
    progress(f"Verified live ModsConfig.xml: {len(active)} active mods, including {len(pinned_packages)} Always Enabled mods.")
    return sort_result


# Imported last: these modules import this one too.
from .models import ScanResult, SortResult
from .mod_state import config_package_ids, mod_item_sort_key
from .steam_ugc import backup_file, rimworld_game_root_from_mods_path
from .sorting import get_or_build_sort_result, save_cached_sort_result, verify_merged_replacements
