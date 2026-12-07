"""Scanning mod folders, About.xml metadata, DLC filtering, replacements and scan_with_required."""
from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
import re
import threading
import xml.etree.ElementTree as ET
from pathlib import Path

from .config import (
    COLLECTIONS,
    DLC_PACKAGES,
    DLC_REQUIREMENT_CORRECTIONS,
    MERGED_WORKSHOP_ITEMS,
    WORKSHOP_REPLACEMENTS,
    WORKSHOP_URL,
)
from .system import CACHE_PATH, LOCAL_METADATA_CACHE_PATH, mod_folder_key


def fetch_required_items(
    progress,
    *,
    refresh_titles: bool = True,
    save_cache: bool = True,
    fallback_to_cache: bool = True,
) -> dict[str, WorkshopItem]:
    required: dict[str, WorkshopItem] = {}
    cached = load_collection_cache()
    try:
        def fetch_collection(entry: tuple[str, str]) -> tuple[str, list[WorkshopItem]]:
            name, collection_id = entry
            progress(f"Fetching {name} collection via Steam API...")
            return name, fetch_collection_items_api(name, collection_id, cached, refresh_titles=refresh_titles)

        fetched: dict[str, list[WorkshopItem]] = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(COLLECTIONS)) as executor:
            futures = [executor.submit(fetch_collection, entry) for entry in COLLECTIONS.items()]
            for future in concurrent.futures.as_completed(futures):
                name, items = future.result()
                if not items:
                    raise RuntimeError(f"No Workshop items found in {name}.")
                fetched[name] = items
                progress(f"{name}: {len(items)} items")

        for name in COLLECTIONS:
            items = fetched[name]
            for item in items:
                required[item.item_id] = item
        progress("Fetched live Workshop collection membership.")
        if save_cache and (not CACHE_PATH.exists() or list(required.values()) != list(cached.values())):
            save_collection_cache(required)
        return required
    except Exception as api_error:
        progress(f"Steam API fetch failed: {api_error}")

    try:
        required.clear()
        for name, collection_id in COLLECTIONS.items():
            progress(f"Fetching {name} collection page...")
            html = fetch_url(WORKSHOP_URL.format(id=collection_id))
            items = parse_collection_items(name, collection_id, html)
            if not items:
                raise RuntimeError(f"No Workshop items found in {name}. Steam may have changed the page or blocked the request.")
            for item in items:
                required[item.item_id] = item
            progress(f"{name}: {len(items)} items")
        if save_cache:
            save_collection_cache(required)
        return required
    except Exception as html_error:
        cached = load_collection_cache() if fallback_to_cache else {}
        if cached:
            progress(f"Using cached collection list with {len(cached)} items after Steam fetch failure: {html_error}")
            return cached
        raise html_error


def read_package_id(mod_dir: Path) -> str:
    about_path = mod_dir / "About" / "About.xml"
    if not about_path.exists():
        return ""
    try:
        root = ET.parse(about_path).getroot()
    except ET.ParseError:
        return ""
    package = root.findtext("packageId") or root.findtext("PackageId") or ""
    return package.strip().lower()


def xml_text_values(parent: ET.Element | None, tag_name: str | None = None) -> list[str]:
    if parent is None:
        return []
    values: list[str] = []
    iterable = parent.iter(tag_name) if tag_name else parent.iter()
    for elem in iterable:
        if len(elem):
            continue
        text = (elem.text or "").strip().lower()
        if text:
            values.append(text)
    return values


# RimWorld rich text (<color=..>, <b>) and Steam BBCode ([b], [url=..]) in About.xml descriptions.
ABOUT_MARKUP = re.compile(r"</?(?:color|b|i|size|material|quad)\b[^>]*>|\[/?(?:[a-z*]+|h[1-6])(?:=[^\]]*)?\]", re.IGNORECASE)
ABOUT_DESCRIPTION_LIMIT = 1400
_about_details_cache: dict[tuple[str, int], dict[str, object]] = {}


def read_about_details(mod_dir: Path) -> dict[str, object]:
    """Author, supported versions and description from About.xml, for MOD DETAILS. Cached by file time."""
    about = mod_dir / "About" / "About.xml"
    try:
        key = (str(about), about.stat().st_mtime_ns)
    except OSError:
        return {}
    if key in _about_details_cache:
        return _about_details_cache[key]
    details: dict[str, object] = {}
    try:
        root = ET.parse(about).getroot()
    except (ET.ParseError, OSError, ValueError):
        root = None
    if root is not None:
        def leaves(tag):
            node = root.find(tag)
            return [" ".join((li.text or "").split()) for li in node if (li.text or "").strip()] if node is not None else []
        authors = leaves("authors") or [part.strip() for part in (root.findtext("author") or "").split(",") if part.strip()]
        details["authors"] = list(dict.fromkeys(authors))
        details["versions"] = [v for v in leaves("supportedVersions") if re.fullmatch(r"v?\d+(\.\d+)*", v)]
        text = ABOUT_MARKUP.sub("", (root.findtext("description") or "").replace("\\n", "\n"))
        lines = [" ".join(line.split()) for line in text.strip().splitlines()]
        text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
        if len(text) > ABOUT_DESCRIPTION_LIMIT:
            text = text[:ABOUT_DESCRIPTION_LIMIT].rsplit(" ", 1)[0].rstrip(" ,.;:") + "…"
        details["description"] = text
    if len(_about_details_cache) >= 300:
        _about_details_cache.pop(next(iter(_about_details_cache)))
    _about_details_cache[key] = details
    return details


def read_mod_metadata(mod_dir: Path, item_id: str) -> ModMetadata | None:
    about_path = mod_dir / "About" / "About.xml"
    try:
        root = ET.parse(about_path).getroot()
    except (FileNotFoundError, NotADirectoryError, ET.ParseError):
        return None

    package_id = (root.findtext("packageId") or root.findtext("PackageId") or "").strip().lower()
    if not package_id:
        return None

    name = (root.findtext("name") or root.findtext("Name") or item_id).strip()
    dependencies = xml_text_values(root.find("modDependencies"), "packageId")
    load_after = xml_text_values(root.find("loadAfter"), "li")
    load_before = xml_text_values(root.find("loadBefore"), "li")
    by_version = root.find("modDependenciesByVersion")
    return ModMetadata(
        item_id=item_id,
        package_id=package_id,
        name=name,
        dependencies=tuple(dict.fromkeys(dependencies)),
        load_after=tuple(dict.fromkeys(load_after)),
        load_before=tuple(dict.fromkeys(load_before)),
        dependencies_by_version=tuple(
            (node.tag.removeprefix("v"), tuple(xml_text_values(node, "packageId")))
            for node in by_version
        ) if by_version is not None else (),
    )


_local_metadata_cache: dict[str, dict] | None = None
_local_metadata_cache_dirty = False
_local_metadata_cache_hits = 0
_metadata_cache_lock = threading.RLock()


def load_local_metadata_cache() -> dict[str, dict]:
    global _local_metadata_cache
    with _metadata_cache_lock:
        if _local_metadata_cache is not None:
            return _local_metadata_cache
        try:
            payload = json.loads(LOCAL_METADATA_CACHE_PATH.read_text(encoding="utf-8"))
            entries = payload.get("entries", {})
            _local_metadata_cache = entries if isinstance(entries, dict) else {}
        except (OSError, json.JSONDecodeError):
            _local_metadata_cache = {}
        return _local_metadata_cache


def save_local_metadata_cache() -> None:
    global _local_metadata_cache_dirty
    with _metadata_cache_lock:
        if not _local_metadata_cache_dirty:
            return
        LOCAL_METADATA_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        LOCAL_METADATA_CACHE_PATH.write_text(
            json.dumps({"entries": load_local_metadata_cache()}, separators=(",", ":")),
            encoding="utf-8",
        )
        _local_metadata_cache_dirty = False


def cached_mod_metadata(mod_dir: Path, item_id: str) -> ModMetadata | None:
    global _local_metadata_cache_dirty, _local_metadata_cache_hits
    about_path = mod_dir / "About" / "About.xml"
    try:
        stat = about_path.stat()
    except FileNotFoundError:
        return None
    except OSError:
        return read_mod_metadata(mod_dir, item_id)
    signature = [stat.st_mtime_ns, stat.st_size]
    cache = load_local_metadata_cache()
    key = str(about_path.resolve())
    cached = cache.get(key)
    if isinstance(cached, dict) and cached.get("signature") == signature and cached.get("schema") == 2:
        with _metadata_cache_lock:
            _local_metadata_cache_hits += 1
        metadata = cached.get("metadata")
        if not isinstance(metadata, dict):
            return None
        return ModMetadata(
            item_id=item_id,
            package_id=str(metadata.get("package_id", "")),
            name=str(metadata.get("name", item_id)),
            dependencies=tuple(str(value) for value in metadata.get("dependencies", [])),
            load_after=tuple(str(value) for value in metadata.get("load_after", [])),
            load_before=tuple(str(value) for value in metadata.get("load_before", [])),
            dependencies_by_version=tuple((str(version), tuple(deps)) for version, deps in metadata.get("dependencies_by_version", [])),
        )

    metadata = read_mod_metadata(mod_dir, item_id)
    with _metadata_cache_lock:
        cache[key] = {
            "schema": 2,
            "signature": signature,
            "metadata": (
                {
                    "package_id": metadata.package_id,
                    "name": metadata.name,
                    "dependencies": list(metadata.dependencies),
                    "load_after": list(metadata.load_after),
                    "load_before": list(metadata.load_before),
                    "dependencies_by_version": metadata.dependencies_by_version,
                }
                if metadata
                else None
            ),
        }
        _local_metadata_cache_dirty = True
    return metadata


def read_installed_metadata(item_paths: dict[str, Path], item_ids: list[str]) -> dict[str, ModMetadata]:
    metadata: dict[str, ModMetadata] = {}
    for item_id in item_ids:
        mod_path = item_paths.get(item_id)
        if not mod_path:
            continue
        meta = cached_mod_metadata(mod_path, item_id)
        if meta and meta.package_id not in metadata:
            metadata[meta.package_id] = meta
    save_local_metadata_cache()
    return metadata


def scan_mod_folder(root_path: Path, *, include_custom: bool = False,
                    preview_metadata: dict[Path, ModMetadata | None] | None = None,
                    folder_snapshot: set | None = None,
                    duplicate_paths: list[tuple[Path, Path]] | None = None) -> tuple[set[str], dict[str, str], dict[str, Path]]:
    installed_ids: set[str] = set()
    package_ids: dict[str, str] = {}
    item_paths: dict[str, Path] = {}
    if not root_path.exists():
        return installed_ids, package_ids, item_paths

    with os.scandir(root_path) as entries:
        children = []
        for entry in entries:
            try:
                if entry.is_dir():
                    children.append(root_path / entry.name)
            except OSError:
                continue
    if folder_snapshot is not None:
        root_key = mod_folder_key(root_path)
        folder_snapshot.update((root_key, child.name) for child in children)
    candidates = [child for child in children
                  if not child.name.startswith(".") and (child.name.isdigit() or include_custom)]
    # Resolve and parse independent About.xml files concurrently. Keep the original
    # directory order when selecting duplicate package IDs. Load the shared cache
    # before starting workers so they all update the same dictionary.
    load_local_metadata_cache()
    if len(candidates) >= 50:
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
            metadata_list = list(executor.map(lambda child: cached_mod_metadata(child, child.name), candidates))
    else:
        metadata_list = [cached_mod_metadata(child, child.name) for child in candidates]
    for child, metadata in zip(candidates, metadata_list):
        if metadata is None and child.name.isdigit() and not folder_has_files(child):
            continue  # An empty folder tree Steam left behind after an unsubscribe.
        if preview_metadata is not None:
            preview_metadata[child] = metadata
        if child.name.isdigit():
            item_id = child.name
        elif metadata and metadata.package_id:
            # Package identity survives folder renames and distinguishes local mods
            # from Workshop items without inventing a Steam published-file ID.
            item_id = "local." + hashlib.sha256(metadata.package_id.lower().encode("utf-8")).hexdigest()[:16]
        else:
            continue
        if item_id in item_paths:
            if duplicate_paths is None:
                raise RuntimeError(f"Duplicate local mod package in {item_paths[item_id]} and {child}")
            duplicate_paths.append((item_paths[item_id], child))
            continue
        installed_ids.add(item_id)
        item_paths[item_id] = child
        if metadata and metadata.package_id:
            package_ids[item_id] = metadata.package_id
    save_local_metadata_cache()
    return installed_ids, package_ids, item_paths


def extra_mod_label(result: ScanResult, item_id: str) -> str:
    package_id = result.installed_package_ids.get(item_id, "")
    metadata = result.metadata_for_display(item_id)
    name = metadata.name if metadata else package_id or item_id
    label = f"{name}  [{package_id}]" if package_id else name
    return f"{item_id}  {label}" if item_id.isdigit() else label


def normalize_excluded_dlcs(values) -> set[str]:
    if not isinstance(values, (list, tuple, set, frozenset)):
        return set()
    return {str(value).lower() for value in values if str(value).lower() in DLC_PACKAGES}


def scan_game_version(local_mods_path: Path, config_path: Path) -> str:
    try:
        return (rimworld_game_root_from_mods_path(local_mods_path) / "Version.txt").read_text(encoding="utf-8").strip()
    except OSError:
        return existing_config_version(config_path)


def dependencies_for_version(metadata: ModMetadata, game_version: str) -> set[str]:
    if not metadata.dependencies_by_version:
        return set(metadata.dependencies)
    def version_key(value):
        match = re.match(r"v?(\d+)\.(\d+)", value)
        return tuple(map(int, match.groups())) if match else (0, 0)
    target = version_key(game_version)
    candidates = [(version_key(version), deps) for version, deps in metadata.dependencies_by_version if version_key(version) <= target]
    selected = max(candidates, key=lambda item: item[0])[1] if candidates else ()
    return set(metadata.dependencies) | set(selected)


def remembered_dlc_metadata(missing: set[str], mod_roots: tuple[Path, Path]) -> dict[str, ModMetadata]:
    if not missing:
        return {}
    # Remember previously read requirements when a mod is currently absent.
    # Unknown first-time downloads are checked on the mandatory post-download scan.
    remembered = {}
    roots = {path.resolve() for path in mod_roots}
    parent_matches: dict[Path, bool] = {}
    for path_text, entry in list(load_local_metadata_cache().items()):
        path = Path(path_text)
        if len(path.parents) < 3:
            continue
        item_id = path.parents[1].name
        record = entry.get("metadata") if isinstance(entry, dict) else None
        if item_id not in missing or not isinstance(record, dict):
            continue
        parent = path.parents[2]
        if parent not in parent_matches:
            parent_matches[parent] = parent.resolve() in roots
        if not parent_matches[parent]:
            continue
        signature = entry.get("signature", [0])[0]
        if signature < remembered.get(item_id, (0, None))[0]:
            continue
        remembered[item_id] = (signature, ModMetadata(
            item_id, str(record.get("package_id", "")).lower(), str(record.get("name", item_id)),
            tuple(record.get("dependencies", [])), (), (),
            tuple((str(v), tuple(deps)) for v, deps in record.get("dependencies_by_version", [])),
        ))
    return {item_id: metadata for item_id, (_, metadata) in remembered.items()}


def dlc_excluded_mods(required: dict[str, WorkshopItem], item_paths: dict[str, Path],
                      excluded_dlcs: set[str], game_version: str, mod_roots: tuple[Path, Path],
                      preview_metadata: dict[Path, ModMetadata | None] | None = None) -> dict[str, tuple[str, ...]]:
    if not excluded_dlcs:
        return {}
    installed = {}
    for item_id, path in item_paths.items():
        metadata = (preview_metadata[path] if preview_metadata is not None and path in preview_metadata
                    else cached_mod_metadata(path, item_id))
        if metadata is not None:
            installed[item_id] = metadata
    remembered = remembered_dlc_metadata(required.keys() - installed.keys(), mod_roots)
    corrections_by_id = {item_id: (package, dlc) for package, (item_id, dlc) in DLC_REQUIREMENT_CORRECTIONS.items()}
    item_packages = {}
    dependents: dict[str, set[str]] = {}
    for item_id in set(required) | set(item_paths):
        metadata = installed.get(item_id) or remembered.get(item_id)
        correction = corrections_by_id.get(item_id)
        package = metadata.package_id if metadata else correction[0] if correction else "workshop." + item_id
        item_packages[item_id] = package
        deps = dependencies_for_version(metadata, game_version) if metadata else set()
        if package in DLC_REQUIREMENT_CORRECTIONS:
            deps.add(DLC_REQUIREMENT_CORRECTIONS[package][1])
        if correction:
            deps.add(correction[1])
        for dependency in deps:
            dependents.setdefault(dependency, set()).add(package)
    reasons: dict[str, set[str]] = {}
    for dlc in excluded_dlcs:
        pending = [dlc]
        while pending:
            package = pending.pop()
            causes = reasons.setdefault(package, set())
            if dlc not in causes:
                causes.add(dlc)
                pending.extend(dependents.get(package, ()))
    return {item: tuple(sorted(reasons[package])) for item, package in item_packages.items() if package in reasons}


def verified_aspen_provider(mod_path: Path, config_path: Path, local_mods_path: Path) -> bool:
    """Recognize the merged Aspen content in the effective, loadable Core copy."""
    try:
        version_path = rimworld_game_root_from_mods_path(local_mods_path) / "Version.txt"
        version = version_path.read_text(encoding="utf-8") if version_path.is_file() else (
            existing_config_version(config_path) if config_path.is_file() else ""
        )
        match = re.match(r"(1\.[67])(?:\D|$)", version.strip())
        if not match or read_package_id(mod_path).lower() != "regrowth.botr.core":
            return False
        folders = ET.parse(mod_path / "loadFolders.xml").getroot()
        branch = folders.find("v" + match.group(1))
        if branch is None and match.group(1) == "1.7":
            branch = folders.find("v1.6")
        if branch is None:
            return False
        # Only an unconditional content folder qualifies. Do not infer a merger
        # from an unrelated version, conditional patch, cached title or version number.
        roots = [(node.text or "").strip() for node in branch.findall("li") if not node.attrib]
        for root in roots:
            if root not in {"1.6", "1.7"}:
                continue
            content = mod_path / root
            biome = ET.parse(content / "Defs/BiomeDefs/Biomes_Aspen.xml").getroot()
            plants = ET.parse(content / "Defs/ThingDefs_Plants/Plants_Wild_Aspen.xml").getroot()
            biome_names = {node.text for node in biome.findall("./BiomeDef/defName")}
            plant_names = {node.text for node in plants.findall("./ThingDef/defName")}
            assembly = (content / "Assemblies/ReGrowthCore.dll").read_bytes()
            if ("RG_AspenForest" in biome_names
                    and {"RG_Plant_AspenGrass", "RG_Plant_TreeAspenRed", "RG_Plant_TreeAspenYellow"} <= plant_names
                    and b"BiomeWorker_AspenForest" in assembly):
                return True
    except (OSError, ET.ParseError):
        return False
    return False


def remembered_workshop_packages(item_ids) -> dict[str, str]:
    """Package IDs read earlier from any <id>/About/About.xml, for Workshop items not on disk now."""
    wanted, found = set(item_ids), {}
    if not wanted:
        return found
    for path_text, entry in list(load_local_metadata_cache().items()):
        path = Path(path_text)
        if len(path.parents) < 2 or path.parents[1].name not in wanted:
            continue
        metadata = entry.get("metadata") if isinstance(entry, dict) else None
        if isinstance(metadata, dict) and metadata.get("package_id"):
            found.setdefault(path.parents[1].name, str(metadata["package_id"]).lower())
    return found


def adopt_local_copies(required, steam_ready_ids, workshop_package_ids, local_ids, local_package_ids,
                       local_paths, progress) -> set[str]:
    """Let a local copy under any folder name stand in for a pack mod with the same package ID.

    Without this the pack entry looks missing, and Subscribe or a SteamCMD download
    would add a second copy of a mod that is already installed.
    """
    pending = [item_id for item_id in required
               if item_id.isdigit() and item_id not in steam_ready_ids and item_id not in local_ids]
    if not pending:
        return set()
    by_package: dict[str, str] = {}
    for local_id in sorted(local_ids):
        package = local_package_ids.get(local_id, "").lower()
        if package and not local_id.isdigit():
            by_package.setdefault(package, local_id)
    if not by_package:
        return set()
    packages = {item_id: workshop_package_ids[item_id].lower() for item_id in pending if workshop_package_ids.get(item_id)}
    packages.update({item_id: package for item_id, package in
                     remembered_workshop_packages(set(pending) - set(packages)).items()})
    adopted = set()
    for item_id in pending:
        local_id = by_package.pop(packages.get(item_id, ""), None)
        if local_id is None:
            continue
        local_ids.discard(local_id)
        local_ids.add(item_id)
        local_package_ids[item_id] = local_package_ids.pop(local_id)
        local_paths[item_id] = local_paths.pop(local_id)
        adopted.add(item_id)
        title = required[item_id].title or item_id
        progress(f"Using the local copy of {title} ({item_id}) in {local_paths[item_id].name}; it has the same package ID.")
    return adopted


def resolve_workshop_replacements(required, package_ids, ready_ids, always_enabled, disabled,
                                  mod_roots, progress):
    replaced, titles, expected = {}, {}, {}
    for old, (title, new, new_title, package) in WORKSHOP_REPLACEMENTS.items():
        if old not in required or old in always_enabled:
            continue
        item = required.pop(old)
        required.setdefault(new, WorkshopItem(item.collection, new, new_title))
        replaced[old], titles[old], expected[old] = new, title, package
        progress(f"Replacement: {title} ({old}) → {new_title} ({new}).")
    # Once an item has been read, its package ID can connect it to another
    # loadable entry selected by the current pack. This also handles future forks.
    remembered = {}
    pending = set(required) - (ready_ids & package_ids.keys()) - always_enabled - disabled
    if not pending:
        return replaced, titles, expected
    roots = {root.resolve() for root in mod_roots}
    parent_matches: dict[Path, bool] = {}
    for path_text, entry in list(load_local_metadata_cache().items()):
        path = Path(path_text)
        if len(path.parents) < 3:
            continue
        item_id = path.parents[1].name
        metadata = entry.get("metadata", {}) if isinstance(entry, dict) else {}
        if item_id in pending and metadata and metadata.get("package_id"):
            parent = path.parents[2]
            if parent not in parent_matches:
                parent_matches[parent] = parent.resolve() in roots
            if parent_matches[parent]:
                remembered[item_id] = metadata
    if not remembered:
        return replaced, titles, expected
    by_package = {}
    for item_id in required:
        if item_id in ready_ids and (item_id not in disabled or item_id in always_enabled):
            package = package_ids.get(item_id, "").lower()
            if package: by_package.setdefault(package, item_id)
    for old, metadata in remembered.items():
        if old in always_enabled or old in disabled: continue
        package = str(metadata["package_id"]).lower()
        new = by_package.get(package)
        if not new or new == old: continue
        item = required.pop(old)
        title = item.title or metadata.get("name") or old
        replaced[old], titles[old], expected[old] = new, title, package
        progress(f"Package match: {title} ({old}) is supplied by the pack's installed item {new} [{package}].")
    return replaced, titles, expected


def scan_with_required(
    required_snapshot: dict[str, WorkshopItem],
    workshop_path: Path,
    local_mods_path: Path,
    mods_config_path: Path,
    progress,
    exclude_cosmetics: bool = False,
    excluded_dlcs=None,
) -> ScanResult:
    cache_hits_before = _local_metadata_cache_hits
    required = dict(required_snapshot)
    cosmetic_ids = {
        item_id
        for item_id, item in required.items()
        if item.collection == "Cosmetics"
    }
    if exclude_cosmetics:
        required = {
            item_id: item
            for item_id, item in required.items()
            if item_id not in cosmetic_ids
        }
        progress(f"Cosmetics excluded: {len(cosmetic_ids)} pack items will not be downloaded or enabled.")
    progress("Scanning local Workshop folder...")
    preview_metadata = {}
    folder_names = set()
    workshop_ids, workshop_package_ids, workshop_paths = scan_mod_folder(workshop_path, preview_metadata=preview_metadata, folder_snapshot=folder_names)
    progress("Scanning RimWorld local Mods folder...")
    duplicate_folders: list[tuple[Path, Path]] = []
    local_ids, local_package_ids, local_paths = scan_mod_folder(local_mods_path, include_custom=True, preview_metadata=preview_metadata, folder_snapshot=folder_names, duplicate_paths=duplicate_folders)
    local_folders_by_package: dict[str, list[Path]] = {}
    for local_id, path in local_paths.items():
        if local_package_ids.get(local_id):
            local_folders_by_package.setdefault(local_package_ids[local_id].lower(), []).append(path)
    for kept, extra in duplicate_folders:
        local_folders_by_package[preview_metadata[kept].package_id.lower()].append(extra)
    reused_metadata = _local_metadata_cache_hits - cache_hits_before
    if reused_metadata:
        progress(f"Reused stat-verified metadata for {reused_metadata} unchanged local mod files.")
    registered_ids = registered_workshop_ids(workshop_path)
    steam_ready_ids = workshop_ids & registered_ids if registered_ids else workshop_ids
    # A mod in both the Workshop and local Mods folders lists once, using the chosen copy.
    workshop_by_package = {package.lower(): item_id for item_id, package in workshop_package_ids.items() if package}
    source_choices = load_mod_source_choices()
    dual_source_paths: dict[str, tuple[Path, Path]] = {}
    mod_sources: dict[str, str] = {}
    for local_id, local_path in local_paths.items():
        package = local_package_ids.get(local_id, "").lower()
        steam_id = local_id if local_id in workshop_paths else workshop_by_package.get(package)
        if not steam_id or not package or steam_id not in steam_ready_ids:
            continue
        if workshop_package_ids.get(steam_id, "").lower() != package:
            continue
        dual_source_paths[steam_id] = (workshop_paths[steam_id], local_path)
        mod_sources[steam_id] = source_choices.get(package, "local")
        if local_id != steam_id:
            local_ids.discard(local_id)
            local_package_ids.pop(local_id, None)
    adopted_local_ids = adopt_local_copies(required, steam_ready_ids, workshop_package_ids, local_ids,
                                           local_package_ids, local_paths, progress)
    for item_id in adopted_local_ids:
        mod_sources[item_id] = "local"
    installed_ids = workshop_ids | local_ids
    ready_ids = steam_ready_ids | local_ids
    package_ids = dict(workshop_package_ids)
    package_ids.update(local_package_ids)
    item_paths = dict(workshop_paths)
    item_paths.update({item_id: path for item_id, path in local_paths.items() if item_id in local_ids})
    for item_id, (workshop_copy, local_copy) in dual_source_paths.items():
        item_paths[item_id] = workshop_copy if mod_sources[item_id] == "steam" else local_copy
    required = {
        item_id: item
        for item_id, item in required.items()
        if item.title or item_id in installed_ids or item_id.isdigit()
    }
    choices = load_mod_choices()
    always_enabled_ids, disabled_ids = effective_mod_choices(choices)
    replaced_items, replacement_titles, replacement_packages = resolve_workshop_replacements(
        required, package_ids, ready_ids, always_enabled_ids, disabled_ids,
        (workshop_path, local_mods_path), progress)
    excluded_dlcs = normalize_excluded_dlcs(excluded_dlcs)
    game_version = scan_game_version(local_mods_path, mods_config_path)
    dlc_exclusions = dlc_excluded_mods(required, item_paths, excluded_dlcs, game_version,
                                       (workshop_path, local_mods_path), preview_metadata)
    dlc_excluded_items = {item: required.pop(item) for item in dlc_exclusions if item in required}
    # Exclusions win for the current live profile; the saved pins are untouched.
    always_enabled_ids.difference_update(dlc_exclusions)
    disabled_ids.update(dlc_exclusions)
    if excluded_dlcs:
        progress(f"DLC exclusions: {', '.join(DLC_PACKAGES[dlc] for dlc in sorted(excluded_dlcs))}; skipping {len(dlc_exclusions)} mod(s), including dependent mods.")
    if exclude_cosmetics:
        always_enabled_ids.difference_update(cosmetic_ids)
        disabled_ids.update(cosmetic_ids & installed_ids)
    merged_items: dict[str, str] = {}
    for old_id, (title, provider_id, expected_package) in MERGED_WORKSHOP_ITEMS.items():
        if old_id not in required or old_id in always_enabled_ids:
            continue
        if provider_id not in required and provider_id not in always_enabled_ids:
            continue
        if provider_id in disabled_ids and provider_id not in always_enabled_ids:
            continue
        provider = item_paths.get(provider_id)
        if (provider_id in ready_ids and provider is not None
                and package_ids.get(provider_id, "").lower() == expected_package
                and verified_aspen_provider(provider, mods_config_path, local_mods_path)):
            merged_items[old_id] = provider_id
            del required[old_id]
            progress(f"Verified replacement: {title} is included in installed ReGrowth 2. No separate Aspen download is needed.")
    # Entries Steam reports as deleted are no longer part of the pack in practice:
    # they cannot be downloaded, so they are neither listed nor required. Installed
    # copies and pins keep their existing handling. A known replacement whose own
    # upload was deleted too is dropped along with the retired entry it stood for.
    deleted_entries = [
        item_id for item_id, item in required.items()
        if item.deleted and item_id not in installed_ids and item_id not in always_enabled_ids
    ]
    for item_id in deleted_entries:
        del required[item_id]
    for old_id in [old for old, new in replaced_items.items() if new in deleted_entries]:
        del replaced_items[old_id]
        replacement_titles.pop(old_id, None)
        replacement_packages.pop(old_id, None)
        # With the replacement gone, an installed copy of the original upload is
        # the pack's only edition of that mod, so it counts as the pack entry again.
        if old_id in installed_ids and old_id in required_snapshot:
            required[old_id] = required_snapshot[old_id]
            progress(f"Kept installed {required_snapshot[old_id].title or old_id} ({old_id}): its replacement was deleted from Steam.")
    if deleted_entries:
        progress(f"Ignored {len(deleted_entries)} pack entries that Steam reports as deleted: {', '.join(deleted_entries)}.")
    in_use = None
    duplicate_local_copies: dict[str, tuple[Path, tuple[Path, ...]]] = {}
    for package, folders in local_folders_by_package.items():
        if len(folders) < 2:
            continue
        if in_use is None:
            in_use = {path.resolve() for path in item_paths.values()}
        kept = next((folder for folder in folders if folder.resolve() in in_use), folders[0])
        duplicate_local_copies[package] = (kept, tuple(folder for folder in folders if folder != kept))
        progress(f"Duplicate copies of {package} in the local Mods folder: {', '.join(folder.name for folder in folders)}. "
                 f"RimWorld can load only one; the launcher uses {kept.name}.")
    required_ids = set(required)
    required_order = list(required)
    broken_ids = broken_steam_subscriptions(workshop_path, installed_ids)
    return ScanResult(
        required=required,
        required_order=required_order,
        installed_ids=installed_ids,
        installed_package_ids=package_ids,
        item_paths=item_paths,
        local_steamcmd_ids={item_id for item_id in local_ids if item_id.isdigit()} - adopted_local_ids,
        adopted_local_ids=adopted_local_ids,
        duplicate_local_copies=duplicate_local_copies,
        missing_ids=[item_id for item_id in required_order if item_id not in installed_ids and (item_id not in disabled_ids or item_id in always_enabled_ids)],
        unregistered_ids=[item_id for item_id in required_order if item_id in workshop_ids and item_id not in ready_ids and (item_id not in disabled_ids or item_id in always_enabled_ids)],
        extra_ids=sorted(installed_ids - required_ids, key=mod_item_sort_key),
        ready_ids=[item_id for item_id in required_order if item_id in ready_ids],
        always_enabled_ids=always_enabled_ids,
        disabled_ids=disabled_ids,
        moved_active_ids=choices["active"],
        moved_inactive_ids=choices["inactive"],
        workshop_path=workshop_path,
        local_mods_path=local_mods_path,
        mods_config_path=mods_config_path,
        merged_items=merged_items,
        excluded_dlcs=excluded_dlcs,
        dlc_exclusions=dlc_exclusions,
        dlc_excluded_items=dlc_excluded_items,
        replaced_items=replaced_items,
        replacement_titles=replacement_titles,
        replacement_packages=replacement_packages,
        dual_source_paths=dual_source_paths,
        mod_sources=mod_sources,
        preview_metadata=preview_metadata,
        folder_snapshot=frozenset(folder_names),
        workshop_folder_ids=workshop_ids,
        game_version=game_version,
        broken_subscription_ids=broken_ids,
        broken_titles=workshop_titles(sorted(broken_ids - set(required))) if broken_ids - set(required) else {},
        remembered_mod_names=remembered_mod_names(),
    )


# Imported last: these modules import this one too.
from .models import ModMetadata, ScanResult, WorkshopItem
from .workshop_api import (
    fetch_collection_items_api,
    fetch_url,
    load_collection_cache,
    parse_collection_items,
    save_collection_cache,
)
from .mod_state import (
    effective_mod_choices,
    load_mod_choices,
    load_mod_source_choices,
    mod_item_sort_key,
    remembered_mod_names,
)
from .steam_ugc import folder_has_files, registered_workshop_ids, rimworld_game_root_from_mods_path
from .steam_downloads import broken_steam_subscriptions, workshop_titles
from .mods_config import existing_config_version
