"""Load-order sorting (topological sort, Load them last) and the sort cache."""
from __future__ import annotations

import hashlib
import heapq
import json
import re
import xml.etree.ElementTree as ET

from .system import SORT_CACHE_PATH


def stable_topological_sort(nodes: list[str], edges: list[tuple[str, str]]) -> tuple[list[str], int]:
    node_set = set(nodes)
    priority = {package_id: index for index, package_id in enumerate(nodes)}
    outgoing: dict[str, set[str]] = {package_id: set() for package_id in nodes}
    incoming_count: dict[str, int] = {package_id: 0 for package_id in nodes}

    for before, after in edges:
        if before == after or before not in node_set or after not in node_set:
            continue
        if after not in outgoing[before]:
            outgoing[before].add(after)
            incoming_count[after] += 1

    remaining = set(nodes)
    available = [(priority[node], node) for node in remaining if incoming_count[node] == 0]
    heapq.heapify(available)
    ordered: list[str] = []
    broken_edges = 0
    # Priority never changes. Resume here whenever another cycle blocks the heap.
    cycle_order = (node for index, node in enumerate(nodes) if index == priority[node])
    while remaining:
        if not available:
            chosen = next(node for node in cycle_order if node in remaining)
            broken_edges += incoming_count[chosen]
            incoming_count[chosen] = 0
        else:
            _, chosen = heapq.heappop(available)
        remaining.remove(chosen)
        ordered.append(chosen)
        for after in outgoing[chosen]:
            incoming_count[after] -= 1
            if incoming_count[after] == 0 and after in remaining:
                heapq.heappush(available, (priority[after], after))
    return ordered, broken_edges


def load_them_last_settings(result: ScanResult, active_package_ids, game_version: str) -> tuple[str, list[str]]:
    """Read the active mod's version fallback exactly as its startup hook does."""
    if "ferny.loadthemlast" not in active_package_ids:
        return "", []
    mod_path = next((result.item_paths[item_id] for item_id, package in result.installed_package_ids.items()
                     if package == "ferny.loadthemlast" and item_id in result.item_paths
                     and item_id not in result.dlc_exclusions
                     and ((item_id in result.ready_ids and item_id not in result.disabled_ids)
                          or (item_id in result.always_enabled_ids and item_id in result.installed_ids))), None)
    if mod_path is None:
        return "", []
    current = re.match(r"(\d+)\.(\d+)", game_version)
    if current is None:
        raise RuntimeError("Cannot determine the game version for Load Them Last. Scan again before launching.")
    target = tuple(map(int, current.groups()))
    try:
        candidates = []
        for child in mod_path.iterdir():
            if child.is_dir() and re.fullmatch(r"\d+\.\d+(?:\.\d+){0,2}", child.name):
                version = tuple(map(int, child.name.split(".")))
                if version[:2] <= target and (child / "Settings.xml").is_file():
                    candidates.append((version + (-1,) * (4 - len(version)), child / "Settings.xml"))
        if not candidates:
            return "", []
        settings_path = max(candidates, key=lambda pair: pair[0])[1]
        data = settings_path.read_bytes()
        root = ET.fromstring(data)
    except (OSError, ET.ParseError) as exc:
        raise RuntimeError(f"Cannot read Load Them Last settings before launch: {exc}") from exc
    packages = ["".join(node.itertext()).strip() for node in root.findall(".//loadLast/li")
                if "".join(node.itertext())]
    signature = str(settings_path) + ":" + hashlib.sha256(data).hexdigest()
    return signature, packages


def apply_load_last_order(package_ids: list[str], load_last: list[str]) -> list[str]:
    # Match the mod's remove/append operation, without activating absent mods.
    if not load_last:
        return package_ids.copy()
    tail = set(load_last)
    active = set(package_ids)
    return [package for package in package_ids if package not in tail] + [
        package for package in load_last if package in active
    ]


def active_mod_item_ids(result: ScanResult) -> list[str]:
    ready = set(result.ready_ids)
    active = [item for item in result.ready_ids
              if item not in result.disabled_ids or item in result.always_enabled_ids]
    extra_pins = (result.always_enabled_ids & result.installed_ids) - ready
    active.extend(sorted(extra_pins, key=mod_item_sort_key))
    return [item for item in active if item not in result.dlc_exclusions]


def build_vanilla_sorted_active_list(result: ScanResult) -> SortResult:
    ludeon_mods = [package for package in existing_ludeon_active_mods(result.mods_config_path, result.local_mods_path)
                   if package not in result.excluded_dlcs]
    existing_order = existing_active_mods(result.mods_config_path)
    active_item_ids = active_mod_item_ids(result)
    metadata = read_installed_metadata(result.item_paths, active_item_ids)
    game_version = scan_game_version(result.local_mods_path, result.mods_config_path)
    active_package_ids = [
        result.installed_package_ids[item_id]
        for item_id in active_item_ids
        if item_id in result.installed_package_ids
    ]

    active_set = set(ludeon_mods) | set(active_package_ids)
    pre_core_mods = [
        package_id
        for package_id, meta in metadata.items()
        if package_id in active_set and "ludeon.rimworld" in meta.load_before
    ]

    base_order: list[str] = []
    in_base_order: set[str] = set()

    def add_base(package_id: str) -> None:
        package_id = package_id.lower()
        if package_id in active_set and package_id not in in_base_order:
            base_order.append(package_id)
            in_base_order.add(package_id)

    inserted_pre_core = False
    for package_id in [*existing_order, *ludeon_mods]:
        if package_id.lower() == "ludeon.rimworld" and not inserted_pre_core:
            for pre_core in pre_core_mods:
                add_base(pre_core)
            inserted_pre_core = True
        add_base(package_id)
    if not inserted_pre_core:
        for pre_core in pre_core_mods:
            add_base(pre_core)
    for package_id in active_package_ids:
        add_base(package_id)

    edges: list[tuple[str, str]] = []
    dependency_edges = 0
    load_rule_edges = 0
    ludeon_order = [
        "ludeon.rimworld",
        "ludeon.rimworld.royalty",
        "ludeon.rimworld.ideology",
        "ludeon.rimworld.biotech",
        "ludeon.rimworld.anomaly",
        "ludeon.rimworld.odyssey",
    ]
    for before, after in zip(ludeon_order, ludeon_order[1:]):
        if before in active_set and after in active_set:
            edges.append((before, after))
            load_rule_edges += 1
    for package_id, meta in metadata.items():
        if package_id not in active_set:
            continue
        for dependency in dependencies_for_version(meta, game_version):
            if dependency in active_set:
                edges.append((dependency, package_id))
                dependency_edges += 1
        for before_pkg in meta.load_after:
            if before_pkg in active_set:
                edges.append((before_pkg, package_id))
                load_rule_edges += 1
        for after_pkg in meta.load_before:
            if after_pkg in active_set:
                edges.append((package_id, after_pkg))
                load_rule_edges += 1

    sorted_package_ids, broken_edges = stable_topological_sort(base_order, edges)
    _, load_last = load_them_last_settings(result, active_set, game_version)
    sorted_package_ids = apply_load_last_order(sorted_package_ids, load_last)
    return SortResult(
        package_ids=sorted_package_ids,
        metadata_count=len(metadata),
        dependency_edges=dependency_edges,
        load_rule_edges=load_rule_edges,
        broken_edges=broken_edges,
    )


def sort_cache_key(result: ScanResult) -> str:
    active_item_ids = active_mod_item_ids(result)
    about_signatures: list[list[object]] = []
    for item_id in active_item_ids:
        mod_path = result.item_paths.get(item_id)
        about_path = mod_path / "About" / "About.xml" if mod_path else None
        try:
            stat = about_path.stat() if about_path else None
        except OSError:
            stat = None
        about_signatures.append(
            [
                item_id,
                result.installed_package_ids.get(item_id, ""),
                stat.st_mtime_ns if stat else 0,
                stat.st_size if stat else 0,
            ]
        )
    try:
        config_digest = hashlib.sha256(result.mods_config_path.read_bytes()).hexdigest()
    except OSError:
        config_digest = ""
    game_version = scan_game_version(result.local_mods_path, result.mods_config_path)
    payload = {
        "sort_schema": 2,
        "game_version": game_version,
        "load_them_last_settings": load_them_last_settings(
            result, {result.installed_package_ids.get(item, "") for item in active_item_ids},
            game_version,
        )[0],
        "excluded_dlcs": sorted(result.excluded_dlcs),
        "dlc_exclusions": sorted(result.dlc_exclusions),
        "required_order": result.required_order,
        "active_item_ids": active_item_ids,
        "always_enabled_ids": sorted(result.always_enabled_ids, key=mod_item_sort_key),
        "disabled_ids": sorted(result.disabled_ids, key=mod_item_sort_key),
        "mod_sources": dict(sorted(result.mod_sources.items())),
        "about_signatures": about_signatures,
        "config_digest": config_digest,
        # Without a ModsConfig.xml the expansions come from RimWorld's Data folder, which the digest can't see.
        "ludeon_active": existing_ludeon_active_mods(result.mods_config_path, result.local_mods_path),
    }
    encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def load_cached_sort_result(result: ScanResult, key: str | None = None) -> SortResult | None:
    try:
        payload = json.loads(SORT_CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if payload.get("key") != (key or sort_cache_key(result)):
        return None
    sort_data = payload.get("sort_result")
    if not isinstance(sort_data, dict):
        return None
    try:
        return SortResult(
            package_ids=[str(value) for value in sort_data["package_ids"]],
            metadata_count=int(sort_data["metadata_count"]),
            dependency_edges=int(sort_data["dependency_edges"]),
            load_rule_edges=int(sort_data["load_rule_edges"]),
            broken_edges=int(sort_data["broken_edges"]),
        )
    except (KeyError, TypeError, ValueError):
        return None


def save_cached_sort_result(result: ScanResult, sort_result: SortResult, key: str | None = None) -> None:
    payload = {
        "key": key or sort_cache_key(result),
        "sort_result": {
            "package_ids": sort_result.package_ids,
            "metadata_count": sort_result.metadata_count,
            "dependency_edges": sort_result.dependency_edges,
            "load_rule_edges": sort_result.load_rule_edges,
            "broken_edges": sort_result.broken_edges,
        },
    }
    SORT_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    SORT_CACHE_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def get_or_build_sort_result(result: ScanResult, progress=None) -> SortResult:
    key = sort_cache_key(result)
    cached = load_cached_sort_result(result, key)
    if cached is not None:
        if progress:
            progress("Reused cached load order; all collection, config, and local metadata signatures match.")
        return cached
    sort_result = build_vanilla_sorted_active_list(result)
    save_cached_sort_result(result, sort_result, key)
    return sort_result


def verify_merged_replacements(result: ScanResult) -> None:
    for old_id, new_id in result.replaced_items.items():
        if new_id in result.dlc_exclusions or (new_id in result.disabled_ids and new_id not in result.always_enabled_ids):
            continue
        path = result.item_paths.get(new_id)
        metadata = read_mod_metadata(path, new_id) if path else None
        if new_id not in result.ready_ids or metadata is None or metadata.package_id.lower() != result.replacement_packages[old_id]:
            raise RuntimeError(f"Replacement for {result.replacement_titles[old_id]} is missing or changed. Download and scan again before applying the mod list.")
    for old_id, provider_id in result.merged_items.items():
        provider = result.item_paths.get(provider_id)
        if (provider is None or provider_id not in result.ready_ids
                or (provider_id in result.disabled_ids and provider_id not in result.always_enabled_ids)
                or not verified_aspen_provider(provider, result.mods_config_path, result.local_mods_path)):
            raise RuntimeError("ReGrowth 2 changed or is no longer enabled after scanning. Scan again before replacing standalone Aspen.")


# Imported last: these modules import this one too.
from .models import ScanResult, SortResult
from .mod_state import mod_item_sort_key
from .scanning import (
    dependencies_for_version,
    read_installed_metadata,
    read_mod_metadata,
    scan_game_version,
    verified_aspen_provider,
)
from .mods_config import existing_active_mods, existing_ludeon_active_mods
