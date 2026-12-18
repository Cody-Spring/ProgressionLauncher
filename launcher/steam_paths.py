"""Finding Steam, its libraries, RimWorld's Workshop/Mods/ModsConfig paths, and SteamCMD."""
from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

from .config import APP_ID, APP_NAME, STEAMCMD_DOWNLOAD_URLS, app_data_dir
from .system import executable_dir, rosetta_missing_message, steamcmd_needs_rosetta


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


def rimworld_executable_names() -> tuple[str, ...]:
    if sys.platform == "win32":
        return ("RimWorldWin64.exe", "RimWorldWin.exe", "RimWorld.exe", "RimWorldWin32.exe")
    if sys.platform == "darwin":
        return ("RimWorldMac", "RimWorld")
    return ("RimWorldLinux", "RimWorldLinux.x86_64", "RimWorld.x86_64", "RimWorld")


def rimworld_executable(path: Path) -> Path | None:
    """Accept the game binary or a Mac application containing it."""
    names = rimworld_executable_names()
    if sys.platform == "darwin" and path.suffix.lower() == ".app":
        for name in names:
            binary = rimworld_executable(path / "Contents" / "MacOS" / name)
            if binary:
                return binary
        return None
    if path.name.lower() not in {name.lower() for name in names} or not path.is_file():
        return None
    if sys.platform != "win32" and not os.access(path, os.X_OK):
        return None
    return path.absolute()


def steam_rimworld_executable() -> Path | None:
    """A Workshop directory or leftover Steam manifest alone doesn't establish an install."""
    for library in steam_library_paths():
        apps = library / "steamapps"
        if not (apps / f"appmanifest_{APP_ID}.acf").is_file():
            continue
        root = apps / "common" / "RimWorld"
        names = ("RimWorldMac.app", "RimWorld.app") if sys.platform == "darwin" else rimworld_executable_names()
        for name in names:
            binary = rimworld_executable(root / name)
            if binary:
                return binary
    return None


def mods_for_executable(binary: Path) -> Path:
    folder = binary.parent
    if folder.name == "MacOS" and folder.parent.name == "Contents":
        bundle = folder.parent.parent
        candidates = (bundle / "Mods", folder.parent / "Resources" / "Mods", bundle.parent / "Mods")
        return next((path for path in candidates if path.is_dir()), candidates[0])
    return folder / "Mods"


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
    default = default_rimworld_mods_path()
    return Path(saved) if saved and not default.exists() else default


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


def steamcmd_workers_root() -> Path:
    """Where the launcher keeps the extra SteamCMD installs it runs beside the configured one for
    parallel downloads (worker-2, worker-3, ...). Each is a complete, separate SteamCMD."""
    return app_data_dir() / "SteamCMD-workers"


def install_steamcmd(progress, install_dir: Path | None = None, stop=None) -> Path:
    install_dir = install_dir or app_data_dir() / "SteamCMD"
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
                archive_path = Path(archive.name)
                while True:
                    if stop is not None and stop.is_set():
                        raise RuntimeError("SteamCMD setup stopped.")
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    archive.write(chunk)
        if stop is not None and stop.is_set():
            raise RuntimeError("SteamCMD setup stopped.")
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
    if steamcmd_needs_rosetta():
        raise RuntimeError(rosetta_missing_message())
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


# Match the game's own executable, not any command line that mentions RimWorld: the launcher's
# Steam helper is started with the path to RimWorldMac.app's Steam library.
RIMWORLD_PROCESS_PATTERNS = {
    "darwin": r"\.app/Contents/MacOS/RimWorld[^/[:space:]]*([[:space:]]|$)",
    "linux": r"(^|/)RimWorld[^/[:space:]]*([[:space:]]|$)",
}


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
                ["pgrep", "-if", RIMWORLD_PROCESS_PATTERNS[sys.platform]],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=5,
            )
            return any(line.strip() and line.strip() != str(os.getpid()) for line in result.stdout.splitlines())
    except (OSError, subprocess.SubprocessError):
        return False
    return False
