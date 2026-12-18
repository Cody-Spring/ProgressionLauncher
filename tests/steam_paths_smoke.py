"""Steam on another drive: find it through the registry, use RimWorld's Mods folder beside the Workshop
folder, and never try to build RimWorld's folders from scratch (Access is denied in Program Files)."""
from pathlib import Path
import sys
import tempfile
import types
from unittest.mock import patch

from smoke_helpers import load_launcher

app = load_launcher('launcher_steam_paths_test')

# The registry gives Steam's own install folder, wherever it is.
values = {r"Software\Valve\Steam": "E:/Steam"}
fake = types.SimpleNamespace(HKEY_CURRENT_USER=1, HKEY_LOCAL_MACHINE=2)
class Key:
    def __init__(self, name): self.name = name
    def __enter__(self): return self
    def __exit__(self, *exc): return False
def open_key(_hive, name):
    if name not in values:
        raise OSError(name)
    return Key(name)
fake.OpenKey = open_key
fake.QueryValueEx = lambda key, _value: (values[key.name], 1)
with patch.dict(sys.modules, {"winreg": fake}), patch.object(app.sys, "platform", "win32"):
    roots = app.windows_registry_steam_roots()
    assert [str(root).replace("\\", "/").lower() for root in roots] == ["e:/steam"], roots
    candidates = app.steam_root_candidates()
    assert str(candidates[0]).replace("\\", "/").lower() == "e:/steam", candidates
assert app.windows_registry_steam_roots() == [] or sys.platform == "win32"

with tempfile.TemporaryDirectory() as temp:
    library = Path(temp) / "Steam"
    workshop = library / "steamapps" / "workshop" / "content" / "294100"
    mods = library / "steamapps" / "common" / "RimWorld" / "Mods"
    workshop.mkdir(parents=True)
    assert app.rimworld_mods_path_beside(workshop) is None  # No RimWorld in this library yet.
    mods.mkdir(parents=True)
    assert app.rimworld_mods_path_beside(workshop) == mods
    assert app.rimworld_mods_path_beside(Path(temp)) is None

    missing = Path(temp) / "Program Files (x86)" / "Steam" / "steamapps" / "common" / "RimWorld" / "Mods"
    # A saved Local Mods path that no longer exists gives way to the Mods folder beside the Workshop folder.
    assert app.startup_local_mods_path(str(missing), workshop) == mods
    assert app.startup_local_mods_path(str(mods), Path(temp) / "nowhere") == mods

    # Download Local Copy explains a wrong Local Mods path instead of creating RimWorld's folders.
    steamcmd_root = Path(temp) / "SteamCMD"
    steamcmd_root.mkdir()
    try:
        app.prepare_steamcmd_local_download_root(steamcmd_root, missing, lambda _m: None)
    except RuntimeError as exc:
        assert "Settings > File Locations" in str(exc) and "RimWorld wasn't found" in str(exc), exc
    else:
        raise AssertionError("expected a clear error for a Local Mods path with no RimWorld")
    assert not (Path(temp) / "Program Files (x86)").exists()
    assert not (steamcmd_root / "steamapps").exists()

# With several libraries, the one RimWorld is installed in wins over a stale Workshop folder elsewhere.
with tempfile.TemporaryDirectory() as temp:
    stale, current = Path(temp) / "C_Steam", Path(temp) / "E_Steam"
    for library in (stale, current):
        (library / "steamapps" / "workshop" / "content" / "294100").mkdir(parents=True)
        (library / "steamapps" / "common" / "RimWorld" / "Mods").mkdir(parents=True)
    (current / "steamapps" / "appmanifest_294100.acf").write_text('"AppState" {}')
    with patch.object(app, "steam_library_paths", lambda: [stale, current]):
        assert app.default_workshop_path() == current / "steamapps" / "workshop" / "content" / "294100"
        assert app.default_rimworld_mods_path() == current / "steamapps" / "common" / "RimWorld" / "Mods"
        game = current / "steamapps" / "common" / "RimWorld"
        for platform, relative in (("win32", "RimWorldWin64.exe"), ("linux", "RimWorldLinux"),
                                   ("darwin", "RimWorldMac.app/Contents/MacOS/RimWorldMac")):
            binary = game / relative
            binary.parent.mkdir(parents=True, exist_ok=True)
            binary.touch()
            binary.chmod(0o755)
            with patch.object(sys, "platform", platform):
                assert app.steam_rimworld_executable() == binary
                if platform == "darwin":
                    assert app.rimworld_executable(game / "RimWorldMac.app") == binary
                    (game / "RimWorldMac.app/Contents/Resources/Mods").mkdir(parents=True)
                    assert app.mods_for_executable(binary) == game / "RimWorldMac.app/Contents/Resources/Mods"
                else:
                    assert app.mods_for_executable(binary) == game / "Mods"

print("steam paths smoke ok")
