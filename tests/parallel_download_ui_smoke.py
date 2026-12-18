"""Launcher window: the parallel downloads setting, Stop downloads, quitting while SteamCMD runs, and
Check local mods for updates."""
import os
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

from smoke_helpers import load_launcher

app = load_launcher('parallel_download_ui_test')
app.AUTO_PACK_CHECK = False
app.AUTO_FOLDER_WATCH = False


def pump(ui, until, seconds=10):
    deadline = time.monotonic() + seconds
    while not until():
        assert time.monotonic() < deadline, 'timed out'
        ui.update()
        time.sleep(0.01)


def mod(folder, package, when):
    (folder / 'About').mkdir(parents=True)
    about = folder / 'About' / 'About.xml'
    about.write_text(f'<ModMetaData><name>{package}</name><packageId>{package}</packageId></ModMetaData>')
    os.utime(about, (when, when))


with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    workshop, local = root / 'workshop', root / 'Mods'
    workshop.mkdir()
    local.mkdir()
    for attr in ('SETTINGS_PATH', 'ALWAYS_ENABLED_PATH', 'DISABLED_MODS_PATH', 'LOCAL_METADATA_CACHE_PATH', 'SORT_CACHE_PATH',
                 'ACTION_HISTORY_PATH', 'ACTIVITY_LOG_PATH', 'CACHE_PATH', 'MOD_SOURCES_PATH'):
        setattr(app, attr, root / (attr + '.json'))
    config = root / 'Config' / 'ModsConfig.xml'
    config.parent.mkdir()
    config.write_text('<ModsConfigData><version>1.6</version><activeMods><li>ludeon.rimworld</li></activeMods></ModsConfigData>')
    app.save_settings({'workshop_path': str(workshop), 'local_mods_path': str(local), 'mods_config_path': str(config)})

    errors = []
    with patch.object(app.ProgressorApp, 'load_installed_on_startup'):
        ui = app.ProgressorApp()
        ui.withdraw()
        ui.report_callback_exception = lambda *error: errors.append(error)
        controls = (ui.local_updates_button, ui.settings_local_updates_button)
        assert not any(button.winfo_manager() for button in controls), 'Hidden before scanning'
        mod(workshop / '8001', 'test.subscribed', 1_000)
        mod(local / 'MyCustomMod', 'test.custom', 1_000)
        custom = app.scan_with_required({}, workshop, local, config, lambda _m: None)
        assert not app.local_update_target_ids(custom)
        ui.current_result = custom
        ui.render_result(custom)
        ui.hide_stop_downloads()
        assert not any(button.winfo_manager() for button in controls), 'Custom and subscribed mods are ineligible'

        mod(local / '7001', 'test.outdated', 1_000)
        mod(local / '7002', 'test.current', 2_000_000_000)
        result = app.scan_with_required({}, workshop, local, config, lambda _m: None)
        assert {'7001', '7002'} <= result.local_steamcmd_ids
        ui.current_result = result
        ui.render_result(result)
        assert all(button.winfo_manager() for button in controls)
        ui.current_result = custom
        ui.render_result(custom)
        assert not any(button.winfo_manager() for button in controls), 'Hide when the last target disappears'
        ui.current_result = result
        ui.render_result(result)
        ui.update()

        outcome = {}

        def scenario():
            # Runs inside mainloop, as in the launcher, so worker threads can schedule Tk calls.
            try:
                # The setting: defaults to 4, saved when changed, shown in Settings > Advanced.
                assert ui.steamcmd_workers.get() == app.DEFAULT_STEAMCMD_WORKERS
                ui.show_settings(ui.advanced_frame)
                ui.update()
                assert not ui.fast_subscribe.get()
                with patch.object(app, "pending_import", return_value=root / "pending.json"):
                    ui.update_import_recovery()
                    assert not ui.finish_import_button.winfo_manager()
                    (root / "pending.json").write_text("{}")
                    ui.update_import_recovery()
                    assert ui.finish_import_button.winfo_manager() == "grid"
                    (root / "pending.json").unlink()
                    ui.update_import_recovery()
                    assert not ui.finish_import_button.winfo_manager()
                ui.fast_subscribe.set(True)
                ui.save_configured_paths()
                assert app.load_settings()['fast_subscribe'] is True
                for mode in ("normal", "fast", None):
                    dialog = app.SubscriptionDialog(ui.settings_window, 2)
                    dialog.update_idletasks()
                    assert dialog.winfo_reqwidth() < 650
                    if mode:
                        dialog.choose(mode)
                    else:
                        dialog.destroy()
                    assert dialog.result == mode
                with patch.object(ui, "subscription_prompt", return_value="normal"), \
                     patch.object(app, "steam_ugc_request", return_value={}) as normal, \
                     patch.object(app, "fast_subscribe_mods") as fast:
                    ui.subscribe_batch(root, ["12"])
                    normal.assert_called_once_with(root, "subscribe", ["12"])
                    fast.assert_not_called()
                with patch.object(ui, "subscription_prompt", return_value="fast"), \
                     patch.object(app, "steam_ugc_request") as normal, \
                     patch.object(app, "fast_subscribe_mods", return_value={}) as fast:
                    ui.subscribe_batch(root, ["12"])
                    normal.assert_not_called()
                    fast.assert_called_once()
                ui.fast_subscribe.set(False)
                ui.steamcmd_workers.set(6)
                ui.save_configured_paths()
                assert app.load_settings()['steamcmd_workers'] == 6
                assert app.steamcmd_worker_count() == 6
                ui.steamcmd_workers.set('')
                ui.save_configured_paths()
                assert ui.steamcmd_workers.get() == app.DEFAULT_STEAMCMD_WORKERS
                ui.steamcmd_workers.set('invalid')
                ui.save_configured_paths()
                assert ui.steamcmd_workers.get() == app.DEFAULT_STEAMCMD_WORKERS
                ui.hide_settings()

                # Stop downloads shows only while a SteamCMD run is going, and stops it.
                button, local_button = ui.stop_downloads_button, ui.local_updates_button
                assert not button.winfo_manager(), 'Hidden until SteamCMD runs'
                assert local_button.winfo_manager() == 'pack', 'Check local mod updates is on the main screen'
                header_order = lambda: [child for child in ui.pack_update_button.master.pack_slaves()]
                assert header_order().index(local_button) < header_order().index(ui.pack_update_button)
                seen = {}

                def run_until_stopped(name):
                    with ui.stoppable_downloads() as stop:
                        seen[name] = stop.wait(10)

                worker = threading.Thread(target=run_until_stopped, args=('button',), daemon=True)
                worker.start()
                pump(ui, lambda: button.winfo_manager() == 'pack')
                assert str(button.cget('state')) == 'normal' and button.cget('text') == 'Stop downloads'
                assert not local_button.winfo_manager(), 'Stop downloads takes its place while SteamCMD runs'
                button.invoke()
                assert button.cget('text') == 'Stopping…'
                pump(ui, lambda: not worker.is_alive() and not button.winfo_manager())
                assert seen['button'] is True and ui.steamcmd_stop is None
                assert local_button.winfo_manager() == 'pack', 'Back once the downloads end'
                assert header_order().index(local_button) < header_order().index(ui.pack_update_button)

                # Disabled while the launcher is busy, like the other header buttons.
                ui.set_busy('Working')
                assert local_button.instate(['disabled'])
                ui.clear_busy()
                assert not local_button.instate(['disabled'])

                # Quitting while SteamCMD runs stops it first, then closes.
                worker = threading.Thread(target=run_until_stopped, args=('quit',), daemon=True)
                worker.start()
                pump(ui, lambda: ui.steamcmd_stop is not None)
                closed = []
                with patch.object(app.messagebox, 'askyesno', return_value=True) as ask, \
                        patch.object(type(ui), 'destroy', lambda self: closed.append(True)):
                    ui.close_app()
                    ask.assert_called_once()
                    pump(ui, lambda: closed)
                assert seen['quit'] is True and not worker.is_alive()
                ui.close_after_downloads = ui.app_closing = False

                # Check local mods for updates: lists the outdated mod and downloads only that one.
                def remote(item_ids, progress, progress_count=None, unavailable_out=None, **_kwargs):
                    return {item_id: 1_500_000_000 for item_id in item_ids}

                downloads, questions = [], []
                def download(result, progress, **kwargs):
                    downloads.append(kwargs)
                def ask(title, text, **_kwargs):
                    questions.append(text)
                    return True

                with patch.object(app, 'fetch_remote_update_times', side_effect=remote), \
                        patch.object(app, 'find_steamcmd', return_value=None), \
                        patch.object(app, 'run_steamcmd_downloads', side_effect=download), \
                        patch.object(app.messagebox, 'askyesno', side_effect=ask), \
                        patch.object(app.messagebox, 'showinfo') as info:
                    ui.steamcmd_path.set('')
                    local_button.invoke()  # From the main screen, with Settings closed.
                    pump(ui, lambda: not ui._busy)
                assert len(questions) == 1 and 'test.outdated' in questions[0] and 'test.current' not in questions[0], questions
                assert len(downloads) == 1 and downloads[0]['targets'] == ['7001'], downloads
                assert isinstance(downloads[0]['stop'], threading.Event)
                assert downloads[0]['checked_update_times']['7001'] == 1_500_000_000
                info.assert_not_called()

                # Nothing outdated: says so instead of asking.
                with patch.object(app, 'fetch_remote_update_times', side_effect=lambda ids, *a, **k: {i: 1_000 for i in ids}), \
                        patch.object(app, 'find_steamcmd', return_value=None), \
                        patch.object(app, 'run_steamcmd_downloads') as never, \
                        patch.object(app.messagebox, 'showinfo') as info:
                    ui.check_local_updates_clicked()
                    pump(ui, lambda: not ui._busy and info.called)
                    never.assert_not_called()
                    assert 'up to date' in info.call_args.args[1]
            except BaseException as exc:
                outcome['error'] = exc
            finally:
                ui.quit()

        ui.after(0, scenario)
        ui.mainloop()
        if 'error' in outcome:
            raise outcome['error']
        assert not errors, errors
        ui.destroy()
print('Parallel downloads setting, Stop downloads, stop on quit and Check local mods for updates passed')
