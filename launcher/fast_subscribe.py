"""Experimental SteamCMD → Workshop import. Only add new items while Steam is offline."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .config import APP_ID, app_data_dir
from .steam_downloads import (read_workshop_manifest, steam_client_acf_path, steam_client_running,
                              steam_log_dirs, steam_staging_root)
from .steam_paths import rimworld_is_running, steam_library_paths
from .steam_ugc import steam_ugc_request
from .steamcmd import path_is_junction_or_link, run_steamcmd_downloads

INSTALLED = "WorkshopItemsInstalled"
DETAILS = "WorkshopItemDetails"


def pending_import():
    return app_data_dir() / "workshop-imports" / "pending.json"


def check_ids(ids):
    if not ids or len(ids) != len(set(ids)) or any(
            not re.fullmatch(r"[1-9][0-9]{0,19}", i) or int(i) >= 2**64 for i in ids):
        raise RuntimeError("Invalid or duplicate Workshop IDs.")


def client_commands(root):
    """Request a graceful exit only. The client may refuse or wait for the user."""
    if sys.platform == "win32":
        exe = root / "steam.exe"
        if exe.is_file():
            return [str(exe), "-shutdown"], [str(exe), "-silent"]
    elif sys.platform == "darwin":
        return (["/usr/bin/osascript", "-e", 'tell application "Steam" to quit'],
                ["/usr/bin/open", "-g", "-a", "Steam"])
    elif sys.platform == "linux":
        if "com.valvesoftware.Steam" in root.parts:
            prefix = ["flatpak", "run", "com.valvesoftware.Steam"]
        else:
            prefix = ["steam"]
        if shutil.which(prefix[0]):
            return prefix + ["-shutdown"], prefix + ["-silent"]
    raise RuntimeError("Can't locate the Steam client for this library. Use normal subscriptions.")


def launch_client(command):
    env = os.environ.copy()
    # Don't pass PyInstaller's private shared libraries through to Steam.
    if sys.platform == "linux" and getattr(sys, "frozen", False):
        if "LD_LIBRARY_PATH_ORIG" in env:
            env["LD_LIBRARY_PATH"] = env["LD_LIBRARY_PATH_ORIG"]
        else:
            env.pop("LD_LIBRARY_PATH", None)
    return subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, env=env,
                            **({"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32"
                               else {"start_new_session": True}))


def require_offline():
    if steam_client_running() is not False or rimworld_is_running():
        raise RuntimeError("Steam or RimWorld may be running. The Workshop manifest was left alone.")


def check_idle(logs, workshop):
    if steam_client_running() is not True or rimworld_is_running():
        raise RuntimeError("Close RimWorld and keep Steam open before using fast subscriptions.")
    if sys.platform == "win32":
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            if winreg.QueryValueEx(key, "RunningAppID")[0]:
                raise RuntimeError("Steam still has a game open. Close games and try again.")
    games = set()
    session = (logs / "gameprocess_log.txt").read_text(errors="replace").rsplit("Client version:", 1)[-1]
    for line in session.splitlines():
        if match := re.search(r"AppID (\d+) adding PID ", line):
            games.add(match[1])
        elif match := re.search(r"Remove (\d+) from running list", line):
            games.discard(match[1])
    staging = steam_staging_root(workshop)
    if games or (staging.is_dir() and any(staging.iterdir())):
        raise RuntimeError("Steam still has games or Workshop downloads open. Wait for them to finish.")


def read_client(workshop, ids):
    acf = steam_client_acf_path(workshop)
    if path_is_junction_or_link(acf):
        raise RuntimeError("Cannot import into a linked Workshop manifest.")
    data = read_workshop_manifest(acf)
    if (data.get("appid") != APP_ID or not str(data.get("SizeOnDisk", "")).isdigit()
            or any(not isinstance(data.get(key), dict) for key in (INSTALLED, DETAILS))
            or any(data.get(key) != "0" for key in ("NeedsUpdate", "NeedsDownload"))):
        raise RuntimeError("Steam's Workshop manifest is missing, busy or unreadable. Subscribe normally.")
    for i in ids:
        if i in data[INSTALLED] or i in data[DETAILS] or os.path.lexists(workshop / i):
            raise RuntimeError(f"Workshop item {i} already has a folder or record. Subscribe normally to this selection.")
    return data


def worker_records(sources):
    """Whitelist numeric install metadata. Never copy account or subscription fields."""
    cache, result = {}, {}
    for i, folder in sources.items():
        if folder.name != i or folder.parent.name != APP_ID or path_is_junction_or_link(folder):
            raise RuntimeError(f"Unexpected SteamCMD folder for {i}.")
        acf = folder.parents[2] / f"appworkshop_{APP_ID}.acf"
        if acf not in cache:
            cache[acf] = read_workshop_manifest(acf)
        data = cache[acf]
        entry = data.get(INSTALLED, {}).get(i, {})
        details = data.get(DETAILS, {}).get(i, {})
        if (data.get("appid") != APP_ID or
                any(not re.fullmatch(r"[1-9][0-9]*", entry.get(k, "")) for k in ("size", "manifest", "timeupdated"))
                or any(details.get(k) != entry[k] or details.get("latest_" + k, entry[k]) != entry[k]
                       for k in ("manifest", "timeupdated"))):
            raise RuntimeError(f"SteamCMD didn't confirm a current manifest for {i}.")
        timestamp = details.get("timetouched", "0")
        result[i] = {
            INSTALLED: {k: entry[k] for k in ("size", "timeupdated", "manifest")},
            DETAILS: {"manifest": entry["manifest"], "timeupdated": entry["timeupdated"],
                      "timetouched": timestamp if re.fullmatch("[0-9]+", timestamp) else "0",
                      "latest_manifest": entry["manifest"], "latest_timeupdated": entry["timeupdated"]},
        }
    return result


def prepare_copies(stage, sources, records, stop, progress):
    total = sum(int(r[INSTALLED]["size"]) for r in records.values())
    if shutil.disk_usage(stage).free < total + (32 << 20):
        raise RuntimeError("Not enough space in the Steam library for a safe import.")

    def checked_copy(source, dest):
        if stop.is_set():
            raise RuntimeError("Import cancelled before restarting Steam.")
        if path_is_junction_or_link(Path(source)) or not Path(source).is_file():
            raise RuntimeError(f"Unexpected file in SteamCMD download: {source}")
        return shutil.copy2(source, dest)

    def reject_links(directory, names):
        if any(path_is_junction_or_link(Path(directory) / name) for name in names):
            raise RuntimeError("The downloaded mod contains a link. Import cancelled.")
        return []

    for index, (i, folder) in enumerate(sources.items(), 1):
        dest = stage / i
        shutil.copytree(folder, dest, copy_function=checked_copy, ignore=reject_links)
        if sum(f.stat().st_size for f in dest.rglob("*") if f.is_file()) != int(records[i][INSTALLED]["size"]):
            raise RuntimeError(f"Incomplete SteamCMD files for {i}. No Workshop changes made.")
        if index % 25 == 0 or index == len(sources):
            progress(f"Prepared {index}/{len(sources)} Workshop folders.")


def build_manifest(original, data, records, dest):
    """Keep all original bytes except the two insertions and the aggregate size."""
    expected = {**data, INSTALLED: data[INSTALLED].copy(), DETAILS: data[DETAILS].copy()}
    text = original.decode("utf-8")
    newline = "\r\n" if "\r\n" in text else "\n"
    for section in (INSTALLED, DETAILS):
        blocks = []
        for i, record in records.items():
            if i in expected[section]:
                raise RuntimeError(f"Cannot replace existing item {i}.")
            expected[section][i] = record[section]
            blocks.extend([f'\t\t"{i}"', "\t\t{"])
            blocks.extend(f'\t\t\t"{k}"\t\t"{v}"' for k, v in record[section].items())
            blocks.append("\t\t}")
        text, count = re.subn(r'"' + section + r'"\s*\{', lambda m: m[0] + newline + newline.join(blocks), text)
        if count != 1:
            raise RuntimeError("Unrecognized Steam manifest layout.")
    expected["SizeOnDisk"] = str(int(data["SizeOnDisk"]) + sum(int(r[INSTALLED]["size"]) for r in records.values()))
    text, count = re.subn(r'("SizeOnDisk"\s*")\d+', lambda m: m[1] + expected["SizeOnDisk"], text)
    with dest.open("xb") as out:
        out.write(text.encode("utf-8"))
        out.flush()
        os.fsync(out.fileno())
    if count != 1 or read_workshop_manifest(dest) != expected:
        raise RuntimeError("Workshop manifest verification failed. No import was made.")


def commit_import(workshop, stage, records, baseline, guard):
    """Pre-commit failure moves only our own folders back. Never revert a live Steam file."""
    require_offline()
    check_ids(records)
    acf = steam_client_acf_path(workshop)
    original = acf.read_bytes()
    current = read_client(workshop, records)
    if any(current[key] != baseline[key] for key in (INSTALLED, DETAILS, "SizeOnDisk")):
        raise RuntimeError("Steam changed the Workshop while downloading. Please retry.")
    replacement = stage / acf.name
    build_manifest(original, current, records, replacement)
    journal = pending_import()
    journal.parent.mkdir(parents=True, exist_ok=True)
    backup = Path(tempfile.mkdtemp(prefix="backup-", dir=journal.parent)) / acf.name
    with backup.open("xb") as out:
        out.write(original)
        out.flush()
        os.fsync(out.fileno())
    if backup.read_bytes() != original:
        raise RuntimeError("Failed to verify the Workshop backup.")
    draft = backup.parent / "import.json"
    with draft.open("x", encoding="utf-8") as out:
        json.dump(dict(account=guard["account"], items=list(records), workshop=str(workshop),
                       backup=str(backup), stage=str(stage)), out)
        out.flush()
        os.fsync(out.fileno())
    if journal.exists():
        raise RuntimeError("A previous import needs attention in Settings > Advanced.")
    draft.rename(journal)
    moved = []
    try:
        require_offline()
        for i in records:
            if os.path.lexists(workshop / i):
                raise RuntimeError(f"Workshop folder {i} appeared during import.")
            (stage / i).rename(workshop / i)
            moved.append(i)
        require_offline()
        if acf.read_bytes() != original:
            raise RuntimeError("Steam changed the Workshop manifest. Aborting.")
        os.replace(replacement, acf)
    except BaseException:
        if steam_client_running() is False and acf.read_bytes() == original:
            for i in reversed(moved):
                (workshop / i).rename(stage / i)
            journal.unlink()
        raise
    return backup


def client_logs(workshop, game):
    libraries = [lib for lib in steam_library_paths()
                 if (lib / "steamapps" / f"appmanifest_{APP_ID}.acf").is_file()
                 and (lib / "steamapps/workshop/content" / APP_ID).resolve() == workshop.resolve()
                 and (lib / "steamapps/common").resolve() in game.resolve().parents]
    logs = steam_log_dirs(workshop)
    if (not libraries or len(logs) != 1 or not workshop.is_dir()
            or any(path_is_junction_or_link(p) for p in (workshop, workshop.parent, workshop.parents[1]))):
        raise RuntimeError("Can't verify the Steam library and Workshop folders. Use normal subscriptions.")
    return logs[0]


def snapshot(game, ids, guard, *, restarting=False):
    deadline = time.monotonic() + (90 if restarting else 0)
    while True:
        try:
            if steam_client_running() is True:
                return steam_ugc_request(game, "state", ids, guard=guard, timeout=40)
        except RuntimeError:
            if time.monotonic() >= deadline:
                raise
        if time.monotonic() >= deadline:
            raise RuntimeError("Open Steam and sign in to finish the import.")
        time.sleep(2)


def verify_subscriptions(game, ids, guard):
    after = snapshot(game, ids, guard)
    expected = set(guard["subscriptions"]).union(ids)
    if set(after["subscriptions"]) != expected:
        raise RuntimeError("Steam's subscription list differs from the expected list. Check Steam before retrying.")
    if any(after["results"].get(i, {}).get("state") != 5 for i in ids):
        raise RuntimeError("Steam hasn't confirmed all mods as installed and up to date.")
    pending_import().unlink()
    return {"user": after.get("user", ""), "results": {i: {"result": 1, "state": 5} for i in ids}}


def resume_import(game, workshop, progress):
    """User-requested recovery. Never blindly restore a backup over newer Steam records."""
    pending = json.loads(pending_import().read_text(encoding="utf-8"))
    if Path(pending["workshop"]).resolve() != workshop.resolve():
        raise RuntimeError("Select the original Workshop folder before recovering.")
    ids = pending["items"]
    check_ids(ids)
    logs = client_logs(workshop, game)
    guard = {"log": str(logs / "workshop_log.txt"), "account": pending["account"]}
    current = snapshot(game, ids, guard)
    guard["subscriptions"] = current["subscriptions"]
    subscribed = set(current["subscriptions"])
    missing = [i for i in ids if i not in subscribed]
    if missing:
        progress(f"Requesting {len(missing)} unfinished subscriptions through Steam.")
        steam_ugc_request(game, "subscribe", missing, timeout=180, guard=dict(guard, recovery=True))
    verify_subscriptions(game, ids, guard)
    progress("Steam verified the recovered subscriptions.")


def import_and_restart(workshop, game, logs, commands, ids, stage, records, baseline, guard, progress):
    stop_command, start_command = commands
    check_idle(logs, workshop)
    current = read_client(workshop, ids)
    if any(current[key] != baseline[key] for key in (INSTALLED, DETAILS, "SizeOnDisk")):
        raise RuntimeError("The Workshop changed during the download. Retry when Steam is idle.")
    progress("Closing Steam for the Workshop import…")
    launch_client(stop_command)
    deadline = time.monotonic() + 60
    while steam_client_running() is not False:
        if time.monotonic() >= deadline:
            raise RuntimeError("Steam didn't close. No Workshop files were changed. Reopen Steam if needed.")
        time.sleep(1)
    try:
        time.sleep(1)
        backup = commit_import(workshop, stage, records, baseline, guard)
        progress(f"Workshop manifest backup saved to {backup}")
    finally:
        if steam_client_running() is False:
            progress("Reopening Steam. Sign in if prompted…")
            launch_client(start_command)
    ready = snapshot(game, ids, guard, restarting=True)
    if ready["subscriptions"] != guard["subscriptions"] or any(
            ready["results"].get(i, {}).get("state") != 4 for i in ids):
        raise RuntimeError("Steam didn't confirm the import or the original subscriptions.")
    progress("Subscribing to the imported mods and verifying Steam's installation records…")
    steam_ugc_request(game, "subscribe", ids, guard=guard, timeout=180)
    return verify_subscriptions(game, ids, guard)


def fast_subscribe_mods(game, workshop, result, ids, progress, progress_count, downloads, confirm, workers):
    """No client shutdown until all downloads, metadata, copies and user confirmation are ready."""
    from .steamcmd import SetupCancelled
    check_ids(ids)
    if pending_import().exists():
        raise RuntimeError("Finish the previous import in Settings > Advanced before starting another.")
    logs = client_logs(workshop, game)
    commands = client_commands(logs.parent)
    check_idle(logs, workshop)
    baseline = read_client(workshop, ids)
    guard = {"log": str(logs / "workshop_log.txt")}
    before = snapshot(game, ids, guard)
    if set(ids).intersection(before["subscriptions"]) or any(
            before["results"].get(i, {}).get("state") != 0 for i in ids):
        raise RuntimeError("Steam already knows about some selected mods. Subscribe normally instead.")
    guard.update(account=before["account"], subscriptions=before["subscriptions"])
    sources = {}
    with tempfile.TemporaryDirectory(prefix=".progressor-import-", dir=workshop.parents[1]) as tmp:
        stage = Path(tmp)
        with downloads() as stop:
            run_steamcmd_downloads(result, progress, targets=ids, progress_count=progress_count,
                                   stop=stop, workers=workers, staged_sources=sources)
            if set(sources) != set(ids):
                raise RuntimeError("Some SteamCMD downloads were incomplete. Steam was left running.")
            records = worker_records(sources)
            progress("Checking downloaded files before restarting Steam…")
            prepare_copies(stage, sources, records, stop, progress)
            if stop.is_set():
                raise SetupCancelled("Fast subscription cancelled before restarting Steam.")
        if not confirm():
            raise SetupCancelled("Restart cancelled. SteamCMD kept the downloads for a later retry.")
        try:
            return import_and_restart(workshop, game, logs, commands, ids, stage, records, baseline, guard, progress)
        except Exception as exc:
            if pending_import().exists():
                raise RuntimeError(f"{exc}\nOpen Steam, sign in, then use Settings > Advanced > Finish import. "
                                   f"Recovery details: {pending_import()}") from exc
            raise
