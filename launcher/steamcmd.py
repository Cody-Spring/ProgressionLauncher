"""SteamCMD downloads, reusing Workshop copies and outdated-item checks."""
from __future__ import annotations

import collections
import concurrent.futures
import json
import math
import os
import queue
import re
import signal
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.error
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from .config import (
    APP_ID,
    DEFAULT_STEAMCMD_WORKERS,
    MAX_STEAMCMD_WORKERS,
    WORKSHOP_URL,
    app_data_dir,
)
from .steam_paths import (
    find_or_install_steamcmd,
    install_steamcmd,
    resolved_executable_path,
    rimworld_is_running,
    steamcmd_workers_root,
)


def workshop_outdated_ids(
    item_ids: list[str],
    manifest_path: Path | dict[str, int],
    remote_times: dict[str, int],
    refresh_untracked: bool = False,
) -> tuple[list[str], list[str]]:
    """manifest_path: a Workshop manifest, or update times already read (parse_steamcmd_update_times)."""
    local_times = manifest_path if isinstance(manifest_path, dict) else parse_workshop_update_times(manifest_path)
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


def move_duplicate_local_copies(result: ScanResult, progress) -> list[Path]:
    """Move extra local copies of one package out of the Mods folder, into the launcher's backups."""
    if not result.duplicate_local_copies:
        return []
    if rimworld_is_running():
        raise RuntimeError("Close RimWorld before cleaning up duplicate mod copies.")
    local_root = result.local_mods_path.resolve()
    repair_root = app_data_dir().resolve() / "repair_backups"
    repair_root.mkdir(parents=True, exist_ok=True)
    backup_root = Path(tempfile.mkdtemp(prefix="duplicate-local-copies-", dir=repair_root)).resolve()
    if backup_root.parent != repair_root:
        raise RuntimeError("Unexpected duplicate-mod backup path.")
    records, moved = [], []
    for package, (kept, extras) in sorted(result.duplicate_local_copies.items()):
        for extra in extras:
            # Never move the Mods folder itself, a redirected child, or the copy in use.
            if (not extra.is_dir() or path_is_junction_or_link(extra) or extra.resolve().parent != local_root
                    or extra.resolve() == kept.resolve()):
                progress(f"Left {extra} in place: it isn't a plain folder inside the local Mods folder.")
                continue
            target = backup_root / extra.name
            if target.exists():
                raise RuntimeError(f"Unexpected duplicate-mod move path for {extra.name}.")
            shutil.move(str(extra), str(target))
            records.append({"package_id": package, "original": str(extra), "backup": str(target), "kept": str(kept)})
            (backup_root / "restoration.json").write_text(json.dumps(records, indent=2), encoding="utf-8")
            moved.append(extra)
            progress(f"Moved the extra copy {extra.name} of {package} to {target}; RimWorld will load {kept.name}.")
    return moved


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
    lines.append(
        "The Workshop item may have been removed, made private, or become inaccessible. "
        "Repeating the same download will not resolve this response. Restore a complete trusted copy "
        "or contact the modpack author. Other missing mods are not automatically skipped."
    )
    lines.append("Use the unavailable-mod review to skip these entries, or select them in the table and choose Disable. Skipping is saved and can be undone.")
    return "\n".join(lines)


class UnavailableWorkshopItems(RuntimeError):
    def __init__(self, result: ScanResult, item_ids: list[str]):
        self.item_ids = item_ids
        super().__init__(unavailable_workshop_message(result, item_ids))


class SetupCancelled(RuntimeError):
    pass


def steamcmd_log_updates(positions: dict[Path, int], limit: int | None = 8) -> list[str]:
    """Read bounded diagnostic updates when Steam buffers its console output (the last `limit`, or all)."""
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
                    "download item", "downloaded", "downloading", "validation", "download job",
                    "download rate", "download complete", "failed", "timeout",
                )):
                    messages.append(line)
        except OSError:
            continue
    return messages[-limit:] if limit else messages


class DownloadsStopped(SetupCancelled):
    """Stop downloads was pressed. Treated like a cancel: nothing is launched or rewritten afterwards."""


class SteamCMDWouldNotStart(OSError):
    """The SteamCMD process couldn't be started at all (missing or blocked executable)."""


def steamcmd_worker_count() -> int:
    """How many SteamCMD downloads run side by side (Settings > Advanced)."""
    from .mod_state import load_settings  # mod_state imports this module's neighbours; load it when needed.
    return int(load_settings().get("steamcmd_workers", DEFAULT_STEAMCMD_WORKERS))


def remove_directory_link(path: Path) -> None:
    """Remove a junction or symlink itself; what it points at is untouched."""
    if not path_is_junction_or_link(path):
        raise RuntimeError(f"{path} is not a link.")
    if sys.platform == "win32":
        os.rmdir(path)  # Removes only the junction.
    else:
        path.unlink()


def link_worker_to_mods(worker_root: Path, local_mods_path: Path) -> None:
    """Give SteamCMD a private staging folder, never a link into the live Mods folder."""
    content = worker_root / "steamapps" / "workshop" / "content" / APP_ID
    if path_is_junction_or_link(content):
        if not (worker_root / '.progressor-staged').exists():
            remove_directory_link(content)
            steamcmd_acf_path(worker_root).unlink(missing_ok=True)
        else:
            raise RuntimeError(f"Staging folder is unexpectedly a link: {content}")
    content.mkdir(parents=True, exist_ok=True)
    (worker_root / '.progressor-staged').touch()


def write_installed_records(local_mods_path: Path, records: dict[str, int]) -> None:
    path = installed_records_path(local_mods_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        json.dump(records, output)
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def recover_staged_replacements(local_mods_path: Path) -> None:
    backup_root = local_mods_path.parent / f'.{local_mods_path.name}.progressor-backups'
    if not backup_root.is_dir():
        return
    for backup in backup_root.iterdir():
        if backup.name.isdigit() and backup.is_dir() and not path_is_junction_or_link(backup):
            destination = local_mods_path / backup.name
            if not destination.exists():
                os.replace(backup, destination)
            else:
                # A previous install reached its destination before interruption. Preserve the
                # old version separately and unblock future updates without deleting either.
                archive = Path(tempfile.mkdtemp(prefix=f'{backup.name}-', dir=backup_root))
                os.replace(backup, archive / backup.name)


def promote_staged_mod(source: Path, local_mods_path: Path, item_id: str, name: str = "the mod") -> None:
    """Copy to the Mods filesystem first; retain the old version until replacement succeeds."""
    if not item_id.isdigit() or path_is_junction_or_link(source) or not read_package_id(source):
        raise RuntimeError(f"The download for {name} is missing or incomplete. Try downloading it again.")
    parent = local_mods_path.parent
    backup_root = parent / f'.{local_mods_path.name}.progressor-backups'
    backup_root.mkdir(parents=True, exist_ok=True)
    backup = backup_root / item_id
    destination = local_mods_path / item_id
    if path_is_junction_or_link(destination) or backup.exists():
        raise RuntimeError(f"Cannot safely replace {destination}; an existing link or recovery backup needs attention.")
    temporary = Path(tempfile.mkdtemp(prefix=f'.progressor-{item_id}-', dir=parent))
    staged_copy = temporary / item_id
    try:
        shutil.copytree(source, staged_copy, symlinks=True)
        if destination.exists():
            os.replace(destination, backup)
        try:
            os.replace(staged_copy, destination)
        except BaseException:
            if backup.exists() and not destination.exists():
                os.replace(backup, destination)
            raise
        if backup.exists():
            shutil.rmtree(backup)
    finally:
        shutil.rmtree(temporary, ignore_errors=True)


def terminate_staged_process(process) -> None:
    """Stop the SteamCMD process tree; its content is isolated from the live Mods folder."""
    if process.poll() is not None:
        return
    if sys.platform == 'win32':
        subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=subprocess.CREATE_NO_WINDOW, check=False)
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def bootstrap_steamcmd(executable: Path, stop: threading.Event) -> bool:
    """Run a newly installed SteamCMD once, so it fetches its own update before any download starts.
    Reading its output to the end also waits for the copy SteamCMD restarts itself as."""
    try:
        if stop.is_set():
            return False
        process = subprocess.Popen(
            [str(executable), "+quit"], cwd=str(executable.parent),
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            **({"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}),
        )
        deadline = time.monotonic() + 900
        while True:
            try:
                process.communicate(timeout=0.25)
                return process.returncode == 0
            except subprocess.TimeoutExpired:
                if stop.is_set() or time.monotonic() >= deadline:
                    process.kill()
                    process.wait()
                    return False
    except (OSError, subprocess.SubprocessError):
        return False
    return True


def prepare_steamcmd_workers(steamcmd: Path, count: int, local_mods_path: Path, progress, stop: threading.Event) -> list[Path]:
    """The SteamCMD executables for one download run: the configured SteamCMD, then up to count - 1
    copies the launcher keeps in its data folder. Each copy is a whole SteamCMD install of its own, so
    the processes never share Steam's login, self-update or download records. Each stages its own
    files. A copy that can't be set up is left out."""
    executables = [steamcmd]
    fresh: list[Path] = []
    for number in range(2, count + 1):
        if stop.is_set():
            break
        root = steamcmd_workers_root() / f"worker-{number}"
        try:
            executable = resolved_executable_path(root)
            if executable is None:
                progress(f"Setting up SteamCMD copy {number} of {count} for parallel downloads (one time, from Valve)...")
                executable = install_steamcmd(progress, install_dir=root, stop=stop)
                fresh.append(executable)
            if stop.is_set():
                break
            link_worker_to_mods(root, local_mods_path)
        except (RuntimeError, OSError, urllib.error.URLError, zipfile.BadZipFile, tarfile.TarError) as exc:
            progress(f"SteamCMD copy {number} couldn't be set up ({exc}). Continuing with {len(executables)}.")
            break
        executables.append(executable)
    if fresh and not stop.is_set():
        progress(f"Letting {len(fresh)} new SteamCMD cop{'ies' if len(fresh) != 1 else 'y'} update "
                 "themselves before downloading (one time)...")
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(fresh)) as pool:
            ready = dict(zip(fresh, pool.map(lambda executable: bootstrap_steamcmd(executable, stop), fresh)))
        for executable, ok in ready.items():
            if not ok:
                progress(f"SteamCMD copy in {executable.parent} didn't start; downloading without it.")
        executables = [executable for executable in executables if ready.get(executable, True)]
    return executables


# SteamCMD waits about 5 minutes for each workshop_download_item, then prints "ERROR! Timeout
# downloading item", goes on with the script while that download continues, and cancels it at "quit".
# A large mod is therefore asked for several times in a row: each request joins the running download
# and waits again, enough to cover a slow connection (2 MB/s), and returns at once when it's done.
STEAMCMD_ITEM_WAIT_SECONDS = 300
SLOW_DOWNLOAD_BYTES_PER_SECOND = 2_000_000
LARGE_MOD_BYTES = STEAMCMD_ITEM_WAIT_SECONDS * SLOW_DOWNLOAD_BYTES_PER_SECOND
MAX_ITEM_REQUESTS = 20


def item_requests(size: int) -> int:
    """How many workshop_download_item commands keep SteamCMD waiting for one mod of this many bytes."""
    if size <= LARGE_MOD_BYTES:
        return 1
    return min(MAX_ITEM_REQUESTS, 1 + math.ceil(size / LARGE_MOD_BYTES))


def steamcmd_item_owners(executables: list[Path], item_ids) -> dict[str, Path]:
    """The SteamCMD install that should download each mod: the one holding a part-finished download of
    it (it resumes rather than starting over), else the one with the newest download record (it fetches
    only what changed). Another install doesn't know the mod and would download all of it again."""
    wanted = set(item_ids)
    owners: dict[str, Path] = {}
    newest: dict[str, int] = {}
    for executable in executables:
        for item_id, updated in parse_workshop_update_times(steamcmd_acf_path(executable.parent)).items():
            if item_id in wanted and updated > newest.get(item_id, -1):
                newest[item_id], owners[item_id] = updated, executable
    for executable in executables:
        try:
            with os.scandir(executable.parent / "steamapps" / "workshop" / "downloads" / APP_ID) as entries:
                staged = [entry.name for entry in entries if entry.is_dir()]
        except OSError:
            continue
        for item_id in staged:
            if item_id in wanted:
                owners[item_id] = executable
    return owners


PARALLEL_BATCH_MIN = 5
PARALLEL_BATCH_MAX = 50


def parallel_batch_size(waiting: int, workers: int) -> int:
    """Long batches while the queue is long (each SteamCMD start spends ~20 s logging in), short ones
    near the end so the processes finish together instead of one working alone on a long batch."""
    return max(PARALLEL_BATCH_MIN, min(PARALLEL_BATCH_MAX, math.ceil(waiting / (workers * 2))))


def steamcmd_output_events(process, heartbeat_seconds: float = 1.0):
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
    sizes: dict[str, int] | None = None,
    workers: int | None = None,
    staged_sources: dict[str, Path] | None = None,
    stop: threading.Event | None = None,
) -> Path:
    """Download or update mods with SteamCMD into the Local Mods folder.

    Supply an empty staged_sources dict to collect verified worker folders without installing local copies.
    With more than one worker (default: Settings > Advanced), several SteamCMD installs take batches
    from one queue and download side by side, biggest mods first. Setting `stop` ends the run early:
    no further batches start, staged downloads stop, completed items are installed, and
    DownloadsStopped is raised. `sizes` (bytes per mod) can come with checked_update_times."""
    targets = targets or download_target_ids(result)
    if not targets:
        raise RuntimeError("There are no SteamCMD mods to download or validate.")

    targets = list(dict.fromkeys(targets))
    stop = stop if stop is not None else threading.Event()
    unavailable: set[str] = set()
    item_sizes: dict[str, int] = dict(sizes or {})
    checked_ids = checked_update_times or {}
    checked_ids = dict(checked_ids)
    unchecked = [item_id for item_id in targets if item_id not in checked_ids]
    if unchecked:
        checked_ids.update(fetch_remote_update_times(unchecked, progress, unavailable_out=unavailable, sizes_out=item_sizes))
    if unavailable:
        raise UnavailableWorkshopItems(result, [item for item in targets if item in unavailable])
    if stop.is_set():
        raise DownloadsStopped("SteamCMD downloads stopped before setup finished.")
    steamcmd = find_or_install_steamcmd(progress)
    total = len(targets)
    completed_ids: set[str] = set()
    failed_item_ids: set[str] = set()
    confirmed_ok: set[str] = set()  # Steam's log said "result : OK", whatever SteamCMD's console said.
    state_lock = threading.RLock()  # Parallel SteamCMD processes report from their own threads.

    def report_count() -> None:
        with state_lock:
            completed = len(completed_ids)
            remaining = max(total - completed, 0)
            progress(f"SteamCMD progress: {completed}/{total} complete, {remaining} remaining.")
            if progress_count is not None:
                progress_count(completed, total)

    def mark_completed(item_id: str) -> None:
        with state_lock:
            if item_id not in completed_ids:
                completed_ids.add(item_id)
                report_count()

    progress(f"Using SteamCMD: {steamcmd}")
    report_count()
    steamcmd_root = steamcmd.parent
    downloaded_root = result.local_mods_path
    if staged_sources is not None:
        workshop_root = steamcmd_root / "steamapps" / "workshop"
        if (workshop_root.resolve() == result.workshop_path.parents[1].resolve()
                or (steamcmd_root / "steamapps" / f"appmanifest_{APP_ID}.acf").exists()
                or any(path_is_junction_or_link(path) for path in
                       (steamcmd_root / "steamapps", workshop_root, workshop_root / "content"))):
            raise RuntimeError("Use a separate SteamCMD installation outside the Steam library.")
    if not downloaded_root.is_dir() and not rimworld_game_root_from_mods_path(downloaded_root).is_dir():
        raise RuntimeError(f"RimWorld wasn't found for the configured Local Mods folder: {downloaded_root}")
    downloaded_root.mkdir(parents=True, exist_ok=True)
    if staged_sources is None:
        recover_staged_replacements(downloaded_root)
        installed_times = parse_steamcmd_update_times(steamcmd_root, downloaded_root)
        write_installed_records(downloaded_root, installed_times)
    existing_content = steamcmd_root / 'steamapps' / 'workshop' / 'content' / APP_ID
    if path_is_junction_or_link(existing_content):
        try:
            same_destination = existing_content.resolve().samefile(downloaded_root.resolve())
        except OSError:
            same_destination = False
        if not same_destination:
            raise RuntimeError(f"SteamCMD's content folder points somewhere other than {downloaded_root}: {existing_content}")
    link_worker_to_mods(steamcmd_root, downloaded_root)
    wanted = max(1, min(steamcmd_worker_count() if workers is None else workers, MAX_STEAMCMD_WORKERS, total))
    executables = [steamcmd]
    if wanted > 1 and not stop.is_set():
        executables = prepare_steamcmd_workers(steamcmd, wanted, result.local_mods_path, progress, stop)
    if len(executables) > 1:
        progress(f"Downloading with {len(executables)} SteamCMD processes side by side.")

    def loadable_ids(item_ids: list[str]) -> set[str]:
        if staged_sources is not None:
            with state_lock:
                return set(item_ids).intersection(staged_sources)
        return {item_id for item_id in item_ids if read_package_id(downloaded_root / item_id)}

    def run_batch(executable: Path, label: str, batch: list[str], retry: bool) -> bool:
        """One SteamCMD process for a batch of mods. Returns True when SteamCMD reported an error."""
        detected_error = False
        root = executable.parent
        staging = root / 'steamapps' / 'workshop' / 'content' / APP_ID
        batch_finished: set[str] = set()
        script_lines = ["@ShutdownOnFailedCommand 0", "@NoPromptForPassword 1", "login anonymous"]
        validate_suffix = " validate" if retry else ""
        for item_id in batch:
            command = f"workshop_download_item {APP_ID} {item_id}{validate_suffix}"
            script_lines.extend([command] * item_requests(item_sizes.get(item_id, 0)))
        script_lines.append("quit")
        with tempfile.NamedTemporaryFile("w", delete=False, suffix=".txt", encoding="utf-8") as handle:
            handle.write("\n".join(script_lines))
            script_path = Path(handle.name)
        try:
            log_positions = {}
            for log_name in ("content_log.txt", "workshop_log.txt"):
                log_path = root / "logs" / log_name
                try:
                    log_positions[log_path] = log_path.stat().st_size
                except OSError:
                    log_positions[log_path] = 0
            try:
                if stop.is_set():
                    return False
                process = subprocess.Popen(
                    [str(executable), "+runscript", str(script_path)],
                    cwd=str(root),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    errors="replace",
                    **({"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {"start_new_session": True}),
                )
            except OSError as exc:
                raise SteamCMDWouldNotStart(exc) from exc
            assert process.stdout is not None
            started = last_output = current_started = time.monotonic()
            last_status = float("-inf")
            current_item = ""
            last_report = ""
            stopping = False

            def follow_steam_log(now: float) -> list[str]:
                """Steam's own log says which mod it is downloading and when each finished, even while
                SteamCMD's console is buffered. A mod's "requested" line only means the script moved on
                to it (after a timeout the previous download is still running), so the job start counts."""
                nonlocal current_item, current_started
                updates = steamcmd_log_updates(log_positions, limit=None)
                for update in updates:
                    job = re.search(r"Starting Workshop download job \(requested item\s+(\d+)", update, re.IGNORECASE)
                    if job and job.group(1) in batch and job.group(1) != current_item:
                        current_item, current_started = job.group(1), now
                    finished = re.search(r"Download item\s+(\d+)\s+result\s*:\s*OK\b", update, re.IGNORECASE)
                    if finished and finished.group(1) in batch:
                        with state_lock:
                            confirmed_ok.add(finished.group(1))
                        batch_finished.add(finished.group(1))
                        if finished.group(1) == current_item:
                            current_item = ""
                return updates

            for line in steamcmd_output_events(process):
                now = time.monotonic()
                if stop.is_set() and not stopping:
                    stopping = True
                    progress(f"SteamCMD: {label}Stopping staged downloads; completed mods will be installed...")
                    terminate_staged_process(process)
                if line is None:
                    updates = follow_steam_log(now)
                    for update in updates[-8:]:
                        progress(f"SteamCMD: {label}{update}")
                        last_report = update
                    if now - last_status < 5:
                        continue
                    last_status = now
                    elapsed = int(now - started)
                    quiet = int(now - last_output)
                    if current_item:
                        item = result.required.get(current_item)
                        name = item.title if item and item.title else current_item
                        activity = f"{name} ({current_item}), {int(now - current_started)}s on this mod"
                    else:
                        activity = last_report or "Connecting / preparing downloads"
                    progress(f"SteamCMD: {label}{activity} — {len(completed_ids)}/{total} complete; "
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
                progress(f"SteamCMD: {label}{line}")
                # The console's "Downloading item" is the command being issued; Steam's log
                # (follow_steam_log) says which download is actually running.
                downloading = re.search(r"Downloading item\s+(\d+)", line, re.IGNORECASE)
                if downloading and downloading.group(1) in batch:
                    item = result.required.get(downloading.group(1))
                    name = item.title if item and item.title else downloading.group(1)
                    progress(f"SteamCMD: {label}Downloading {name} ({downloading.group(1)}) — "
                             f"{len(completed_ids)}/{total} complete.")
                if line_failed:
                    detected_error = True
                    item_match = re.search(r"\bitem\s+(\d+)\b", line, re.IGNORECASE)
                    if item_match and item_match.group(1) in targets:
                        with state_lock:
                            failed_item_ids.add(item_match.group(1))
                            if "FILE NOT FOUND" in upper_line or "ACCESS DENIED" in upper_line:
                                unavailable.add(item_match.group(1))
                match = re.search(r"Success\.\s+Downloaded item\s+(\d+)", line, re.IGNORECASE)
                if match and match.group(1) in targets:
                    batch_finished.add(match.group(1))
                    if match.group(1) == current_item:
                        current_item = ""
            return_code = process.wait()
            follow_steam_log(time.monotonic())  # Mods that finished after the last look.
            for item_id in batch:
                if item_id not in batch_finished:
                    continue
                # Another repeated command can report success for the same item.
                batch_finished.remove(item_id)
                if staged_sources is not None:
                    if read_package_id(staging / item_id):
                        with state_lock:
                            staged_sources[item_id] = staging / item_id
                        mark_completed(item_id)
                    else:
                        detected_error = True
                    continue
                promote_staged_mod(staging / item_id, downloaded_root, item_id, result.display_mod_name(item_id))
                with state_lock:
                    if item_id in checked_ids:
                        installed_times[item_id] = checked_ids[item_id]
                        write_installed_records(downloaded_root, installed_times)
                mark_completed(item_id)
            if stopping:
                return detected_error
            if return_code != 0:
                detected_error = True
                progress(f"SteamCMD {label}exited with code {return_code}; affected mods will be checked.")
            loadable = loadable_ids(batch)
            with state_lock:
                completed_ids.update(loadable)
                report_count()
        finally:
            try:
                script_path.unlink()
            except OSError:
                pass
        return detected_error

    def biggest_first(item_ids) -> list[str]:
        return sorted(item_ids, key=lambda item_id: -item_sizes.get(item_id, 0))  # Stable: pack order among equals.

    def execute_parallel(item_ids: list[str], retry: bool, action: str) -> bool:
        """Each SteamCMD takes its next batch whenever it finishes its last. A mod that one SteamCMD has
        a part-finished download or a record of waits for that one; the rest share a queue. Biggest
        mods go first, so a long download runs beside the others instead of holding up the end, and a
        large mod gets a SteamCMD to itself so no small mods queue behind it."""
        owners = steamcmd_item_owners(executables, item_ids)
        own = {executable: collections.deque(biggest_first(item for item in item_ids if owners.get(item) == executable))
               for executable in executables}
        shared = collections.deque(biggest_first(item for item in item_ids if owners.get(item) not in own))
        queue_lock = threading.Lock()
        outcome: dict = {"error": False, "exception": None, "running": len(executables), "broken": set()}

        def waiting_count() -> int:
            return len(shared) + sum(len(queue_) for queue_ in own.values())

        def next_batch(executable: Path) -> list[str]:
            """With queue_lock held."""
            size = parallel_batch_size(waiting_count(), outcome["running"])
            if staged_sources is not None:
                # Even a two-mod fast subscription should be shared across two workers.
                size = min(size, math.ceil(len(item_ids) / len(executables)))
            source = own[executable] or shared
            if source:
                if item_sizes.get(source[0], 0) > LARGE_MOD_BYTES:
                    return [source.popleft()]
                batch = []
                while source and len(batch) < size and item_sizes.get(source[0], 0) <= LARGE_MOD_BYTES:
                    batch.append(source.popleft())
                return batch
            # Nothing of its own left: help the busiest SteamCMD with its small mods (cheap to fetch in
            # full). Its large ones stay with it, since it resumes them or fetches only what changed.
            donor = max(own.values(), key=len)
            batch = []
            while donor and len(batch) < size and item_sizes.get(donor[-1], 0) <= LARGE_MOD_BYTES:
                batch.append(donor.pop())
            return batch

        def take(executable: Path) -> list[str]:
            with queue_lock:
                if not stop.is_set() and outcome["exception"] is None:
                    batch = next_batch(executable)
                    if batch:
                        return batch
                outcome["running"] -= 1  # In the same lock as the check, so mods handed back are never stranded.
                return []

        def work(number: int, executable: Path) -> None:
            label = f"[{number}] "
            # Start a moment apart rather than logging in to Steam all at once.
            if stop.wait((number - 1) * 2.0):
                with queue_lock:
                    outcome["running"] -= 1
                    shared.extend(own[executable])  # Never started: its mods go to the others.
                    own[executable].clear()
                return
            while batch := take(executable):
                with queue_lock:
                    left = waiting_count()
                progress(f"SteamCMD: {label}{action} {len(batch)} mods ({left} more waiting)...")
                try:
                    failed = run_batch(executable, label, batch, retry)
                except SteamCMDWouldNotStart as exc:
                    # Nothing ran, so another SteamCMD can safely download these mods instead.
                    with queue_lock:
                        outcome["running"] -= 1
                        outcome["broken"].add(executable)
                        if outcome["running"] > 0:
                            handed_back = biggest_first([*batch, *own[executable], *shared])
                            own[executable].clear()
                            shared.clear()
                            shared.extend(handed_back)  # The others take over these mods.
                        else:
                            outcome["exception"] = exc
                    progress(f"SteamCMD {label}couldn't run ({exc}).")
                    return
                except BaseException as exc:
                    with queue_lock:
                        outcome["running"] -= 1
                        if outcome["exception"] is None:
                            outcome["exception"] = exc
                    return
                if failed:
                    with queue_lock:
                        outcome["error"] = True

        threads = [threading.Thread(target=work, args=(number, executable), daemon=True)
                   for number, executable in enumerate(executables, start=1)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        if outcome["broken"] and len(outcome["broken"]) < len(executables):
            executables[:] = [executable for executable in executables if executable not in outcome["broken"]]
        if outcome["exception"] is not None:
            raise outcome["exception"]
        return outcome["error"]

    def execute_batches(item_ids: list[str], retry: bool = False) -> bool:
        action = "Retrying with validation" if retry else "Downloading"
        if len(executables) > 1:
            return execute_parallel(item_ids, retry, action)
        detected_error = False
        batch_size = 200
        for index in range(0, len(item_ids), batch_size):
            if stop.is_set():
                break
            batch = item_ids[index : index + batch_size]
            progress(f"{action} batch {index // batch_size + 1}: {len(batch)} mods...")
            detected_error = run_batch(executables[0], "", batch, retry) or detected_error
        return detected_error

    def stopped() -> DownloadsStopped:
        with state_lock:
            done = len(completed_ids)
        return DownloadsStopped(f"SteamCMD downloads stopped. {done} of {total} mod(s) finished; "
                                "the rest download the next time you start them.")

    error_detected = execute_batches(targets)
    if stop.is_set():
        raise stopped()
    if unavailable:
        raise UnavailableWorkshopItems(result, [item for item in targets if item in unavailable])
    if error_detected:
        loadable = loadable_ids(targets)
        # A console error such as "Timeout downloading item" isn't a failure when Steam's log later
        # said the download finished: SteamCMD stops waiting for a long download, not the download.
        retry_ids = [
            item_id
            for item_id in targets
            if (item_id in failed_item_ids and item_id not in confirmed_ok) or item_id not in loadable
        ]
        if retry_ids:
            progress(
                f"SteamCMD reported an error. Retrying {len(retry_ids)} affected, missing, or incomplete mod(s)..."
            )
            execute_batches(retry_ids, retry=True)
            if stop.is_set():
                raise stopped()
            loadable = loadable_ids(targets)
            incomplete = [item_id for item_id in targets if item_id not in loadable]
            if incomplete:
                preview = "\n".join(f"• {result.display_mod_name(item_id)}" for item_id in incomplete[:10])
                suffix = f"\n…and {len(incomplete) - 10} more." if len(incomplete) > 10 else ""
                raise RuntimeError(
                    f"Steam couldn't finish downloading {len(incomplete)} mod(s), even after trying again:\n\n"
                    f"{preview}{suffix}\n\nCheck your internet connection and free disk space, then try the download again."
                )
        else:
            progress("SteamCMD reported an error, but Steam finished every requested mod "
                     "(a timeout on a long download is SteamCMD giving up waiting, not the download failing).")

    return downloaded_root


def steamcmd_update_target_ids(result: ScanResult) -> list[str]:
    return [item_id for item_id in result.required_order if item_id in result.local_steamcmd_ids]


def local_update_target_ids(result: ScanResult) -> list[str]:
    """Every Workshop mod with a copy in the local Mods folder: pack mods in pack order, then the rest."""
    ordered = steamcmd_update_target_ids(result)
    listed = set(ordered)
    return ordered + sorted(item_id for item_id in result.local_steamcmd_ids if item_id not in listed)


def newest_file_time(folder: Path) -> float | None:
    """When any file under the folder last changed, or None when it has no files."""
    newest: float | None = None
    directories = [os.fspath(folder)]
    while directories:
        try:
            with os.scandir(directories.pop()) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if not (hasattr(entry, "is_junction") and entry.is_junction()):
                                directories.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            modified = entry.stat(follow_symlinks=False).st_mtime
                            newest = modified if newest is None else max(newest, modified)
                    except OSError:
                        continue
        except OSError:
            continue
    return newest


@dataclass
class LocalUpdateCheck:
    outdated: list[str] = field(default_factory=list)     # The Workshop has a newer version.
    current: list[str] = field(default_factory=list)      # A SteamCMD record shows the latest version.
    unrecorded: list[str] = field(default_factory=list)   # No record; files newer than the last Workshop update.
    unknown: list[str] = field(default_factory=list)      # Steam gave no update time.
    unavailable: list[str] = field(default_factory=list)  # Removed, hidden or private on the Workshop.
    remote_times: dict[str, int] = field(default_factory=dict)
    sizes: dict[str, int] = field(default_factory=dict)  # Download size in bytes.


def check_local_mod_updates(item_ids: list[str], local_mods_path: Path, local_times: dict[str, int],
                            progress, progress_count=None) -> LocalUpdateCheck:
    """Compare local copies with the Workshop. A SteamCMD download record says which version is on disk.
    A copy without one (put there some other way) is judged by its files' dates: Steam and SteamCMD
    write each file as they download it, so files all older than the mod's last Workshop update
    predate that update. Newer files can't prove they hold it, so those are reported, not downloaded."""
    unavailable: set[str] = set()
    sizes: dict[str, int] = {}
    remote = fetch_remote_update_times(item_ids, progress, progress_count, unavailable_out=unavailable, sizes_out=sizes)
    check = LocalUpdateCheck(remote_times=remote, sizes=sizes)
    for item_id in item_ids:
        remote_time = remote.get(item_id)
        if item_id in unavailable:
            check.unavailable.append(item_id)
        elif remote_time is None:
            check.unknown.append(item_id)
        elif item_id in local_times:
            (check.outdated if remote_time > local_times[item_id] else check.current).append(item_id)
        else:
            newest = newest_file_time(local_mods_path / item_id)
            (check.outdated if newest is None or newest < remote_time else check.unrecorded).append(item_id)
    return check


# Imported last: these modules import this one too.
from .models import ScanResult
from .workshop_api import fetch_remote_update_times
from .scanning import read_package_id
from .steam_ugc import rimworld_game_root_from_mods_path, timestamp
from .steam_downloads import (installed_records_path, parse_steamcmd_update_times, parse_workshop_update_times,
                              steam_client_acf_path, steamcmd_acf_path)
