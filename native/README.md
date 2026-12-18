# Progression Launcher v2

This is the native Rust launcher. Slint and Skia render the desktop interface. [The player guide](GUIDE.md) covers migration, settings and controls. The classic Python launcher remains in [launcher/](../launcher/).

## Build locally

Use rustup, Python 3.11 or newer for packaging, and a native compiler for the host. [rust-toolchain.toml](rust-toolchain.toml) pins Rust. Cargo uses the checked-in lockfile. The app runs without a Python interpreter or webview.

- Windows x64 needs the MSVC C++ build tools and Windows SDK. The Skia archive links the dynamic Visual C++ runtime.
- macOS needs the Xcode command line tools. Build on the intended architecture. The script checks the executable with `lipo`, signs the app ad hoc and preserves it in a ZIP. Public distribution with a Developer ID and notarization is a separate step.
- Linux x86_64 uses Ubuntu 24.04 as the build baseline. The [workflow](../.github/workflows/launcher-v2.yml) lists the required development packages.

Run from this directory.

```sh
python build.py --test
python build.py
python tests/steam_helper.py
```

The helper verifies the staged checksum and runs the packaged executable with a temporary Steam API stub. Release builds use live data under `ProgressionLauncherRust`. Only one v2 instance can use that profile at a time.

On Windows, `python build.py --desktop-test` runs the desktop suite with isolated game and profile directories. Install Pillow and psutil and use a desktop at 100% scale with space for a 1360 × 820 client. Screenshots go to `results/`. Run `python build.py` again afterward to restore the release binary in Cargo’s output directory.

## GitHub releases

[Build native launcher v2](../.github/workflows/launcher-v2.yml) runs on relevant pull requests and pushes to master, v2 tags, or manual dispatch. Each job tests the launcher and uploads the download with a matching `.sha256`. Local builds write these files under `dist/native/` at the repository root.

| Target | Release asset |
| --- | --- |
| Windows x64 | `ProgressionLauncher-v2.exe` |
| macOS Intel | `ProgressionLauncher-v2-macOS-x86_64.zip` |
| macOS Apple Silicon | `ProgressionLauncher-v2-macOS-arm64.zip` |
| Linux x86_64 | `ProgressionLauncher-v2-Linux-x86_64.zip` |

Extract the outer Actions artifacts once. Attach each listed file and its checksum to the v2 GitHub Release with their names unchanged. The workflow leaves publishing to the maintainer. For Cargo version `2.0.0-rc.1`, use the numbered tag `v2.0.0RC1` and mark it as a prerelease. The next candidate uses `v2.0.0RC2`. For the final release set Cargo and its lockfile to `2.0.0` and use `v2.0.0`.

Publish classic Windows and macOS files on a separate stable v1 release such as `v1.0.6`. The classic Linux test channel uses a prerelease such as `v1.0.6-linux-test`. The tags can point to the same commit. The [v1](../launcher/updater.py) and [v2](src/pack.rs) update clients select different tag formats and filenames.

Before distribution, check real Steam and SteamCMD operations, game launch, native file pickers, profiles and update replacement on each target OS. The offline tests simulate Steam and leave the player's library alone.

## Source layout

- `src/main.rs` starts the desktop app or the isolated Steam helper. `src/ui.rs` connects Slint and Skia to the window, keyboard and accessibility events.
- `src/scene.rs`, `src/dialogs/`, `src/state.rs` and `src/commands.rs` handle layout and interaction.
- `src/engine.rs` coordinates the scanner, library, pack updates, saves, config presets, downloads and migration. `src/upgrade.rs` verifies downloads before installation.
- `build.rs` prepares the header from `art/`. Launcher icons come from the shared `assets/` directory.
