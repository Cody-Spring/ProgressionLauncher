"""Named live profiles and recoverable snapshots scoped to a RimWorld Config folder."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .steam_paths import rimworld_is_running
from .system import _DATA_DIR

CONFIG_LOCK = threading.RLock()
CONFIG_ERRORS = (OSError, ValueError, RuntimeError, zipfile.BadZipFile, KeyError, TypeError, ET.ParseError, LookupError)
EXTRA_XML = {"CameraPlusDefaultRules.xml", "ModSettingsFrameworkMod_Settings.xml"}
CONFIG_FOLDERS = ("RimHUD", "ModFeatures")
FERNY_PRESET = "Ferny’s Configs"
CURRENT_PRESET = "Current Configs"
BACKUP_LIMIT = 5
BACKUP_NAME = re.compile(r"\d{4}-\d{2}-\d{2} \d{6}\.\d{6} - "
                         r"(Manual|Switch|Restore|Ferny update|Ferny defaults|Reconcile|Delete)\.zip")


def managed_setting(name):
    return bool(name in EXTRA_XML or re.fullmatch(
        r"Mod_[^/\\:]+\.xml|(?:RimHUD|ModFeatures)/[^/\\:]+\.xml|ModFeatures/[^/\\:]+\.json", name))


def read_settings(root):
    files = {}
    for folder in [root, *(root / sub for sub in CONFIG_FOLDERS)]:
        if folder.is_symlink() or getattr(folder, "is_junction", lambda: False)():
            raise ValueError(f"Linked settings folder cannot be safely switched. Check {folder}")
        if folder.exists():
            for path in folder.iterdir():
                name = path.relative_to(root).as_posix()
                if managed_setting(name) and path.is_file():
                    files[name] = path.read_bytes()
    return files


def _atomic(path, write):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
    try:
        write(tmp)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


@dataclass
class Snapshot:
    name: str = CURRENT_PRESET
    files: dict = field(default_factory=dict)
    played: dict = field(default_factory=dict)
    pending: dict = field(default_factory=dict)
    played_id: list = field(default_factory=list)
    pending_id: list = field(default_factory=list)
    marker: str = ""
    stamp: int = 0
    builtin: bool = False
    legacy: bool = field(default=False, compare=False)

    def observe_startup(self, folder):
        """An AMC settings write after staging is evidence of a game startup.
        Check before switching away, even if the launcher hasn't rescanned.
        """
        if not self.pending_id or not managed_setting(self.marker):
            return False
        path = folder / self.marker
        if not path.is_file() or path.stat().st_mtime_ns == self.stamp:
            return False
        from .ferny_configs import _version
        name, version = self.pending_id
        try:
            if _version(path.read_bytes(), name) != version:
                return False
        except (ET.ParseError, ValueError, LookupError):
            return False  # A damaged marker must not prevent restoring a backup.
        self.played_id, self.played = self.pending_id, self.pending
        self.pending_id, self.pending = [], {}
        return True

    def personalize(self, name):
        self.name = name
        if self.builtin:
            # Personal preset updates track only the files AMC imports.
            for extra in EXTRA_XML:
                self.pending.pop(extra, None)
                self.played.pop(extra, None)
            self.builtin = False

    def save(self, path, include_live=True):
        def write(tmp):
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as archive:
                meta = {key: getattr(self, key) for key in ("name", "played_id", "pending_id", "marker", "stamp")}
                meta["builtin"] = self.builtin
                meta["format"] = 2
                archive.writestr("profile.json", json.dumps(meta))
                for group in ("files", "played", "pending"):
                    if group == "files" and not include_live:
                        continue
                    for name, data in getattr(self, group).items():
                        archive.writestr(group + "/" + name, data)
        _atomic(path, write)

    @classmethod
    def metadata(cls, path):
        with zipfile.ZipFile(path) as archive:
            return json.loads(archive.read("profile.json"))

    @classmethod
    def label(cls, path):
        return cls.metadata(path)["name"]

    @classmethod
    def load(cls, path):
        with zipfile.ZipFile(path) as archive:
            meta = json.loads(archive.read("profile.json"))
            snapshot = cls(**{k: meta[k] for k in ("name", "played_id", "pending_id", "marker", "stamp")})
            snapshot.builtin = meta.get("builtin", False)
            snapshot.legacy = "format" not in meta
            seen = {key: set() for key in ("files", "played", "pending")}
            for entry in archive.namelist():
                if entry == "profile.json":
                    continue
                group, _, name = entry.partition("/")
                if (group not in ("files", "played", "pending") or not managed_setting(name)
                        or os.path.normcase(name) in seen[group]):
                    raise ValueError(f"Unexpected file in preset {path.name}")
                seen[group].add(os.path.normcase(name))
                getattr(snapshot, group)[name] = archive.read(entry)
            return snapshot


def _key(name):
    return hashlib.sha256(name.encode()).hexdigest()[:24]


class ConfigStore:
    def __init__(self, folder):
        self.folder = Path(folder).resolve()
        self.home = _DATA_DIR / "config-presets" / _key(os.path.normcase(str(self.folder)))
        self.state = self.home / "current.zip"

    def current(self):
        with CONFIG_LOCK:
            if not self.state.exists():
                return Snapshot()
            state = Snapshot.load(self.state)
            if state.legacy:
                old = self._preset("Default")
                # Preserve any personal preset already using the new name.
                if not self._preset(CURRENT_PRESET).exists() and state.name.casefold() != CURRENT_PRESET.casefold():
                    if state.name == "Default":
                        self._rename(state, "Default", CURRENT_PRESET)
                        return state
                    if old.exists() and Snapshot.label(old) == "Default":
                        self._rename(state, "Default", CURRENT_PRESET)
                state.save(self.state, include_live=False)
            return state

    def capture(self):
        snapshot = self.current()
        snapshot.observe_startup(self.folder)
        snapshot.files = read_settings(self.folder)
        return snapshot

    def presets(self):
        names = {self.current().name, *(Snapshot.label(p) for p in (self.home / "presets").glob("*.zip"))}
        return [FERNY_PRESET, *sorted(names - {FERNY_PRESET}, key=str.casefold)]

    def backups(self):
        with CONFIG_LOCK:
            paths = sorted((p for p in (self.home / "backups").glob("*.zip")
                            if BACKUP_NAME.fullmatch(p.name) and p.is_file()), reverse=True)
            for expired in paths[BACKUP_LIMIT:]:
                expired.unlink(missing_ok=True)
            return paths[:BACKUP_LIMIT]

    def preset_rows(self, active):
        """Read just the manifest for each inactive preset, never its mod files."""
        for name in self.presets():
            if name == active.name:
                identity, saved = active.pending_id or active.played_id, "Live settings"
            elif name == FERNY_PRESET:
                identity, saved = [], "Installed release"
            else:
                path = self._preset(name)
                meta = Snapshot.metadata(path)
                identity = meta["pending_id"] or meta["played_id"]
                saved = datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d  %H:%M")
            yield name, "Active" if name == active.name else "", (
                "Built-in" if name == FERNY_PRESET else "Personal"), (
                "v" + identity[1] if identity else "—"), saved

    def _preset(self, name):
        return self.home / "presets" / (_key(name.casefold()) + ".zip")

    def _backup(self, snapshot, reason):
        stamp = datetime.now().strftime("%Y-%m-%d %H%M%S.%f")
        path = self.home / "backups" / f"{stamp} - {reason}.zip"
        snapshot.save(path)
        self.backups()
        return path

    def named_snapshot(self, name):
        if self.current().name == name:
            return self.capture()
        if name == FERNY_PRESET:
            raise ValueError("Switch to Ferny’s preset first.")
        return Snapshot.load(self._preset(name))

    def backup(self, name=None):
        with CONFIG_LOCK:
            return self._backup(self.named_snapshot(name) if name else self.capture(), "Manual")

    def rename(self, name, new_name):
        with CONFIG_LOCK:
            if name == FERNY_PRESET:
                raise ValueError("The built-in preset cannot be renamed.")
            state = self.current()
            new_name = self.validate_new_name(new_name, state.name, replacing=name)
            self._rename(state, name, new_name)

    def _rename(self, state, name, new_name):
        active = state.name == name
        old, new = self._preset(name), self._preset(new_name)
        if active:
            # The active preset lives in Config/ and current.zip. Its old
            # archive is only a cache until the next switch.
            state.name = new_name
            state.save(self.state, include_live=False)
        else:
            snapshot = Snapshot.load(old)
            snapshot.name = new_name
            snapshot.save(new)
        if old != new or active:
            try:
                old.unlink(missing_ok=True)
            except OSError:
                if active:
                    state.name = name
                    state.save(self.state, include_live=False)
                else:
                    new.unlink()
                raise

    def duplicate(self, name, new_name):
        with CONFIG_LOCK:
            new_name = self.validate_new_name(new_name, self.current().name)
            snapshot = self.named_snapshot(name)
            snapshot.personalize(new_name)
            snapshot.save(self._preset(new_name))

    def delete_preset(self, name):
        with CONFIG_LOCK:
            if name in (FERNY_PRESET, self.current().name):
                raise ValueError("Only inactive personal presets can be deleted.")
            path = self._preset(name)
            self._backup(Snapshot.load(path), "Delete")
            path.unlink()

    def validate_new_name(self, name, active, replacing=None):
        name = name.strip()
        if not name or len(name) > 50 or not name.isprintable():
            raise ValueError("Choose a preset name between 1 and 50 characters.")
        if name.replace("'", "’").casefold() == FERNY_PRESET.casefold():
            raise ValueError("That name is reserved for Ferny’s built-in preset.")
        if replacing and replacing.casefold() == name.casefold():
            return name
        if self._preset(name).exists() or active.casefold() == name.casefold():
            raise ValueError("A preset already has that name.")
        return name

    def save_as(self, name):
        with CONFIG_LOCK:
            original = self.capture()
            name = self.validate_new_name(name, original.name)
            if not original.builtin:
                original.save(self._preset(original.name))
            original.personalize(name)
            original.save(self._preset(name))
            original.save(self.state, include_live=False)

    def switch(self, name, result=None):
        with CONFIG_LOCK:
            if name == FERNY_PRESET:
                from .ferny_configs import inspect_stock
                plan = inspect_stock(self, result)
                if plan.required:
                    plan.apply()
                return
            before = self.capture()
            if name == before.name:
                return
            target = Snapshot.load(self._preset(name))
            self.install(before, target, "Switch")

    def restore(self, path):
        with CONFIG_LOCK:
            before = self.capture()
            if before.builtin:
                raise ValueError("Switch to a personal preset or use Save as new before restoring a backup.")
            target = Snapshot.load(path)
            target.personalize(before.name)
            self.install(before, target, "Restore")

    def install(self, before, target, reason):
        """Save a durable recovery point first, commit metadata last."""
        with CONFIG_LOCK:
            # A first launch may precede creation of Config/ and ModsConfig.xml.
            # Atomic writes create the directory after the review is accepted.
            if self.folder.exists() and not self.folder.is_dir():
                raise ValueError("Check the ModsConfig.xml folder in File Locations.")
            if rimworld_is_running():
                raise RuntimeError("Close RimWorld before changing mod settings.")
            if self.capture() != before:
                raise RuntimeError("Settings changed during review. Reopen Configs to compare the latest values.")
            backup = self._backup(before, reason)
            if not before.builtin and before.name != target.name:
                _atomic(self._preset(before.name), lambda tmp: shutil.copyfile(backup, tmp))
            changed = []
            def put(name, files):
                path = self.folder / name
                if name in files:
                    _atomic(path, lambda tmp: tmp.write_bytes(files[name]))
                else:
                    path.unlink(missing_ok=True)
            try:
                names = before.files.keys() | target.files.keys()
                for name in sorted(names, key=lambda n: (n == target.marker, n)):
                    if before.files.get(name) != target.files.get(name):
                        put(name, target.files)
                        changed.append(name)
                if target.pending_id and target.marker in target.files:
                    target.stamp = (self.folder / target.marker).stat().st_mtime_ns
                target.save(self.state, include_live=False)
            except Exception:
                try:
                    for name in reversed(changed):
                        put(name, before.files)
                    if before.pending_id and before.marker in changed and before.marker in before.files:
                        before.stamp = (self.folder / before.marker).stat().st_mtime_ns
                        before.save(self.state, include_live=False)
                except Exception as exc:
                    raise RuntimeError(f"Recovery incomplete. Restore the backup at {backup}") from exc
                raise
