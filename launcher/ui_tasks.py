"""Busy overlay and worker threads, scanning, launcher updates, PLAY NOW and missing-mod prompts."""
from __future__ import annotations

import datetime as _dt
import os
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path
from tkinter import messagebox

from .config import APP_VERSION, STEAM_RUN_RIMWORLD
from .updater import (
    LauncherUpdate,
    check_for_update,
    mac_app_bundle,
    mac_update_blocker,
    stage_mac_update,
    stage_windows_update,
    start_mac_handoff,
    start_windows_handoff,
)
from .models import ScanResult, WorkshopItem
from .steam_paths import find_or_install_steamcmd, rimworld_is_running
from .system import launcher_machine, running_under_rosetta
from .workshop_api import fetch_remote_update_times, load_collection_cache
from .homebrew import annotate_homebrew, compose_pack, load_homebrew_packs, pack_changes
from .mod_state import append_activity_log
from .scanning import fetch_required_items, scan_with_required
from .steam_ugc import (
    STEAM_DOWNLOAD_WAIT_SECONDS,
    STEAM_RESULT_OK,
    rimworld_game_root_from_mods_path,
    steam_ugc_request,
)
from .steam_downloads import parse_steamcmd_update_times, resubscribe_steam_mods, steamcmd_acf_path
from .steamcmd import (
    SetupCancelled,
    UnavailableWorkshopItems,
    download_target_ids,
    move_duplicate_local_copies,
    reuse_current_workshop_copies,
    run_steamcmd_downloads,
    steamcmd_update_target_ids,
    workshop_outdated_ids,
)
from .mods_config import prepare_live_launch_config
from .sorting import get_or_build_sort_result
from .dialogs import MISSING_MOD_ACTIONS, MissingModsDialog, UnavailableModsDialog


class TasksMixin:
    def progress(self, message: str) -> None:
        try:
            line = append_activity_log(message)
        except OSError as exc:
            line = f"{_dt.datetime.now().strftime('%H:%M:%S')}  {message}\nActivity log could not be saved: {exc}\n"
        with self._activity_lock:
            self._activity_lines.append((line, message))
            if self._activity_scheduled:
                return
            self._activity_scheduled = True
        self.after(32, self.flush_activity)

    def flush_activity(self):
        with self._activity_lock:
            entries, self._activity_lines = self._activity_lines, []
            self._activity_scheduled = False
        if self._busy:
            for _, message in reversed(entries):
                if message.startswith(("SteamCMD: ", "Fetching ", "Scanning ", "Downloading ", "Launching ")):
                    self.busy_message.set(message.removeprefix("SteamCMD: "))
                    break
        follow = not self.log_visible or self.status.yview()[1] >= 0.999
        self.status.configure(state="normal")
        self.status.insert("end", "".join(line for line, _ in entries))
        lines = int(self.status.index("end-1c").split(".")[0])
        if lines > 1200:
            self.status.delete("1.0", f"{lines - 1000}.0")
        if follow:
            self.status.see("end")
        self.status.configure(state="disabled")

    def start_update_check(self) -> None:
        def worker() -> None:
            if running_under_rosetta():
                self.progress("This is the Intel build running on an Apple Silicon Mac. "
                              "The arm64 build from the Releases page runs natively and faster.")
            try:
                update = check_for_update(APP_VERSION, sys.platform, launcher_machine())
            except (OSError, ValueError, TypeError, AttributeError, KeyError):
                return  # An offline launcher remains usable.
            if update:
                try:
                    self.after(0, self.show_launcher_update, update)
                except (RuntimeError, tk.TclError):
                    pass  # The launcher closed while GitHub was responding.

        self.run_worker(worker)

    def can_install_launcher_update(self) -> bool:
        if not (self.launcher_update and self.launcher_update.checksum_available and getattr(sys, "frozen", False)):
            return False
        if sys.platform == "darwin":
            return not mac_update_blocker(mac_app_bundle(Path(sys.executable)))
        return sys.platform == "win32" and Path(sys.executable).suffix.lower() == ".exe"

    def show_launcher_update(self, update: LauncherUpdate) -> None:
        self.launcher_update = update
        self.update_label.set(f"Update available · v{update.version}")
        if sys.platform == "darwin" and getattr(sys, "frozen", False):
            blocker = mac_update_blocker(mac_app_bundle(Path(sys.executable)))
            if blocker:
                self.progress(f"Launcher v{update.version} must be downloaded by hand: {blocker}")
        self.update_button.configure(
            text="Update & restart" if self.can_install_launcher_update() else "Download update",
            state="disabled" if self._busy else "normal",
        )
        self.update_banner.grid()

    def choose_launcher_update(self) -> None:
        update = self.launcher_update
        if not update or self._busy:
            return
        if not self.can_install_launcher_update():
            webbrowser.open(update.download_url)
            return

        executable = Path(sys.executable)
        self.update_in_progress = True
        self.set_busy("Downloading launcher update…")
        self.update_label.set(f"Downloading launcher v{update.version}…")

        def report_download(received: int, total: int | None) -> None:
            mib = 1024 ** 2
            if total:
                detail = f"{min(100, received * 100 // total)}% · {received / mib:.1f} / {total / mib:.1f} MiB"
            else:
                detail = f"{received / mib:.1f} MiB received"
            self.after(0, self.update_label.set, f"Downloading launcher v{update.version} · {detail}")

        def worker() -> None:
            try:
                if sys.platform == "darwin":
                    staged, checksum = stage_mac_update(update, mac_app_bundle(executable), self.progress, report_download)
                else:
                    staged, checksum = stage_windows_update(update, executable, self.progress, report_download)
            except (OSError, ValueError, RuntimeError) as exc:
                self.after(0, self.launcher_update_failed, str(exc))
            else:
                self.after(0, self.finish_launcher_update, executable, staged, checksum)

        self.run_worker(worker)

    def launcher_update_failed(self, reason: str) -> None:
        self.update_in_progress = False
        self.clear_busy()
        update = self.launcher_update
        if update:
            self.show_launcher_update(update)
            if messagebox.askyesno(
                "Launcher update failed",
                f"{reason}\n\nOpen the release page to download the update manually?",
                parent=self,
            ):
                webbrowser.open(update.release_url)

    def finish_launcher_update(self, executable: Path, staged: Path, checksum: str) -> None:
        try:
            self.save_configured_paths()
            if sys.platform == "darwin":
                start_mac_handoff(mac_app_bundle(executable), staged)
            else:
                start_windows_handoff(executable, staged, checksum)
        except (OSError, ValueError, KeyError) as exc:
            shutil.rmtree(staged.parent.parent if sys.platform == "darwin" else staged.parent, ignore_errors=True)
            self.launcher_update_failed(str(exc))
            return
        self.destroy()

    def run_worker(self, target) -> None:
        threading.Thread(target=target, daemon=True).start()

    def set_busy(self, message: str) -> None:
        self._busy = True
        self.summary_label.grid_remove()
        self.operation_label.grid()
        self.pack_update_button.state(["disabled"])
        self.refresh_button.set_enabled(False)
        for button in (self.save_button, self.export_list_button, self.import_list_button):
            button.state(["disabled"])
        self.update_button.configure(state="disabled")
        self.update_reset_pack_button()
        self.subscribe_button.configure(state="disabled")
        self.missing_download_button.configure(state="disabled")
        self.missing_subscribe_button.configure(state="disabled")
        self.play_button.configure(state="disabled", text="WORKING…")
        self.play_button.start_indeterminate()
        self.busy_message.set(message)
        if getattr(self, "steam_runner_active", False) and self.current_result is not None:
            self.update_missing_download_button()
            self.update_subscribe_button()

    def update_busy_download_progress(self, completed: int, total: int) -> None:
        def apply() -> None:
            remaining = max(total - completed, 0)
            self.play_button.set_progress(completed, total)
            self.busy_message.set(f"{completed} of {total} mods complete - {remaining} remaining")
            self.play_button.configure(text=f"{completed}/{total} MODS")

        self.after(0, apply)

    def update_busy_check_progress(self, checked: int, total: int) -> None:
        def apply() -> None:
            remaining = max(total - checked, 0)
            self.play_button.set_progress(checked, total)
            self.busy_message.set(f"{checked} of {total} mods checked - {remaining} left")
            self.play_button.configure(text=f"{checked}/{total} CHECKED")

        self.after(0, apply)

    def clear_busy(self) -> None:
        self._busy = False
        self.operation_label.grid_remove()
        self.summary_label.grid()
        self.pack_update_button.state(["!disabled"])
        self.refresh_button.set_enabled(True)
        for button in (self.save_button, self.export_list_button, self.import_list_button):
            button.state(["!disabled"])
        if self.launcher_update:
            self.update_button.configure(state="normal")
        for checkbox in self.dlc_checkbuttons:
            checkbox.configure(state="normal")
        self.play_button.reset()
        self.busy_message.set("")
        self.play_button.configure(state="normal", text="PLAY NOW")
        self.update_reset_pack_button()
        if self.current_result is not None:
            self.update_missing_download_button()
            self.update_pending_badge()

        self.mod_selection_changed(self.selected_tree)
        if getattr(self, "steam_queue", None) and not self.steam_runner_active:
            self.after(0, self.start_steam_runner)  # Queued just as the last batch finished.

    def run_busy_worker(self, message: str, target) -> None:
        if getattr(self, "_busy", False):
            self.progress("Wait for the current launcher operation to finish.")
            return
        self.set_busy(message)
        self.progress(f"Action started: {message}")
        for checkbox in self.dlc_checkbuttons:
            checkbox.configure(state="disabled")

        def wrapped() -> None:
            try:
                target()
            finally:
                self.after(0, self.clear_busy)

        self.run_worker(wrapped)

    def scan_paths(self, progress) -> ScanResult:
        return self.scan_paths_with_required(fetch_required_items(progress), progress)

    def scan_paths_with_required(
        self,
        required: dict[str, WorkshopItem],
        progress,
    ) -> ScanResult:
        self.save_configured_paths()
        # Homebrew packs apply on top of whatever Progression list is passed in.
        packs = load_homebrew_packs()
        composed, removed = compose_pack(required, packs)
        result = scan_with_required(
            composed,
            Path(self.workshop_path.get()),
            Path(self.local_mods_path.get()),
            Path(self.mods_config_path.get()),
            progress,
            exclude_cosmetics=self.exclude_cosmetics.get(),
            excluded_dlcs=self.selected_excluded_dlcs(),
        )
        return annotate_homebrew(result, removed, packs)

    def apply_updates_before_launch(
        self,
        result: ScanResult,
        required_snapshot: dict[str, WorkshopItem],
    ) -> ScanResult:
        local_targets = [
            item_id for item_id in steamcmd_update_target_ids(result)
            if item_id not in result.disabled_ids or item_id in result.always_enabled_ids
        ]
        if not local_targets:
            self.progress("No enabled SteamCMD mods need an update check. Steam manages subscribed mods.")
            return result

        self.progress(
            f"Pre-launch update check: {len(local_targets)} enabled SteamCMD mod(s). "
            "Steam manages subscribed Workshop mods."
        )
        unavailable_ids: set[str] = set()
        remote_times = fetch_remote_update_times(
            local_targets,
            self.progress,
            progress_count=self.update_busy_check_progress,
            unavailable_out=unavailable_ids,
        )
        resolved_steamcmd = find_or_install_steamcmd(self.progress)
        self.after(0, lambda: self.steamcmd_path.set(str(resolved_steamcmd)))
        self.after(0, self.save_configured_paths)

        local_outdated, local_unknown = workshop_outdated_ids(
            local_targets,
            steamcmd_acf_path(resolved_steamcmd.parent),
            remote_times,
            refresh_untracked=True,
        )
        reused = reuse_current_workshop_copies(result, local_outdated, remote_times, self.progress)
        if reused:
            result = self.scan_paths_with_required(required_snapshot, self.progress)
            local_outdated = [item_id for item_id in local_outdated if item_id not in reused]

        if local_outdated:
            recorded_local_times = parse_steamcmd_update_times(resolved_steamcmd.parent)
            unverified = sum(item_id not in recorded_local_times for item_id in local_outdated)
            self.progress(f"SteamCMD refresh: {len(local_outdated) - unverified} known updates and {unverified} existing local mod(s) without a download record. These are not new pack additions.")
            self.after(0, self.show_activity)
            pending_downloads = download_target_ids(result)
            unchecked = [item_id for item_id in pending_downloads if item_id not in remote_times and item_id not in unavailable_ids]
            if unchecked:
                remote_times.update(fetch_remote_update_times(unchecked, self.progress, unavailable_out=unavailable_ids))
            targets = local_outdated
            if pending_downloads and all(item_id in remote_times for item_id in pending_downloads):
                targets = list(dict.fromkeys([*local_outdated, *pending_downloads]))
                self.progress(f"Downloading {len(local_outdated)} updates and {len(pending_downloads)} pending mods together.")
            try:
                run_steamcmd_downloads(
                    result,
                    self.progress,
                    targets=targets,
                    progress_count=self.update_busy_download_progress,
                    checked_update_times=remote_times,
                )
            except UnavailableWorkshopItems as exc:
                if set(exc.item_ids) & set(local_outdated):
                    raise
                if not self.review_unavailable_items(result, exc.item_ids):
                    raise SetupCancelled("Setup cancelled before changing the game configuration or launching.")
            result = self.scan_paths_with_required(required_snapshot, self.progress)
        if local_unknown:
            self.progress(f"{len(local_unknown)} installed SteamCMD mod(s) could not be version-compared.")
        if not local_outdated and not local_unknown:
            self.progress("Pre-launch update check found no updates.")
        return result

    def review_unavailable_items(self, result: ScanResult, item_ids: list[str]) -> bool:
        done = threading.Event()
        decision = {"accepted": False}
        def ask():
            try:
                self.current_result = result
                self.render_result(result)
                rows = []
                for item_id in item_ids:
                    name = self.mod_change_name(item_id)
                    rows.append((name if name != item_id else "Unidentified Workshop item", item_id))
                dialog = UnavailableModsDialog(self, rows)
                self.wait_window(dialog)
                if dialog.result:
                    decision["accepted"] = self.change_mod_overrides(set(item_ids), "disabled", "Skip unavailable mods", allow_busy=True)
                else:
                    self.progress("Unavailable-mod review cancelled; saved mod choices were unchanged.")
            finally:
                done.set()
        self.after(0, ask)
        done.wait()
        return decision["accepted"]

    def download_with_unavailable_review(self, result: ScanResult, required_snapshot) -> ScanResult:
        self.after(0, self.show_activity)
        while True:
            try:
                run_steamcmd_downloads(result, self.progress, progress_count=self.update_busy_download_progress)
            except UnavailableWorkshopItems as exc:
                self.progress(f"Review needed: Steam cannot supply {len(exc.item_ids)} collection entry/entries.")
                if not self.review_unavailable_items(result, exc.item_ids):
                    raise SetupCancelled("Setup cancelled before changing the game configuration or launching.")
                result = self.scan_paths_with_required(required_snapshot, self.progress)
                remaining = download_target_ids(result)
                if any(item in remaining for item in exc.item_ids):
                    raise RuntimeError("Skipped items are still download targets. Scan again before continuing.")
                if not remaining: return result
            else:
                self.progress("Download complete. Rechecking local folders against the same pack snapshot...")
                return self.scan_paths_with_required(required_snapshot, self.progress)

    def ask_duplicate_cleanup(self, result: ScanResult) -> bool:
        """From a worker: ask before moving extra local copies of a mod out of the Mods folder."""
        done = threading.Event()
        answer = {"move": False}
        lines = [f"• {kept.name}: also in {', '.join(extra.name for extra in extras)}"
                 for kept, extras in result.duplicate_local_copies.values()]

        def ask() -> None:
            try:
                answer["move"] = messagebox.askyesno(
                    "Duplicate mod copies",
                    "These mods are in your local Mods folder more than once, so RimWorld may load the wrong copy "
                    "or skip one with a duplicate package ID error:\n\n" + "\n".join(lines[:12])
                    + (f"\n…and {len(lines) - 12} more" if len(lines) > 12 else "")
                    + "\n\nMove the extra copies to the launcher's backup folder? Nothing is deleted.",
                    parent=self,
                )
            finally:
                done.set()

        self.after(0, ask)
        done.wait()
        return answer["move"]

    def ask_missing_mods_action(self, result: ScanResult, item_ids: list[str]) -> str | None:
        """From a worker: ask how to get missing mods. Returns subscribe, download, ignore, or None to cancel."""
        done = threading.Event()
        decision: dict[str, str | None] = {"action": None}

        def ask() -> None:
            try:
                self.current_result = result
                self.render_result(result)
                decision["action"] = self.prompt_missing_mods(item_ids)
            finally:
                done.set()

        self.after(0, ask)
        done.wait()
        return decision["action"]

    def prompt_missing_mods(self, item_ids: list[str]) -> str | None:
        dialog = MissingModsDialog(self, [self.mod_change_name(item_id) for item_id in item_ids])
        self.wait_window(dialog)
        if dialog.result and dialog.dont_ask.get():
            self.missing_mods_action.set(dialog.result)
            self.save_configured_paths()
            self.progress(f"Play Now won't ask about missing mods again. It will {MISSING_MOD_ACTIONS[dialog.result].lower()}. Change this in Settings.")
        return dialog.result

    def subscribe_missing_before_launch(self, result: ScanResult, required_snapshot, workshop: Path, game_root: Path) -> ScanResult:
        """Subscribe to the missing mods through Steam and wait for Steam to download them."""
        missing = set(result.missing_ids)
        broken = [item_id for item_id in download_target_ids(result)
                  if item_id in missing and item_id in result.broken_subscription_ids]
        targets = [item_id for item_id in download_target_ids(result)
                   if item_id in missing and item_id.isdigit() and not (workshop / item_id).is_dir() and item_id not in broken]
        fixed: list[str] = []
        if broken:
            # Steam has these but left their folders empty: re-subscribe so it downloads them again.
            fixed, failures, _account = resubscribe_steam_mods(game_root, broken, workshop, self.progress, self.mod_change_name)
            for item_id, reason in failures.items():
                self.progress(f"{self.mod_change_name(item_id)} ({item_id}): {reason}.")
        if targets or fixed:
            report = steam_ugc_request(game_root, "subscribe", targets) if targets else {}
            results = report.get("results", {})
            subscribed = [item_id for item_id in targets if results.get(item_id, {}).get("result") == STEAM_RESULT_OK]
            account = f" as {report['user']}" if report.get("user") else ""
            for item_id in subscribed:
                self.progress(f"Subscribed to {self.mod_change_name(item_id)} ({item_id}) on Steam{account}.")
            for item_id in set(targets) - set(subscribed):
                entry = results.get(item_id, {})
                self.progress(f"Steam could not subscribe to {self.mod_change_name(item_id)} ({item_id}): {entry.get('error') or 'Steam result ' + str(entry.get('result', 0))}.")
            subscribed += fixed
            deadline = time.monotonic() + STEAM_DOWNLOAD_WAIT_SECONDS
            while subscribed:
                arrived = sum((workshop / item_id / "About" / "About.xml").is_file() for item_id in subscribed)
                self.update_busy_download_progress(arrived, len(subscribed))
                if arrived == len(subscribed) or time.monotonic() > deadline:
                    break
                time.sleep(2)
            result = self.scan_paths_with_required(required_snapshot, self.progress)
        remaining = download_target_ids(result)
        if remaining:
            count = f"{len(remaining)} mod{'s' if len(remaining) != 1 else ''}"
            raise RuntimeError(
                f"{count} still aren't ready, so RimWorld wasn't started. Steam may still be downloading. "
                "Press PLAY NOW again in a minute, or use Download Local Copy in Missing Mods."
            )
        return result

    def play_now(self) -> None:
        auto_update = self.auto_update_on_launch.get()
        missing_action = self.missing_mods_action.get()
        workshop = Path(self.workshop_path.get())
        game_root = rimworld_game_root_from_mods_path(Path(self.local_mods_path.get()))

        def worker() -> None:
            old_env = os.environ.get("STEAMCMD")
            try:
                if rimworld_is_running():
                    self.after(0, lambda: messagebox.showinfo("Close RimWorld",
                               "Close RimWorld before restoring the live profile or starting another session."))
                    return
                self.auto_detect_invalid_paths()
                steamcmd = self.steamcmd_path.get().strip()
                if steamcmd:
                    os.environ["STEAMCMD"] = steamcmd

                self.progress("Play Now started.")
                required_snapshot = fetch_required_items(self.progress, refresh_titles=False)
                result = self.scan_paths_with_required(required_snapshot, self.progress)
                if auto_update:
                    result = self.apply_updates_before_launch(result, required_snapshot)

                pending_downloads = download_target_ids(result)
                launch_without = False
                if pending_downloads:
                    action = missing_action if missing_action in {"subscribe", "download", "ignore"} else None
                    if action is None:
                        self.progress(f"{len(pending_downloads)} Progression mods are missing. Asking what to do...")
                        action = self.ask_missing_mods_action(result, pending_downloads)
                    if action is None:
                        raise SetupCancelled("Play Now cancelled. Nothing was changed.")
                    if action == "subscribe":
                        self.progress(f"Subscribing to {len(pending_downloads)} missing mods on Steam before launch...")
                        result = self.subscribe_missing_before_launch(result, required_snapshot, workshop, game_root)
                    elif action == "download":
                        self.progress(f"{len(pending_downloads)} mods need SteamCMD local download. Downloading...")
                        result = self.download_with_unavailable_review(result, required_snapshot)
                    else:
                        launch_without = True
                        self.progress(f"Launching without {len(pending_downloads)} missing mods, as chosen.")

                if result.duplicate_local_copies and self.ask_duplicate_cleanup(result):
                    move_duplicate_local_copies(result, self.progress)
                    result = self.scan_paths_with_required(required_snapshot, self.progress)

                if result.missing_ids and not launch_without:
                    self.current_result = result
                    self.after(0, lambda: self.render_result(result))
                    raise RuntimeError(f"Cannot launch yet: {len(result.missing_ids)} required mods are still missing.")

                if result.unregistered_ids and not launch_without:
                    self.current_result = result
                    self.after(0, lambda: self.render_result(result))
                    raise RuntimeError(
                        f"{len(result.unregistered_ids)} mods are still present only as non-loadable Workshop folders. "
                        "Run the SteamCMD download step again, or check that Local Mods points to RimWorld's Mods folder."
                    )
                sort_result = prepare_live_launch_config(result, self.progress, allow_missing=launch_without)
                self.current_result = result
                self.current_sort_result = sort_result
                self.after(0, lambda: self.render_result(result, sort_result))
                self.progress("Launching RimWorld through Steam...")
                webbrowser.open(STEAM_RUN_RIMWORLD)
            except SetupCancelled as exc:
                self.progress(str(exc))
            except (RuntimeError, OSError, urllib.error.URLError, subprocess.SubprocessError) as exc:
                self.progress(f"Play Now failed: {exc}")
                error = str(exc)
                self.after(0, lambda: messagebox.showerror("Play Now failed", error))
            finally:
                if old_env is None:
                    os.environ.pop("STEAMCMD", None)
                else:
                    os.environ["STEAMCMD"] = old_env

        self.run_busy_worker("Preparing live setup...", worker)

    def start_scan(self) -> None:
        self.progress("Starting scan...")
        previous = load_collection_cache()

        def worker() -> None:
            try:
                result = self.scan_paths(self.progress)
                sort_result = get_or_build_sort_result(result, self.progress)
                self.current_result = result
                self.after(0, lambda: self.render_result(result, sort_result))
                added, removed = pack_changes(previous, load_collection_cache())
                if added or removed:
                    self.after(0, lambda: self.show_pack_changes_dialog(added, removed, applied=True))
            except (RuntimeError, urllib.error.URLError, OSError) as exc:
                self.progress(f"Scan failed: {exc}")
                error = str(exc)
                self.after(0, lambda: messagebox.showerror("Scan failed", error))

        self.run_busy_worker("Scanning pack...", worker)
