"""SteamCMD downloads, reusing Workshop copies and outdated-item checks."""
from __future__ import annotations

import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from .config import APP_ID, MERGED_WORKSHOP_ITEMS, WORKSHOP_URL, app_data_dir
from .steam_paths import find_or_install_steamcmd, rimworld_is_running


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


# Imported last: these modules import this one too.
from .models import ScanResult
from .workshop_api import fetch_remote_update_times
from .scanning import read_package_id
from .steam_ugc import rimworld_game_root_from_mods_path, timestamp
from .steam_downloads import parse_workshop_update_times, steam_client_acf_path
