# Changelog

## Changes from Original

- Added [Progression Launcher v2.0.0RC1](native/GUIDE.md) with separate settings, config presets and save imports. The v1 launcher stays on v1.x.x. The new launcher checks for releases from v2.0.0 onward, including numbered release candidates.
- Restored compact lists with white text, placed missing mods above inactive mods, and kept Settings the same size across tabs. The status under Play Now identifies the current task. Closing during a protected operation now exits automatically when it finishes.
- In v2, Play Now skips missing mods without a prompt. Use the Missing list to subscribe or download them manually.
- V2 offers to copy settings, Homebrew packs, source choices, pins, disabled mods and config presets when it finds a v1 profile. Temporary list moves are optional.
- Mod details now displays animated GIFs even when named Preview.png. The side panels have vertical show and hide controls. Save turns dark gray when there are no changes.
- V2 can reuse the Python collection cache on first use. Otherwise it downloads the Progression lists from Steam and caches them for later launches. Fixed duplicate collection membership caused by following cross-links between Core, Content and Cosmetics.
- Matched the original list headings, status messages, import menu and update controls. Ctrl+Z still undoes list changes. Game / DLC filtering is optional under Advanced.
- Added the official Progression header artwork, original Steam and folder icons, per-list filters and a visible Reset to Progression button. You can open v1 and v2 side by side.
- Homebrew edits apply together when Settings closes. Reset to Progression appears only for moved mods. A subtle highlight tracks the pointer in all three lists.
- Settings keeps the tabs and footer in place. Mod Details shows dependency names with package IDs when available. Play Now uses a warmer green when the pack is ready.
- Manage Configs shows preset details in a table, adds a right-click menu and compares active settings with Ferny’s configs in the background. You can search and compare individual settings before applying changes.
- Improved SteamCMD detection and Windows path formatting. Local mods with different package IDs can share a published Workshop ID without blocking the library scan.

- Sped up startup, refresh, search, mod moves, undo and download updates. Kept PLAY NOW visible in narrow windows and stopped the library from shifting during refresh. Save now checks for changes on disk before writing your load order.

- Added an optional experimental fast subscription mode in Settings > Advanced. Parallel SteamCMD downloads can greatly increase download speed for large batches. Fast mode asks before restarting Steam once, backs up Workshop records, and supports resuming interrupted subscriptions.

- Removed the preset selection reminder from the Manage Configs popup.

- Manage Configs now defaults to a popup. The starting preset is called Current Configs. Right-click a preset to manage it or reconcile an inactive preset without switching.

- Manage Configs now opens in a collapsible side panel. Choose the popup in General settings if preferred. Reconciliation compares only shared settings, and personal presets work before the pack is installed.

- Manage Configs lists presets and compares live settings against Ferny's installed release. Reconcile individual differences at any time. Backups keeps the latest five snapshots across presets.

- Added a built-in Ferny’s Configs preset that follows the installed release and backs up edits before restoring defaults on Play Now.

- Save, switch and back up mod config presets. Review Ferny's updates by setting before launch, with conflicts kept on your version by default.

- Mac: the build now makes both an Apple Silicon (arm64) and an Intel (x86_64) version in one run, each as a .dmg plus the .zip and checksum the in-app updater uses, so older Intel Macs get their own download again.
- Label the Reset to Progression button with text, shortening it to Reset when space is tight.
- Scan large mod libraries faster by reading mod metadata concurrently while retaining cached metadata and folder ordering.
- Open the save picker while save headers load in the background and keep download queue actions responsive during staging-folder checks.
- Keep PLAY NOW visible at the minimum window width when pack updates are found, and avoid rebuilding the mod lists twice during a successful launch.
- Fix "Couldn't reach Steam" on first launch with the Linux build on Fedora, Arch, SteamOS, openSUSE and other non-Ubuntu distributions. The build couldn't find the system's list of trusted certificates, so every Steam and GitHub request failed. It now uses the distribution's own list, like the Mac build does.
- Download local mods with several SteamCMD processes at once (Settings > Advanced > Parallel SteamCMD downloads, default 4). Extra SteamCMD copies are set up once from Valve in the launcher's data folder, take batches from one queue and download into the same Mods folder. A copy that can't run hands its mods to the others. Progress now counts each mod as Steam's log reports it finished.
- SteamCMD downloads: the biggest mods go first, and a mod over 600 MB gets a SteamCMD of its own, requested enough times that SteamCMD's 5-minute wait doesn't cancel it at "quit". Before, a large mod such as Progression: Soundtrack (5 GB) held up the mods queued behind it, then was "retried" from scratch. A part-finished or previously downloaded mod goes back to the SteamCMD copy that knows it, which resumes it or fetches only what changed. A SteamCMD timeout no longer counts as a failure when Steam's log says the mod finished. The status line names the mod Steam is actually downloading.
- Add Stop downloads, shown at the top right while SteamCMD downloads. Downloads use staging, so stopping interrupts active downloads while completed mods are saved. Closing the launcher during downloads offers the same stop.
- Add Check local mods for updates (Settings > Advanced). It compares the mods in the local Mods folder with the Workshop, lists those with newer versions and downloads them with SteamCMD. Auto-update on launch now also reads the parallel-download copies' records.
- Launcher updates now come from this version's own GitHub releases (Cody-Spring/ProgressionLauncher) instead of the original's. Mac updates come from the same release as Windows, using the macOS zip attached beside the exe, so there's no separate macOS test release. Mac test releases are still read.
- Fix a freshly subscribed mod sometimes staying under Missing as "not subscribed". Right after a subscribe, Steam can fetch a subscription list from its servers that hasn't caught up yet and quietly drop the mod again, sometimes after it already downloaded. The launcher now notices this, shows a countdown on the mod's row and subscribes again after 10 seconds (asking Steam to download it straight away), then after 30 and 60 seconds if Steam drops it again. If Steam still won't keep it, it says to wait a minute and subscribe again, or restart Steam.
- Show and load your DLC before RimWorld has ever been started on the computer. Until RimWorld writes its first ModsConfig.xml, the launcher now counts the expansions installed in RimWorld's Data folder as active, like RimWorld does. Before, it listed only RimWorld, and Save or PLAY NOW could start the game with every DLC turned off.
- The first launch gets the current list of Progression mods from Steam instead of starting from an old list built into the launcher, so a new install no longer opens to hundreds of "updates found". While it loads (about 10 seconds), a notice with a spinner explains that only the mod list is fetched, not the mods, that this happens once, and that later launches start from the saved list. If Steam can't be reached, the notice says so and offers Try again.
- Speed up mod scans, especially for packs with long chains of DLC dependencies. Large load orders with conflicting rules sort faster, and Steam download progress updates do less disk and display work.
- Add Export list under the lists. It saves the Active list to a file, by default in the launcher's own Mod lists folder (beside its settings), without touching ModsConfig.xml.
- Load list from save is now Import list..., with two choices: From save (the same save picker as before) and From export file, which loads a file from Export list through the same review window, so Active Mods then match it.
- Remove the Sort button. Save and PLAY NOW already sort the Active list.
- Stop downloading a second copy of a Progression mod you already have in the Mods folder under its own folder name (a hand-placed copy or one from another mod manager). The launcher now matches it by package ID, uses it, and no longer subscribes to it or downloads it with SteamCMD.
- Catch the same mod sitting in the local Mods folder more than once, which RimWorld can't load reliably. The scan names the copies, and PLAY NOW offers to move the extras to the launcher's backup folder. Two hand-placed copies no longer stop the scan with an error.
- PLAY NOW's "Always Enabled mod(s) are missing" error now names each mod, says whether you moved it to Active or pinned it, and why RimWorld can't load it.
- Mac: the app menu's About and Settings… (Cmd+,) items work, Cmd+Q quits the same way as closing the window (settings are saved, running Steam work is asked about), Cmd+W closes the front dialog (and minimizes the main window), and Cmd+M minimizes.
- Mac: builds now come as a .dmg with an Applications shortcut to drag the app into.
- Mac: "Update & restart" installs launcher updates in place, like on Windows. The new version is checked against its published checksum, and if it fails to start the previous version is put back. A launcher running from Downloads (macOS's temporary copy) or a read-only folder still offers "Download update" and says why.
- Make Apple Silicon (arm64) the main Mac build. It builds on every push and the build fails if the app isn't arm64; the Intel Mac app now builds only when started by hand. Mac zips are named after the launcher's real version.
- On Apple Silicon Macs, SteamCMD (which is Intel-only) now says plainly that it needs Rosetta and how to install it, instead of failing. Subscribe on Steam needs no Rosetta.
- If RimWorld's Steam library can't be loaded by the Mac launcher's chip, Subscribe and Unsubscribe say so plainly instead of "Steam's helper stopped".
- An Intel Mac launcher running on an Apple Silicon Mac points to the arm64 build, and its update check now offers the arm64 version.
- Fix the Mac launcher thinking RimWorld was still running while its own Steam helper ran.
- Fix "Couldn't reach Steam to check for updates" (CERTIFICATE_VERIFY_FAILED) on Mac. The Mac launcher now uses macOS's own list of trusted certificates, so pack update checks, launcher update checks and Install SteamCMD reach Steam and GitHub again.
- Rework Load list from save. It opens the launcher's own save picker: saves newest first, with when you last played, the RimWorld version, how many mods each used, a "Matches your list" or "12 differences" badge, a search box, and Browse for saves elsewhere. The changes then show in one review window with a summary, full lists you can fold, a checkbox on every mod, the Steam subscriptions in the same list, Search Workshop for mods it can't find, a Keep my pins and disables box, a DLC settings button, and a warning when the save is from another RimWorld version. A save that already matches just says so in the status line.
- Stop the launcher rescanning the mod folders every few seconds when a Workshop or Mods folder was picked with Browse (forward slashes) or typed with a trailing slash. The folder watch and the scan now spell folder paths the same way, and Browse saves them in the usual Windows form.
- Rework the pack update review. "Do all changes" is replaced by "Unsubscribe and Delete removed", "Subscribe to added" and "Download added locally" buttons that show only when there is something to do (with a count, a progress bar and a Stop button while they run). Removed mods get a Disable button that keeps the files and just moves the mod to Inactive. Mods with nothing to do fold into one line, every mod is listed (no 40-row cap), long lists get a search box, the pack name is no longer repeated on every row, clicking a mod name shows it in the launcher, bulk removal uses the usual removal prompt, and the window remembers its size.
- Keep spinning until Steam finishes downloading. After Subscribe or Re-subscribe, the launcher follows Steam's own Workshop logs and download folder (on any Steam library drive, on Windows, macOS and Linux), shows "Downloading · 45%" on each mod and the overall progress at the bottom, waits out Steam's own pauses ("Steam paused it, retrying at 4:29 PM"), and only stops when the mods are in place, Steam reports an error (in plain words, such as a file path too long for Windows), Steam closes, or Steam makes no progress for 3 minutes. Re-subscribe keeps Steam's download request open a little longer so Steam doesn't suspend it.
- Unsubscribe and Delete no longer leaves mods that need a re-subscribe. It confirms with Steam that the unsubscribe took (retrying once), and only deletes a Workshop copy after Steam's install record has dropped the mod, instead of after a fixed 20 seconds. Slow removals carry on in the background, marked "Removing · Waiting for Steam to finish", and the empty-folder sweep leaves folders Steam still has on record alone.
- Queue Steam and SteamCMD actions. Clicking Subscribe, Unsubscribe and Delete, Re-subscribe or Download Local Copy while one runs adds it to a queue; same-kind clicks run as one batch, the latest choice for a mod wins, queued mods are marked (right-click > Remove from queue), the lists refresh once at the end, and failures come in one summary. Unsubscribe and Delete gets a Don't ask again box, with Ask before Unsubscribe and Delete in Settings.
- Find Steam on any drive (for example E:\Steam) through the Windows registry, and prefer the library RimWorld is installed in. A saved Local Mods folder that no longer exists now falls back to RimWorld's Mods folder beside the Workshop folder, and Download Local Copy says to check Settings instead of failing with "Access is denied".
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

## 0.5.0

- Show launcher update download progress in the banner.
- Restore the previous Windows launcher if an update exits before opening its main window.

## 0.4.9

- Show a banner when a newer launcher build is available.
- Update and restart from the banner on Windows. Mac and Linux get a download link.

## 0.4.8

- Open Activity automatically for downloads and show the current mod, completed count, and updates during long waits.
- Keep SteamCMD in the background on Windows.
- Speed up Play Now by checking fewer items, grouping downloads, and skipping redundant file work.

## 0.4.7

- Respect Load Them Last's mod order before launch to avoid an unnecessary RimWorld restart.

## 0.4.6

- Use known replacements for retired Workshop mods automatically.
- Let players skip unavailable mods and continue, with undo available.
- Remove the duplicate pack scan button from Advanced options.

## 0.4.5

- Refresh the interface with active/inactive mod lists, clearer filters, and mod details.
- Add DLC filters that skip affected mods and their dependencies.
- Add undo for manual mod changes and activity logs that survive restarts.
- Recognize Aspen content included in ReGrowth 2 and explain unavailable Workshop downloads.
- Add experimental Linux support and improve macOS compatibility.

## 0.4.4

- Add support for custom local mods, including pins and frozen profiles.
- Fix launch buttons sometimes ignoring pinned mods.
- Fix stale local mods being mistaken for updated Steam copies, and avoid unnecessary downloads.
- Add optional texture optimization, keeping original PNGs intact.
