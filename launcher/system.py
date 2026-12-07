"""REPO_ROOT, asset_path(), the data-file paths (SETTINGS_PATH, CACHE_PATH, ...), opening folders, and the single-instance guard."""
from __future__ import annotations

import os
import platform
import ssl
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox

from .config import app_data_dir


# The folder holding progressor.py and assets/.
REPO_ROOT = Path(__file__).resolve().parent.parent
INSTANCE_MUTEX_NAME = r"Local\ProgressionLauncher.SingleInstance"
_INSTANCE_MUTEX_HANDLE = None


def asset_path(name: str) -> Path:
    bundle_root = Path(getattr(sys, "_MEIPASS", REPO_ROOT))
    return bundle_root / name


def executable_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return REPO_ROOT


# Where macOS and the common Linux distributions keep their list of trusted certificate
# authorities, kept current by OS updates. The first one that exists is used.
SYSTEM_CA_FILES = (
    "/etc/ssl/cert.pem",  # macOS, Alpine, Arch
    "/etc/ssl/certs/ca-certificates.crt",  # Debian, Ubuntu, Arch, SteamOS, Gentoo
    "/etc/pki/tls/certs/ca-bundle.crt",  # Fedora, RHEL, CentOS
    "/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem",  # Fedora, RHEL
    "/etc/ssl/ca-bundle.pem",  # openSUSE
)


def use_system_certificates() -> None:
    """Make HTTPS work where the bundled OpenSSL can't find a certificate list.

    python.org's Python on macOS, and apps built with it, look for trusted certificates inside
    the Python framework folder, which is empty unless "Install Certificates.command" was run.
    The Linux build bundles the build machine's (Ubuntu's) OpenSSL, which looks only in
    /usr/lib/ssl, a folder that Fedora, Arch, SteamOS and openSUSE don't have. Either way every
    Steam and GitHub request fails with CERTIFICATE_VERIFY_FAILED, so point OpenSSL at the
    system's own list instead.
    """
    if sys.platform not in ("darwin", "linux") or "SSL_CERT_FILE" in os.environ or "SSL_CERT_DIR" in os.environ:
        return
    defaults = ssl.get_default_verify_paths()
    if defaults.cafile or defaults.capath:
        return
    for ca_file in SYSTEM_CA_FILES:
        if os.path.isfile(ca_file):
            os.environ["SSL_CERT_FILE"] = ca_file
            return


ROSETTA_INSTALL_COMMAND = "softwareupdate --install-rosetta --agree-to-license"


def _mac_sysctl_flag(name: str) -> bool:
    """True when the macOS sysctl `name` reads 1. Unknown keys (Intel Macs) and other systems read False."""
    if sys.platform != "darwin":
        return False
    try:
        result = subprocess.run(["/usr/sbin/sysctl", "-in", name], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return False
    return str(getattr(result, "stdout", "") or "").strip() == "1"


def is_apple_silicon() -> bool:
    """An M-series Mac, also when this process is the Intel build running under Rosetta."""
    return _mac_sysctl_flag("hw.optional.arm64")


def running_under_rosetta() -> bool:
    """The Intel build running on an Apple Silicon Mac."""
    return _mac_sysctl_flag("sysctl.proc_translated")


def rosetta_installed() -> bool:
    try:
        result = subprocess.run(["/usr/bin/arch", "-x86_64", "/usr/bin/true"], capture_output=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return False
    return getattr(result, "returncode", 1) == 0


def launcher_machine() -> str:
    """The CPU to pick launcher updates for. Any Apple Silicon Mac gets the arm64 build,
    so someone running the Intel build under Rosetta moves to the native one."""
    if sys.platform == "darwin" and is_apple_silicon():
        return "arm64"
    return platform.machine()


def steamcmd_needs_rosetta() -> bool:
    """Valve's macOS SteamCMD is Intel-only, so Apple Silicon Macs need Rosetta 2 to run it."""
    return sys.platform == "darwin" and is_apple_silicon() and not rosetta_installed()


def rosetta_missing_message() -> str:
    return (
        "SteamCMD is Intel-only on Mac, so it needs Apple's Rosetta 2 on Apple Silicon Macs. "
        f"To install Rosetta, open Terminal and run:\n\n{ROSETTA_INSTALL_COMMAND}\n\n"
        "Or choose Subscribe on Steam instead. Steam downloads mods without Rosetta."
    )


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


_DATA_DIR = app_data_dir()
CACHE_PATH = _DATA_DIR / "collection_cache.json"
ALWAYS_ENABLED_PATH = _DATA_DIR / "always_enabled.json"
ACTION_HISTORY_PATH = _DATA_DIR / "activity" / "mod_changes.json"
ACTIVITY_LOG_PATH = _DATA_DIR / "activity" / "activity.log"
_ACTIVITY_LOCK = threading.RLock()
DISABLED_MODS_PATH = _DATA_DIR / "disabled_mods.json"
SETTINGS_PATH = _DATA_DIR / "settings.json"
MOD_SOURCES_PATH = _DATA_DIR / "mod_sources.json"
# RimWorld appends this to a Workshop copy's package ID when a local copy shares it.
STEAM_PACKAGE_POSTFIX = "_steam"
LOCAL_METADATA_CACHE_PATH = _DATA_DIR / "local_metadata_cache.json"
SORT_CACHE_PATH = _DATA_DIR / "sort_cache.json"
STEAM_API_SEMAPHORE = threading.BoundedSemaphore(4)


def mod_folder_key(folder) -> str:
    """One spelling per folder (slashes, trailing slash), so the scan and the folder watch compare equal."""
    return str(Path(str(folder).strip()))
