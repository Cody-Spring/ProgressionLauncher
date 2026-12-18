# Progression Launcher for macOS (test build)

There are two Mac downloads. Pick the one for your Mac (Apple menu > About This Mac: "Chip" means Apple Silicon, "Processor" means Intel):

- **Apple Silicon** (M1 and newer): `ProgressionLauncher-macOS-v<version>-arm64.dmg`
- **Intel** (older Macs): `ProgressionLauncher-macOS-v<version>-x86_64.dmg`

1. Open the **.dmg** and drag **Progression Launcher** onto the Applications shortcut. (Running it from Downloads makes macOS run a hidden read-only copy, and in-app updates won't install.)
2. The app is ad-hoc signed, not Apple-notarized. The first time, macOS blocks it: open System Settings > Privacy & Security, scroll down and click **Open Anyway**.

Please check path detection, PLAY NOW, Subscribe / Unsubscribe and Delete, and pinned local mods.

Also check the active/inactive lists, Skip DLC options, Cmd+Z undo, Cmd+, (Settings), Cmd+W (closes dialogs) and Cmd+Q. Tell us if the small icons look blurry next to the text. Manual mod changes and activity logs should remain available after restarting.

On an Apple Silicon Mac, please also run this in Terminal and send the output (it tells us which chips RimWorld's Steam library supports):

    find ~/Library/Application\ Support/Steam/steamapps/common/RimWorld -name libsteam_api.dylib -exec file {} \;

Report your Mac model, macOS version, and any error from the launcher status panel.
