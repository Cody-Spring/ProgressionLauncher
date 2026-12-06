This is a fork of Simper2203Forever's original ProgressionLauncher work. A full list of the initial changes of this fork are at the bottom of this page.

# Progression Launcher

Windows, macOS and Linux helper for launching the Progression RimWorld modpack.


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

`Settings` has four tabs: `General` (update check, PLAY NOW, layout and activity), `File Locations` (game, Workshop, Mods, SteamCMD and ModsConfig.xml paths), `Homebrew Packs`, and `Advanced` (auto-enable after download, auto-update on launch, Exclude Cosmetics, Skip DLC, parallel SteamCMD downloads and `Check local mods for updates`). The launcher's version is at the bottom of `Settings`.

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
- `Stop downloads` (top right, only while SteamCMD downloads): stops them; mods already downloaded are kept.
- `Check local mods for updates` (in `Settings` > `Advanced`): compares your local Mods folder with the Workshop and downloads newer versions.

## SteamCMD Note

SteamCMD mode is supported by making SteamCMD download directly into RimWorld's local `Mods` folder through a junction on Windows or a symlink on macOS/Linux:

```text
<SteamCMD>\steamapps\workshop\content\294100
<SteamCMD>/steamapps/workshop/content/294100
```

to RimWorld's local `Mods` folder. If that SteamCMD content folder already contains old downloads, Progression Launcher moves numeric mod folders into local `Mods` and backs up any remaining folder before creating the redirect.

Steam-subscribed Workshop mods are left to Steam's own update system.

### Parallel downloads

SteamCMD downloads one mod at a time, and for most mods Steam's per-mod overhead takes longer than the download itself. `Settings` > `Advanced` > `Parallel SteamCMD downloads` (default 4, up to 8) runs that many SteamCMD processes side by side, each taking the next batch of mods from one shared queue. The first is your configured SteamCMD. Each of the others is a separate SteamCMD install the launcher sets up once from Valve, in the launcher's data folder (`SteamCMD-workers`, about 160 MB each), so the processes never share SteamCMD's login, self-update or download records. Every copy downloads into the same local `Mods` folder through its own junction or symlink. Set it to 1 to download one mod at a time as before.

The biggest mods go first, so a long download runs alongside the others instead of holding up the end. A mod over 600 MB gets a SteamCMD process to itself. SteamCMD stops waiting for a single mod after about 5 minutes and cancels any download still running when it quits, so a large mod is requested several times in a row to keep SteamCMD waiting until it's done. A mod that one copy has a part-finished download or a download record of goes back to that copy, which resumes it or fetches only what changed. Idle copies take over another copy's small mods. A "Timeout downloading item" message from SteamCMD doesn't count as a failure when Steam's own log says the mod finished.

`Stop downloads` appears beside `Look for Progression updates` while SteamCMD runs. It starts no new SteamCMD and stops the running ones, waiting first for a mod that is being saved into `Mods`, so no mod is left half-replaced. Closing the launcher during downloads offers the same stop.

### Updating local mods

Steam doesn't update mods SteamCMD put in your local `Mods` folder. `Settings` > `Advanced` > `Check local mods for updates` compares each one with its Workshop page and offers to download the newer versions. A mod SteamCMD downloaded is compared using SteamCMD's download record, read from your SteamCMD and the parallel-download copies. A mod with no record (copied in some other way) counts as outdated only when all its files are older than its last Workshop update. If its files are newer, it is reported but left alone. `Auto-update on launch` runs a similar check every time you press `PLAY NOW`.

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


## Changes from Original

- Split the mod library into Active Mods, Inactive Mods and Missing Mods. Missing Mods sits under Inactive Mods and shrinks to fit.
- Mark each mod with a symbol: green check (in Progression), yellow caution (not in Progression), disabled, missing, or Game / DLC. Hover a symbol for its status.
- Show a Steam or folder icon beside each mod. Mods installed both ways show stacked icons; click to choose which copy loads.
- Double-click, Enter, Space or drag a mod to move it between Active and Inactive.
- Filter with symbol chips, collapse the details panel, download straight from the Missing Mods header, and see when the lists are not applied yet.
- Hide retired uploads and collection entries that Steam reports as deleted.
- Split the Workshop menu item into Open in Steam and Open in Web Browser.
- Move Play Frozen, Enable / pin and Disable into Advanced Options.
- Put Missing Mods above Inactive Mods and the details panel, now with the mod's preview image, on the right.
- Rename the header buttons to Set active list to Progression (clears all pins and disables) and Look for Progression updates.
- Clear the search with an x inside the search field.
- Label pack mods "In Progression" and others "Not in Progression".
- Check Progression for updates in the background at launch. The button shows a spinner, then "Progression updates found! Click to review".
- Subscribe or unsubscribe on Steam from the details panel or the right-click menu, using the Steam app you're signed in to.
- Add Settings: turn the startup Progression check on or off, and put the mod details panel on the left or right.
- Rename the filter chips to In Progression and Not in Progression.
- Show only the right-click actions that fit: Make active on inactive mods, Make inactive on active mods, Reset to Progression default only when you changed a mod, and nothing for RimWorld and its DLCs.
- Add Subscribe on Steam and Unsubscribe and Delete (or Delete for SteamCMD copies) to the right-click menu and the details panel.
- Show the pack status under the logo: Progression installed, extra mods added, mods turned off, or mods to download. Hover for the full breakdown. PLAY NOW looks as it did before.
- Move Advanced options, Show activity and Open logs into Settings. Advanced options open in their own window from Settings. Remove Download Missing from Advanced options.
- Remove the Mod library heading, the entries count, and the Show / Hide details button, so the lists get more room. Apply & sort and undo sit under the lists.
- Click the slim handle beside the details panel to hide or show it. It replaces the drag-to-resize divider.
- Hide Missing Mods when nothing is missing. When it shows, it has Subscribe on Steam and Download Local Copy buttons.
- When mods are missing, PLAY NOW asks whether to subscribe on Steam, download a local copy, or launch anyway. Tick "Don't ask again" to keep the choice; change it later in Settings.
- Restyle the launcher to match RimWorld's own menus: navy windows, slate buttons with thin grey edges and rounded corners, dark text fields that turn cyan while typing, thin gold scroll bars, RimWorld-style tick and cross check boxes, rounded panels behind the lists and details, and Arial text.
- Move the pack status under PLAY NOW and spell it out: "Progression pack fully installed!", or how many Progression mods are missing or inactive and how many additional mods are Active. Long messages wrap to a second line.
- Split Apply & sort into Save (writes ModsConfig.xml) and Sort (sorts the Active list again). Remove the Undo button; Ctrl+Z still undoes.
- Add a Refresh button at the top right, and refresh the lists automatically when a mod folder appears in or disappears from the Workshop or Mods folder.
- Start with MOD DETAILS collapsed. It opens when you click a mod, unless you closed it with the handle; the launcher remembers that choice.
- Put filter buttons above each list, with counts. They filter only the list they sit over, and show just the statuses that list has.
- Paint the Windows title bar navy to match the launcher (Windows 11; Windows 10 gets a dark title bar), including Settings and dialogs.
- Missing Mods lists only mods the next launch needs and doesn't have, so Subscribe on Steam and Download Local Copy always work when it shows. Pack mods you turned off or skip for DLC stay in Inactive Mods, marked Not installed.
- Review a Progression update one mod at a time: Subscribe or Download to Local for each added mod, Unsubscribe and Delete for each removed one, with a spinner while it works and a tick when it's done. Apply all changes does every one and then applies the update; Not now keeps your current lists and load order for a save in progress. The review also has the check-on-launch setting. Clicking Look for Progression updates opens the review instead of changing your lists.
- Moving a mod between Active and Inactive is now a soft change, separate from Disable. A Progression mod you move to Inactive shows "In Progression · Moved to Inactive"; an extra mod you move to Active shows "Not in Progression · Moved to Active". The new Reset to Progression button beside Active Mods puts moved mods back and keeps your pins and disables. Ctrl+Z undoes it.
- Right-click a Progression mod and pick Disable to keep it off even after a reset. It shows "Included, but disabled", and Enable turns it back on.
- Right-click a mod that isn't in Progression and pick Pin to always include, so it keeps loading after Reset to Progression. Unpin stops that.
- PLAY NOW is green when Progression is fully installed, blue when it is complete with your own changes on top (extra mods, or Progression mods moved to Inactive), and yellow when mods are missing. The status line under it uses the same colours.
- The version number moved from the header and the window title to the bottom of Settings.
- Active Mods now sits on the right, with Missing Mods and Inactive Mods on the left.
- Settings now has tabs: General, File Locations (all the path fields), Homebrew Packs and Advanced. It replaces the Show advanced options checkbox.
- Add Homebrew Packs: link Steam Workshop collections that replace Progression, add to it, or take mods out of it. Link as many as you like, turn each on or off, change its mode, or unlink it.
- Mark homebrew mods in the lists with a purple star, and mods a Remove pack took out with a purple minus. The details panel names the pack.
- Look for Progression updates also checks your homebrew packs. Their changes appear in the review in their own section under the pack's name, with the same per-mod buttons, and nothing changes until you apply.
- Unsubscribe and Delete now lets Steam remove its own copy of the mod, and only deletes the files itself if Steam hasn't after 20 seconds. Deleting first left Steam thinking the mod was still installed, so Steam rebuilt the mod's empty folders, which showed up in the lists as just a number. Empty leftover folders like that are no longer listed, and the launcher deletes any that Steam rebuilds in the next few minutes.
- Mark mods you're subscribed to whose Steam copy has no files with a coral refresh arrow ("Needs re-subscribe"). Steam still lists them as installed, so it won't download them again by itself. Right-click > Re-subscribe on Steam (also on the details panel, and used by Subscribe on Steam and PLAY NOW) unsubscribes, waits for Steam to let go of the old copy, subscribes again and asks Steam to download it now.
- Add Load list from save under the lists. Pick a RimWorld save, and Active Mods then hold the mods that save was played with; the rest move to Inactive. Mods the save used that you don't have can be subscribed on Steam and join Active Mods once downloaded. Ctrl+Z or Reset to Progression puts your list back.
- Remove Optimize Textures and the bundled todds encoder.
- Remove Frozen Profiles: Freeze Current Setup, Play Frozen, the profile list and the Frozen Profiles folder setting.
- Remove the Selected mods buttons from Advanced options (Enable / pin, Disable, Use pack default and Restore pack defaults). Right-click a mod and Reset to Progression cover the same choices.
- Remove Check Mod Updates. Auto-update on launch still updates SteamCMD copies before PLAY NOW.
- Remove code nothing used any more: the old quarantine tools, the state and pack filters the chips replaced, and the hidden undo-button state.
- Use the new Progression logo for the window and exe icon.
- Settings no longer creeps down and to the right each time you switch tabs.

Run all regression scripts with `python tests/run_smoke.py`. On headless Linux, use `xvfb-run -a python tests/run_smoke.py`. `tests/linux_compat_smoke.py` can also simulate Linux-specific behavior from Windows; that does not replace native testing. GitHub checks now target Windows, both Mac architectures and Linux.
