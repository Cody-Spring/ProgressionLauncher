"""Constants: app identity/version, Progression collections, replacements, DLC ids, URLs, app_data_dir(), header button texts."""
from __future__ import annotations

import os
import sys
from pathlib import Path


APP_ID = "294100"
APP_NAME = "Progression Launcher"
APP_VERSION = "1.0.4"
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
PACK_BUTTON_FOUND_TEXT = "Progression updates found! Click to review"
HOMEBREW_BUTTON_FOUND_TEXT = "Homebrew updates found! Click to review"
