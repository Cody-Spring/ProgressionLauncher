"""Auto Mod Config (Continued) integration for Ferny's preset."""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, replace
from pathlib import Path

from .config_merge import FileReview, parse_xml
from .config_presets import CONFIG_LOCK, CONFIG_FOLDERS, EXTRA_XML, FERNY_PRESET, ConfigStore, Snapshot, read_settings

FERNY_PACKAGE = "ferny.modconfigs"
AMC_PACKAGE = "garethp.modlistconfigurator"
MOD_FILE = re.compile(r"Mod_(.*)_(.*)\.xml")


def active_configs(result, sort):
    """Use the actual copies selected by the scanner, including local copies."""
    if not sort or not result:
        return None
    needed = {FERNY_PACKAGE, AMC_PACKAGE}
    if not needed.issubset(p.lower() for p in sort.package_ids):
        return None
    paths = {p.lower(): result.item_paths[item] for item, p in result.installed_package_ids.items()
             if p.lower() in needed and item in result.item_paths}
    if not needed.issubset(paths):
        raise ValueError("Refresh the mod lists to locate Ferny’s Mod Configs and Auto Mod Config.")
    return paths[FERNY_PACKAGE], f"Mod_{paths[AMC_PACKAGE].name}_ModlistConfigurator.xml"


def _published(folder, *, stock=False):
    node = parse_xml((folder / "Defs" / "Preset.xml").read_bytes()).find(".//ModlistConfigurator.ModlistPresetDef")
    if node is None or not all((node.findtext(k) or "").strip() for k in ("defName", "presetLabel", "version")):
        raise ValueError("Ferny’s preset definition is incomplete. Refresh the installed mod.")
    root = folder / "Settings"
    for sub in root.iterdir():
        if sub.is_dir() and sub.name not in CONFIG_FOLDERS and any(sub.glob("*.xml")):
            raise ValueError(f"Unsupported config folder in Ferny’s preset — {sub.name}")
    contents = read_settings(root)
    files = {k: v for k, v in contents.items() if "/" in k or MOD_FILE.fullmatch(k)}
    if not files or any(k.endswith("_ModlistConfigurator.xml") for k in files):
        raise ValueError("Ferny’s settings are incomplete or incompatible. Check the installed mod.")
    if stock:
        # The pack also ships standalone files outside AMC's filename pattern.
        files.update({k: contents[k] for k in EXTRA_XML if k in contents})
        for name, data in files.items():
            try:
                if name.endswith(".json"):
                    json.loads(data)
                else:
                    parse_xml(data)
            except (ET.ParseError, ValueError, LookupError) as exc:
                raise ValueError(f"Cannot read Ferny’s {name}. Check the installed mod.") from exc
    return [node.findtext("defName"), node.findtext("version")], files


def _registry(data):
    """Read and preserve other presets in the Scribe dictionary."""
    if data is None:
        root = ET.Element("SettingsBlock")
        settings = ET.SubElement(root, "ModSettings", Class="ModlistConfigurator.Settings")
        stored = ET.SubElement(settings, "StoredPresets")
        ET.SubElement(stored, "keys")
        ET.SubElement(stored, "values")
    else:
        root = parse_xml(data)
        settings = root.find("ModSettings")
        if settings is None or settings.get("Class") != "ModlistConfigurator.Settings":
            raise ValueError("Unrecognized Auto Mod Config settings. No settings were changed.")
        stored = settings.find("StoredPresets")
    keys, values = (stored.find("keys"), stored.find("values")) if stored is not None else (None, None)
    if keys is None or values is None or len(keys) != len(values) or len({k.text for k in keys}) != len(keys):
        raise ValueError("Auto Mod Config’s preset history is damaged. Restore a backup to continue.")
    return root, keys, values


def _version(data, name):
    _, keys, values = _registry(data)
    return next((v.findtext("Version") for k, v in zip(keys, values) if k.text == name), None)


def _record(data, identity, files):
    """AMC skips startup import only for a matching defName AND version.
    Supply the actual published XML too, for future imports outside Play Now.
    """
    root, keys, values = _registry(data)
    name, version = identity
    entry = next((v for k, v in zip(keys, values) if k.text == name), None)
    if entry is None:
        ET.SubElement(keys, "li").text = name
        entry = ET.SubElement(values, "li")
    entry.clear()
    ET.SubElement(entry, "Name").text = name
    ET.SubElement(entry, "Version").text = version
    configs = ET.SubElement(entry, "Configs")
    for filename, raw in sorted(files.items()):
        match = MOD_FILE.fullmatch(filename)
        if match:
            item = ET.SubElement(configs, "li")
            ET.SubElement(item, "ModId").text = match[1]
            ET.SubElement(item, "Settings").text = ET.tostring(parse_xml(raw), encoding="unicode")
    ET.indent(root, space="\t")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def installed_configs(result):
    """Missing or still-downloading Workshop folders are normal on first run."""
    paths = {} if result is None else {
        package.lower(): result.item_paths[item] for item, package in result.installed_package_ids.items()
        if item in result.item_paths and package.lower() in (FERNY_PACKAGE, AMC_PACKAGE)}
    folder = paths.get(FERNY_PACKAGE)
    if not folder or not (folder / "Defs" / "Preset.xml").is_file() or not (folder / "Settings").is_dir():
        return None
    if not any((folder / "Settings").iterdir()):
        return None
    marker = f"Mod_{paths[AMC_PACKAGE].name}_ModlistConfigurator.xml" if AMC_PACKAGE in paths else ""
    return folder, marker


def stock_locations(result):
    """Explicit preset selection works independently of the active mod list."""
    source = installed_configs(result)
    if not source:
        raise ValueError("Install Ferny’s Mod Configs and refresh the mod lists, or choose a personal preset.")
    return source


@dataclass
class StockUpdate:
    store: ConfigStore
    folder: Path
    marker: str
    before: Snapshot
    identity: list
    published: dict
    required: bool

    def apply(self):
        with CONFIG_LOCK:
            if _published(self.folder, stock=True) != (self.identity, self.published):
                raise RuntimeError("Ferny’s settings changed. Refresh the mod lists and try again.")
            files = self.before.files.copy()
            if self.before.builtin:
                # Retire previously shipped defaults only if still unmodified.
                previous = self.before.pending or self.before.played
                for name in previous.keys() - self.published.keys():
                    if files.get(name) == previous[name]:
                        del files[name]
            files.update(self.published)
            if self.marker:
                files[self.marker] = _record(files.get(self.marker), self.identity, self.published)
            target = Snapshot(name=FERNY_PRESET, builtin=True, files=files, marker=self.marker,
                              pending_id=self.identity, pending=self.published)
            if self.before.builtin:
                target.played, target.played_id = self.before.played, self.before.played_id
            self.store.install(self.before, target, "Ferny defaults" if self.before.builtin else "Switch")


def inspect_stock(store, result, *, preset=None):
    """No writes on scan. Always compare the installed release with the live bytes."""
    with CONFIG_LOCK:
        folder, marker = stock_locations(result)
        identity, files = _published(folder, stock=True)
        before = store.named_snapshot(preset) if preset else store.capture()
        changed = (not before.builtin or (before.pending_id or before.played_id) != identity
                   or (before.pending or before.played) != files
                   or any(before.files.get(k) != v for k, v in files.items())
                   or bool(marker and _version(before.files.get(marker), identity[0]) != identity[1]))
        return StockUpdate(store, folder, marker, before, identity, files, changed)


@dataclass
class ConfigComparison:
    stock: StockUpdate
    reviews: list[FileReview]
    inactive: bool = False

    @property
    def before(self):
        return self.stock.before

    @property
    def count(self):
        return sum(len(review.changes) for review in self.reviews)

    @property
    def selected(self):
        return sum(c.use_new for review in self.reviews for c in review.changes)

    def apply(self, new_name=None):
        """Change only selected values, without acknowledging a pending AMC update."""
        stock = self.stock
        with CONFIG_LOCK:
            if not self.selected:
                return
            if _published(stock.folder, stock=True) != (stock.identity, stock.published):
                raise RuntimeError("Ferny’s settings changed. Compare again before applying.")
            target = replace(self.before, files=self.before.files.copy())
            if self.before.builtin and self.selected < self.count:
                name = stock.store.validate_new_name(new_name or "", self.before.name)
                target.pending = target.pending.copy()
                target.played = target.played.copy()
                target.personalize(name)
            for review in self.reviews:
                if any(c.use_new for c in review.changes):
                    target.files[review.name] = review.output()
            if self.inactive:
                store = stock.store
                if store.current().name == target.name or store.named_snapshot(target.name) != self.before:
                    raise RuntimeError("This preset changed. Compare it again before applying.")
                store._backup(self.before, "Reconcile")
                target.save(store._preset(target.name))
            else:
                stock.store.install(self.before, target, "Reconcile")


def compare_configs(store, result, preset=None):
    with CONFIG_LOCK:
        stock = inspect_stock(store, result, preset=preset)
        inactive = bool(preset and preset != store.current().name)
    reviews = []
    for name, published in stock.published.items():
        live = stock.before.files.get(name)
        if live is None or live == published:
            continue
        try:
            review = FileReview(name, live, live, published, True, shared_only=True)
        except (ValueError, ET.ParseError, LookupError) as exc:
            raise ValueError(f"Cannot compare {name}. Check the file or restore a backup. {exc}") from exc
        if review.changes:
            for change in review.changes:
                change.use_new = False
            reviews.append(review)
    return ConfigComparison(stock, reviews, inactive)


@dataclass
class FernyReview:
    store: ConfigStore
    folder: Path
    marker: str
    before: Snapshot
    identity: list
    published: dict
    reviews: list
    required: bool
    previous: str | None

    @property
    def conflicts(self):
        return sum(c.risk == "Conflict" for r in self.reviews for c in r.changes)

    @property
    def unknown(self):
        return sum(c.risk == "Unknown" for r in self.reviews for c in r.changes)

    def apply(self):
        with CONFIG_LOCK:
            if _published(self.folder) != (self.identity, self.published):
                raise RuntimeError("Ferny’s settings changed during review. Reopen Configs to review the new version.")
            files = self.before.files.copy()
            for review in self.reviews:
                data = review.output()
                if data is not None:
                    files[review.name] = data
            files[self.marker] = _record(files.get(self.marker), self.identity, self.published)
            target = replace(self.before, files=files, pending=self.published, pending_id=self.identity, marker=self.marker)
            self.store.install(self.before, target, "Ferny update")


def inspect_ferny(store, folder, marker):
    """A review isn't a play. AMC writes its dictionary on every startup,
    even when the version matches. Wait for that write before promotion.
    """
    try:
        with CONFIG_LOCK:
            identity, files = _published(folder)
            state = store.current()
            path = store.folder / marker
            data = path.read_bytes() if path.exists() else None
            version = _version(data, identity[0])
            if state.observe_startup(store.folder):
                state.save(store.state, include_live=False)
            if not state.pending_id and not state.played_id and version == identity[1]:
                # First launcher run after the game imported this installed release.
                # AMC's Configs may contain user edits. Use the source instead.
                state.played_id, state.played = identity, files
                state.save(store.state, include_live=False)
            current = (state.pending_id or state.played_id, state.pending or state.played)
            changed = current != (identity, files)
            required = version != identity[1] or changed
            reviews = []
            if required:
                state.files = read_settings(store.folder)
                for name, new in (files.items() if changed else ()):
                    old = state.played.get(name)
                    if old == new:
                        continue
                    try:
                        review = FileReview(name, old, state.files.get(name), new, bool(state.played_id))
                    except (ValueError, ET.ParseError, LookupError) as exc:
                        raise ValueError(f"Cannot compare {name}. Check the file or restore a backup. {exc}") from exc
                    if review.changes:
                        reviews.append(review)
                reviews.sort(key=lambda r: (not any(c.risk for c in r.changes), r.name.casefold()))
            previous = state.played_id[1] if state.played_id else version
            return FernyReview(store, folder, marker, state, identity, files, reviews, required, previous)
    except (ET.ParseError, LookupError) as exc:
        raise ValueError(f"Cannot read the Auto Mod Config preset. {exc}") from exc
