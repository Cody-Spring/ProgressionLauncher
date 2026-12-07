"""Workshop manifests (acf), broken subscriptions, re-subscribe, and Steam download tracking from logs."""
from __future__ import annotations

import math
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .config import APP_ID, PUBLISHED_FILE_DETAILS_URL
from .errors import steam_result_explanation
from .steam_paths import steam_root_candidates, steamcmd_workers_root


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
            failed[item_id] = "Steam couldn't unsubscribe: " + steam_result_explanation(entry)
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
            failed[item_id] = "Steam couldn't subscribe again: " + steam_result_explanation(entry)
    return done, failed, account


def steamcmd_worker_roots(local_mods_path: Path) -> list[Path]:
    """The launcher's extra SteamCMD installs (parallel downloads) that download into this Mods folder.
    A copy linked to another Mods folder holds records about other files, so it is left out."""
    try:
        roots = sorted(path for path in steamcmd_workers_root().glob("worker-*") if path.is_dir())
    except OSError:
        return []
    return [root for root in roots
            if _same_folder(root / "steamapps" / "workshop" / "content" / APP_ID, local_mods_path)]


def parse_steamcmd_update_times(steamcmd_root: Path | None, local_mods_path: Path | None = None) -> dict[str, int]:
    """Each SteamCMD-downloaded mod's Workshop update time when it was downloaded. With local_mods_path,
    the parallel-download copies' records count too. Several SteamCMD installs can hold a record for
    one mod; the newest describes the files on disk, since each download replaces them."""
    marker = steamcmd_root / '.progressor-staged' if steamcmd_root else None
    times = parse_workshop_update_times(steamcmd_acf_path(steamcmd_root)) if steamcmd_root and not (marker and marker.exists()) else {}
    for root in steamcmd_worker_roots(local_mods_path) if local_mods_path else []:
        for item_id, updated in parse_workshop_update_times(steamcmd_acf_path(root)).items():
            if updated > times.get(item_id, -1):
                times[item_id] = updated
    if local_mods_path:
        try:
            recorded = json.loads(installed_records_path(local_mods_path).read_text(encoding='utf-8'))
            for item_id, updated in recorded.items():
                if item_id.isdigit() and isinstance(updated, int):
                    times[item_id] = max(updated, times.get(item_id, -1))
        except (OSError, ValueError, AttributeError):
            pass
    return times


def installed_records_path(local_mods_path: Path) -> Path:
    return local_mods_path.parent / f'.{local_mods_path.name}.progressor-installed.json'


def steam_client_acf_path(workshop_path: Path) -> Path:
    return workshop_path.parents[1] / f"appworkshop_{APP_ID}.acf"


# --- Following Steam's Workshop downloads -----------------------------------------------------
# Steam writes what it is doing to <Steam>/logs/workshop_log.txt and content_log.txt, on Windows,
# macOS and Linux alike, and stages each mod in <library>/steamapps/workshop/downloads/294100/<id>
# before moving it into content/294100. Reading those files tells the launcher whether Steam is
# still working on a mod, without asking Steam (which would make Steam think RimWorld is running).

STEAM_DOWNLOAD_STALL_SECONDS = 180      # No sign of Steam working on the mods for this long: it's stuck.
STEAM_DOWNLOAD_BLIND_STALL_SECONDS = 300  # The same, when Steam's logs couldn't be found.
# Steam fetches its subscription list from its servers the moment a mod is subscribed. When that list
# hasn't caught up yet, Steam drops the mod again ("removing unsubscribed item") right after the
# subscribe. Subscribing again a few seconds later usually sticks; each further try waits longer.
STEAM_UNDONE_RETRY_SECONDS = (10, 30, 60)
STEAM_UNDONE_AGAIN_TEXT = ("Steam kept undoing the subscription because its servers hadn't caught up yet. "
                           "Wait a minute and subscribe again, or restart Steam")
_STEAM_LOG_TIME = re.compile(r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\]\s*(.*)$")
_STEAM_LOG_ITEM_PATH = re.compile(r"[\\/]" + APP_ID + r"[\\/](\d+)(?:[\\/]|\"|$)")


def _same_folder(first: Path, second: Path) -> bool:
    try:
        return os.path.normcase(os.path.realpath(first)) == os.path.normcase(os.path.realpath(second))
    except (OSError, ValueError):
        return False


def steam_root_libraries(steam_root: Path) -> list[Path]:
    """The Steam libraries one Steam install manages: itself, plus those in its libraryfolders.vdf."""
    libraries = [steam_root]
    for library_file in (steam_root / "steamapps" / "libraryfolders.vdf", steam_root / "config" / "libraryfolders.vdf"):
        try:
            text = library_file.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        libraries += [Path(raw.replace("\\\\", "\\")) for raw in re.findall(r'"path"\s*"([^"]+)"', text)]
        break
    return libraries


def steam_log_dirs(workshop_path: Path) -> list[Path]:
    """The logs folder of the Steam install that owns this Workshop folder's library. A library on a
    second drive has no logs of its own; the Steam install that lists it does."""
    try:
        library = workshop_path.parents[3]  # <library>/steamapps/workshop/content/294100
    except IndexError:
        return []
    roots = [library, *(root for root in steam_root_candidates()
                        if any(_same_folder(library, listed) for listed in steam_root_libraries(root)))]
    found: list[Path] = []
    for root in roots:
        logs = root / "logs"
        try:
            if (logs / "workshop_log.txt").is_file() and not any(_same_folder(logs, seen) for seen in found):
                found.append(logs)
        except OSError:
            continue
    return found


def folder_size(folder: Path) -> int:
    """Bytes in all files under the folder, 0 when it isn't there."""
    total = 0
    directories = [os.fspath(folder)]
    while directories:
        try:
            with os.scandir(directories.pop()) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir():
                            if not entry.is_symlink() and not (hasattr(entry, "is_junction") and entry.is_junction()):
                                directories.append(entry.path)
                        else:
                            total += entry.stat().st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


def steam_staging_root(workshop_path: Path) -> Path:
    return workshop_path.parents[1] / "downloads" / APP_ID


def steam_client_running() -> bool | None:
    """Whether the Steam app is running, or None when that can't be told."""
    try:
        if sys.platform == "win32":
            output = subprocess.run(
                ["tasklist", "/FI", "IMAGENAME eq steam.exe", "/NH"], capture_output=True, text=True, timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).stdout
            return "steam.exe" in output.lower()
        name = "steam_osx" if sys.platform == "darwin" else "steam"
        found = subprocess.run(["pgrep", "-x", name], capture_output=True, timeout=15)
        return True if found.returncode == 0 else False if found.returncode == 1 else None
    except (OSError, subprocess.SubprocessError):
        return None


def fetch_workshop_sizes(item_ids: list[str]) -> dict[str, int]:
    """Each mod's download size in bytes, from the Workshop. Display only, so failures are ignored."""
    sizes: dict[str, int] = {}
    numeric = [item_id for item_id in item_ids if item_id.isdigit()]
    for start in range(0, len(numeric), 100):
        batch = numeric[start:start + 100]
        params = {"itemcount": str(len(batch))}
        for index, item_id in enumerate(batch):
            params[f"publishedfileids[{index}]"] = item_id
        try:
            details = post_steam_api(PUBLISHED_FILE_DETAILS_URL, params).get("response", {}).get("publishedfiledetails", [])
        except (OSError, ValueError, urllib.error.URLError):
            continue
        for detail in details:
            try:
                if int(detail.get("result", 0)) == 1:
                    sizes[str(detail.get("publishedfileid", ""))] = int(detail.get("file_size", 0) or 0)
            except (TypeError, ValueError):
                continue
    return sizes


def steam_download_error_text(reason: str) -> str:
    """Steam's reason for stopping a Workshop download, in plain words."""
    path = (re.search(r'"([^"]+)"', reason) or [None, ""])[1]
    lowered = reason.lower()
    if len(path) >= 240 and re.match(r"^[A-Za-z]:[\\/]", path):  # A Windows path near its 260-character limit.
        return ("Steam couldn't install it because some of its file paths are longer than Windows allows (260 characters). "
                "Turning on Windows long paths, or moving the Steam library to a shorter folder, fixes it")
    if "missing update files" in lowered or "staging file is missing" in lowered:
        return "Steam couldn't finish installing it (missing update files). Restarting Steam and subscribing again usually fixes it"
    if "disk write failure" in lowered:
        return "Steam couldn't write its files (disk write failure). Check the drive has free space and isn't read-only"
    if "disk space" in lowered or "not enough space" in lowered:
        return "Steam ran out of disk space for it"
    if "access denied" in lowered:
        return "Steam won't download it: the mod is private, hidden or was removed from the Workshop"
    return f"Steam stopped downloading it ({reason.strip()})"


@dataclass
class SteamDownload:
    item_id: str
    state: str = "queued"  # queued, downloading, waiting, undone, done, failed, dropped
    manifest: str = ""
    staged: int = -1
    total: int = 0
    error: str = ""
    subscribed: bool = False  # Steam logged the subscribe, so dropping it now means Steam undid it.
    resubscribes: int = 0     # Times subscribed again after Steam undid it.
    retry_at: float = 0.0     # When to subscribe again, on the tracker's clock (state "undone").


class SteamDownloadTracker:
    """Follows Steam's download of freshly subscribed mods until each has arrived, Steam reports an
    error, or Steam stops working on them. Call poll() about once a second, off the UI thread."""

    def __init__(self, workshop_path: Path, *, log_dirs: list[Path] | None = None, clock=time.monotonic, wall=time.time,
                 steam_running=steam_client_running, stall_seconds: float | None = None):
        self.workshop = workshop_path
        self.staging = steam_staging_root(workshop_path)
        self.items: dict[str, SteamDownload] = {}
        self.manifests: dict[str, str] = {}
        self.tails = [SteamLogTail(folder / name) for folder in (steam_log_dirs(workshop_path) if log_dirs is None else log_dirs)
                      for name in ("workshop_log.txt", "content_log.txt")]
        self.clock, self.wall, self.steam_running = clock, wall, steam_running
        self.stall_seconds = stall_seconds if stall_seconds is not None else (
            STEAM_DOWNLOAD_STALL_SECONDS if self.tails else STEAM_DOWNLOAD_BLIND_STALL_SECONDS)
        self.last_activity = clock()
        self.retry_at: float | None = None  # Wall-clock time Steam said it would try again.
        self.last_error = ""
        self.newly_undone: list[str] = []
        self.lock = threading.Lock()

    @property
    def can_follow(self) -> bool:
        """True when this Steam can be watched at all: its logs were found or its staging folder exists."""
        try:
            return bool(self.tails) or self.staging.parent.is_dir()
        except OSError:
            return False

    def add(self, item_ids, sizes: dict[str, int] | None = None) -> None:
        with self.lock:
            for item_id in item_ids:
                download = self.items.get(item_id)
                if download is None or download.state in {"undone", "done", "failed", "dropped"}:
                    self.items[item_id] = SteamDownload(item_id, total=(sizes or {}).get(item_id, 0))
                elif sizes and sizes.get(item_id):
                    download.total = sizes[item_id]
            self.last_activity = self.clock()

    def set_sizes(self, sizes: dict[str, int]) -> None:
        with self.lock:
            for item_id, size in sizes.items():
                if item_id in self.items and size:
                    self.items[item_id].total = size

    def drop(self, item_ids) -> None:
        with self.lock:
            for item_id in item_ids:
                if item_id in self.items and self.items[item_id].state not in {"done", "failed"}:
                    self.items[item_id].state = "dropped"

    def waiting_ids(self) -> list[str]:
        """Mods still on their way, including those waiting to be subscribed again."""
        with self.lock:
            return [item_id for item_id, download in self.items.items()
                    if download.state in {"queued", "downloading", "waiting", "undone"}]

    @property
    def active(self) -> bool:
        return bool(self.waiting_ids())

    def take_undone(self) -> list[str]:
        """Mods Steam undid the subscription to since the last call."""
        with self.lock:
            undone, self.newly_undone = self.newly_undone, []
        return undone

    def due_resubscribes(self) -> list[str]:
        """Mods Steam undid whose wait is over. They count as queued again from here, so the caller
        must subscribe to them now (or fail() them)."""
        with self.lock:
            now = self.clock()
            due = [download for download in self.items.values() if download.state == "undone" and now >= download.retry_at]
            for download in due:
                download.state, download.staged = "queued", -1
                download.resubscribes += 1
            if due:
                self.last_activity = now
            return [download.item_id for download in due]

    def seconds_to_retry(self, item_id: str) -> int:
        """Whole seconds until a mod Steam undid is subscribed again (at least 1)."""
        download = self.items.get(item_id)
        return max(1, math.ceil(download.retry_at - self.clock())) if download is not None else 0

    def fail(self, item_ids, reason: str) -> None:
        with self.lock:
            for item_id in item_ids:
                download = self.items.get(item_id)
                if download is not None and download.state not in {"done", "failed", "dropped"}:
                    download.state, download.error = "failed", reason

    def results(self) -> tuple[list[str], dict[str, str]]:
        """(arrived IDs, failure text by ID)."""
        with self.lock:
            done = [item_id for item_id, download in self.items.items() if download.state == "done"]
            failed = {item_id: download.error for item_id, download in self.items.items() if download.state == "failed"}
        return done, failed

    # Reading Steam's logs -------------------------------------------------------------------
    def _log_time(self, stamp: str) -> float | None:
        try:
            return time.mktime(time.strptime(stamp, "%Y-%m-%d %H:%M:%S"))
        except (ValueError, OverflowError):
            return None

    def _fail(self, item_id: str, reason: str) -> None:
        download = self.items.get(item_id)
        if download is not None and download.state in {"queued", "downloading", "waiting"}:
            download.state = "failed"
            download.error = steam_download_error_text(reason)

    def _undone(self, download: SteamDownload) -> None:
        """Steam dropped a mod right after subscribing to it."""
        download.subscribed = False
        if download.resubscribes >= len(STEAM_UNDONE_RETRY_SECONDS):
            download.state, download.error = "failed", STEAM_UNDONE_AGAIN_TEXT
        else:
            download.state = "undone"
            download.retry_at = self.clock() + STEAM_UNDONE_RETRY_SECONDS[download.resubscribes]
        self.newly_undone.append(download.item_id)

    def _workshop_line(self, stamp: str, message: str) -> bool:
        """One workshop_log.txt line for RimWorld. Returns True when it shows Steam working on our mods."""
        found = re.search(r"(Subscribed to|Unsubscribed from|removing unsubscribed) item (\d+)", message)
        if found:
            download = self.items.get(found[2])
            if download is None:
                return False
            if found[1] == "Subscribed to":
                download.subscribed = True
            elif found[1] == "Unsubscribed from":
                download.subscribed = False  # The launcher's own unsubscribe (re-subscribing a broken mod), not Steam undoing.
            elif download.subscribed and download.state in {"queued", "downloading", "waiting", "done"}:
                self._undone(download)
            return True
        found = re.search(r"changed cached item (\d+), new manifest (\d+)", message)
        if found:
            if found[1] in self.items:
                self.items[found[1]].manifest = found[2]
                self.manifests[found[2]] = found[1]
                return True
            return False
        found = re.search(r"(?:Download item|added subscribed item|requested item) (\d+)", message)
        if found:
            return found[1] in self.items
        if message.startswith("Starting Workshop download job"):
            self.retry_at = None
            for download in self.items.values():
                if download.state == "waiting":
                    download.state = "queued"
            return True
        if message.startswith("Finished Workshop download job"):
            result = message.partition(":")[2].strip()
            if result and result.lower() != "no error":
                self.last_error = result
            return True
        if message.startswith("Update canceled:"):
            reason = message.partition(":")[2].strip()
            if "suspended" in reason.lower():
                for download in self.items.values():
                    if download.state in {"queued", "downloading"}:
                        download.state = "waiting"
                return True
            item = _STEAM_LOG_ITEM_PATH.search(reason)
            if item and item[1] in self.items:
                self._fail(item[1], reason)
            else:
                self.last_error = reason
            return True
        found = re.search(r"Delaying next workshop updated (\d+) minutes", message)
        if found:
            when = self._log_time(stamp)
            if when is not None:
                self.retry_at = when + int(found[1]) * 60
            for download in self.items.values():
                if download.state in {"queued", "downloading"}:
                    download.state = "waiting"
            return True
        found = re.search(r"(?:Get details for item|skipping item) (\d+)\D.*?(?:failed :|result =)\s*(.+)$", message)
        if found and found[1] in self.items:
            self._fail(found[1], found[2])
            return True
        return False

    def _content_line(self, message: str) -> bool:
        found = re.search(r"Downloading \d+ chunks for depot " + APP_ID + r" \((\d+)\)", message)
        if found:
            item_id = self.manifests.get(found[1])
            if item_id and self.items[item_id].state in {"queued", "waiting"}:
                self.items[item_id].state = "downloading"
            return True
        found = re.match(r"AppID (\d+) (.*)$", message)
        if not found:
            return False
        if found[1] == APP_ID:
            result = re.search(r"scheduler finished : .*\(result ([^,]+),", found[2])
            if result and result[1].strip().lower() not in {"no error", "suspended"}:
                self.last_error = result[1].strip()
            return True
        # Steam busy downloading another game: it is alive, and gets to the mods after that.
        return bool(re.match(r"(update started|preallocated|starting commit|Workshop update changed|App update changed)", found[2]))

    def _read_logs(self) -> bool:
        busy = False
        for tail in self.tails:
            workshop = tail.path.name.startswith("workshop_log")
            for line in tail.read_new():
                parts = _STEAM_LOG_TIME.match(line.strip())
                if not parts:
                    continue
                stamp, message = parts.groups()
                if workshop:
                    app = re.match(r"\[AppID (\d+)\]\s*(.*)$", message)
                    if app and app[1] == APP_ID and self._workshop_line(stamp, app[2]):
                        busy = True
                elif self._content_line(message):
                    busy = True
        return busy

    # Checking the folders -------------------------------------------------------------------
    def _files_ready(self, item_id: str) -> bool:
        folder = self.workshop / item_id
        try:
            if not (folder / "About" / "About.xml").is_file():
                return False
            staging = self.staging / item_id
            if staging.is_dir() and folder_has_files(staging):
                return False
        except OSError:
            return False
        return True

    def poll(self) -> bool:
        """Read what Steam did since the last poll. Returns True when anything changed."""
        with self.lock:
            changed = self._read_logs()
            pending = [download for download in self.items.values() if download.state in {"queued", "downloading", "waiting"}]
        # Folder trees can be large. Do not hold the tracker lock while reading them,
        # so removing a queued item and reading progress remain responsive.
        ready = {download.item_id for download in pending if self._files_ready(download.item_id)}
        installed: set[str] | None = None
        if ready:
            try:
                installed = steam_workshop_records(self.workshop)[0] if steam_client_acf_path(self.workshop).is_file() else None
            except (OSError, ValueError, IndexError, RecursionError):
                installed = None
        staged_sizes = {download.item_id: folder_size(self.staging / download.item_id)
                        for download in pending if download.item_id not in ready or
                        (installed is not None and download.item_id not in installed)}
        with self.lock:
            pending = [download for download in pending if self.items.get(download.item_id) is download
                       and download.state in {"queued", "downloading", "waiting"}]
            for download in pending:
                if download.item_id in ready and (installed is None or download.item_id in installed):
                    download.state = "done"
                    changed = True
                    continue
                staged = staged_sizes[download.item_id]
                if staged != download.staged:
                    if download.staged >= 0 or staged > 0:
                        changed = True
                        if staged > 0:
                            download.state = "downloading"
                    download.staged = staged
            now = self.clock()
            if changed:
                self.last_activity = now
            pending = [download for download in pending if download.state in {"queued", "downloading", "waiting"}]
            if pending and now - self.last_activity > self.stall_seconds:
                if self.retry_at is not None and self.wall() < self.retry_at + 90:
                    return changed  # Steam said when it would try again; give it that long.
                running = self.steam_running()
                if running is False:
                    reason = "Steam closed before it finished downloading. Start Steam and subscribe again"
                elif self.last_error:
                    reason = steam_download_error_text(self.last_error)
                else:
                    minutes = max(1, round(self.stall_seconds / 60))
                    reason = (f"Steam stopped working on it for {minutes} minutes. Restarting Steam usually gets it going; "
                              "Re-subscribe on Steam if it's still missing after that")
                for download in pending:
                    download.state = "failed"
                    download.error = reason
                changed = True
            return changed

    # What the launcher shows ----------------------------------------------------------------
    def _retry_text(self) -> str:
        if self.retry_at is None or self.retry_at <= self.wall():
            return "Steam paused it and will try again shortly"
        return "Steam paused it, retrying at " + time.strftime("%I:%M %p", time.localtime(self.retry_at)).lstrip("0")

    def status_text(self, item_id: str) -> str:
        with self.lock:
            download = self.items.get(item_id)
            if download is None:
                return ""
            if download.state == "waiting":
                return "Downloading · " + self._retry_text()
            if download.state == "downloading":
                if download.total > 0 and download.staged > 0:
                    return f"Downloading · {min(99, int(download.staged * 100 / download.total))}%"
                if download.staged > 0:
                    return f"Downloading · {download.staged / 1048576:.1f} MB"
                return "Downloading on Steam"
            if download.state == "queued":
                return "Downloading · Waiting for Steam to start"
            if download.state == "done":
                return "Downloaded · The lists refresh when Steam finishes"
            if download.state == "undone":
                return f"Steam undid the subscription · Subscribing again in {self.seconds_to_retry(item_id)}s"
            return ""

    def marks(self) -> dict[str, str]:
        return {item_id: text for item_id in list(self.items) if (text := self.status_text(item_id))}

    def summary(self) -> str:
        with self.lock:
            tracked = [download for download in self.items.values() if download.state != "dropped"]
            waiting = [download for download in tracked if download.state in {"queued", "downloading", "waiting"}]
            undone = [download.item_id for download in tracked if download.state == "undone"]
            if not waiting:
                if undone:
                    soonest = min(self.seconds_to_retry(item_id) for item_id in undone)
                    return (f"Steam undid {len(undone)} subscription{'s' if len(undone) != 1 else ''} · "
                            f"Subscribing again in {soonest}s…")
                return ""
            arrived = sum(1 for download in tracked if download.state == "done")
            text = f"Steam is downloading {len(waiting)} mod{'s' if len(waiting) != 1 else ''}"
            if arrived:
                text += f" · {arrived} of {len(tracked)} arrived"
            sized = [download for download in waiting if download.total > 0]
            if sized and any(download.staged > 0 for download in sized):
                staged = sum(min(max(download.staged, 0), download.total) for download in sized)
                text += f" · {min(99, int(staged * 100 / sum(download.total for download in sized)))}%"
            if all(download.state == "waiting" for download in waiting):
                text += " · " + self._retry_text()
            if undone:
                text += f" · {len(undone)} to subscribe again"
            return text + "…"


class SteamLogTail:
    """Reads only the lines Steam adds to a log after this was made. Steam keeps its logs open, so
    their modified times go stale on Windows; the file size is what moves. When a log passes about
    4 MB, Steam renames it to *.previous.txt and starts a new one."""

    def __init__(self, path: Path):
        self.path = path
        self.offset = self._size(path)
        self.partial = b""

    @staticmethod
    def _size(path: Path) -> int:
        try:
            return path.stat().st_size
        except OSError:
            return 0

    @staticmethod
    def _read(path: Path, start: int) -> bytes:
        try:
            with open(path, "rb") as handle:
                handle.seek(start)
                return handle.read(8 << 20)
        except OSError:
            return b""

    def read_new(self) -> list[str]:
        size = self._size(self.path)
        data = b""
        if size < self.offset:
            data += self._read(self.path.with_name(f"{self.path.stem}.previous{self.path.suffix}"), self.offset)
            self.offset = 0
        fresh = self._read(self.path, self.offset)
        self.offset += len(fresh)
        lines = (self.partial + data + fresh).split(b"\n")
        self.partial = lines.pop()
        return [line.decode("utf-8", "replace").rstrip("\r") for line in lines]


# Imported last: these modules import this one too.
from .workshop_api import post_steam_api
from .homebrew import fetch_workshop_details
from .steam_ugc import STEAM_RESULT_OK, folder_has_files, remove_mod_folder, steam_ugc_request
