"""Right-click menu and Steam actions: subscribe, unsubscribe/delete, re-subscribe, the Steam job queue, download tracking."""
from __future__ import annotations

import os
import subprocess
import sys
import time
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import messagebox

from .config import WORKSHOP_URL
from .errors import steam_result_explanation, user_error_message
from .mod_state import load_mod_choices
from .steam_ugc import (
    STEAM_REMOVAL_WAIT_SECONDS,
    STEAM_RESULT_OK,
    folder_has_files,
    removal_summary,
    remove_mod_folder,
    remove_unsubscribed_mod,
    rimworld_game_root_from_mods_path,
    steam_lists_installed,
    steam_ugc_request,
    unsubscribe_and_confirm,
)
from .steam_downloads import (
    SteamDownloadTracker,
    _same_folder,
    fetch_workshop_sizes,
    resubscribe_steam_mods,
)
from .fast_subscribe import fast_subscribe_mods, pending_import, resume_import
from .steamcmd import SetupCancelled, download_target_ids
from .widgets import on_ui
from .dialogs import RemoveConfirmDialog, SteamJob, SubscriptionDialog


class SteamActionsMixin:
    def show_mod_context_menu(self, event: tk.Event, tree=None) -> None:
        tree = tree or self.tree
        row_id = tree.identify_row(event.y)
        if not row_id: return
        if row_id not in tree.selection(): tree.selection_set(row_id)
        tree.focus(row_id)
        self.mod_selection_changed(tree)
        if self.mod_context_menu is not None:
            self.build_mod_context_menu(tree)
            try: self.mod_context_menu.tk_popup(event.x_root, event.y_root)
            finally: self.mod_context_menu.grab_release()

    def mod_context_actions(self, tree) -> list[list[tuple[str, object]]]:
        """Menu groups for the selection: only actions that make sense for that list and those mods."""
        result = self.current_result
        selection = [iid for iid in tree.selection() if tree.item(iid, "category") != "game"]
        ids = {self.row_item_ids[iid] for iid in selection if iid in self.row_item_ids}
        plural = len(ids) > 1
        groups: list[list[tuple[str, object]]] = []

        lists: list[tuple[str, object]] = []
        if ids and tree is self.tree:
            lists.append(("Make inactive", lambda: self.toggle_selected_activity(self.tree)))
        elif ids and tree is self.inactive_tree:
            lists.append(("Make active", lambda: self.toggle_selected_activity(self.inactive_tree)))
        elif ids and tree is self.missing_tree and result and download_target_ids(result):
            lists.append(("Download missing mods", self.download_missing))
        groups.append(lists)

        choices_group: list[tuple[str, object]] = []
        if result and ids:
            try:
                choices = load_mod_choices()
            except OSError:
                choices = {key: set() for key in ("pinned", "disabled", "active", "inactive")}
            pack = ids & set(result.required)
            extras = ids - pack - set(result.dlc_exclusions)
            if pack - choices["disabled"]:
                choices_group.append(("Disable", self.disable_selected))
            if pack & choices["disabled"]:
                choices_group.append(("Enable", self.enable_selected))
            if extras - choices["pinned"]:
                choices_group.append(("Pin to always include", self.pin_selected))
            if extras & choices["pinned"]:
                choices_group.append(("Unpin", self.unpin_selected))
            # Anything the items above do not undo (a list move, or an old pin on a pack mod).
            if ids & (choices["active"] | choices["inactive"] | (choices["pinned"] & pack)):
                choices_group.append(("Reset to Progression default", self.reset_selected))
        groups.append(choices_group)

        subscribed, unsubscribed = self.selected_subscription_split()
        steam: list[tuple[str, object]] = []
        if self.selected_broken_ids():
            steam.append(("Re-subscribe on Steam", self.resubscribe_selected))
        if unsubscribed:
            steam.append(("Subscribe on Steam", lambda: self.change_selected_subscription("subscribe")))
        if self.selected_removal_targets():
            steam.append(("Unsubscribe and Delete" if subscribed else "Delete", self.remove_selected_mods))
        if self.queued_selection():
            steam.append(("Remove from queue", self.unqueue_selected))
        groups.append(steam)

        links: list[tuple[str, object]] = []
        if self.selected_workshop_item_id():
            links += [("Open in Steam", self.open_selected_workshop_in_steam),
                      ("Open in Web Browser", self.open_selected_workshop_page),
                      ("Copy Workshop URL", self.copy_selected_workshop_url)]
        if str(self.folder_button.cget("state")) == "normal" and not plural:
            links.append(("Open mod folder", self.open_selected_mod_folder))
        groups.append(links)
        return [group for group in groups if group]

    def build_mod_context_menu(self, tree) -> None:
        menu = self.mod_context_menu
        menu.delete(0, "end")
        changes = {"Make inactive", "Make active", "Download missing mods", "Reset to Progression default",
                   "Disable", "Enable", "Pin to always include", "Unpin",
                   "Subscribe on Steam", "Re-subscribe on Steam", "Unsubscribe and Delete", "Delete"}
        groups = self.mod_context_actions(tree)
        for index, group in enumerate(groups):
            if index:
                menu.add_separator()
            for label, command in group:
                blocked = self._busy and label in changes
                if label in self.STEAM_ACTION_LABELS and self.steam_actions_open():
                    blocked = False  # Steam actions queue behind the Steam work that is running.
                state = "disabled" if blocked else "normal"
                menu.add_command(label=label, command=command, state=state)
        if not groups:
            menu.add_command(label="RimWorld and its DLCs are managed by Steam", state="disabled")

    def open_selected_workshop_page(self) -> None:
        item_id = self.selected_workshop_item_id()
        if item_id:
            webbrowser.open(WORKSHOP_URL.format(id=item_id))
            self.progress(f"Opened Workshop: {self.mod_change_name(item_id)} ({item_id}).")

    def selected_workshop_item_ids(self) -> list[str]:
        tree = self.selected_tree or self.tree
        ids = {}
        for row_id in tree.selection():
            item_id = self.row_item_ids.get(row_id)
            if item_id and item_id.isdigit():
                ids[item_id] = None
        return list(ids)

    def is_steam_subscribed(self, item_id: str) -> bool:
        """Steam keeps subscribed Workshop mods in its own workshop folder."""
        workshop = self.workshop_path.get().strip()
        folder = Path(workshop) / item_id if workshop and item_id.isdigit() else None
        return folder is not None and folder.is_dir() and folder_has_files(folder)

    def selected_subscription_split(self, *, for_display=False) -> tuple[list[str], list[str]]:
        """(subscribed, not subscribed). Mods Steam left empty count as subscribed: Steam still has them."""
        ids = self.selected_workshop_item_ids()
        broken = self.broken_subscription_ids()
        subscribed, unsubscribed = [], []
        scanned = self.current_result.workshop_folder_ids if for_display and self.current_result else None
        for item_id in ids:
            in_steam = item_id in broken or (item_id in scanned if scanned is not None else self.is_steam_subscribed(item_id))
            (subscribed if in_steam else unsubscribed).append(item_id)
        return subscribed, unsubscribed

    def update_subscribe_button(self) -> None:
        subscribed, unsubscribed = self.selected_subscription_split(for_display=True)
        if not subscribed and not unsubscribed:
            self.subscribe_button.configure(text="Subscribe on Steam", state="disabled")
            return
        label = "Subscribe on Steam" if unsubscribed else "Re-subscribe on Steam" if self.selected_broken_ids() else "Unsubscribe and Delete"
        self.subscribe_button.configure(text=label, state="normal" if self.steam_actions_open() else "disabled")

    def subscribe_button_tooltip(self) -> str:
        subscribed, unsubscribed = self.selected_subscription_split(for_display=True)
        if unsubscribed:
            return "Subscribe with the Steam app you're signed in to. Steam then downloads and updates the mod for you."
        if self.selected_broken_ids():
            return ("Steam lists this mod as installed, but its folder is empty, so Steam won't download it by itself. "
                    "Re-subscribing unsubscribes and subscribes again, and Steam downloads it fresh.")
        if subscribed:
            return "Unsubscribe with the Steam app you're signed in to and delete the mod's files from this PC."
        return "Select a Steam Workshop mod to subscribe or unsubscribe."

    def toggle_selected_subscription(self) -> None:
        subscribed, unsubscribed = self.selected_subscription_split()
        if unsubscribed:
            self.change_selected_subscription("subscribe")
        elif self.selected_broken_ids():
            self.resubscribe_selected()
        else:
            self.remove_selected_mods()

    def change_selected_subscription(self, action: str) -> None:
        if action != "subscribe":
            self.remove_selected_mods()
            return
        _subscribed, unsubscribed = self.selected_subscription_split()
        if unsubscribed:
            self.run_steam_subscription("subscribe", unsubscribed)

    def removal_folders(self, item_id: str) -> list[Path]:
        """The Workshop copy and the SteamCMD copy of a Workshop mod. Custom-named local folders are never touched."""
        folders: list[Path] = []
        for root_text in (self.workshop_path.get(), self.local_mods_path.get()):
            root_text = root_text.strip()
            if not root_text or not item_id.isdigit():
                continue
            root = Path(root_text)
            folder = root / item_id
            try:
                if folder.is_dir() and folder.resolve().parent == root.resolve():
                    folders.append(folder)
            except OSError:
                continue
        return folders

    def selected_removal_targets(self) -> list[str]:
        return [item_id for item_id in self.selected_workshop_item_ids() if self.removal_folders(item_id)]

    def remove_selected_mods(self) -> None:
        targets = self.selected_removal_targets()
        if not targets or not self.steam_actions_open():
            return
        broken = self.broken_subscription_ids()
        subscribed = [item_id for item_id in targets if item_id in broken or self.is_steam_subscribed(item_id)]
        folders = [folder for item_id in targets for folder in self.removal_folders(item_id)]
        count = f"{len(targets)} mod{'s' if len(targets) != 1 else ''}"
        title = "Unsubscribe and Delete" if subscribed else "Delete"
        listed = "\n".join(f"• {self.mod_change_name(item_id)}" for item_id in targets[:10])
        if len(targets) > 10:
            listed += f"\n…and {len(targets) - 10} more"
        steps = []
        if subscribed:
            steps.append(f"unsubscribe from {len(subscribed)} on Steam")
        steps.append(f"delete {len(folders)} folder{'s' if len(folders) != 1 else ''} from this PC for good")
        message = f"{title} {count}? This will {' and '.join(steps)}.\n\n{listed}"
        if self.current_result and any(item_id in self.current_result.required for item_id in targets):
            message += "\n\nMods that are in Progression will show up under Missing Mods again."
        if self.confirm_removal.get() and not self.ask_removal(title, message):
            return
        self.run_mod_removal(targets, subscribed)

    def ask_removal(self, title: str, message: str, parent=None) -> bool:
        dialog = RemoveConfirmDialog(parent or self, title, message, title)
        self.wait_window(dialog)
        if dialog.result and dialog.dont_ask.get():
            self.confirm_removal.set(False)
            self.save_configured_paths()
            self.progress("Unsubscribe and Delete won't ask first any more. Turn Ask before Unsubscribe and Delete back on in Settings.")
        return dialog.result

    def run_mod_removal(self, targets: list[str], subscribed: list[str]) -> None:
        self.queue_steam_job("remove", targets, subscribed)

    def remove_mods_now(self, targets: list[str], subscribed: set[str]) -> None:
        """From the Steam queue: unsubscribe, then delete each mod's folders. Steam handles every
        unsubscribed mod at once, so they all share one wait for Steam to remove its files."""
        game_root = rimworld_game_root_from_mods_path(Path(on_ui(self, self.local_mods_path.get)))
        subscribed_ids = [item_id for item_id in targets if item_id in subscribed]
        failed: dict[str, str] = {}
        account = ""
        if subscribed_ids:
            try:
                report = unsubscribe_and_confirm(game_root, subscribed_ids)
            except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
                self.progress(f"Steam unsubscribe failed, so nothing was deleted: {exc}")
                for item_id in targets:
                    self.steam_failures.append(f"{self.mod_change_name(item_id)}: Steam unsubscribe failed. {user_error_message(exc)} Nothing was deleted.")
                return
            account = f" as {report['user']}" if report.get("user") else ""
            for item_id in subscribed_ids:
                entry = report.get("results", {}).get(item_id, {})
                if entry.get("result") != STEAM_RESULT_OK:
                    failed[item_id] = steam_result_explanation(entry)
        workshop_root = Path(self.workshop_path.get().strip()) if self.workshop_path.get().strip() else None
        deadline = time.monotonic() + STEAM_REMOVAL_WAIT_SECONDS
        for item_id in targets:
            if item_id in failed:
                continue
            name = self.mod_change_name(item_id)
            try:
                removed_by = remove_unsubscribed_mod(
                    self.removal_folders(item_id), workshop_root, item_id in subscribed,
                    wait=max(0.0, deadline - time.monotonic()), on_wait=lambda name=name: self.progress(f"Waiting for Steam to remove {name}'s files…"))
            except OSError as exc:
                self.progress(f"Could not remove {name}: {exc}")
                failed[item_id] = user_error_message(exc)
                continue
            if removed_by == "pending":
                self.steam_pending.append(item_id)
            else:
                self.steam_removed.append(item_id)
            self.progress(removal_summary(f"{name} ({item_id})", item_id in subscribed, removed_by, account))
        for item_id, reason in failed.items():
            self.progress(f"Could not remove {self.mod_change_name(item_id)} ({item_id}): {reason}.")
            self.steam_failures.append(f"{self.mod_change_name(item_id)}: couldn't be removed ({reason}).")

    def broken_subscription_ids(self) -> set[str]:
        return set(self.current_result.broken_subscription_ids) if self.current_result else set()

    def selected_broken_ids(self) -> list[str]:
        broken = self.broken_subscription_ids()
        return [item_id for item_id in self.selected_workshop_item_ids() if item_id in broken]

    def resubscribe_selected(self) -> None:
        broken = self.selected_broken_ids()
        if broken and self.steam_actions_open():
            self.run_steam_subscription("subscribe", broken)

    def run_steam_subscription(self, action: str, item_ids: list[str]) -> None:
        """Subscribe with the Steam app (queued behind any Steam work already running). Subscribing to
        a mod Steam left empty (see broken_steam_subscriptions) re-subscribes it."""
        if action == "subscribe":
            self.queue_steam_job("subscribe", item_ids)

    def subscription_prompt(self, count, parent, *, restart=False):
        """Workers wait for an explicit decision on Tk's thread, including at restart time."""
        done = threading.Event()
        answer = []

        def ask():
            try:
                if self.app_closing or self.close_after_downloads or not parent.winfo_exists():
                    return
                if restart:
                    answer.append(messagebox.askokcancel(
                        "Restart Steam now?",
                        f"{count} mod(s) are ready. Save your work and close all Steam games. "
                        "Other downloads will pause and you may need to sign in again.\n\n"
                        "The launcher will close Steam, back up its Workshop records, import the files, "
                        "then reopen Steam and subscribe. Cancel keeps the SteamCMD downloads for a retry.",
                        parent=parent, icon="warning"))
                else:
                    dialog = SubscriptionDialog(parent, count)
                    parent.wait_window(dialog)
                    answer.append(dialog.result)
            finally:
                try:
                    if parent != self and parent.winfo_exists():
                        parent.grab_set()
                finally:
                    done.set()

        self.after(0, ask)
        while not done.wait(0.25):
            if self.app_closing:
                return None
        return answer[0] if answer else None

    def subscribe_batch(self, game, ids, *, result=None, parent=None):
        if not on_ui(self, self.fast_subscribe.get):
            return steam_ugc_request(game, "subscribe", ids)
        parent = parent or self
        choice = self.subscription_prompt(len(ids), parent)
        if choice == "normal":
            return steam_ugc_request(game, "subscribe", ids)
        if choice != "fast":
            raise SetupCancelled("Subscription cancelled.")
        if self.importing_workshop or self.steamcmd_stop is not None:
            raise RuntimeError("Wait for the current Steam operation to finish.")
        result = result or self.current_result
        if result is None:
            raise RuntimeError("Refresh the mod list before a fast subscription.")
        workshop = Path(on_ui(self, self.workshop_path.get))
        if result.workshop_path.resolve() != workshop.resolve():
            raise RuntimeError("Workshop path changed. Refresh the mod list before a fast subscription.")

        def confirm():
            if self.close_after_downloads or self.app_closing:
                return False
            if not self.subscription_prompt(len(ids), parent, restart=True):
                return False
            if self.app_closing or self.close_after_downloads:
                return False
            self.importing_workshop = True
            return True

        def progress(message):
            self.progress(message)
            if message.startswith(("Checking downloaded", "Prepared ", "Closing Steam", "Reopening Steam", "Subscribing to the imported")):
                self.after(0, lambda: self.busy_message.set(message))

        def count(completed, total):
            if parent is self:
                self.update_busy_download_progress(completed, total)
            else:
                def show():
                    if parent.winfo_exists():
                        parent.update_bulk_buttons()
                        parent.summary.configure(text=f"Fast downloads · {completed:,} of {total:,} complete")
                self.after(0, show)

        try:
            return fast_subscribe_mods(game, workshop, result, ids, progress,
                                       count, self.stoppable_downloads,
                                       confirm, on_ui(self, self.steamcmd_worker_setting))
        finally:
            self.importing_workshop = False
            self.after(0, self.update_import_recovery)

    def update_import_recovery(self):
        if pending_import().is_file():
            self.finish_import_button.grid()
        else:
            self.finish_import_button.grid_remove()

    def recover_workshop_import(self):
        if self._busy or self.importing_workshop:
            messagebox.showinfo("Finish import", "Wait for the current operation to finish.", parent=self.settings_window)
            return
        if not messagebox.askokcancel("Finish interrupted import",
                                     "Sign in to the original Steam account first. Steam will subscribe to any "
                                     "remaining mods in the interrupted batch and may download files again.",
                                     parent=self.settings_window):
            return
        game = rimworld_game_root_from_mods_path(Path(self.local_mods_path.get()))
        workshop = Path(self.workshop_path.get())

        def worker():
            try:
                resume_import(game, workshop, self.progress)
            except Exception as exc:
                self.after(0, lambda error=str(exc): messagebox.showwarning("Finish import", error, parent=self))
            else:
                self.after(0, lambda: messagebox.showinfo("Finish import", "Steam confirmed all subscriptions.", parent=self))
            finally:
                self.importing_workshop = False
                self.after(0, self.update_import_recovery)

        self.importing_workshop = True
        self.hide_settings()
        self.run_busy_worker("Checking unfinished Steam subscriptions…", worker)

    def subscribe_mods_now(self, item_ids: list[str]) -> None:
        """From the Steam queue: subscribe, re-subscribing mods Steam left empty."""
        game_root = rimworld_game_root_from_mods_path(Path(on_ui(self, self.local_mods_path.get)))
        broken_ids = self.broken_subscription_ids()
        broken = [item_id for item_id in item_ids if item_id in broken_ids]
        plain = [item_id for item_id in item_ids if item_id not in broken_ids]
        workshop = Path(on_ui(self, self.workshop_path.get).strip() or ".")
        done: list[str] = []
        failures: dict[str, str] = {}
        account = ""
        tracker = self.follow_steam_downloads(item_ids)  # Before subscribing, so it reads Steam's logs from here on.
        try:
            if broken:
                fixed, broken_failures, account = resubscribe_steam_mods(game_root, broken, workshop, self.progress, self.mod_change_name)
                done += fixed
                failures.update(broken_failures)
            if plain:
                report = self.subscribe_batch(game_root, plain)
                results = report.get("results", {})
                account = f" as {report['user']}" if report.get("user") else account
                for item_id in plain:
                    entry = results.get(item_id, {})
                    if entry.get("result") == STEAM_RESULT_OK:
                        done.append(item_id)
                        self.progress(f"Subscribed to {self.mod_change_name(item_id)} ({item_id}) on Steam{account}.")
                    else:
                        failures[item_id] = "Steam could not subscribe: " + steam_result_explanation(entry)
        except SetupCancelled as exc:
            self.progress(str(exc))
        except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
            self.progress(f"Steam subscribe failed: {exc}")
            self.steam_failures.append(f"Steam subscribe failed: {user_error_message(exc)}")
        for item_id, reason in failures.items():
            self.progress(f"{self.mod_change_name(item_id)} ({item_id}): {reason}.")
            self.steam_failures.append(f"{self.mod_change_name(item_id)}: {reason}.")
        if tracker is not None:
            tracker.drop([item_id for item_id in item_ids if item_id not in done])
        if done:
            self.progress("Steam accepted the subscriptions. The lists update when the files arrive.")
            self.steam_subscribed_done.extend(done)
            if tracker is not None:
                tracker.set_sizes(fetch_workshop_sizes(done))

    # --- Following Steam's downloads -------------------------------------------------------
    TRACK_STEAM_DOWNLOADS = True
    DOWNLOAD_POLL_SECONDS = 1.0

    def follow_steam_downloads(self, item_ids: list[str]) -> SteamDownloadTracker | None:
        """Worker: start (or extend) following Steam's download of these mods, so the Steam runner
        keeps spinning until they arrive. None when this Steam's files can't be found."""
        workshop_text = on_ui(self, self.workshop_path.get).strip()
        if not self.TRACK_STEAM_DOWNLOADS or not workshop_text:
            return None
        with self.steam_lock:
            tracker = self.download_tracker
        if tracker is None or not tracker.active or not _same_folder(tracker.workshop, Path(workshop_text)):
            tracker = SteamDownloadTracker(Path(workshop_text))
            if not tracker.can_follow:
                return None
            if not tracker.tails:
                self.progress("Steam's logs weren't found, so the launcher follows the download from its folders only.")
            with self.steam_lock:
                self.download_tracker = tracker
        tracker.add(item_ids)
        return tracker

    def poll_steam_downloads(self, tracker: SteamDownloadTracker) -> None:
        """Worker: one look at Steam's progress, logged and shown on the rows."""
        try:
            changed = tracker.poll()
        except Exception as exc:  # Following the download is a courtesy; it must never strand the queue.
            self.progress(f"Couldn't follow Steam's download ({exc}). The lists refresh when the mods arrive.")
            tracker.drop(tracker.waiting_ids())
            changed = True
        checks = tracker.due_subscription_checks()
        if checks:
            self.check_steam_subscriptions(tracker, checks)
            changed = True
        done, failed = tracker.results()
        messages = []
        for item_id in done:
            if item_id not in self.download_reported:
                self.download_reported.add(item_id)
                messages.append(f"Steam finished downloading {self.mod_change_name(item_id)} ({item_id}).")
        for item_id, reason in failed.items():
            if item_id not in self.download_reported:
                self.download_reported.add(item_id)
                messages.append(f"{self.mod_change_name(item_id)} ({item_id}): {reason}.")
                self.steam_failures.append(f"{self.mod_change_name(item_id)}: {reason}.")
        self.progress_batch(messages)
        marks, summary = tracker.marks(), tracker.summary()
        self.after(0, lambda: self.show_download_status(marks, summary, changed))

    def check_steam_subscriptions(self, tracker: SteamDownloadTracker, item_ids: list[str]) -> None:
        """A cleanup message alone is not enough to repeat a subscription."""
        game_root = rimworld_game_root_from_mods_path(Path(on_ui(self, self.local_mods_path.get)))
        self.after(0, lambda: self.busy_message.set("Checking subscriptions with Steam…"))
        try:
            states = steam_ugc_request(game_root, "state", item_ids, timeout=15).get("results", {})
        except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
            self.progress(f"Could not verify Steam subscriptions ({exc}). Still watching for downloads.")
            states = {}
        # The helper can take a few seconds. Files or a newer log event may have arrived.
        tracker.poll()
        retry = tracker.subscriptions_to_retry(item_ids, states)
        if not retry:
            return
        message = f"Retrying {len(retry)} Steam subscription{'s' if len(retry) != 1 else ''}…"
        self.after(0, lambda: self.busy_message.set(message))
        self.progress(f"Steam reports no subscription for {', '.join(retry)}. {message}")
        try:
            results = steam_ugc_request(game_root, "redownload", retry).get("results", {})
        except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
            tracker.fail(retry, f"Steam subscription retry failed ({exc})")
            return
        for item_id in retry:
            entry = results.get(item_id, {})
            if entry.get("result") == STEAM_RESULT_OK:
                self.progress(f"Steam accepted the subscription retry for {self.mod_change_name(item_id)} ({item_id}).")
            else:
                tracker.fail([item_id], "Steam subscription retry failed: " + steam_result_explanation(entry))

    def show_download_status(self, marks: dict[str, str], summary: str, changed: bool) -> None:
        previous, self.download_marks = self.download_marks, marks
        self.download_summary = summary
        if set(previous) != set(marks):
            self.refresh_steam_queue_view()
            return
        if getattr(self, "_busy", False) and self.steam_runner_active:
            self.busy_message.set(self.steam_busy_text())
        if previous != marks:
            self.update_queue_marks()

    @staticmethod
    def set_queue_status(display, message):
        dependency = display["dependency_text"]
        display["status"] = "waiting"
        display["status_text"] = message + ("\n" + dependency if dependency else "")

    def update_queue_marks(self):
        """Change only the affected statuses. Search and dependency data stay valid."""
        previous = getattr(self, "queue_marks", {})
        marks = self.queue_marks = self.steam_queue_marks()
        changed = set()
        for item in previous.keys() | marks.keys():
            if previous.get(item) == marks.get(item):
                continue
            for display, symbol, text in self.item_displays.get(item, ()):
                if item in marks:
                    self.set_queue_status(display, marks[item])
                else:
                    display["status"], display["status_text"] = symbol, text
                changed.add(item)
        if changed:
            if previous.keys() != marks.keys():
                self.apply_mod_filters(refresh_details=bool(self.selected_item_ids() & changed))
            elif self.selected_item_ids() & changed:
                self.mod_selection_changed(self.selected_tree)

    # --- Steam queue ----------------------------------------------------------------------
    STEAM_ACTION_LABELS = {"Subscribe on Steam", "Re-subscribe on Steam", "Unsubscribe and Delete", "Delete",
                           "Download missing mods", "Remove from queue"}

    def steam_actions_open(self) -> bool:
        """Steam and SteamCMD actions run now when nothing else does, and queue while Steam work runs."""
        return not getattr(self, "_busy", False) or getattr(self, "steam_runner_active", False)

    def steam_job_label(self, job: SteamJob, item_id: str) -> str:
        if job.kind == "remove":
            return "Unsubscribe and Delete" if item_id in job.subscribed else "Delete"
        if job.kind == "download":
            return "Download Local Copy"
        return "Re-subscribe on Steam" if item_id in self.broken_subscription_ids() else "Subscribe on Steam"

    def queue_steam_job(self, kind: str, item_ids, subscribed=()) -> None:
        """Run a Steam or SteamCMD action, or queue it behind the one running. Queued actions of the
        same kind run as one batch, as if the mods had been selected together. When a mod is queued
        again, the later choice replaces the waiting one."""
        ids = list(dict.fromkeys(item_ids))
        if not ids:
            return
        if not self.steam_actions_open():
            self.progress("Wait for the current launcher operation to finish.")
            return
        if kind == "remove" and self.download_tracker is not None:
            self.download_tracker.drop(ids)  # No longer waiting for those to arrive.
        if kind == "subscribe":
            # A mod removed a moment ago and subscribed again keeps its folder while Steam downloads.
            self.sweep_skip.update(ids)
            for item_id in ids:
                self.pending_removals.pop(item_id, None)
        id_set = set(ids)
        with self.steam_lock:
            if kind == "download":
                if any(job.kind == "download" for job in self.steam_queue):
                    return  # Already waiting; it downloads everything still missing when it runs.
            else:
                for job in self.steam_queue:
                    if job.kind != "download":
                        job.item_ids = [item_id for item_id in job.item_ids if item_id not in id_set]
                        job.subscribed.difference_update(ids)
                self.steam_queue = [job for job in self.steam_queue if job.item_ids]
            same = next((job for job in self.steam_queue if job.kind == kind), None)
            if same is not None and kind != "download":
                same.item_ids.extend(ids)  # Already removed from every queued job above.
                same.subscribed.update(subscribed)
                job = same
            else:
                job = SteamJob(kind, ids, set(subscribed))
                self.steam_queue.append(job)
            running = self.steam_runner_active
        if running:
            names = ", ".join(self.mod_change_name(item_id) for item_id in ids[:5]) + (f" and {len(ids) - 5} more" if len(ids) > 5 else "")
            self.progress(f"Queued {self.steam_job_label(job, ids[0])}: {names}.")
            self.refresh_steam_queue_view()
        else:
            self.start_steam_runner()

    def queued_steam_count(self) -> int:
        with self.steam_lock:
            return sum(len(job.item_ids) for job in self.steam_queue)

    def steam_busy_text(self) -> str:
        job = self.steam_running or (self.steam_queue[0] if self.steam_queue else None)
        if job is None:
            return getattr(self, "download_summary", "") or "Working…"
        count = len(job.item_ids)
        mods = f"{count} mod{'s' if count != 1 else ''}"
        if job.kind == "remove":
            text = f"Removing {mods}…"
        elif job.kind == "download":
            text = "Downloading missing mods…"
        else:
            broken = self.broken_subscription_ids()
            text = f"{'Re-subscribing' if all(item_id in broken for item_id in job.item_ids) else 'Subscribing to'} {mods} on Steam…"
        queued = self.queued_steam_count()
        return text + (f" · {queued} queued" if queued else "")

    def steam_queue_marks(self) -> dict[str, str]:
        """Status text for mods with Steam work running or waiting."""
        if not hasattr(self, "steam_lock"):
            return {}
        with self.steam_lock:
            running, queued = self.steam_running, list(self.steam_queue)
        marks: dict[str, str] = dict(getattr(self, "download_marks", {}))
        marks.update({item_id: "Removing · Waiting for Steam to finish" for item_id in getattr(self, "pending_removals", {})})
        for job, state in [(running, "In progress"), *((job, "Queued") for job in queued)]:
            if job is not None:
                for item_id in job.item_ids:
                    marks[item_id] = f"{state} · {self.steam_job_label(job, item_id)}"
        return marks

    def refresh_steam_queue_view(self) -> None:
        if getattr(self, "_busy", False) and self.steam_runner_active:
            self.busy_message.set(self.steam_busy_text())
        if self.current_rows:
            self.update_missing_download_button()
            self.update_queue_marks()
            self.update_subscribe_button()

    def queued_selection(self) -> list[str]:
        with self.steam_lock:
            queued = {item_id for job in self.steam_queue for item_id in job.item_ids}
        return [item_id for item_id in self.selected_workshop_item_ids() if item_id in queued]

    def unqueue_selected(self) -> None:
        ids = set(self.queued_selection())
        if not ids:
            return
        with self.steam_lock:
            kept: list[SteamJob] = []
            for job in self.steam_queue:
                if job.kind == "download":
                    if ids & set(job.item_ids):
                        continue  # Download Local Copy gets everything missing at once, so it leaves the queue whole.
                else:
                    job.item_ids = [item_id for item_id in job.item_ids if item_id not in ids]
                    job.subscribed.difference_update(ids)
                if job.item_ids:
                    kept.append(job)
            self.steam_queue = kept
        self.progress(f"Removed from the queue: {', '.join(self.mod_change_name(item_id) for item_id in sorted(ids))}.")
        self.refresh_steam_queue_view()

    def start_steam_runner(self) -> None:
        if self.steam_runner_active or getattr(self, "_busy", False) or not self.steam_queue:
            return
        self.steam_runner_active = True
        self.steam_failures, self.steam_subscribed_done, self.steam_removed, self.steam_pending = [], [], [], []
        self.run_busy_worker(self.steam_busy_text(), self.drain_steam_queue)

    def drain_steam_queue(self) -> None:
        """Worker: run queued Steam jobs one after another until none are left."""
        while True:
            with self.steam_lock:
                job = self.steam_running = self.steam_queue.pop(0) if self.steam_queue else None
                tracker = self.download_tracker
                if job is None and (tracker is None or self.app_closing or not tracker.active):
                    self.steam_runner_active = False
                    break
            if job is None:
                # Nothing left to send to Steam: keep spinning while Steam downloads what it was
                # given. Anything queued meanwhile runs at the next pass.
                self.poll_steam_downloads(tracker)
                time.sleep(self.DOWNLOAD_POLL_SECONDS)
                continue
            self.after(0, self.refresh_steam_queue_view)
            try:
                if job.kind == "remove":
                    self.remove_mods_now(job.item_ids, job.subscribed)
                elif job.kind == "download":
                    self.download_missing_now()
                else:
                    self.subscribe_mods_now(job.item_ids)
            except Exception as exc:  # One failed batch must not strand the rest of the queue.
                self.progress(f"Steam action failed: {exc}")
                self.steam_failures.append(f"{self.steam_job_label(job, job.item_ids[0])}: {exc}")
        self.after(0, self.finish_steam_queue)

    PENDING_REMOVAL_SECONDS = 600
    PENDING_REMOVAL_POLL_MS = 5000

    def watch_pending_removals(self, item_ids: list[str]) -> None:
        """Keep checking unsubscribed mods Steam hasn't let go of yet, and tidy up once it has."""
        now = time.monotonic()
        for item_id in item_ids:
            self.pending_removals.setdefault(item_id, now)
        self.refresh_steam_queue_view()
        if self.pending_removals and not self.pending_removal_check_scheduled:
            self.pending_removal_check_scheduled = True
            self.after(self.PENDING_REMOVAL_POLL_MS, self.check_pending_removals)

    def check_pending_removals(self) -> None:
        self.pending_removal_check_scheduled = False
        workshop_text = self.workshop_path.get().strip()
        if not workshop_text:
            self.pending_removals.clear()
            return
        workshop = Path(workshop_text)
        finished: list[str] = []
        for item_id, started in list(self.pending_removals.items()):
            name = f"{self.mod_change_name(item_id)} ({item_id})"
            if steam_lists_installed(workshop, {item_id}) is False:
                folder = workshop / item_id
                had_files = folder.is_dir() and folder_has_files(folder)
                try:
                    if folder.exists():
                        remove_mod_folder(folder)
                except OSError:
                    continue  # Steam may still hold a file; try again next round.
                self.progress(f"Steam finished unsubscribing {name}. "
                              + ("The launcher deleted the files it left behind." if had_files else "Steam removed its files."))
                finished.append(item_id)
                del self.pending_removals[item_id]
            elif time.monotonic() - started > self.PENDING_REMOVAL_SECONDS:
                self.progress(f"Steam still lists {name} as installed after {self.PENDING_REMOVAL_SECONDS // 60} minutes, so its files "
                              "were left alone. Restarting Steam usually lets it finish; then refresh.")
                del self.pending_removals[item_id]
        if finished:
            self.refresh_lists_when_idle()
        else:
            self.refresh_steam_queue_view()
        if self.pending_removals:
            self.pending_removal_check_scheduled = True
            self.after(self.PENDING_REMOVAL_POLL_MS, self.check_pending_removals)

    def finish_steam_queue(self) -> None:
        """After the queue empties: one summary of what failed, then one refresh when Steam settles."""
        failures, subscribed, removed = list(self.steam_failures), list(self.steam_subscribed_done), list(self.steam_removed)
        with self.steam_lock:
            tracker, self.download_tracker = self.download_tracker, None
        if tracker is not None:
            _arrived, failed_downloads = tracker.results()
            subscribed = [item_id for item_id in subscribed if item_id not in failed_downloads]
            # Rows keep "Downloaded" until the rescan replaces them; failed ones go back to Missing now.
            self.download_marks = {item_id: text for item_id, text in self.download_marks.items() if item_id in subscribed}
        self.download_summary = ""
        self.download_reported.clear()
        pending = [item_id for item_id in self.steam_pending if item_id not in subscribed]
        self.steam_failures, self.steam_subscribed_done, self.steam_removed, self.steam_pending = [], [], [], []
        if pending:
            self.watch_pending_removals(pending)
        now = time.monotonic()
        # A mod removed and then subscribed again in the same queue is coming back: leave its folder be.
        removed = [item_id for item_id in removed if item_id not in subscribed]
        if subscribed:
            self.watch_subscription_changes("subscribe", subscribed, now)
        if removed:
            self.sweep_skip.difference_update(removed)
            self.watch_subscription_changes("unsubscribe", removed, now)
            self.sweep_removed_shells(removed, now)
        self.refresh_steam_queue_view()
        if failures:
            listed = "\n".join(f"• {line}" for line in failures[:10]) + (f"\n…and {len(failures) - 10} more" if len(failures) > 10 else "")
            messagebox.showwarning("Steam", f"{len(failures)} Steam action{'s' if len(failures) != 1 else ''} didn't finish:\n\n{listed}\n\n"
                                   "Show activity has the details.", parent=self)

    SHELL_SWEEP_SECONDS = 180
    SHELL_SWEEP_MS = 5000

    def sweep_removed_shells(self, item_ids: list[str], started: float) -> None:
        """Steam can rebuild an unsubscribed mod's folder tree, with no files in it, up to a minute or
        two after the unsubscribe. Delete those empty shells as they appear. A folder that gets files
        again (the mod was resubscribed) is left alone."""
        workshop_text = self.workshop_path.get().strip()
        if not workshop_text:
            return
        workshop = Path(workshop_text)
        still_watching: list[str] = []
        for item_id in item_ids:
            if item_id in getattr(self, "sweep_skip", ()):
                continue  # Subscribed again since: Steam is putting it back.
            folder = workshop / item_id
            if not folder.is_dir():
                still_watching.append(item_id)
                continue
            if folder_has_files(folder):
                continue  # Resubscribed: Steam is putting the mod back.
            if steam_lists_installed(workshop, {item_id}):
                still_watching.append(item_id)
                continue  # Steam still has it on record: deleting the shell now would not help.
            try:
                remove_mod_folder(folder)
                self.progress(f"Deleted the empty folder Steam left behind for {self.mod_change_name(item_id)} ({item_id}).")
            except OSError:
                pass  # Steam may still hold it; try again next pass.
            still_watching.append(item_id)
        if still_watching and time.monotonic() - started < self.SHELL_SWEEP_SECONDS:
            self.after(self.SHELL_SWEEP_MS, lambda: self.sweep_removed_shells(still_watching, started))

    def watch_subscription_changes(self, action: str, item_ids: list[str], started: float) -> None:
        """Rescan once Steam has added or removed the mod folders, or after a time limit."""
        workshop = Path(self.workshop_path.get())
        if action == "subscribe":
            settled = all((workshop / item_id / "About" / "About.xml").is_file() for item_id in item_ids)
            limit = 300
        else:
            settled = not any((workshop / item_id).exists() and folder_has_files(workshop / item_id) for item_id in item_ids)
            limit = 30
        if settled or time.monotonic() - started > limit:
            if self._busy:
                self.after(3000, lambda: self.watch_subscription_changes(action, item_ids, started))
                return
            if not settled and action == "subscribe":
                self.progress("Some Workshop files haven't arrived. Check Steam Downloads, then refresh the mod lists.")
            self.load_installed_on_startup()
            return
        self.after(3000, lambda: self.watch_subscription_changes(action, item_ids, started))

    def open_selected_workshop_in_steam(self) -> None:
        item_id = self.selected_workshop_item_id()
        if not item_id:
            return
        if getattr(self, "workshop_shift_click", False):
            self.workshop_shift_click = False
            self.open_selected_workshop_page()  # Shift-click opens the browser instead.
            return
        url = "steam://openurl/" + WORKSHOP_URL.format(id=item_id)
        try:
            if sys.platform == "win32":
                os.startfile(url)  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", url])
            self.progress(f"Opened in Steam: {self.mod_change_name(item_id)} ({item_id}).")
        except OSError as exc:
            self.progress(f"Could not open Steam ({exc}); opening the Workshop page in your browser instead.")
            self.open_selected_workshop_page()

    def copy_selected_workshop_url(self) -> None:
        item_id = self.selected_workshop_item_id()
        if not item_id:
            return
        url = WORKSHOP_URL.format(id=item_id)
        self.clipboard_clear()
        self.clipboard_append(url)
        self.update()
        self.progress(f"Copied Workshop URL: {self.mod_change_name(item_id)} ({item_id}).")
