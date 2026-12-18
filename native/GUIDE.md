# Progression Launcher v2.0.0RC1

On Windows, download and run `ProgressionLauncher-v2.exe`. Keep that filename for in-app updates. The interface and artwork are included. Windows needs the x64 Visual C++ runtime. On macOS, extract the ZIP for your processor and move Progression Launcher.app into Applications. On Linux, extract the ZIP and run `./ProgressionLauncher-v2`. You can run one copy of each edition side by side. Use only one launcher at a time to change game files, download mods or start RimWorld.

On first launch, keep **Progression collection cache** selected to reuse the Python launcher's saved Core, Content and Cosmetics lists offline. If you skip the cache or it is missing or invalid, v2 downloads the lists from Steam and saves them locally. If the download fails, choose **Retry**. Later launches use the saved list immediately. **Look for Progression updates** checks Steam without changing the list. A gold button means changes are ready to review.

The launcher checks GitHub for newer releases, including numbered release candidates such as v2.0.0RC2. A final release supersedes all candidates with the same version number. The v1 launcher only checks for v1.x.x updates.

## Before you play

1. Back up your RimWorld Config folder and any saves you plan to use. The two launchers share the game, installed mods, Workshop subscriptions and live mod settings.
2. If a v1 profile is found, select what to copy and choose **Import selected** or **Skip import**. Either choice dismisses the prompt for future launches. Settings and file locations, Homebrew packs, source preferences, pins, disabled mods and config presets for your Config folder are selected when available. Select temporary moves as well if you want to reproduce your current Active and Inactive lists. V2 keeps its own profile and leaves the v1 originals and live RimWorld settings alone. Existing v2 packs, overrides and presets take priority. Backup history stays in v1.
3. Open Settings → File locations. Check your local Mods folder, Workshop folder ending in 294100, and game Config directory. Steam is the default launch method. For standalone installations select the RimWorld executable.
4. Review the Active and Missing lists before saving. **Save** writes the active order to ModsConfig.xml and backs up the previous file if it changes. **Play Now** launches with the installed active mods. Missing mods stay listed and won’t trigger a prompt, subscription or download. Use the buttons above Missing to install them. Collection checks, optional local updates and config reviews still run.

Homebrew changes apply together when you close Settings. You can switch tabs while editing. If the final list changes, the launcher shows the combined additions and removals.

To transfer just a mod list later, use **Export list** in v1 and **Import list... → From export file** in v2. **From save** matches a RimWorld save. If no packs are linked yet, **Settings → Homebrew packs → Copy Homebrew packs from v1** can still copy your linked packs.

Use Ctrl or Command with F to search, Z to undo and S to save. Double-click or drag to move mods. Right-click for Steam actions or persistent overrides. **Reset to Progression** appears when you move mods away from the pack defaults. It restores Progression and enabled Homebrew packs while preserving pins, disabled mods and preferred copies.

Click the Steam or folder icon next to a mod with both copies installed to switch sources. The front icon shows the selected copy. Click the status icons above a list to filter it. Multiple statuses show either kind of mod. Local Mods and Dependency issues narrow the results further.

Click the narrow arrow beside the mod lists to hide or reopen Mod details. If you enable **Manage configs in a side panel**, a second arrow controls configs on the opposite side. Narrow windows show one panel at a time.

**Manage Configs** lists your presets and compares active settings with Ferny’s configs in the background. Right-click a preset or use its three-dot menu to rename, duplicate, compare, back up or delete it. Switching presets creates backups. Choosing Ferny’s Configs reapplies the supplied defaults at launch. Use **Save current configs as preset** to keep personal edits. **Reconcile** compares settings by file. Double-click a row or press Space to switch between **Mine** and **Ferny**. A row with multiple fields switches them together. Scroll through the details to review them before applying.

Settings → General lets you choose **More spacing between mods in lists**. The default uses compact rows. To include Game / DLC among the status filters, enable **Show Game / DLC filter** in Advanced. The status under Play Now shows the current operation.

The launcher looks for existing SteamCMD installations, including the one used by v1. When needed it downloads SteamCMD from Valve. Normal subscriptions use the signed-in Steam client. Fast subscriptions are experimental, disabled by default, and can restart Steam and change the Workshop manifest. Leave fast mode off for routine use. If interrupted, sign into the original account and use Settings → Advanced → Finish import. Never replace Steam’s live manifest while Steam is running.

## Switching back

In v1, review the list and active preset before launching again. Changes to the game files and Steam subscriptions remain in effect. Version 2 keeps its own activity, undo history, presets and download workers under ProgressionLauncherRust in your user data folder. Settings → File locations → Open launcher data opens it.

Linux x86_64 needs desktop graphics libraries and the SteamCMD runtime libraries. The macOS app is signed ad hoc and is not notarized. Windows has automated desktop coverage with test data. Live Steam, actual game startup and other operating systems still need release testing.
