# Progression Launcher

Windows, macOS and Linux helper for launching the Progression RimWorld modpack.

[**Download Progression Launcher v0.5.0 for Windows**](https://github.com/Sebo2203/ProgressionLauncher/releases/download/v0.5.0/ProgressionLauncher-v0.5.0.exe)

[**Download for macOS (Apple Silicon or Intel, test builds)**](https://github.com/Sebo2203/ProgressionLauncher/releases/tag/v0.5.0-macos-test)

[**Download for Linux x86_64 (experimental)**](https://github.com/Sebo2203/ProgressionLauncher/releases/tag/v0.5.0-linux-test)

The [download page](https://sebo2203.github.io/ProgressionLauncher/) lists all three platforms. Mac and Linux packages are built and checked on native GitHub runners before publication. See [MAC_TESTER.md](MAC_TESTER.md) and [LINUX_TESTER.md](LINUX_TESTER.md) for tester instructions.

Progression Launcher fetches Progression's live Steam Workshop collections, compares them against your Steam Workshop folder and RimWorld local `Mods` folder, downloads missing items through SteamCMD, writes a backed-up `ModsConfig.xml`, and launches RimWorld through Steam.

The next local candidate resolves seven retired Workshop uploads to corresponding editions curated in the pack or re-uploaded by their author. Once a mod's package ID is known, the launcher can also reuse a matching, loadable item from the current pack without another manual mapping. New identities cannot be inferred from a title or a missing Steam page. Unidentified unavailable entries open a review with `Cancel setup` and `Skip listed mods and continue`; skipping is saved, logged by name/ID, and undoable. A 1.6 supported-version tag alone does not reject a replacement on 1.7.

## Requirements

- Windows 10/11 x64, macOS (Intel or Apple Silicon), or Linux x86_64
- RimWorld installed through Steam
- An internet connection
- [SteamCMD](https://developer.valvesoftware.com/wiki/SteamCMD)

SteamCMD is required for downloading mods that the Steam client has not made loadable. If it is missing when a SteamCMD operation begins, Progression Launcher downloads the matching official Windows, macOS or Linux package directly from Valve and configures it automatically. You can also install it ahead of time with `Settings` > `File Locations` > `Install SteamCMD`.

Windows is verified locally. Mac and Linux builds have automated platform checks; real game-launch testing is still needed before those platforms can be considered stable. Linux support remains experimental. SteamOS uses the Linux build in desktop mode; controller and gaming-mode integration have not been tested.

You can also install SteamCMD manually:

1. Download Valve's official Windows [`steamcmd.zip`](https://steamcdn-a.akamaihd.net/client/installer/steamcmd.zip), macOS [`steamcmd_osx.tar.gz`](https://steamcdn-a.akamaihd.net/client/installer/steamcmd_osx.tar.gz), or Linux [`steamcmd_linux.tar.gz`](https://steamcdn-a.akamaihd.net/client/installer/steamcmd_linux.tar.gz).
2. Extract it into a permanent folder such as `C:\SteamCMD` on Windows or `~/SteamCMD` on macOS.
3. Press `Auto Detect Paths`, or use the SteamCMD `Browse` button and select the extracted `steamcmd.exe` or `steamcmd.sh`.

The displayed SteamCMD path should be a complete path such as:

```text
C:\SteamCMD\steamcmd.exe
~/SteamCMD/steamcmd.sh
```

Progression Launcher does not bundle or redistribute SteamCMD. The one-click installer downloads the current package directly from Valve so Valve remains the source of the executable and can provide its current version.

## Run

For players, the intended flow is:

1. Open Progression Launcher.
2. Press `PLAY NOW`.
3. Wait for RimWorld to launch.

Only one Progression Launcher window or version can run at a time. A newer launcher also detects older packaged releases that predate this guard and asks the player to close them before continuing. Old executable files may remain on disk safely; they are not deleted automatically.

Double-click:

```bat
run_progressor.bat
```

On macOS, Linux or from source, run:

```sh
python progressor.py
```

Packaged builds include Pillow for smooth, background-loaded mod previews. For the same preview quality when running from source, use `python -m pip install Pillow`. Tk alone also supports basic PNG previews.

Linux source installs also need Tk (`python3-tk` on Debian/Ubuntu). SteamCMD requires the distribution's 32-bit runtime libraries, commonly `lib32gcc-s1` and `lib32stdc++6` on Debian/Ubuntu. The launcher installs SteamCMD in your user data folder; it does not install system packages or require root. Linux folder actions use `xdg-open`. Steam libraries, XDG paths and common Flatpak Steam locations are detected, but sandbox permissions can still require manual paths.

## Player Flow

`PLAY NOW` runs the full setup:

- scans Progression's current Workshop collections
- checks whether mods are loadable from Steam Workshop or the local `Mods` folder
- downloads missing or non-loadable items through SteamCMD into local `Mods`
- leaves extra installed mods disabled
- keeps user-selected `Always Enabled` mods active, including named local addons
- activates and sorts using RimWorld-style dependency, `loadAfter`, and `loadBefore` rules
- launches RimWorld through Steam

`Settings` has four tabs: `General` (update check, PLAY NOW, layout and activity), `File Locations` (game, Workshop, Mods, SteamCMD and ModsConfig.xml paths), `Homebrew Packs`, and `Advanced` (auto-enable after download, auto-update on launch, Exclude Cosmetics and Skip DLC). The launcher's version is at the bottom of `Settings`.

The line under PLAY NOW shows the pack status, for example `Progression pack fully installed!` or `3 mods from the Progression pack are missing, 2 are inactive, and 5 additional mods are Active.` Missing mods are not installed; inactive ones are installed but turned off. Hover it for the full breakdown. When Progression mods are missing, PLAY NOW asks whether to subscribe on Steam, download a local copy with SteamCMD, or launch anyway. Tick `Don't ask again` to keep that choice, and change it later under `Settings` > `General` > `When mods are missing`.

`Look for Progression updates` checks Steam for changes to Progression without touching your mod lists. When something changed, a review lists each removed and added mod. Use `Subscribe` or `Download to Local` on added mods and `Unsubscribe and Delete` on removed ones; each shows a spinner while it works and a tick when done. `Unsubscribe and Delete` lets Steam remove its own copy of the mod and only deletes the files itself if Steam hasn't after 20 seconds; the activity log says which happened. If Steam lists a subscribed mod as installed but its folder has no files, the lists mark it with a coral refresh arrow; right-click it and choose `Re-subscribe on Steam` to have Steam download it again. `Apply all changes` does all of them (keeping mods you pinned) and then applies the update. `Apply update` switches your lists to the new pack; `Not now` keeps your current lists and load order, so a save in progress is unaffected, and the gold button stays until you come back to it. The review also has the `Check for updates when the launcher opens` setting. Your homebrew packs are checked at the same time, and their changes are listed in their own section under each pack's name, with the same buttons.

## Homebrew packs

`Settings` > `Homebrew Packs` links Steam Workshop collections to make Progression your own. Paste a collection's link (or just its number), pick how to use it, and click `Link collection`:

- `Replace Progression`: load this collection instead of Progression. Link more than one to combine them.
- `Add to Progression`: load its mods on top of Progression.
- `Remove from Progression`: take every mod it lists out of your lists.

Collections inside a collection are followed one level deep. Each linked pack can be turned off without unlinking it, switched to another mode, opened on Steam, or unlinked. Changes apply to your lists straight away. If a change adds mods you don't have, or drops installed mods, the same review as a Progression update opens so you can subscribe, download or delete them. In the mod lists, mods from a homebrew pack have a purple star ("Homebrew · pack name") and mods a Remove pack took out have a purple minus ("Removed by pack name"). The details panel names the pack. With homebrew packs on, the status under PLAY NOW talks about "your pack" instead of Progression. Linked packs are saved in `homebrew_packs.json` beside the launcher's settings.

Under `Skip DLC`, check any DLC you want to leave out: Royalty, Ideology, Biotech, Anomaly, or Odyssey. The launcher remembers your choices and excludes those DLCs, mods that require them, and mods that depend on an excluded mod. Excluded mods appear as `DLC excluded` in the table. Saved pins return when you clear the filter.

Known and previously read DLC requirements are skipped before downloading. A mod whose requirements are not known yet may need to download first, then is checked again before activation. The launcher also includes corrections for ten Anomaly and Odyssey mods with missing declarations.

The mod library shows the next launch's active load order beside inactive and missing mods. Missing Mods only appears when something from Progression is missing, with `Subscribe on Steam` and `Download Local Copy` buttons. Select a mod to inspect its status, package ID, requirements, and folder. Double-click or drag a mod to move it between Active and Inactive. Moves are soft: `Reset to Progression`, beside Active Mods, puts moved mods back. Right-click a Progression mod and choose `Disable` to keep it off even after a reset (it shows "Included, but disabled"), or right-click any other mod and choose `Pin to always include` to keep it loading after a reset. `Save` writes ModsConfig.xml without launching. PLAY NOW is green when Progression is fully installed, blue when you have changes on top of it, and yellow when mods are missing. `Sort` sorts the Active list again by dependencies and load rules; `Save` writes the new order. `Load list from save` opens RimWorld's Saves folder; pick a save and Active Mods then hold exactly the mods it was played with (matched by package ID), and everything else moves to Inactive. It shows what will change first, offers to subscribe to mods the save used that you don't have, and notes DLC differences. These are soft moves, so Ctrl+Z or `Reset to Progression` puts your list back. The load order is still sorted by the launcher. The active list stays in dependency order; click the Mod name heading in the inactive list to reverse its alphabetical order.

`Ctrl+Z` (`Command+Z` on Mac) undoes your last manual move, pin, disable or reset action. A multi-mod change is undone together. Undo history survives restarts and preserves unrelated choices. It restores your saved overrides; `Save` writes the resulting load order. DLC and Cosmetics filters still apply.

`Settings` > `Show activity` records each changed mod's name, ID and previous/new state, plus settings changes and operations such as scans, downloads and launches. Recent activity is restored when the launcher reopens. Logs and the last 500 manual mod actions are saved locally under the launcher's data folder in `activity/`; routine search and selection changes are omitted. Undo does not reverse downloads, game launches or applied game configuration.

Search all three lists by name, Workshop ID or package ID. Ctrl+F (Command+F on Mac) focuses the search field. Escape clears the query. Each list has its own status filter buttons above it, with counts; they narrow only that list, and you can combine them. If there are no exact matches within those filters, the lists show approximate results. `Clear filters` restores the full library. Home, End, Page Up and Page Down navigate the focused list. The details panel starts collapsed and opens when you click a mod. Click the slim handle beside it to hide it; it then stays closed until you click the handle again.

The refresh button at the top right rescans your mod folders. The launcher also watches the Workshop and Mods folders and refreshes the lists when a mod folder appears or disappears, for example when Steam finishes a download or you copy a mod in yourself.

## What is new in v0.5.0

- The update banner shows how much of the launcher update has downloaded.
- On Windows, the updater restores the previous build if the new version exits before its main window opens.

See [CHANGELOG.md](CHANGELOG.md) for release history.

## Paths

The app auto-detects Steam libraries, RimWorld's local `Mods` folder, SteamCMD, and RimWorld's `ModsConfig.xml` on startup. You can still edit every path manually under `Settings` > `File Locations`.

Typical Steam Workshop folder:

```text
C:\Program Files (x86)\Steam\steamapps\workshop\content\294100
~/Library/Application Support/Steam/steamapps/workshop/content/294100
```

Typical RimWorld local `Mods` folder:

```text
C:\Program Files (x86)\Steam\steamapps\common\RimWorld\Mods
~/Library/Application Support/Steam/steamapps/common/RimWorld/RimWorldMac.app/Mods
```

Typical RimWorld `ModsConfig.xml` path:

```text
%USERPROFILE%\AppData\LocalLow\Ludeon Studios\RimWorld by Ludeon Studios\Config\ModsConfig.xml
~/Library/Application Support/RimWorld/Config/ModsConfig.xml
```

## Buttons

- `PLAY NOW`: brings Progression up to date, writes `ModsConfig.xml` and launches RimWorld through Steam.
- `Look for Progression updates`: checks Progression (and your homebrew packs) for changes and opens the review.
- `Settings`: General, File Locations, Homebrew Packs and Advanced.
- Refresh (the circular arrow at the top right): rescans your mod folders.
- `Reset to Progression` (beside Active Mods): puts moved mods back where Progression has them.
- `Subscribe on Steam` and `Download Local Copy` (in Missing Mods): get missing mods through your Steam app or with SteamCMD.
- `Load list from save`, `Sort` and `Save` (under the lists): load a save's mod list, sort the Active list again, or write `ModsConfig.xml` without launching.
- Right-click a mod for Make active / Make inactive, Disable or Pin to always include, Subscribe / Unsubscribe and Delete, Re-subscribe on Steam, Open in Steam and Open mod folder.
- `Install SteamCMD` and `Auto Detect Paths` (in `Settings` > `File Locations`).

## SteamCMD Note

SteamCMD mode is supported by making SteamCMD download directly into RimWorld's local `Mods` folder through a junction on Windows or a symlink on macOS/Linux:

```text
<SteamCMD>\steamapps\workshop\content\294100
<SteamCMD>/steamapps/workshop/content/294100
```

to RimWorld's local `Mods` folder. If that SteamCMD content folder already contains old downloads, Progression Launcher moves numeric mod folders into local `Mods` and backs up any remaining folder before creating the redirect.

Steam-subscribed Workshop mods are left to Steam's own update system.

SteamCMD is normally detected from the configured `STEAMCMD` environment variable, the system `PATH`, the launcher folder, the launcher's app-data installation, and common standalone locations. On Windows it also checks Scoop and Chocolatey locations; on macOS it checks common Homebrew paths. Manually selected paths are stored as fully resolved absolute paths.

## Safety

`Write ModsConfig` creates a backup next to the original file before writing:

```text
ModsConfig.xml.progressor_backup_YYYYMMDD_HHMMSS
```

Progression Launcher does not delete extra mods. It simply leaves non-Progression extras out of `ModsConfig.xml` unless you mark them as always enabled.

## Distribution

To build a single-file Windows executable:

```bat
build_exe.bat
```

The built app appears at:

```text
dist\ProgressionLauncher-v0.5.0.exe
```

To build a macOS app bundle on a Mac:

```sh
./build_macos.sh
```

The built app appears at:

```text
dist/Progression Launcher.app
```

To run the local macOS compatibility smoke test from any development machine:

```sh
python tests/macos_compat_smoke.py
```

This simulates macOS path detection, SteamCMD extraction, SteamCMD symlink setup and folder actions. A real Mac is still required to build and launch the final `.app`.

To build the Linux x86_64 bundle on Linux:

```sh
bash build_linux.sh
```

The build creates `dist/ProgressionLauncher-Linux-v<version>-x86_64-test.tar.gz`. Extract the archive and run `ProgressionLauncher/ProgressionLauncher`. Build on Ubuntu 24.04 for the baseline used by the Linux workflow; other distributions still need validation.

Run all regression scripts with `python tests/run_smoke.py`. On headless Linux, use `xvfb-run -a python tests/run_smoke.py`. `tests/linux_compat_smoke.py` can also simulate Linux-specific behavior from Windows; that does not replace native testing. GitHub checks now target Windows, both Mac architectures and Linux.
