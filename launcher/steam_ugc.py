"""Steam client actions through the --steam-ugc helper: subscribe, unsubscribe, removal."""
from __future__ import annotations

import datetime as _dt
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .config import APP_ID, app_data_dir
from .system import REPO_ROOT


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
STEAM_ITEM_STATE_DOWNLOADING = 16
STEAM_ITEM_STATE_DOWNLOAD_ACTIVE = STEAM_ITEM_STATE_DOWNLOADING | 32  # Includes DownloadPending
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


def wait_for_subscription_refresh(tail, callbacks, snapshot, timeout=25):
    """Avoid changing subscriptions during Steam's initial (potentially paged) list refresh."""
    deadline = time.monotonic() + timeout
    expected_count = None
    previous = None
    stable = 0
    while time.monotonic() < deadline:
        callbacks()
        for line in tail.read_new():
            if f"[AppID {APP_ID}]" not in line:
                continue
            if "Requesting updated subscription list" in line:
                expected_count, stable = None, 0
            elif match := re.search(r"Subscribed items.*Number of items: (\d+)", line):
                expected_count, stable = int(match[1]), 0
        if expected_count is not None:
            current = snapshot()
            if len(current) != expected_count:
                stable = 0
                time.sleep(0.25)
                continue
            stable = stable + 1 if previous == current else 1
            if stable >= 6:
                return current
            previous = current
        time.sleep(0.25)
    raise RuntimeError("Steam hasn't confirmed a stable subscription list. Check your connection and try again.")


def steam_ugc_call(library: Path, action: str, item_ids: list[int], *, timeout: float = 30.0, guard=None) -> dict:
    """Run inside the helper process: talk to the signed-in Steam app as RimWorld (app 294100)."""
    import ctypes

    if guard is not None:
        from .steam_downloads import SteamLogTail
        tail = SteamLogTail(Path(guard["log"]))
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
        if guard is not None:
            user = accessor("SteamAPI_SteamUser_v", 35, 10)
            account = function("SteamAPI_ISteamUser_GetSteamID", ctypes.c_uint64, ctypes.c_void_p)
            online = function("SteamAPI_ISteamUser_BLoggedOn", ctypes.c_bool, ctypes.c_void_p)
            listed = function("SteamAPI_ISteamUGC_GetSubscribedItems", ctypes.c_uint32, ctypes.c_void_p,
                              ctypes.POINTER(ctypes.c_uint64), ctypes.c_uint32, ctypes.c_bool)
            if not all((user, account, online, listed, get_state)) or not online(user):
                raise RuntimeError("Fast subscriptions require a signed-in Steam client with Workshop support.")

            def snapshot():
                entries = (ctypes.c_uint64 * 50000)()
                count = listed(ugc, entries, len(entries), True)
                if count >= len(entries) or len(set(entries[:count])) != count:
                    raise RuntimeError("Steam returned an incomplete subscription list.")
                return sorted(str(value) for value in entries[:count])

            report["subscriptions"] = wait_for_subscription_refresh(tail, run_callbacks, snapshot)
            report["account"] = str(account(user))
            if not online(user) or not account(user) or guard.get("account", report["account"]) != report["account"]:
                raise RuntimeError("Steam account changed or went offline. Sign in to the original account.")
            if action == "subscribe":
                if report["subscriptions"] != guard["subscriptions"]:
                    raise RuntimeError("Steam subscriptions changed during the import. No requests sent.")
                if not guard.get("recovery") and any(int(get_state(ugc, item)) != 4 for item in item_ids):
                    raise RuntimeError("Steam did not recognize all imported files as current. No requests sent.")
        if action == "state":
            if not get_state:
                return report  # Unknown state must not look like an unsubscribed item (0).
            for item_id in item_ids:
                report["results"][str(item_id)] = {"state": int(get_state(ugc, item_id))}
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
        if download is not None and get_state:
            # Steam treats a download this helper asked for as RimWorld's own. If the helper quits
            # while it is still queued or running, Steam marks it Suspended and waits 5 minutes before
            # trying again. Stay a little while so small mods finish and large ones are under way.
            asked = [item_id for item_id, entry in report["results"].items() if entry.get("download")]
            settle = time.monotonic() + 20
            while asked and time.monotonic() < settle:
                run_callbacks()
                asked = [item_id for item_id in asked if int(get_state(ugc, int(item_id))) & STEAM_ITEM_STATE_DOWNLOAD_ACTIVE]
                time.sleep(0.25)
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


def steam_lists_installed(workshop_root: Path, item_ids: set[str]) -> bool | None:
    """Whether Steam's install record (appworkshop_294100.acf) still lists any of these mods as installed.
    None when the record can't be read (missing, or caught mid-write)."""
    manifest = read_workshop_manifest(steam_client_acf_path(workshop_root))
    installed = manifest.get("WorkshopItemsInstalled") if manifest else None
    if not isinstance(installed, dict):
        return None
    return bool(set(item_ids) & {str(key) for key in installed})


def remove_unsubscribed_mod(folders: list[Path], workshop_root: Path | None, unsubscribed: bool,
                            *, wait: float | None = None, on_wait=None) -> str:
    """Delete a mod's folders after Unsubscribe and Delete. Returns who removed the Workshop copy:
    "steam", "launcher", "pending" (Steam hasn't let go yet, so its files were left alone), or ""
    when there was no Workshop copy.

    Steam keeps a record of the Workshop mods it has installed (appworkshop_294100.acf) and removes
    an unsubscribed mod by itself, sometimes a minute or more later. Deleting the folder while that
    record still lists the mod leaves Steam believing it is installed: Steam rebuilds an empty folder
    and the mod needs a re-subscribe. So the Workshop copy is only touched once Steam's record has let
    go of the mod. SteamCMD copies in the Mods folder are the launcher's own and go straight away."""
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
    if not unsubscribed:
        for folder in workshop:
            if folder.exists():
                remove_mod_folder(folder)
        return "launcher"

    ids = {folder.name for folder in workshop}
    tracked = steam_client_acf_path(workshop_root).exists()

    def files_gone() -> bool:
        return all(not folder.exists() or not folder_has_files(folder) for folder in workshop)

    def released() -> bool:
        if tracked:
            return steam_lists_installed(workshop_root, ids) is False
        return files_gone()  # No install record to go by: Steam is done once the files are.

    if wait > 0 and not released():
        if on_wait is not None:
            on_wait()
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline and not released():
            time.sleep(0.5)
    if not released():
        if tracked:
            return "pending"  # Deleting now would leave Steam's record behind.
        removed_by = "launcher"
    else:
        removed_by = "steam" if files_gone() else "launcher"
    for folder in workshop:
        if folder.exists():
            remove_mod_folder(folder)  # Steam's empty leftovers, or files Steam no longer tracks.
    return removed_by


STEAM_ITEM_STATE_SUBSCRIBED = 1


def unsubscribe_and_confirm(game_root: Path, item_ids: list[str]) -> dict:
    """Unsubscribe, then check Steam's own item state, and ask once more for any mod Steam still reports
    as subscribed. Files are safe either way: remove_unsubscribed_mod waits for Steam's install record."""
    report = steam_ugc_request(game_root, "unsubscribe", item_ids)
    results = report.setdefault("results", {})
    sticky = [item_id for item_id in item_ids
              if results.get(item_id, {}).get("result") == STEAM_RESULT_OK
              and int(results[item_id].get("state", 0) or 0) & STEAM_ITEM_STATE_SUBSCRIBED]
    if sticky:
        retry = steam_ugc_request(game_root, "unsubscribe", sticky).get("results", {})
        for item_id in sticky:
            entry = retry.get(item_id, {})
            if entry.get("result") == STEAM_RESULT_OK:
                results[item_id] = entry
    return report


def removal_summary(name: str, unsubscribed: bool, removed_by: str, account: str = "") -> str:
    """The activity log line for Unsubscribe and Delete, saying who removed the Workshop files."""
    if not unsubscribed:
        return f"Deleted {name}."
    if removed_by == "steam":
        return f"Unsubscribed{account} from {name}. Steam removed its files."
    if removed_by == "launcher":
        return f"Unsubscribed{account} from {name}. Steam had let go of it, so the launcher deleted the files it left behind."
    if removed_by == "pending":
        return (f"Unsubscribed{account} from {name}. Steam hasn't finished removing it yet, so its files are left "
                "for Steam (deleting them now would break Steam's record). The launcher keeps checking.")
    return f"Unsubscribed{account} and deleted {name}."


def run_steam_ugc_helper(arguments: list[str]) -> int:
    """Entry point for `--steam-ugc <library> <action> <ids> <output.json>`."""
    report: dict = {"ok": False, "results": {}, "error": ""}
    output = Path(arguments[3]) if len(arguments) >= 4 else None
    try:
        if output is None:
            raise RuntimeError("Missing helper arguments.")
        item_ids = [int(value) for value in arguments[2].split(",") if value.strip().isdigit()]
        action = arguments[1]
        if action in ("fast_state", "fast_subscribe"):
            guard = json.loads(output.read_text(encoding="utf-8"))
            item_ids = [int(value) for value in guard.pop("items")]
            report.update(steam_ugc_call(Path(arguments[0]), action[5:], item_ids, guard=guard, timeout=120))
        else:
            report.update(steam_ugc_call(Path(arguments[0]), action, item_ids))
        report["ok"] = True
    except Exception as exc:  # Report every failure to the launcher instead of crashing silently.
        report["error"] = str(exc) or exc.__class__.__name__
    if output is not None:
        output.write_text(json.dumps(report), encoding="utf-8")
    return 0 if report["ok"] else 1


MACHO_CPU_TYPES = {0x01000007: "x86_64", 0x0100000C: "arm64"}


def macho_architectures(path: Path) -> set[str]:
    """The CPU types in a macOS library (thin or universal). Empty when the file can't be read."""
    try:
        with path.open("rb") as handle:
            header = handle.read(4096)
    except OSError:
        return set()
    if len(header) < 8:
        return set()
    magic = int.from_bytes(header[:4], "big")
    if magic in {0xCAFEBABE, 0xCAFEBABF}:  # Universal: big-endian fat header, then one entry per CPU.
        entry_size = 20 if magic == 0xCAFEBABE else 32
        count = int.from_bytes(header[4:8], "big")
        found = set()
        for index in range(min(count, 16)):
            start = 8 + index * entry_size
            if start + 4 > len(header):
                break
            cpu = int.from_bytes(header[start:start + 4], "big")
            found.add(MACHO_CPU_TYPES.get(cpu, f"cpu {cpu:#x}"))
        return found
    if magic in {0xCFFAEDFE, 0xCEFAEDFE}:  # Thin, little-endian (every Mac since PowerPC).
        cpu = int.from_bytes(header[4:8], "little")
        return {MACHO_CPU_TYPES.get(cpu, f"cpu {cpu:#x}")}
    return set()


def mac_steam_libraries_for_this_cpu(libraries: list[Path]) -> list[Path]:
    """Keep the Steam libraries this launcher can load. An Apple Silicon launcher can't load an
    Intel-only library, so say that plainly instead of letting the helper fail."""
    machine = platform.machine().lower()
    usable = [path for path in libraries if machine in macho_architectures(path) or not macho_architectures(path)]
    if usable:
        return usable
    found = ", ".join(sorted(set().union(*(macho_architectures(path) for path in libraries))))
    raise RuntimeError(
        f"RimWorld's Steam library is built for {found} only, so this {machine} launcher can't use it to subscribe. "
        "Subscribe from the mod's Workshop page in Steam instead, or update RimWorld through Steam and try again."
    )


def steam_ugc_request(game_root: Path, action: str, item_ids: list[str], *, timeout: float = 90.0, guard=None) -> dict:
    """Run one Steam Workshop request in a short-lived helper process.

    The helper identifies itself to Steam as RimWorld for a moment. Keeping that out of the
    launcher's own process means Steam never thinks RimWorld is still running at Play Now.
    """
    libraries = steam_api_library_candidates(game_root)
    if not libraries:
        raise RuntimeError(
            f"Couldn't find RimWorld's Steam library in {game_root}. Check the Local Mods folder in Settings > File Locations."
        )
    if sys.platform == "darwin":
        libraries = mac_steam_libraries_for_this_cpu(libraries)
    numeric = [item_id for item_id in item_ids if item_id.isdigit()]
    if not numeric:
        raise RuntimeError("Only Steam Workshop mods can be subscribed to.")
    handle, output_name = tempfile.mkstemp(prefix="steam_ugc_", suffix=".json", dir=str(app_data_dir()))
    os.close(handle)
    output = Path(output_name)
    command = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, str(REPO_ROOT / "progressor.py")]
    if guard is not None:
        action = "fast_" + action
    command += [STEAM_UGC_ARG, str(libraries[0]), action, ",".join(numeric) if guard is None else "", str(output)]
    env = dict(os.environ, SteamAppId=APP_ID, SteamGameId=APP_ID, PYINSTALLER_RESET_ENVIRONMENT="1")
    try:
        if guard is not None:
            output.write_text(json.dumps(dict(guard, items=numeric)), encoding="utf-8")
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


# Imported last: these modules import this one too.
from .steam_downloads import read_workshop_manifest, steam_client_acf_path
