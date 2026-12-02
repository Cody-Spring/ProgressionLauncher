from __future__ import annotations

import base64
import datetime as _dt
import concurrent.futures
import difflib
import hashlib
import heapq
import io
import json
import os
import platform
import queue
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from tkinter import BooleanVar, filedialog, messagebox, ttk
import tkinter as tk
import tkinter.font as tkfont

try:
    from PIL import Image, PngImagePlugin
except ImportError:
    Image = None


APP_ID = "294100"
APP_NAME = "Progression Launcher"
APP_VERSION = "1.0.1"
# Check Progression's collections in the background when the launcher opens.
AUTO_PACK_CHECK = True
# Rescan the lists when a mod folder appears in or disappears from the Workshop or Mods folder.
AUTO_FOLDER_WATCH = True
FOLDER_WATCH_INTERVAL_MS = 3000

COLLECTIONS = {
    "Core": "3521297585",
    "Content": "3521319712",
    "Cosmetics": "3637541646",
}

# Author-confirmed merger: https://steamcommunity.com/sharedfiles/filedetails/?id=2260097569
# Keep replacements explicit; a missing Workshop item alone never authorizes skipping it.
MERGED_WORKSHOP_ITEMS = {
    "2545774148": ("ReGrowth 2: Aspen", "2260097569", "regrowth.botr.core"),
}

# Retired uploads whose corresponding editions are already curated into the pack,
# plus the author's Mighty-Liver re-upload. No title-based guesses or version gate.
WORKSHOP_REPLACEMENTS = {
    "3226502149": ("[KV] Call Trade Ships [1.6 Patched]", "3513064727", "PATCHED 1.7 Call Trade Ships", "wecardo.calltradeships"),
    "3798550797": ("StarFix - Continued", "3778487830", "StarFix", "guppyfacesarecute.starfix"),
    "3798550391": ("Better Vomit - Continued", "3309016770", "Better Vomit", "guppyfacesarecute.bettervomit"),
    "3798549519": ("Skunks - Continued", "3775906812", "Skunks", "guppyfacesarecute.skunks"),
    "3626568306": ("[Temp] AFU Men's hairstyles", "2072106893", "AFU Men's hairstyles", "jintuzilamian.hairstyle.afumenshairstyles"),
    "3626568203": ("[Temp] AFU Women's hairstyles", "2020779666", "AFU Women's hairstyles", "jintuzilamian.hairstyle.afuwomenshairstyles"),
    "3628433732": ("Mighty-Liver Tweak for Det's Xenotypes - Stoneborn", "3667792009", "Mighty-Liver Tweak for Det's Xenotypes - Stoneborn", "xubisca.mightylivertweak"),
}

DLC_PACKAGES = {
    "ludeon.rimworld.royalty": "Royalty",
    "ludeon.rimworld.ideology": "Ideology",
    "ludeon.rimworld.biotech": "Biotech",
    "ludeon.rimworld.anomaly": "Anomaly",
    "ludeon.rimworld.odyssey": "Odyssey",
}
# Missing requirements reported by the pack's users. Match IDs, never title keywords.
DLC_REQUIREMENT_CORRECTIONS = {
    "xubisca.mightylivertweak": ("3667792009", "ludeon.rimworld.biotech"),
    "cf.odysseyupscaled2x": ("3535506453", "ludeon.rimworld.odyssey"),
    "local.wtlodysseyquestfilter": ("3807578618", "ludeon.rimworld.odyssey"),
    "as1aw.morehunterdrones": ("3532453334", "ludeon.rimworld.odyssey"),
    "abrolo.grimstone.beasts": ("3535302121", "ludeon.rimworld.odyssey"),
    "cf.anomalyupscaled2x": ("3538584455", "ludeon.rimworld.anomaly"),
    "anomalypatch.1trickpwnyta": ("3242000764", "ludeon.rimworld.anomaly"),
    "dlg.mutation.behind": ("3637525997", "ludeon.rimworld.anomaly"),
    "ferny.impassablecontainmentstructures": ("3222738861", "ludeon.rimworld.anomaly"),
    "dynamic.organdecayvariety": ("3238650014", "ludeon.rimworld.anomaly"),
    "morton.retexturedarkpsychicritualstf": ("3720400596", "ludeon.rimworld.anomaly"),
}

WORKSHOP_URL = "https://steamcommunity.com/sharedfiles/filedetails/?id={id}"
COLLECTION_DETAILS_URL = "https://api.steampowered.com/ISteamRemoteStorage/GetCollectionDetails/v1/"
PUBLISHED_FILE_DETAILS_URL = "https://api.steampowered.com/ISteamRemoteStorage/GetPublishedFileDetails/v1/"
STEAM_RUN_RIMWORLD = "steam://rungameid/294100"
STEAMCMD_DOWNLOAD_URLS = {
    "win32": "https://steamcdn-a.akamaihd.net/client/installer/steamcmd.zip",
    "darwin": "https://steamcdn-a.akamaihd.net/client/installer/steamcmd_osx.tar.gz",
    "linux": "https://steamcdn-a.akamaihd.net/client/installer/steamcmd_linux.tar.gz",
}
INSTANCE_MUTEX_NAME = r"Local\ProgressionLauncher.SingleInstance"
_INSTANCE_MUTEX_HANDLE = None


def app_data_dir() -> Path:
    if sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / "ProgressionLauncher"
    elif sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA")
        root = Path(base) if base else Path.home() / "AppData" / "Local"
        path = root / "ProgressionLauncher"
    else:
        base = os.environ.get("XDG_DATA_HOME")
        root = Path(base) if base else Path.home() / ".local" / "share"
        path = root / "ProgressionLauncher"
    path.mkdir(parents=True, exist_ok=True)
    return path


UPDATE_REPO = "Sebo2203/ProgressionLauncher"
RELEASES_URL = f"https://github.com/{UPDATE_REPO}/releases"
UPDATE_API_URL = f"https://api.github.com/repos/{UPDATE_REPO}/releases?per_page=50"
MAX_LAUNCHER_UPDATE_BYTES = 150 * 1024 * 1024
UPDATE_READY_ENV = "PROGRESSION_UPDATE_READY"


@dataclass(frozen=True)
class LauncherUpdate:
    version: str
    tag: str
    asset: str
    checksum_available: bool

    @property
    def release_url(self) -> str:
        return f"{RELEASES_URL}/tag/{self.tag}"

    @property
    def download_url(self) -> str:
        return f"{RELEASES_URL}/download/{self.tag}/{self.asset}"


def launcher_version_key(version: str) -> tuple[tuple[int, ...], bool]:
    base, separator, _ = version.partition("-")
    parts = tuple(map(int, base.split(".")))
    return parts + (0,) * (3 - len(parts)), not separator


def select_update(releases, current_version: str, system: str, machine: str) -> LauncherUpdate | None:
    machine = machine.lower()
    if system == "win32" and machine in {"amd64", "x86_64"}:
        # From v0.5.1 the Windows build is plain ProgressionLauncher.exe; older releases carry the version.
        suffix, asset_pattern = "", ("ProgressionLauncher.exe", "ProgressionLauncher-v{}.exe")
    elif system == "darwin" and machine in {"arm64", "x86_64"}:
        suffix, asset_pattern = "-macos-test", "ProgressionLauncher-macOS-v{}-" + machine + "-test.zip"
    elif system == "linux" and machine in {"amd64", "x86_64"}:
        suffix, asset_pattern = "-linux-test", "ProgressionLauncher-Linux-v{}-x86_64-test.tar.gz"
    else:
        return None

    newest = launcher_version_key(current_version)
    update = None
    for release in releases:
        tag = release.get("tag_name", "")
        match = re.fullmatch(r"v(\d+\.\d+(?:\.\d+)?)" + re.escape(suffix), tag)
        if not match or release.get("draft") or bool(release.get("prerelease")) != bool(suffix):
            continue
        version = match[1]
        key = launcher_version_key(version)
        if key <= newest:
            continue
        assets = {asset["name"] for asset in release.get("assets", []) if asset.get("state") == "uploaded"}
        patterns = asset_pattern if isinstance(asset_pattern, tuple) else (asset_pattern,)
        asset = next((name for name in (pattern.format(version) for pattern in patterns) if name in assets), "")
        if asset:
            newest = key
            update = LauncherUpdate(version, tag, asset, asset + ".sha256" in assets)
    return update


def check_for_update(current_version: str, system: str, machine: str) -> LauncherUpdate | None:
    request = urllib.request.Request(UPDATE_API_URL, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": f"ProgressionLauncher/{current_version}",
    })
    with urllib.request.urlopen(request, timeout=8) as response:
        releases = json.loads(response.read(2 * 1024 * 1024 + 1))
    return select_update(releases, current_version, system, machine)


def open_release_asset(url: str):
    response = urllib.request.urlopen(url, timeout=20)
    destination = urllib.parse.urlsplit(response.geturl())
    if destination.scheme != "https" or destination.hostname not in {
        "github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com",
    }:
        response.close()
        raise RuntimeError("GitHub redirected the update to an unexpected download host.")
    return response


def stage_windows_update(update: LauncherUpdate, executable: Path, progress, download_progress=None) -> tuple[Path, str]:
    if not update.checksum_available:
        raise RuntimeError("This release has no published checksum.")
    with open_release_asset(update.download_url + ".sha256") as response:
        checksum = response.read(1025).decode("ascii").strip()
    match = re.fullmatch(r"([0-9a-fA-F]{64})\s+\*?" + re.escape(update.asset), checksum)
    if not match:
        raise RuntimeError("The published checksum does not match the update filename.")
    expected = match[1].lower()
    stage = Path(tempfile.mkdtemp(prefix=".progression-update-", dir=executable.parent))
    target = stage / "verified-update.exe"
    try:
        digest = hashlib.sha256()
        downloaded = 0
        progress(f"Downloading Progression Launcher v{update.version}…")
        with open_release_asset(update.download_url) as response, target.open("xb") as stream:
            size = getattr(response, "headers", {}).get("Content-Length", "")
            total = int(size) if size and size.isdecimal() else None
            if total is not None and total > MAX_LAUNCHER_UPDATE_BYTES:
                raise RuntimeError("The launcher update is larger than expected.")
            next_report = 0.0
            while chunk := response.read(256 * 1024):
                downloaded += len(chunk)
                if downloaded > MAX_LAUNCHER_UPDATE_BYTES:
                    raise RuntimeError("The launcher update is larger than expected.")
                digest.update(chunk)
                stream.write(chunk)
                if download_progress and time.monotonic() >= next_report:
                    download_progress(downloaded, total)
                    next_report = time.monotonic() + 0.2
        if download_progress:
            download_progress(downloaded, total)
        if digest.hexdigest() != expected:
            raise RuntimeError("The launcher update failed checksum verification.")
        with target.open("rb") as stream:
            if stream.read(2) != b"MZ":
                raise RuntimeError("The update is not a Windows executable.")
        return target, expected
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise


# File.Replace makes the old executable the backup in the same operation.
# Retry sharing violations while the PyInstaller parent releases the old exe.
WINDOWS_HANDOFF = r"""
$ErrorActionPreference = 'Stop'
$target = $env:PROGRESSION_UPDATE_TARGET
$staged = $env:PROGRESSION_UPDATE_STAGED
$stage = [IO.Path]::GetDirectoryName($staged)
$parent = [IO.Path]::GetDirectoryName($target)
$ready = Join-Path $stage 'launcher-ready'
$backupDir = Join-Path $parent '.progression-launcher-backups'
$backup = Join-Path $backupDir ('ProgressionLauncher-' + [Guid]::NewGuid().ToString('N') + '.exe')
$oldExited = $false
$replaced = $false
$newLauncher = $null
try {
    $old = Get-Process -Id ([int]$env:PROGRESSION_UPDATE_PID) -ErrorAction SilentlyContinue
    if ($old -and -not $old.WaitForExit(30000)) { throw 'The previous launcher is still running.' }
    $oldExited = $true
    $hash = [Security.Cryptography.SHA256]::Create()
    $stream = [IO.File]::OpenRead($staged)
    try { $actual = [BitConverter]::ToString($hash.ComputeHash($stream)).Replace('-', '') }
    finally { $stream.Dispose(); $hash.Dispose() }
    if ($actual -ne $env:PROGRESSION_UPDATE_HASH) {
        throw 'The staged launcher failed checksum verification.'
    }
    [IO.Directory]::CreateDirectory($backupDir) | Out-Null
    for ($attempt = 0; ; $attempt++) {
        try {
            [IO.File]::Replace($staged, $target, $backup)
            $replaced = $true
            break
        } catch [IO.IOException] {
            if ($attempt -ge 39) { throw }
            Start-Sleep -Milliseconds 250
        }
    }
    $env:PYINSTALLER_RESET_ENVIRONMENT = '1'
    $env:PROGRESSION_UPDATE_READY = $ready
    try {
        $newLauncher = Start-Process -FilePath $target -WorkingDirectory $parent -PassThru
    } finally {
        Remove-Item Env:PROGRESSION_UPDATE_READY -ErrorAction SilentlyContinue
    }
    $timer = [Diagnostics.Stopwatch]::StartNew()
    while (-not [IO.File]::Exists($ready)) {
        if ($newLauncher.WaitForExit(250)) {
            if ([IO.File]::Exists($ready)) { break }
            throw 'The updated launcher closed before its main window opened.'
        }
        if ($timer.Elapsed.TotalSeconds -ge 60) {
            throw "The updated launcher is still running, but startup was not confirmed. Previous version: $backup"
        }
    }
} catch {
    $reason = $_.Exception.Message
    try {
        if (-not $newLauncher -or $newLauncher.HasExited) {
            if ($replaced) {
                [IO.File]::Replace($backup, $target, $staged)
                $reason += [Environment]::NewLine + 'The previous version was restored.'
            }
        }
        if ($oldExited -and (-not $newLauncher -or $newLauncher.HasExited)) {
            $env:PYINSTALLER_RESET_ENVIRONMENT = '1'
            Start-Process -FilePath $target -WorkingDirectory $parent
        }
    } catch {
        $reason += [Environment]::NewLine + $_.Exception.Message
    }
    Add-Type -AssemblyName System.Windows.Forms
    [Windows.Forms.MessageBox]::Show($reason, 'Progression Launcher update failed') | Out-Null
} finally {
    if ([IO.File]::Exists($staged)) { [IO.File]::Delete($staged) }
    if ([IO.File]::Exists($ready)) { [IO.File]::Delete($ready) }
    if ([IO.Directory]::Exists($stage)) { [IO.Directory]::Delete($stage) }
}
"""


def start_windows_handoff(executable: Path, staged: Path, checksum: str) -> subprocess.Popen:
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    encoded = base64.b64encode(WINDOWS_HANDOFF.encode("utf-16-le")).decode("ascii")
    env = dict(os.environ, PROGRESSION_UPDATE_TARGET=str(executable),
               PROGRESSION_UPDATE_STAGED=str(staged), PROGRESSION_UPDATE_HASH=checksum,
               PROGRESSION_UPDATE_PID=str(os.getpid()))
    return subprocess.Popen(
        [str(powershell), "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-EncodedCommand", encoded],
        cwd=str(executable.parent), env=env, creationflags=subprocess.CREATE_NO_WINDOW,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def confirm_launcher_startup(marker: Path) -> None:
    try:
        with marker.open("x", encoding="ascii") as stream:
            stream.write("ready\n")
    except OSError:
        pass  # The helper may have already stopped waiting.

def asset_path(name: str) -> Path:
    bundle_root = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
    return bundle_root / name


def executable_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def open_folder(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(path)
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])


def running_launcher_process_names() -> list[str]:
    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes

    class ProcessEntry32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry32W)]
    kernel32.Process32FirstW.restype = wintypes.BOOL
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry32W)]
    kernel32.Process32NextW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    snapshot = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)
    invalid_handle = ctypes.c_void_p(-1).value
    if snapshot == invalid_handle:
        return []
    current_pid = os.getpid()
    processes: list[tuple[int, int, str]] = []
    entry = ProcessEntry32W()
    entry.dwSize = ctypes.sizeof(entry)
    try:
        if kernel32.Process32FirstW(snapshot, ctypes.byref(entry)):
            while True:
                processes.append(
                    (
                        int(entry.th32ProcessID),
                        int(entry.th32ParentProcessID),
                        str(entry.szExeFile),
                    )
                )
                if not kernel32.Process32NextW(snapshot, ctypes.byref(entry)):
                    break
    finally:
        kernel32.CloseHandle(snapshot)

    current_entry = next((item for item in processes if item[0] == current_pid), None)
    current_parent_pid = current_entry[1] if current_entry else 0
    current_name = current_entry[2].lower() if current_entry else ""
    ignored_pids = {current_pid}
    if getattr(sys, "frozen", False):
        parent_entry = next((item for item in processes if item[0] == current_parent_pid), None)
        if parent_entry and parent_entry[2].lower() == current_name:
            ignored_pids.add(current_parent_pid)

    matches: list[str] = []
    for process_id, _parent_id, executable_name in processes:
        if process_id in ignored_pids:
            continue
        stem = Path(executable_name).stem.lower()
        if stem == "progression launcher" or stem.startswith("progression launcher v"):
            matches.append(executable_name)
    return sorted(set(matches), key=str.lower)


def acquire_single_instance() -> tuple[bool, list[str]]:
    global _INSTANCE_MUTEX_HANDLE
    if sys.platform != "win32":
        try:
            import fcntl

            lock_path = app_data_dir() / "progression-launcher.lock"
            handle = lock_path.open("w", encoding="utf-8")
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            handle.write(str(os.getpid()))
            handle.truncate()
            handle.flush()
            _INSTANCE_MUTEX_HANDLE = handle
            return True, []
        except (ImportError, OSError):
            return False, []
    existing_processes = running_launcher_process_names()
    if existing_processes:
        return False, existing_processes

    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    handle = kernel32.CreateMutexW(None, False, INSTANCE_MUTEX_NAME)
    if not handle:
        return False, []
    if ctypes.get_last_error() == 183:
        kernel32.CloseHandle(handle)
        return False, []
    _INSTANCE_MUTEX_HANDLE = handle
    return True, []


def release_single_instance() -> None:
    global _INSTANCE_MUTEX_HANDLE
    if sys.platform != "win32" and _INSTANCE_MUTEX_HANDLE:
        try:
            import fcntl

            fcntl.flock(_INSTANCE_MUTEX_HANDLE, fcntl.LOCK_UN)
            _INSTANCE_MUTEX_HANDLE.close()
        except (ImportError, OSError):
            pass
        _INSTANCE_MUTEX_HANDLE = None
    elif sys.platform == "win32" and _INSTANCE_MUTEX_HANDLE:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.CloseHandle(_INSTANCE_MUTEX_HANDLE)
        _INSTANCE_MUTEX_HANDLE = None


def show_single_instance_warning(existing_processes: list[str]) -> None:
    details = ""
    if existing_processes:
        details = f"\n\nDetected: {', '.join(existing_processes)}"
    root = tk.Tk()
    root.withdraw()
    try:
        messagebox.showwarning(
            "Progression Launcher is already running",
            "Another Progression Launcher window or version is already running. "
            "Close it before opening this launcher so both copies cannot modify "
            f"RimWorld or SteamCMD at the same time.{details}",
            parent=root,
        )
    finally:
        root.destroy()


CACHE_PATH = app_data_dir() / "collection_cache.json"
BUNDLED_CACHE_PATH = asset_path("collection_cache.json")
ALWAYS_ENABLED_PATH = app_data_dir() / "always_enabled.json"
ACTION_HISTORY_PATH = app_data_dir() / "activity" / "mod_changes.json"
ACTIVITY_LOG_PATH = app_data_dir() / "activity" / "activity.log"
_ACTIVITY_LOCK = threading.RLock()
DISABLED_MODS_PATH = app_data_dir() / "disabled_mods.json"
SETTINGS_PATH = app_data_dir() / "settings.json"
MOD_SOURCES_PATH = app_data_dir() / "mod_sources.json"
# RimWorld appends this to a Workshop copy's package ID when a local copy shares it.
STEAM_PACKAGE_POSTFIX = "_steam"
LOCAL_METADATA_CACHE_PATH = app_data_dir() / "local_metadata_cache.json"
SORT_CACHE_PATH = app_data_dir() / "sort_cache.json"
STEAM_API_SEMAPHORE = threading.BoundedSemaphore(4)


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
    merged_items: dict[str, str] = field(default_factory=dict)
    excluded_dlcs: set[str] = field(default_factory=set)
    dlc_exclusions: dict[str, tuple[str, ...]] = field(default_factory=dict)
    dlc_excluded_items: dict[str, WorkshopItem] = field(default_factory=dict)
    replaced_items: dict[str, str] = field(default_factory=dict)
    replacement_titles: dict[str, str] = field(default_factory=dict)
    replacement_packages: dict[str, str] = field(default_factory=dict)
    # Mods installed both from the Workshop and in the local Mods folder:
    # item ID -> (Workshop copy, local copy). mod_sources records the copy in use.
    dual_source_paths: dict[str, tuple[Path, Path]] = field(default_factory=dict)
    mod_sources: dict[str, str] = field(default_factory=dict)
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
    game_version: str = ""
    folder_snapshot: frozenset | None = None
    workshop_folder_ids: set[str] | None = None

    def metadata_for_display(self, item_id: str) -> ModMetadata | None:
        path = self.item_paths.get(item_id)
        if path is None:
            return None
        if path not in self.preview_metadata:
            self.preview_metadata[path] = cached_mod_metadata(path, item_id)
        return self.preview_metadata[path]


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


@dataclass(frozen=True)
class SortResult:
    package_ids: list[str]
    metadata_count: int
    dependency_edges: int
    load_rule_edges: int
    broken_edges: int


def windows_registry_steam_roots() -> list[Path]:
    """Where Steam says it is installed. Steam can live on any drive (E:\\Steam), not only Program Files."""
    if sys.platform != "win32":
        return []
    try:
        import winreg
    except ImportError:
        return []
    roots: list[Path] = []
    for hive, key, value in (
        (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath"),
    ):
        try:
            with winreg.OpenKey(hive, key) as handle:
                text, _kind = winreg.QueryValueEx(handle, value)
        except OSError:
            continue
        if isinstance(text, str) and text.strip():
            root = Path(os.path.normpath(text.strip()))
            try:
                root = root.resolve() if root.exists() else root
            except OSError:
                pass
            roots.append(root)
    return roots


def steam_root_candidates() -> list[Path]:
    if sys.platform == "darwin":
        candidates = [
            Path.home() / "Library" / "Application Support" / "Steam",
            Path("/Applications/Steam.app/Contents/MacOS"),
        ]
    elif sys.platform == "win32":
        candidates = [
            *windows_registry_steam_roots(),
            Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Steam",
            Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Steam",
        ]
    else:
        home = Path.home()
        candidates = [
            home / ".steam" / "steam",
            home / ".steam" / "root",
            Path(os.environ.get("XDG_DATA_HOME", home / ".local" / "share")) / "Steam",
            home / ".local" / "share" / "Steam",
            home / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / "Steam",
        ]
    seen: set[Path] = set()
    unique: list[Path] = []
    for candidate in candidates:
        resolved = candidate.resolve() if candidate.exists() else candidate
        if resolved not in seen:
            seen.add(resolved)
            unique.append(candidate)
    return unique


def steam_library_paths() -> list[Path]:
    libraries: list[Path] = []
    for steam_root in steam_root_candidates():
        if steam_root.exists():
            libraries.append(steam_root)
        library_file = steam_root / "steamapps" / "libraryfolders.vdf"
        if not library_file.exists():
            library_file = steam_root / "config" / "libraryfolders.vdf"
        if not library_file.exists():
            continue
        try:
            text = library_file.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for raw_path in re.findall(r'"path"\s*"([^"]+)"', text):
            path = Path(raw_path.replace("\\\\", "\\"))
            if path.exists():
                libraries.append(path)
    seen: set[Path] = set()
    unique: list[Path] = []
    for library in libraries:
        resolved = library.resolve() if library.exists() else library
        if resolved not in seen:
            seen.add(resolved)
            unique.append(library)
    return unique


def rimworld_libraries_first(libraries: list[Path]) -> list[Path]:
    """Steam libraries with the one RimWorld is installed in (it has appmanifest_294100.acf) first.
    Another library can still hold a stale Workshop folder from an older install."""
    def has_rimworld(library: Path) -> bool:
        try:
            return (library / "steamapps" / f"appmanifest_{APP_ID}.acf").is_file()
        except OSError:
            return False
    return sorted(libraries, key=lambda library: not has_rimworld(library))


def default_workshop_path() -> Path:
    candidates = [library / "steamapps" / "workshop" / "content" / APP_ID for library in rimworld_libraries_first(steam_library_paths())]
    if not candidates:
        if sys.platform == "darwin":
            candidates = [
                Path.home()
                / "Library"
                / "Application Support"
                / "Steam"
                / "steamapps"
                / "workshop"
                / "content"
                / APP_ID,
            ]
        elif sys.platform == "win32":
            candidates = [
                Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Steam" / "steamapps" / "workshop" / "content" / APP_ID,
                Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Steam" / "steamapps" / "workshop" / "content" / APP_ID,
            ]
        else:
            candidates = [
                Path.home() / ".steam" / "steam" / "steamapps" / "workshop" / "content" / APP_ID,
                Path.home() / ".local" / "share" / "Steam" / "steamapps" / "workshop" / "content" / APP_ID,
            ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[0]


def default_mods_config_path() -> Path:
    if sys.platform == "darwin":
        candidates = [
            Path.home() / "Library" / "Application Support" / "RimWorld" / "Config" / "ModsConfig.xml",
            Path.home()
            / "Library"
            / "Application Support"
            / "Ludeon Studios"
            / "RimWorld by Ludeon Studios"
            / "Config"
            / "ModsConfig.xml",
        ]
    elif sys.platform == "win32":
        candidates = [
            Path.home()
            / "AppData"
            / "LocalLow"
            / "Ludeon Studios"
            / "RimWorld by Ludeon Studios"
            / "Config"
            / "ModsConfig.xml",
        ]
    else:
        candidates = [
            Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "unity3d" / "Ludeon Studios" / "RimWorld by Ludeon Studios" / "Config" / "ModsConfig.xml",
            Path.home() / ".config" / "unity3d" / "Ludeon Studios" / "RimWorld by Ludeon Studios" / "Config" / "ModsConfig.xml",
            Path.home() / ".var" / "app" / "com.valvesoftware.Steam" / "config" / "unity3d" / "Ludeon Studios" / "RimWorld by Ludeon Studios" / "Config" / "ModsConfig.xml",
        ]
    for candidate in candidates:
        if candidate.exists() or candidate.parent.exists():
            return candidate
    return candidates[0]


def rimworld_mods_path_beside(workshop_path: Path) -> Path | None:
    """RimWorld's Mods folder in the Steam library that holds this Workshop folder, if it is there.
    Steam keeps a game's Workshop content in the same library as the game."""
    parts = workshop_path.parts
    if len(parts) < 5 or [part.lower() for part in parts[-4:-1]] != ["steamapps", "workshop", "content"]:
        return None
    steamapps = workshop_path.parents[2]
    for candidate in (steamapps / "common" / "RimWorld" / "Mods",
                      steamapps / "common" / "RimWorld" / "RimWorldMac.app" / "Mods"):
        if candidate.is_dir():
            return candidate
    return None


def startup_local_mods_path(saved: str | None, workshop_path: Path) -> Path:
    """The saved Local Mods folder while it exists. Otherwise RimWorld's Mods folder beside the Workshop
    folder, then the usual places. A saved path to a folder that isn't there would make downloads try to
    create RimWorld's folders from scratch."""
    if saved and Path(saved).is_dir():
        return Path(saved)
    try:
        beside = rimworld_mods_path_beside(workshop_path) if workshop_path.is_dir() else None
    except OSError:
        beside = None
    if beside:
        return beside
    return Path(saved) if saved and not default_rimworld_mods_path().exists() else default_rimworld_mods_path()


def default_rimworld_mods_path() -> Path:
    candidates: list[Path] = []
    for library in rimworld_libraries_first(steam_library_paths()):
        rimworld_root = library / "steamapps" / "common" / "RimWorld"
        if sys.platform == "darwin":
            candidates.extend(
                [
                    rimworld_root / "RimWorld.app" / "Mods",
                    rimworld_root / "RimWorld.app" / "Contents" / "Resources" / "Mods",
                    rimworld_root / "RimWorldMac.app" / "Mods",
                    rimworld_root / "RimWorldMac.app" / "Contents" / "Resources" / "Mods",
                    rimworld_root / "Mods",
                ]
            )
        else:
            candidates.append(rimworld_root / "Mods")
    if not candidates:
        if sys.platform == "darwin":
            candidates = [
                Path.home()
                / "Library"
                / "Application Support"
                / "Steam"
                / "steamapps"
                / "common"
                / "RimWorld"
                / "RimWorldMac.app"
                / "Mods",
                Path.home()
                / "Library"
                / "Application Support"
                / "Steam"
                / "steamapps"
                / "common"
                / "RimWorld"
                / "RimWorldMac.app"
                / "Contents"
                / "Resources"
                / "Mods",
            ]
        elif sys.platform == "win32":
            candidates = [
                Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Steam" / "steamapps" / "common" / "RimWorld" / "Mods",
                Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Steam" / "steamapps" / "common" / "RimWorld" / "Mods",
            ]
        else:
            candidates = [
                Path.home() / ".steam" / "steam" / "steamapps" / "common" / "RimWorld" / "Mods",
                Path.home() / ".local" / "share" / "Steam" / "steamapps" / "common" / "RimWorld" / "Mods",
            ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[0]


def resolved_executable_path(raw_path: str | Path | None) -> Path | None:
    if not raw_path:
        return None
    text = os.path.expandvars(os.path.expanduser(str(raw_path).strip().strip('"')))
    if not text:
        return None
    candidate = Path(text)
    if candidate.is_dir():
        candidates = [candidate / name for name in (("steamcmd.exe",) if sys.platform == "win32" else ("steamcmd.sh", "steamcmd"))]
        candidate = next((path for path in candidates if path.is_file()), candidates[0])
    try:
        candidate = candidate.resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    valid_names = {"steamcmd.exe"} if sys.platform == "win32" else {"steamcmd.sh", "steamcmd"}
    if candidate.is_file() and candidate.name.lower() in valid_names:
        return candidate
    return None


def steamcmd_candidates() -> list[Path]:
    env_path = os.environ.get("STEAMCMD")
    candidates: list[Path] = []
    if env_path:
        candidates.append(Path(env_path))
    which = shutil.which("steamcmd") or shutil.which("steamcmd.sh") or shutil.which("steamcmd.exe")
    if which:
        candidates.append(Path(which))
    home = Path.home()
    if sys.platform == "darwin":
        candidates.extend(
            [
                executable_dir() / "steamcmd.sh",
                executable_dir() / "steamcmd" / "steamcmd.sh",
                app_data_dir() / "SteamCMD" / "steamcmd.sh",
                home / "steamcmd" / "steamcmd.sh",
                home / "SteamCMD" / "steamcmd.sh",
                Path("/usr/local/bin/steamcmd"),
                Path("/opt/homebrew/bin/steamcmd"),
            ]
        )
    elif sys.platform == "linux":
        candidates.extend([
            executable_dir() / "steamcmd.sh",
            executable_dir() / "steamcmd" / "steamcmd.sh",
            app_data_dir() / "SteamCMD" / "steamcmd.sh",
            home / "steamcmd" / "steamcmd.sh",
            home / "SteamCMD" / "steamcmd.sh",
            home / ".steam" / "steamcmd" / "steamcmd.sh",
            Path("/usr/games/steamcmd"),
            Path("/usr/bin/steamcmd"),
            Path("/usr/local/bin/steamcmd"),
        ])
    else:
        local_app_data = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
        program_data = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
        candidates.extend(
            [
                executable_dir() / "steamcmd.exe",
                executable_dir() / "steamcmd" / "steamcmd.exe",
                app_data_dir() / "SteamCMD" / "steamcmd.exe",
                home / "steamcmd" / "steamcmd.exe",
                home / "SteamCMD" / "steamcmd.exe",
                local_app_data / "SteamCMD" / "steamcmd.exe",
                local_app_data / "Programs" / "SteamCMD" / "steamcmd.exe",
                home / "scoop" / "apps" / "steamcmd" / "current" / "steamcmd.exe",
                program_data / "chocolatey" / "lib" / "steamcmd" / "tools" / "steamcmd.exe",
                Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Steam" / "steamcmd.exe",
                Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Steam" / "steam" / "steamcmd.exe",
                Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "SteamCMD" / "steamcmd.exe",
                Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Steam" / "steamcmd.exe",
                Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Steam" / "steam" / "steamcmd.exe",
                Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "SteamCMD" / "steamcmd.exe",
                Path(r"C:\steamcmd\steamcmd.exe"),
            ]
        )
    return candidates


def find_steamcmd() -> Path | None:
    seen: set[str] = set()
    for candidate in steamcmd_candidates():
        key = os.path.normcase(os.path.abspath(str(candidate)))
        if key in seen:
            continue
        seen.add(key)
        resolved = resolved_executable_path(candidate)
        if resolved:
            return resolved
    return None


def install_steamcmd(progress) -> Path:
    install_dir = app_data_dir() / "SteamCMD"
    executable = install_dir / ("steamcmd.exe" if sys.platform == "win32" else "steamcmd.sh")
    install_dir.mkdir(parents=True, exist_ok=True)
    progress("Downloading SteamCMD from Valve...")
    download_url = STEAMCMD_DOWNLOAD_URLS.get(sys.platform)
    if not download_url:
        raise RuntimeError("Automatic SteamCMD installation supports Windows, macOS and Linux.")
    request = urllib.request.Request(
        download_url,
        headers={"User-Agent": f"{APP_NAME}/SteamCMD installer"},
    )
    archive_path: Path | None = None
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            suffix = ".zip" if sys.platform == "win32" else ".tar.gz"
            with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as archive:
                shutil.copyfileobj(response, archive)
                archive_path = Path(archive.name)
        progress("Installing SteamCMD...")
        install_root = install_dir.resolve()
        if sys.platform != "win32":
            with tarfile.open(archive_path, "r:gz") as archive:
                for member in archive.getmembers():
                    destination = (install_dir / member.name).resolve()
                    if install_root not in destination.parents and destination != install_root:
                        raise RuntimeError("Valve's SteamCMD archive contained an unsafe path.")
                    if member.issym() or member.islnk():
                        raise RuntimeError("Valve's SteamCMD archive contained an unsupported link.")
                archive.extractall(install_dir)
            executable.chmod(executable.stat().st_mode | stat.S_IXUSR)
        else:
            with zipfile.ZipFile(archive_path) as archive:
                members = archive.infolist()
                for member in members:
                    destination = (install_dir / member.filename).resolve()
                    if install_root not in destination.parents and destination != install_root:
                        raise RuntimeError("Valve's SteamCMD archive contained an unsafe path.")
                archive.extractall(install_dir)
    finally:
        if archive_path:
            archive_path.unlink(missing_ok=True)
    resolved = resolved_executable_path(executable)
    if not resolved:
        raise RuntimeError(f"SteamCMD downloaded, but {executable.name} was not found after extraction.")
    progress(f"SteamCMD installed at {resolved}")
    return resolved


def find_or_install_steamcmd(progress) -> Path:
    existing = find_steamcmd()
    if existing and sys.platform == "linux" and (existing.name == "steamcmd" or not os.access(existing.parent, os.W_OK)):
        # Distribution wrappers can change their working directory internally.
        # Use a private install so download redirects and update records agree.
        private = resolved_executable_path(app_data_dir() / "SteamCMD" / "steamcmd.sh")
        if private:
            return private
        progress("Using a private SteamCMD installation for reliable local-mod downloads.")
        return install_steamcmd(progress)
    if existing:
        return existing
    progress("SteamCMD is not installed or could not be detected; installing it from Valve...")
    return install_steamcmd(progress)


def rimworld_is_running() -> bool:
    try:
        if sys.platform == "win32":
            result = subprocess.run(
                ["tasklist", "/FI", "IMAGENAME eq RimWorld*.exe", "/FO", "CSV"],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=5,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            return "RimWorld" in result.stdout
        if sys.platform in {"darwin", "linux"}:
            result = subprocess.run(
                ["pgrep", "-if", "RimWorld" if sys.platform == "darwin" else r"(^|/)RimWorld[^/[:space:]]*([[:space:]]|$)"],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=5,
            )
            return any(line.strip() and line.strip() != str(os.getpid()) for line in result.stdout.splitlines())
    except (OSError, subprocess.SubprocessError):
        return False
    return False


def fetch_url(url: str) -> str:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 ProgressionLauncher/0.1",
            "Accept-Language": "en-US,en;q=0.8",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read().decode("utf-8", errors="replace")


def post_steam_api(url: str, params: dict[str, str]) -> dict:
    data = urllib.parse.urlencode(params).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        headers={
            "User-Agent": "Mozilla/5.0 ProgressionLauncher/0.2",
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    with STEAM_API_SEMAPHORE:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8", errors="replace"))


def fetch_remote_update_times(
    item_ids: list[str],
    progress,
    progress_count=None,
    unavailable_out: set[str] | None = None,
) -> dict[str, int]:
    update_times: dict[str, int] = {}
    unavailable_ids = unavailable_out if unavailable_out is not None else set()
    requested_ids = list(dict.fromkeys(item_ids))
    requested = set(requested_ids)
    total = len(requested_ids)

    def report_count() -> None:
        checked = len(set(update_times) | unavailable_ids)
        remaining = max(total - checked, 0)
        progress(f"Steam metadata: {checked}/{total} checked, {remaining} left.")
        if progress_count is not None:
            progress_count(checked, total)

    def fetch_batch(batch: list[str]) -> dict | urllib.error.URLError:
        params = {"itemcount": str(len(batch))}
        for index, item_id in enumerate(batch):
            params[f"publishedfileids[{index}]"] = item_id
        try:
            return post_steam_api(PUBLISHED_FILE_DETAILS_URL, params)
        except urllib.error.URLError as exc:
            return exc

    def record_batch(published_response: dict | urllib.error.URLError) -> None:
            if isinstance(published_response, urllib.error.URLError):
                progress(f"Steam metadata request failed for this batch: {published_response}")
                return
            file_details = published_response.get("response", {}).get("publishedfiledetails", [])
            for detail in file_details:
                item_id = str(detail.get("publishedfileid", ""))
                if item_id not in requested:
                    continue
                if int(detail.get("result", 0)) != 1:
                    unavailable_ids.add(item_id)
                    continue
                raw_time = detail.get("time_updated") or detail.get("timeupdated") or 0
                try:
                    update_times[item_id] = int(raw_time)
                except (TypeError, ValueError):
                    continue
            report_count()

    report_count()
    if requested_ids:
        progress(f"Checking Steam metadata for {total} mod(s).")
        batches = [requested_ids[i:i + 100] for i in range(0, total, 100)]
        if len(batches) == 1:
            record_batch(fetch_batch(batches[0]))
        else:
            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
                futures = [executor.submit(fetch_batch, batch) for batch in batches]
                for future in concurrent.futures.as_completed(futures):
                    record_batch(future.result())
    for retry_number, batch_size in enumerate((25, 10), start=1):
        missing_ids = [
            item_id
            for item_id in requested_ids
            if item_id not in update_times and item_id not in unavailable_ids
        ]
        if not missing_ids:
            break
        progress(
            f"Steam omitted metadata for {len(missing_ids)} mod(s); "
            f"retrying in batches of {batch_size}."
        )
        time.sleep(0.8 * retry_number)
        for index in range(0, len(missing_ids), batch_size):
            if index:
                time.sleep(0.2)
            record_batch(fetch_batch(missing_ids[index:index + batch_size]))
    report_count()
    return update_times


def html_unescape(text: str) -> str:
    replacements = {
        "&amp;": "&",
        "&quot;": '"',
        "&#39;": "'",
        "&lt;": "<",
        "&gt;": ">",
    }
    for old, new in replacements.items():
        text = text.replace(old, new)
    return text


def fetch_collection_items_api(
    collection_name: str,
    collection_id: str,
    cached_items: dict[str, WorkshopItem] | None = None,
    *,
    refresh_titles: bool = True,
) -> list[WorkshopItem]:
    collection_response = post_steam_api(
        COLLECTION_DETAILS_URL,
        {"collectioncount": "1", "publishedfileids[0]": collection_id},
    )
    details = collection_response.get("response", {}).get("collectiondetails", [])
    if not details:
        raise RuntimeError(f"Steam returned no collection details for {collection_name}.")
    children = details[0].get("children", [])
    child_ids = [
        str(child.get("publishedfileid", "")).strip()
        for child in children
        if str(child.get("publishedfileid", "")).strip().isdigit() and int(child.get("filetype", 0)) == 0
    ]
    if not child_ids:
        raise RuntimeError(f"Steam returned no Workshop children for {collection_name}.")

    items: list[WorkshopItem] = []
    cached_items = cached_items or {}
    titles: dict[str, str] = {}
    deleted: set[str] = set()
    checked: set[str] = set()
    title_ids = child_ids if refresh_titles else [
        item_id for item_id in child_ids if item_id not in cached_items or not cached_items[item_id].title
    ]
    batches = [title_ids[index : index + 100] for index in range(0, len(title_ids), 100)]

    def fetch_title_batch(batch: list[str]) -> tuple[dict[str, str], set[str], set[str]]:
        params = {"itemcount": str(len(batch))}
        for batch_index, item_id in enumerate(batch):
            params[f"publishedfileids[{batch_index}]"] = item_id
        published_response = post_steam_api(PUBLISHED_FILE_DETAILS_URL, params)
        file_details = published_response.get("response", {}).get("publishedfiledetails", [])
        batch_titles: dict[str, str] = {}
        batch_deleted: set[str] = set()
        batch_checked: set[str] = set()
        for detail in file_details:
            item_id = str(detail.get("publishedfileid", ""))
            result_code = int(detail.get("result", 0))
            batch_checked.add(item_id)
            if result_code == 1 and int(detail.get("consumer_app_id", 0)) == int(APP_ID):
                batch_titles[item_id] = str(detail.get("title", "")).strip()
            elif result_code == 9:
                # 9 = file not found: the upload was deleted or hidden by its author.
                batch_deleted.add(item_id)
        return batch_titles, batch_deleted, batch_checked

    if batches:
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
            futures = [executor.submit(fetch_title_batch, batch) for batch in batches]
            for future in concurrent.futures.as_completed(futures):
                try:
                    batch_titles, batch_deleted, batch_checked = future.result()
                    titles.update(batch_titles)
                    deleted.update(batch_deleted)
                    checked.update(batch_checked)
                except urllib.error.URLError:
                    # Collection membership is already known. Titles are display metadata.
                    pass

    for item_id in child_ids:
        title = titles.get(item_id, "")
        if not title and item_id in cached_items:
            title = cached_items[item_id].title
        cached = cached_items.get(item_id)
        is_deleted = item_id in deleted if item_id in checked else bool(cached and cached.deleted)
        items.append(WorkshopItem(collection_name, item_id, title, is_deleted))
    return items


def parse_collection_items(collection_name: str, collection_id: str, html: str) -> list[WorkshopItem]:
    items: list[WorkshopItem] = []
    seen: set[str] = set()
    pattern = re.compile(
        r'id="sharedfile_(?P<id>\d+)".*?<div class="workshopItemTitle">(?P<title>.*?)</div>',
        re.DOTALL,
    )
    for match in pattern.finditer(html):
        item_id = match.group("id")
        if item_id in seen:
            continue
        title = re.sub(r"\s+", " ", match.group("title")).strip()
        title = html_unescape(re.sub(r"<.*?>", "", title))
        items.append(WorkshopItem(collection_name, item_id, title))
        seen.add(item_id)
    return items


def load_collection_cache() -> dict[str, WorkshopItem]:
    cache_path = CACHE_PATH if CACHE_PATH.exists() else BUNDLED_CACHE_PATH
    if not cache_path.exists():
        return {}
    try:
        cached = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    items: dict[str, WorkshopItem] = {}
    for entry in cached.get("items", []):
        item_id = str(entry.get("item_id", ""))
        if item_id.isdigit():
            items[item_id] = WorkshopItem(
                str(entry.get("collection", "")),
                item_id,
                str(entry.get("title", "")),
                entry.get("deleted") is True,
            )
    return items


def save_collection_cache(items: dict[str, WorkshopItem]) -> None:
    payload = {
        "updated_at": _dt.datetime.now().isoformat(timespec="seconds"),
        "items": [
            {"collection": item.collection, "item_id": item.item_id, "title": item.title,
             **({"deleted": True} if item.deleted else {})}
            for item in items.values()
        ],
    }
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    CACHE_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")


HOMEBREW_MODES = {
    "replace": "Replace Progression",
    "add": "Add to Progression",
    "remove": "Remove from Progression",
}
HOMEBREW_MODE_HELP = {
    "replace": "Load this collection instead of Progression.",
    "add": "Load its mods on top of Progression.",
    "remove": "Take its mods out of your lists.",
}


@dataclass
class HomebrewPack:
    """A Steam collection linked in Settings > Homebrew Packs. items is the applied snapshot: like
    collection_cache.json for Progression, it only changes when you link the pack or apply an update."""
    collection_id: str
    title: str
    mode: str = "add"
    enabled: bool = True
    items: dict[str, WorkshopItem] = field(default_factory=dict)
    checked_at: str = ""

    @property
    def live_ids(self) -> list[str]:
        return [item_id for item_id, item in self.items.items() if not item.deleted]


def homebrew_packs_path() -> Path:
    """Kept beside settings.json, so anything that moves the settings moves this too."""
    return SETTINGS_PATH.with_name("homebrew_packs.json")


def load_homebrew_packs() -> list[HomebrewPack]:
    try:
        payload = json.loads(homebrew_packs_path().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    packs: list[HomebrewPack] = []
    seen: set[str] = set()
    for entry in payload.get("packs", []) if isinstance(payload, dict) else []:
        if not isinstance(entry, dict):
            continue
        collection_id = str(entry.get("collection_id", ""))
        if not collection_id.isdigit() or collection_id in seen:
            continue
        seen.add(collection_id)
        title = str(entry.get("title", "")) or f"Collection {collection_id}"
        items: dict[str, WorkshopItem] = {}
        for raw in entry.get("items", []) if isinstance(entry.get("items"), list) else []:
            item_id = str(raw.get("item_id", "")) if isinstance(raw, dict) else ""
            if item_id.isdigit():
                items[item_id] = WorkshopItem(title, item_id, str(raw.get("title", "")), raw.get("deleted") is True, collection_id)
        mode = entry.get("mode") if entry.get("mode") in HOMEBREW_MODES else "add"
        packs.append(HomebrewPack(collection_id, title, mode, entry.get("enabled") is not False, items,
                                  str(entry.get("checked_at", ""))))
    return packs


def save_homebrew_packs(packs: list[HomebrewPack]) -> None:
    payload = {"packs": [
        {"collection_id": pack.collection_id, "title": pack.title, "mode": pack.mode, "enabled": pack.enabled,
         "checked_at": pack.checked_at,
         "items": [{"item_id": item.item_id, "title": item.title, **({"deleted": True} if item.deleted else {})}
                   for item in pack.items.values()]}
        for pack in packs]}
    path = homebrew_packs_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def parse_collection_id(text: str) -> str | None:
    """A Steam collection link or a bare ID -> the ID."""
    text = text.strip()
    if text.isdigit():
        return text
    match = re.search(r"[?&]id=(\d+)", text) or re.search(r"/filedetails/(\d+)", text)
    return match.group(1) if match else None


def fetch_homebrew_collection(collection_id: str, cached: dict[str, WorkshopItem] | None = None) -> tuple[str, dict[str, WorkshopItem]]:
    """(title, items) of a RimWorld Workshop collection. Collections inside it are followed one level deep."""
    response = post_steam_api(COLLECTION_DETAILS_URL, {"collectioncount": "1", "publishedfileids[0]": collection_id})
    details = response.get("response", {}).get("collectiondetails", [])
    if not details or int(details[0].get("result", 0)) != 1 or not details[0].get("children"):
        raise RuntimeError("Steam doesn't list that as a Workshop collection. Check the link, and that the collection is public.")
    mod_ids: list[str] = []
    sub_collections: list[str] = []
    for child in details[0]["children"]:
        child_id = str(child.get("publishedfileid", "")).strip()
        if not child_id.isdigit():
            continue
        if int(child.get("filetype", 0)) == 2:
            sub_collections.append(child_id)
        elif int(child.get("filetype", 0)) == 0:
            mod_ids.append(child_id)
    if sub_collections:
        params = {"collectioncount": str(len(sub_collections))}
        for index, sub_id in enumerate(sub_collections):
            params[f"publishedfileids[{index}]"] = sub_id
        nested = post_steam_api(COLLECTION_DETAILS_URL, params).get("response", {}).get("collectiondetails", [])
        for entry in nested:
            for child in entry.get("children", []) or []:
                child_id = str(child.get("publishedfileid", "")).strip()
                if child_id.isdigit() and int(child.get("filetype", 0)) == 0:
                    mod_ids.append(child_id)
    mod_ids = list(dict.fromkeys(mod_ids))
    titles, deleted, checked, apps = fetch_workshop_details([collection_id, *mod_ids])
    if collection_id in apps and apps[collection_id] != int(APP_ID):
        raise RuntimeError("That collection isn't for RimWorld.")
    if not mod_ids:
        raise RuntimeError("That collection has no mods in it.")
    title = titles.get(collection_id) or f"Collection {collection_id}"
    cached = cached or {}
    items: dict[str, WorkshopItem] = {}
    for item_id in mod_ids:
        old = cached.get(item_id)
        is_deleted = item_id in deleted if item_id in checked else bool(old and old.deleted)
        items[item_id] = WorkshopItem(title, item_id, titles.get(item_id) or (old.title if old else ""), is_deleted, collection_id)
    return title, items


def fetch_workshop_details(item_ids: list[str]) -> tuple[dict[str, str], set[str], set[str], dict[str, int]]:
    """Titles, deleted IDs, IDs Steam answered for, and each item's app ID, 100 items per request."""
    titles: dict[str, str] = {}
    deleted: set[str] = set()
    checked: set[str] = set()
    apps: dict[str, int] = {}
    for start in range(0, len(item_ids), 100):
        batch = item_ids[start:start + 100]
        params = {"itemcount": str(len(batch))}
        for index, item_id in enumerate(batch):
            params[f"publishedfileids[{index}]"] = item_id
        try:
            details = post_steam_api(PUBLISHED_FILE_DETAILS_URL, params).get("response", {}).get("publishedfiledetails", [])
        except urllib.error.URLError:
            continue  # Titles are display data; membership is already known.
        for detail in details:
            item_id = str(detail.get("publishedfileid", ""))
            checked.add(item_id)
            result_code = int(detail.get("result", 0))
            if result_code == 1:
                apps[item_id] = int(detail.get("consumer_app_id", 0) or 0)
                if apps[item_id] == int(APP_ID):
                    titles[item_id] = str(detail.get("title", "")).strip()
            elif result_code == 9:
                deleted.add(item_id)
    return titles, deleted, checked, apps


def active_homebrew_packs(packs: list[HomebrewPack] | None) -> list[HomebrewPack]:
    return [pack for pack in packs or [] if pack.enabled]


def compose_pack(progression: dict[str, WorkshopItem], packs: list[HomebrewPack] | None) -> tuple[dict[str, WorkshopItem], dict[str, str]]:
    """The mod list your launcher follows: Progression (or your Replace packs instead), plus Add packs,
    minus Remove packs. Returns (items, removed) where removed maps item ID -> the Remove pack that
    took it out. Composing an already composed list gives the same list."""
    active = active_homebrew_packs(packs)
    replace = [pack for pack in active if pack.mode == "replace"]
    if replace:
        required: dict[str, WorkshopItem] = {}
        for pack in replace:
            for item_id, item in pack.items.items():
                required.setdefault(item_id, item)
        # A composed list passed back in keeps its Add-pack mods; Progression's own are dropped.
        for item_id, item in progression.items():
            if item.homebrew and any(item.homebrew == pack.collection_id for pack in active if pack.mode == "add"):
                required.setdefault(item_id, item)
    else:
        required = dict(progression)
    for pack in active:
        if pack.mode == "add":
            for item_id, item in pack.items.items():
                if item_id not in required or (required[item_id].deleted and not item.deleted):
                    required[item_id] = item
    # Every mod a Remove pack lists is marked, whether or not the list had it, so a composed list
    # passed back in still knows why those mods are out.
    removed: dict[str, str] = {}
    for pack in active:
        if pack.mode == "remove":
            for item_id in pack.live_ids:
                required.pop(item_id, None)
                removed.setdefault(item_id, pack.collection_id)
    return required, removed


def updated_homebrew_packs(packs: list[HomebrewPack], fresh: dict[str, tuple[str, dict[str, WorkshopItem]]]) -> list[HomebrewPack]:
    """Copies of your packs, as they are set up now, holding the freshly fetched contents."""
    now = _dt.datetime.now().isoformat(timespec="seconds")
    updated = []
    for pack in packs:
        if pack.collection_id in fresh:
            title, items = fresh[pack.collection_id]
            items = {item_id: WorkshopItem(title, item_id, item.title, item.deleted, pack.collection_id)
                     for item_id, item in items.items()}
            updated.append(HomebrewPack(pack.collection_id, title or pack.title, pack.mode, pack.enabled, items, now))
        else:
            updated.append(pack)
    return updated


def homebrew_group_titles(packs: list[HomebrewPack]) -> dict[str, str]:
    return {pack.collection_id: f"HOMEBREW · {pack.title.upper()} · {HOMEBREW_MODES[pack.mode].upper()}" for pack in packs}


def homebrew_pack_name(packs: list[HomebrewPack] | None) -> str:
    """How status text names what you play: "Progression", "Progression + homebrew", or your Replace pack."""
    active = active_homebrew_packs(packs)
    replace = [pack for pack in active if pack.mode == "replace"]
    if replace:
        return replace[0].title if len(replace) == 1 else "your homebrew packs"
    return "Progression + homebrew" if active else "Progression"


def annotate_homebrew(result: "ScanResult", removed: dict[str, str], packs: list[HomebrewPack] | None) -> "ScanResult":
    result.homebrew_removed = dict(removed)
    result.homebrew_titles = {pack.collection_id: pack.title for pack in packs or []}
    result.pack_name = homebrew_pack_name(packs)
    return result


def effective_pack_changes(
    old_progression: dict[str, WorkshopItem],
    new_progression: dict[str, WorkshopItem],
    old_packs: list[HomebrewPack] | None,
    new_packs: list[HomebrewPack] | None,
) -> tuple[list[WorkshopItem], list[WorkshopItem], dict[str, str]]:
    """What actually changes in your mod list, and why: (added, removed, source) where source maps each
    item ID to "progression" or the homebrew collection whose change caused it."""
    old_list, _ = compose_pack(old_progression, old_packs)
    new_list, _ = compose_pack(new_progression, new_packs)
    added, removed = pack_changes(old_list, new_list)
    old_by_id = {pack.collection_id: pack for pack in old_packs or []}
    new_by_id = {pack.collection_id: pack for pack in new_packs or []}

    def in_pack(pack: HomebrewPack | None, item_id: str) -> bool:
        if pack is None or not pack.enabled:
            return False
        item = pack.items.get(item_id)
        return item is not None and not item.deleted

    def source(item_id: str) -> str:
        for collection_id in [*new_by_id, *(key for key in old_by_id if key not in new_by_id)]:
            old, new = old_by_id.get(collection_id), new_by_id.get(collection_id)
            mode_changed = old is not None and new is not None and (old.mode != new.mode or old.enabled != new.enabled)
            if in_pack(old, item_id) != in_pack(new, item_id) or (mode_changed and (in_pack(old, item_id) or in_pack(new, item_id))):
                return collection_id
        for collection_id, new in new_by_id.items():
            old = old_by_id.get(collection_id)
            if new.mode == "replace" and (old is None or old.mode != "replace" or old.enabled != new.enabled):
                return collection_id
        for collection_id, old in old_by_id.items():
            new = new_by_id.get(collection_id)
            if old.mode == "replace" and old.enabled and (new is None or new.mode != "replace" or not new.enabled):
                return collection_id
        return "progression"

    sources = {item.item_id: source(item.item_id) for item in (*added, *removed)}
    return added, removed, sources


def pack_changes(
    old: dict[str, WorkshopItem],
    new: dict[str, WorkshopItem],
) -> tuple[list[WorkshopItem], list[WorkshopItem]]:
    """Return (added, removed) pack entries. Entries Steam reports as deleted count as not in the pack."""
    old_live = {item_id: item for item_id, item in old.items() if not item.deleted}
    new_live = {item_id: item for item_id, item in new.items() if not item.deleted}

    def sort_key(item: WorkshopItem) -> tuple[str, str]:
        return ((item.title or "").casefold() or "~", item.item_id)

    added = sorted((item for item_id, item in new_live.items() if item_id not in old_live), key=sort_key)
    removed = sorted((item for item_id, item in old_live.items() if item_id not in new_live), key=sort_key)
    return added, removed


# ---------------------------------------------------------------------------
# RimWorld-style theme. Colours are sampled from RimWorld's own windows: a navy
# window, slate buttons with a thin grey edge and small rounded corners, dark
# text fields that light up cyan when focused, and a thin gold scroll thumb.
# Rounded shapes are drawn into small anti-aliased PNG images at startup and
# stretched by ttk. The logo and shared glyphs ship at their display sizes.
# ---------------------------------------------------------------------------
UI_FONT = "Arial" if sys.platform == "win32" else ("Helvetica" if sys.platform == "darwin" else "DejaVu Sans")


class Rim:
    BG = "#141f2f"             # window background
    PANEL = "#101926"          # list and details panels
    PANEL_EDGE = "#323c48"
    PANEL_HEADER = "#1b2635"
    ROW_ALT = "#131d2b"
    SELECT = "#2b3f57"
    SELECT_EDGE = "#6d8aa6"
    BUTTON = "#333c45"
    BUTTON_EDGE = "#818389"
    BUTTON_HOVER = "#3e4852"
    BUTTON_HOVER_EDGE = "#b2b8bc"
    BUTTON_PRESSED = "#283038"
    BUTTON_DISABLED = "#232a32"
    BUTTON_DISABLED_EDGE = "#4a5058"
    ACCENT = "#24505a"
    ACCENT_EDGE = "#67b5bf"
    ACCENT_HOVER = "#2c606b"
    FOUND = "#6e5320"
    FOUND_EDGE = "#e0ad55"
    FOUND_HOVER = "#82632a"
    DANGER = "#3a2629"         # Unsubscribe and Delete: slate-red, quieter than the accent
    DANGER_EDGE = "#a35a55"
    DANGER_HOVER = "#4a2d30"
    DANGER_HOVER_EDGE = "#e88b80"
    FIELD = "#282b32"
    FIELD_EDGE = "#545961"
    FOCUS = "#aef4ff"
    SCROLL_TRACK = "#151a23"
    SCROLL_THUMB = "#a17d3e"
    SCROLL_THUMB_HOVER = "#c29a55"
    CYAN = "#33ccd9"
    GOLD = "#f2b35d"
    TEXT = "#ffffff"
    BODY = "#dde2e6"
    MUTED = "#8f979f"
    DIM = "#6a727a"
    TOOLTIP = "#1b2433"
    TOOLTIP_EDGE = "#6a7079"
    LOG = "#0c131d"
    RADIUS = 3


def _hex_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def apply_window_title_bar(window) -> bool:
    """Paint a window's Windows title bar navy with white text, like the rest of the launcher.

    Windows 11 takes the exact caption colour; Windows 10 (build 1809+) gets its dark title bar.
    Other systems, and windows without a title bar, are left alone."""
    if sys.platform != "win32":
        return False
    try:
        if window.wm_overrideredirect():
            return False
        import ctypes
        user32, dwmapi = ctypes.windll.user32, ctypes.windll.dwmapi
        hwnd = user32.GetParent(window.winfo_id()) or window.winfo_id()

        def set_attribute(attribute: int, value: int) -> bool:
            data = ctypes.c_int(value)
            return dwmapi.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(data), ctypes.sizeof(data)) == 0

        def colorref(color: str) -> int:
            r, g, b = _hex_rgb(color)
            return r | (g << 8) | (b << 16)

        # DWMWA_USE_IMMERSIVE_DARK_MODE is 20, or 19 on Windows 10 builds before 20H1.
        dark = set_attribute(20, 1) or set_attribute(19, 1)
        caption = set_attribute(35, colorref(Rim.BG))          # DWMWA_CAPTION_COLOR (Windows 11)
        set_attribute(36, colorref(Rim.TEXT))                  # DWMWA_TEXT_COLOR
        set_attribute(34, colorref(Rim.PANEL_EDGE))            # DWMWA_BORDER_COLOR
        if dark and not caption:
            # Windows 10 repaints the frame only when told it changed. Windows 11 needs no nudge, and a nudge
            # there can undo a position a dialog has just been given.
            user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020)
        return bool(dark or caption)
    except (OSError, AttributeError, ValueError, tk.TclError):
        return False


def png_rgba(width: int, height: int, pixels: list[tuple[int, int, int, int]]) -> bytes:
    """Encode RGBA pixels (row by row) as a PNG without any image library."""
    import struct
    import zlib

    raw = bytearray()
    for y in range(height):
        raw.append(0)
        for r, g, b, a in pixels[y * width:(y + 1) * width]:
            raw += bytes((r, g, b, a))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b"")


class Canvas2D:
    """A tiny anti-aliased rasteriser: rounded boxes, circles and thick lines, composited over transparency."""

    def __init__(self, width: int, height: int) -> None:
        self.width, self.height = width, height
        self.pixels = [(0.0, 0.0, 0.0, 0.0)] * (width * height)

    def _blend(self, index: int, color: tuple[int, int, int], alpha: float) -> None:
        if alpha <= 0:
            return
        r, g, b, a = self.pixels[index]
        out = alpha + a * (1 - alpha)
        if out <= 0:
            return
        mix = [(color[c] * alpha + (r, g, b)[c] * a * (1 - alpha)) / out for c in range(3)]
        self.pixels[index] = (mix[0], mix[1], mix[2], out)

    def _shape(self, distance, color: str, opacity: float = 1.0) -> None:
        rgb = _hex_rgb(color)
        for y in range(self.height):
            for x in range(self.width):
                coverage = max(0.0, min(1.0, 0.5 - distance(x + 0.5, y + 0.5)))
                if coverage:
                    self._blend(y * self.width + x, rgb, coverage * opacity)

    def rounded_rect(self, x0: float, y0: float, x1: float, y1: float, radius: float, fill: str,
                     edge: str | None = None, edge_width: float = 1.0, opacity: float = 1.0) -> None:
        cx, cy, hw, hh = (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2, (y1 - y0) / 2

        def distance(px: float, py: float, inset: float = 0.0) -> float:
            r = max(0.0, radius - inset)
            qx = abs(px - cx) - (hw - inset - r)
            qy = abs(py - cy) - (hh - inset - r)
            outside = ((max(qx, 0.0) ** 2 + max(qy, 0.0) ** 2) ** 0.5)
            return outside + min(max(qx, qy), 0.0) - r

        if edge:
            self._shape(distance, edge, opacity)
            self._shape(lambda px, py: distance(px, py, edge_width), fill, opacity)
        else:
            self._shape(distance, fill, opacity)

    def circle(self, cx: float, cy: float, radius: float, fill: str, edge: str | None = None, edge_width: float = 1.0) -> None:
        def distance(px: float, py: float, inset: float = 0.0) -> float:
            return ((px - cx) ** 2 + (py - cy) ** 2) ** 0.5 - (radius - inset)

        if edge:
            self._shape(distance, edge)
            self._shape(lambda px, py: distance(px, py, edge_width), fill)
        else:
            self._shape(distance, fill)

    def line(self, points: list[tuple[float, float]], width: float, color: str) -> None:
        segments = list(zip(points, points[1:]))

        def distance(px: float, py: float) -> float:
            best = 1e9
            for (ax, ay), (bx, by) in segments:
                dx, dy = bx - ax, by - ay
                length = dx * dx + dy * dy
                t = 0.0 if not length else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length))
                best = min(best, ((px - ax - t * dx) ** 2 + (py - ay - t * dy) ** 2) ** 0.5)
            return best - width / 2

        self._shape(distance, color)

    def photo(self, master) -> tk.PhotoImage:
        pixels = [(round(r), round(g), round(b), round(a * 255)) for r, g, b, a in self.pixels]
        data = base64.b64encode(png_rgba(self.width, self.height, pixels)).decode("ascii")
        return tk.PhotoImage(master=master, data=data, format="png")


def ui_glyph(widget, name: str) -> tk.PhotoImage:
    # A Tk image belongs to one interpreter. Rows, filter chips and legends share it.
    root = widget._root()
    images = root.__dict__.setdefault("_glyph_images", {})
    if name not in images:
        images[name] = tk.PhotoImage(master=root, file=str(asset_path(f"assets/{name}.png")))
    return images[name]


def rim_box_image(master, fill: str, edge: str | None, *, size: int = 16, radius: float = Rim.RADIUS,
                  edge_width: float = 1.0) -> tk.PhotoImage:
    """A small rounded box for nine-slice stretching."""
    canvas = Canvas2D(size, size)
    canvas.rounded_rect(0, 0, size, size, radius, fill, edge, edge_width)
    return canvas.photo(master)


def stretch_skin(master, source, width: int, height: int) -> tk.PhotoImage:
    """Extend the uniform middle row and column in Tk, preserving the corner pixels."""
    sw, sh = source.width(), source.height()
    def spans(src, dst):
        if src == dst:
            return [(0, src, 0, dst)]
        cap = min(src // 2, dst // 2)
        return [(0, cap, 0, cap), (src // 2, src // 2 + 1, cap, dst - cap),
                (src - cap, src, dst - cap, dst)]
    image = tk.PhotoImage(master=master, width=width, height=height)
    for x0, x1, left, right in spans(sw, width):
        for y0, y1, top, bottom in spans(sh, height):
            if right > left and bottom > top:
                image.tk.call(image, "copy", source, "-from", x0, y0, x1, y1, "-to", left, top, right, bottom)
    return image


def rim_shape_image(master, width: int, height: int, fill: str, edge: str | None = None, *,
                    radius: float = Rim.RADIUS, edge_width: float = 1.0) -> tk.PhotoImage:
    """Cache each control's backgrounds at its current size and share the corner skins."""
    owner = master.winfo_toplevel()
    if getattr(master, "_rim_size", None) != (width, height):
        master._rim_size = (width, height)
        master._rim_shape_images = {}
    cache = master._rim_shape_images
    key = (fill, edge, radius, edge_width)
    image = cache.get(key)
    if image is None:
        skins = owner.__dict__.setdefault("_rim_box_skins", {})
        if key not in skins:
            skins[key] = rim_box_image(owner, fill, edge, radius=radius, edge_width=edge_width)
        image = stretch_skin(owner, skins[key], max(1, width), max(1, height))
        cache[key] = image
    return image


def spinner_frames(master, *, size: int = 18, color: str = Rim.TEXT, background: str = Rim.BUTTON, count: int = 12) -> list:
    """Draw a ring of fading dots as PhotoImage frames, blended onto the button background."""
    import math

    fg, bg = _hex_rgb(color), _hex_rgb(background)
    dots, ring, dot_radius = 8, size * 0.34, size * 0.11
    centre = (size - 1) / 2
    # All frames use the same dot positions. Only their brightness changes.
    coverage = [[] for _ in range(size * size)]
    for dot in range(dots):
        angle = 2 * math.pi * dot / dots - math.pi / 2
        cx, cy = centre + ring * math.cos(angle), centre + ring * math.sin(angle)
        for y in range(max(0, int(cy - dot_radius - 1)), min(size, math.ceil(cy + dot_radius + 1))):
            for x in range(max(0, int(cx - dot_radius - 1)), min(size, math.ceil(cx + dot_radius + 1))):
                alpha = min(1.0, dot_radius + 0.5 - math.hypot(x - cx, y - cy))
                if alpha > 0:
                    coverage[y * size + x].append((dot, alpha))
    frames = []
    for frame in range(count):
        head = frame * dots / count
        strength = [1 - 0.8 * ((head - dot) % dots) / dots for dot in range(dots)]
        pixels = bytearray(bytes(bg) * (size * size))
        for index, contributions in enumerate(coverage):
            if contributions:
                blend = max(alpha * strength[dot] for dot, alpha in contributions)
                pixels[3*index:3*index+3] = bytes(round(b + (f - b) * blend) for b, f in zip(bg, fg))
        ppm = f"P6\n{size} {size}\n255\n".encode("ascii") + pixels
        frames.append(tk.PhotoImage(master=master, data=ppm, format="PPM"))
    return frames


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
    line = f"{_dt.datetime.now().astimezone().isoformat(timespec='seconds')}  {message}\n"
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
    }:
        value = payload.get(key)
        if value:
            settings[key] = str(value)
    settings["exclude_cosmetics"] = payload.get("exclude_cosmetics") is True
    settings["excluded_dlcs"] = sorted(normalize_excluded_dlcs(payload.get("excluded_dlcs", [])))
    settings["auto_update_on_launch"] = payload.get("auto_update_on_launch") is True
    settings["check_pack_on_launch"] = payload.get("check_pack_on_launch") is not False
    settings["details_side"] = "left" if payload.get("details_side") == "left" else "right"
    panel = payload.get("details_panel")
    settings["details_panel"] = panel if panel in ("auto", "open", "closed") else "auto"
    action = payload.get("missing_mods_action")
    settings["missing_mods_action"] = action if action in MISSING_MOD_ACTIONS else "ask"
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
        raise ValueError(f"{path.name} isn't a readable RimWorld save ({exc}).") from exc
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
    loaded_dlcs = set(existing_ludeon_active_mods(result.mods_config_path)) - set(result.excluded_dlcs)
    return SaveListPlan(
        targets, turn_on, turn_off, overridden, len(wanted), to_subscribe, not_found, dlc_skipped,
        dlc_added=[name for package, name in DLC_PACKAGES.items() if package in save_dlcs and package in result.excluded_dlcs],
        dlc_unused=[name for package, name in DLC_PACKAGES.items() if package in loaded_dlcs and package not in save_dlcs],
    )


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
        if len(list(elem)):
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
    if not about_path.exists():
        return None
    try:
        root = ET.parse(about_path).getroot()
    except ET.ParseError:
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


def load_local_metadata_cache() -> dict[str, dict]:
    global _local_metadata_cache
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
    if not _local_metadata_cache_dirty:
        return
    LOCAL_METADATA_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    LOCAL_METADATA_CACHE_PATH.write_text(
        json.dumps({"entries": load_local_metadata_cache()}, indent=2),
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
                    folder_snapshot: set | None = None) -> tuple[set[str], dict[str, str], dict[str, Path]]:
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
        folder_snapshot.update((str(root_path), child.name) for child in children)
    for child in children:
        if child.name.startswith("."):
            continue
        if not child.name.isdigit() and not include_custom:
            continue
        metadata = cached_mod_metadata(child, child.name)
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
            raise RuntimeError(f"Duplicate local mod package in {item_paths[item_id]} and {child}")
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
    def version_key(value):
        match = re.match(r"v?(\d+)\.(\d+)", value)
        return tuple(map(int, match.groups())) if match else (0, 0)
    target = version_key(game_version)
    candidates = [(version_key(version), deps) for version, deps in metadata.dependencies_by_version if version_key(version) <= target]
    selected = max(candidates, key=lambda item: item[0])[1] if candidates else ()
    return set(metadata.dependencies) | set(selected)


def dlc_excluded_mods(required: dict[str, WorkshopItem], item_paths: dict[str, Path],
                      excluded_dlcs: set[str], game_version: str,
                      mod_roots: tuple[Path, Path]) -> dict[str, tuple[str, ...]]:
    if not excluded_dlcs:
        return {}
    # Remember previously read requirements when a mod is currently absent.
    # Unknown first-time downloads are checked on the mandatory post-download scan.
    remembered = {}
    roots = {path.resolve() for path in mod_roots}
    parent_matches: dict[Path, bool] = {}
    for path_text, entry in load_local_metadata_cache().items():
        path = Path(path_text)
        if len(path.parents) < 3:
            continue
        item_id = path.parents[1].name
        record = entry.get("metadata") if isinstance(entry, dict) else None
        if item_id not in required or not isinstance(record, dict):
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
    corrections_by_id = {item_id: (package, dlc) for package, (item_id, dlc) in DLC_REQUIREMENT_CORRECTIONS.items()}
    item_packages = {}
    graph: dict[str, set[str]] = {}
    for item_id in set(required) | set(item_paths):
        path = item_paths.get(item_id)
        metadata = cached_mod_metadata(path, item_id) if path is not None else None
        if metadata is None:
            metadata = remembered.get(item_id, (0, None))[1]
        correction = corrections_by_id.get(item_id)
        package = metadata.package_id if metadata else correction[0] if correction else "workshop." + item_id
        item_packages[item_id] = package
        deps = dependencies_for_version(metadata, game_version) if metadata else set()
        if package in DLC_REQUIREMENT_CORRECTIONS:
            deps.add(DLC_REQUIREMENT_CORRECTIONS[package][1])
        if correction:
            deps.add(correction[1])
        graph.setdefault(package, set()).update(deps)
    reasons = {dlc: {dlc} for dlc in excluded_dlcs}
    changed = True
    while changed:
        changed = False
        for package, deps in graph.items():
            inherited = reasons.get(package, set()) | set().union(*(reasons.get(dependency, set()) for dependency in deps))
            if inherited and inherited != reasons.get(package):
                reasons[package] = inherited
                changed = True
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
    roots = {root.resolve() for root in mod_roots}
    remembered = {}
    pending = set(required) - (ready_ids & package_ids.keys()) - always_enabled - disabled
    for path_text, entry in load_local_metadata_cache().items():
        if not pending:
            break
        path = Path(path_text)
        if len(path.parents) < 3:
            continue
        item_id = path.parents[1].name
        metadata = entry.get("metadata", {}) if isinstance(entry, dict) else {}
        if item_id in pending and metadata and metadata.get("package_id") and path.parents[2].resolve() in roots:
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
    local_ids, local_package_ids, local_paths = scan_mod_folder(local_mods_path, include_custom=True, preview_metadata=preview_metadata, folder_snapshot=folder_names)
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
    dlc_exclusions = dlc_excluded_mods(required, item_paths, excluded_dlcs, game_version, (workshop_path, local_mods_path))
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
    required_ids = set(required)
    required_order = list(required)
    broken_ids = broken_steam_subscriptions(workshop_path, installed_ids)
    return ScanResult(
        required=required,
        required_order=required_order,
        installed_ids=installed_ids,
        installed_package_ids=package_ids,
        item_paths=item_paths,
        local_steamcmd_ids={item_id for item_id in local_ids if item_id.isdigit()},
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
    )


def timestamp() -> str:
    return _dt.datetime.now().strftime("%Y%m%d_%H%M%S")


def backup_file(path: Path) -> Path | None:
    if not path.exists():
        return None
    backup = path.with_suffix(path.suffix + f".progressor_backup_{timestamp()}")
    shutil.copy2(path, backup)
    return backup


def rimworld_game_root_from_mods_path(local_mods_path: Path) -> Path:
    parent = local_mods_path.parent
    if parent.name == "Resources" and parent.parent.name == "Contents" and parent.parent.parent.suffix.lower() == ".app":
        return parent.parent.parent
    return parent


STEAM_UGC_ARG = "--steam-ugc"
STEAM_RESULT_OK = 1
STEAM_DOWNLOAD_WAIT_SECONDS = 600
STEAM_CALLBACK_SUBSCRIBE = 1313    # RemoteStorageSubscribePublishedFileResult_t
STEAM_CALLBACK_UNSUBSCRIBE = 1315  # RemoteStorageUnsubscribePublishedFileResult_t


def steam_api_library_candidates(game_root: Path) -> list[Path]:
    """RimWorld ships Valve's Steam library. Subscribing borrows it, so the launcher needs no Steam login."""
    if sys.platform == "darwin":
        contents = game_root / "Contents"
        fixed = [
            contents / "PlugIns" / "steam_api.bundle" / "Contents" / "MacOS" / "libsteam_api.dylib",
            contents / "Frameworks" / "libsteam_api.dylib",
            contents / "PlugIns" / "libsteam_api.dylib",
        ]
        patterns = [(contents, "**/libsteam_api.dylib")]
    elif sys.platform == "linux":
        data = game_root / "RimWorldLinux_Data" / "Plugins"
        fixed = [data / "libsteam_api.so", data / "x86_64" / "libsteam_api.so"]
        patterns = [(game_root, "*_Data/Plugins/**/libsteam_api.so")]
    else:
        data = game_root / "RimWorldWin64_Data" / "Plugins"
        fixed = [data / "x86_64" / "steam_api64.dll", data / "steam_api64.dll", game_root / "steam_api64.dll"]
        patterns = [(game_root, "*_Data/Plugins/**/steam_api64.dll")]
    found = [path for path in fixed if path.is_file()]
    for base, pattern in patterns:
        try:
            found.extend(path for path in sorted(base.glob(pattern)) if path.is_file() and path not in found)
        except OSError:
            pass
    return found


def steam_init_error_message(code: int, detail: str) -> str:
    if code == 2:
        return "Steam isn't running. Open Steam, sign in, and try again."
    if code == 3:
        return "Your Steam app is too old for RimWorld's Steam library. Update Steam and try again."
    detail = f" ({detail})" if detail else ""
    return f"Steam didn't respond{detail}. Make sure Steam is open and signed in to the account that owns RimWorld."


def steam_ugc_call(library: Path, action: str, item_ids: list[int], *, timeout: float = 30.0) -> dict:
    """Run inside the helper process: talk to the signed-in Steam app as RimWorld (app 294100)."""
    import ctypes

    lib = ctypes.CDLL(str(library))

    def function(name: str, restype, *argtypes):
        try:
            found = getattr(lib, name)
        except AttributeError:
            return None
        found.restype = restype
        found.argtypes = list(argtypes)
        return found

    def accessor(prefix: str, newest: int, oldest: int):
        for version in range(newest, oldest - 1, -1):
            found = function(f"{prefix}{version:03d}", ctypes.c_void_p)
            if found is not None:
                pointer = found()
                if pointer:
                    return pointer
        return None

    init_flat = function("SteamAPI_InitFlat", ctypes.c_int, ctypes.c_char_p)
    if init_flat is not None:
        message = ctypes.create_string_buffer(1024)
        code = init_flat(message)
        if code != 0:
            raise RuntimeError(steam_init_error_message(code, message.value.decode("utf-8", "replace")))
    else:
        init = function("SteamAPI_Init", ctypes.c_bool)
        if init is None or not init():
            raise RuntimeError(steam_init_error_message(0, ""))
    shutdown = function("SteamAPI_Shutdown", None)
    try:
        run_callbacks = function("SteamAPI_RunCallbacks", None) or (lambda: None)
        ugc = accessor("SteamAPI_SteamUGC_v", 40, 10)
        utils = accessor("SteamAPI_SteamUtils_v", 20, 5)
        if not ugc or not utils:
            raise RuntimeError("RimWorld's Steam library doesn't offer Workshop subscriptions.")
        get_state = function("SteamAPI_ISteamUGC_GetItemState", ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint64)
        report: dict = {"results": {}}
        friends = accessor("SteamAPI_SteamFriends_v", 25, 10)
        persona = function("SteamAPI_ISteamFriends_GetPersonaName", ctypes.c_char_p, ctypes.c_void_p)
        if friends and persona is not None:
            name = persona(friends)
            report["user"] = name.decode("utf-8", "replace") if name else ""
        if action == "state":
            for item_id in item_ids:
                report["results"][str(item_id)] = {"state": int(get_state(ugc, item_id)) if get_state else 0}
            return report
        if action not in {"subscribe", "unsubscribe", "redownload"}:
            raise RuntimeError(f"Unknown Steam action {action}.")
        # redownload subscribes and then asks Steam to download now, for a mod Steam wrongly thinks it has.
        download = function("SteamAPI_ISteamUGC_DownloadItem", ctypes.c_bool, ctypes.c_void_p, ctypes.c_uint64, ctypes.c_bool) \
            if action == "redownload" else None
        start = function(
            "SteamAPI_ISteamUGC_UnsubscribeItem" if action == "unsubscribe" else "SteamAPI_ISteamUGC_SubscribeItem",
            ctypes.c_uint64, ctypes.c_void_p, ctypes.c_uint64,
        )
        completed = function("SteamAPI_ISteamUtils_IsAPICallCompleted", ctypes.c_bool, ctypes.c_void_p, ctypes.c_uint64, ctypes.POINTER(ctypes.c_bool))
        fetch = function("SteamAPI_ISteamUtils_GetAPICallResult", ctypes.c_bool, ctypes.c_void_p, ctypes.c_uint64,
                         ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_bool))
        if start is None or completed is None or fetch is None:
            raise RuntimeError("RimWorld's Steam library doesn't offer Workshop subscriptions.")

        class CallResult(ctypes.Structure):
            _pack_ = 8 if sys.platform == "win32" else 4
            _fields_ = [("result", ctypes.c_int), ("file_id", ctypes.c_uint64)]

        callback_id = STEAM_CALLBACK_UNSUBSCRIBE if action == "unsubscribe" else STEAM_CALLBACK_SUBSCRIBE
        pending = {}
        for item_id in item_ids:
            handle = start(ugc, item_id)
            if handle:
                pending[item_id] = handle
            else:
                report["results"][str(item_id)] = {"result": 0, "error": "Steam refused the request."}
        deadline = time.monotonic() + timeout
        while pending and time.monotonic() < deadline:
            run_callbacks()
            for item_id, handle in list(pending.items()):
                failed = ctypes.c_bool(False)
                if not completed(utils, handle, ctypes.byref(failed)):
                    continue
                answer = CallResult()
                ok = fetch(utils, handle, ctypes.byref(answer), ctypes.sizeof(answer), callback_id, ctypes.byref(failed))
                entry = {"result": int(answer.result) if ok and not failed.value else 0}
                if download is not None and entry["result"] == STEAM_RESULT_OK:
                    entry["download"] = bool(download(ugc, item_id, True))
                if get_state:
                    entry["state"] = int(get_state(ugc, item_id))
                report["results"][str(item_id)] = entry
                del pending[item_id]
            time.sleep(0.05)
        for item_id in pending:
            report["results"][str(item_id)] = {"result": 0, "error": "Steam didn't answer in time."}
        return report
    finally:
        if shutdown is not None:
            shutdown()


def remove_mod_folder(folder: Path) -> None:
    """Delete a mod folder for good, clearing read-only flags that Windows copies often carry.
    Files that vanish meanwhile (Steam removing the same mod) count as deleted."""
    def retry_writable(function, path, error) -> None:
        error = error[1] if isinstance(error, tuple) else error
        if isinstance(error, FileNotFoundError):
            return
        try:
            os.chmod(path, stat.S_IWRITE)
            function(path)
        except FileNotFoundError:
            pass

    for attempt in range(3):
        try:
            if sys.version_info >= (3, 12):
                shutil.rmtree(folder, onexc=retry_writable)
            else:
                shutil.rmtree(folder, onerror=retry_writable)
            return
        except FileNotFoundError:
            return
        except OSError:
            # Windows keeps a folder whose files are still being deleted for a moment.
            if attempt == 2 or not folder.exists():
                if folder.exists():
                    raise
                return
            time.sleep(0.5)


def folder_has_files(folder: Path) -> bool:
    """True once any file sits anywhere under the folder. After an unsubscribe Steam can rebuild a
    mod's folder tree with no files in it; that empty shell is not an installed mod."""
    try:
        for _root, _dirs, files in os.walk(folder):
            if files:
                return True
    except OSError:
        return True
    return False


# How long to let Steam remove a mod it was just asked to unsubscribe, before deleting it ourselves.
STEAM_REMOVAL_WAIT_SECONDS = 20.0


def remove_unsubscribed_mod(folders: list[Path], workshop_root: Path | None, unsubscribed: bool,
                            *, wait: float | None = None, on_wait=None) -> str:
    """Delete a mod's folders after Unsubscribe and Delete. Returns who removed the Workshop copy:
    "steam", "launcher", or "" when there was none.

    Steam removes the Workshop copy of a mod you unsubscribe from by itself, and keeps a record of what
    it has installed. Deleting that folder before Steam does leaves the record behind: Steam then
    rebuilds the mod's empty folder tree, and won't download the files again if you resubscribe. So
    after an unsubscribe the launcher gives Steam a moment, and only deletes the Workshop copy itself
    if Steam hasn't. SteamCMD copies in the Mods folder are the launcher's own and go straight away."""
    wait = STEAM_REMOVAL_WAIT_SECONDS if wait is None else wait
    root = None
    if workshop_root is not None:
        try:
            root = workshop_root.resolve()
        except OSError:
            root = workshop_root
    workshop: list[Path] = []
    for folder in folders:
        try:
            in_workshop = root is not None and folder.resolve().parent == root
        except OSError:
            in_workshop = False
        if in_workshop:
            workshop.append(folder)
        else:
            remove_mod_folder(folder)
    if not workshop:
        return ""

    def steam_done() -> bool:
        return all(not folder.exists() or not folder_has_files(folder) for folder in workshop)

    removed_by = "steam"
    if unsubscribed and wait > 0 and not steam_done():
        if on_wait is not None:
            on_wait()
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline and not steam_done():
            time.sleep(0.5)
    if not unsubscribed or not steam_done():
        removed_by = "launcher"
    for folder in workshop:
        if folder.exists():
            remove_mod_folder(folder)  # Steam's empty leftovers, or the files if Steam didn't get to them.
    return removed_by


def removal_summary(name: str, unsubscribed: bool, removed_by: str, account: str = "") -> str:
    """The activity log line for Unsubscribe and Delete, saying who removed the Workshop files."""
    if not unsubscribed:
        return f"Deleted {name}."
    if removed_by == "steam":
        return f"Unsubscribed{account} from {name}. Steam removed its files."
    if removed_by == "launcher":
        return (f"Unsubscribed{account} from {name}. Steam hadn't removed its files after "
                f"{STEAM_REMOVAL_WAIT_SECONDS:g} seconds, so the launcher deleted them.")
    return f"Unsubscribed{account} and deleted {name}."


def run_steam_ugc_helper(arguments: list[str]) -> int:
    """Entry point for `--steam-ugc <library> <action> <ids> <output.json>`."""
    report: dict = {"ok": False, "results": {}, "error": ""}
    output = Path(arguments[3]) if len(arguments) >= 4 else None
    try:
        if output is None:
            raise RuntimeError("Missing helper arguments.")
        item_ids = [int(value) for value in arguments[2].split(",") if value.strip().isdigit()]
        report.update(steam_ugc_call(Path(arguments[0]), arguments[1], item_ids))
        report["ok"] = True
    except Exception as exc:  # Report every failure to the launcher instead of crashing silently.
        report["error"] = str(exc) or exc.__class__.__name__
    if output is not None:
        output.write_text(json.dumps(report), encoding="utf-8")
    return 0 if report["ok"] else 1


def steam_ugc_request(game_root: Path, action: str, item_ids: list[str], *, timeout: float = 90.0) -> dict:
    """Run one Steam Workshop request in a short-lived helper process.

    The helper identifies itself to Steam as RimWorld for a moment. Keeping that out of the
    launcher's own process means Steam never thinks RimWorld is still running at Play Now.
    """
    libraries = steam_api_library_candidates(game_root)
    if not libraries:
        raise RuntimeError(
            f"Couldn't find RimWorld's Steam library in {game_root}. Check the Local Mods folder in Settings > File Locations."
        )
    numeric = [item_id for item_id in item_ids if item_id.isdigit()]
    if not numeric:
        raise RuntimeError("Only Steam Workshop mods can be subscribed to.")
    handle, output_name = tempfile.mkstemp(prefix="steam_ugc_", suffix=".json", dir=str(app_data_dir()))
    os.close(handle)
    output = Path(output_name)
    command = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, str(Path(__file__).resolve())]
    command += [STEAM_UGC_ARG, str(libraries[0]), action, ",".join(numeric), str(output)]
    env = dict(os.environ, SteamAppId=APP_ID, SteamGameId=APP_ID, PYINSTALLER_RESET_ENVIRONMENT="1")
    try:
        subprocess.run(
            command, env=env, cwd=str(app_data_dir()), timeout=timeout,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
            **({"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}),
        )
        try:
            report = json.loads(output.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raise RuntimeError("Steam's helper stopped before it answered. Make sure Steam is open and try again.")
    except subprocess.TimeoutExpired:
        raise RuntimeError("Steam didn't answer in time. Make sure Steam is open and try again.")
    finally:
        try:
            output.unlink()
        except OSError:
            pass
    if not report.get("ok"):
        raise RuntimeError(report.get("error") or "Steam couldn't complete the request.")
    return report


def registered_workshop_ids(workshop_path: Path) -> set[str]:
    manifest_path = workshop_path.parents[1] / f"appworkshop_{APP_ID}.acf"
    if not manifest_path.exists():
        return set()
    try:
        text = manifest_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return set()
    return set(re.findall(r'^\s*"(\d{7,})"\s*$', text, re.MULTILINE))


def steamcmd_acf_path(steamcmd_root: Path) -> Path:
    return steamcmd_root / "steamapps" / "workshop" / f"appworkshop_{APP_ID}.acf"


def read_workshop_manifest(manifest_path: Path) -> dict:
    """Steam's appworkshop_294100.acf as nested dicts (its AppWorkshop section), or {} when unreadable."""
    if not manifest_path.exists():
        return {}
    try:
        text = manifest_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return {}
    tokens = re.findall(r'"(?:\\.|[^"\\])*"|[{}]', text)
    def read_map(index: int) -> tuple[dict, int]:
        result = {}
        while index < len(tokens) and tokens[index] != "}":
            key = tokens[index]
            if not key.startswith('"') or index + 1 >= len(tokens):
                raise ValueError("Invalid Workshop manifest")
            index += 1
            if tokens[index] == "{":
                value, index = read_map(index + 1)
            elif tokens[index].startswith('"'):
                value = tokens[index][1:-1]
                index += 1
            else:
                raise ValueError("Invalid Workshop value")
            result[key[1:-1]] = value
        return result, index + 1
    try:
        document, _ = read_map(0)
        section = document.get("AppWorkshop", document)
        return section if isinstance(section, dict) else {}
    except (ValueError, AttributeError, KeyError, TypeError):
        return {}


def parse_workshop_update_times(manifest_path: Path) -> dict[str, int]:
    # Only installed records certify file content. WorkshopItemDetails is a
    # metadata cache and can describe a newer version that has not downloaded.
    installed = read_workshop_manifest(manifest_path).get("WorkshopItemsInstalled", {})
    if not isinstance(installed, dict):
        return {}
    return {
        str(item_id): int(record["timeupdated"])
        for item_id, record in installed.items()
        if str(item_id).isdigit() and isinstance(record, dict) and str(record.get("timeupdated", "")).isdigit()
    }


def steam_workshop_records(workshop_path: Path) -> tuple[set[str], set[str]]:
    """(mods Steam lists as installed, mods Steam lists as subscribed) from the Steam client's manifest."""
    manifest = read_workshop_manifest(steam_client_acf_path(workshop_path))
    installed = manifest.get("WorkshopItemsInstalled", {})
    details = manifest.get("WorkshopItemDetails", {})
    installed_ids = {str(key) for key in installed if str(key).isdigit()} if isinstance(installed, dict) else set()
    subscribed_ids = {str(key) for key, record in details.items()
                      if str(key).isdigit() and isinstance(record, dict) and str(record.get("subscribedby", "")).strip("0 ")
                      } if isinstance(details, dict) else set()
    return installed_ids, subscribed_ids


def broken_steam_subscriptions(workshop_path: Path, installed_ids: set[str]) -> set[str]:
    """Mods you're subscribed to that Steam lists as installed, but whose Workshop folder has no files.
    Steam won't download them again by itself; unsubscribing and subscribing again fixes them."""
    try:
        steam_installed, subscribed = steam_workshop_records(workshop_path)
    except (OSError, IndexError):
        return set()
    broken = set()
    for item_id in (steam_installed & subscribed) - set(installed_ids):
        folder = workshop_path / item_id
        if not folder.is_dir() or not folder_has_files(folder):
            broken.add(item_id)
    return broken


_WORKSHOP_TITLE_CACHE: dict[str, str] = {}


def workshop_titles(item_ids) -> dict[str, str]:
    """Steam titles for a few Workshop mods the launcher has no files for, remembered for the session."""
    wanted = [item_id for item_id in item_ids if item_id not in _WORKSHOP_TITLE_CACHE]
    if wanted:
        try:
            titles, _deleted, _checked, _apps = fetch_workshop_details(wanted)
        except Exception:  # Display only: a number is fine offline.
            titles = {}
        for item_id in wanted:
            _WORKSHOP_TITLE_CACHE[item_id] = titles.get(item_id, "")
    return {item_id: _WORKSHOP_TITLE_CACHE.get(item_id, "") for item_id in item_ids}


STEAM_RESUBSCRIBE_WAIT_SECONDS = 30.0


def resubscribe_steam_mods(game_root: Path, item_ids: list[str], workshop_path: Path, progress, name=lambda item_id: item_id,
                           *, wait: float | None = None) -> tuple[list[str], dict[str, str], str]:
    """Fix mods Steam lists as installed but left without files: unsubscribe, give Steam a moment to drop
    its record, clear the empty folder, then subscribe again and ask Steam to download straight away.
    Returns (re-subscribed IDs, failures by ID, " as <account>" or "")."""
    wait = STEAM_RESUBSCRIBE_WAIT_SECONDS if wait is None else wait
    failed: dict[str, str] = {}
    report = steam_ugc_request(game_root, "unsubscribe", item_ids)
    account = f" as {report['user']}" if report.get("user") else ""
    results = report.get("results", {})
    unsubscribed = [item_id for item_id in item_ids if results.get(item_id, {}).get("result") == STEAM_RESULT_OK]
    for item_id in item_ids:
        if item_id not in unsubscribed:
            entry = results.get(item_id, {})
            failed[item_id] = "Steam couldn't unsubscribe: " + (entry.get("error") or f"Steam result {entry.get('result', 0)}")
    if not unsubscribed:
        return [], failed, account
    progress(f"Unsubscribed{account} from {len(unsubscribed)} mod{'s' if len(unsubscribed) != 1 else ''} to re-subscribe. "
             "Waiting for Steam to let go of its old copy…")
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        steam_installed, _subscribed = steam_workshop_records(workshop_path)
        if not steam_installed & set(unsubscribed):
            break
        time.sleep(1)
    else:
        if wait > 0:
            progress("Steam still lists the old copy as installed. Subscribing again anyway and asking Steam to download now.")
    for item_id in unsubscribed:
        folder = workshop_path / item_id
        try:
            if folder.is_dir() and not folder_has_files(folder):
                remove_mod_folder(folder)  # Steam's empty folder tree.
        except OSError:
            pass
    report = steam_ugc_request(game_root, "redownload", unsubscribed)
    results = report.get("results", {})
    done = []
    for item_id in unsubscribed:
        entry = results.get(item_id, {})
        if entry.get("result") == STEAM_RESULT_OK:
            done.append(item_id)
            progress(f"Re-subscribed{account} to {name(item_id)} ({item_id}). Steam is downloading it again.")
        else:
            failed[item_id] = "Steam couldn't subscribe again: " + (entry.get("error") or f"Steam result {entry.get('result', 0)}")
    return done, failed, account


def parse_steamcmd_update_times(steamcmd_root: Path) -> dict[str, int]:
    return parse_workshop_update_times(steamcmd_acf_path(steamcmd_root))


def steam_client_acf_path(workshop_path: Path) -> Path:
    return workshop_path.parents[1] / f"appworkshop_{APP_ID}.acf"


def workshop_outdated_ids(
    item_ids: list[str],
    manifest_path: Path,
    remote_times: dict[str, int],
    refresh_untracked: bool = False,
) -> tuple[list[str], list[str]]:
    local_times = parse_workshop_update_times(manifest_path)
    outdated: list[str] = []
    unknown: list[str] = []
    for item_id in item_ids:
        local_time = local_times.get(item_id)
        remote_time = remote_times.get(item_id)
        if remote_time is None:
            unknown.append(item_id)
        elif local_time is None:
            # A Steam subscription's manifest cannot certify a separate local copy.
            if refresh_untracked:
                outdated.append(item_id)
            else:
                unknown.append(item_id)
        elif remote_time > local_time:
            outdated.append(item_id)
    return outdated, unknown


def reuse_current_workshop_copies(result: ScanResult, candidates: list[str], remote_times: dict[str, int], progress) -> list[str]:
    """Back up stale/untracked duplicate locals so RimWorld loads Steam's current copy."""
    installed_times = parse_workshop_update_times(steam_client_acf_path(result.workshop_path))
    eligible = []
    local_root = result.local_mods_path.resolve()
    workshop_root = result.workshop_path.resolve()
    for item_id in candidates:
        if not item_id.isdigit() or item_id not in result.local_steamcmd_ids:
            continue
        remote = remote_times.get(item_id)
        if remote is None or installed_times.get(item_id, -1) < remote:
            continue
        local = result.local_mods_path / item_id
        workshop = result.workshop_path / item_id
        if not local.is_dir() or not workshop.is_dir():
            continue
        # Never move the root, a redirected child or an unrelated folder.
        if local.resolve().parent != local_root or workshop.resolve().parent != workshop_root:
            continue
        local_package = read_package_id(local)
        if not local_package or read_package_id(workshop) != local_package:
            continue
        eligible.append((item_id, local, workshop))
    if not eligible:
        return []
    if rimworld_is_running():
        raise RuntimeError("Close RimWorld before switching duplicate mod copies.")
    repair_root = app_data_dir().resolve() / "repair_backups"
    repair_root.mkdir(parents=True, exist_ok=True)
    backup_root = Path(tempfile.mkdtemp(prefix="duplicate-local-mods-", dir=repair_root)).resolve()
    if backup_root.parent != repair_root:
        raise RuntimeError("Unexpected duplicate-mod backup path.")
    records = []
    reused = []
    for item_id, local, workshop in eligible:
        target = backup_root / item_id
        if local.resolve().parent != local_root or target.resolve().parent != backup_root or target.exists():
            raise RuntimeError(f"Unexpected duplicate-mod move path for {item_id}.")
        progress(f"Using the current Steam Workshop copy of {item_id}; preserving the separate local copy in backup.")
        shutil.move(str(local), str(target))
        records.append({"item_id": item_id, "original_local": str(local), "backup": str(target), "active_workshop": str(workshop), "remote_updated": remote_times[item_id]})
        (backup_root / "restoration.json").write_text(json.dumps(records, indent=2), encoding="utf-8")
        reused.append(item_id)
    progress(f"Reused {len(reused)} already-updated Steam Workshop mod(s), avoiding SteamCMD downloads. Backups: {backup_root}")
    return reused


def path_is_junction_or_link(path: Path) -> bool:
    if path.is_symlink():
        return True
    is_junction = getattr(path, "is_junction", None)
    return bool(is_junction and is_junction())


def download_target_ids(result: ScanResult) -> list[str]:
    seen: set[str] = set()
    targets: list[str] = []
    for item_id in [*result.missing_ids, *result.unregistered_ids]:
        if item_id not in seen:
            seen.add(item_id)
            targets.append(item_id)
    return targets


def prepare_steamcmd_local_download_root(steamcmd_root: Path, local_mods_path: Path, progress) -> Path:
    content_parent = steamcmd_root / "steamapps" / "workshop" / "content"
    downloaded_root = content_parent / APP_ID
    game_root = rimworld_game_root_from_mods_path(local_mods_path)
    if not local_mods_path.is_dir() and not game_root.is_dir():
        # Never build a RimWorld folder tree from scratch (in Program Files that fails with Access is denied).
        raise RuntimeError(
            f"RimWorld wasn't found at {game_root}, so there is no Mods folder to download into. "
            "Check the Local Mods folder in Settings > File Locations."
        )
    local_mods_path.mkdir(parents=True, exist_ok=True)
    content_parent.mkdir(parents=True, exist_ok=True)

    if path_is_junction_or_link(downloaded_root):
        try:
            if not downloaded_root.resolve().samefile(local_mods_path.resolve()):
                raise RuntimeError(
                    f"SteamCMD's {APP_ID} content folder is already linked to {downloaded_root.resolve()}, "
                    f"not the configured Local Mods path {local_mods_path}."
                )
        except OSError:
            raise RuntimeError(f"SteamCMD's {APP_ID} content folder is a link, but its target could not be verified.")
        progress(f"SteamCMD downloads are already linked to: {local_mods_path}")
        return downloaded_root

    if downloaded_root.exists():
        existing_items = [child for child in downloaded_root.iterdir() if child.is_dir() and child.name.isdigit()]
        moved = 0
        for child in existing_items:
            target = local_mods_path / child.name
            if target.exists():
                continue
            shutil.move(str(child), str(target))
            moved += 1
        if moved:
            progress(f"Moved {moved} existing SteamCMD mod folders into RimWorld local Mods.")

        if any(downloaded_root.iterdir()):
            backup = content_parent / f"{APP_ID}.progressor_backup_{timestamp()}"
            shutil.move(str(downloaded_root), str(backup))
            progress(f"Backed up old SteamCMD content folder to: {backup}")
        else:
            downloaded_root.rmdir()

    progress(f"Linking SteamCMD content folder to RimWorld local Mods: {local_mods_path}")
    if sys.platform == "win32":
        completed = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(downloaded_root), str(local_mods_path)],
            cwd=str(content_parent),
            capture_output=True,
            text=True,
            errors="replace",
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if completed.returncode != 0:
            details = (completed.stdout + "\n" + completed.stderr).strip()
            raise RuntimeError(f"Failed to create SteamCMD local-mod junction. {details}")
    else:
        try:
            downloaded_root.symlink_to(local_mods_path.resolve(), target_is_directory=True)
        except OSError as exc:
            raise RuntimeError(f"Failed to create SteamCMD local-mod symlink: {exc}")
    return downloaded_root


def relocate_unregistered_workshop_mods(result: ScanResult, targets: list[str], progress) -> int:
    moved = 0
    target_set = set(targets)
    for item_id in result.unregistered_ids:
        if item_id not in target_set:
            continue
        source = result.workshop_path / item_id
        target = result.local_mods_path / item_id
        if not source.exists() or target.exists():
            continue
        progress(f"Moving non-loadable Workshop folder {item_id} into local Mods...")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source), str(target))
        moved += 1
    if moved:
        progress(f"Moved {moved} Workshop-only folders into RimWorld local Mods.")
    return moved


def unavailable_workshop_message(result: ScanResult, item_ids: list[str]) -> str:
    lines = ["Steam cannot provide the following required mod(s). Setup has stopped before launching:"]
    for item_id in item_ids:
        item = result.required.get(item_id)
        title = item.title if item and item.title else item_id
        lines.append(f"- {title} ({item_id}): {WORKSHOP_URL.format(id=item_id)}")
        if item_id in MERGED_WORKSHOP_ITEMS:
            lines.append(
                "  Aspen is now included in updated ReGrowth 2. Update and enable ReGrowth 2, then scan again. "
                "The launcher will skip the standalone download only after verifying the merged content. "
                "An explicit Always Enabled selection for standalone Aspen must be reset first."
            )
    lines.append(
        "The Workshop item may have been removed, made private, or become inaccessible. "
        "Repeating the same download will not resolve this response. Restore a complete trusted copy "
        "or check the modpack author's replacement instructions. Other missing mods are not automatically skipped."
    )
    lines.append("Use the unavailable-mod review to skip these entries, or select them in the table and choose Disable. Skipping is saved and can be undone.")
    return "\n".join(lines)


class UnavailableWorkshopItems(RuntimeError):
    def __init__(self, result: ScanResult, item_ids: list[str]):
        self.item_ids = item_ids
        super().__init__(unavailable_workshop_message(result, item_ids))


class SetupCancelled(RuntimeError):
    pass


def steamcmd_log_updates(positions: dict[Path, int]) -> list[str]:
    """Read bounded diagnostic updates when Steam buffers its console output."""
    messages = []
    for path, position in list(positions.items()):
        try:
            with path.open("rb") as handle:
                size = handle.seek(0, os.SEEK_END)
                if size < position:
                    position = 0  # Steam rotated or truncated the log.
                handle.seek(max(position, size - 65536))
                data = handle.read()
                positions[path] = handle.tell()
            for line in data.decode("utf-8", errors="replace").splitlines():
                if any(word in line.lower() for word in (
                    "download item", "downloaded", "downloading", "validation",
                    "download rate", "download complete", "failed", "timeout",
                )):
                    messages.append(line)
        except OSError:
            continue
    return messages[-8:]


def steamcmd_output_events(process, heartbeat_seconds: float = 5.0):
    """Drain output without blocking status updates when SteamCMD is quiet."""
    events = queue.Queue(maxsize=256)
    finished = object()
    stopped = threading.Event()

    def deliver(value):
        while not stopped.is_set():
            try:
                events.put(value, timeout=0.2)
                return
            except queue.Full:
                pass

    def read_output():
        try:
            for line in process.stdout:
                deliver(line)
        except Exception as exc:
            deliver(exc)
        finally:
            deliver(finished)

    threading.Thread(target=read_output, daemon=True).start()
    try:
        while True:
            try:
                event = events.get(timeout=heartbeat_seconds)
            except queue.Empty:
                yield None
                continue
            if event is finished:
                while process.poll() is None:
                    try:
                        process.wait(timeout=heartbeat_seconds)
                        break
                    except subprocess.TimeoutExpired:
                        yield None
                break
            elif isinstance(event, Exception):
                raise OSError(f"Could not read SteamCMD output: {event}") from event
            else:
                yield event
    finally:
        stopped.set()


def run_steamcmd_downloads(
    result: ScanResult,
    progress,
    targets: list[str] | None = None,
    progress_count=None,
    *,
    checked_update_times: dict[str, int] | None = None,
) -> Path:
    targets = targets or download_target_ids(result)
    if not targets:
        raise RuntimeError("There are no SteamCMD mods to download or validate.")

    targets = list(dict.fromkeys(targets))
    unavailable: set[str] = set()
    checked_ids = checked_update_times or {}
    unchecked = [item_id for item_id in targets if item_id not in checked_ids]
    if unchecked:
        fetch_remote_update_times(unchecked, progress, unavailable_out=unavailable)
    if unavailable:
        raise UnavailableWorkshopItems(result, [item for item in targets if item in unavailable])
    steamcmd = find_or_install_steamcmd(progress)
    total = len(targets)
    completed_ids: set[str] = set()
    failed_item_ids: set[str] = set()

    def report_count() -> None:
        completed = len(completed_ids)
        remaining = max(total - completed, 0)
        progress(f"SteamCMD progress: {completed}/{total} complete, {remaining} remaining.")
        if progress_count is not None:
            progress_count(completed, total)

    progress(f"Using SteamCMD: {steamcmd}")
    report_count()
    steamcmd_root = steamcmd.parent
    relocate_unregistered_workshop_mods(result, targets, progress)
    downloaded_root = prepare_steamcmd_local_download_root(steamcmd_root, result.local_mods_path, progress)

    def loadable_ids(item_ids: list[str]) -> set[str]:
        return {item_id for item_id in item_ids if read_package_id(downloaded_root / item_id)}

    def execute_batches(item_ids: list[str], retry: bool = False) -> bool:
        detected_error = False
        batch_size = 200
        for index in range(0, len(item_ids), batch_size):
            batch = item_ids[index : index + batch_size]
            action = "Retrying with validation" if retry else "Downloading"
            progress(f"{action} batch {index // batch_size + 1}: {len(batch)} mods...")
            script_lines = ["@ShutdownOnFailedCommand 0", "@NoPromptForPassword 1", "login anonymous"]
            validate_suffix = " validate" if retry else ""
            script_lines.extend(
                f"workshop_download_item {APP_ID} {item_id}{validate_suffix}"
                for item_id in batch
            )
            script_lines.append("quit")
            with tempfile.NamedTemporaryFile("w", delete=False, suffix=".txt", encoding="utf-8") as handle:
                handle.write("\n".join(script_lines))
                script_path = Path(handle.name)
            try:
                log_positions = {}
                for log_name in ("content_log.txt", "workshop_log.txt"):
                    log_path = steamcmd_root / "logs" / log_name
                    try:
                        log_positions[log_path] = log_path.stat().st_size
                    except OSError:
                        log_positions[log_path] = 0
                process = subprocess.Popen(
                    [str(steamcmd), "+runscript", str(script_path)],
                    cwd=str(steamcmd_root),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    errors="replace",
                    **({"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}),
                )
                assert process.stdout is not None
                started = last_output = current_started = time.monotonic()
                current_item = ""
                last_report = ""
                for line in steamcmd_output_events(process):
                    now = time.monotonic()
                    if line is None:
                        for update in steamcmd_log_updates(log_positions):
                            progress(f"SteamCMD: {update}")
                            last_report = update
                            requested = re.search(r"Download item\s+(\d+)\s+requested", update, re.IGNORECASE)
                            if requested and requested.group(1) in batch and requested.group(1) != current_item:
                                current_item = requested.group(1)
                                current_started = now
                        elapsed = int(now - started)
                        quiet = int(now - last_output)
                        if current_item:
                            item = result.required.get(current_item)
                            name = item.title if item and item.title else current_item
                            activity = f"{name} ({current_item}), {int(now - current_started)}s on this mod"
                        else:
                            activity = last_report or "Connecting / preparing downloads"
                        progress(f"SteamCMD: {activity} — {len(completed_ids)}/{total} complete; "
                                 f"batch elapsed {elapsed // 60}:{elapsed % 60:02d}; no output for {quiet}s. "
                                 "Process is running; waiting for Steam.")
                        continue
                    last_output = now
                    line = line.strip()
                    if not line:
                        continue
                    upper_line = line.upper()
                    failure_markers = ("ERROR!", "FAILED", "FAILURE", "NO CONNECTION", "TIMED OUT", "TIMEOUT")
                    line_failed = any(marker in upper_line for marker in failure_markers)
                    progress(f"SteamCMD: {line}")
                    downloading = re.search(r"Downloading item\s+(\d+)", line, re.IGNORECASE)
                    if downloading and downloading.group(1) in batch:
                        current_item = downloading.group(1)
                        current_started = now
                        item = result.required.get(current_item)
                        name = item.title if item and item.title else current_item
                        progress(f"SteamCMD: Downloading {name} ({current_item}) — "
                                 f"{len(completed_ids)}/{total} complete.")
                    if line_failed:
                        detected_error = True
                        item_match = re.search(r"\bitem\s+(\d+)\b", line, re.IGNORECASE)
                        if item_match and item_match.group(1) in targets:
                            failed_item_ids.add(item_match.group(1))
                            if "FILE NOT FOUND" in upper_line or "ACCESS DENIED" in upper_line:
                                unavailable.add(item_match.group(1))
                    match = re.search(r"Success\.\s+Downloaded item\s+(\d+)", line, re.IGNORECASE)
                    if match and match.group(1) in targets and match.group(1) not in completed_ids:
                        completed_ids.add(match.group(1))
                        if match.group(1) == current_item:
                            current_item = ""
                        report_count()
                return_code = process.wait()
                if return_code != 0:
                    detected_error = True
                    progress(f"SteamCMD exited with code {return_code}; affected mods will be checked.")
                completed_ids.update(loadable_ids(batch))
                report_count()
            finally:
                try:
                    script_path.unlink()
                except OSError:
                    pass
        return detected_error

    error_detected = execute_batches(targets)
    if unavailable:
        raise UnavailableWorkshopItems(result, [item for item in targets if item in unavailable])
    if error_detected:
        loadable = loadable_ids(targets)
        retry_ids = [
            item_id
            for item_id in targets
            if item_id in failed_item_ids or item_id not in loadable
        ]
        if retry_ids:
            progress(
                f"SteamCMD reported an error. Retrying {len(retry_ids)} affected, missing, or incomplete mod(s)..."
            )
            execute_batches(retry_ids, retry=True)
            loadable = loadable_ids(targets)
            incomplete = [item_id for item_id in targets if item_id not in loadable]
            if incomplete:
                preview = ", ".join(incomplete[:10])
                suffix = f" and {len(incomplete) - 10} more" if len(incomplete) > 10 else ""
                raise RuntimeError(
                    f"{len(incomplete)} SteamCMD mod(s) are still missing or incomplete after retry: "
                    f"{preview}{suffix}. Check the connection and click Download Local Copy by Missing Mods again."
                )
        else:
            progress("SteamCMD reported an error, but all requested mods passed the presence check.")

    return downloaded_root


def steamcmd_update_target_ids(result: ScanResult) -> list[str]:
    return [item_id for item_id in result.required_order if item_id in result.local_steamcmd_ids]


def existing_ludeon_active_mods(path: Path) -> list[str]:
    if not path.exists():
        return ["ludeon.rimworld"]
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
    while remaining:
        if not available:
            chosen = min(remaining, key=priority.__getitem__)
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
    tail = set(load_last)
    return [package for package in package_ids if package not in tail] + [
        package for package in load_last if package in package_ids
    ]


def active_mod_item_ids(result: ScanResult) -> list[str]:
    ready = set(result.ready_ids)
    active = [item for item in result.ready_ids
              if item not in result.disabled_ids or item in result.always_enabled_ids]
    extra_pins = (result.always_enabled_ids & result.installed_ids) - ready
    active.extend(sorted(extra_pins, key=mod_item_sort_key))
    return [item for item in active if item not in result.dlc_exclusions]


def build_vanilla_sorted_active_list(result: ScanResult) -> SortResult:
    ludeon_mods = [package for package in existing_ludeon_active_mods(result.mods_config_path) if package not in result.excluded_dlcs]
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
        raise RuntimeError(
            "Cannot launch: Always Enabled mod(s) are missing or not loadable: "
            + ", ".join(sorted(unavailable | invalid))
        )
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


class DetailWriter:
    """Fills the MOD DETAILS text: paragraphs, small headings, label/value rows with a copy button,
    and dependency chips. Click targets are text tags; their commands are in `links`."""

    def __init__(self, text: tk.Text) -> None:
        self.text = text
        self.links: dict[str, object] = {}
        self.started = False
        self.in_chips = False
        text.configure(state="normal")
        text.delete("1.0", "end")

    def _link(self, command) -> str:
        tag = f"link{len(self.links)}"
        self.links[tag] = command
        return tag

    def _gap(self) -> None:
        if self.started:
            self.text.insert("end", "\n")
        self.started = True

    def paragraph(self, content: str, tag: str = "body") -> None:
        self._gap()
        self.text.insert("end", content, (tag,))

    def note(self, content: str, kind: str) -> None:
        self._gap()
        self.text.insert("end", content, (f"note-{kind}",))

    def heading(self, content: str) -> None:
        self._gap()
        self.text.insert("end", content.upper(), ("heading",))

    def field(self, key: str, value: str, *, copy: str | None = None, open_command=None) -> None:
        self._gap()
        self.text.insert("end", key, ("key",))
        self.text.insert("end", "\t")
        tags = ("value",) + (("link", self._link(open_command)) if open_command else ())
        self.text.insert("end", value, tags)
        if copy is not None:
            def copy_value(value=copy, key=key):
                self.text.clipboard_clear()
                self.text.clipboard_append(value)
                tooltip_flash(self.text, f"Copied {key.lower()}")
            self.text.insert("end", "\u00a0\u00a0⧉", ("copy", "link", self._link(copy_value)))

    def chip(self, label: str, kind: str, command=None) -> None:
        if not self.in_chips:
            self._gap()
            self.in_chips = True
        mark = {"ok": "✓", "inactive": "●", "missing": "✕", "game": "◆"}.get(kind, "")
        tags = ("chips", f"chip-{kind}") + (("link", self._link(command)) if command else ())
        self.text.insert("end", f" {mark} {label} ".replace(" ", "\u00a0"), tags)  # chips never break inside
        self.text.insert("end", "  ", ("chips",))

    def end_chips(self) -> None:
        self.in_chips = False

    def finish(self) -> None:
        self.text.configure(state="disabled")
        self.text.yview_moveto(0)


def tooltip_flash(widget, message: str, ms: int = 900) -> None:
    """A brief note by the pointer, e.g. after copying a value."""
    try:
        tip = tk.Toplevel(widget)
        tip.wm_overrideredirect(True)
        x, y = widget.winfo_pointerx() + 12, widget.winfo_pointery() + 10
        tip.wm_geometry(f"+{x}+{y}")
        tk.Label(tip, text=message, bg=Rim.TOOLTIP, fg=Rim.TEXT, bd=0, padx=8, pady=3, font=(UI_FONT, 9),
                 highlightthickness=1, highlightbackground=Rim.TOOLTIP_EDGE).pack()
        tip.after(ms, tip.destroy)
    except tk.TclError:
        pass


class HoverTooltip:
    def __init__(self, widget: tk.Widget, text_provider) -> None:
        self.widget = widget
        self.text_provider = text_provider
        self.window: tk.Toplevel | None = None
        self.timer = None
        widget.bind("<Enter>", self.schedule, add="+")
        widget.bind("<Leave>", self.hide, add="+")
        widget.bind("<ButtonPress>", self.hide, add="+")
        widget.bind("<Unmap>", self.hide, add="+")

    def schedule(self, _event=None):
        self.hide()
        self.timer = self.widget.after(400, self.show)

    def show(self, _event=None) -> None:
        self.timer = None
        if self.window is not None:
            return
        text = self.text_provider() if callable(self.text_provider) else str(self.text_provider)
        if not text:
            return
        x = self.widget.winfo_rootx()
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
        self.window = tk.Toplevel(self.widget)
        self.window.wm_overrideredirect(True)
        tk.Label(
            self.window,
            text=text,
            justify="left",
            wraplength=440,
            bg=Rim.TOOLTIP,
            fg=Rim.TEXT,
            relief="flat",
            borderwidth=0,
            highlightthickness=1,
            highlightbackground=Rim.TOOLTIP_EDGE,
            padx=10,
            pady=8,
            font=(UI_FONT, 10),
        ).pack()

        self.window.update_idletasks()
        x = min(x, self.widget.winfo_screenwidth() - self.window.winfo_reqwidth())
        if y + self.window.winfo_reqheight() > self.widget.winfo_screenheight():
            y = self.widget.winfo_rooty() - self.window.winfo_reqheight() - 4
        self.window.wm_geometry(f"+{max(0, x)}+{max(0, y)}")

    def hide(self, _event=None) -> None:
        if self.timer is not None:
            self.widget.after_cancel(self.timer)
            self.timer = None
        if self.window is not None:
            self.window.destroy()
            self.window = None


class UnavailableModsDialog(tk.Toplevel):
    def __init__(self, parent, rows):
        super().__init__(parent)
        self.title("Unavailable Workshop items")
        self.transient(parent)
        self.configure(bg=Rim.BG)
        self.result = False
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        self.geometry("760x390")
        self.minsize(600, 340)
        ttk.Label(self, text="Some collection entries are unavailable", style="Title.TLabel").grid(row=0, column=0, sticky="w", padx=20, pady=(20, 10))
        ttk.Label(self, text="Known replacements have already been applied. You can skip the entries below to continue.\nExisting saves may depend on them. This choice is saved and can be undone with the undo arrow.", wraplength=700).grid(row=1, column=0, sticky="w", padx=20, pady=(0, 12))
        table = ttk.Treeview(self, columns=("name", "id"), show="headings", height=5)
        table.heading("name", text="Unavailable mod", anchor="w")
        table.heading("id", text="Workshop ID", anchor="w")
        table.column("name", width=460)
        table.column("id", width=150, stretch=False)
        table.grid(row=2, column=0, sticky="nsew", padx=(20, 34))
        scroll = ttk.Scrollbar(self, orient="vertical", command=table.yview)
        scroll.grid(row=2, column=0, sticky="nse", padx=(0, 20))
        table.configure(yscrollcommand=scroll.set)
        for name, item_id in rows: table.insert("", "end", values=(name, item_id))
        buttons = ttk.Frame(self, padding=20)
        buttons.grid(row=3, column=0, sticky="ew")
        cancel = ttk.Button(buttons, text="Cancel setup", command=self.destroy)
        cancel.pack(side="left")
        ttk.Button(buttons, text="Skip listed mods and continue", command=self.accept, style="Accent.TButton").pack(side="right")
        self.bind("<Escape>", lambda _event: self.destroy())
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.grab_set()
        cancel.focus_set()

    def accept(self):
        self.result = True
        self.destroy()


MISSING_MOD_ACTIONS = {"ask": "Ask me", "subscribe": "Subscribe on Steam", "download": "Download local copy", "ignore": "Launch anyway"}


class MissingModsDialog(tk.Toplevel):
    """Asked by PLAY NOW when Progression mods are missing: subscribe, download a local copy, or launch without them."""

    def __init__(self, parent, names: list[str]):
        super().__init__(parent)
        self.title("Missing mods")
        self.transient(parent)
        self.configure(bg=Rim.BG)
        self.resizable(False, False)
        self.result: str | None = None
        self.dont_ask = BooleanVar(value=False)
        body = ttk.Frame(self, padding=20)
        body.pack(fill="both", expand=True)
        count = len(names)
        ttk.Label(body, text=f"{count} Progression mod{'s are' if count != 1 else ' is'} missing", style="Title.TLabel").pack(anchor="w")
        listed = "\n".join(f"• {name}" for name in names[:8])
        if count > 8:
            listed += f"\n…and {count - 8} more"
        ttk.Label(body, text=listed, style="Muted.TLabel", justify="left", wraplength=440).pack(anchor="w", pady=(10, 12))
        ttk.Label(body, text="How do you want to get them before RimWorld starts?", wraplength=440, justify="left").pack(anchor="w")
        choices = ttk.Frame(body)
        choices.pack(fill="x", pady=(12, 0))
        choices.columnconfigure(0, weight=1)
        for row, (action, label, note, style) in enumerate((
            ("subscribe", "Subscribe on Steam", "Steam downloads them, then RimWorld starts.", "Accent.TButton"),
            ("download", "Download Local Copy", "SteamCMD puts a copy in RimWorld's Mods folder.", "TButton"),
            ("ignore", "Launch anyway", "Start RimWorld without them. Mods that need them may not work.", "TButton"),
        )):
            button = ttk.Button(choices, text=label, style=style, command=lambda action=action: self.choose(action))
            button.grid(row=row, column=0, sticky="ew", pady=(0, 2))
            ttk.Label(choices, text=note, style="Muted.TLabel").grid(row=row, column=1, sticky="w", padx=(12, 0))
            if row == 0:
                button.focus_set()
        footer = ttk.Frame(body)
        footer.pack(fill="x", pady=(16, 0))
        ttk.Checkbutton(footer, text="Don't ask again", variable=self.dont_ask).pack(side="left")
        ttk.Button(footer, text="Cancel", command=self.destroy).pack(side="right")
        self.bind("<Escape>", lambda _event: self.destroy())
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.update_idletasks()
        try:
            x = parent.winfo_rootx() + max(0, (parent.winfo_width() - self.winfo_reqwidth()) // 2)
            y = parent.winfo_rooty() + max(0, (parent.winfo_height() - self.winfo_reqheight()) // 3)
            self.geometry(f"+{x}+{y}")
        except tk.TclError:
            pass
        try:
            self.grab_set()
        except tk.TclError:
            pass

    def choose(self, action: str) -> None:
        self.result = action
        self.destroy()


class PackUpdateRow:
    """One added or removed mod in the Progression update review."""

    def __init__(self, item: "WorkshopItem", kind: str) -> None:
        self.item, self.kind = item, kind
        self.state = "todo"          # todo, working, done, failed, waiting, none
        self.message = ""
        self.done_action = ""
        self.action = ""
        self.source = "progression"   # "progression" or the homebrew collection ID behind this change
        self.widgets: dict[str, object] = {}

    @property
    def item_id(self) -> str:
        return self.item.item_id

    @property
    def name(self) -> str:
        return self.item.title or f"Workshop item {self.item.item_id}"


class PackUpdateDialog(tk.Toplevel):
    """Review a Progression update one mod at a time.

    Each added mod can be subscribed on Steam or downloaded as a local copy, and each removed mod
    unsubscribed and deleted, right here, with a spinner while it works and a tick when it is done.
    Nothing changes in the mod lists until Apply update, so a save in progress keeps its load order.
    """

    SPIN_MS = 70
    POLL_MS = 1500
    STEAM_WAIT_SECONDS = 20 * 60
    # Each section lists this many rows (the ones with something to do first). Apply all changes
    # still covers the rest, so a pack switch with hundreds of mods stays quick to open.
    MAX_ROWS = 40
    # Removing this many installed mods at once asks first.
    CONFIRM_REMOVALS = 10

    def __init__(self, app, added: list["WorkshopItem"], removed: list["WorkshopItem"], *, applied: bool = False,
                 sources: dict[str, str] | None = None, groups: dict[str, str] | None = None,
                 heading: str | None = None) -> None:
        super().__init__(app)
        self.app = app
        self.applied = applied
        self.custom_heading = heading
        # Section titles: Progression first, then each homebrew pack in the order given.
        self.groups = {"progression": "PROGRESSION", **(groups or {})}
        self.auto_apply = False
        self.spin_angle = 0
        self.spin_after: str | None = None
        self.jobs: "queue.Queue[tuple[str, PackUpdateRow]]" = queue.Queue()
        self.queue_running = False
        result = app.current_result
        self.installed = set(result.installed_ids) if result is not None else set()
        self.pinned = load_always_enabled_ids()
        self.rows = [PackUpdateRow(item, "removed") for item in removed] + [PackUpdateRow(item, "added") for item in added]
        for row in self.rows:
            row.source = (sources or {}).get(row.item_id, "progression")
            if row.source not in self.groups:
                self.groups[row.source] = "HOMEBREW"
            self.classify(row)
        self.hidden_labels: list[tuple[ttk.Label, list[PackUpdateRow]]] = []

        only_homebrew = bool(self.rows) and all(row.source != "progression" for row in self.rows)
        self.title("Homebrew packs" if only_homebrew else "Progression updated" if applied else "Progression update")
        self.configure(bg=Rim.BG)
        self.transient(app)
        self.minsize(560, 360)
        body = ttk.Frame(self, padding=(20, 18, 20, 16))
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(2, weight=1)

        top = ttk.Frame(body)
        top.grid(row=0, column=0, sticky="ew")
        top.columnconfigure(0, weight=1)
        self.heading = ttk.Label(top, style="Title.TLabel")
        self.heading.grid(row=0, column=0, sticky="w")
        self.summary = ttk.Label(top, style="Muted.TLabel")
        self.summary.grid(row=1, column=0, sticky="w", pady=(2, 0))
        self.apply_all_button = ttk.Button(top, text="Apply all changes", style="Accent.TButton", command=self.apply_all)
        self.apply_all_button.grid(row=0, column=1, rowspan=2, sticky="e", padx=(12, 0))
        HoverTooltip(self.apply_all_button, self.apply_all_tooltip)

        # The rows scroll inside a panel; the buttons stay put above and below.
        panel = ttk.Frame(body, style="Panel.TFrame", padding=1)
        panel.grid(row=2, column=0, sticky="nsew", pady=(12, 0))
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(panel, bg=Rim.PANEL, highlightthickness=0, bd=0, width=660)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(panel, orient="vertical", command=self.canvas.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.canvas.configure(yscrollcommand=scroll.set)
        self.list_frame = tk.Frame(self.canvas, bg=Rim.PANEL)
        self.list_window = self.canvas.create_window(0, 0, anchor="nw", window=self.list_frame)
        self.list_frame.bind("<Configure>", lambda _event: self.fit_list())
        self.canvas.bind("<Configure>", self.canvas_resized)
        for widget in (self.canvas, self.list_frame):
            widget.bind("<MouseWheel>", self.wheel)
            widget.bind("<Button-4>", lambda _event: self.canvas.yview_scroll(-3, "units"))
            widget.bind("<Button-5>", lambda _event: self.canvas.yview_scroll(3, "units"))
        self.list_frame.columnconfigure(1, weight=1)
        self.build_rows()

        self.note = ttk.Label(body, style="Muted.TLabel", wraplength=660, justify="left")
        self.note.grid(row=3, column=0, sticky="ew", pady=(12, 0))
        footer = ttk.Frame(body)
        footer.grid(row=4, column=0, sticky="ew", pady=(12, 0))
        self.auto_check = ttk.Checkbutton(footer, text="Check for updates when the launcher opens",
                                          variable=app.check_pack_on_launch, command=app.save_configured_paths)
        if not heading:  # A homebrew change made in Settings isn't an update check.
            self.auto_check.pack(side="left")
        self.apply_button = ttk.Button(footer, text="Apply update", style="Accent.TButton", command=self.apply_update)
        self.apply_button.pack(side="right")
        HoverTooltip(self.apply_button, lambda: "Switch your mod lists to the new Progression. Added mods you haven't "
                                                "got yet wait under Missing Mods; removed mods stop loading unless you pinned them.")
        self.later_button = ttk.Button(footer, text="Not now", command=self.close)
        self.later_button.pack(side="right", padx=(0, 8))
        HoverTooltip(self.later_button, lambda: "Keep your current mod lists and load order. Anything you got here waits as an "
                                                "inactive mod. The gold button stays so you can review the update later.")
        self.bind("<Escape>", lambda _event: self.close())
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.refresh_header()
        self.update_idletasks()
        height = min(self.list_frame.winfo_reqheight() + 2, 420)
        self.canvas.configure(height=max(150, height))
        self.update_idletasks()
        try:
            x = app.winfo_rootx() + max(0, (app.winfo_width() - self.winfo_reqwidth()) // 2)
            y = app.winfo_rooty() + max(0, (app.winfo_height() - self.winfo_reqheight()) // 3)
            self.geometry(f"+{x}+{y}")
        except tk.TclError:
            pass
        self.focus_set()

    # --- rows ---------------------------------------------------------------------
    def classify(self, row: PackUpdateRow) -> None:
        """Work out what a row can do. Mods with nothing to do start ticked off."""
        if row.kind == "added":
            if row.item_id in self.installed or self.app.is_steam_subscribed(row.item_id):
                row.state, row.message = "none", "Already installed"
        else:
            if not self.app.removal_folders(row.item_id):
                row.state, row.message = "none", "Not installed · nothing to remove"

    def build_rows(self) -> None:
        """Rows grouped by what caused them: Progression, then each homebrew pack. With only Progression
        changes the list looks as it always did."""
        self.building = True
        self.wrap_timer = None
        self.row_wrap_width = None
        frame = self.list_frame
        line = 0
        sections = [source for source in self.groups if any(row.source == source for row in self.rows)]
        grouped = sections != ["progression"]
        for source in sections:
            if grouped:
                group = ttk.Label(frame, text=self.groups[source], style="RowGroup.TLabel")
                group.grid(row=line, column=0, columnspan=3, sticky="w", padx=14, pady=(16 if line else 12, 0))
                group.bind("<MouseWheel>", self.wheel, add="+")
                line += 1
            labels = (("removed", "REMOVED FROM PROGRESSION"), ("added", "ADDED TO PROGRESSION")) if source == "progression" \
                else (("removed", "LEAVING YOUR LIST"), ("added", "JOINING YOUR LIST"))
            for kind, label in labels:
                rows = [row for row in self.rows if row.kind == kind and row.source == source]
                if not rows:
                    continue
                head = ttk.Label(frame, text=f"{label} · {len(rows)}", style="RowHead.TLabel")
                head.grid(row=line, column=0, columnspan=3, sticky="w", padx=14, pady=(12 if line else 10, 4))
                line += 1
                rows.sort(key=lambda row: row.state == "none")
                shown, hidden = rows[:self.MAX_ROWS], rows[self.MAX_ROWS:]
                line = self.build_row_widgets(frame, shown, line)
                if hidden:
                    more = ttk.Label(frame, style="RowNote.TLabel")
                    more.grid(row=line, column=1, columnspan=2, sticky="w", pady=(4, 8))
                    more.bind("<MouseWheel>", self.wheel, add="+")
                    self.hidden_labels.append((more, hidden))
                    line += 1
        if not self.rows:
            ttk.Label(frame, text="Nothing changed.", style="RowNote.TLabel").grid(row=0, column=0, padx=14, pady=14)
        self.building = False
        self.schedule_wrap_rows()

    def build_row_widgets(self, frame, rows: list[PackUpdateRow], line: int) -> int:
        for row in rows:
            icon = tk.Canvas(frame, width=22, height=22, bg=Rim.PANEL, highlightthickness=0, bd=0)
            icon.grid(row=line, column=0, sticky="n", padx=(14, 8), pady=(7, 0))
            text = tk.Frame(frame, bg=Rim.PANEL)
            text.grid(row=line, column=1, sticky="ew", pady=5)
            name = ttk.Label(text, text=row.name, style="Row.TLabel")
            name.pack(anchor="w")
            note = ttk.Label(text, style="RowNote.TLabel")
            note.pack(anchor="w")
            actions = tk.Frame(frame, bg=Rim.PANEL)
            actions.grid(row=line, column=2, sticky="e", padx=(8, 14))
            row.widgets = {"icon": icon, "note": note, "actions": actions, "name": name}
            for widget in (icon, text, name, note, actions):
                widget.bind("<MouseWheel>", self.wheel, add="+")
            self.draw_row(row)
            line += 1
        return line

    def row_note(self, row: PackUpdateRow) -> str:
        parts = [row.item.collection] if row.item.collection else []
        if row.kind == "removed" and row.item_id in self.pinned and row.state == "todo":
            parts.append("Pinned to always include, so it keeps loading after the update")
        if row.message:
            parts.append(row.message)
        return " · ".join(parts)

    def draw_row(self, row: PackUpdateRow) -> None:
        if not row.widgets:
            return
        self.draw_icon(row)
        actions = row.widgets["actions"]
        for child in actions.winfo_children():
            child.destroy()
        if row.state in ("todo", "failed"):
            if row.kind == "added":
                subscribe = ttk.Button(actions, text="Subscribe", style="RowAccent.TButton",
                                       command=lambda r=row: self.start(r, "subscribe"))
                subscribe.pack(side="left")
                HoverTooltip(subscribe, lambda: "Subscribe with the Steam app you're signed in to. Steam downloads it.")
                local = ttk.Button(actions, text="Download to Local", style="Row.TButton",
                                   command=lambda r=row: self.start(r, "download"))
                local.pack(side="left", padx=(6, 0))
                HoverTooltip(local, lambda: "Download a copy with SteamCMD into RimWorld's Mods folder, without subscribing.")
            else:
                subscribed = self.app.is_steam_subscribed(row.item_id)
                label = "Unsubscribe and Delete" if subscribed else "Delete"
                remove = ttk.Button(actions, text=label, style="Row.TButton", command=lambda r=row: self.start(r, "remove"))
                remove.pack(side="left")
                HoverTooltip(remove, lambda: "Unsubscribe on Steam and delete its files from this PC." if subscribed
                             else "Delete its files from this PC.")
        row.widgets["note"].configure(text=self.row_note(row),
                                      foreground={"failed": "#f08a7e", "waiting": Rim.GOLD}.get(row.state, Rim.MUTED))
        if not self.building:
            self.schedule_wrap_rows()

    def schedule_wrap_rows(self) -> None:
        if self.wrap_timer is None:
            self.wrap_timer = self.after_idle(self.wrap_rows)

    def wrap_rows(self) -> None:
        """Long notes (errors, pinned hints) wrap beside the buttons instead of running under them. The buttons
        share one grid column, so the widest row's buttons decide the room left for text."""
        self.wrap_timer = None
        width = self.canvas.winfo_width()
        if width <= 1:
            width = int(self.canvas.cget("width"))
        drawn = [row for row in self.rows if row.widgets]
        if not drawn:
            return
        widest = max(row.widgets["actions"].winfo_reqwidth() for row in drawn)
        wrap = max(180, width - widest - 84)
        if self.row_wrap_width != wrap:
            self.row_wrap_width = wrap
            for row in drawn:
                for key in ("note", "name"):
                    row.widgets[key].configure(wraplength=wrap)

    def draw_icon(self, row: PackUpdateRow) -> None:
        icon = row.widgets.get("icon")
        if icon is None:
            return
        icon.delete("all")
        if row.state == "working":
            icon.create_oval(4, 4, 18, 18, outline=Rim.BUTTON_EDGE, width=2)
            icon.create_arc(4, 4, 18, 18, start=-self.spin_angle, extent=100, style="arc", outline=Rim.CYAN, width=2.5)
        else:
            glyph = {"done": "check", "none": "check-off", "failed": "failed", "waiting": "waiting"}.get(row.state, row.kind)
            icon.create_image(11, 11, image=ui_glyph(icon, glyph))

    def wheel(self, event) -> str:
        delta = event.delta
        units = -delta if sys.platform == "darwin" else -int(delta / 120) * 3 if abs(delta) >= 120 else (-1 if delta > 0 else 1)
        self.canvas.yview_scroll(units, "units")
        return "break"

    def canvas_resized(self, event) -> None:
        self.canvas.itemconfigure(self.list_window, width=event.width)
        self.schedule_wrap_rows()

    def fit_list(self) -> None:
        self.canvas.configure(scrollregion=(0, 0, self.list_frame.winfo_reqwidth(), self.list_frame.winfo_reqheight()))

    # --- header, footer -----------------------------------------------------------
    def actionable(self, row: PackUpdateRow) -> bool:
        """Rows that Apply all changes would act on. A removed mod you pinned is kept."""
        if row.state not in ("todo", "failed"):
            return False
        return row.kind == "added" or row.item_id not in self.pinned

    def apply_all_tooltip(self) -> str:
        added = sum(1 for row in self.rows if row.kind == "added" and self.actionable(row))
        removed = sum(1 for row in self.rows if row.kind == "removed" and self.actionable(row))
        steps = []
        if added:
            steps.append(f"subscribe to {added} added mod{'s' if added != 1 else ''}")
        if removed:
            steps.append(f"unsubscribe from and delete {removed} removed mod{'s' if removed != 1 else ''}")
        lead = (" and ".join(steps).capitalize() + ", then apply" if steps else "Apply") + " the update."
        return lead + " Pinned mods are kept."

    def working(self) -> bool:
        return any(row.state == "working" for row in self.rows)

    def refresh_header(self) -> None:
        added = sum(1 for row in self.rows if row.kind == "added")
        removed = len(self.rows) - added
        homebrew = any(row.source != "progression" for row in self.rows)
        if self.custom_heading:
            self.heading.configure(text=self.custom_heading)
        elif self.applied:
            self.heading.configure(text="Progression is up to date")
        elif homebrew and all(row.source != "progression" for row in self.rows):
            self.heading.configure(text="Your homebrew packs changed on Steam")
        elif homebrew:
            self.heading.configure(text="Progression and your homebrew packs changed on Steam")
        else:
            self.heading.configure(text="Progression has changed on Steam")
        for label, hidden in self.hidden_labels:
            done = sum(1 for row in hidden if row.state == "done")
            text = f"…and {len(hidden):,} more. Apply all changes includes them."
            if done:
                text += f" {done:,} done."
            label.configure(text=text)
        parts = [f"{removed} mod{'s' if removed != 1 else ''} removed", f"{added} mod{'s' if added != 1 else ''} added"]
        done = sum(1 for row in self.rows if row.state == "done")
        busy = sum(1 for row in self.rows if row.state == "working")
        if busy:
            parts.append(f"working on {busy}")
        elif done:
            parts.append(f"{done} done")
        self.summary.configure(text=" · ".join(parts))
        pending = any(self.actionable(row) for row in self.rows)
        self.apply_all_button.configure(state="normal" if (pending or not self.applied) and not self.auto_apply else "disabled")
        if self.applied:
            self.apply_all_button.configure(text="Do all changes")
            self.note.configure(text=("Your mod lists already include this change." if self.custom_heading else
                                      "Your mod lists now follow the new Progression.") +
                                " You can still get added mods or remove removed ones here; the lists update as each one finishes.")
            self.apply_button.configure(text="Done", command=self.close)
            self.later_button.pack_forget()
        else:
            self.note.configure(text="Nothing in your mod lists changes until you apply the update, so a save in progress "
                                     "keeps its load order. Mods you get here wait as inactive mods until then."
                                     + (" Apply update applies every section." if homebrew else ""))

    # --- jobs ---------------------------------------------------------------------
    def start(self, row: PackUpdateRow, action: str) -> None:
        if row.state == "working":
            return
        row.state, row.message, row.action = "working", {"subscribe": "Subscribing on Steam…",
                                                           "download": "Downloading with SteamCMD…",
                                                           "remove": "Removing…"}[action], action
        self.draw_row(row)
        self.refresh_header()
        self.spin()
        self.jobs.put((action, row))
        if not self.queue_running:
            self.queue_running = True
            self.app.run_worker(self.run_jobs)

    def apply_all(self) -> None:
        rows = [row for row in self.rows if self.actionable(row)]
        removals = sum(1 for row in rows if row.kind == "removed")
        if removals >= self.CONFIRM_REMOVALS and not messagebox.askyesno(
                "Remove mods", f"This unsubscribes from and deletes {removals} mods on this PC. Continue?", parent=self):
            return
        if not self.applied:
            self.auto_apply = True
        for row in rows:
            self.start(row, "subscribe" if row.kind == "added" else "remove")
        self.refresh_header()
        self.check_finished()

    def run_jobs(self) -> None:
        """Worker thread: run queued jobs in order. Neighbouring Steam jobs share one Steam request."""
        try:
            while True:
                try:
                    action, row = self.jobs.get_nowait()
                except queue.Empty:
                    return
                batch = [row]
                if action in ("subscribe", "remove"):
                    while True:
                        try:
                            next_action, next_row = self.jobs.get_nowait()
                        except queue.Empty:
                            break
                        if next_action == action:
                            batch.append(next_row)
                        else:
                            self.jobs.put((next_action, next_row))
                            break
                try:
                    if action == "subscribe":
                        self.job_subscribe(batch)
                    elif action == "remove":
                        self.job_remove(batch)
                    else:
                        self.job_download(row)
                except Exception as exc:  # Report any failure on its rows instead of losing the thread.
                    for item in batch:
                        self.finish(item, "failed", str(exc) or type(exc).__name__)
        finally:
            self.queue_running = False
            if not self.jobs.empty():
                self.queue_running = True
                self.app.run_worker(self.run_jobs)

    def game_root(self) -> Path:
        return rimworld_game_root_from_mods_path(Path(self.app.local_mods_path.get()))

    def job_subscribe(self, rows: list[PackUpdateRow]) -> None:
        ids = [row.item_id for row in rows]
        report = steam_ugc_request(self.game_root(), "subscribe", ids)
        results = report.get("results", {})
        for row in rows:
            entry = results.get(row.item_id, {})
            if entry.get("result") == STEAM_RESULT_OK:
                self.app.progress(f"Subscribed to {row.name} ({row.item_id}) on Steam from the Progression update.")
                self.later(lambda r=row: self.wait_for_steam(r, time.monotonic()))
            else:
                self.finish(row, "failed", "Steam couldn't subscribe: " + (entry.get("error") or f"Steam result {entry.get('result', 0)}"))

    def wait_for_steam(self, row: PackUpdateRow, started: float) -> None:
        """Steam downloads in the background. The row ticks once the mod's About.xml arrives."""
        if not self.winfo_exists():
            return
        workshop = Path(self.app.workshop_path.get().strip() or ".")
        if (workshop / row.item_id / "About" / "About.xml").is_file():
            self.finish(row, "done", "Subscribed · downloaded by Steam", action="subscribe")
            return
        if time.monotonic() - started > self.STEAM_WAIT_SECONDS:
            self.finish(row, "waiting", "Subscribed · Steam is still downloading it")
            return
        row.message = "Subscribed · Steam is downloading…"
        self.draw_row(row)
        self.after(self.POLL_MS, lambda: self.wait_for_steam(row, started))

    def job_remove(self, rows: list[PackUpdateRow]) -> None:
        subscribed = [row.item_id for row in rows if self.app.is_steam_subscribed(row.item_id)]
        failed: dict[str, str] = {}
        if subscribed:
            report = steam_ugc_request(self.game_root(), "unsubscribe", subscribed)
            for item_id in subscribed:
                entry = report.get("results", {}).get(item_id, {})
                if entry.get("result") != STEAM_RESULT_OK:
                    failed[item_id] = "Steam couldn't unsubscribe: " + (entry.get("error") or f"Steam result {entry.get('result', 0)}")
        workshop_text = self.app.workshop_path.get().strip()
        workshop_root = Path(workshop_text) if workshop_text else None
        deadline = time.monotonic() + STEAM_REMOVAL_WAIT_SECONDS  # One wait for the whole batch.
        for row in rows:
            if row.item_id in failed:
                self.finish(row, "failed", failed[row.item_id] + ". Nothing was deleted.")
                continue

            def waiting(row=row) -> None:
                row.message = "Unsubscribed · waiting for Steam to remove its files…"
                self.later(lambda: self.winfo_exists() and self.draw_row(row))

            try:
                removed_by = remove_unsubscribed_mod(self.app.removal_folders(row.item_id), workshop_root,
                                                     row.item_id in subscribed, on_wait=waiting,
                                                     wait=max(0.0, deadline - time.monotonic()))
            except OSError as exc:
                self.finish(row, "failed", f"Couldn't delete its files: {exc}")
                continue
            how = "Unsubscribed and deleted" if row.item_id in subscribed else "Deleted"
            self.app.progress(removal_summary(f"{row.name} ({row.item_id})", row.item_id in subscribed, removed_by))
            if row.item_id in subscribed:
                self.app.sweep_skip.discard(row.item_id)
                self.later(lambda item_id=row.item_id: self.app.sweep_removed_shells([item_id], time.monotonic()))
            self.finish(row, "done", how, action="remove")

    def job_download(self, row: PackUpdateRow) -> None:
        result = self.app.current_result
        if result is None:
            raise RuntimeError("Your mod lists haven't loaded yet. Try again in a moment.")
        run_steamcmd_downloads(result, self.app.progress, targets=[row.item_id])
        if read_package_id(Path(self.app.local_mods_path.get()) / row.item_id):
            self.app.progress(f"Downloaded {row.name} ({row.item_id}) to the local Mods folder from the Progression update.")
            self.finish(row, "done", "Downloaded to your Mods folder", action="download")
        else:
            self.finish(row, "failed", "SteamCMD finished but the mod isn't loadable. Show activity has the details.")

    def later(self, callback) -> None:
        try:
            self.app.after(0, callback)
        except (RuntimeError, tk.TclError):
            pass  # The launcher closed.

    def finish(self, row: PackUpdateRow, state: str, message: str, *, action: str = "") -> None:
        """From any thread: record a row's outcome and redraw it on the Tk thread."""
        def apply() -> None:
            row.state, row.message = state, message
            if action:
                row.done_action = action
            try:
                if self.winfo_exists():
                    self.draw_row(row)
                    self.refresh_header()
            except tk.TclError:
                return
            self.check_finished()
        self.later(apply)

    def spin(self) -> None:
        if self.spin_after is not None:
            return
        def step() -> None:
            self.spin_after = None
            try:
                if not self.winfo_exists():
                    return
            except tk.TclError:
                return
            spinning = [row for row in self.rows if row.state == "working"]
            if not spinning:
                return
            self.spin_angle = (self.spin_angle + 30) % 360
            for row in spinning:
                self.draw_icon(row)
            self.spin_after = self.after(self.SPIN_MS, step)
        self.spin_after = self.after(self.SPIN_MS, step)

    def check_finished(self) -> None:
        """Once nothing is running: refresh the lists, and finish Apply all changes."""
        if self.working():
            return
        if any(row.done_action for row in self.rows) and not self.auto_apply:
            self.app.refresh_mod_lists()
        if self.auto_apply:
            self.auto_apply = False
            self.apply_update(close=False)

    # --- apply / close ------------------------------------------------------------
    def apply_update(self, close: bool = True) -> None:
        if not self.applied:
            self.app.apply_pack_updates()
            self.applied = True
        self.refresh_header()
        if close and not self.working():
            self.close()

    def close(self) -> None:
        if self.working():
            # Downloads carry on; the lists update when they arrive.
            self.app.progress("The Progression update window closed while mods were still downloading. "
                              "They keep going, and the lists update when they arrive.")
        try:
            self.destroy()
        except tk.TclError:
            pass


def window_frame_position(window) -> tuple[int, int]:
    """A toplevel's outer (frame) position, the same coordinates geometry("+x+y") sets."""
    match = re.search(r"([+-])(-?\d+)([+-])(-?\d+)$", window.geometry())
    if match:
        x, y = int(match.group(2)), int(match.group(4))
        if match.group(1) == "+" and match.group(3) == "+":
            return x, y
    return window.winfo_x(), window.winfo_y()


class SettingsTabs(ttk.Frame):
    """Tabs drawn as RimWorld buttons: the open one is teal. The pages share one spot, so the window
    keeps the size of the largest page instead of jumping as you switch."""

    def __init__(self, parent) -> None:
        super().__init__(parent)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        self.bar = ttk.Frame(self)
        self.bar.grid(row=0, column=0, sticky="w")
        self.pages: list[tk.Widget] = []
        self.buttons: dict[str, ttk.Button] = {}
        self.current: tk.Widget | None = None
        self.on_change = None

    def add(self, page, *, text: str) -> None:
        button = ttk.Button(self.bar, text=text, command=lambda: self.select(page))
        button.pack(side="left", padx=(0, 6))
        self.buttons[str(page)] = button
        self.pages.append(page)
        page.grid(in_=self, row=1, column=0, sticky="nsew")
        if self.current is None:
            self.select(page)
        else:
            page.lower(self.current)

    def select(self, page=None):
        """With a page, open it; without one, return the open page's name (like ttk.Notebook)."""
        if page is None:
            return str(self.current) if self.current is not None else ""
        page = self.nametowidget(str(page)) if isinstance(page, str) else page
        changed = page is not self.current
        self.current = page
        page.tkraise()
        for name, button in self.buttons.items():
            button.configure(style="Accent.TButton" if name == str(page) else "TButton")
        if changed and self.on_change is not None:
            self.on_change()

    def tab_names(self) -> list[str]:
        return [button.cget("text") for button in self.buttons.values()]


class IconButton(tk.Canvas):
    """The refresh icon on a RimWorld-style button."""
    WIDTH, HEIGHT = 34, 30

    def __init__(self, parent, command, *, enabled: bool = True):
        super().__init__(parent, width=self.WIDTH, height=self.HEIGHT, bg=Rim.BG, highlightthickness=0, bd=0, takefocus=True)
        self.command = command
        self.enabled = enabled
        self.hover = False
        self.bind("<Button-1>", self.invoke)
        self.bind("<Return>", self.invoke)
        self.bind("<space>", self.invoke)
        self.bind("<Enter>", lambda _event: self._set_hover(True))
        self.bind("<Leave>", lambda _event: self._set_hover(False))
        self.bind("<FocusIn>", lambda _event: self._draw())
        self.bind("<FocusOut>", lambda _event: self._draw())
        self.set_enabled(enabled)

    def _set_hover(self, hover: bool) -> None:
        self.hover = hover
        self._draw()

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = enabled
        self.configure(cursor="hand2" if enabled else "arrow")
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        if not self.enabled:
            fill, edge = Rim.BUTTON_DISABLED, Rim.BUTTON_DISABLED_EDGE
        elif self.hover:
            fill, edge = Rim.BUTTON_HOVER, Rim.BUTTON_HOVER_EDGE
        else:
            fill, edge = Rim.BUTTON, Rim.FOCUS if self.focus_get() is self else Rim.BUTTON_EDGE
        self.create_image(0, 0, anchor="nw", image=rim_shape_image(self, self.WIDTH, self.HEIGHT, fill, edge))
        self.create_image(self.WIDTH // 2, self.HEIGHT // 2, image=ui_glyph(self, "refresh" if self.enabled else "refresh-off"))

    def invoke(self, _event=None):
        if self.enabled:
            self.command()
        return "break"


class ProgressButton(tk.Canvas):
    def __init__(self, parent: tk.Widget, command) -> None:
        super().__init__(
            parent,
            height=42,
            bg=Rim.BG,
            takefocus=True,
            highlightthickness=0,
            borderwidth=0,
            cursor="hand2",
        )
        self.command = command
        self.button_text = "PLAY NOW"
        self.button_state = "normal"
        self.progress_mode = "idle"
        self.progress_fraction = 0.0
        self.animation_position = -0.25
        self.animation_id: str | None = None
        self.hover = False
        self.tone = "gold"
        self.base_item = self.create_image(0, 0, anchor="nw")
        self.bar_item = self.create_rectangle(0, 0, 1, 1, outline="")
        self.caption_item = self.create_text(0, 0, font=(UI_FONT, 14, "bold"))
        self.bind("<Enter>", lambda _event: self._set_hover(True))
        self.bind("<Leave>", lambda _event: self._set_hover(False))
        self.bind("<FocusIn>", lambda _event: self._draw())
        self.bind("<FocusOut>", lambda _event: self._draw())
        self.bind("<Button-1>", self._clicked)
        self.bind("<Return>", self._clicked)
        self.bind("<space>", self._clicked)
        self.bind("<Configure>", lambda _event: self._draw())

    def configure(self, cnf=None, **kwargs):
        if cnf:
            kwargs.update(cnf)
        text = kwargs.pop("text", None)
        state = kwargs.pop("state", None)
        if text is not None:
            self.button_text = str(text)
        if state is not None:
            self.button_state = str(state)
            super().configure(cursor="hand2" if self.button_state == "normal" else "arrow")
        if kwargs:
            super().configure(**kwargs)
        self._draw()

    config = configure

    def _clicked(self, _event=None) -> None:
        if self.button_state == "normal":
            self.command()

    def _set_hover(self, hover: bool) -> None:
        self.hover = hover
        self._draw()

    GOLD, GOLD_HOVER, GOLD_EDGE = "#e9a94f", "#f5bd66", "#ffdc9a"
    # (fill, hover, edge). Green: Progression is all there. Blue: all there, with your own
    # changes on top. Yellow: mods are missing. Gold: still checking.
    TONES = {
        "gold": (GOLD, GOLD_HOVER, GOLD_EDGE),
        "green": ("#5bbd57", "#70cf6b", "#aee9a8"),
        "blue": ("#5a92e6", "#71a6f0", "#b3cff8"),
        "yellow": ("#e8c33c", "#f3d35a", "#fbe7a0"),
    }

    def set_tone(self, tone: str) -> None:
        tone = tone if tone in self.TONES else "gold"
        if tone != self.tone:
            self.tone = tone
            self._draw()

    def start_indeterminate(self) -> None:
        self.stop_animation()
        self.progress_mode = "indeterminate"
        self.animation_position = -0.25
        self._animate()

    def set_progress(self, completed: int, total: int) -> None:
        self.stop_animation()
        self.progress_mode = "determinate"
        self.progress_fraction = min(max(completed / max(total, 1), 0.0), 1.0)
        self._draw()

    def reset(self) -> None:
        self.stop_animation()
        self.progress_mode = "idle"
        self.progress_fraction = 0.0
        self._draw()

    def stop_animation(self) -> None:
        if self.animation_id is not None:
            self.after_cancel(self.animation_id)
            self.animation_id = None

    def _animate(self) -> None:
        self.animation_position += 0.025
        if self.animation_position > 1.0:
            self.animation_position = -0.25
        self.draw_progress()
        self.animation_id = self.after(40, self._animate)

    def _draw(self) -> None:
        width, height = self.winfo_width(), self.winfo_height()
        busy = self.button_state != "normal"
        if width > 1 and height > 1:
            if busy:
                fill, edge = Rim.BUTTON, Rim.BUTTON_EDGE
            else:
                base, hover, tone_edge = self.TONES[self.tone]
                fill = hover if self.hover else base
                edge = Rim.FOCUS if self.focus_get() is self else tone_edge
            self.itemconfigure(self.base_item, image=rim_shape_image(self, width, height, fill, edge, radius=4, edge_width=1.5))
        self.coords(self.caption_item, width // 2, height // 2)
        self.itemconfigure(self.caption_item, text=self.button_text, fill=Rim.TEXT if busy else "#1c1a16")
        self.draw_progress()

    def draw_progress(self):
        width, height = self.winfo_width(), self.winfo_height()
        if self.progress_mode == "idle":
            self.itemconfigure(self.bar_item, state="hidden")
            return
        inner = max(0, width - 8)
        if self.progress_mode == "determinate":
            start, end, color = 4, 4 + inner * self.progress_fraction, Rim.CYAN
        else:
            segment = max(24, int(inner * 0.25))
            start = 4 + (inner + segment) * self.animation_position - segment
            end, color = min(start + segment, 4 + inner), Rim.CYAN
            start = max(start, 4)
        self.coords(self.bar_item, start, height - 8, max(start, end), height - 4)
        self.itemconfigure(self.bar_item, state="normal", fill=color)


def background_read(fn, *args):
    """Run one blocking read without crossing Tk threads or holding up shutdown."""
    result = concurrent.futures.Future()

    def read():
        try:
            result.set_result(fn(*args))
        except Exception as exc:
            result.set_exception(exc)

    threading.Thread(target=read, daemon=True).start()
    return result


def read_mod_thumbnail(folder: Path, cached_keys: frozenset):
    about = folder / "About"
    for name in ("Preview.png", "preview.png", "Preview.PNG"):
        preview = about / name
        try:
            stat = preview.stat()
        except OSError:
            continue
        key = (preview, stat.st_mtime_ns, stat.st_size)
        if key in cached_keys:
            return key, None
        if Image is None:
            return key, preview  # Source installations with Tk alone.
        try:
            with PngImagePlugin.PngImageFile(preview) as image:
                # Limit peak memory even for a malformed or unusually large preview.
                if image.width * image.height > 32_000_000:
                    return key, None
                if image.mode not in ("RGB", "RGBA") or "transparency" in image.info:
                    image = image.convert("RGBA")
                image.thumbnail((250, 170), Image.Resampling.LANCZOS, reducing_gap=3)
                # Tk can display opaque RGB directly, with no second PNG encode/decode.
                if image.mode == "RGB":
                    header = f"P6\n{image.width} {image.height}\n255\n".encode("ascii")
                    return key, header + image.tobytes()
                with io.BytesIO() as output:
                    image.save(output, format="PNG", compress_level=1)
                    return key, output.getvalue()
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            return key, None
    return None, None


def mod_folder_snapshot(folders) -> frozenset[tuple[str, str]]:
    """The mod folder names inside each folder. A new or deleted mod shows up as a change."""
    names: set[tuple[str, str]] = set()
    for folder in folders:
        if not folder:
            continue
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir():
                            names.add((str(folder), entry.name))
                    except OSError:
                        continue
        except OSError:
            continue
    return frozenset(names)


@dataclass
class PackStatus:
    """What PLAY NOW will launch, compared with Progression."""
    kind: str        # ready, extras, changed, download, loading
    headline: str
    details: list[str] = field(default_factory=list)


def pack_status(result: "ScanResult | None") -> PackStatus:
    if result is None or not result.required:
        return PackStatus("loading", "Checking your mods…", ["Your mod lists are still loading."])
    pack = set(result.required)
    dlc_skipped = set(result.dlc_exclusions)
    to_download = (set(result.missing_ids) | set(result.unregistered_ids)) & pack
    turned_off = ((set(result.disabled_ids) & pack) - set(result.always_enabled_ids)) - dlc_skipped
    extras = (set(result.always_enabled_ids) & set(result.installed_ids)) - pack
    loading = len(pack - dlc_skipped - turned_off - to_download)
    # Homebrew packs change what "the pack" is; plain Progression keeps its usual wording.
    name = getattr(result, "pack_name", "Progression") or "Progression"
    if name == "Progression":
        full, from_pack, pack_mods, outside = "Progression pack", "the Progression pack", "Progression mods", "aren't in Progression"
    else:
        full = name
        from_pack = "your pack" if name == "Progression + homebrew" else name
        pack_mods, outside = "mods from your pack", "aren't in your pack"

    def mods(count: int) -> str:
        return f"{count} mod{'s' if count != 1 else ''}"

    def are(count: int) -> str:
        return "is" if count == 1 else "are"

    missing, inactive, additional = len(to_download), len(turned_off), len(extras)
    extra_text = f"{additional} additional {'mod is' if additional == 1 else 'mods are'} Active"
    if missing or inactive:
        lead = missing or inactive
        parts = [f"{mods(lead)} from {from_pack} {are(lead)} {'missing' if missing else 'inactive'}"]
        if missing and inactive:
            parts.append(f"{inactive} {are(inactive)} inactive")
        if extras:
            parts.append("and " + extra_text)
        headline = ", ".join(parts) + "."
        kind = "download" if missing else "changed"
    elif extras:
        kind, headline = "extras", f"{full} fully installed, plus {extra_text}."
    else:
        kind, headline = "ready", f"{full} fully installed!"

    details = [f"{loading} of {len(pack)} {pack_mods} will load."]
    if to_download:
        details.append(f"{mods(len(to_download))} still need downloading. Use the buttons by Missing Mods, or PLAY NOW, to get them.")
    if turned_off:
        details.append(f"{mods(len(turned_off))} from {from_pack} {are(len(turned_off))} installed but inactive.")
    if extras:
        details.append(f"{mods(len(extras))} that {outside} {are(len(extras))} Active.")
    if dlc_skipped:
        details.append(f"{mods(len(dlc_skipped))} skipped because of your DLC choices.")
    if kind == "ready":
        details.insert(0, "Your active list matches Progression exactly." if name == "Progression"
                       else f"Your active list matches {from_pack} exactly.")
    return PackStatus(kind, headline, details)


class PackStatusLine(tk.Canvas):
    """The pack status under PLAY NOW: an icon and a right-aligned sentence, coloured by how the next launch
    compares with Progression. Long sentences wrap onto a second line."""

    # Same colours as PLAY NOW: green ready, blue your own changes on top, yellow missing.
    COLORS = {"ready": "#62d05b", "extras": "#71a6f0", "changed": "#71a6f0", "download": "#e8c33c", "loading": "#9aa5b1"}
    LINE_HEIGHT = 20
    HEIGHT = 22

    def __init__(self, parent: tk.Widget) -> None:
        super().__init__(parent, height=self.HEIGHT, width=1, bg=Rim.BG, highlightthickness=0, bd=0)
        self.status_kind = "loading"
        self.status_text = ""
        self.font = tkfont.Font(family=UI_FONT, size=10, weight="bold")
        self.bind("<Configure>", lambda _event: self._draw())

    def set_status(self, kind: str, text: str) -> None:
        if (kind, text) != (self.status_kind, self.status_text):
            self.status_kind, self.status_text = kind, text
            self._draw()

    def _draw_icon(self, x: float, cy: float) -> None:
        name = "check" if self.status_kind == "ready" else self.status_kind
        self.create_image(x + 6, cy, image=ui_glyph(self, name if self.status_kind in self.COLORS else "loading"))

    def wrap_lines(self, room: int) -> list[str]:
        """Split the sentence into at most two lines that fit, breaking after commas first."""
        text = self.status_text
        if self.font.measure(text) <= room:
            return [text]
        words = text.split(" ")
        best = None
        for index in range(1, len(words)):
            first, second = " ".join(words[:index]), " ".join(words[index:])
            if self.font.measure(first) > room:
                break
            if self.font.measure(second) <= room:
                score = (0 if first.endswith(",") else 1, abs(self.font.measure(first) - self.font.measure(second)))
                if best is None or score < best[0]:
                    best = (score, [first, second])
        if best:
            return best[1]
        lines = []
        for part in (" ".join(words[:max(1, len(words) // 2)]), " ".join(words[max(1, len(words) // 2):])):
            while part and self.font.measure(part) > room and len(part) > 4:
                part = part[:-2].rstrip() + "…"
            if part:
                lines.append(part)
        return lines

    def _draw(self) -> None:
        self.delete("all")
        if not self.status_text:
            return
        width = self.winfo_width()
        room = max(width - 24, 60)
        lines = self.wrap_lines(room)
        height = max(self.HEIGHT, self.LINE_HEIGHT * len(lines) + 2)
        if int(self.cget("height")) != height:
            self.configure(height=height)
        color = self.COLORS.get(self.status_kind, Rim.BODY) if self.status_kind != "loading" else "#c7d0d6"
        right = max(width, 1) - 1
        for row, line in enumerate(lines):
            cy = self.HEIGHT / 2 + row * self.LINE_HEIGHT
            self.create_text(right, cy, text=line, anchor="e", font=self.font, fill=color)
        self._draw_icon(right - self.font.measure(lines[0]) - 20, self.HEIGHT / 2)


def blend_color(base: str, overlay: str, amount: float) -> str:
    """Mix two #rrggbb colours; amount 0 keeps base, 1 gives overlay."""
    a = [int(base[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(overlay[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * amount):02x}" for x, y in zip(a, b))


@dataclass(slots=True)
class LibraryEntry:
    iid: str
    record: tuple
    display: dict
    search_text: str
    words: tuple[str, ...]


class ModListView(tk.Frame):
    """A mod list drawn on a canvas, so consecutive rows can share one zone overlay.

    It keeps the small part of the ttk.Treeview API the launcher uses (rows by iid,
    values, tags, selection, yview), and adds a category per row (pack, extra or
    game) and a source icon (Steam Workshop or local folder) per row.
    """

    ROW_HEIGHT = 30
    HEADER_HEIGHT = 32
    ICON_SLOT = 28
    STATUS_SLOT = 24
    BACKGROUND = Rim.PANEL
    HEADER_BACKGROUND = Rim.PANEL_HEADER
    STATUS_LABELS = {"check": "In Progression", "caution": "Not in Progression", "disabled": "Disabled",
                     "homebrew": "Homebrew", "unpacked": "Removed by homebrew",
                     "missing": "Missing", "resubscribe": "Needs re-subscribe", "game": "Game / DLC"}

    def __init__(self, parent, columns, headings, widths, stretch="title", *, source_command=None,
                 empty_text="Nothing to show", min_rows: int | None = None, show_header: bool = True) -> None:
        super().__init__(parent, bg=self.BACKGROUND, highlightthickness=0, bd=0)
        self.columns = tuple(columns)
        self.headings = dict(headings)
        self.heading_commands: dict[str, object] = {}
        self.widths = dict(widths)
        self.stretch = stretch
        self.source_command = source_command
        self.default_empty_text = empty_text
        self.empty_text = "Loading library…"
        self.min_rows = min_rows
        self._rows: dict[str, dict] = {}
        self._order: list[str] = []
        self._index: dict[str, int] = {}
        self._selection: list[str] = []
        self._anchor: str | None = None
        self._focus: str | None = None
        self._top = 0
        self._tags: dict[str, dict[str, str]] = {}
        self._yscrollcommand = None
        self._redraw_pending = False
        self._painted = {}
        self._painted_top = 0
        self._resize_items = {}
        self._empty_item = None
        self._scrollbar_range = None
        self._source_cursor = False
        self._tooltip_timer = None
        self._natural_widths = {}
        self._text_cache: dict[tuple[str, int, str], str] = {}
        self._tooltip: tk.Toplevel | None = None
        self._tooltip_key: tuple[str, str] | None = None
        self.drop_command = None
        self._press: tuple[int, int] | None = None
        self._dragging = False
        self._drag_label: tk.Toplevel | None = None
        self._pending_single: str | None = None
        self._clicked_row: str | None = None
        self.font = tkfont.Font(family=UI_FONT, size=10)
        self.header_font = tkfont.Font(family=UI_FONT, size=9, weight="bold")

        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        self.header = tk.Canvas(self, width=120, height=self.HEADER_HEIGHT, bg=self.HEADER_BACKGROUND, highlightthickness=0, bd=0)
        if show_header:
            self.header.grid(row=0, column=0, sticky="ew")
        self.body = tk.Canvas(self, width=120, height=120, bg=self.BACKGROUND, highlightthickness=1,
                              highlightbackground=self.BACKGROUND, highlightcolor=Rim.SELECT_EDGE, bd=0, takefocus=1)
        self.body.grid(row=1, column=0, sticky="nsew")
        if min_rows is not None:
            self.body.configure(height=self.ROW_HEIGHT * max(1, min_rows))

        self.header.bind("<Configure>", lambda _e: self._draw_header())
        self.header.bind("<Button-1>", self._header_click)
        self.body.bind("<Configure>", lambda _e: self._schedule_redraw())
        self.body.bind("<Button-1>", self._click)
        self.body.bind("<Shift-Button-1>", lambda e: self._click(e, extend=True))
        self.body.bind("<Command-Button-1>" if sys.platform == "darwin" else "<Control-Button-1>",
                       lambda e: self._click(e, toggle=True))
        self.body.bind("<Motion>", self._motion)
        self.body.bind("<B1-Motion>", self._drag_motion)
        self.body.bind("<ButtonRelease-1>", self._drag_release)
        self.body.bind("<Leave>", lambda _e: self._hide_tooltip())
        self.body.bind("<MouseWheel>", self._wheel)
        self.body.bind("<Button-4>", lambda _e: self.yview("scroll", -3, "units"))
        self.body.bind("<Button-5>", lambda _e: self.yview("scroll", 3, "units"))
        self.body.bind("<Home>", lambda e: self._step(-len(self._order), e))
        self.body.bind("<End>", lambda e: self._step(len(self._order), e))
        self.body.bind("<Prior>", lambda e: self._step(-max(1, self.body.winfo_height() // self.ROW_HEIGHT), e))
        self.body.bind("<Next>", lambda e: self._step(max(1, self.body.winfo_height() // self.ROW_HEIGHT), e))
        self.body.bind("<Up>", lambda e: self._step(-1, e))
        self.body.bind("<Down>", lambda e: self._step(1, e))
        self.body.bind("<Shift-Up>", lambda e: self._step(-1, e, extend=True))
        self.body.bind("<Shift-Down>", lambda e: self._step(1, e, extend=True))

    # --- Treeview-compatible API -------------------------------------------------
    def bind(self, sequence=None, func=None, add=None):
        return self.body.bind(sequence, func, add)

    def configure(self, cnf=None, **kwargs):
        if isinstance(cnf, dict):
            kwargs = {**cnf, **kwargs}
            cnf = None
        if "yscrollcommand" in kwargs:
            self._yscrollcommand = kwargs.pop("yscrollcommand")
            self._scrollbar_range = None
            self._update_scrollbar()
        kwargs.pop("xscrollcommand", None)
        if kwargs or cnf is not None:
            return super().configure(cnf, **kwargs)
        return None

    config = configure

    def heading(self, column, text=None, command=None, **_kwargs):
        if text is not None:
            self.headings[column] = text
        if command is not None:
            self.heading_commands[column] = command
        self._draw_header()

    def column(self, column, width=None, **_kwargs):
        if width is not None:
            self.widths[column] = width
            self.invalidate_paint()

    def tag_configure(self, tag, **kwargs):
        self._tags.setdefault(tag, {}).update(kwargs)
        self.invalidate_paint()

    def invalidate_paint(self):
        self.body.delete("all")
        self._empty_item = None
        self._painted.clear()
        self._resize_items.clear()
        self._schedule_redraw()

    def replace_rows(self, rows):
        """Commit the visible rows in display order with one index rebuild and repaint."""
        first = self.identify_row(0)
        offset = self._top % self.ROW_HEIGHT
        self._rows = rows
        self._order = list(rows)
        self._index = {iid: index for index, iid in enumerate(rows)}
        if self._top and first in self._index:
            self._top = self._index[first] * self.ROW_HEIGHT + offset
        self._selection = [iid for iid in self._selection if iid in rows]
        if self._focus not in rows:
            self._focus = None
        if self._anchor not in rows:
            self._anchor = None
        self._hide_tooltip()
        self._schedule_redraw()

    def item(self, iid, option):
        return self._rows[iid].get(option)

    def exists(self, iid) -> bool:
        return iid in self._rows

    def get_children(self, _item="") -> tuple[str, ...]:
        return tuple(self._order)

    def selection(self) -> tuple[str, ...]:
        return tuple(sorted(self._selection, key=self._index.__getitem__))

    def selection_set(self, *items):
        self._selection = [iid for iid in self._flatten(items) if iid in self._rows]
        if self._selection:
            self._anchor = self._focus = self._selection[0]
        self._schedule_redraw()

    def selection_remove(self, *items):
        removed = set(self._flatten(items))
        self._selection = [iid for iid in self._selection if iid not in removed]
        self._schedule_redraw()

    def focus(self, iid=None):
        if iid is None:
            return self._focus or ""
        self._focus = iid
        return None

    def focus_set(self):
        self.body.focus_set()

    def identify_row(self, y) -> str:
        index = int((y + self._top) // self.ROW_HEIGHT)
        return self._order[index] if 0 <= index < len(self._order) and y >= 0 else ""

    def see(self, iid):
        index = self._index.get(iid)
        if index is None:
            return
        height = max(1, self.body.winfo_height())
        y = index * self.ROW_HEIGHT
        if y < self._top:
            self._set_top(y)
        elif y + self.ROW_HEIGHT > self._top + height:
            self._set_top(y + self.ROW_HEIGHT - height)

    def yview(self, *args):
        height = max(1, self.body.winfo_height())
        total = max(1, len(self._order) * self.ROW_HEIGHT)
        if not args:
            return (self._top / total, min(1.0, (self._top + height) / total))
        if args[0] == "moveto":
            self._set_top(float(args[1]) * total)
        elif args[0] == "scroll":
            step = self.ROW_HEIGHT if args[2] == "units" else max(self.ROW_HEIGHT, height - self.ROW_HEIGHT)
            self._set_top(self._top + int(args[1]) * step)
        return None

    def yview_moveto(self, fraction):
        self.yview("moveto", fraction)

    # --- sizing ----------------------------------------------------------------
    def fit_rows(self, row_count: int, max_rows: int) -> None:
        """Ask for just enough height for the rows, up to max_rows."""
        rows = max(1, min(row_count, max_rows))
        height = rows * self.ROW_HEIGHT + 4
        if int(self.body.cget("height")) != height:
            self.body.configure(height=height)

    # --- internals ---------------------------------------------------------------
    @staticmethod
    def _flatten(items) -> list[str]:
        flat: list[str] = []
        for item in items:
            if isinstance(item, (list, tuple)):
                flat.extend(item)
            elif isinstance(item, str):
                flat.append(item)
        return flat

    def _schedule_redraw(self):
        if not self._redraw_pending:
            self._redraw_pending = True
            self.after_idle(self._redraw)

    def _set_top(self, top):
        height = max(1, self.body.winfo_height())
        total = len(self._order) * self.ROW_HEIGHT
        top = int(max(0, min(top, total - height)))
        if top != self._top:
            self._top = top
            self._hide_tooltip()
            self._schedule_redraw()
        else:
            self._update_scrollbar()

    def _update_scrollbar(self):
        if self._yscrollcommand:
            first, last = self.yview()
            if self._scrollbar_range != (first, last):
                self._scrollbar_range = (first, last)
                self._yscrollcommand(first, last)

    def _layout(self, width: int) -> dict[str, tuple[int, int]]:
        left, right = 12, width - 10
        fixed = sum(self.widths.get(column, 80) for column in self.columns if column != self.stretch)
        stretch_width = max(80, right - left - fixed)
        spans, x = {}, left
        for column in self.columns:
            span = stretch_width if column == self.stretch else self.widths.get(column, 80)
            spans[column] = (x, x + span)
            x += span
        return spans

    def _fit_text(self, text: str, width: int, font) -> str:
        key = (text, width, str(font))
        cached = self._text_cache.get(key)
        if cached is not None:
            return cached
        fitted = text
        if width <= 8:
            fitted = ""
        else:
            measure_key = (text, str(font))
            natural = self._natural_widths.get(measure_key)
            if natural is None:
                natural = font.measure(text)
                if len(self._natural_widths) >= 6000:
                    self._natural_widths.clear()
                self._natural_widths[measure_key] = natural
            if natural <= width:
                return text
        if fitted:
            low, high = 0, len(text)
            while low < high:
                mid = (low + high + 1) // 2
                if font.measure(text[:mid] + "…") <= width: low = mid
                else: high = mid - 1
            fitted = text[:low].rstrip() + "…"
        if len(self._text_cache) > 6000: self._text_cache.clear()
        self._text_cache[key] = fitted
        return fitted

    def _draw_header(self):
        canvas = self.header
        canvas.delete("all")
        width = max(1, canvas.winfo_width())
        for column, (x0, x1) in self._layout(width).items():
            text_x = x0 + (self.STATUS_SLOT + self.ICON_SLOT if column == self.stretch else 0)
            label = self._fit_text(self.headings.get(column, column), x1 - text_x - 6, self.header_font)
            canvas.create_text(text_x, self.HEADER_HEIGHT // 2, text=label, anchor="w", fill=Rim.MUTED, font=self.header_font)

    def _header_click(self, event):
        for column, (x0, x1) in self._layout(max(1, self.header.winfo_width())).items():
            if x0 <= event.x < x1 and column in self.heading_commands:
                self.heading_commands[column]()
                return

    def _redraw(self):
        self._redraw_pending = False
        if not self.winfo_exists():
            return
        canvas = self.body
        width, height = max(1, canvas.winfo_width()), max(1, canvas.winfo_height())
        total = len(self._order) * self.ROW_HEIGHT
        self._top = int(max(0, min(self._top, total - height)))
        self._update_scrollbar()
        first = self._top // self.ROW_HEIGHT
        last = min(len(self._order), (self._top + height) // self.ROW_HEIGHT + 1)
        for index in self._painted.keys() - range(first, last):
            canvas.delete(f"row{index}")
            del self._painted[index]
            self._resize_items.pop(index, None)
        if not self._order:
            if self._empty_item is None:
                self._empty_item = canvas.create_text(0, 0, fill=Rim.DIM, font=self.font)
            canvas.coords(self._empty_item, width // 2, min(height, self.ROW_HEIGHT) // 2 + 2)
            canvas.itemconfigure(self._empty_item, text=self.empty_text)
            return
        if self._empty_item is not None:
            canvas.delete(self._empty_item)
            self._empty_item = None
        if self._painted_top != self._top:
            canvas.move("all", 0, self._painted_top - self._top)
            self._painted_top = self._top
        selected = set(self._selection)
        left, right = 4, width - 5
        spans = self._layout(width)
        for index in range(first, last):
            iid = self._order[index]
            row = self._rows[iid]
            tag = f"row{index}"
            appearance = (row, iid in selected, width)
            if self._painted.get(index) == appearance:
                continue
            if (index in self._resize_items and self.columns[-1] == self.stretch
                    and self._painted[index][:2] == appearance[:2]):
                # Only the trailing title and the right edge can change when the viewport widens.
                background, title_item, old_title = self._resize_items[index]
                if background:
                    y = index * self.ROW_HEIGHT - self._top
                    inset = 2 if iid in selected else 0
                    canvas.coords(background, left, y + inset, right, y + self.ROW_HEIGHT - inset)
                x0, x1 = spans[self.stretch]
                title = self._fit_text(str(row["values"][-1]), x1 - x0 - self.STATUS_SLOT - self.ICON_SLOT - 8, self.font)
                if title != old_title:
                    canvas.itemconfigure(title_item, text=title)
                    self._resize_items[index] = background, title_item, title
                self._painted[index] = appearance
                continue
            if index in self._painted:
                canvas.delete(tag)
                self._resize_items.pop(index, None)
            self._painted[index] = appearance
            y = index * self.ROW_HEIGHT - self._top
            mid = y + self.ROW_HEIGHT // 2
            background = None
            if iid in selected:
                background = canvas.create_rectangle(left, y + 2, right, y + self.ROW_HEIGHT - 2, tags=tag, fill=Rim.SELECT, outline=Rim.SELECT_EDGE)
            elif index % 2:
                background = canvas.create_rectangle(left, y, right, y + self.ROW_HEIGHT, tags=tag, fill=Rim.ROW_ALT, outline="")
            foreground = "#ffffff" if iid in selected else Rim.BODY
            for style_tag in row["tags"]:
                if iid not in selected:
                    foreground = self._tags.get(style_tag, {}).get("foreground", foreground)
            for column, value in zip(self.columns, row["values"]):
                x0, x1 = spans[column]
                if column == self.stretch:
                    self.draw_status(canvas, row.get("status"), x0 + 2, mid, tag)
                    x0 += self.STATUS_SLOT
                    self._draw_source(canvas, x0 + 2, mid, row.get("source"), row.get("dual"), tag)
                    x0 += self.ICON_SLOT
                text = self._fit_text(str(value), x1 - x0 - 8, self.font)
                fill = foreground if column == self.stretch or iid in selected else blend_color(foreground, self.BACKGROUND, 0.18)
                item = canvas.create_text(x0, mid, text=text, anchor="w", tags=tag, fill=fill, font=self.font)
                if column == self.stretch:
                    self._resize_items[index] = background, item, text

    @staticmethod
    def draw_status(canvas, status, x, cy, tag=()):
        if status in ModListView.STATUS_LABELS:
            canvas.create_image(x + 8, cy, image=ui_glyph(canvas, status), tags=tag)

    @staticmethod
    def _draw_source(canvas, x, cy, source, dual, tag=()):
        if source:
            name = source + "-dual" if dual else source
            canvas.create_image(x - 2, cy, anchor="w", image=ui_glyph(canvas, name), tags=tag)

    def _hit(self, event) -> tuple[str, str] | None:
        """Which icon is under the pointer: ("status", iid) or ("source", iid)."""
        iid = self.identify_row(event.y)
        if not iid:
            return None
        x0 = self._layout(max(1, self.body.winfo_width()))[self.stretch][0]
        if x0 - 2 <= event.x < x0 + self.STATUS_SLOT and self._rows[iid].get("status_text"):
            return ("status", iid)
        source_x = x0 + self.STATUS_SLOT
        if source_x - 2 <= event.x <= source_x + self.ICON_SLOT and self._rows[iid].get("dual"):
            return ("source", iid)
        return None

    def _source_hit(self, event) -> str | None:
        hit = self._hit(event)
        return hit[1] if hit and hit[0] == "source" else None

    def _motion(self, event):
        hit = self._hit(event)
        source = bool(hit and hit[0] == "source")
        if source != self._source_cursor:
            self._source_cursor = source
            self.body.configure(cursor="hand2" if source else "")
        if hit != self._tooltip_key:
            self._hide_tooltip()
            if hit:
                self._tooltip_key = hit
                self._tooltip_timer = self.after(350, self._show_tooltip, hit, event.x_root, event.y_root)

    def _show_tooltip(self, hit, x, y):
        self._tooltip_timer = None
        kind, iid = hit
        text = self._rows[iid].get("status_text" if kind == "status" else "tooltip")
        if not text:
            return
        self._tooltip_key = hit
        self._tooltip = tk.Toplevel(self)
        self._tooltip.wm_overrideredirect(True)
        self._tooltip.wm_geometry(f"+{x + 14}+{y + 12}")
        tk.Label(self._tooltip, text=text, justify="left", bg=Rim.TOOLTIP, fg=Rim.TEXT, relief="flat",
                 borderwidth=0, highlightthickness=1, highlightbackground=Rim.TOOLTIP_EDGE, padx=10, pady=6, font=(UI_FONT, 10)).pack()

    def _hide_tooltip(self):
        if self._tooltip_timer is not None:
            self.after_cancel(self._tooltip_timer)
            self._tooltip_timer = None
        if self._tooltip is not None:
            self._tooltip.destroy()
        self._tooltip = None
        self._tooltip_key = None

    def _click(self, event, extend=False, toggle=False):
        self.body.focus_set()
        source_iid = None if (extend or toggle) else self._source_hit(event)
        if source_iid and self.source_command:
            self._hide_tooltip()
            self.source_command(source_iid)
            return "break"
        iid = self.identify_row(event.y)
        if not iid:
            return "break"
        if extend and self._anchor in self._index:
            a, b = sorted((self._index[self._anchor], self._index[iid]))
            self._selection = self._order[a:b + 1]
        elif toggle:
            if iid in self._selection: self._selection.remove(iid)
            else: self._selection.append(iid)
            self._anchor = iid
        elif iid in self._selection and len(self._selection) > 1:
            # Keep a multi-selection so it can be dragged; a plain click narrows it on release.
            self._pending_single = iid
        else:
            self._selection = [iid]
            self._anchor = iid
        self._press = (event.x_root, event.y_root)
        self._dragging = False
        self._clicked_row = iid
        self._focus = iid
        self._schedule_redraw()
        self.body.event_generate("<<TreeviewSelect>>")
        return "break"

    def _drag_motion(self, event):
        if not self._press or not self._selection or self.drop_command is None:
            return
        if not self._dragging and abs(event.x_root - self._press[0]) + abs(event.y_root - self._press[1]) < 8:
            return
        if not self._dragging:
            self._dragging = True
            self._hide_tooltip()
            self._drag_label = tk.Toplevel(self)
            self._drag_label.wm_overrideredirect(True)
            count = len(self._selection)
            tk.Label(self._drag_label, text=f"Move {count} mod{'s' if count != 1 else ''}", bg=Rim.SELECT, fg=Rim.TEXT, highlightthickness=1, highlightbackground=Rim.FOCUS,
                     padx=10, pady=4, font=(UI_FONT, 10)).pack()
            self.body.configure(cursor="fleur")
        if self._drag_label is not None:
            self._drag_label.wm_geometry(f"+{event.x_root + 14}+{event.y_root + 10}")

    def _drag_release(self, event):
        dragging, self._dragging, self._press = self._dragging, False, None
        if self._drag_label is not None:
            self._drag_label.destroy()
            self._drag_label = None
        self.body.configure(cursor="")
        self._source_cursor = False
        if dragging:
            self._pending_single = None
            self._clicked_row = None
            target = self.winfo_containing(event.x_root, event.y_root)
            while target is not None and not isinstance(target, ModListView):
                target = target.master
            if target is not None and target is not self and self.drop_command:
                self.drop_command(self, target)
            return "break"
        if self._pending_single:
            self._selection = [self._pending_single]
            self._anchor = self._pending_single
            self._pending_single = None
            self._schedule_redraw()
            self.body.event_generate("<<TreeviewSelect>>")
        clicked, self._clicked_row = self._clicked_row, None
        if clicked:
            self.body.event_generate("<<ModClicked>>")
        return None

    def _step(self, delta, _event, extend=False):
        if not self._order:
            return "break"
        current = self._index.get(self._focus, -1 if delta > 0 else len(self._order))
        index = max(0, min(len(self._order) - 1, current + delta))
        iid = self._order[index]
        if extend and self._anchor in self._index:
            a, b = sorted((self._index[self._anchor], index))
            self._selection = self._order[a:b + 1]
        else:
            self._selection = [iid]
            self._anchor = iid
        self._focus = iid
        self.see(iid)
        self._schedule_redraw()
        self.body.event_generate("<<TreeviewSelect>>")
        return "break"

    def _wheel(self, event):
        delta = event.delta
        if sys.platform == "darwin":
            units = -delta
        else:
            units = -int(delta / 120) * 3 if abs(delta) >= 120 else (-1 if delta > 0 else 1)
        self.yview("scroll", units, "units")
        return "break"


PACK_BUTTON_IDLE_TEXT = "Look for Progression updates"
PACK_BUTTON_FOUND_TEXT = "Progression updates found! Click to review"
HOMEBREW_BUTTON_FOUND_TEXT = "Homebrew updates found! Click to review"


class ProgressorApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(APP_NAME)
        if sys.platform == "win32":
            self.iconbitmap(default=str(asset_path("assets/launcher.ico")))
        elif sys.platform != "darwin" or not getattr(sys, "frozen", False):
            self.iconphoto(True, ui_glyph(self, "launcher"))
        width = min(1440, max(960, self.winfo_screenwidth() - 96))
        height = min(840, max(580, self.winfo_screenheight() - 100))
        self.geometry(f"{width}x{height}")
        self.minsize(960, 580)
        self.configure(bg=Rim.BG)

        saved_settings = load_settings()
        self.workshop_path = tk.StringVar(
            value=str(saved_settings.get("workshop_path") or default_workshop_path())
        )
        self.local_mods_path = tk.StringVar(
            value=str(startup_local_mods_path(saved_settings.get("local_mods_path"), Path(self.workshop_path.get())))
        )
        self.mods_config_path = tk.StringVar(
            value=str(saved_settings.get("mods_config_path") or default_mods_config_path())
        )
        configured_steamcmd = resolved_executable_path(saved_settings.get("steamcmd_path"))
        detected_steamcmd = configured_steamcmd or find_steamcmd()
        self.steamcmd_path = tk.StringVar(
            value=str(detected_steamcmd or "")
        )
        self.auto_activate_after_download = BooleanVar(value=True)
        self.auto_update_on_launch = BooleanVar(
            value=saved_settings.get("auto_update_on_launch") is True
        )
        self.exclude_cosmetics = BooleanVar(value=saved_settings.get("exclude_cosmetics") is True)
        self.check_pack_on_launch = BooleanVar(value=saved_settings.get("check_pack_on_launch") is not False)
        self.details_side = tk.StringVar(value="left" if saved_settings.get("details_side") == "left" else "right")
        # auto: collapsed at start and opens when you click a mod. open / closed: what you last chose with the handle.
        saved_panel = saved_settings.get("details_panel")
        self.details_panel = tk.StringVar(value=saved_panel if saved_panel in ("auto", "open", "closed") else "auto")
        saved_action = saved_settings.get("missing_mods_action")
        self.missing_mods_action = tk.StringVar(value=saved_action if saved_action in MISSING_MOD_ACTIONS else "ask")
        saved_dlc_exclusions = normalize_excluded_dlcs(saved_settings.get("excluded_dlcs", []))
        self.dlc_choices = {package: BooleanVar(value=package in saved_dlc_exclusions) for package in DLC_PACKAGES}
        self.dlc_checkbuttons = []
        self.current_result: ScanResult | None = None
        self._busy = False
        self.launcher_update: LauncherUpdate | None = None
        self.update_in_progress = False
        self.update_label = tk.StringVar(value="")
        self.current_sort_result: SortResult | None = None
        self.current_rows: list[ModRow] = []
        self.load_order_rows: list[ModRow] = []
        self.library_entries = ([], [], [])
        self.search_matches = {}
        self.last_library_filter = None
        self.mod_search = tk.StringVar(value="")
        self.list_filters: dict[str, set[str]] = {"active": set(), "inactive": set(), "missing": set()}
        self.busy_message = tk.StringVar(value="")
        self.row_item_ids: dict[str, str] = {}
        self.logo_image: tk.PhotoImage | None = None
        self.mod_context_menu: tk.Menu | None = None
        self.mod_search_after_id: str | None = None
        self.main_pane: ttk.PanedWindow | None = None
        self.mod_table_frame: ttk.Frame | None = None
        self.row_records = {}
        self.selected_tree = None
        self.log_visible = False
        self._activity_lock = threading.Lock()
        self._activity_lines = []
        self._activity_scheduled = False
        self.inactive_sort_column = "attention"
        self.inactive_sort_reverse = False
        self.library_summary = tk.StringVar(value="Loading your mod library…")
        self.active_count = tk.StringVar(value="Active")
        self.inactive_count = tk.StringVar(value="Inactive Mods")
        self.missing_count = tk.StringVar(value="Missing Mods")
        self.detail_title = tk.StringVar(value="Select a mod")
        self.detail_subtitle = tk.StringVar(value="Details, requirements and actions")
        self.pack_check_running = False
        self.pending_pack_items: dict[str, WorkshopItem] | None = None
        # Fresh contents of your homebrew collections from the last check: collection ID -> (title, items).
        self.pending_homebrew: dict[str, tuple[str, dict[str, WorkshopItem]]] = {}
        # Mods subscribed again after a removal: the empty-folder sweep leaves them to Steam.
        self.sweep_skip: set[str] = set()
        self.save_mod_titles: dict[str, str] = {}  # Names of mods a loaded save used that are not installed.
        self.pack_button_state = "idle"
        self.pack_spinner: list = []
        self.pack_spinner_index = 0

        self._build_ui()
        # Every window with a title bar (this one, Settings, dialogs) gets the navy title bar.
        for window_class in ("Tk", "Toplevel"):
            self.bind_class(window_class, "<Map>", self.window_mapped, add="+")
        self.protocol("WM_DELETE_WINDOW", self.close_app)
        self.after(1, self.load_installed_on_startup)
        self.folder_snapshot: frozenset | None = None
        self.folder_change_seen: frozenset | None = None
        self.folder_read = None
        self.watched_result = None
        if AUTO_FOLDER_WATCH:
            self.after(FOLDER_WATCH_INTERVAL_MS, self.watch_mod_folders)
        if AUTO_PACK_CHECK and self.check_pack_on_launch.get():
            self.after(400, self.start_pack_update_check)
        if getattr(sys, "frozen", False):
            self.after(600, self.start_update_check)

    def window_mapped(self, event) -> None:
        """Give each new window the navy title bar once, after Tk has finished placing it."""
        window = event.widget
        if isinstance(window, (tk.Tk, tk.Toplevel)) and not getattr(window, "_rim_title_bar", False):
            window._rim_title_bar = True
            window.after_idle(apply_window_title_bar, window)

    def _configure_styles(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        self.configure(bg=Rim.BG)
        images = self._theme_images = {}

        def box(name, fill, edge, *, radius=Rim.RADIUS):
            small = rim_box_image(self, fill, edge, radius=radius)
            images[name] = stretch_skin(self, small, 192, 40)
            return images[name]

        def element(name, states, border, **options):
            default, *rest = states
            style.element_create(name, "image", default, *rest, border=border, sticky="nsew", **options)

        # Buttons: slate fill, thin grey edge, small rounded corners. Hover brightens the edge like RimWorld.
        for key, fill, edge, hover, hover_edge in (
            ("Button", Rim.BUTTON, Rim.BUTTON_EDGE, Rim.BUTTON_HOVER, Rim.BUTTON_HOVER_EDGE),
            ("Accent", Rim.ACCENT, Rim.ACCENT_EDGE, Rim.ACCENT_HOVER, Rim.FOCUS),
            ("Found", Rim.FOUND, Rim.FOUND_EDGE, Rim.FOUND_HOVER, "#ffd58a"),
            ("Update", "#2365dc", "#8bb7ff", "#2870f3", "#d4e1ff"),
            ("Danger", Rim.DANGER, Rim.DANGER_EDGE, Rim.DANGER_HOVER, Rim.DANGER_HOVER_EDGE),
        ):
            element(f"Rim.{key}.border", (
                box(f"{key}.normal", fill, edge),
                ("disabled", box(f"{key}.disabled", Rim.BUTTON_DISABLED, Rim.BUTTON_DISABLED_EDGE)),
                ("pressed", box(f"{key}.pressed", Rim.BUTTON_PRESSED, hover_edge)),
                ("active", box(f"{key}.hover", hover, hover_edge)),
                ("focus", box(f"{key}.focus", fill, Rim.FOCUS)),
            ), border=Rim.RADIUS + 2, width=16, height=16)
            layout = [(f"Rim.{key}.border", {"sticky": "nsew", "children": [
                ("Button.padding", {"sticky": "nsew", "children": [("Button.label", {"sticky": "nsew"})]})]})]
            for name in {"Button": ("TButton",), "Accent": ("Accent.TButton", "CompactAccent.TButton", "PanelAccent.TButton", "RowAccent.TButton"),
                         "Found": ("PackFound.TButton",), "Update": ("LauncherUpdate.TButton",),
                         "Danger": ("PanelDanger.TButton",)}[key]:
                style.layout(name, layout)

        # Text fields: dark fill, grey edge, cyan edge while typing.
        element("Rim.Field.border", (
            box("Field.normal", Rim.FIELD, Rim.FIELD_EDGE, radius=2),
            ("disabled", box("Field.disabled", Rim.BUTTON_DISABLED, Rim.BUTTON_DISABLED_EDGE, radius=2)),
            ("focus", box("Field.focus", Rim.FIELD, Rim.FOCUS, radius=2)),
        ), border=4, width=16, height=16)
        style.layout("TEntry", [("Rim.Field.border", {"sticky": "nsew", "children": [
            ("Entry.padding", {"sticky": "nsew", "children": [("Entry.textarea", {"sticky": "nsew"})]})]})])
        arrow = Canvas2D(20, 14)
        arrow.line([(6, 5), (10, 9), (14, 5)], 1.8, Rim.MUTED)
        images["Combo.arrow"] = arrow.photo(self)
        style.element_create("Rim.Combobox.downarrow", "image", images["Combo.arrow"], sticky="")
        style.layout("TCombobox", [("Rim.Field.border", {"sticky": "nsew", "children": [
            ("Rim.Combobox.downarrow", {"side": "right", "sticky": "ns"}),
            ("Combobox.padding", {"sticky": "nsew", "children": [("Combobox.textarea", {"sticky": "nsew"})]})]})])

        # The platform fills large panels in one pass. An image element tiles its
        # center across the entire panel, even when children cover most of it.
        style.layout("Panel.TFrame", style.layout("TFrame"))

        # The trough spans the full viewport and is painted on every scroll.
        # Clam fills it directly and keeps the thumb's hit area usable.
        style.layout("Vertical.TScrollbar", [("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [
            ("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nsew"})]})])
        style.configure("Vertical.TScrollbar", arrowsize=12, gripcount=0, background=Rim.SCROLL_THUMB,
                        troughcolor=Rim.SCROLL_TRACK, bordercolor=Rim.PANEL,
                        lightcolor=Rim.SCROLL_THUMB, darkcolor=Rim.SCROLL_THUMB)
        for option in ("background", "lightcolor", "darkcolor"):
            style.map("Vertical.TScrollbar", **{option: [("pressed", Rim.SCROLL_THUMB_HOVER),
                                                        ("active", Rim.SCROLL_THUMB_HOVER)]})

        # Check boxes and radio buttons, drawn the way RimWorld draws them: a green tick or a red cross.
        def check_image(on: bool, disabled: bool) -> tk.PhotoImage:
            canvas = Canvas2D(26, 18)
            canvas.rounded_rect(1, 1, 18, 18, 3, Rim.BUTTON_DISABLED if disabled else Rim.FIELD,
                                Rim.BUTTON_DISABLED_EDGE if disabled else Rim.BUTTON_EDGE)
            if on:
                canvas.line([(5, 9.5), (8.3, 13), (14.2, 5.6)], 2.6, "#4f7a45" if disabled else "#5fd35a")
            else:
                color = "#6a4744" if disabled else "#d2483f"
                canvas.line([(6, 6), (13, 13)], 2.2, color)
                canvas.line([(13, 6), (6, 13)], 2.2, color)
            return canvas.photo(self)

        def radio_image(on: bool, disabled: bool) -> tk.PhotoImage:
            canvas = Canvas2D(26, 18)
            canvas.circle(9.5, 9.5, 8, Rim.BUTTON_DISABLED if disabled else Rim.FIELD,
                          Rim.BUTTON_DISABLED_EDGE if disabled else Rim.BUTTON_EDGE)
            if on:
                canvas.circle(9.5, 9.5, 4, Rim.DIM if disabled else Rim.FOCUS)
            return canvas.photo(self)

        for key, draw in (("Check", check_image), ("Radio", radio_image)):
            for on in (True, False):
                for disabled in (True, False):
                    images[f"{key}.{on}.{disabled}"] = draw(on, disabled)
            element(f"Rim.{key}.indicator", (
                images[f"{key}.False.False"],
                ("selected disabled", images[f"{key}.True.True"]),
                ("disabled", images[f"{key}.False.True"]),
                ("selected", images[f"{key}.True.False"]),
            ), border=0)
            widget = "Checkbutton" if key == "Check" else "Radiobutton"
            style.layout(f"T{widget}", [(f"{widget}.padding", {"sticky": "nsew", "children": [
                (f"Rim.{key}.indicator", {"side": "left", "sticky": ""}),
                (f"{widget}.focus", {"side": "left", "sticky": "w", "children": [(f"{widget}.label", {"sticky": "nsew"})]})]})])

        base_font = (UI_FONT, 10)
        style.configure(".", background=Rim.BG, foreground=Rim.BODY, fieldbackground=Rim.FIELD, font=base_font,
                        selectbackground=Rim.SELECT, selectforeground=Rim.TEXT, insertcolor=Rim.TEXT,
                        bordercolor=Rim.PANEL_EDGE, lightcolor=Rim.BG, darkcolor=Rim.BG, troughcolor=Rim.SCROLL_TRACK)
        style.configure("TFrame", background=Rim.BG)
        style.configure("Panel.TFrame", background=Rim.PANEL, bordercolor=Rim.PANEL_EDGE,
                        lightcolor=Rim.PANEL_EDGE, darkcolor=Rim.PANEL_EDGE, relief="solid", borderwidth=1)
        style.configure("TLabel", background=Rim.BG, foreground=Rim.BODY)
        style.configure("TLabelframe", background=Rim.PANEL, padding=12)
        style.configure("TLabelframe.Label", background=Rim.BG, foreground=Rim.GOLD, font=(UI_FONT, 10, "bold"))
        style.configure("TButton", foreground=Rim.TEXT, padding=(12, 6), anchor="center", font=base_font, width=-6)
        style.map("TButton", foreground=[("disabled", Rim.DIM), ("active", Rim.TEXT)])
        for name in ("Accent.TButton", "CompactAccent.TButton", "PackFound.TButton", "LauncherUpdate.TButton"):
            style.map(name, foreground=[("disabled", Rim.DIM), ("!disabled", Rim.TEXT)])
        style.configure("LauncherUpdate.TButton", font=(UI_FONT, 11, "bold"), padding=(14, 8))
        style.configure("Accent.TButton", foreground=Rim.TEXT)
        style.configure("Compact.TButton", padding=(8, 6))
        style.configure("Small.TButton", padding=(8, 2), font=(UI_FONT, 9))
        style.configure("Row.TButton", padding=(9, 3), font=(UI_FONT, 9))
        style.configure("RowAccent.TButton", padding=(9, 3), font=(UI_FONT, 9))
        style.map("RowAccent.TButton", foreground=[("disabled", Rim.DIM), ("!disabled", Rim.TEXT)])
        style.configure("Row.TLabel", background=Rim.PANEL, foreground=Rim.TEXT, font=(UI_FONT, 10))
        style.configure("RowNote.TLabel", background=Rim.PANEL, foreground=Rim.MUTED, font=(UI_FONT, 9))
        style.configure("RowHead.TLabel", background=Rim.PANEL, foreground=Rim.GOLD, font=(UI_FONT, 9, "bold"))
        style.configure("RowGroup.TLabel", background=Rim.PANEL, foreground=Rim.TEXT, font=(UI_FONT, 11, "bold"))
        style.configure("CompactAccent.TButton", padding=(9, 6))
        style.configure("PackFound.TButton", padding=(8, 6))
        style.configure("PackCheck.TButton", padding=(9, 6))
        style.configure("Big.TButton", padding=(18, 8), font=(UI_FONT, 11, "bold"))
        style.configure("TCheckbutton", background=Rim.BG, foreground=Rim.BODY, padding=(0, 2))
        style.configure("TRadiobutton", background=Rim.BG, foreground=Rim.BODY, padding=(0, 2))
        for name in ("TCheckbutton", "TRadiobutton"):
            style.map(name, background=[("active", Rim.BG)], foreground=[("disabled", Rim.DIM), ("active", Rim.TEXT)])
        style.configure("TEntry", foreground=Rim.TEXT, padding=(7, 5))
        style.configure("TCombobox", foreground=Rim.TEXT, padding=(7, 4), background=Rim.FIELD, arrowcolor=Rim.MUTED,
                        bordercolor=Rim.FIELD, lightcolor=Rim.FIELD, darkcolor=Rim.FIELD, arrowsize=13)
        style.map("TCombobox", foreground=[("readonly", Rim.TEXT)], fieldbackground=[("readonly", Rim.FIELD)],
                  selectbackground=[("readonly", Rim.FIELD)], selectforeground=[("readonly", Rim.TEXT)],
                  background=[("active", Rim.FIELD), ("pressed", Rim.FIELD)], arrowcolor=[("active", Rim.TEXT)])
        self.option_add("*TCombobox*Listbox.background", Rim.PANEL)
        self.option_add("*TCombobox*Listbox.foreground", Rim.BODY)
        self.option_add("*TCombobox*Listbox.selectBackground", Rim.SELECT)
        self.option_add("*TCombobox*Listbox.selectForeground", Rim.TEXT)
        self.option_add("*TCombobox*Listbox.font", base_font)
        style.configure("Treeview", background=Rim.PANEL, foreground=Rim.BODY, fieldbackground=Rim.PANEL, bordercolor=Rim.PANEL_EDGE,
                        lightcolor=Rim.PANEL, darkcolor=Rim.PANEL, borderwidth=0, rowheight=30)
        style.configure("Treeview.Heading", background=Rim.PANEL_HEADER, foreground=Rim.MUTED, padding=(8, 8), relief="flat",
                        font=(UI_FONT, 9, "bold"))
        style.map("Treeview", background=[("selected", Rim.SELECT)], foreground=[("selected", Rim.TEXT)])
        style.configure("Section.TLabel", foreground=Rim.MUTED, font=(UI_FONT, 9, "bold"))
        style.configure("TPanedwindow", background=Rim.BG)
        style.configure("Sash", sashthickness=8, gripcount=0, background=Rim.BG, lightcolor=Rim.BG, bordercolor=Rim.BG)
        style.configure("Muted.TLabel", foreground=Rim.MUTED)
        style.configure("Title.TLabel", font=(UI_FONT, 13), foreground=Rim.TEXT)
        style.configure("Panel.TLabel", background=Rim.PANEL, foreground=Rim.BODY)
        style.configure("PanelMuted.TLabel", background=Rim.PANEL, foreground=Rim.MUTED)
        style.configure("PanelTitle.TLabel", background=Rim.PANEL, foreground=Rim.TEXT, font=(UI_FONT, 13))
        style.configure("PanelDanger.TButton", foreground="#f3d6d2")
        style.configure("TScrollbar", troughcolor=Rim.SCROLL_TRACK)
        style.configure("Panel.TCheckbutton", background=Rim.PANEL)
        style.configure("Panel.TCombobox", foreground=Rim.TEXT, padding=(7, 3), arrowsize=13)
        # Rounded images leave their corners to the widget background, which clam would otherwise turn light grey
        # for disabled or hovered widgets. Pin it to the colour each widget sits on.
        every_state = ("disabled", "active", "pressed", "focus", "readonly", "selected", "alternate", "!disabled")
        for name, color in (("TButton", Rim.BG), ("Accent.TButton", Rim.BG), ("CompactAccent.TButton", Rim.BG),
                            ("PackFound.TButton", Rim.BG), ("LauncherUpdate.TButton", "#17345c"), ("Big.TButton", Rim.BG),
                            ("Panel.TButton", Rim.PANEL), ("PanelAccent.TButton", Rim.PANEL), ("PanelDanger.TButton", Rim.PANEL), ("TEntry", Rim.BG),
                            ("Row.TButton", Rim.PANEL), ("RowAccent.TButton", Rim.PANEL),
                            ("TCombobox", Rim.BG), ("TCheckbutton", Rim.BG), ("TRadiobutton", Rim.BG),
                            ("Panel.TCheckbutton", Rim.PANEL)):
            style.configure(name, background=color)
            style.map(name, background=[(state, color) for state in every_state])
        for name, color in (("TCombobox", Rim.BG), ("Panel.TCombobox", Rim.PANEL)):
            style.map(name, fieldbackground=[("readonly", Rim.FIELD)], foreground=[("readonly", Rim.TEXT)],
                      selectbackground=[("readonly", Rim.FIELD)], selectforeground=[("readonly", Rim.TEXT)],
                      background=[(state, color) for state in every_state])

    def _build_ui(self) -> None:
        self._configure_styles()
        self.columnconfigure(0, weight=1)
        self.rowconfigure(4, weight=1)

        header = ttk.Frame(self, padding=(20, 12, 20, 6))
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(2, weight=1)
        logo_path = asset_path("assets/header.png")
        if logo_path.exists():
            self.logo_image = tk.PhotoImage(master=self, file=str(logo_path))
            tk.Label(header, image=self.logo_image, bg=Rim.BG, bd=0).grid(row=0, column=0, rowspan=2, sticky="w")
        else:
            ttk.Label(header, text="PROGRESSION", font=(UI_FONT, 28, "bold"), foreground="#f2b35d").grid(row=0, column=0, rowspan=2, sticky="w")
        self.header = header
        header.bind("<Configure>", lambda _event: self.fit_header())
        header_buttons = ttk.Frame(header)
        header_buttons.grid(row=0, column=3, padx=(8, 12))
        self.pack_update_button = ttk.Button(header_buttons, text=PACK_BUTTON_IDLE_TEXT, command=self.pack_update_button_clicked, style="Compact.TButton")
        self.pack_update_button.pack(side="left", padx=(0, 5))
        HoverTooltip(self.pack_update_button, self.pack_update_tooltip)
        self.pack_update_button.bind("<Configure>", lambda _event: self.after_idle(self.fit_header), add="+")
        self.settings_button = ttk.Button(header_buttons, text="Settings", command=self.show_settings, style="Compact.TButton", width=0)
        self.settings_button.pack(side="left")
        # Refresh rescans the mod folders, for mods downloaded outside the launcher or a Steam download that finished.
        self.refresh_button = IconButton(header_buttons, self.refresh_mod_lists)
        self.refresh_button.pack(side="left", padx=(5, 0))
        HoverTooltip(self.refresh_button, lambda: "Refresh the mod lists\nRescans your mod folders. New or removed mod folders are picked up automatically too.")
        self.play_button = ProgressButton(header, self.play_now)
        self.play_button.configure(width=self.PLAY_WIDTH)
        self.play_button.grid(row=0, column=4, sticky="e")
        self.play_status = pack_status(None)
        HoverTooltip(self.play_button, self.play_button_tooltip)
        # The pack status sits under PLAY NOW, right-aligned with it.
        self.summary_label = PackStatusLine(header)
        self.summary_label.grid(row=1, column=1, columnspan=4, sticky="new", pady=(6, 0))
        self.pack_status_line = self.summary_label
        HoverTooltip(self.summary_label, self.play_button_tooltip)
        self.library_summary.trace_add("write", lambda *_args: self.update_play_status())
        self.operation_label = ttk.Label(header, textvariable=self.busy_message, foreground="#f2b35d", width=1, anchor="e")
        self.operation_label.grid(row=1, column=1, columnspan=4, sticky="new", pady=(6, 0))
        self.operation_label.grid_remove()

        self.update_banner = tk.Frame(header, bg="#17345c", highlightthickness=1,
                                      highlightbackground="#5997ef", highlightcolor="#5997ef")
        self.update_banner.grid(row=2, column=0, columnspan=5, sticky="ew", pady=(8, 3))
        self.update_banner.columnconfigure(0, weight=1)
        tk.Label(self.update_banner, textvariable=self.update_label, bg="#17345c", fg="#f0f6ff",
                 font=(UI_FONT, 12, "bold")).grid(row=0, column=0, sticky="w", padx=14, pady=8)
        self.update_button = ttk.Button(self.update_banner, command=self.choose_launcher_update,
                                        style="LauncherUpdate.TButton")
        self.update_button.grid(row=0, column=1, sticky="e", padx=(8, 10), pady=6)
        self.update_banner.grid_remove()

        self.header_controls = ttk.Frame(self, padding=(20, 8, 20, 4))
        self.header_controls.grid(row=1, column=0, sticky="ew")
        self.header_controls.columnconfigure(0, weight=1)

        # Settings is one window with four tabs, built once and hidden, so the controls inside it
        # keep working while it is closed.
        self.settings_window = tk.Toplevel(self)
        self.settings_window.withdraw()
        self.settings_window.title("Settings")
        self.settings_window.configure(bg=Rim.BG)
        self.settings_window.transient(self)
        self.settings_window.resizable(False, False)
        self.settings_window.protocol("WM_DELETE_WINDOW", self.hide_settings)
        self.settings_window.bind("<Escape>", lambda _event: self.hide_settings())
        self.settings_body = ttk.Frame(self.settings_window, padding=(20, 18, 20, 16))
        self.settings_body.pack(fill="both", expand=True)
        self.settings_body.columnconfigure(0, weight=1)
        self.settings_built = False
        self.settings_tabs = SettingsTabs(self.settings_body)
        self.settings_tabs.grid(row=0, column=0, sticky="nsew")
        tab_padding = (2, 18, 2, 4)
        self.general_tab = ttk.Frame(self.settings_tabs, padding=tab_padding)
        self.locations_tab = ttk.Frame(self.settings_tabs, padding=tab_padding)
        self.homebrew_tab = ttk.Frame(self.settings_tabs, padding=tab_padding)
        self.advanced_frame = ttk.Frame(self.settings_tabs, padding=tab_padding)
        self.advanced_frame.columnconfigure(0, weight=1)
        for tab, label in ((self.general_tab, "General"), (self.locations_tab, "File Locations"),
                           (self.homebrew_tab, "Homebrew Packs"), (self.advanced_frame, "Advanced")):
            self.settings_tabs.add(tab, text=label)
        self.settings_tabs.on_change = self.settings_tab_changed

        self.locations_tab.columnconfigure(0, weight=1)
        ttk.Label(self.locations_tab, text="Where the launcher finds your mods, RimWorld's ModsConfig.xml and SteamCMD. "
                                           "They are detected automatically; change one only if it's wrong.",
                  style="Muted.TLabel", wraplength=600, justify="left").grid(row=0, column=0, sticky="w", pady=(0, 12))
        paths = ttk.Frame(self.locations_tab)
        paths.grid(row=1, column=0, sticky="ew")
        paths.columnconfigure(1, weight=1)
        ttk.Label(paths, text="Steam Workshop Mods").grid(row=0, column=0, sticky="w", padx=(0, 8), pady=4)
        workshop_entry = ttk.Entry(paths, textvariable=self.workshop_path)
        workshop_entry.grid(row=0, column=1, sticky="ew", pady=4)
        workshop_entry.bind("<FocusOut>", lambda _event: self.save_configured_paths())
        ttk.Button(paths, text="Browse", command=self.choose_workshop).grid(row=0, column=2, padx=(8, 0), pady=4)
        ttk.Label(paths, text="ModsConfig").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=4)
        mods_config_entry = ttk.Entry(paths, textvariable=self.mods_config_path)
        mods_config_entry.grid(row=1, column=1, sticky="ew", pady=4)
        mods_config_entry.bind("<FocusOut>", lambda _event: self.save_configured_paths())
        ttk.Button(paths, text="Browse", command=self.choose_mods_config).grid(row=1, column=2, padx=(8, 0), pady=4)
        ttk.Label(paths, text="Local Mods").grid(row=2, column=0, sticky="w", padx=(0, 8), pady=4)
        local_mods_entry = ttk.Entry(paths, textvariable=self.local_mods_path)
        local_mods_entry.grid(row=2, column=1, sticky="ew", pady=4)
        local_mods_entry.bind("<FocusOut>", lambda _event: self.save_configured_paths())
        ttk.Button(paths, text="Browse", command=self.choose_local_mods).grid(row=2, column=2, padx=(8, 0), pady=4)
        ttk.Label(paths, text="SteamCMD").grid(row=3, column=0, sticky="w", padx=(0, 8), pady=4)
        steamcmd_entry = ttk.Entry(paths, textvariable=self.steamcmd_path)
        steamcmd_entry.grid(row=3, column=1, sticky="ew", pady=4)
        steamcmd_entry.bind("<FocusOut>", lambda _event: self.save_configured_paths())
        ttk.Button(paths, text="Browse", command=self.choose_steamcmd).grid(row=3, column=2, padx=(8, 0), pady=4)
        path_actions = ttk.Frame(paths)
        path_actions.grid(row=4, column=0, columnspan=3, sticky="e", pady=(10, 0))
        ttk.Button(path_actions, text="Install SteamCMD", command=self.install_steamcmd_for_user).pack(side="left")
        ttk.Button(path_actions, text="Auto Detect Paths", command=self.auto_detect_paths).pack(side="left", padx=(8, 0))
        options_row = ttk.Frame(self.advanced_frame)
        options_row.grid(row=0, column=0, sticky="w")
        ttk.Checkbutton(
            options_row,
            text="Auto-enable after download",
            variable=self.auto_activate_after_download,
        ).pack(side="left")
        ttk.Checkbutton(
            options_row,
            text="Auto-update on launch",
            variable=self.auto_update_on_launch,
            command=self.save_configured_paths,
        ).pack(side="left", padx=6)
        ttk.Checkbutton(
            options_row,
            text="Exclude Cosmetics pack",
            variable=self.exclude_cosmetics,
            command=self.cosmetics_setting_changed,
        ).pack(side="left", padx=6)
        dlc_options = ttk.Frame(self.advanced_frame)
        dlc_options.grid(row=1, column=0, sticky="w", pady=(8, 0))
        dlc_label = ttk.Label(dlc_options, text="Skip DLC:")
        dlc_label.pack(side="left", padx=(0, 4))
        HoverTooltip(dlc_label, lambda: "Checked DLC and mods that require it are excluded from the live profile, including pinned mods and their dependents. Your pins are remembered.")
        for package, label in DLC_PACKAGES.items():
            checkbox = ttk.Checkbutton(dlc_options, text=label, variable=self.dlc_choices[package], command=self.dlc_setting_changed)
            checkbox.pack(side="left", padx=3)
            self.dlc_checkbuttons.append(checkbox)

        main = ttk.Frame(self)
        self.main_pane = main
        main.grid(row=4, column=0, sticky="nsew", padx=20, pady=(8, 12))
        main.rowconfigure(0, weight=1)

        inspector = ttk.Frame(main, width=self.DETAILS_WIDTH, style="Panel.TFrame", padding=(14, 12, 14, 14))
        inspector.grid_propagate(False)
        inspector.columnconfigure(0, weight=1)
        inspector.rowconfigure(5, weight=1)
        ttk.Label(inspector, text="MOD DETAILS", style="PanelMuted.TLabel").grid(row=0, column=0, sticky="w", pady=(0, 10))
        # The preview sits in a thin frame that spans the panel; narrow images are letterboxed on the darker fill.
        self.detail_preview = tk.Label(inspector, bg=Rim.LOG, bd=0, highlightthickness=1,
                                       highlightbackground=Rim.PANEL_EDGE, highlightcolor=Rim.PANEL_EDGE)
        self.detail_preview.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        self.detail_preview.grid_remove()
        self.detail_placeholder = tk.Label(inspector, text="No preview image", bg=Rim.LOG, fg=Rim.DIM, bd=0, pady=26,
                                           font=(UI_FONT, 9), highlightthickness=1,
                                           highlightbackground=Rim.PANEL_EDGE, highlightcolor=Rim.PANEL_EDGE)
        self.detail_placeholder.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        self.detail_placeholder.grid_remove()
        self.preview_cache: dict[tuple[Path, int, int], tk.PhotoImage | None] = {}
        self.preview_timer = None
        self.preview_read = None
        self.preview_path = None
        self.detail_title_label = ttk.Label(inspector, textvariable=self.detail_title, style="PanelTitle.TLabel", wraplength=250)
        self.detail_title_label.grid(row=2, column=0, sticky="ew")
        # Status and source pills, then a muted "by Author · 1.5, 1.6" byline.
        badges = tk.Frame(inspector, bg=Rim.PANEL)
        badges.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        self.detail_badges = badges
        self.detail_status_pill = tk.Canvas(badges, height=22, width=10, bg=Rim.PANEL, highlightthickness=0, bd=0)
        self.detail_source_pill = tk.Canvas(badges, height=22, width=10, bg=Rim.PANEL, highlightthickness=0, bd=0)
        self.detail_pill_font = tkfont.Font(family=UI_FONT, size=9)
        self.detail_subtitle_label = ttk.Label(inspector, textvariable=self.detail_subtitle, style="PanelMuted.TLabel", wraplength=250)
        self.detail_subtitle_label.grid(row=4, column=0, sticky="ew", pady=(6, 10))
        body = tk.Frame(inspector, bg=Rim.PANEL)
        body.grid(row=5, column=0, sticky="nsew")
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)
        self.detail_text = tk.Text(body, wrap="word", width=27, height=10, bg=Rim.PANEL, fg="#b9c1c8", relief="flat", borderwidth=0,
                                   highlightthickness=0, font=(UI_FONT, 10), state="disabled", cursor="arrow",
                                   padx=0, pady=0, spacing1=1, spacing3=1, tabs=(84,), selectbackground=Rim.SELECT)
        self.detail_text.grid(row=0, column=0, sticky="nsew")
        self.detail_scroll = ttk.Scrollbar(body, orient="vertical", command=self.detail_text.yview)
        def detail_scrolled(first, last):
            self.detail_scroll.set(first, last)
            if float(first) <= 0 and float(last) >= 1:
                self.detail_scroll.grid_remove()
            else:
                self.detail_scroll.grid(row=0, column=1, sticky="ns", padx=(6, 0))
        self.detail_text.configure(yscrollcommand=detail_scrolled)
        self.configure_detail_tags()
        self.detail_links: dict[str, object] = {}
        links = tk.Frame(inspector, bg=Rim.PANEL)
        links.grid(row=6, column=0, sticky="ew", pady=(10, 0))
        links.columnconfigure((0, 1), weight=1, uniform="links")
        self.workshop_button = ttk.Button(links, text="Workshop ↗", command=self.open_selected_workshop_in_steam, state="disabled", style="Panel.TButton")
        self.workshop_button.grid(row=0, column=0, sticky="ew", padx=(0, 3))
        self.workshop_shift_click = False
        self.workshop_button.bind("<Button-1>", lambda event: setattr(self, "workshop_shift_click", bool(event.state & 0x0001)), add="+")
        HoverTooltip(self.workshop_button, lambda: "Open this mod's Workshop page in the Steam app.\nShift-click to open it in your browser instead.")
        self.folder_button = ttk.Button(links, text="Mod folder", command=self.open_selected_mod_folder, state="disabled", style="Panel.TButton")
        self.folder_button.grid(row=0, column=1, sticky="ew", padx=(3, 0))
        HoverTooltip(self.folder_button, lambda: "Open the mod's folder on this PC.")
        self.subscribe_button = ttk.Button(inspector, text="Subscribe on Steam", command=self.toggle_selected_subscription, state="disabled", style="PanelAccent.TButton")
        self.subscribe_button.grid(row=7, column=0, sticky="ew", pady=(6, 0))
        HoverTooltip(self.subscribe_button, self.subscribe_button_tooltip)
        self.inspector = inspector
        self.details_visible = self.details_panel.get() == "open"
        # A slim handle between the lists and the details panel. Click it to hide or show the panel.
        self.details_handle = tk.Canvas(main, width=16, bg=Rim.BG, highlightthickness=0, bd=0, cursor="hand2", takefocus=True)
        self.details_handle.hover = False
        self.details_handle.bind("<Configure>", lambda _event: self.draw_details_handle())
        self.details_handle.bind("<Button-1>", lambda _event: self.toggle_details())
        for key in ("<Return>", "<space>"):
            self.details_handle.bind(key, lambda _event: self.toggle_details())
        self.details_handle.bind("<FocusIn>", lambda _event: self.draw_details_handle())
        self.details_handle.bind("<FocusOut>", lambda _event: self.draw_details_handle())
        self.details_handle.bind("<Enter>", lambda _event: self.set_details_handle_hover(True))
        self.details_handle.bind("<Leave>", lambda _event: self.set_details_handle_hover(False))
        HoverTooltip(self.details_handle, lambda: "Hide mod details" if self.details_visible else "Show mod details")
        main.bind("<Configure>", lambda event: self.fit_details_width(event.width))

        right = ttk.Frame(main)
        self.mod_table_frame = right
        right.columnconfigure(0, weight=1)
        right.rowconfigure(2, weight=1)
        filters = ttk.Frame(self.header_controls)
        filters.grid(row=0, column=0, sticky="ew")
        filters.columnconfigure(1, weight=1)
        ttk.Label(filters, text="Find mods", style="Muted.TLabel").grid(row=0, column=0, padx=(0, 8))
        self.search_entry = ttk.Entry(filters, textvariable=self.mod_search, width=12)
        self.search_entry.grid(row=0, column=1, sticky="ew")
        HoverTooltip(self.search_entry, lambda: "Find by name, Workshop ID or package ID")
        self.search_entry.bind("<Escape>", lambda _event: self.clear_mod_search())
        self.search_clear = tk.Label(filters, text="✕", bg=Rim.FIELD, fg=Rim.MUTED, cursor="hand2", font=(UI_FONT, 9))
        self.search_clear.bind("<Button-1>", lambda _event: self.clear_mod_search())
        self.mod_search.trace_add("write", lambda *_args: self.schedule_mod_search())
        self.bind("<Control-f>", self.focus_mod_search)
        if sys.platform == "darwin":
            self.bind("<Command-f>", self.focus_mod_search)
        # Each list has its own filter chips above it (built with the lists below). None selected shows everything.
        self.chip_font = tkfont.Font(family=UI_FONT, size=10)
        self.chip_count_font = tkfont.Font(family=UI_FONT, size=9)
        self.list_chips: dict[str, dict[str, tk.Canvas]] = {}
        self.list_chip_rows: dict[str, tuple] = {}
        self.list_chip_counts: dict[str, dict[str, int]] = {"active": {}, "inactive": {}, "missing": {}}
        self.list_chip_layout: dict[str, tuple] = {}
        self.chip_text_widths = {}

        self.clear_filters_button = ttk.Button(filters, text="Clear filters", style="Small.TButton", command=self.clear_mod_filters)
        self.clear_filters_button.grid(row=0, column=4, padx=(6, 0))
        self.clear_filters_button.grid_remove()
        lists = ttk.PanedWindow(right, orient="horizontal")
        lists.grid(row=2, column=0, sticky="nsew")
        self.list_trees = []
        # Inactive and Missing on the left, Active Mods on the right (Cody's 2026-12-02 layout).
        active_panel = ttk.Frame(lists, padding=(6, 0, 0, 0))
        side_column = ttk.Frame(lists, padding=(0, 0, 6, 0))
        side_column.columnconfigure(0, weight=1)
        side_column.rowconfigure(1, weight=1)
        missing_panel = ttk.Frame(side_column, padding=(0, 0, 0, 10))
        missing_panel.grid(row=0, column=0, sticky="ew")
        inactive_panel = ttk.Frame(side_column)
        inactive_panel.grid(row=1, column=0, sticky="nsew")
        self.missing_column = side_column
        headings = {"order": "#", "title": "Mod name"}
        widths = {"order": 44, "title": 260}
        for kind, panel, count, subtitle in (
            ("active", active_panel, self.active_count, "Loads next launch"),
            ("inactive", inactive_panel, self.inactive_count, "Installed, not loading"),
            ("missing", missing_panel, self.missing_count, "In the pack, not installed"),
        ):
            panel.columnconfigure(0, weight=1)
            panel.rowconfigure(2, weight=1)
            title_row = ttk.Frame(panel)
            title_row.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))
            title_label = ttk.Label(title_row, textvariable=count, style="Title.TLabel")
            title_label.pack(side="left")
            HoverTooltip(title_label, lambda text=subtitle: text)
            if kind == "active":
                self.reset_pack_button = ttk.Button(title_row, text="Reset to Progression", style="Small.TButton",
                                                    command=self.reset_to_progression, state="disabled")
                self.reset_pack_anchor = title_label  # Packed beside the title only while mods are moved.
                HoverTooltip(self.reset_pack_button, self.reset_pack_tooltip)
            self.build_list_chips(kind, title_row, title_label)
            if kind == "missing":
                self.missing_panel = panel
                missing_actions = ttk.Frame(panel)
                missing_actions.grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 6))
                self.missing_subscribe_button = ttk.Button(missing_actions, text="Subscribe on Steam", style="Small.TButton",
                                                           command=self.subscribe_missing, state="disabled")
                self.missing_subscribe_button.pack(side="left", padx=(0, 6))
                HoverTooltip(self.missing_subscribe_button, lambda: "Subscribe to the missing mods through your running Steam app. Steam downloads them and the lists update when they arrive.")
                self.missing_download_button = ttk.Button(missing_actions, text="Download Local Copy", style="Small.TButton",
                                                          command=self.download_missing, state="disabled")
                self.missing_download_button.pack(side="left")
                HoverTooltip(self.missing_download_button, lambda: "Download the missing mods with SteamCMD into RimWorld's Mods folder, without subscribing.")
            columns = ("order", "title") if kind == "active" else ("title",)
            frame = ttk.Frame(panel, style="Panel.TFrame", padding=3)
            frame.grid(row=2, column=0, columnspan=2, sticky="nsew")
            frame.columnconfigure(0, weight=1)
            frame.rowconfigure(0, weight=1)
            tree = ModListView(
                frame, columns, headings, widths, source_command=self.toggle_mod_source,
                empty_text={"active": "No active mods", "inactive": "No inactive mods", "missing": "Nothing missing · every pack mod is installed"}[kind],
                min_rows=1 if kind == "missing" else None, show_header=kind != "missing",
            )
            if kind != "active":
                for column in columns:
                    tree.heading(column, command=lambda key=column: self.sort_inactive_mods(key))
            tree.grid(row=0, column=0, sticky="nsew")
            scroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
            scroll.grid(row=0, column=1, sticky="ns", padx=(2, 0))
            tree.configure(yscrollcommand=scroll.set)
            for tag, color in (("missing", "#f0ad82"), ("excluded", "#99a3b5"), ("pinned", "#81cfc0"), ("game", "#c9d8f2")):
                tree.tag_configure(tag, foreground=color)
            tree.bind("<<TreeviewSelect>>", lambda event, target=tree: self.mod_selection_changed(target))
            tree.bind("<<ModClicked>>", self.mod_row_clicked)
            tree.bind("<Button-3>", lambda event, target=tree: self.show_mod_context_menu(event, target))
            if sys.platform == "darwin":
                tree.bind("<Control-Button-1>", lambda event, target=tree: self.show_mod_context_menu(event, target))
                tree.bind("<Button-2>", lambda event, target=tree: self.show_mod_context_menu(event, target))
            tree.bind("<Return>", lambda event, target=tree: self.toggle_selected_activity(target))
            tree.bind("<space>", lambda event, target=tree: self.toggle_selected_activity(target))
            tree.bind("<Double-Button-1>", lambda event, target=tree: self.toggle_row_activity(target, event))
            tree.drop_command = self.drop_rows
            self.list_trees.append(tree)
        lists.add(side_column, weight=1)
        lists.add(active_panel, weight=1)
        self.tree, self.inactive_tree, self.missing_tree = self.list_trees
        side_column.bind("<Configure>", lambda _event: self.fit_missing_list())
        bottom_bar = ttk.Frame(right)
        bottom_bar.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        legend = ttk.Frame(bottom_bar)
        legend.pack(side="left")
        # Save and Sort act on the lists, so they sit under them. Undo has no button; Ctrl+Z still works.
        self.bind("<Control-z>", self.undo_shortcut)
        if sys.platform == "darwin":
            self.bind("<Command-z>", self.undo_shortcut)
        self.save_button = ttk.Button(bottom_bar, text="Save", command=self.save_mod_list, style="CompactAccent.TButton", width=0)
        self.save_button.pack(side="right")
        HoverTooltip(self.save_button, lambda: "Save the Active list to RimWorld's ModsConfig.xml in this order, without starting the game.")
        self.sort_button = ttk.Button(bottom_bar, text="Sort", command=self.sort_mod_list, style="Compact.TButton", width=0)
        self.sort_button.pack(side="right", padx=(0, 6))
        HoverTooltip(self.sort_button, lambda: "Sort the Active list again by dependencies and load rules. Save writes the new order.")
        self.load_save_button = ttk.Button(bottom_bar, text="Load list from save", command=self.load_list_from_save,
                                           style="Compact.TButton", width=0)
        self.load_save_button.pack(side="right", padx=(0, 6))
        HoverTooltip(self.load_save_button, lambda: "Pick a RimWorld save. Active Mods then hold the mods that save was played with, "
                     "and the rest move to Inactive.\nMods it used that you don't have can be subscribed. Ctrl+Z undoes it.")
        self.pending_label = ttk.Label(bottom_bar, text="", foreground="#f2b35d")
        self.pending_label.pack(side="right", padx=(0, 10))
        HoverTooltip(self.pending_label, lambda: "The lists show your next launch. Save or Play Now writes them to RimWorld's ModsConfig.xml." if self.pending_label.cget("text") else "")
        for kind, label in (("steam", "Steam Workshop"), ("local", "Local folder")):
            icon = tk.Canvas(legend, width=20, height=18, bg=Rim.BG, highlightthickness=0, bd=0)
            icon.create_image(10, 9, image=ui_glyph(icon, kind))
            icon.pack(side="left", padx=(0, 4))
            ttk.Label(legend, text=label, style="Muted.TLabel").pack(side="left", padx=(0, 12))
        self.selected_tree = self.tree
        self.apply_details_side(initial=True)

        self.log_button: ttk.Button | None = None
        self.log_frame = ttk.Frame(self, padding=(20, 0, 20, 12))
        self.log_frame.columnconfigure(0, weight=1)
        self.status = tk.Text(self.log_frame, height=6, wrap="word", state="disabled", bg=Rim.LOG, fg=Rim.MUTED, relief="flat", padx=12, pady=8, font=("Consolas", 9))
        self.status.grid(row=0, column=0, sticky="ew")
        log_scroll = ttk.Scrollbar(self.log_frame, orient="vertical", command=self.status.yview)
        log_scroll.grid(row=0, column=1, sticky="ns")
        self.status.configure(yscrollcommand=log_scroll.set)
        try:
            if ACTIVITY_LOG_PATH.is_file():
                recent = ACTIVITY_LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines()[-150:]
                self.status.configure(state="normal")
                self.status.insert("end", "\n".join(recent) + "\n")
                self.status.see("end")
                self.status.configure(state="disabled")
        except OSError:
            pass
        self.mod_context_menu = tk.Menu(self, tearoff=False, bg=Rim.TOOLTIP, fg=Rim.TEXT, activebackground=Rim.SELECT, activeforeground=Rim.TEXT,
                                        disabledforeground=Rim.DIM, font=(UI_FONT, 10), relief="flat", borderwidth=1,
                                        activeborderwidth=0)
        self.mod_selection_changed(self.selected_tree)
        self.progress("Ready. Mod lists preview your next live launch. Save writes the list without launching.")

    def set_mod_rows(self, rows: list[ModRow]) -> None:
        self.current_rows = rows
        self.schedule_mod_preview(None)
        self.index_mod_library()
        self.update_missing_section()
        self.update_missing_download_button()
        self.fit_missing_list()
        self.apply_mod_filters(refresh_details=True)

    @staticmethod
    def mod_row_name(row) -> str:
        label, item_id = row[2], row[3]
        if item_id and label.startswith(item_id):
            label = label[len(item_id):].strip()
        label = re.sub(r"\s+\[[^\]]+\]$", "", label)
        return label.split(" — requires ")[0].strip() or item_id or "Unnamed mod"

    def index_mod_library(self) -> None:
        """Build display and search data once per scan or override change."""
        by_item = {row[3]: row for row in self.current_rows if row[3]}
        active_ids = {row[3] for row in self.load_order_rows if row[3]}
        active_rows = [(row, by_item.get(row[3])) for row in self.load_order_rows]
        result = self.current_result
        installed = result.installed_ids if result else set()
        def is_missing(row) -> bool:
            # Missing Mods lists only what the next launch needs and does not have, so its buttons always
            # have something to get. Pack mods you turned off, or skip for DLC, stay in Inactive even when
            # they are not installed.
            return row[0] in {"Missing", "Needs SteamCMD"}
        groups = [active_rows, [], []]
        for row in self.current_rows:
            if row[3] not in active_ids:
                groups[2 if is_missing(row) else 1].append((row, row))
        pack_ids = set()
        if result:
            pack_ids = set(result.required) | set(result.dlc_excluded_items) | set(result.replaced_items) | set(result.merged_items)
        source_names = {"steam": "Steam Workshop", "local": "local folder"}

        def homebrew_title(collection_id: str) -> str:
            return (result.homebrew_titles.get(collection_id) if result else None) or "your homebrew pack"

        self.library_entries = ([], [], [])
        self.search_matches = {}
        for kind, candidates, entries in zip(("active", "inactive", "missing"), groups, self.library_entries):
            active = kind == "active"
            for row, info in candidates:
                info = info or row
                state, collection, label, item_id = info
                name = self.mod_row_name(row)
                values = (row[0], name) if active else (name,)
                iid = f"{kind}:{item_id or row[2]}"
                tags = []
                provider_id = result.replaced_items.get(item_id, item_id) if result else item_id
                if active and not item_id:
                    category = "game"
                elif not item_id or item_id in pack_ids:
                    category = "pack"
                else:
                    category = "extra"
                if not item_id:
                    source = None
                elif provider_id not in installed:
                    source = "steam-missing" if provider_id.isdigit() else None
                else:
                    source = mod_source(result, provider_id) if result else None
                dual = bool(result and provider_id in result.dual_source_paths)
                entry = (result.required.get(provider_id) or result.dlc_excluded_items.get(provider_id)) if result and item_id else None
                homebrew_id = entry.homebrew if entry else ""
                removed_by = result.homebrew_removed.get(provider_id, "") if result and item_id and category == "extra" else ""
                tooltip = ""
                if dual:
                    other = "local" if source == "steam" else "steam"
                    tooltip = f"Installed in both places. Using the {source_names[source]} copy.\nClick to use the {source_names[other]} copy instead."
                broken = bool(result and item_id and provider_id in result.broken_subscription_ids and provider_id not in installed)
                if broken:
                    symbol = "resubscribe"
                    lead = "In Progression" if category == "pack" else self.status_label("caution")
                    status_text = f"{lead} · Steam's copy is empty · Needs re-subscribe"
                elif state in {"Missing", "Needs SteamCMD"}:
                    symbol = "missing"
                    status_text = "Missing · Not installed yet" if state == "Missing" else "Needs download · Steam has not made this copy loadable"
                elif state in {"Always Disabled", "DLC excluded"}:
                    symbol = "disabled"
                    if state == "DLC excluded":
                        status_text = "Skipped by your DLC choices"
                    else:
                        status_text = "Included, but disabled" if category == "pack" else "Not in Progression · Disabled"
                    if item_id and provider_id not in installed:
                        status_text += " · Not installed"
                elif category == "game":
                    symbol, status_text = "game", "Game / DLC"
                elif category == "pack":
                    symbol = "homebrew" if homebrew_id else "check"
                    lead = f"Homebrew · {homebrew_title(homebrew_id)}" if homebrew_id else "In Progression"
                    status_text = lead + {"Moved Inactive": " · Moved to Inactive", "Always Enabled": " · Pinned"}.get(state, "")
                    if state == "Moved Inactive" and item_id and provider_id not in installed:
                        status_text += " · Not installed"
                else:
                    symbol = "unpacked" if removed_by else "caution"
                    lead = f"Removed by {homebrew_title(removed_by)}" if removed_by else self.status_label("caution")
                    status_text = lead + {"Always Enabled": " · Pinned to always include",
                                          "Moved Active": " · Moved to Active"}.get(state, "")
                display = {"values": values, "category": category, "status": symbol, "status_text": status_text,
                           "source": source, "dual": dual, "tooltip": tooltip}
                if state in {"Missing", "Needs SteamCMD", "Needs re-subscribe"}: tags.append("missing")
                elif state == "DLC excluded": tags.append("excluded")
                elif state == "Always Enabled": tags.append("pinned")
                elif not item_id: tags.append("game")
                display["tags"] = tuple(tags)
                package = result.installed_package_ids.get(item_id, "") if result else ""
                fields = (state, collection, label, item_id or "", package)
                search_text = " ".join(" ".join(fields).casefold().split())
                if name.casefold() not in search_text:
                    search_text += " " + name.casefold()
                entries.append(LibraryEntry(iid, info, display, search_text, tuple(re.findall(r"[a-z0-9]+", search_text))))
        self.sort_library_entries()

    def sort_library_entries(self):
        def sort_key(entry):
            name = entry.display["values"][-1].casefold()
            if self.inactive_sort_column in ("state", "pack"):
                field = 0 if self.inactive_sort_column == "state" else 1
                return entry.record[field].casefold(), name
            return name
        for entries in self.library_entries[1:]:
            entries.sort(key=sort_key, reverse=self.inactive_sort_reverse)

    def apply_mod_filters(self, *, refresh_details=False) -> None:
        if self.mod_search_after_id is not None:
            self.after_cancel(self.mod_search_after_id)
            self.mod_search_after_id = None
        selected = self.selected_item_ids()
        previous_tree = self.selected_tree
        previous_selection = set(previous_tree.selection()) if previous_tree else set()
        self.row_item_ids.clear()
        self.row_records.clear()
        tokens = self.mod_search.get().casefold().split()
        list_kinds = ("active", "inactive", "missing")
        filter_key = (tuple(tokens), tuple(frozenset(self.list_filters[kind]) for kind in list_kinds))
        filter_changed = self.last_library_filter != filter_key
        self.last_library_filter = filter_key
        any_chip = any(self.list_filters.values())
        filtered = bool(tokens or any_chip)
        eligible = self.library_entries
        approximate = False
        if tokens:
            search_key = tuple(tokens)
            if search_key not in self.search_matches:
                matches = {entry.iid for group in eligible for entry in group
                           if all(token in entry.search_text for token in tokens)}
                if not matches:
                    matches = fuzzy_mod_matches(" ".join(tokens), (entry for group in eligible for entry in group))
                    approximate = bool(matches)
                if len(self.search_matches) >= 12:
                    self.search_matches.pop(next(iter(self.search_matches)))
                self.search_matches[search_key] = matches, approximate
            matches, approximate = self.search_matches[search_key]
            eligible = [[entry for entry in group if entry.iid in matches] for group in eligible]
        # Each list's chips count what the search leaves, then narrow only their own list.
        for kind, group in zip(list_kinds, eligible):
            counts: dict[str, int] = {}
            for entry in group:
                counts[entry.display["status"]] = counts.get(entry.display["status"], 0) + 1
            self.list_chip_counts[kind] = counts
            self.layout_list_chips(kind)
        eligible = [[entry for entry in group if entry.display["status"] in self.list_filters[kind]] if self.list_filters[kind] else group
                    for kind, group in zip(list_kinds, eligible)]
        counts = (self.active_count, self.inactive_count, self.missing_count)
        titles = ("Active Mods", "Inactive Mods", "Missing Mods")
        for tree, entries, all_entries, count, title in zip(self.list_trees, eligible, self.library_entries, counts, titles):
            tree.empty_text = "No matching mods" if filtered and all_entries else tree.default_empty_text
            if not self.current_result and not self.current_rows:
                tree.empty_text = "Library has not been loaded"
            tree.replace_rows({entry.iid: entry.display for entry in entries})
            if filter_changed:
                tree.yview_moveto(0)
            restore = []
            for entry in entries:
                iid, info = entry.iid, entry.record
                self.row_records[iid] = info
                if info[3]:
                    self.row_item_ids[iid] = info[3]
                if info[3] in selected or (tree is previous_tree and iid in previous_selection):
                    restore.append(iid)
            if restore:
                if set(restore) != set(tree.selection()):
                    tree.selection_set(restore)
                self.selected_tree = tree
            count.set(f"{title} · {len(entries):,}" + (f" / {len(all_entries):,}" if len(entries) != len(all_entries) else ""))
        if filtered:
            self.clear_filters_button.grid()
        else:
            self.clear_filters_button.grid_remove()
        if refresh_details or self.selected_tree is not previous_tree or previous_selection != set(self.selected_tree.selection()):
            self.mod_selection_changed(self.selected_tree)

    def update_missing_download_button(self):
        result = self.current_result
        needs_download = bool(result and (result.missing_ids or result.unregistered_ids))
        idle = not getattr(self, "_busy", False)
        self.missing_download_button.configure(state="normal" if needs_download and idle else "disabled")
        # A missing ID was absent from both mod folders at scan time. The
        # actual subscription action rechecks Steam's folder before acting.
        can_subscribe = result and any(item.isdigit() for item in result.missing_ids)
        self.missing_subscribe_button.configure(state="normal" if can_subscribe and idle else "disabled")

    def update_missing_section(self) -> None:
        """Missing Mods only shows when something from Progression is missing."""
        if self.library_entries[2]:
            self.missing_panel.grid()
        else:
            self.missing_panel.grid_remove()

    def missing_subscription_targets(self, result: ScanResult) -> list[str]:
        """Missing Workshop mods you are not subscribed to yet."""
        return [item_id for item_id in dict.fromkeys(result.missing_ids)
                if item_id.isdigit() and not self.is_steam_subscribed(item_id)]

    def subscribe_missing(self) -> None:
        result = self.current_result
        targets = self.missing_subscription_targets(result) if result else []
        if not targets or self._busy:
            return
        self.run_steam_subscription("subscribe", targets)

    def sort_inactive_mods(self, column: str) -> None:
        self.inactive_sort_reverse = not self.inactive_sort_reverse if self.inactive_sort_column == column else False
        self.inactive_sort_column = column
        self.sort_library_entries()
        for key, label in (("title", "Mod name"),):
            for tree in (self.inactive_tree, self.missing_tree):
                tree.heading(key, text=label + ((" ▾" if self.inactive_sort_reverse else " ▴") if key == column else ""))
        self.apply_mod_filters()

    CHIP_SYMBOLS = ("check", "homebrew", "caution", "unpacked", "disabled", "missing", "resubscribe", "game")

    def build_list_chips(self, kind: str, title_row, title_label) -> None:
        """Filter chips for one list, at the right of its title. Only statuses the list contains get a chip."""
        holder = ttk.Frame(title_row)
        holder.pack(side="right")
        chips: dict[str, tk.Canvas] = {}
        for symbol in self.CHIP_SYMBOLS:
            chip = tk.Canvas(holder, width=40, height=26, bg=Rim.BG, highlightthickness=0, bd=0, cursor="hand2", takefocus=True)
            chip.symbol, chip.kind, chip.label, chip.hover = symbol, kind, ModListView.STATUS_LABELS[symbol], False
            chip.count, chip.compact = 0, True
            chip.bind("<Enter>", lambda _event, c=chip: self.set_chip_hover(c, True), add="+")
            chip.bind("<Leave>", lambda _event, c=chip: self.set_chip_hover(c, False), add="+")
            chip.bind("<FocusIn>", lambda _event, c=chip: self.draw_chip(c))
            chip.bind("<FocusOut>", lambda _event, c=chip: self.draw_chip(c))
            for key in ("<Return>", "<space>", "<Button-1>"):
                chip.bind(key, lambda _event, c=chip: self.toggle_symbol_filter(c.symbol, c.kind))
            HoverTooltip(chip, lambda c=chip: (
                f"{c.label} · {c.count:,} in this list\n"
                + ("Click to stop filtering by it." if c.symbol in self.list_filters[c.kind]
                   else "Click to show only these in this list. Pick more than one to combine them.")))
            chips[symbol] = chip
        self.list_chips[kind] = chips
        self.list_chip_rows[kind] = (title_row, title_label, holder)
        title_row.bind("<Configure>", lambda _event, key=kind: self.layout_list_chips(key), add="+")

    def status_label(self, symbol: str) -> str:
        """Chip and status names. With homebrew packs, "Not in Progression" becomes "Not in your pack"."""
        result = getattr(self, "current_result", None)
        if symbol == "caution" and result is not None and result.pack_name != "Progression":
            return "Not in your pack"
        return ModListView.STATUS_LABELS[symbol]

    def chip_width(self, chip, compact: bool) -> int:
        count = f"{chip.count:,}"
        widths = self.chip_text_widths
        if len(widths) > 256:
            widths.clear()
        if count not in widths:
            widths[count] = self.chip_count_font.measure(count)
        if compact:
            return 38 + widths[count]
        if chip.label not in widths:
            widths[chip.label] = self.chip_font.measure(chip.label)
        return 43 + widths[chip.label] + widths[count]

    def layout_list_chips(self, kind: str) -> None:
        """Show the chips this list needs, with labels when they fit and counts only when they don't."""
        chips = self.list_chips.get(kind)
        if not chips:
            return
        title_row, title_label, holder = self.list_chip_rows[kind]
        counts, active = self.list_chip_counts.get(kind, {}), self.list_filters[kind]
        shown = [symbol for symbol in self.CHIP_SYMBOLS if counts.get(symbol) or symbol in active]
        if len(shown) < 2 and not active:
            shown = []
        for symbol in shown:
            chips[symbol].count = counts.get(symbol, 0)
            chips[symbol].label = self.status_label(symbol)
        room = title_row.winfo_width() - title_label.winfo_reqwidth() - 16
        if kind == "active" and hasattr(self, "reset_pack_button") and self.reset_pack_button.winfo_manager():
            room -= self.reset_pack_button.winfo_reqwidth() + 10
        full = sum(self.chip_width(chips[symbol], False) + 4 for symbol in shown)
        compact = room <= 1 or full > room  # compact until the row has a real width
        layout = (tuple(shown), compact, tuple((chips[symbol].count, chips[symbol].label) for symbol in shown), frozenset(active))
        if self.list_chip_layout.get(kind) == layout:
            return
        self.list_chip_layout[kind] = layout
        for chip in chips.values():
            if chip.winfo_manager() and chip.symbol not in shown:
                chip.grid_remove()
        for symbol in shown:
            chip = chips[symbol]
            chip.compact = compact
            chip.configure(width=self.chip_width(chip, compact))
            if not chip.winfo_manager():
                chip.grid(row=0, column=self.CHIP_SYMBOLS.index(symbol), padx=(4, 0))
            self.draw_chip(chip)

    def toggle_symbol_filter(self, symbol: str, kind: str | None = None) -> str:
        """Filter one list by a status. Without a list, every list is filtered by it (or cleared of it)."""
        kinds = [kind] if kind else list(self.list_filters)
        turn_on = not all(symbol in self.list_filters[key] for key in kinds)
        for key in kinds:
            if turn_on:
                self.list_filters[key].add(symbol)
            else:
                self.list_filters[key].discard(symbol)
        self.list_chip_layout.clear()
        self.apply_mod_filters()
        return "break"

    def clear_mod_filters(self):
        for filters in self.list_filters.values():
            filters.clear()
        self.list_chip_layout.clear()
        self.clear_mod_search()

    def set_chip_hover(self, chip, hover: bool) -> None:
        chip.hover = hover
        self.draw_chip(chip)

    def draw_chip(self, chip) -> None:
        """A filter chip drawn as a RimWorld button: status symbol, label when there is room, and a count.
        An active filter gets the cyan edge."""
        active = chip.symbol in self.list_filters[chip.kind]
        if active:
            fill, edge = (Rim.ACCENT_HOVER if chip.hover else Rim.ACCENT), Rim.FOCUS
        elif chip.hover:
            fill, edge = Rim.BUTTON_HOVER, Rim.BUTTON_HOVER_EDGE
        else:
            fill, edge = Rim.BUTTON, Rim.FOCUS if chip.focus_get() is chip else Rim.BUTTON_EDGE
        width, height = int(chip.cget("width")), int(chip.cget("height"))
        chip.delete("all")
        chip.create_image(0, 0, anchor="nw", image=rim_shape_image(chip, width, height, fill, edge))
        ModListView.draw_status(chip, chip.symbol, 10, height // 2)
        x = 30
        if not chip.compact:
            chip.create_text(x, height // 2, text=chip.label, anchor="w", fill=Rim.TEXT, font=self.chip_font)
            x += self.chip_font.measure(chip.label) + 5
        chip.create_text(x, height // 2, text=f"{chip.count:,}", anchor="w",
                         fill=Rim.TEXT if chip.compact or active else Rim.MUTED, font=self.chip_count_font)

    def toggle_row_activity(self, tree, event) -> str:
        """Double-click moves a mod between Active and Inactive."""
        iid = tree.identify_row(event.y)
        if not iid:
            return "break"
        if iid not in tree.selection():
            tree.selection_set(iid)
        return self.toggle_selected_activity(tree)

    def drop_rows(self, source, target) -> None:
        """Dragging rows onto the other list moves them between Active and Inactive."""
        if {source, target} == {self.tree, self.inactive_tree}:
            self.toggle_selected_activity(source)

    def toggle_selected_activity(self, tree, _event=None) -> str:
        """Move the selected mods to the other list (Active <-> Inactive)."""
        result = self.current_result
        if not result or tree is self.missing_tree or not tree.selection():
            return "break"
        self.mod_selection_changed(tree)
        activate = tree is self.inactive_tree
        # Moving between lists is a soft choice: "Reset to Progression" undoes it. Pins and
        # Disable (right-click) are the permanent ones. A pack mod moved back to Active, or an
        # extra moved back to Inactive, simply follows Progression again.
        targets: dict[str, str] = {}
        for item_id in self.selected_item_ids():
            if item_id in result.dlc_exclusions:
                self.progress(f"{self.mod_change_name(item_id)} ({item_id}) is skipped by your DLC choices. Clear its Skip DLC option to include it.")
                continue
            in_pack = item_id in result.required
            if activate:
                targets[item_id] = "default" if in_pack else "active"
            elif in_pack:
                targets[item_id] = "inactive"
            else:
                targets[item_id] = "default"
        if targets:
            self.change_mod_overrides(targets, None, "Make active" if activate else "Make inactive")
        return "break"

    DETAILS_WIDTH = 290

    def fit_details_width(self, width: int) -> None:
        """The details panel is 290 px wide, narrower on small windows so the lists keep most of the room."""
        target = max(220, min(self.DETAILS_WIDTH, width // 4)) if width > 1 else self.DETAILS_WIDTH
        if int(self.inspector.cget("width")) != target:
            self.inspector.configure(width=target)
            for label in (self.detail_title_label, self.detail_subtitle_label):
                label.configure(wraplength=target - 32)
            self.draw_detail_pills()

    def main_layout(self) -> list:
        """The lists and details panel, left to right (the handle between them is left out)."""
        slaves = [w for w in self.main_pane.grid_slaves() if w is not self.details_handle]
        return sorted(slaves, key=lambda w: int(w.grid_info()["column"]))

    def layout_main_panes(self) -> None:
        left = self.details_side.get() == "left"
        for widget in (self.mod_table_frame, self.details_handle, self.inspector):
            widget.grid_forget()
        order = [self.mod_table_frame, self.details_handle] + ([self.inspector] if self.details_visible else [])
        if left:
            order.reverse()
        for column in range(3):
            self.main_pane.columnconfigure(column, weight=0)
        for column, widget in enumerate(order):
            widget.grid(row=0, column=column, sticky="nsew")
            if widget is self.mod_table_frame:
                self.main_pane.columnconfigure(column, weight=1)
        self.draw_details_handle()

    def set_details_handle_hover(self, hover: bool) -> None:
        self.details_handle.hover = hover
        self.draw_details_handle()

    def draw_details_handle(self) -> None:
        canvas = self.details_handle
        canvas.delete("all")
        width, height = canvas.winfo_width(), canvas.winfo_height()
        if width <= 1 or height <= 1:
            width, height = int(canvas.cget("width")), 200
        cx, cy = width / 2, height / 2
        hover = canvas.hover
        pill_width, pill_height = 12, 48
        fill, edge = (Rim.BUTTON_HOVER, Rim.BUTTON_HOVER_EDGE) if hover else (Rim.BUTTON, Rim.BUTTON_EDGE)
        if canvas.focus_get() is canvas:
            edge = Rim.FOCUS
        canvas.create_image(cx - pill_width / 2, cy - pill_height / 2, anchor="nw",
                            image=rim_shape_image(canvas, pill_width, pill_height, fill, edge))
        # The chevron points the way the panel moves when clicked.
        toward_panel = 1 if self.details_side.get() == "right" else -1
        direction = toward_panel if self.details_visible else -toward_panel
        color = Rim.TEXT if hover else Rim.MUTED
        canvas.create_line(cx - 2 * direction, cy - 5, cx + 2 * direction, cy, cx - 2 * direction, cy + 5,
                           fill=color, width=2, capstyle="round", joinstyle="round")

    def apply_details_side(self, *, initial: bool = False) -> None:
        """Put the mod details panel on the side chosen in Settings."""
        self.layout_main_panes()

    def details_side_changed(self) -> None:
        self.apply_details_side()
        self.save_configured_paths()

    def show_settings(self, tab=None) -> tk.Toplevel:
        dialog = self.settings_window
        if not self.settings_built:
            self.build_settings()
        if tab is not None:
            self.settings_tabs.select(tab)
        if dialog.state() == "withdrawn":
            dialog.missing_choice.set(MISSING_MOD_ACTIONS.get(self.missing_mods_action.get(), "Ask me"))
            self.refresh_homebrew_tab()
            self.place_settings(center=True)
            dialog.deiconify()
        dialog.lift()
        dialog.focus_set()
        return dialog

    def hide_settings(self) -> None:
        self.save_configured_paths()
        self.settings_window.withdraw()

    def settings_tab_changed(self) -> None:
        if self.settings_window.state() != "withdrawn":
            self.place_settings()

    def place_settings(self, *, center: bool = False) -> None:
        """Center Settings over the launcher, and keep it on screen when a taller tab opens."""
        dialog = self.settings_window
        dialog.update_idletasks()
        try:
            width, height = dialog.winfo_reqwidth(), dialog.winfo_reqheight()
            if center or dialog.state() == "withdrawn":
                x = self.winfo_rootx() + max(0, (self.winfo_width() - width) // 2)
                y = self.winfo_rooty() + max(0, (self.winfo_height() - height) // 3)
                current = None
            else:
                # Where the window's frame is now. winfo_rootx/rooty give the inside corner, below the
                # title bar and inside the border, so moving to them shifted Settings on every tab change.
                current = window_frame_position(dialog)
                x, y = current
            x = max(0, min(x, dialog.winfo_screenwidth() - width))
            y = max(0, min(y, dialog.winfo_screenheight() - height - 60))
            if (x, y) != current:
                dialog.geometry(f"+{x}+{y}")
        except tk.TclError:
            pass

    def build_settings(self) -> None:
        dialog, body = self.settings_window, self.general_tab
        self.settings_built = True
        body.columnconfigure(3, weight=1)

        ttk.Label(body, text="UPDATES", style="Section.TLabel").grid(row=1, column=0, columnspan=3, sticky="w")
        ttk.Checkbutton(
            body, text="Check for Progression and homebrew pack updates when the launcher opens",
            variable=self.check_pack_on_launch, command=self.save_configured_paths,
        ).grid(row=2, column=0, columnspan=4, sticky="w", pady=(6, 2))
        ttk.Label(
            body, text="Look for Progression updates still checks whenever you click it.",
            style="Muted.TLabel", wraplength=420, justify="left",
        ).grid(row=3, column=0, columnspan=4, sticky="w", padx=(24, 0), pady=(0, 16))

        ttk.Label(body, text="PLAY NOW", style="Section.TLabel").grid(row=4, column=0, columnspan=3, sticky="w")
        ttk.Label(body, text="When mods are missing").grid(row=5, column=0, sticky="w", pady=(8, 16), padx=(0, 14))
        labels = list(MISSING_MOD_ACTIONS.values())
        missing_choice = tk.StringVar(value=MISSING_MOD_ACTIONS.get(self.missing_mods_action.get(), "Ask me"))
        missing_combo = ttk.Combobox(body, textvariable=missing_choice, values=labels, state="readonly", width=20)
        missing_combo.grid(row=5, column=1, columnspan=2, sticky="w", pady=(8, 16))

        def missing_choice_changed(_event=None) -> None:
            chosen = next((key for key, label in MISSING_MOD_ACTIONS.items() if label == missing_choice.get()), "ask")
            self.missing_mods_action.set(chosen)
            self.save_configured_paths()

        missing_combo.bind("<<ComboboxSelected>>", missing_choice_changed)
        dialog.missing_combo = missing_combo
        dialog.missing_choice = missing_choice

        ttk.Label(body, text="LAYOUT", style="Section.TLabel").grid(row=6, column=0, columnspan=3, sticky="w")
        ttk.Label(body, text="Mod details panel").grid(row=7, column=0, sticky="w", pady=(8, 16), padx=(0, 14))
        for column, (value, label) in enumerate((("left", "Left"), ("right", "Right")), start=1):
            ttk.Radiobutton(body, text=label, value=value, variable=self.details_side,
                            command=self.details_side_changed).grid(row=7, column=column, sticky="w", pady=(8, 16), padx=(0, 12))

        ttk.Label(body, text="ACTIVITY", style="Section.TLabel").grid(row=8, column=0, columnspan=3, sticky="w")
        activity = ttk.Frame(body)
        activity.grid(row=9, column=0, columnspan=4, sticky="w", pady=(8, 0))
        self.log_button = ttk.Button(activity, text="Hide activity" if self.log_visible else "Show activity", command=self.toggle_activity)
        self.log_button.pack(side="left", padx=(0, 6))
        ttk.Button(activity, text="Open logs", command=self.open_activity_logs).pack(side="left")

        self.build_homebrew_tab()

        bottom = ttk.Frame(self.settings_body)
        bottom.grid(row=1, column=0, sticky="ew", pady=(18, 0))
        # The version lives here only, not in the header or the window title.
        dialog.version_label = ttk.Label(bottom, text=f"Progression Launcher v{APP_VERSION}", style="Muted.TLabel")
        dialog.version_label.pack(side="left")
        ttk.Button(bottom, text="Done", command=self.hide_settings, style="Accent.TButton").pack(side="right")
        dialog.bind("<Return>", lambda _event: self.hide_settings()
                    if not isinstance(dialog.focus_get(), (ttk.Entry, tk.Entry, ttk.Combobox)) else None)

    # --- Homebrew packs ---------------------------------------------------------------
    def build_homebrew_tab(self) -> None:
        """Settings > Homebrew Packs: link Steam collections that replace, add to, or take mods out of Progression."""
        tab = self.homebrew_tab
        tab.columnconfigure(0, weight=1)
        ttk.Label(tab, text="Link a Steam Workshop collection to make Progression your own. Changes apply to your mod lists "
                            "straight away, and Look for Progression updates checks these collections too.",
                  style="Muted.TLabel", wraplength=600, justify="left").grid(row=0, column=0, sticky="w")

        ttk.Label(tab, text="LINK A COLLECTION", style="Section.TLabel").grid(row=1, column=0, sticky="w", pady=(16, 6))
        self.homebrew_link = tk.StringVar()
        entry_row = ttk.Frame(tab)
        entry_row.grid(row=2, column=0, sticky="ew")
        entry_row.columnconfigure(0, weight=1)
        self.homebrew_entry = ttk.Entry(entry_row, textvariable=self.homebrew_link)
        self.homebrew_entry.grid(row=0, column=0, sticky="ew")
        self.homebrew_entry.bind("<Return>", lambda _event: (self.link_homebrew_pack(), "break")[1])
        self.homebrew_placeholder = ttk.Label(entry_row, text="Paste a Steam collection link or ID", foreground=Rim.DIM,
                                              background=Rim.FIELD, cursor="xterm")
        self.homebrew_placeholder.bind("<Button-1>", lambda _event: self.homebrew_entry.focus_set())
        self.homebrew_link.trace_add("write", lambda *_args: self.update_homebrew_placeholder())
        self.homebrew_entry.bind("<FocusIn>", lambda _event: self.update_homebrew_placeholder(), add="+")
        self.homebrew_entry.bind("<FocusOut>", lambda _event: self.update_homebrew_placeholder(), add="+")
        self.homebrew_link_button = ttk.Button(entry_row, text="Link collection", style="Accent.TButton", command=self.link_homebrew_pack)
        self.homebrew_link_button.grid(row=0, column=1, padx=(8, 0))
        self.homebrew_mode = tk.StringVar(value="add")
        modes = ttk.Frame(tab)
        modes.grid(row=3, column=0, sticky="w", pady=(8, 0))
        for line, mode in enumerate(("replace", "add", "remove")):
            ttk.Radiobutton(modes, text=HOMEBREW_MODES[mode], value=mode, variable=self.homebrew_mode).grid(row=line, column=0, sticky="w", pady=1)
            ttk.Label(modes, text=HOMEBREW_MODE_HELP[mode], style="Muted.TLabel").grid(row=line, column=1, sticky="w", padx=(12, 0))
        self.homebrew_status = ttk.Label(tab, style="Muted.TLabel", wraplength=600, justify="left")
        self.homebrew_status.grid(row=4, column=0, sticky="w", pady=(8, 0))

        ttk.Label(tab, text="YOUR HOMEBREW PACKS", style="Section.TLabel").grid(row=5, column=0, sticky="w", pady=(18, 6))
        self.homebrew_list = ttk.Frame(tab, style="Panel.TFrame", padding=(12, 8, 12, 8))
        self.homebrew_list.grid(row=6, column=0, sticky="ew")
        self.homebrew_list.columnconfigure(2, weight=1)
        self.homebrew_note = ttk.Label(tab, style="Muted.TLabel", wraplength=600, justify="left")
        self.homebrew_note.grid(row=7, column=0, sticky="w", pady=(8, 0))
        self.homebrew_fetching = False
        self.update_homebrew_placeholder()
        self.refresh_homebrew_tab()

    def update_homebrew_placeholder(self) -> None:
        empty = not self.homebrew_link.get() and self.focus_get() is not self.homebrew_entry
        if empty:
            self.homebrew_placeholder.place(in_=self.homebrew_entry, x=9, rely=0.5, anchor="w")
        else:
            self.homebrew_placeholder.place_forget()

    def set_homebrew_status(self, text: str, *, error: bool = False) -> None:
        if getattr(self, "homebrew_status", None) is not None:
            self.homebrew_status.configure(text=text, foreground="#f08a7e" if error else Rim.MUTED)

    def refresh_homebrew_tab(self) -> None:
        frame = getattr(self, "homebrew_list", None)
        if frame is None:
            return
        for child in frame.winfo_children():
            child.destroy()
        packs = load_homebrew_packs()
        self.homebrew_rows = {}
        if not packs:
            ttk.Label(frame, text="No homebrew packs yet. Progression loads just as it is.", style="PanelMuted.TLabel").grid(
                row=0, column=0, columnspan=6, sticky="w", pady=6)
        # Packs whose fetched contents differ from what your lists use now.
        pending = {collection_id for collection_id, (_title, items) in self.pending_homebrew.items()
                   if {item_id for item_id, item in items.items() if not item.deleted}
                   != set(next((pack.live_ids for pack in packs if pack.collection_id == collection_id), []))}
        for line, pack in enumerate(packs):
            enabled = tk.BooleanVar(value=pack.enabled)
            check = ttk.Checkbutton(frame, variable=enabled, style="Panel.TCheckbutton",
                                    command=lambda p=pack, v=enabled: self.set_homebrew_enabled(p.collection_id, v.get()))
            check.grid(row=line, column=0, sticky="w", padx=(0, 4), pady=6)
            HoverTooltip(check, lambda: "Turn this pack on or off without unlinking it.")
            icon = tk.Canvas(frame, width=20, height=20, bg=Rim.PANEL, highlightthickness=0, bd=0)
            icon.grid(row=line, column=1, padx=(0, 8))
            ModListView.draw_status(icon, "unpacked" if pack.mode == "remove" else "homebrew", 2, 10)
            text = tk.Frame(frame, bg=Rim.PANEL)
            text.grid(row=line, column=2, sticky="ew")
            ttk.Label(text, text=pack.title, style="Panel.TLabel" if pack.enabled else "PanelMuted.TLabel").pack(anchor="w")
            live = len(pack.live_ids)
            parts = [f"{live:,} mod{'s' if live != 1 else ''}"]
            gone = len(pack.items) - live
            if gone:
                parts.append(f"{gone} deleted on Steam")
            if pack.checked_at:
                try:
                    parts.append("checked " + _dt.datetime.fromisoformat(pack.checked_at).strftime("%b %d, %I:%M %p").replace(" 0", " "))
                except ValueError:
                    pass
            if not pack.enabled:
                parts.append("off")
            note = ttk.Label(text, text=" · ".join(parts), style="PanelMuted.TLabel")
            note.pack(anchor="w")
            if pack.collection_id in pending:
                ttk.Label(text, text="Update waiting · click the gold button to review it", style="PanelMuted.TLabel",
                          foreground=Rim.GOLD).pack(anchor="w")
            mode = tk.StringVar(value=HOMEBREW_MODES[pack.mode])
            combo = ttk.Combobox(frame, textvariable=mode, values=list(HOMEBREW_MODES.values()), state="readonly", width=22,
                                 style="Panel.TCombobox")
            combo.grid(row=line, column=3, padx=(8, 0))
            combo.bind("<<ComboboxSelected>>", lambda _event, p=pack, v=mode: self.set_homebrew_mode(
                p.collection_id, next(key for key, label in HOMEBREW_MODES.items() if label == v.get())))
            steam = ttk.Button(frame, text="Steam ↗", style="Row.TButton",
                               command=lambda cid=pack.collection_id: webbrowser.open(WORKSHOP_URL.format(id=cid)))
            steam.grid(row=line, column=4, padx=(6, 0))
            HoverTooltip(steam, lambda: "Open the collection's Workshop page.")
            unlink = ttk.Button(frame, text="Unlink", style="Row.TButton",
                                command=lambda cid=pack.collection_id: self.unlink_homebrew_pack(cid))
            unlink.grid(row=line, column=5, padx=(6, 0))
            self.homebrew_rows[pack.collection_id] = {"check": check, "combo": combo, "unlink": unlink, "note": note}
        replace = [pack for pack in packs if pack.enabled and pack.mode == "replace"]
        if replace:
            names = ", ".join(pack.title for pack in replace)
            self.homebrew_note.configure(text=f"Replace is on ({names}), so Progression's own collections don't load. "
                                              "Add and Remove packs apply on top of it.")
        else:
            self.homebrew_note.configure(text="")
        if self.settings_window.state() != "withdrawn":
            self.place_settings()

    def link_homebrew_pack(self) -> None:
        if self.homebrew_fetching:
            return
        text = self.homebrew_link.get()
        collection_id = parse_collection_id(text)
        if not collection_id:
            self.set_homebrew_status("Paste a collection's Steam link (…/filedetails/?id=123…) or just its number.", error=True)
            return
        if collection_id in COLLECTIONS.values():
            self.set_homebrew_status("That's one of Progression's own collections, so it's already included.", error=True)
            return
        if any(pack.collection_id == collection_id for pack in load_homebrew_packs()):
            self.set_homebrew_status("That collection is already linked. Change how it's used in the list below.", error=True)
            return
        mode = self.homebrew_mode.get()
        self.homebrew_fetching = True
        self.homebrew_link_button.configure(state="disabled")
        self.set_homebrew_status("Getting the collection from Steam…")

        def worker() -> None:
            try:
                title, items = fetch_homebrew_collection(collection_id)
            except (RuntimeError, OSError, ValueError, urllib.error.URLError) as exc:
                error = str(getattr(exc, "reason", "") or exc) or type(exc).__name__
                self.after(0, lambda: self.finish_link_homebrew(collection_id, mode, None, None, error))
                return
            self.after(0, lambda: self.finish_link_homebrew(collection_id, mode, title, items, None))

        self.run_worker(worker)

    def finish_link_homebrew(self, collection_id: str, mode: str, title, items, error) -> None:
        self.homebrew_fetching = False
        self.homebrew_link_button.configure(state="normal")
        if error:
            self.set_homebrew_status(f"Couldn't link that collection: {error}", error=True)
            return
        packs = load_homebrew_packs()
        if any(pack.collection_id == collection_id for pack in packs):
            return
        pack = HomebrewPack(collection_id, title, mode, True, items, _dt.datetime.now().isoformat(timespec="seconds"))
        if self.change_homebrew_packs([*packs, pack], f"Linked homebrew pack {title} ({HOMEBREW_MODES[mode]})", heading=f"Linked {title}"):
            self.homebrew_link.set("")
            self.set_homebrew_status(f"Linked {title} · {len(pack.live_ids):,} mods · {HOMEBREW_MODES[mode]}.")

    def set_homebrew_mode(self, collection_id: str, mode: str) -> None:
        packs = load_homebrew_packs()
        changed = [HomebrewPack(p.collection_id, p.title, mode if p.collection_id == collection_id else p.mode, p.enabled, p.items, p.checked_at)
                   for p in packs]
        title = next((p.title for p in packs if p.collection_id == collection_id), collection_id)
        self.change_homebrew_packs(changed, f"Homebrew pack {title} now set to {HOMEBREW_MODES[mode]}", heading=f"{title}: {HOMEBREW_MODES[mode]}")

    def set_homebrew_enabled(self, collection_id: str, enabled: bool) -> None:
        packs = load_homebrew_packs()
        changed = [HomebrewPack(p.collection_id, p.title, p.mode, enabled if p.collection_id == collection_id else p.enabled, p.items, p.checked_at)
                   for p in packs]
        title = next((p.title for p in packs if p.collection_id == collection_id), collection_id)
        self.change_homebrew_packs(changed, f"Homebrew pack {title} turned {'on' if enabled else 'off'}",
                                   heading=f"{title} turned {'on' if enabled else 'off'}")

    def unlink_homebrew_pack(self, collection_id: str) -> None:
        packs = load_homebrew_packs()
        title = next((p.title for p in packs if p.collection_id == collection_id), collection_id)
        self.change_homebrew_packs([p for p in packs if p.collection_id != collection_id], f"Unlinked homebrew pack {title}",
                                   heading=f"Unlinked {title}", groups=homebrew_group_titles(packs))
        self.set_homebrew_status(f"Unlinked {title}. Link it again any time.")

    def change_homebrew_packs(self, new_packs: list[HomebrewPack], action: str, *, heading: str,
                              groups: dict[str, str] | None = None) -> bool:
        """Save the new homebrew setup, refresh the lists, and offer the per-mod actions for what changed."""
        old_packs = load_homebrew_packs()
        try:
            save_homebrew_packs(new_packs)
        except OSError as exc:
            self.set_homebrew_status(f"Couldn't save your homebrew packs: {exc}", error=True)
            return False
        progression = load_collection_cache()
        added, removed, sources = effective_pack_changes(progression, progression, old_packs, new_packs)
        self.progress(f"{action}: {len(added)} mod(s) join your list, {len(removed)} leave it.")
        self.refresh_homebrew_tab()
        self.refresh_lists_when_idle()
        installed = set(self.current_result.installed_ids) if self.current_result else set()
        pins = load_always_enabled_ids()
        needs_action = (any(item.item_id not in installed and not self.is_steam_subscribed(item.item_id) for item in added)
                        or any(item.item_id not in pins and self.removal_folders(item.item_id) for item in removed))
        # With nothing to download or delete, the lists already show the change, so no window opens.
        if needs_action:
            self.show_pack_changes_dialog(added, removed, applied=True, sources=sources, groups=groups, heading=heading)
        return True

    def refresh_lists_when_idle(self) -> None:
        if self._busy:
            self.after(700, self.refresh_lists_when_idle)
        else:
            self.refresh_mod_lists()

    def toggle_details(self) -> str:
        """The handle: your choice sticks, so a closed panel stays closed until you open it again."""
        self.set_details_visible(not self.details_visible)
        self.details_panel.set("open" if self.details_visible else "closed")
        self.save_configured_paths()
        return "break"

    def set_details_visible(self, visible: bool) -> None:
        if visible == self.details_visible:
            return
        self.details_visible = visible
        if not visible:
            self.schedule_mod_preview(None)
        self.layout_main_panes()
        if visible:
            self.mod_selection_changed(self.selected_tree)

    def mod_row_clicked(self, _event=None) -> None:
        """MOD DETAILS starts collapsed and opens the first time you click a mod, unless you closed it yourself."""
        if not self.details_visible and self.details_panel.get() == "auto":
            self.set_details_visible(True)

    def schedule_mod_preview(self, path: Path | None) -> None:
        if path == self.preview_path:
            return
        self.preview_path = path
        if self.preview_timer is not None:
            self.after_cancel(self.preview_timer)
            self.preview_timer = None
        if getattr(self.detail_preview, "image", None) is not None:
            self.detail_preview.configure(image="")
            self.detail_preview.image = None
            self.detail_preview.grid_remove()
        self.detail_placeholder.grid_remove()
        if path is not None:
            self.preview_timer = self.after(85, self.show_mod_preview)

    def show_mod_preview(self) -> None:
        """Only the settled selection may publish an image. Keep at most one decode in flight."""
        self.preview_timer = None
        path = self.preview_path
        if path is None:
            return
        if self.preview_read is not None:
            previous, future = self.preview_read
            if future.done() and previous != path:
                self.preview_read = None
        if self.preview_read is None:
            self.preview_read = (path, background_read(read_mod_thumbnail, path, frozenset(self.preview_cache)))
        _, future = self.preview_read
        if not future.done():
            self.preview_timer = self.after(16, self.show_mod_preview)
            return
        previous, _ = self.preview_read
        self.preview_read = None
        if previous != path:
            self.preview_timer = self.after_idle(self.show_mod_preview)
            return
        key, data = future.result()
        if key is None:
            self.detail_placeholder.grid()
            return
        if key not in self.preview_cache:
            image = None
            try:
                if isinstance(data, bytes):
                    image = tk.PhotoImage(master=self, data=data, format="PPM" if data.startswith(b"P6") else "png")
                elif isinstance(data, Path):
                    full = tk.PhotoImage(master=self, file=str(data))
                    factor = max(1, -(-full.width() // 250), -(-full.height() // 170))
                    image = full.subsample(factor, factor) if factor > 1 else full
            except tk.TclError:
                pass
            if len(self.preview_cache) >= 60:
                self.preview_cache.pop(next(iter(self.preview_cache)))
            self.preview_cache[key] = image
        image = self.preview_cache[key]
        if image is not None:
            self.detail_preview.configure(image=image)
            self.detail_preview.image = image
            self.detail_preview.grid()
        else:
            self.detail_placeholder.grid()

    PLAY_WIDTH = 220
    PLAY_MIN_WIDTH = 170

    def fit_header(self) -> None:
        """On narrow windows PLAY NOW narrows a little so the header buttons keep their room."""
        play_width = int(self.play_button.cget("width"))
        # The header's width with PLAY NOW at full size.
        base = self.header.winfo_reqwidth() + (self.PLAY_WIDTH - play_width)
        available = self.header.winfo_width()
        target = self.PLAY_WIDTH if available <= 1 else max(self.PLAY_MIN_WIDTH, min(self.PLAY_WIDTH, self.PLAY_WIDTH - (base - available)))
        if target != play_width:
            self.play_button.configure(width=target)

    def update_play_status(self) -> None:
        """Show under PLAY NOW how the next launch compares with Progression."""
        result = getattr(self, "current_result", None)
        self.play_status = pack_status(result)
        note = self.library_summary.get()
        if (result is None or not result.required) and note and not note.startswith("Loading"):
            self.play_status = PackStatus("loading", note, [note])
        self.pack_status_line.set_status(self.play_status.kind, self.play_status.headline)
        self.play_button.set_tone(self.PLAY_TONES.get(self.play_status.kind, "gold"))

    # Inactive pack mods ("changed") are your own change on top of a complete pack, like extras.
    PLAY_TONES = {"ready": "green", "extras": "blue", "changed": "blue", "download": "yellow"}

    def play_button_tooltip(self) -> str:
        if self._busy:
            return self.busy_message.get() or "Working…"
        lines = list(self.play_status.details)
        if self.pending_pack_items is not None:
            lines.append("A Progression update is available. Click the gold button to review it.")
        return "\n".join(lines)

    def update_pending_badge(self) -> None:
        """Flag when the lists differ from what RimWorld's ModsConfig.xml will load."""
        result, sort_result = self.current_result, self.current_sort_result
        pending = False
        if result and sort_result:
            planned = [package.lower() for package in config_package_ids(result, sort_result.package_ids)]
            pending = planned != raw_active_mods(result.mods_config_path)
        self.pending_label.configure(text="● Not saved yet" if pending else "")

    def fit_missing_list(self) -> None:
        """Missing Mods shrinks to its rows, giving Inactive Mods the rest of the column."""
        column_height = self.missing_column.winfo_height()
        max_rows = max(2, int(column_height * 0.4 / ModListView.ROW_HEIGHT)) if column_height > 1 else 6
        self.missing_tree.fit_rows(len(self.library_entries[2]), max_rows)

    def toggle_mod_source(self, iid: str) -> None:
        result = self.current_result
        item_id = self.row_item_ids.get(iid)
        if not result or not item_id:
            return
        item_id = result.replaced_items.get(item_id, item_id)
        if item_id not in result.dual_source_paths:
            return
        if self._busy:
            self.progress("Wait for the current operation before switching mod copies.")
            return
        source = "local" if result.mod_sources.get(item_id) == "steam" else "steam"
        package = result.installed_package_ids.get(item_id, "").lower()
        try:
            choices = load_mod_source_choices()
            choices[package] = source
            save_mod_source_choices(choices)
        except OSError as exc:
            self.progress(f"Could not save mod copy choice: {exc}")
            messagebox.showerror("Mod copy choice was not saved", str(exc))
            return
        apply_mod_source_choice(result, item_id, source)
        label = {"steam": "Steam Workshop", "local": "local folder"}[source]
        self.progress(f"Manual: {self.mod_change_name(item_id)} ({item_id}) — now uses the {label} copy. Save or Play Now writes it to ModsConfig.xml.")
        self.render_result(result)

    def mod_selection_changed(self, tree) -> None:
        if tree is None: return
        selection = tree.selection()
        if not selection and tree is not self.selected_tree: return
        if selection:
            self.selected_tree = tree
            for other in self.list_trees:
                if other is not tree and other._selection:
                    other.selection_remove(other.selection())
        selected = self.selected_item_ids()
        self.workshop_button.configure(state="normal" if self.selected_workshop_item_id() else "disabled")
        self.update_subscribe_button()
        item_id = self.row_item_ids.get(selection[0]) if selection else None
        provider_id = self.current_result.replaced_items.get(item_id, item_id) if self.current_result else item_id
        path = self.current_result.item_paths.get(provider_id) if self.current_result and provider_id else None
        folder_exists = bool(path)  # A scan supplied this path. Opening the folder rechecks it.
        self.folder_button.configure(state="normal" if folder_exists else "disabled")
        self.subscribe_button.configure(style="PanelDanger.TButton" if self.subscribe_button.cget("text") == "Unsubscribe and Delete" else "PanelAccent.TButton")
        if not self.details_visible:
            return
        self.schedule_mod_preview(path if folder_exists else None)
        row = self.row_records.get(selection[0]) if selection else None
        writer = DetailWriter(self.detail_text)
        self.detail_links = writer.links
        if not row:
            self.detail_title.set("Select a mod")
            self.detail_subtitle.set("Inspect its status and requirements")
            self.detail_pills = None
            writer.paragraph("Double-click an installed mod to enable or disable it. Shift-click selects a range.\n\n"
                             "Click a stacked source icon to switch between Workshop and local copies.")
            writer.finish()
            self.draw_detail_pills()
            return
        result = self.current_result
        self.detail_title.set(self.mod_row_name(row))
        status_text = tree.item(selection[0], "status_text") if tree.exists(selection[0]) else ""
        symbol = tree.item(selection[0], "status") if tree.exists(selection[0]) else None
        source = tree.item(selection[0], "source") if tree.exists(selection[0]) else None
        parts = [part for part in (status_text or row[0]).split(" · ") if part]
        source_label = {"steam": "Workshop", "local": "Local", "steam-missing": "Workshop"}.get(source or "", "Game" if not item_id else "")
        self.detail_pills = (symbol or "check", parts[0] if parts else row[0], source or ("game" if not item_id else ""), source_label)
        about = read_about_details(path) if path else {}
        byline = []
        if about.get("authors"):
            byline.append("by " + ", ".join(about["authors"][:3]) + (" and others" if len(about["authors"]) > 3 else ""))
        if about.get("versions"):
            byline.append("RimWorld " + ", ".join(v.lstrip("v") for v in about["versions"][-4:]))
        byline.extend(parts[1:])
        if len(selected) > 1:
            byline.append(f"{len(selected)} selected")
        self.detail_subtitle.set(" · ".join(byline))
        explanations = {
            "Missing": "In Progression, but not installed. Use Subscribe on Steam or Download Local Copy in Missing Mods to get it.",
            "Needs SteamCMD": "Steam has not made this copy loadable. A local download is needed.",
            "Enabled": "Included in the live pack and ready for the next launch.",
            "Always Enabled": "Pinned to always include. It keeps loading even when you reset to Progression. Right-click > Unpin to stop.",
            "Moved Active": "Not in Progression, but you moved it to Active, so it loads. Reset to Progression moves it back. Right-click > Pin to always include to keep it.",
            "Moved Inactive": "In Progression, but you moved it to Inactive, so it will not load. Double-click it, or use Reset to Progression, to load it again.",
            "Always Disabled": "Included in Progression, but you disabled it, so it will not load, even after Reset to Progression. Right-click > Enable to load it again.",
            "Disabled": "Installed, but not in Progression, so it will not load. Double-click it to add it, or right-click > Pin to always include.",
            "DLC excluded": "Skipped by your DLC choices, including dependent mods. Clear its Skip DLC option to include it.",
            "Included in ReGrowth 2": "The standalone mod is already included in the installed ReGrowth 2 copy. No separate download is needed.",
            "Replaced": "This retired Workshop upload is supplied by a corresponding edition in the live pack. Mod actions apply to that edition.",
        }
        explanation = explanations.get(row[0], "Official game content is kept in dependency order.")
        if result and provider_id in result.broken_subscription_ids and provider_id not in result.installed_ids:
            explanation = ("You're subscribed, but Steam's copy of this mod has no files. Steam still lists it as "
                           "installed, so it won't download it again by itself. Use Re-subscribe on Steam to fix it, "
                           "or Download Local Copy.")
        writer.paragraph(explanation)
        if result and provider_id:
            entry = result.required.get(provider_id) or result.dlc_excluded_items.get(provider_id)
            if entry and entry.homebrew:
                writer.note(f"From {result.homebrew_titles.get(entry.homebrew, 'your homebrew pack')}", "homebrew")
            elif provider_id in result.homebrew_removed and provider_id not in result.required:
                title = result.homebrew_titles.get(result.homebrew_removed[provider_id], "your homebrew pack")
                writer.note(f"Taken out by {title} (Remove from Progression)", "homebrew")
        if result and item_id in result.dlc_exclusions:
            writer.note("Excluded DLC: " + ", ".join(DLC_PACKAGES[p] for p in result.dlc_exclusions[item_id]), "warn")
        metadata = result.metadata_for_display(provider_id) if result and path else None
        if metadata:
            deps = dependencies_for_version(metadata, result.game_version or scan_game_version(result.local_mods_path, result.mods_config_path))
            if metadata.package_id in DLC_REQUIREMENT_CORRECTIONS:
                deps.add(DLC_REQUIREMENT_CORRECTIONS[metadata.package_id][1])
            if deps:
                writer.heading("Requires")
                for dep in sorted(deps, key=lambda package: self.dependency_status(package)[0].casefold()):
                    name, kind, target = self.dependency_status(dep)
                    writer.chip(name, kind, (lambda target=target, name=name: self.jump_to_mod(target, name)) if target else None)
                writer.end_chips()
        if item_id or path:
            writer.heading("Info")
            if item_id:
                writer.field("ID", item_id, copy=item_id)
            if provider_id and provider_id != item_id:
                writer.field("Replacement", provider_id, copy=provider_id)
            if metadata:
                writer.field("Package", metadata.package_id, copy=metadata.package_id)
            if path:
                writer.field("Location", self.short_mod_location(path, source), copy=str(path), open_command=self.open_selected_mod_folder)
        if about.get("description"):
            writer.heading("About")
            writer.paragraph(str(about["description"]), "description")
        writer.finish()
        self.draw_detail_pills()

    def configure_detail_tags(self) -> None:
        text = self.detail_text
        text.tag_configure("body", foreground=Rim.BODY, spacing3=2)
        text.tag_configure("description", foreground="#b9c1c8", font=(UI_FONT, 9), spacing1=1, spacing3=3)
        text.tag_configure("heading", foreground=Rim.DIM, font=(UI_FONT, 8, "bold"), spacing1=14, spacing3=5)
        text.tag_configure("key", foreground=Rim.MUTED, font=(UI_FONT, 9))
        text.tag_configure("value", foreground=Rim.BODY, font=(UI_FONT, 9), lmargin2=84)
        text.tag_configure("copy", foreground=Rim.DIM, font=(UI_FONT, 9))
        text.tag_configure("copy-hover", foreground=Rim.FOCUS)
        text.tag_configure("open", underline=False)
        text.tag_configure("note-homebrew", foreground="#c7a2ff", spacing1=6, font=(UI_FONT, 9))
        text.tag_configure("note-warn", foreground=Rim.GOLD, spacing1=6, font=(UI_FONT, 9))
        text.tag_configure("chips", spacing1=2, spacing3=2, lmargin1=0, lmargin2=0)
        for kind, (fg, bg) in self.DEPENDENCY_COLORS.items():
            text.tag_configure(f"chip-{kind}", foreground=fg, background=bg, font=(UI_FONT, 9))
        text.tag_configure("link-hover", underline=True)
        text.tag_bind("link", "<Enter>", lambda _event: text.configure(cursor="hand2"))
        text.tag_bind("link", "<Leave>", lambda _event: text.configure(cursor="arrow"))
        text.tag_bind("link", "<Button-1>", self.detail_link_clicked)

    def detail_link_clicked(self, event) -> str:
        index = self.detail_text.index(f"@{event.x},{event.y}")
        for tag in self.detail_text.tag_names(index):
            command = self.detail_links.get(tag)
            if command:
                command()
                break
        return "break"

    # Dependency chips: (text colour, fill).
    DEPENDENCY_COLORS = {"ok": ("#8fe08a", "#1b3022"), "inactive": (Rim.GOLD, "#3a2f1a"),
                         "missing": ("#ff9d6b", "#3d2419"), "game": ("#8ec0ff", "#1a2a45")}
    # Status pill colours by list symbol: (text, fill, edge).
    STATUS_PILL_COLORS = {"check": ("#8fe08a", "#1b3022", "#3f7a45"), "homebrew": ("#d2b4ff", "#2b2240", "#6f58a3"),
                          "caution": (Rim.GOLD, "#3a2f1a", "#8a6a35"), "unpacked": (Rim.MUTED, "#232a32", Rim.BUTTON_DISABLED_EDGE),
                          "disabled": (Rim.MUTED, "#232a32", Rim.BUTTON_DISABLED_EDGE), "missing": ("#ff9d6b", "#3d2419", "#94523a"),
                          "resubscribe": ("#ff9d6b", "#3d2419", "#94523a"), "game": ("#8ec0ff", "#1a2a45", "#46689c")}

    def draw_detail_pills(self) -> None:
        """Status pill ("✓ In Progression") and source pill ("Workshop"), drawn like the filter chips."""
        pills = getattr(self, "detail_pills", None)
        for canvas in (self.detail_status_pill, self.detail_source_pill):
            canvas.delete("all")
            canvas.pack_forget()
        if not pills:
            self.detail_badges.grid_remove()
            return
        self.detail_badges.grid()
        symbol, label, source, source_label = pills
        font = self.detail_pill_font
        room = max(120, int(self.inspector.cget("width")) - 28)
        fg, fill, edge = self.STATUS_PILL_COLORS.get(symbol, self.STATUS_PILL_COLORS["check"])
        width = min(room, 30 + font.measure(label) + 10)
        canvas = self.detail_status_pill
        canvas.configure(width=width)
        canvas.create_image(0, 0, anchor="nw", image=rim_shape_image(canvas, width, 22, fill, edge, radius=4))
        ModListView.draw_status(canvas, symbol, 4, 11)
        canvas.create_text(26, 11, text=label, anchor="w", fill=fg, font=font)
        canvas.pack(side="left")
        if source_label and room - width > 60:
            glyph = source if source in ("steam", "local", "game") else "steam" if source == "steam-missing" else ""
            canvas = self.detail_source_pill
            source_width = (28 if glyph else 10) + font.measure(source_label) + 10
            canvas.configure(width=source_width)
            canvas.create_image(0, 0, anchor="nw", image=rim_shape_image(canvas, source_width, 22, Rim.BUTTON, Rim.BUTTON_DISABLED_EDGE, radius=4))
            if glyph:
                canvas.create_image(4, 11, anchor="w", image=ui_glyph(canvas, glyph))
            canvas.create_text(28 if glyph else 10, 11, text=source_label, anchor="w", fill=Rim.BODY, font=font)
            canvas.pack(side="left", padx=(6, 0))

    def dependency_status(self, package: str) -> tuple[str, str, str | None]:
        """(display name, ok/inactive/missing/game, item ID to jump to) for a required package ID."""
        package = package.lower()
        if package in DLC_PACKAGES or package == "ludeon.rimworld":
            return DLC_PACKAGES.get(package, "RimWorld"), "game", None
        result = self.current_result
        by_package = getattr(self, "_detail_package_index", None)
        if result is None:
            return package, "missing", None
        if by_package is None or by_package[0] is not result:
            index = {}
            for item, pid in result.installed_package_ids.items():
                index.setdefault(pid.lower(), item)
            by_package = self._detail_package_index = (result, index)
        item_id = by_package[1].get(package)
        if not item_id:
            return package, "missing", None
        metadata = result.metadata_for_display(item_id)
        name = metadata.name if metadata else package
        active = self.tree.exists(f"active:{item_id}") or any(
            self.tree.exists(f"active:{old}") for old, new in result.replaced_items.items() if new == item_id)
        return name, "ok" if active else "inactive", item_id

    def jump_to_mod(self, item_id: str, name: str) -> None:
        """Select a mod in whichever list shows it, clearing filters or search that hide it."""
        candidates = [item_id] + [old for old, new in (self.current_result.replaced_items.items() if self.current_result else ()) if new == item_id]
        for attempt in range(2):
            for tree, kind in zip(self.list_trees, ("active", "inactive", "missing")):
                for candidate in candidates:
                    iid = f"{kind}:{candidate}"
                    if tree.exists(iid):
                        tree.selection_set(iid)
                        tree.see(iid)
                        self.mod_selection_changed(tree)
                        return
            if attempt == 0:
                self.clear_mod_filters()
                if self.mod_search.get():
                    self.mod_search.set("")
                    self.apply_mod_filters()
        self.progress(f"{name} is installed but isn't shown in the lists.")

    def short_mod_location(self, path: Path, source: str | None) -> str:
        """A short location; the copy button copies the full path."""
        parent = path.parent.name
        if source in ("steam", "steam-missing") or parent.isdigit() or parent == "294100":
            return f"Workshop › {path.name}"
        if parent.casefold() == "mods":
            return f"Mods folder › {path.name}"
        return f"{parent} › {path.name}" if parent else str(path)

    def open_selected_mod_folder(self) -> None:
        selection = self.selected_tree.selection() if self.selected_tree else ()
        if self.current_result and selection:
            item_id = self.row_item_ids.get(selection[0])
            item_id = self.current_result.replaced_items.get(item_id, item_id)
            path = self.current_result.item_paths.get(item_id)
            if path and path.is_dir():
                try:
                    open_folder(path)
                    self.progress(f"Opened mod folder: {self.mod_change_name(item_id)} — {path}.")
                except OSError as exc:
                    messagebox.showerror("Could not open folder", str(exc))

    def toggle_activity(self) -> None:
        self.log_visible = not self.log_visible
        if self.log_visible: self.log_frame.grid(row=6, column=0, sticky="ew")
        else: self.log_frame.grid_remove()
        if self.log_button is not None and self.log_button.winfo_exists():
            self.log_button.configure(text="Hide activity" if self.log_visible else "Show activity")

    def show_activity(self) -> None:
        if not self.log_visible:
            self.toggle_activity()

    def open_activity_logs(self) -> None:
        try:
            ACTIVITY_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            open_folder(ACTIVITY_LOG_PATH.parent)
            self.progress("Opened the saved activity logs folder.")
        except OSError as exc:
            messagebox.showerror("Could not open activity logs", str(exc))

    def focus_mod_search(self, _event=None):
        self.search_entry.focus_set()
        self.search_entry.selection_range(0, "end")
        return "break"

    def update_search_clear(self) -> None:
        if self.mod_search.get():
            self.search_clear.place(in_=self.search_entry, relx=1.0, x=-8, rely=0.5, anchor="e")
        else:
            self.search_clear.place_forget()

    def clear_mod_search(self) -> None:
        if self.mod_search_after_id is not None:
            self.after_cancel(self.mod_search_after_id)
            self.mod_search_after_id = None
        self.mod_search.set("")
        self.apply_mod_filters()

    def schedule_mod_search(self) -> None:
        self.update_search_clear()
        if self.mod_search_after_id is not None:
            self.after_cancel(self.mod_search_after_id)
        self.mod_search_after_id = self.after(65, self.apply_scheduled_mod_search)

    def apply_scheduled_mod_search(self) -> None:
        self.mod_search_after_id = None
        self.apply_mod_filters()

    def selected_item_ids(self) -> set[str]:
        tree = self.selected_tree or self.tree
        ids = {self.row_item_ids[item] for item in tree.selection() if item in self.row_item_ids}
        return {self.current_result.replaced_items.get(item, item) for item in ids} if self.current_result else ids

    def selected_workshop_item_id(self) -> str | None:
        tree = self.selected_tree or self.tree
        for row_id in tree.selection():
            item_id = self.row_item_ids.get(row_id)
            if self.current_result: item_id = self.current_result.replaced_items.get(item_id, item_id)
            if item_id and item_id.isdigit(): return item_id
        return None

    def show_mod_context_menu(self, event: tk.Event, tree=None) -> None:
        tree = tree or self.tree
        row_id = tree.identify_row(event.y)
        if not row_id: return
        if row_id not in tree.selection(): tree.selection_set(row_id)
        tree.focus(row_id)
        self.mod_selection_changed(tree)
        if self.mod_context_menu is not None:
            self.build_mod_context_menu(tree)
            try: self.mod_context_menu.tk_popup(event.x_root, event.y_root)
            finally: self.mod_context_menu.grab_release()

    def mod_context_actions(self, tree) -> list[list[tuple[str, object]]]:
        """Menu groups for the selection: only actions that make sense for that list and those mods."""
        result = self.current_result
        selection = [iid for iid in tree.selection() if tree.item(iid, "category") != "game"]
        ids = {self.row_item_ids[iid] for iid in selection if iid in self.row_item_ids}
        if result:
            ids = {result.replaced_items.get(item_id, item_id) for item_id in ids}
        plural = len(ids) > 1
        groups: list[list[tuple[str, object]]] = []

        lists: list[tuple[str, object]] = []
        if ids and tree is self.tree:
            lists.append(("Make inactive", lambda: self.toggle_selected_activity(self.tree)))
        elif ids and tree is self.inactive_tree:
            lists.append(("Make active", lambda: self.toggle_selected_activity(self.inactive_tree)))
        elif ids and tree is self.missing_tree and result and download_target_ids(result):
            lists.append(("Download missing mods", self.download_missing))
        groups.append(lists)

        choices_group: list[tuple[str, object]] = []
        if result and ids:
            try:
                choices = load_mod_choices()
            except OSError:
                choices = {key: set() for key in ("pinned", "disabled", "active", "inactive")}
            pack = ids & set(result.required)
            extras = ids - pack - set(result.dlc_exclusions) - set(result.replaced_items)
            if pack - choices["disabled"]:
                choices_group.append(("Disable", self.disable_selected))
            if pack & choices["disabled"]:
                choices_group.append(("Enable", self.enable_selected))
            if extras - choices["pinned"]:
                choices_group.append(("Pin to always include", self.pin_selected))
            if extras & choices["pinned"]:
                choices_group.append(("Unpin", self.unpin_selected))
            # Anything the items above do not undo (a list move, or an old pin on a pack mod).
            if ids & (choices["active"] | choices["inactive"] | (choices["pinned"] & pack)):
                choices_group.append(("Reset to Progression default", self.reset_selected))
        groups.append(choices_group)

        subscribed, unsubscribed = self.selected_subscription_split()
        steam: list[tuple[str, object]] = []
        if self.selected_broken_ids():
            steam.append(("Re-subscribe on Steam", self.resubscribe_selected))
        if unsubscribed:
            steam.append(("Subscribe on Steam", lambda: self.change_selected_subscription("subscribe")))
        if self.selected_removal_targets():
            steam.append(("Unsubscribe and Delete" if subscribed else "Delete", self.remove_selected_mods))
        groups.append(steam)

        links: list[tuple[str, object]] = []
        if self.selected_workshop_item_id():
            links += [("Open in Steam", self.open_selected_workshop_in_steam),
                      ("Open in Web Browser", self.open_selected_workshop_page),
                      ("Copy Workshop URL", self.copy_selected_workshop_url)]
        if str(self.folder_button.cget("state")) == "normal" and not plural:
            links.append(("Open mod folder", self.open_selected_mod_folder))
        groups.append(links)
        return [group for group in groups if group]

    def build_mod_context_menu(self, tree) -> None:
        menu = self.mod_context_menu
        menu.delete(0, "end")
        changes = {"Make inactive", "Make active", "Download missing mods", "Reset to Progression default",
                   "Disable", "Enable", "Pin to always include", "Unpin",
                   "Subscribe on Steam", "Re-subscribe on Steam", "Unsubscribe and Delete", "Delete"}
        groups = self.mod_context_actions(tree)
        for index, group in enumerate(groups):
            if index:
                menu.add_separator()
            for label, command in group:
                state = "disabled" if self._busy and label in changes else "normal"
                menu.add_command(label=label, command=command, state=state)
        if not groups:
            menu.add_command(label="RimWorld and its DLCs are managed by Steam", state="disabled")

    def open_selected_workshop_page(self) -> None:
        item_id = self.selected_workshop_item_id()
        if item_id:
            webbrowser.open(WORKSHOP_URL.format(id=item_id))
            self.progress(f"Opened Workshop: {self.mod_change_name(item_id)} ({item_id}).")

    def selected_workshop_item_ids(self) -> list[str]:
        tree = self.selected_tree or self.tree
        ids = {}
        for row_id in tree.selection():
            item_id = self.row_item_ids.get(row_id)
            if item_id and self.current_result:
                item_id = self.current_result.replaced_items.get(item_id, item_id)
            if item_id and item_id.isdigit():
                ids[item_id] = None
        return list(ids)

    def is_steam_subscribed(self, item_id: str) -> bool:
        """Steam keeps subscribed Workshop mods in its own workshop folder."""
        workshop = self.workshop_path.get().strip()
        folder = Path(workshop) / item_id if workshop and item_id.isdigit() else None
        return folder is not None and folder.is_dir() and folder_has_files(folder)

    def selected_subscription_split(self, *, for_display=False) -> tuple[list[str], list[str]]:
        """(subscribed, not subscribed). Mods Steam left empty count as subscribed: Steam still has them."""
        ids = self.selected_workshop_item_ids()
        broken = self.broken_subscription_ids()
        subscribed, unsubscribed = [], []
        scanned = self.current_result.workshop_folder_ids if for_display and self.current_result else None
        for item_id in ids:
            in_steam = item_id in broken or (item_id in scanned if scanned is not None else self.is_steam_subscribed(item_id))
            (subscribed if in_steam else unsubscribed).append(item_id)
        return subscribed, unsubscribed

    def update_subscribe_button(self) -> None:
        subscribed, unsubscribed = self.selected_subscription_split(for_display=True)
        if not subscribed and not unsubscribed:
            self.subscribe_button.configure(text="Subscribe on Steam", state="disabled")
            return
        label = "Subscribe on Steam" if unsubscribed else "Re-subscribe on Steam" if self.selected_broken_ids() else "Unsubscribe and Delete"
        self.subscribe_button.configure(text=label, state="disabled" if self._busy else "normal")

    def subscribe_button_tooltip(self) -> str:
        subscribed, unsubscribed = self.selected_subscription_split(for_display=True)
        if unsubscribed:
            return "Subscribe with the Steam app you're signed in to. Steam then downloads and updates the mod for you."
        if self.selected_broken_ids():
            return ("Steam lists this mod as installed, but its folder is empty, so Steam won't download it by itself. "
                    "Re-subscribing unsubscribes and subscribes again, and Steam downloads it fresh.")
        if subscribed:
            return "Unsubscribe with the Steam app you're signed in to and delete the mod's files from this PC."
        return "Select a Steam Workshop mod to subscribe or unsubscribe."

    def toggle_selected_subscription(self) -> None:
        subscribed, unsubscribed = self.selected_subscription_split()
        if unsubscribed:
            self.change_selected_subscription("subscribe")
        elif self.selected_broken_ids():
            self.resubscribe_selected()
        else:
            self.remove_selected_mods()

    def change_selected_subscription(self, action: str) -> None:
        if action != "subscribe":
            self.remove_selected_mods()
            return
        _subscribed, unsubscribed = self.selected_subscription_split()
        if unsubscribed:
            self.run_steam_subscription("subscribe", unsubscribed)

    def removal_folders(self, item_id: str) -> list[Path]:
        """The Workshop copy and the SteamCMD copy of a Workshop mod. Custom-named local folders are never touched."""
        folders: list[Path] = []
        for root_text in (self.workshop_path.get(), self.local_mods_path.get()):
            root_text = root_text.strip()
            if not root_text or not item_id.isdigit():
                continue
            root = Path(root_text)
            folder = root / item_id
            try:
                if folder.is_dir() and folder.resolve().parent == root.resolve():
                    folders.append(folder)
            except OSError:
                continue
        return folders

    def selected_removal_targets(self) -> list[str]:
        return [item_id for item_id in self.selected_workshop_item_ids() if self.removal_folders(item_id)]

    def remove_selected_mods(self) -> None:
        targets = self.selected_removal_targets()
        if not targets or self._busy:
            return
        broken = self.broken_subscription_ids()
        subscribed = [item_id for item_id in targets if item_id in broken or self.is_steam_subscribed(item_id)]
        folders = [folder for item_id in targets for folder in self.removal_folders(item_id)]
        count = f"{len(targets)} mod{'s' if len(targets) != 1 else ''}"
        title = "Unsubscribe and Delete" if subscribed else "Delete"
        listed = "\n".join(f"• {self.mod_change_name(item_id)}" for item_id in targets[:10])
        if len(targets) > 10:
            listed += f"\n…and {len(targets) - 10} more"
        steps = []
        if subscribed:
            steps.append(f"unsubscribe from {len(subscribed)} on Steam")
        steps.append(f"delete {len(folders)} folder{'s' if len(folders) != 1 else ''} from this PC for good")
        message = f"{title} {count}? This will {' and '.join(steps)}.\n\n{listed}"
        if self.current_result and any(item_id in self.current_result.required for item_id in targets):
            message += "\n\nMods that are in Progression will show up under Missing Mods again."
        if not messagebox.askyesno(title, message, icon="warning", parent=self):
            return
        self.run_mod_removal(targets, subscribed)

    def run_mod_removal(self, targets: list[str], subscribed: list[str]) -> None:
        game_root = rimworld_game_root_from_mods_path(Path(self.local_mods_path.get()))

        def worker() -> None:
            failed: dict[str, str] = {}
            account = ""
            if subscribed:
                try:
                    report = steam_ugc_request(game_root, "unsubscribe", subscribed)
                except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
                    error = str(exc)
                    self.progress(f"Steam unsubscribe failed, so nothing was deleted: {error}")
                    self.after(0, lambda: messagebox.showerror("Steam", f"{error}\n\nNothing was deleted.", parent=self))
                    return
                account = f" as {report['user']}" if report.get("user") else ""
                for item_id in subscribed:
                    entry = report.get("results", {}).get(item_id, {})
                    if entry.get("result") != STEAM_RESULT_OK:
                        failed[item_id] = entry.get("error") or f"Steam result {entry.get('result', 0)}"
            removed: list[str] = []
            workshop_root = Path(self.workshop_path.get().strip()) if self.workshop_path.get().strip() else None
            # Steam handles every unsubscribed mod at once, so they all share one wait.
            deadline = time.monotonic() + STEAM_REMOVAL_WAIT_SECONDS
            for item_id in targets:
                if item_id in failed:
                    continue
                name = self.mod_change_name(item_id)
                try:
                    removed_by = remove_unsubscribed_mod(
                        self.removal_folders(item_id), workshop_root, item_id in subscribed,
                        wait=max(0.0, deadline - time.monotonic()), on_wait=lambda name=name: self.progress(f"Waiting for Steam to remove {name}'s files…"))
                except OSError as exc:
                    failed[item_id] = str(exc)
                    continue
                removed.append(item_id)
                self.progress(removal_summary(f"{name} ({item_id})", item_id in subscribed, removed_by, account))
            for item_id, reason in failed.items():
                self.progress(f"Could not remove {self.mod_change_name(item_id)} ({item_id}): {reason}.")
            if failed:
                message = f"{len(failed)} of {len(targets)} mods couldn't be removed. Show activity has the details."
                self.after(0, lambda: messagebox.showwarning("Remove mods", message, parent=self))
            if removed:
                self.after(0, lambda: self.watch_subscription_changes("unsubscribe", removed, time.monotonic()))
                self.sweep_skip.difference_update(removed)
                self.after(0, lambda: self.sweep_removed_shells(removed, time.monotonic()))

        self.run_busy_worker("Removing mods...", worker)

    def broken_subscription_ids(self) -> set[str]:
        return set(self.current_result.broken_subscription_ids) if self.current_result else set()

    def selected_broken_ids(self) -> list[str]:
        broken = self.broken_subscription_ids()
        return [item_id for item_id in self.selected_workshop_item_ids() if item_id in broken]

    def resubscribe_selected(self) -> None:
        broken = self.selected_broken_ids()
        if broken and not self._busy:
            self.run_steam_subscription("subscribe", broken)

    def run_steam_subscription(self, action: str, item_ids: list[str]) -> None:
        """Subscribe or unsubscribe with the Steam app. Subscribing to a mod Steam left empty (see
        broken_steam_subscriptions) re-subscribes it, so Steam downloads it again."""
        game_root = rimworld_game_root_from_mods_path(Path(self.local_mods_path.get()))
        broken = [item_id for item_id in item_ids if item_id in self.broken_subscription_ids()] if action == "subscribe" else []
        plain = [item_id for item_id in item_ids if item_id not in broken]
        verb = "Re-subscribing" if broken and not plain else "Subscribing" if action == "subscribe" else "Unsubscribing"
        workshop = Path(self.workshop_path.get().strip() or ".")
        if action == "subscribe":
            # A mod removed a moment ago and subscribed again keeps its folder while Steam downloads.
            self.sweep_skip.update(item_ids)

        def worker() -> None:
            done: list[str] = []
            failures: dict[str, str] = {}
            account = ""
            try:
                if broken:
                    fixed, broken_failures, account = resubscribe_steam_mods(game_root, broken, workshop, self.progress, self.mod_change_name)
                    done += fixed
                    failures.update(broken_failures)
                if plain:
                    report = steam_ugc_request(game_root, action, plain)
                    results = report.get("results", {})
                    account = f" as {report['user']}" if report.get("user") else account
                    past = "Subscribed to" if action == "subscribe" else "Unsubscribed from"
                    for item_id in plain:
                        entry = results.get(item_id, {})
                        if entry.get("result") == STEAM_RESULT_OK:
                            done.append(item_id)
                            self.progress(f"{past} {self.mod_change_name(item_id)} ({item_id}) on Steam{account}.")
                        else:
                            failures[item_id] = f"Steam could not {action}: " + (entry.get("error") or f"Steam result {entry.get('result', 0)}")
            except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
                error = str(exc)
                self.progress(f"Steam {action} failed: {error}")
                self.after(0, lambda: messagebox.showerror("Steam", error, parent=self))
                if not done:
                    return
            failed = list(failures)
            for item_id, reason in failures.items():
                self.progress(f"{self.mod_change_name(item_id)} ({item_id}): {reason}.")
            if failed:
                message = f"Steam couldn't {action} {len(failed)} of {len(item_ids)} mod{'s' if len(item_ids) != 1 else ''}. Show activity has the details."
                self.after(0, lambda: messagebox.showwarning("Steam", message, parent=self))
            if done:
                if action == "subscribe":
                    self.progress("Steam is downloading the subscribed mods. The lists update when they arrive.")
                self.after(0, lambda: self.watch_subscription_changes(action, done, time.monotonic()))
                if action == "unsubscribe":
                    self.after(0, lambda: self.sweep_removed_shells(done, time.monotonic()))

        self.run_busy_worker(f"{verb} on Steam...", worker)

    SHELL_SWEEP_SECONDS = 180
    SHELL_SWEEP_MS = 5000

    def sweep_removed_shells(self, item_ids: list[str], started: float) -> None:
        """Steam can rebuild an unsubscribed mod's folder tree, with no files in it, up to a minute or
        two after the unsubscribe. Delete those empty shells as they appear. A folder that gets files
        again (the mod was resubscribed) is left alone."""
        workshop_text = self.workshop_path.get().strip()
        if not workshop_text:
            return
        workshop = Path(workshop_text)
        still_watching: list[str] = []
        for item_id in item_ids:
            if item_id in getattr(self, "sweep_skip", ()):
                continue  # Subscribed again since: Steam is putting it back.
            folder = workshop / item_id
            if not folder.is_dir():
                still_watching.append(item_id)
                continue
            if folder_has_files(folder):
                continue  # Resubscribed: Steam is putting the mod back.
            try:
                remove_mod_folder(folder)
                self.progress(f"Deleted the empty folder Steam left behind for {self.mod_change_name(item_id)} ({item_id}).")
            except OSError:
                pass  # Steam may still hold it; try again next pass.
            still_watching.append(item_id)
        if still_watching and time.monotonic() - started < self.SHELL_SWEEP_SECONDS:
            self.after(self.SHELL_SWEEP_MS, lambda: self.sweep_removed_shells(still_watching, started))

    def watch_subscription_changes(self, action: str, item_ids: list[str], started: float) -> None:
        """Rescan once Steam has added or removed the mod folders, or after a time limit."""
        workshop = Path(self.workshop_path.get())
        if action == "subscribe":
            settled = all((workshop / item_id / "About" / "About.xml").is_file() for item_id in item_ids)
            limit = 300
        else:
            settled = not any((workshop / item_id).exists() and folder_has_files(workshop / item_id) for item_id in item_ids)
            limit = 30
        if settled or time.monotonic() - started > limit:
            if self._busy:
                self.after(3000, lambda: self.watch_subscription_changes(action, item_ids, started))
                return
            if not settled and action == "subscribe":
                self.progress("Steam is still downloading. Look for Progression updates refreshes the lists when it finishes.")
            self.load_installed_on_startup()
            return
        self.after(3000, lambda: self.watch_subscription_changes(action, item_ids, started))

    def open_selected_workshop_in_steam(self) -> None:
        item_id = self.selected_workshop_item_id()
        if not item_id:
            return
        if getattr(self, "workshop_shift_click", False):
            self.workshop_shift_click = False
            self.open_selected_workshop_page()  # Shift-click opens the browser instead.
            return
        url = "steam://openurl/" + WORKSHOP_URL.format(id=item_id)
        try:
            if sys.platform == "win32":
                os.startfile(url)  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", url])
            self.progress(f"Opened in Steam: {self.mod_change_name(item_id)} ({item_id}).")
        except OSError as exc:
            self.progress(f"Could not open Steam ({exc}); opening the Workshop page in your browser instead.")
            self.open_selected_workshop_page()

    def copy_selected_workshop_url(self) -> None:
        item_id = self.selected_workshop_item_id()
        if not item_id:
            return
        url = WORKSHOP_URL.format(id=item_id)
        self.clipboard_clear()
        self.clipboard_append(url)
        self.update()
        self.progress(f"Copied Workshop URL: {self.mod_change_name(item_id)} ({item_id}).")

    def progress(self, message: str) -> None:
        try:
            line = append_activity_log(message)
        except OSError as exc:
            line = f"{_dt.datetime.now().strftime('%H:%M:%S')}  {message}\nActivity log could not be saved: {exc}\n"
        with self._activity_lock:
            self._activity_lines.append((line, message))
            if self._activity_scheduled:
                return
            self._activity_scheduled = True
        self.after(32, self.flush_activity)

    def flush_activity(self):
        with self._activity_lock:
            entries, self._activity_lines = self._activity_lines, []
            self._activity_scheduled = False
        if self._busy:
            for _, message in reversed(entries):
                if message.startswith(("SteamCMD: ", "Fetching ", "Scanning ", "Downloading ", "Launching ")):
                    self.busy_message.set(message.removeprefix("SteamCMD: "))
                    break
        follow = not self.log_visible or self.status.yview()[1] >= 0.999
        self.status.configure(state="normal")
        self.status.insert("end", "".join(line for line, _ in entries))
        lines = int(self.status.index("end-1c").split(".")[0])
        if lines > 1200:
            self.status.delete("1.0", f"{lines - 1000}.0")
        if follow:
            self.status.see("end")
        self.status.configure(state="disabled")

    def choose_workshop(self) -> None:
        path = filedialog.askdirectory(initialdir=self.workshop_path.get() or str(Path.home()))
        if path:
            self.workshop_path.set(path)
            self.save_configured_paths()

    def choose_mods_config(self) -> None:
        path = filedialog.askopenfilename(
            initialdir=str(Path(self.mods_config_path.get()).parent),
            filetypes=[("RimWorld config", "ModsConfig.xml"), ("XML files", "*.xml"), ("All files", "*.*")],
        )
        if path:
            self.mods_config_path.set(path)
            self.save_configured_paths()

    def choose_local_mods(self) -> None:
        path = filedialog.askdirectory(initialdir=self.local_mods_path.get() or str(Path.home()))
        if path:
            self.local_mods_path.set(path)
            self.save_configured_paths()

    def choose_steamcmd(self) -> None:
        initial = self.steamcmd_path.get()
        initial_dir = str(Path(initial).parent) if initial else str(Path.home())
        steamcmd_pattern = "steamcmd.exe" if sys.platform == "win32" else "steamcmd*"
        path = filedialog.askopenfilename(
            initialdir=initial_dir,
            filetypes=[("SteamCMD", steamcmd_pattern), ("Executables", "*"), ("All files", "*.*")],
        )
        if path:
            resolved = resolved_executable_path(path)
            self.steamcmd_path.set(str(resolved) if resolved else path)
            self.save_configured_paths()

    def install_steamcmd_for_user(self) -> None:
        def worker() -> None:
            try:
                installed_path = install_steamcmd(self.progress)
                self.after(0, lambda: self.steamcmd_path.set(str(installed_path)))
                self.after(0, self.save_configured_paths)
                self.after(
                    0,
                    lambda: messagebox.showinfo(
                        "SteamCMD installed",
                        f"SteamCMD was installed and configured at:\n\n{installed_path}",
                    ),
                )
            except (RuntimeError, OSError, urllib.error.URLError, zipfile.BadZipFile) as exc:
                error = str(exc)
                self.progress(f"SteamCMD installation failed: {error}")
                self.after(0, lambda: messagebox.showerror("SteamCMD installation failed", error))

        self.run_busy_worker("Downloading missing mods...", worker)

    def save_configured_paths(self) -> None:
        steamcmd_text = self.steamcmd_path.get().strip()
        resolved_steamcmd = resolved_executable_path(steamcmd_text)
        if resolved_steamcmd:
            steamcmd_text = str(resolved_steamcmd)
            if self.steamcmd_path.get() != steamcmd_text:
                self.steamcmd_path.set(steamcmd_text)
        try:
            previous_settings = load_settings()
            current_settings = {
                "workshop_path": self.workshop_path.get().strip(),
                "local_mods_path": self.local_mods_path.get().strip(),
                "mods_config_path": self.mods_config_path.get().strip(),
                "steamcmd_path": steamcmd_text,
                "exclude_cosmetics": self.exclude_cosmetics.get(),
                "excluded_dlcs": sorted(self.selected_excluded_dlcs()),
                "auto_update_on_launch": self.auto_update_on_launch.get(),
                "check_pack_on_launch": self.check_pack_on_launch.get(),
                "details_side": self.details_side.get(),
                "details_panel": self.details_panel.get(),
                "missing_mods_action": self.missing_mods_action.get(),
            }
            current_settings = {key: value for key, value in current_settings.items() if value != ""}
            if current_settings == previous_settings:
                return
            save_settings(current_settings)
            labels = {"workshop_path": "Workshop folder", "local_mods_path": "Local mods folder", "mods_config_path": "ModsConfig path",
                      "steamcmd_path": "SteamCMD path",
                      "exclude_cosmetics": "Exclude Cosmetics", "excluded_dlcs": "Skip DLC", "auto_update_on_launch": "Auto-update on launch",
                      "check_pack_on_launch": "Check Progression for updates on launch",
                      "details_side": "Mod details panel side",
                      "details_panel": "Mod details panel", "missing_mods_action": "When mods are missing at Play Now"}
            for key, label in labels.items():
                before, after = previous_settings.get(key), current_settings.get(key)
                if before != after:
                    def display(value):
                        if key == "excluded_dlcs": return ", ".join(DLC_PACKAGES.get(p, p) for p in (value or [])) or "None"
                        if isinstance(value, bool): return "On" if value else "Off"
                        if key == "missing_mods_action": return MISSING_MOD_ACTIONS.get(str(value), "Ask me")
                        if key == "details_panel": return {"auto": "Opens when you click a mod", "open": "Open", "closed": "Closed"}.get(str(value), "Opens when you click a mod")
                        return str(value or "Not set")
                    self.progress(f"Setting changed: {label} — {display(before)} → {display(after)}.")
        except OSError as exc:
            self.progress(f"Could not save paths: {exc}")

    def start_update_check(self) -> None:
        def worker() -> None:
            try:
                update = check_for_update(APP_VERSION, sys.platform, platform.machine())
            except (OSError, ValueError, TypeError, AttributeError, KeyError):
                return  # An offline launcher remains usable.
            if update:
                try:
                    self.after(0, self.show_launcher_update, update)
                except (RuntimeError, tk.TclError):
                    pass  # The launcher closed while GitHub was responding.

        self.run_worker(worker)

    def can_install_launcher_update(self) -> bool:
        return bool(self.launcher_update and self.launcher_update.checksum_available
                    and sys.platform == "win32" and getattr(sys, "frozen", False)
                    and Path(sys.executable).suffix.lower() == ".exe")

    def show_launcher_update(self, update: LauncherUpdate) -> None:
        self.launcher_update = update
        self.update_label.set(f"Update available · v{update.version}")
        self.update_button.configure(
            text="Update & restart" if self.can_install_launcher_update() else "Download update",
            state="disabled" if self._busy else "normal",
        )
        self.update_banner.grid()

    def choose_launcher_update(self) -> None:
        update = self.launcher_update
        if not update or self._busy:
            return
        if not self.can_install_launcher_update():
            webbrowser.open(update.download_url)
            return

        executable = Path(sys.executable)
        self.update_in_progress = True
        self.set_busy("Downloading launcher update…")
        self.update_label.set(f"Downloading launcher v{update.version}…")

        def report_download(received: int, total: int | None) -> None:
            mib = 1024 ** 2
            if total:
                detail = f"{min(100, received * 100 // total)}% · {received / mib:.1f} / {total / mib:.1f} MiB"
            else:
                detail = f"{received / mib:.1f} MiB received"
            self.after(0, self.update_label.set, f"Downloading launcher v{update.version} · {detail}")

        def worker() -> None:
            try:
                staged, checksum = stage_windows_update(update, executable, self.progress, report_download)
            except (OSError, ValueError, RuntimeError) as exc:
                self.after(0, self.launcher_update_failed, str(exc))
            else:
                self.after(0, self.finish_launcher_update, executable, staged, checksum)

        self.run_worker(worker)

    def launcher_update_failed(self, reason: str) -> None:
        self.update_in_progress = False
        self.clear_busy()
        update = self.launcher_update
        if update:
            self.show_launcher_update(update)
            if messagebox.askyesno(
                "Launcher update failed",
                f"{reason}\n\nOpen the release page to download the update manually?",
                parent=self,
            ):
                webbrowser.open(update.release_url)

    def finish_launcher_update(self, executable: Path, staged: Path, checksum: str) -> None:
        try:
            self.save_configured_paths()
            start_windows_handoff(executable, staged, checksum)
        except (OSError, ValueError, KeyError) as exc:
            shutil.rmtree(staged.parent, ignore_errors=True)
            self.launcher_update_failed(str(exc))
            return
        self.destroy()

    def close_app(self) -> None:
        if self.update_in_progress:
            return
        self.save_configured_paths()
        self.destroy()

    def cosmetics_setting_changed(self) -> None:
        self.save_configured_paths()
        state = "excluded" if self.exclude_cosmetics.get() else "included"
        self.progress(f"Cosmetics pack is now {state}.")
        if self.current_result is not None:
            self.start_scan()

    def selected_excluded_dlcs(self) -> set[str]:
        return {package for package, variable in self.dlc_choices.items() if variable.get()}

    def dlc_setting_changed(self) -> None:
        if getattr(self, "_busy", False):
            saved = normalize_excluded_dlcs(load_settings().get("excluded_dlcs", []))
            for package, variable in self.dlc_choices.items():
                variable.set(package in saved)
            self.progress("Wait for the current operation before changing DLC exclusions.")
            return
        self.save_configured_paths()
        self.load_installed_on_startup()

    def auto_detect_paths(self) -> None:
        self.workshop_path.set(str(default_workshop_path()))
        self.local_mods_path.set(str(default_rimworld_mods_path()))
        self.mods_config_path.set(str(default_mods_config_path()))
        detected_steamcmd = find_steamcmd()
        self.steamcmd_path.set(str(detected_steamcmd) if detected_steamcmd else "")
        self.save_configured_paths()
        if detected_steamcmd:
            self.progress(f"Auto-detected SteamCMD at {detected_steamcmd}")
        else:
            self.progress(
                "SteamCMD was not found. Use Install SteamCMD for automatic setup, "
                "or select SteamCMD manually."
            )

    def auto_detect_invalid_paths(self) -> None:
        detected: list[str] = []
        workshop = Path(self.workshop_path.get().strip()) if self.workshop_path.get().strip() else None
        if workshop is None or not workshop.exists():
            self.workshop_path.set(str(default_workshop_path()))
            detected.append("Workshop")

        local_mods = Path(self.local_mods_path.get().strip()) if self.local_mods_path.get().strip() else None
        if local_mods is None or not local_mods.exists():
            workshop = Path(self.workshop_path.get().strip()) if self.workshop_path.get().strip() else None
            beside = rimworld_mods_path_beside(workshop) if workshop and workshop.exists() else None
            self.local_mods_path.set(str(beside or default_rimworld_mods_path()))
            detected.append("Local Mods")

        mods_config = Path(self.mods_config_path.get().strip()) if self.mods_config_path.get().strip() else None
        if mods_config is None or not mods_config.parent.exists():
            self.mods_config_path.set(str(default_mods_config_path()))
            detected.append("ModsConfig")

        configured_steamcmd = resolved_executable_path(self.steamcmd_path.get())
        if configured_steamcmd:
            canonical_path = str(configured_steamcmd)
            if self.steamcmd_path.get() != canonical_path:
                self.steamcmd_path.set(canonical_path)
                detected.append("SteamCMD")
        else:
            detected_steamcmd = find_steamcmd()
            self.steamcmd_path.set(str(detected_steamcmd) if detected_steamcmd else "")
            if detected_steamcmd:
                detected.append("SteamCMD")

        if detected:
            self.save_configured_paths()
            self.progress(f"Play Now auto-detected invalid or missing paths: {', '.join(detected)}.")

    def run_worker(self, target) -> None:
        threading.Thread(target=target, daemon=True).start()

    def set_busy(self, message: str) -> None:
        self._busy = True
        self.summary_label.grid_remove()
        self.operation_label.grid()
        self.pack_update_button.state(["disabled"])
        self.refresh_button.set_enabled(False)
        for button in (self.save_button, self.sort_button, self.load_save_button):
            button.state(["disabled"])
        self.update_button.configure(state="disabled")
        self.update_reset_pack_button()
        self.subscribe_button.configure(state="disabled")
        self.missing_download_button.configure(state="disabled")
        self.missing_subscribe_button.configure(state="disabled")
        self.play_button.configure(state="disabled", text="WORKING…")
        self.play_button.start_indeterminate()
        self.busy_message.set(message)

    def update_busy_download_progress(self, completed: int, total: int) -> None:
        def apply() -> None:
            remaining = max(total - completed, 0)
            self.play_button.set_progress(completed, total)
            self.busy_message.set(f"{completed} of {total} mods complete - {remaining} remaining")
            self.play_button.configure(text=f"{completed}/{total} MODS")

        self.after(0, apply)

    def update_busy_check_progress(self, checked: int, total: int) -> None:
        def apply() -> None:
            remaining = max(total - checked, 0)
            self.play_button.set_progress(checked, total)
            self.busy_message.set(f"{checked} of {total} mods checked - {remaining} left")
            self.play_button.configure(text=f"{checked}/{total} CHECKED")

        self.after(0, apply)

    def clear_busy(self) -> None:
        self._busy = False
        self.operation_label.grid_remove()
        self.summary_label.grid()
        self.pack_update_button.state(["!disabled"])
        self.refresh_button.set_enabled(True)
        for button in (self.save_button, self.sort_button, self.load_save_button):
            button.state(["!disabled"])
        if self.launcher_update:
            self.update_button.configure(state="normal")
        for checkbox in self.dlc_checkbuttons:
            checkbox.configure(state="normal")
        self.play_button.reset()
        self.busy_message.set("")
        self.play_button.configure(state="normal", text="PLAY NOW")
        self.update_reset_pack_button()
        if self.current_result is not None:
            self.update_missing_download_button()
            self.update_pending_badge()

        self.mod_selection_changed(self.selected_tree)

    def run_busy_worker(self, message: str, target) -> None:
        if getattr(self, "_busy", False):
            self.progress("Wait for the current launcher operation to finish.")
            return
        self.set_busy(message)
        self.progress(f"Action started: {message}")
        for checkbox in self.dlc_checkbuttons:
            checkbox.configure(state="disabled")

        def wrapped() -> None:
            try:
                target()
            finally:
                self.after(0, self.clear_busy)

        self.run_worker(wrapped)

    def scan_paths(self, progress) -> ScanResult:
        return self.scan_paths_with_required(fetch_required_items(progress), progress)

    def scan_paths_with_required(
        self,
        required: dict[str, WorkshopItem],
        progress,
    ) -> ScanResult:
        self.save_configured_paths()
        # Homebrew packs apply on top of whatever Progression list is passed in.
        packs = load_homebrew_packs()
        composed, removed = compose_pack(required, packs)
        result = scan_with_required(
            composed,
            Path(self.workshop_path.get()),
            Path(self.local_mods_path.get()),
            Path(self.mods_config_path.get()),
            progress,
            exclude_cosmetics=self.exclude_cosmetics.get(),
            excluded_dlcs=self.selected_excluded_dlcs(),
        )
        return annotate_homebrew(result, removed, packs)

    def apply_updates_before_launch(
        self,
        result: ScanResult,
        required_snapshot: dict[str, WorkshopItem],
    ) -> ScanResult:
        local_targets = [
            item_id for item_id in steamcmd_update_target_ids(result)
            if item_id not in result.disabled_ids or item_id in result.always_enabled_ids
        ]
        if not local_targets:
            self.progress("No enabled SteamCMD mods need an update check. Steam manages subscribed mods.")
            return result

        self.progress(
            f"Pre-launch update check: {len(local_targets)} enabled SteamCMD mod(s). "
            "Steam manages subscribed Workshop mods."
        )
        unavailable_ids: set[str] = set()
        remote_times = fetch_remote_update_times(
            local_targets,
            self.progress,
            progress_count=self.update_busy_check_progress,
            unavailable_out=unavailable_ids,
        )
        resolved_steamcmd = find_or_install_steamcmd(self.progress)
        self.after(0, lambda: self.steamcmd_path.set(str(resolved_steamcmd)))
        self.after(0, self.save_configured_paths)

        local_outdated, local_unknown = workshop_outdated_ids(
            local_targets,
            steamcmd_acf_path(resolved_steamcmd.parent),
            remote_times,
            refresh_untracked=True,
        )
        reused = reuse_current_workshop_copies(result, local_outdated, remote_times, self.progress)
        if reused:
            result = self.scan_paths_with_required(required_snapshot, self.progress)
            local_outdated = [item_id for item_id in local_outdated if item_id not in reused]

        if local_outdated:
            recorded_local_times = parse_steamcmd_update_times(resolved_steamcmd.parent)
            unverified = sum(item_id not in recorded_local_times for item_id in local_outdated)
            self.progress(f"SteamCMD refresh: {len(local_outdated) - unverified} known updates and {unverified} existing local mod(s) without a download record. These are not new pack additions.")
            self.after(0, self.show_activity)
            pending_downloads = download_target_ids(result)
            unchecked = [item_id for item_id in pending_downloads if item_id not in remote_times and item_id not in unavailable_ids]
            if unchecked:
                remote_times.update(fetch_remote_update_times(unchecked, self.progress, unavailable_out=unavailable_ids))
            targets = local_outdated
            if pending_downloads and all(item_id in remote_times for item_id in pending_downloads):
                targets = list(dict.fromkeys([*local_outdated, *pending_downloads]))
                self.progress(f"Downloading {len(local_outdated)} updates and {len(pending_downloads)} pending mods together.")
            try:
                run_steamcmd_downloads(
                    result,
                    self.progress,
                    targets=targets,
                    progress_count=self.update_busy_download_progress,
                    checked_update_times=remote_times,
                )
            except UnavailableWorkshopItems as exc:
                if set(exc.item_ids) & set(local_outdated):
                    raise
                if not self.review_unavailable_items(result, exc.item_ids):
                    raise SetupCancelled("Setup cancelled before changing the game configuration or launching.")
            result = self.scan_paths_with_required(required_snapshot, self.progress)
        if local_unknown:
            self.progress(f"{len(local_unknown)} installed SteamCMD mod(s) could not be version-compared.")
        if not local_outdated and not local_unknown:
            self.progress("Pre-launch update check found no updates.")
        return result

    def review_unavailable_items(self, result: ScanResult, item_ids: list[str]) -> bool:
        done = threading.Event()
        decision = {"accepted": False}
        def ask():
            try:
                self.current_result = result
                self.render_result(result)
                rows = []
                for item_id in item_ids:
                    name = self.mod_change_name(item_id)
                    rows.append((name if name != item_id else "Unidentified Workshop item", item_id))
                dialog = UnavailableModsDialog(self, rows)
                self.wait_window(dialog)
                if dialog.result:
                    decision["accepted"] = self.change_mod_overrides(set(item_ids), "disabled", "Skip unavailable mods", allow_busy=True)
                else:
                    self.progress("Unavailable-mod review cancelled; saved mod choices were unchanged.")
            finally:
                done.set()
        self.after(0, ask)
        done.wait()
        return decision["accepted"]

    def download_with_unavailable_review(self, result: ScanResult, required_snapshot) -> ScanResult:
        self.after(0, self.show_activity)
        while True:
            try:
                run_steamcmd_downloads(result, self.progress, progress_count=self.update_busy_download_progress)
            except UnavailableWorkshopItems as exc:
                self.progress(f"Review needed: Steam cannot supply {len(exc.item_ids)} collection entry/entries.")
                if not self.review_unavailable_items(result, exc.item_ids):
                    raise SetupCancelled("Setup cancelled before changing the game configuration or launching.")
                result = self.scan_paths_with_required(required_snapshot, self.progress)
                remaining = download_target_ids(result)
                if any(item in remaining for item in exc.item_ids):
                    raise RuntimeError("Skipped items are still download targets. Scan again before continuing.")
                if not remaining: return result
            else:
                self.progress("Download complete. Rechecking local folders against the same pack snapshot...")
                return self.scan_paths_with_required(required_snapshot, self.progress)

    def ask_missing_mods_action(self, result: ScanResult, item_ids: list[str]) -> str | None:
        """From a worker: ask how to get missing mods. Returns subscribe, download, ignore, or None to cancel."""
        done = threading.Event()
        decision: dict[str, str | None] = {"action": None}

        def ask() -> None:
            try:
                self.current_result = result
                self.render_result(result)
                decision["action"] = self.prompt_missing_mods(item_ids)
            finally:
                done.set()

        self.after(0, ask)
        done.wait()
        return decision["action"]

    def prompt_missing_mods(self, item_ids: list[str]) -> str | None:
        dialog = MissingModsDialog(self, [self.mod_change_name(item_id) for item_id in item_ids])
        self.wait_window(dialog)
        if dialog.result and dialog.dont_ask.get():
            self.missing_mods_action.set(dialog.result)
            self.save_configured_paths()
            self.progress(f"Play Now won't ask about missing mods again. It will {MISSING_MOD_ACTIONS[dialog.result].lower()}. Change this in Settings.")
        return dialog.result

    def subscribe_missing_before_launch(self, result: ScanResult, required_snapshot, workshop: Path, game_root: Path) -> ScanResult:
        """Subscribe to the missing mods through Steam and wait for Steam to download them."""
        missing = set(result.missing_ids)
        broken = [item_id for item_id in download_target_ids(result)
                  if item_id in missing and item_id in result.broken_subscription_ids]
        targets = [item_id for item_id in download_target_ids(result)
                   if item_id in missing and item_id.isdigit() and not (workshop / item_id).is_dir() and item_id not in broken]
        fixed: list[str] = []
        if broken:
            # Steam has these but left their folders empty: re-subscribe so it downloads them again.
            fixed, failures, _account = resubscribe_steam_mods(game_root, broken, workshop, self.progress, self.mod_change_name)
            for item_id, reason in failures.items():
                self.progress(f"{self.mod_change_name(item_id)} ({item_id}): {reason}.")
        if targets or fixed:
            report = steam_ugc_request(game_root, "subscribe", targets) if targets else {}
            results = report.get("results", {})
            subscribed = [item_id for item_id in targets if results.get(item_id, {}).get("result") == STEAM_RESULT_OK]
            account = f" as {report['user']}" if report.get("user") else ""
            for item_id in subscribed:
                self.progress(f"Subscribed to {self.mod_change_name(item_id)} ({item_id}) on Steam{account}.")
            for item_id in set(targets) - set(subscribed):
                entry = results.get(item_id, {})
                self.progress(f"Steam could not subscribe to {self.mod_change_name(item_id)} ({item_id}): {entry.get('error') or 'Steam result ' + str(entry.get('result', 0))}.")
            subscribed += fixed
            deadline = time.monotonic() + STEAM_DOWNLOAD_WAIT_SECONDS
            while subscribed:
                arrived = sum((workshop / item_id / "About" / "About.xml").is_file() for item_id in subscribed)
                self.update_busy_download_progress(arrived, len(subscribed))
                if arrived == len(subscribed) or time.monotonic() > deadline:
                    break
                time.sleep(2)
            result = self.scan_paths_with_required(required_snapshot, self.progress)
        remaining = download_target_ids(result)
        if remaining:
            count = f"{len(remaining)} mod{'s' if len(remaining) != 1 else ''}"
            raise RuntimeError(
                f"{count} still aren't ready, so RimWorld wasn't started. Steam may still be downloading. "
                "Press PLAY NOW again in a minute, or use Download Local Copy in Missing Mods."
            )
        return result

    def play_now(self) -> None:
        auto_update = self.auto_update_on_launch.get()
        missing_action = self.missing_mods_action.get()
        workshop = Path(self.workshop_path.get())
        game_root = rimworld_game_root_from_mods_path(Path(self.local_mods_path.get()))

        def worker() -> None:
            old_env = os.environ.get("STEAMCMD")
            try:
                if rimworld_is_running():
                    self.after(0, lambda: messagebox.showinfo("Close RimWorld",
                               "Close RimWorld before restoring the live profile or starting another session."))
                    return
                self.auto_detect_invalid_paths()
                steamcmd = self.steamcmd_path.get().strip()
                if steamcmd:
                    os.environ["STEAMCMD"] = steamcmd

                self.progress("Play Now started.")
                required_snapshot = fetch_required_items(self.progress, refresh_titles=False)
                result = self.scan_paths_with_required(required_snapshot, self.progress)
                if auto_update:
                    result = self.apply_updates_before_launch(result, required_snapshot)

                pending_downloads = download_target_ids(result)
                launch_without = False
                if pending_downloads:
                    action = missing_action if missing_action in {"subscribe", "download", "ignore"} else None
                    if action is None:
                        self.progress(f"{len(pending_downloads)} Progression mods are missing. Asking what to do...")
                        action = self.ask_missing_mods_action(result, pending_downloads)
                    if action is None:
                        raise SetupCancelled("Play Now cancelled. Nothing was changed.")
                    if action == "subscribe":
                        self.progress(f"Subscribing to {len(pending_downloads)} missing mods on Steam before launch...")
                        result = self.subscribe_missing_before_launch(result, required_snapshot, workshop, game_root)
                    elif action == "download":
                        self.progress(f"{len(pending_downloads)} mods need SteamCMD local download. Downloading...")
                        result = self.download_with_unavailable_review(result, required_snapshot)
                    else:
                        launch_without = True
                        self.progress(f"Launching without {len(pending_downloads)} missing mods, as chosen.")

                if result.missing_ids and not launch_without:
                    self.current_result = result
                    self.after(0, lambda: self.render_result(result))
                    raise RuntimeError(f"Cannot launch yet: {len(result.missing_ids)} required mods are still missing.")

                if result.unregistered_ids and not launch_without:
                    self.current_result = result
                    self.after(0, lambda: self.render_result(result))
                    raise RuntimeError(
                        f"{len(result.unregistered_ids)} mods are still present only as non-loadable Workshop folders. "
                        "Run the SteamCMD download step again, or check that Local Mods points to RimWorld's Mods folder."
                    )
                sort_result = prepare_live_launch_config(result, self.progress, allow_missing=launch_without)
                self.current_result = result
                self.current_sort_result = sort_result
                self.after(0, lambda: self.render_result(result, sort_result))
                self.progress("Launching RimWorld through Steam...")
                webbrowser.open(STEAM_RUN_RIMWORLD)
            except SetupCancelled as exc:
                self.progress(str(exc))
            except (RuntimeError, OSError, urllib.error.URLError, subprocess.SubprocessError) as exc:
                self.progress(f"Play Now failed: {exc}")
                error = str(exc)
                self.after(0, lambda: messagebox.showerror("Play Now failed", error))
            finally:
                if old_env is None:
                    os.environ.pop("STEAMCMD", None)
                else:
                    os.environ["STEAMCMD"] = old_env

        self.run_busy_worker("Preparing live setup...", worker)

    def start_scan(self) -> None:
        self.progress("Starting scan...")
        previous = load_collection_cache()

        def worker() -> None:
            try:
                result = self.scan_paths(self.progress)
                sort_result = get_or_build_sort_result(result, self.progress)
                self.current_result = result
                self.after(0, lambda: self.render_result(result, sort_result))
                added, removed = pack_changes(previous, load_collection_cache())
                if added or removed:
                    self.after(0, lambda: self.show_pack_changes_dialog(added, removed, applied=True))
            except (RuntimeError, urllib.error.URLError, OSError) as exc:
                self.progress(f"Scan failed: {exc}")
                error = str(exc)
                self.after(0, lambda: messagebox.showerror("Scan failed", error))

        self.run_busy_worker("Scanning pack...", worker)

    def pack_update_tooltip(self) -> str:
        if self.pack_button_state == "checking":
            return "Checking Steam for changes to Progression and your homebrew packs…"
        if self.pack_button_state == "found":
            return "Changes are waiting on Steam. Click to review each added and removed mod, then apply the update when you're ready."
        return ("Check Steam for changes to Progression and your homebrew packs. "
                "Nothing in your mod lists changes until you apply an update.")

    def set_pack_button_state(self, state: str, *, homebrew_only: bool = False) -> None:
        self.pack_button_state = state
        button = self.pack_update_button
        if state == "checking":
            if not self.pack_spinner:
                try:
                    self.pack_spinner = spinner_frames(self)
                except tk.TclError:
                    self.pack_spinner = []
            width = button.winfo_reqwidth()
            if self.pack_spinner:
                side = max(7, (width - self.pack_spinner[0].width()) // 2 - 2)
                ttk.Style(self).configure("PackCheck.TButton", padding=(side, 6))
                button.configure(text="", image=self.pack_spinner[0], compound="image", style="PackCheck.TButton")
            else:
                button.configure(text="Checking…", style="Compact.TButton")
            self.pack_spinner_index = 0
            self.after(80, self.animate_pack_spinner)
        elif state == "found":
            button.configure(text=HOMEBREW_BUTTON_FOUND_TEXT if homebrew_only else PACK_BUTTON_FOUND_TEXT,
                             image="", compound="none", style="PackFound.TButton")
        else:
            button.configure(text=PACK_BUTTON_IDLE_TEXT, image="", compound="none", style="Compact.TButton")

    def animate_pack_spinner(self) -> None:
        if self.pack_button_state != "checking" or not self.pack_spinner:
            return
        self.pack_spinner_index = (self.pack_spinner_index + 1) % len(self.pack_spinner)
        self.pack_update_button.configure(image=self.pack_spinner[self.pack_spinner_index])
        self.after(80, self.animate_pack_spinner)

    def start_pack_update_check(self, interactive: bool = False) -> None:
        """Ask Steam for the current Progression collections and your homebrew collections. Started from the
        button (interactive), the review opens straight away when something changed."""
        if self.pack_check_running:
            return
        self.pack_check_running = True
        self.set_pack_button_state("checking")

        def worker() -> None:
            try:
                fresh = fetch_required_items(lambda _message: None, save_cache=False, fallback_to_cache=False)
            except Exception as exc:  # Offline or Steam unavailable: keep the saved list.
                error = str(exc)
                self.after(0, lambda: self.finish_pack_update_check(None, error, interactive))
                return
            homebrew: dict[str, tuple[str, dict[str, WorkshopItem]]] = {}
            for pack in load_homebrew_packs():
                try:
                    homebrew[pack.collection_id] = fetch_homebrew_collection(pack.collection_id, pack.items)
                except Exception as exc:  # One unreachable collection doesn't hide the others.
                    self.progress(f"Couldn't check homebrew pack {pack.title} for updates: {exc}")
            self.after(0, lambda: self.finish_pack_update_check(fresh, None, interactive, homebrew=homebrew))

        self.run_worker(worker)

    def pending_changes(self) -> tuple[list[WorkshopItem], list[WorkshopItem], dict[str, str]]:
        """What applying the pending update would change: (added, removed, source per mod)."""
        cached = load_collection_cache()
        packs = load_homebrew_packs()
        fresh = self.pending_pack_items if self.pending_pack_items is not None else cached
        return effective_pack_changes(cached, fresh, packs, updated_homebrew_packs(packs, self.pending_homebrew))

    def finish_pack_update_check(self, fresh: dict[str, WorkshopItem] | None, error: str | None,
                                 interactive: bool = False, *, homebrew=None) -> None:
        self.pack_check_running = False
        if fresh is None:
            self.progress(f"Could not check Progression for updates: {error}")
            self.set_pack_button_state("idle")
            if interactive:
                messagebox.showwarning("Progression update", f"Couldn't reach Steam to check for updates.\n\n{error}", parent=self)
            return
        cached = load_collection_cache()
        packs = load_homebrew_packs()
        fresh_packs = updated_homebrew_packs(packs, homebrew or {})
        added, removed, sources = effective_pack_changes(cached, fresh, packs, fresh_packs)
        if added or removed:
            self.pending_pack_items = fresh
            self.pending_homebrew = dict(homebrew or {})
            homebrew_only = all(source != "progression" for source in sources.values())
            self.set_pack_button_state("found", homebrew_only=homebrew_only)
            what = "Homebrew pack" if homebrew_only else "Progression"
            self.progress(f"{what} updates found: {len(added)} added, {len(removed)} removed. Click the gold button to review them.")
            if interactive:
                self.show_pack_changes_dialog(added, removed, applied=False, sources=sources)
            return
        self.pending_pack_items = None
        self.pending_homebrew = {}
        if not self._busy:
            # Nothing in your list changes (titles, or changes your homebrew packs already cover): keep them.
            try:
                if list(fresh.values()) != list(cached.values()):
                    save_collection_cache(fresh)
                if homebrew:
                    save_homebrew_packs(fresh_packs)
            except OSError:
                pass
        self.set_pack_button_state("idle")
        self.progress("Progression is up to date." if not packs else "Progression and your homebrew packs are up to date.")
        if interactive:
            self.pack_update_button.configure(text="Progression is up to date ✓")
            self.after(3000, lambda: self.pack_button_state == "idle" and self.set_pack_button_state("idle"))

    def pack_update_button_clicked(self) -> None:
        if self.pack_check_running:
            return
        if self.pending_pack_items is not None:
            added, removed, sources = self.pending_changes()
            if added or removed:
                self.show_pack_changes_dialog(added, removed, applied=False, sources=sources)
                return
            self.pending_pack_items = None
            self.pending_homebrew = {}
            self.set_pack_button_state("idle")
        # Checking never changes your lists; the review lets you choose what to do with each change.
        self.start_pack_update_check(interactive=True)

    def refresh_pack_update_state(self) -> None:
        """Clear the found state once another scan already saved the new pack list."""
        if self.pending_pack_items is None or self.pack_button_state != "found":
            return
        added, removed, _sources = self.pending_changes()
        if not added and not removed:
            self.pending_pack_items = None
            self.pending_homebrew = {}
            self.set_pack_button_state("idle")

    def apply_pack_updates(self) -> None:
        fresh = self.pending_pack_items
        if fresh is None:
            return
        if self._busy:
            messagebox.showinfo("Launcher busy", "Wait for the current launcher operation to finish, then apply the Progression update.")
            return
        homebrew = self.pending_homebrew

        def worker() -> None:
            try:
                save_collection_cache(fresh)
                if homebrew:
                    save_homebrew_packs(updated_homebrew_packs(load_homebrew_packs(), homebrew))
                result = self.scan_paths_with_required(dict(fresh), self.progress)
                sort_result = get_or_build_sort_result(result, self.progress)
                self.current_result = result
                self.after(0, lambda: self.render_result(result, sort_result))
                self.after(0, self.refresh_homebrew_tab)
                self.progress("Applied the update. New mods are listed under Missing Mods.")
            except (RuntimeError, OSError) as exc:
                error = str(exc)
                self.progress(f"Could not apply the Progression update: {error}")
                self.after(0, lambda: messagebox.showerror("Update failed", error))

        self.pending_pack_items = None
        self.pending_homebrew = {}
        self.set_pack_button_state("idle")
        self.run_busy_worker("Applying Progression update...", worker)

    def show_pack_changes_dialog(self, added: list[WorkshopItem], removed: list[WorkshopItem], *, applied: bool,
                                 sources: dict[str, str] | None = None, groups: dict[str, str] | None = None,
                                 heading: str | None = None) -> tk.Toplevel:
        """Review changes one mod at a time (see PackUpdateDialog), grouped by Progression and each homebrew pack."""
        existing = getattr(self, "pack_changes_dialog", None)
        try:
            if existing is not None and existing.winfo_exists():
                if existing.working():
                    existing.deiconify()
                    existing.lift()
                    existing.focus_set()
                    return existing
                existing.destroy()
        except tk.TclError:
            pass
        titles = homebrew_group_titles(load_homebrew_packs())
        titles.update(groups or {})
        dialog = PackUpdateDialog(self, added, removed, applied=applied, sources=sources, groups=titles, heading=heading)
        self.pack_changes_dialog = dialog
        return dialog

    def refresh_mod_lists(self) -> None:
        """Rescan the mod folders, for mods downloaded outside the launcher or a Steam download that just finished."""
        if self._busy:
            return
        self.progress("Refreshing the mod lists from your mod folders.")
        self.load_installed_on_startup()

    def watched_mod_folders(self) -> list[str]:
        return [path for path in (self.workshop_path.get().strip(), self.local_mods_path.get().strip()) if path]

    def watch_mod_folders(self) -> None:
        """Poll in the background. Confirm a change twice before refreshing the lists."""
        if self.folder_read is None and not self._busy and self.watched_result is not None:
            paths = self.watched_mod_folders()
            self.folder_read = (paths, self.watched_result, background_read(mod_folder_snapshot, paths))
        if self.folder_read is not None:
            paths, result, future = self.folder_read
            if not future.done():
                self.after(50, self.watch_mod_folders)
                return
            self.folder_read = None
            if not self._busy and result is self.watched_result and paths == self.watched_mod_folders():
                current = future.result()
                if self.folder_snapshot is None:
                    self.folder_snapshot = current
                elif current == self.folder_snapshot:
                    self.folder_change_seen = None
                elif current != self.folder_change_seen:
                    self.folder_change_seen = current
                else:
                    added = len(current - self.folder_snapshot)
                    removed = len(self.folder_snapshot - current)
                    changes = [f"{count} {word}" for count, word in ((added, "added"), (removed, "removed")) if count]
                    self.progress(f"Mod folders changed ({', '.join(changes)}). Refreshing the lists.")
                    self.folder_snapshot = current
                    self.folder_change_seen = None
                    self.load_installed_on_startup()
        if AUTO_FOLDER_WATCH:
            self.after(FOLDER_WATCH_INTERVAL_MS, self.watch_mod_folders)

    def load_installed_on_startup(self) -> None:
        workshop = Path(self.workshop_path.get())
        local_mods = Path(self.local_mods_path.get())
        config = Path(self.mods_config_path.get())
        exclude_cosmetics = self.exclude_cosmetics.get()
        excluded_dlcs = self.selected_excluded_dlcs()

        def worker() -> None:
            try:
                packs = load_homebrew_packs()
                required, removed = compose_pack(load_collection_cache(), packs)
                if not required:
                    self.after(0, self.library_summary.set, "Look for Progression updates to load your mods")
                    self.after(0, self.apply_mod_filters)
                    return
                result = scan_with_required(required, workshop, local_mods, config, self.progress, exclude_cosmetics=exclude_cosmetics, excluded_dlcs=excluded_dlcs)
                annotate_homebrew(result, removed, packs)
                sort_result = get_or_build_sort_result(result, self.progress)
                self.current_result = result
                self.after(0, lambda: self.render_result(result, sort_result))
                self.progress("Loaded installed mods from the saved pack list. Look for Progression updates checks the live collections.")
            except (RuntimeError, OSError) as exc:
                self.progress(f"Could not load installed mods: {exc}")
                self.after(0, self.library_summary.set, "Library unavailable · Check Settings › File Locations")
                self.after(0, self.apply_mod_filters)

        self.run_busy_worker("Checking installed mods...", worker)

    def build_load_order_rows(
        self,
        result: ScanResult,
        sort_result: SortResult | None = None,
    ) -> list[ModRow]:
        sort_result = sort_result or get_or_build_sort_result(result, self.progress)
        active_item_ids = active_mod_item_ids(result)
        package_to_item: dict[str, str] = {}
        for item_id in active_item_ids:
            package_id = result.installed_package_ids.get(item_id, "").lower()
            if package_id and package_id not in package_to_item:
                package_to_item[package_id] = item_id

        ludeon_titles = {
            "ludeon.rimworld": "RimWorld",
            "ludeon.rimworld.royalty": "Royalty",
            "ludeon.rimworld.ideology": "Ideology",
            "ludeon.rimworld.biotech": "Biotech",
            "ludeon.rimworld.anomaly": "Anomaly",
            "ludeon.rimworld.odyssey": "Odyssey",
        }
        rows: list[ModRow] = []
        for position, package_id in enumerate(sort_result.package_ids, start=1):
            package_id = package_id.lower()
            item_id = package_to_item.get(package_id)
            if item_id:
                item = result.required.get(item_id)
                if item and item.title:
                    title = item.title
                else:
                    metadata = result.metadata_for_display(item_id)
                    title = metadata.name if metadata else package_id
                if item_id in result.local_steamcmd_ids or not item_id.isdigit():
                    source = "Local"
                elif item:
                    source = item.collection
                else:
                    source = "Workshop"
                label = f"{item_id}  {title}  [{package_id}]"
            else:
                source = "Game"
                title = ludeon_titles.get(package_id, package_id)
                label = f"{title}  [{package_id}]"
            rows.append((str(position), source, label, item_id))

        self.progress(
            f"Load-order preview: {len(rows)} active entries, "
            f"{sort_result.dependency_edges} dependency and "
            f"{sort_result.load_rule_edges} load-order rules."
        )
        return rows

    def render_result(
        self,
        result: ScanResult,
        sort_result: SortResult | None = None,
    ) -> None:
        result.always_enabled_ids.difference_update(result.dlc_exclusions)
        result.disabled_ids.update(result.dlc_exclusions)
        # Reflect explicit pin/disable changes immediately, including missing rows.
        enabled = set(result.required_order) - (result.disabled_ids - result.always_enabled_ids)
        result.missing_ids = [item for item in result.required_order if item in enabled and item not in result.installed_ids]
        ready = set(result.ready_ids)
        result.unregistered_ids = [item for item in result.required_order if item in enabled and item in result.installed_ids and item not in ready]
        sort_result = sort_result or get_or_build_sort_result(result, self.progress)
        self.current_sort_result = sort_result
        if self.watched_result is not result:
            self.watched_result = result
            self.folder_snapshot = result.folder_snapshot
            self.folder_change_seen = None
        pinned_installed = result.always_enabled_ids & result.installed_ids
        disabled_installed_ids = result.disabled_ids & result.installed_ids
        disabled_extra_ids = [item_id for item_id in result.extra_ids if item_id not in result.always_enabled_ids]
        self.progress(
            f"Ready: {len(result.ready_ids)} loadable, {len(result.missing_ids)} missing, "
            f"{len(result.unregistered_ids)} need SteamCMD local download, "
            f"{len(disabled_installed_ids | set(disabled_extra_ids))} disabled, "
            f"{len(pinned_installed)} always enabled, {len(result.dlc_exclusions)} DLC excluded."
        )
        ready_package_ids = {
            result.installed_package_ids[item_id]
            for item_id in result.ready_ids
            if item_id in result.installed_package_ids
            and (item_id not in result.disabled_ids or item_id in result.always_enabled_ids)
        }
        self.progress(f"ModsConfig writer can activate {len(ready_package_ids)} unique Progression package IDs.")
        rows: list[ModRow] = []
        for item_id, dlcs in sorted(result.dlc_exclusions.items(), key=lambda item: mod_item_sort_key(item[0])):
            item = result.dlc_excluded_items.get(item_id)
            label = f"{item_id}  {item.title}" if item and item.title else extra_mod_label(result, item_id)
            reason = ", ".join(DLC_PACKAGES[dlc] for dlc in dlcs)
            source = item.collection if item else "Local" if not item_id.isdigit() else "Workshop"
            rows.append(("DLC excluded", source, f"{label} — requires {reason} (directly or through a dependency)", item_id))
        # Retired uploads that a current edition (or ReGrowth 2) supplies are not listed:
        # the lists show only what is in the pack now, and the edition itself is listed.
        for item_id in result.required_order:
            if item_id in result.disabled_ids and item_id not in result.installed_ids and item_id not in result.always_enabled_ids:
                item = result.required[item_id]
                state = "Moved Inactive" if item_id in result.moved_inactive_ids else "Always Disabled"
                rows.append((state, item.collection, f"{item_id}  {item.title or 'Unavailable Workshop item'}", item_id))
        for item_id in result.missing_ids:
            item = result.required[item_id]
            rows.append(("Missing", item.collection, f"{item_id}  {item.title}", item_id))
        for item_id in result.unregistered_ids:
            item = result.required[item_id]
            rows.append(("Needs SteamCMD", item.collection, f"{item_id}  {item.title}", item_id))
        for item_id in result.extra_ids:
            if item_id in result.dlc_exclusions or item_id in result.replaced_items:
                continue
            if item_id in result.moved_active_ids:
                state = "Moved Active"
            elif item_id in result.always_enabled_ids:
                state = "Always Enabled"
            elif item_id in result.disabled_ids:
                state = "Always Disabled"
            else:
                state = "Disabled"
            source = "Local" if item_id in result.local_steamcmd_ids or not item_id.isdigit() else "Workshop"
            label = extra_mod_label(result, item_id)
            rows.append((state, source, label, item_id))
        # Subscribed mods outside the pack that Steam left empty: listed so you can re-subscribe.
        for item_id in sorted(result.broken_subscription_ids - set(result.required) - set(result.dlc_excluded_items)
                              - set(result.replaced_items) - result.installed_ids, key=mod_item_sort_key):
            title = result.broken_titles.get(item_id) or "Workshop mod"
            rows.append(("Needs re-subscribe", "Workshop", f"{item_id}  {title}", item_id))
        for item_id in result.ready_ids:
            item = result.required[item_id]
            source = "Local" if item_id in result.local_steamcmd_ids or not item_id.isdigit() else item.collection
            if item_id in result.always_enabled_ids:
                state = "Always Enabled"
            elif item_id in result.moved_inactive_ids and item_id in result.disabled_ids:
                state = "Moved Inactive"
            elif item_id in result.disabled_ids:
                state = "Always Disabled"
            else:
                state = "Enabled"
            rows.append((state, source, f"{item_id}  {item.title}", item_id))
        self.load_order_rows = self.build_load_order_rows(result, sort_result)
        self.set_mod_rows(rows)
        self.update_reset_pack_button()
        self.update_pending_badge()
        self.refresh_pack_update_state()
        self.update_play_status()

    def always_enable_selected(self, selected: set[str] | None = None, action: str = "Enable / pin") -> None:
        selected = set(selected) if selected is not None else self.selected_item_ids()
        if not selected:
            messagebox.showinfo("Select mods", "Select one or more mods in the table first.")
            return
        if self.current_result:
            blocked = selected & set(self.current_result.dlc_exclusions)
            selected.difference_update(blocked)
            if blocked:
                self.progress("DLC-excluded mods stay skipped. Uncheck their Skip DLC option before enabling them.")
            if not selected:
                messagebox.showinfo("DLC excluded", "Uncheck the corresponding Skip DLC option before enabling this mod. Saved pins are remembered.")
                return
        if self.exclude_cosmetics.get():
            cosmetic_selected = selected & cached_cosmetic_ids()
            selected.difference_update(cosmetic_selected)
            if cosmetic_selected:
                self.progress(
                    f"Skipped {len(cosmetic_selected)} cosmetic mod(s) because Cosmetics exclusion is enabled."
                )
            if not selected:
                messagebox.showinfo(
                    "Cosmetics excluded",
                    "Turn off Exclude Cosmetics pack before marking cosmetic mods as Always Enabled.",
                )
                return
        self.change_mod_overrides(selected, "pinned", action)

    def selected_choice_ids(self, *, pack: bool) -> set[str]:
        """Selected mods (editions for retired uploads), only the pack ones or only the extras."""
        result = self.current_result
        if not result:
            return set()
        ids = {result.replaced_items.get(item_id, item_id) for item_id in self.selected_item_ids()}
        in_pack = ids & set(result.required)
        return in_pack if pack else ids - in_pack - set(result.dlc_exclusions) - set(result.replaced_items)

    def disable_selected(self) -> None:
        """Right-click > Disable: the pack mod stays in Progression but does not load, even after a reset."""
        selected = self.selected_choice_ids(pack=True) or self.selected_item_ids()
        if not selected:
            messagebox.showinfo("Select mods", "Select one or more mods in the table first.")
            return
        self.change_mod_overrides(selected, "disabled", "Disable")

    def enable_selected(self) -> None:
        selected = self.selected_choice_ids(pack=True) & load_disabled_ids()
        if selected:
            self.change_mod_overrides(selected, "default", "Enable")

    def pin_selected(self) -> None:
        """Right-click > Pin to always include: an extra mod that keeps loading after Reset to Progression."""
        selected = self.selected_choice_ids(pack=False)
        if selected:
            self.always_enable_selected(selected, action="Pin to always include")

    def unpin_selected(self) -> None:
        selected = self.selected_choice_ids(pack=False) & load_always_enabled_ids()
        if selected:
            self.change_mod_overrides(selected, "default", "Unpin")

    def moved_mod_count(self) -> int:
        result = self.current_result
        return len(result.moved_active_ids | result.moved_inactive_ids) if result else 0

    def reset_pack_tooltip(self) -> str:
        moved = self.moved_mod_count()
        if not moved:
            return ("Active Mods match Progression.\nMods you move between Active and Inactive can be put back here. "
                    "Pins and Right-click > Disable are kept.")
        return (f"Put {moved:,} moved mod{'s' if moved != 1 else ''} back where Progression has them.\n"
                "Mods you pinned to always include, and mods you disabled, stay as they are. Ctrl+Z undoes it.")

    def update_reset_pack_button(self) -> None:
        """Reset to Progression shows only while some mods are moved, so it never sits there doing nothing."""
        if not hasattr(self, "reset_pack_button"):
            return
        moved = bool(self.moved_mod_count())
        self.reset_pack_button.configure(state="normal" if moved and not self._busy else "disabled")
        shown = bool(self.reset_pack_button.winfo_manager())
        if moved != shown:
            if moved:
                self.reset_pack_button.pack(side="left", padx=(10, 0), after=self.reset_pack_anchor)
            else:
                self.reset_pack_button.pack_forget()
            self.list_chip_layout.pop("active", None)
            self.layout_list_chips("active")

    def reset_to_progression(self) -> None:
        """Put moved mods back where Progression has them. Pins and disables stay."""
        try:
            choices = load_mod_choices()
        except OSError as exc:
            self.progress(f"Could not read saved mod choices: {exc}")
            return
        moved = choices["active"] | choices["inactive"]
        if not moved:
            self.progress("Active Mods already match Progression and your pins and disables.")
            return
        if self.change_mod_overrides(moved, "default", "Reset to Progression"):
            self.progress(f"Reset to Progression: moved {len(moved)} mod(s) back. Pins and disables were kept. Ctrl+Z undoes this.")

    def load_list_from_save(self) -> None:
        """Bottom bar > Load list from save: pick a .rws save, then Active Mods hold exactly the mods
        that save was played with. Pack mods it didn't use move to Inactive, extras it used move to
        Active, and mods it used that you don't have can be subscribed. One Ctrl+Z undoes it."""
        if self._busy:
            self.progress("Wait for the current operation before loading a list from a save.")
            return
        result = self.current_result
        if not result:
            messagebox.showinfo("Scan first", "Wait for the mod lists to load, then try again.", parent=self)
            return
        saves = rimworld_saves_folder(Path(self.mods_config_path.get().strip() or result.mods_config_path))
        chosen = filedialog.askopenfilename(
            parent=self, title="Load list from save",
            initialdir=str(saves if saves.is_dir() else Path.home()),
            filetypes=[("RimWorld saves", "*.rws"), ("All files", "*.*")],
        )
        if not chosen:
            return
        path = Path(chosen)
        try:
            save = read_save_mod_list(path)
            choices = load_mod_choices()
        except (OSError, ValueError) as exc:
            self.progress(f"Load list from save: {exc}")
            messagebox.showerror("Load list from save", str(exc), parent=self)
            return
        plan = plan_save_mod_list(result, save, choices)
        self.save_mod_titles.update(plan.to_subscribe)
        name = path.stem

        def names(item_ids, limit=6) -> str:
            shown = [self.mod_change_name(item_id) for item_id in list(item_ids)[:limit]]
            more = len(item_ids) - len(shown)
            return ", ".join(shown) + (f" and {more} more" if more > 0 else "")

        def plural(count: int, word: str = "mod") -> str:
            return f"{count:,} {word}{'s' if count != 1 else ''}"

        notes: list[str] = []
        if plan.dlc_skipped:
            notes.append(f"Skipped by your Skip DLC settings: {names(plan.dlc_skipped)}.")
        if plan.dlc_added:
            notes.append(f"The save used {', '.join(plan.dlc_added)}, which you skip. Turn it back on in Settings if you need it.")
        if plan.dlc_unused:
            notes.append(f"The save didn't use {', '.join(plan.dlc_unused)}. The launcher still loads it unless you skip it in Settings.")
        if plan.not_found:
            notes.append(f"Not installed and not from the Workshop: {', '.join(plan.not_found[:6])}"
                         + (f" and {len(plan.not_found) - 6} more" if len(plan.not_found) > 6 else "") + ".")
        if not plan.targets and not plan.to_subscribe:
            message = f"Active Mods already match {name}."
            self.progress(f"Load list from save: {message}")
            messagebox.showinfo("Load list from save", "\n\n".join([message, *notes]), parent=self)
            return

        lines = [f"Make Active Mods match the {plural(plan.active_count + len(plan.to_subscribe))} {name} was saved with?"]
        if plan.turn_on:
            lines.append(f"Move to Active: {plural(len(plan.turn_on))} ({names(plan.turn_on)})")
        if plan.turn_off:
            lines.append(f"Move to Inactive: {plural(len(plan.turn_off))} ({names(plan.turn_off)})")
        if plan.overridden:
            lines.append(f"This changes {plural(len(plan.overridden))} you pinned or disabled: {names(plan.overridden)}.")
        if plan.to_subscribe:
            lines.append(f"Not installed: {plural(len(plan.to_subscribe))}. You can choose to subscribe on Steam next.")
        lines += notes
        lines.append("The launcher sorts the load order as usual. Ctrl+Z or Reset to Progression puts your list back.")
        if not messagebox.askyesno("Load list from save", "\n\n".join(lines), parent=self):
            return

        subscribe: list[str] = []
        if plan.to_subscribe:
            ids = list(plan.to_subscribe)
            if messagebox.askyesno(
                "Subscribe on Steam",
                f"{name} also used {plural(len(ids))} you don't have: {names(ids, 8)}.\n\n"
                "Subscribe to them on Steam? They join Active Mods once Steam has downloaded them.",
                parent=self,
            ):
                subscribe = ids
        targets = dict(plan.targets)
        targets.update(dict.fromkeys(subscribe, "active"))
        if targets and not self.change_mod_overrides(targets, None, f"Load list from {name}"):
            return
        summary = (f"Loaded the mod list from {name}: {plural(len(plan.turn_on))} moved to Active, "
                   f"{plural(len(plan.turn_off))} moved to Inactive")
        if plan.overridden:
            summary += f", {len(plan.overridden)} pin(s) or disable(s) replaced"
        self.progress(summary + ". Ctrl+Z undoes this.")
        for note in notes:
            self.progress(f"Load list from save: {note}")
        if subscribe:
            self.run_steam_subscription("subscribe", subscribe)

    def reset_selected(self) -> None:
        selected = self.selected_item_ids()
        if not selected:
            messagebox.showinfo("Select mods", "Select one or more mods in the table first.")
            return
        self.change_mod_overrides(selected, "default", "Use pack default")

    def mod_change_name(self, item_id: str) -> str:
        if self.current_result:
            item = self.current_result.required.get(item_id) or self.current_result.dlc_excluded_items.get(item_id)
            if item and item.title: return item.title
            metadata = self.current_result.metadata_for_display(item_id)
            if metadata and metadata.name: return metadata.name
        return getattr(self, "save_mod_titles", {}).get(item_id) or item_id

    def refresh_mod_overrides(self) -> None:
        if self.current_result:
            choices = load_mod_choices()
            result = self.current_result
            result.always_enabled_ids, result.disabled_ids = effective_mod_choices(choices)
            result.moved_active_ids, result.moved_inactive_ids = choices["active"], choices["inactive"]
            self.render_result(result)

    def change_mod_overrides(self, selected: set[str] | dict[str, str], mode: str | None, action: str, *, allow_busy=False) -> bool:
        """Save one choice for each selected mod: a single mode for a set, or item ID -> mode for a dict.

        All of it is one history entry, so one Ctrl+Z undoes it."""
        if self._busy and not allow_busy:
            self.progress("Wait for the current operation before changing mods.")
            return False
        labels = MOD_CHOICE_LABELS
        targets = dict(selected) if isinstance(selected, dict) else dict.fromkeys(selected, mode)
        try:
            choices = load_mod_choices()
            changes = []
            for item_id in sorted(targets, key=mod_item_sort_key):
                after = targets[item_id]
                before = mod_override(item_id, choices)
                name = self.mod_change_name(item_id)
                if before == after:
                    self.progress(f"Manual: {name} ({item_id}) — already {labels[after]} [{action}].")
                    continue
                changes.append({"item_id": item_id, "name": name, "before": before, "after": after})
                set_mod_choice(choices, item_id, after)
            if not changes: return True
            event = {"id": str(time.time_ns()), "time": _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                     "kind": "mods", "action": action, "mods": changes}
            commit_mod_choices(choices, event)
            for change in changes:
                self.progress(f"Manual: {change['name']} ({change['item_id']}) — {labels[change['before']]} → {labels[change['after']]} [{action}].")
            self.refresh_mod_overrides()
            return True
        except (OSError, ValueError) as exc:
            self.progress(f"Could not save manual mod change: {exc}")
            messagebox.showerror("Mod change was not saved", str(exc))
            return False

    def undo_shortcut(self, _event=None):
        if isinstance(self.focus_get(), (ttk.Entry, tk.Entry, tk.Text)):
            return None
        self.undo_last_mod_change()
        return "break"

    def undo_last_mod_change(self) -> None:
        if self._busy: return
        labels = MOD_CHOICE_LABELS
        try:
            event = latest_undoable_change()
            if not event: return
            choices = load_mod_choices()
            if any(mod_override(change["item_id"], choices) != change["after"] for change in event["mods"]):
                self.progress("Undo skipped: saved choices changed since that action; nothing was overwritten.")
                return
            for change in event["mods"]:
                set_mod_choice(choices, change["item_id"], change["before"])
            undo = {"id": str(time.time_ns()), "time": _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                    "kind": "undo", "target": event["id"], "action": "Undo " + event["action"], "mods": event["mods"]}
            commit_mod_choices(choices, undo)
            for change in event["mods"]:
                self.progress(f"Undo: {change['name']} ({change['item_id']}) — {labels[change['after']]} → {labels[change['before']] }.")
            self.refresh_mod_overrides()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.progress(f"Undo failed: {exc}")
            messagebox.showerror("Could not undo mod change", str(exc))

    def download_missing(self) -> None:
        result = self.current_result
        if not result:
            messagebox.showinfo("Scan first", "Run a scan before downloading missing mods.")
            return
        targets = download_target_ids(result)
        if not targets:
            messagebox.showinfo("Nothing to download", "All required mods are already loadable.")
            return
        if not messagebox.askyesno(
            "Download missing mods",
            f"Ask SteamCMD to download or validate {len(targets)} item(s) into RimWorld's local Mods folder? "
            "Progression Launcher will link SteamCMD's RimWorld content folder to the Local Mods path first.",
        ):
            return

        def worker() -> None:
            try:
                steamcmd = self.steamcmd_path.get().strip()
                old_env = os.environ.get("STEAMCMD")
                if steamcmd:
                    os.environ["STEAMCMD"] = steamcmd
                snapshot = dict(load_collection_cache())
                snapshot.update(result.required)
                fresh_result = self.download_with_unavailable_review(result, snapshot)
                sort_result = get_or_build_sort_result(fresh_result, self.progress)
                if self.auto_activate_after_download.get():
                    if fresh_result.missing_ids:
                        self.progress(f"Auto-activate skipped: {len(fresh_result.missing_ids)} mods are still missing.")
                    else:
                        if fresh_result.unregistered_ids:
                            self.progress(
                                f"Auto-activate skipped: {len(fresh_result.unregistered_ids)} mods still need SteamCMD local download."
                            )
                        else:
                            write_mods_config(fresh_result, self.progress, sort_result)
                self.current_result = fresh_result
                self.current_sort_result = sort_result
                self.after(0, lambda: self.render_result(fresh_result, sort_result))
            except SetupCancelled as exc:
                self.progress(str(exc))
            except (RuntimeError, OSError) as exc:
                self.progress(f"Download failed: {exc}")
                error = str(exc)
                self.after(0, lambda: messagebox.showerror("Download failed", error))
            finally:
                if old_env is None:
                    os.environ.pop("STEAMCMD", None)
                else:
                    os.environ["STEAMCMD"] = old_env

        self.run_busy_worker("Downloading missing mods...", worker)

    def sort_mod_list(self) -> None:
        """Sort the Active list again from scratch. It does not write ModsConfig.xml; Save does."""
        result = self.current_result
        if not result or self._busy:
            return

        def worker() -> None:
            try:
                before = self.current_sort_result.package_ids if self.current_sort_result else None
                sort_result = build_vanilla_sorted_active_list(result)
                save_cached_sort_result(result, sort_result)
                moved = "the order did not change" if before == sort_result.package_ids else "the order changed"
                self.progress(f"Sorted {len(sort_result.package_ids)} active mods by dependencies and load rules; {moved}. Save writes it to ModsConfig.xml.")
                if result is self.current_result:
                    self.current_sort_result = sort_result
                    self.after(0, lambda: self.render_result(result, sort_result))
            except (RuntimeError, OSError, ValueError) as exc:
                self.progress(f"Sort failed: {exc}")
                error = str(exc)
                self.after(0, lambda: messagebox.showerror("Sort failed", error))

        self.run_busy_worker("Sorting load order...", worker)

    def save_mod_list(self) -> None:
        self.write_config()

    def write_config(self) -> None:
        result = self.current_result
        if not result:
            messagebox.showinfo("Scan first", "Run a scan before writing ModsConfig.xml.")
            return
        if result.missing_ids:
            proceed = messagebox.askyesno(
                "Missing mods",
                f"{len(result.missing_ids)} required mods are missing. Write a config using only installed required mods?",
            )
            if not proceed:
                return

        def worker() -> None:
            try:
                if result.unregistered_ids:
                    raise RuntimeError(
                        f"{len(result.unregistered_ids)} mods are present only as non-loadable Workshop folders. "
                        "Click Download Local Copy by Missing Mods so SteamCMD installs them into the Local Mods folder, then activate again."
                    )
                sort_result = (
                    self.current_sort_result
                    if result is self.current_result and self.current_sort_result is not None
                    else get_or_build_sort_result(result, self.progress)
                )
                path = write_mods_config(result, self.progress, sort_result)
                self.after(0, lambda: self.render_result(result, sort_result))
                self.after(0, lambda: messagebox.showinfo("Mod list saved", f"Saved the Active list to {path}"))
            except (RuntimeError, OSError) as exc:
                self.progress(f"Write failed: {exc}")
                error = str(exc)
                self.after(0, lambda: messagebox.showerror("Write failed", error))

        self.run_busy_worker("Writing mod config...", worker)


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == STEAM_UGC_ARG:
        return run_steam_ugc_helper(sys.argv[2:])
    update_marker = os.environ.pop(UPDATE_READY_ENV, "")
    if sys.platform not in {"win32", "darwin", "linux"}:
        print("Progression Launcher supports Windows, macOS and Linux. Other OSes may need manual setup.")
    acquired, existing_processes = acquire_single_instance()
    if not acquired:
        show_single_instance_warning(existing_processes)
        return 1
    try:
        app = ProgressorApp()
        if update_marker:
            def confirm_window(event) -> None:
                if event.widget is app:
                    app.after_idle(confirm_launcher_startup, Path(update_marker))

            app.bind("<Map>", confirm_window, add="+")
        app.mainloop()
        return 0
    finally:
        release_single_instance()


if __name__ == "__main__":
    raise SystemExit(main())
