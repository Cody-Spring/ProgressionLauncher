"""Constants: app identity/version, Progression collections, DLC ids, URLs, app_data_dir(), header button texts."""
from __future__ import annotations

import os
import sys
from pathlib import Path


APP_ID = "294100"
APP_NAME = "Progression Launcher"
APP_VERSION = "1.0.6"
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
WORKSHOP_SEARCH_URL = "https://steamcommunity.com/workshop/browse/?appid=294100&searchtext={query}"
COLLECTION_DETAILS_URL = "https://api.steampowered.com/ISteamRemoteStorage/GetCollectionDetails/v1/"
PUBLISHED_FILE_DETAILS_URL = "https://api.steampowered.com/ISteamRemoteStorage/GetPublishedFileDetails/v1/"
STEAM_RUN_RIMWORLD = "steam://rungameid/294100"
# SteamCMD downloads one mod at a time, and most of each mod's time is Steam's per-item overhead,
# so several SteamCMD installs downloading side by side finish a large pack much sooner.
DEFAULT_STEAMCMD_WORKERS = 4
MAX_STEAMCMD_WORKERS = 8
STEAMCMD_DOWNLOAD_URLS = {
    "win32": "https://steamcdn-a.akamaihd.net/client/installer/steamcmd.zip",
    "darwin": "https://steamcdn-a.akamaihd.net/client/installer/steamcmd_osx.tar.gz",
    "linux": "https://steamcdn-a.akamaihd.net/client/installer/steamcmd_linux.tar.gz",
}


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


UPDATE_REPO = "Cody-Spring/ProgressionLauncher"
RELEASES_URL = f"https://github.com/{UPDATE_REPO}/releases"
UPDATE_API_URL = f"https://api.github.com/repos/{UPDATE_REPO}/releases?per_page=50"
MAX_LAUNCHER_UPDATE_BYTES = 150 * 1024 * 1024
UPDATE_READY_ENV = "PROGRESSION_UPDATE_READY"


PACK_BUTTON_IDLE_TEXT = "Look for Progression updates"
PACK_BUTTON_FOUND_TEXT = "Progression updates found"
HOMEBREW_BUTTON_FOUND_TEXT = "Homebrew updates found"
