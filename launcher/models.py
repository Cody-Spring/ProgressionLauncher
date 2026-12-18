"""Plain data classes shared across modules (WorkshopItem, ScanResult, ModMetadata, SortResult)."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class WorkshopItem:
    collection: str
    item_id: str
    title: str = ""
    # Steam answered that this collection entry no longer exists (deleted or hidden).
    deleted: bool = False
    # Set for mods that come from a homebrew pack: that Steam collection's ID.
    homebrew: str = ""


@dataclass
class ScanResult:
    required: dict[str, WorkshopItem]
    required_order: list[str]
    installed_ids: set[str]
    installed_package_ids: dict[str, str]
    item_paths: dict[str, Path]
    local_steamcmd_ids: set[str]
    missing_ids: list[str]
    unregistered_ids: list[str]
    extra_ids: list[str]
    ready_ids: list[str]
    always_enabled_ids: set[str]
    disabled_ids: set[str]
    workshop_path: Path
    local_mods_path: Path
    mods_config_path: Path
    excluded_dlcs: set[str] = field(default_factory=set)
    dlc_exclusions: dict[str, tuple[str, ...]] = field(default_factory=dict)
    dlc_excluded_items: dict[str, WorkshopItem] = field(default_factory=dict)
    # Mods installed both from the Workshop and in the local Mods folder:
    # item ID -> (Workshop copy, local copy). mod_sources records the copy in use.
    dual_source_paths: dict[str, tuple[Path, Path]] = field(default_factory=dict)
    mod_sources: dict[str, str] = field(default_factory=dict)
    # Pack mods found only as a local copy under another folder name (matched by package ID).
    adopted_local_ids: set[str] = field(default_factory=set)
    # Package ID -> (copy in use, extra copies): one package in several local Mods folders.
    # RimWorld can't load two local mods with one package ID, so the extras need moving out.
    duplicate_local_copies: dict[str, tuple[Path, tuple[Path, ...]]] = field(default_factory=dict)
    # Soft list moves (already folded into always_enabled_ids / disabled_ids): shown
    # differently from pins and disables, and cleared by "Reset to Progression".
    moved_active_ids: set[str] = field(default_factory=set)
    moved_inactive_ids: set[str] = field(default_factory=set)
    # Homebrew packs (see compose_pack): mods a "Remove from Progression" pack took out
    # (item ID -> collection ID), each pack's title, and the pack's name for status text.
    homebrew_removed: dict[str, str] = field(default_factory=dict)
    homebrew_titles: dict[str, str] = field(default_factory=dict)
    pack_name: str = "Progression"
    # Subscribed Workshop mods whose folder Steam left empty while still listing them as installed.
    broken_subscription_ids: set[str] = field(default_factory=set)
    broken_titles: dict[str, str] = field(default_factory=dict)
    preview_metadata: dict[Path, ModMetadata | None] = field(default_factory=dict, repr=False)
    # Original composed pack, before DLC/cosmetic filtering, for local Save validation.
    scan_items: dict[str, WorkshopItem] = field(default_factory=dict, repr=False)
    game_version: str = ""
    folder_snapshot: frozenset | None = None
    workshop_folder_ids: set[str] | None = None
    remembered_mod_names: dict[str, str] = field(default_factory=dict)

    def metadata_for_display(self, item_id: str) -> ModMetadata | None:
        path = self.item_paths.get(item_id)
        if path is None:
            return None
        if path not in self.preview_metadata:
            self.preview_metadata[path] = cached_mod_metadata(path, item_id)
        return self.preview_metadata[path]

    def display_mod_name(self, item_id: str) -> str:
        item = self.required.get(item_id) or getattr(self, 'dlc_excluded_items', {}).get(item_id)
        title = item.title.strip() if item else ''
        if title and title != item_id and not title.startswith('local.'):
            return title
        metadata = self.metadata_for_display(item_id) if item_id in getattr(self, 'item_paths', {}) else None
        for name in (metadata.name if metadata else '', getattr(self, 'remembered_mod_names', {}).get(item_id, '')):
            if name and name != item_id and not name.startswith('local.'):
                return name
        package_id = self.installed_package_ids.get(item_id)
        if package_id:
            return package_id
        if item_id.isdigit():
            return f'Workshop mod {item_id}'
        unknown = sorted(i for i in self.always_enabled_ids if not i.isdigit()
                         and i not in self.installed_ids and not getattr(self, 'remembered_mod_names', {}).get(i))
        return f'Unknown local mod {unknown.index(item_id) + 1}' if len(unknown) > 1 and item_id in unknown else 'Unknown local mod'


# A row in the mod lists: (state, source, label, item ID or None for game content).
ModRow = tuple[str, str, str, "str | None"]


@dataclass(frozen=True)
class ModMetadata:
    item_id: str
    package_id: str
    name: str
    dependencies: tuple[str, ...]
    load_after: tuple[str, ...]
    load_before: tuple[str, ...]
    dependencies_by_version: tuple[tuple[str, tuple[str, ...]], ...] = ()
    signature: tuple[int, ...] = field(default=(), compare=False, repr=False)
    details: dict[str, object] | None = field(default=None, compare=False, repr=False)


@dataclass(frozen=True)
class SortResult:
    package_ids: list[str]
    metadata_count: int
    dependency_edges: int
    load_rule_edges: int
    broken_edges: int


# Imported last: these modules import this one too.
from .scanning import cached_mod_metadata
