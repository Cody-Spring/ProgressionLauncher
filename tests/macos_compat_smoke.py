import hashlib
import importlib.util
import io
import os
import zipfile
import plistlib
import shutil
import subprocess
import sys
import tempfile
import types
import tarfile
import time
from pathlib import Path
from unittest import mock


REPO_ROOT = Path(__file__).resolve().parents[1]
SOURCE_PATH = REPO_ROOT / "progressor.py"


def load_progressor():
    spec = importlib.util.spec_from_file_location("progressor_macos_smoke", SOURCE_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def write_mod(mod_dir: Path, package_id: str, name: str) -> None:
    about = mod_dir / "About"
    about.mkdir(parents=True)
    (about / "About.xml").write_text(
        f"""<?xml version="1.0" encoding="utf-8"?>
<ModMetaData>
  <name>{name}</name>
  <packageId>{package_id}</packageId>
</ModMetaData>
""",
        encoding="utf-8",
    )
    (mod_dir / "data.txt").write_text(f"{name} content\n", encoding="utf-8")


def make_fake_steamcmd_tar(path: Path) -> None:
    script = b"#!/bin/sh\nexit 0\n"
    with tarfile.open(path, "w:gz") as archive:
        info = tarfile.TarInfo("steamcmd.sh")
        info.mode = 0o755
        info.size = len(script)
        archive.addfile(info, fileobj=types.SimpleNamespace(read=lambda _n=-1: script))


class FakeUrlOpen:
    def __init__(self, payload_path: Path):
        self.payload_path = payload_path

    def __call__(self, _request, timeout=60):
        return self.payload_path.open("rb")


def assert_true(condition, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def write_macho(path: Path, cpus: list[int]) -> Path:
    if len(cpus) == 1:
        data = bytes.fromhex("cffaedfe") + cpus[0].to_bytes(4, "little") + bytes(24)
    else:
        data = bytes.fromhex("cafebabe") + len(cpus).to_bytes(4, "big")
        data += b"".join(cpu.to_bytes(4, "big") + bytes(16) for cpu in cpus)
    path.write_bytes(data)
    return path


def check_apple_silicon(progressor, root: Path) -> None:
    """ARM-first Mac behaviour: Rosetta for SteamCMD, updates, Steam library CPU, RimWorld detection."""
    arm, intel = 0x0100000C, 0x01000007
    progressor.is_apple_silicon = lambda: True
    progressor.rosetta_installed = lambda: False
    try:
        progressor.find_or_install_steamcmd(lambda _message: None)
        raise AssertionError("SteamCMD should not start on Apple Silicon without Rosetta.")
    except RuntimeError as exc:
        assert_true("softwareupdate --install-rosetta" in str(exc), "Missing-Rosetta error should say how to install it.")
    assert_true(progressor.launcher_machine() == "arm64", "Apple Silicon Macs (even under Rosetta) should get arm64 updates.")
    releases = [{"tag_name": "v9.0.0-macos-test", "prerelease": True, "assets": [
        {"name": "ProgressionLauncher-macOS-v9.0.0-arm64-test.zip", "state": "uploaded"},
        {"name": "ProgressionLauncher-macOS-v9.0.0-x86_64-test.zip", "state": "uploaded"},
    ]}]
    update = progressor.select_update(releases, "1.0.0", "darwin", progressor.launcher_machine())
    assert_true(update is not None and "arm64" in update.asset, "Mac update should pick the arm64 zip.")
    progressor.rosetta_installed = lambda: True
    assert_true(progressor.steamcmd_needs_rosetta() is False, "SteamCMD is fine once Rosetta is installed.")
    progressor.is_apple_silicon = lambda: False
    assert_true(progressor.steamcmd_needs_rosetta() is False, "Intel Macs never need Rosetta.")

    universal = write_macho(root / "universal.dylib", [intel, arm])
    intel_only = write_macho(root / "intel.dylib", [intel])
    arm_only = write_macho(root / "arm.dylib", [arm])
    assert_true(progressor.macho_architectures(universal) == {"x86_64", "arm64"}, "Universal dylib CPUs not read.")
    assert_true(progressor.macho_architectures(arm_only) == {"arm64"}, "arm64 dylib CPU not read.")
    with mock.patch("platform.machine", return_value="arm64"):
        assert_true(progressor.mac_steam_libraries_for_this_cpu([intel_only, universal]) == [universal],
                    "arm64 launcher should skip an Intel-only Steam library.")
        try:
            progressor.mac_steam_libraries_for_this_cpu([intel_only])
            raise AssertionError("An Intel-only Steam library should be refused on arm64 with a clear message.")
        except RuntimeError as exc:
            assert_true("x86_64 only" in str(exc), "Intel-only Steam library message should name the CPU.")

    pattern = progressor.RIMWORLD_PROCESS_PATTERNS["darwin"]
    game = "/Users/a/Library/Application Support/Steam/steamapps/common/RimWorld/RimWorldMac.app/Contents/MacOS/RimWorldMac"
    helper = ("/Applications/Progression Launcher.app/Contents/MacOS/Progression Launcher --steam-ugc "
              "/x/RimWorld/RimWorldMac.app/Contents/PlugIns/steam_api.bundle/Contents/MacOS/libsteam_api.dylib subscribe 1 /tmp/o.json")
    if shutil.which("grep"):
        def matches(line: str) -> bool:
            return subprocess.run(["grep", "-Eiq", pattern], input=line, text=True).returncode == 0
        assert_true(matches(game), "RimWorld's own process should count as running.")
        assert_true(matches(game + " -logfile /tmp/x"), "RimWorld with arguments should count as running.")
        assert_true(not matches(helper), "The launcher's Steam helper must not count as RimWorld running.")


def check_mac_app_menu(progressor) -> None:
    """Settings… (Cmd+,), About and Quit go through the launcher; Cmd+W closes dialogs, minimizes the main window."""
    import tkinter as tk

    calls: list[str] = []

    class FakeApp(tk.Tk):
        close_front_window = progressor.ProgressorApp.close_front_window

        def show_settings(self, tab=None):
            calls.append("settings")

        def close_app(self):
            calls.append("quit")

        def show_about(self):
            calls.append("about")

        def iconify(self):
            calls.append("minimize")

    app = FakeApp()
    try:
        progressor.ProgressorApp.setup_mac_app_menu(app)
        app.tk.call("::tk::mac::ShowPreferences")
        app.tk.call("tkAboutDialog")
        app.tk.call("::tk::mac::Quit")
        assert_true(calls == ["settings", "about", "quit"], f"Mac app menu commands went wrong: {calls}")
        dialog = tk.Toplevel(app)
        dialog.protocol("WM_DELETE_WINDOW", lambda: calls.append("dialog closed"))
        app.close_front_window(types.SimpleNamespace(widget=dialog))
        app.close_front_window(types.SimpleNamespace(widget=app))
        assert_true(calls[-2:] == ["dialog closed", "minimize"], f"Cmd+W went wrong: {calls}")
    finally:
        app.destroy()


def make_app(parent: Path, binary_script: str) -> Path:
    bundle = parent / "Progression Launcher.app"
    binary = bundle / "Contents" / "MacOS" / "Progression Launcher"
    binary.parent.mkdir(parents=True)
    binary.write_text(binary_script, encoding="utf-8")
    binary.chmod(0o755)
    return bundle


def run_mac_handoff(progressor, bundle: Path, staged_app: Path, log: Path) -> None:
    finished = subprocess.Popen(["true"])
    finished.wait()  # A launcher that has already quit.
    env = dict(os.environ, PROGRESSION_UPDATE_TARGET=str(bundle), PROGRESSION_UPDATE_STAGED=str(staged_app),
               PROGRESSION_UPDATE_STAGE=str(staged_app.parent.parent), PROGRESSION_UPDATE_PID=str(finished.pid),
               TEST_LAUNCH_LOG=str(log))
    subprocess.run(["bash", "-c", progressor.MAC_HANDOFF], env=env, timeout=90)


def check_mac_self_update(progressor, root: Path) -> None:
    """The Mac launcher downloads its zip, checks it, swaps the .app and rolls back if the new one fails."""
    apps = root / "Applications"
    apps.mkdir()
    old_script = '#!/bin/sh\necho old >> "$TEST_LAUNCH_LOG"\n'
    new_script = ('#!/bin/sh\necho "new ready=${PROGRESSION_UPDATE_READY:+yes}" >> "$TEST_LAUNCH_LOG"\n'
                  '[ -n "$PROGRESSION_UPDATE_READY" ] && echo ready > "$PROGRESSION_UPDATE_READY"\n')
    bundle = make_app(apps, old_script)
    executable = bundle / "Contents" / "MacOS" / "Progression Launcher"
    assert_true(progressor.mac_app_bundle(executable) == bundle.resolve(), "The running .app was not found from its binary.")
    assert_true(progressor.mac_app_bundle(root / "progressor.py") is None, "A source checkout is not an .app.")
    assert_true(progressor.mac_update_blocker(bundle) == "", "A writable app in Applications can update itself.")
    assert_true("Applications" in progressor.mac_update_blocker(Path("/private/var/folders/x/AppTranslocation/y/Progression Launcher.app")),
                "A translocated app should be told to move to Applications.")

    built = root / "built"
    built.mkdir()
    make_app(built, new_script)
    payload_path = root / "ProgressionLauncher-macOS-v9.0.0-arm64-test.zip"
    with zipfile.ZipFile(payload_path, "w") as archive:
        for path in sorted(built.rglob("*")):
            archive.write(path, path.relative_to(built))
    payload = payload_path.read_bytes()
    update = progressor.LauncherUpdate("9.0.0", "v9.0.0-macos-test", payload_path.name, True)
    listing = f"{hashlib.sha256(payload).hexdigest()}  {payload_path.name}\n".encode()

    def unzip(archive: Path, destination: Path) -> None:
        with zipfile.ZipFile(archive) as opened:
            opened.extractall(destination)
        for binary in destination.rglob("Contents/MacOS/*"):
            binary.chmod(0o755)

    with mock.patch.object(progressor, "open_release_asset", side_effect=[io.BytesIO(listing), io.BytesIO(payload)]), \
            mock.patch.object(progressor, "extract_app_zip", unzip):
        staged, _digest = progressor.stage_mac_update(update, bundle, lambda _message: None)
    assert_true(staged.name == "Progression Launcher.app" and staged.parent.parent.parent == apps,
                "The update should be unpacked beside the running app.")

    with mock.patch.object(progressor, "open_release_asset", side_effect=[io.BytesIO(listing), io.BytesIO(b"tampered")]):
        try:
            progressor.stage_mac_update(update, bundle, lambda _message: None)
            raise AssertionError("A download that fails its checksum must be rejected.")
        except RuntimeError as exc:
            assert_true("checksum" in str(exc), "Checksum failure should say so.")

    log = root / "launch.log"
    run_mac_handoff(progressor, bundle, staged, log)
    assert_true(log.read_text().strip() == "new ready=yes", f"The new app should start and confirm: {log.read_text()!r}")
    assert_true("new" in executable.read_text(), "The app in Applications should now be the new version.")
    assert_true(sorted(path.name for path in apps.iterdir()) == ["Progression Launcher.app"], "The update staging folder should be gone.")

    # A new version that quits before its window opens is rolled back and the old one restarted.
    log.unlink()
    executable.write_text(old_script, encoding="utf-8")
    stage = apps / ".progression-update-broken" / "unpacked"
    broken = make_app(stage, '#!/bin/sh\necho broken >> "$TEST_LAUNCH_LOG"\nexit 1\n')
    run_mac_handoff(progressor, bundle, broken, log)
    for _ in range(40):
        if "old" in (log.read_text() if log.exists() else ""):
            break
        time.sleep(0.1)
    assert_true(log.read_text().split() == ["broken", "old"], f"A failed update should restart the old app: {log.read_text()!r}")
    assert_true("old" in executable.read_text(), "A failed update should put the old app back.")


def main() -> int:
    progressor = load_progressor()
    original_platform = progressor.sys.platform
    original_app_data_dir = progressor.app_data_dir
    original_urlopen = progressor.urllib.request.urlopen
    original_run = progressor.subprocess.run
    original_popen = progressor.subprocess.Popen
    original_is_apple_silicon = progressor.is_apple_silicon
    original_rosetta_installed = progressor.rosetta_installed
    original_env = dict(os.environ)
    root = Path(tempfile.mkdtemp(prefix="progression_launcher_macos_"))
    launched_commands: list[list[str]] = []

    try:
        progressor.sys.platform = "darwin"
        os.environ.pop("STEAMCMD", None)
        app_data = root / "Library" / "Application Support" / "ProgressionLauncher"
        progressor.app_data_dir = lambda: app_data

        steam_root = root / "Library" / "Application Support" / "Steam"
        library = root / "External Steam Library"
        steam_root.mkdir(parents=True)
        (steam_root / "steamapps").mkdir()
        (steam_root / "steamapps" / "libraryfolders.vdf").write_text(
            f'"libraryfolders"\n{{\n  "0"\n  {{\n    "path" "{str(library).replace("\\", "\\\\")}"\n  }}\n}}\n',
            encoding="utf-8",
        )
        game_app = library / "steamapps" / "common" / "RimWorld" / "RimWorldMac.app"
        executable = game_app / "Contents" / "MacOS" / "RimWorldMac"
        executable.parent.mkdir(parents=True)
        executable.write_text("#!/bin/sh\n", encoding="utf-8")
        executable.chmod(0o755)
        (game_app / "Contents" / "Info.plist").write_bytes(
            plistlib.dumps({"CFBundleExecutable": "RimWorldMac"})
        )
        local_mods = game_app / "Mods"
        local_mods.mkdir(parents=True)
        workshop = library / "steamapps" / "workshop" / "content" / progressor.APP_ID
        workshop.mkdir(parents=True)

        mod_a = local_mods / "1111111111"
        mod_b = workshop / "2222222222"
        write_mod(mod_a, "progression.mod.a", "Progression Mod A")
        write_mod(mod_b, "progression.mod.b", "Progression Mod B")

        config = root / "Library" / "Application Support" / "RimWorld" / "Config" / "ModsConfig.xml"
        config.parent.mkdir(parents=True)
        config.write_text(
            """<?xml version="1.0" encoding="utf-8"?>
<ModsConfigData>
  <activeMods>
    <li>ludeon.rimworld</li>
    <li>progression.mod.a</li>
    <li>progression.mod.b</li>
  </activeMods>
</ModsConfigData>
""",
            encoding="utf-8",
        )
        assert_true(progressor.rimworld_game_root_from_mods_path(local_mods) == game_app, "Mac .app game root was not detected from Mods path.")

        steamcmd_root = root / "SteamCMD"
        steamcmd_root.mkdir()
        symlink_calls: list[tuple[Path, Path, bool]] = []
        original_symlink_to = type(steamcmd_root).symlink_to
        try:
            if original_platform == "win32":
                def fake_symlink_to(self, target, target_is_directory=False):
                    symlink_calls.append((self, Path(target), target_is_directory))
                    self.mkdir(parents=True, exist_ok=False)

                type(steamcmd_root).symlink_to = fake_symlink_to
            redirect = progressor.prepare_steamcmd_local_download_root(
                steamcmd_root,
                local_mods,
                lambda _message: None,
            )
        finally:
            type(steamcmd_root).symlink_to = original_symlink_to
        if original_platform == "win32":
            assert_true(symlink_calls, "Mac SteamCMD redirect did not request a symlink.")
            assert_true(symlink_calls[0][1] == local_mods.resolve(), "Mac SteamCMD symlink target was wrong.")
            assert_true(symlink_calls[0][2] is True, "Mac SteamCMD symlink was not marked as a directory.")
        else:
            assert_true(redirect.is_symlink(), "Mac SteamCMD redirect was not created as a symlink.")
            assert_true(redirect.resolve().samefile(local_mods.resolve()), "Mac SteamCMD symlink did not point at local Mods.")

        fake_tar = root / "steamcmd_osx.tar.gz"
        make_fake_steamcmd_tar(fake_tar)
        progressor.urllib.request.urlopen = FakeUrlOpen(fake_tar)
        installed = progressor.install_steamcmd(lambda _message: None)
        assert_true(installed.name == "steamcmd.sh", "Mac SteamCMD installer did not resolve steamcmd.sh.")

        def fake_run(command, *args, **kwargs):
            if command[:2] == ["pgrep", "-if"]:
                return types.SimpleNamespace(stdout="", returncode=1)
            return original_run(command, *args, **kwargs)

        class FakePopen:
            def __init__(self, command, *args, **kwargs):
                launched_commands.append(command)

        progressor.subprocess.run = fake_run
        progressor.subprocess.Popen = FakePopen
        assert_true(progressor.rimworld_is_running() is False, "Mac RimWorld running check should be false for empty pgrep output.")
        progressor.open_folder(local_mods)
        assert_true(launched_commands == [["open", str(local_mods)]], "Mac folders open with open.")
        progressor.subprocess.run = original_run
        progressor.subprocess.Popen = original_popen
        check_apple_silicon(progressor, root)
        check_mac_app_menu(progressor)
        check_mac_self_update(progressor, root)
        print("macOS compatibility smoke passed")
        return 0
    finally:
        progressor.subprocess.Popen = original_popen
        progressor.subprocess.run = original_run
        progressor.is_apple_silicon = original_is_apple_silicon
        progressor.rosetta_installed = original_rosetta_installed
        progressor.urllib.request.urlopen = original_urlopen
        progressor.app_data_dir = original_app_data_dir
        progressor.sys.platform = original_platform
        os.environ.clear()
        os.environ.update(original_env)
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
