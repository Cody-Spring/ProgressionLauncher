"""Refresh button, mod folder watching, and the separate Save and Sort buttons."""
import importlib.util
from pathlib import Path
import shutil
import sys
import tempfile
import time
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('launcher_refresh_watch_test', Path(__file__).resolve().parents[1] / 'progressor.py')
app = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = app
spec.loader.exec_module(app)
app.AUTO_PACK_CHECK = False
app.AUTO_FOLDER_WATCH = False

with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    for attr in ('SETTINGS_PATH', 'ALWAYS_ENABLED_PATH', 'DISABLED_MODS_PATH', 'LOCAL_METADATA_CACHE_PATH', 'SORT_CACHE_PATH',
                 'ACTION_HISTORY_PATH', 'ACTIVITY_LOG_PATH', 'CACHE_PATH', 'MOD_SOURCES_PATH'):
        setattr(app, attr, root / (attr + '.json'))
    local, workshop, config = root / 'Game/Mods', root / 'Workshop', root / 'Config/ModsConfig.xml'
    for folder in (local, workshop, config.parent):
        folder.mkdir(parents=True)

    def mod(folder, name, package):
        (folder / 'About').mkdir(parents=True)
        (folder / 'About' / 'About.xml').write_text(f'<ModMetaData><name>{name}</name><packageId>{package}</packageId></ModMetaData>')

    mod(workshop / '80000001', 'Alpha', 'test.alpha')
    mod(workshop / '80000002', 'Bravo', 'test.bravo')
    required = {i: app.WorkshopItem('Core', i, n) for i, n in (('80000001', 'Alpha'), ('80000002', 'Bravo'))}
    app.save_settings({'workshop_path': str(workshop), 'local_mods_path': str(local), 'mods_config_path': str(config)})

    snapshot = app.mod_folder_snapshot([str(workshop), str(local), str(root / 'nope'), ''])
    assert {name for _folder, name in snapshot} == {'80000001', '80000002'}, 'Folder names, missing folders are skipped'

    errors = []
    with patch.object(app.ProgressorApp, 'load_installed_on_startup') as load:
        ui = app.ProgressorApp()
        ui.withdraw()
        ui.report_callback_exception = lambda *error: errors.append(error)
        ui.update()
        load.reset_mock()

        def log_text():
            ui.flush_activity()
            return ui.status.get('1.0', 'end')

        # The Refresh button rescans, and waits while something else runs.
        assert ui.refresh_button.enabled
        ui.refresh_button.invoke()
        assert load.call_count == 1, 'Refresh reloads the lists'
        ui._busy = True
        ui.refresh_button.invoke()
        ui.refresh_mod_lists()
        assert load.call_count == 1, 'Refresh waits while busy'
        ui._busy = False
        load.reset_mock()

        def check_folders():
            ui.watch_mod_folders()
            end = time.monotonic() + 3
            while ui.folder_read is not None and time.monotonic() < end:
                ui.update()
                time.sleep(.003)
            assert ui.folder_read is None

        # Before the first scan there is nothing to compare with.
        check_folders()
        assert not load.called
        result = app.scan_with_required(dict(required), workshop, local, config, lambda _: None)
        ui.current_result = result
        ui.render_result(result)
        ui.update()
        assert ui.folder_snapshot == app.mod_folder_snapshot([str(workshop), str(local)])
        check_folders()
        assert not load.called, 'No change, no refresh'

        # A new mod folder refreshes once it has held for two checks.
        mod(local / 'MyNewMod', 'My new mod', 'me.newmod')
        check_folders()
        assert not load.called, 'The first sighting waits for the copy to settle'
        check_folders()
        assert load.call_count == 1, 'A new mod folder refreshes the lists'
        assert 'Mod folders changed (1 added)' in log_text()
        check_folders(); check_folders()
        assert load.call_count == 1, 'Only once per change'

        # A deleted mod folder does too, but not while the launcher is busy.
        shutil.rmtree(workshop / '80000002')
        ui._busy = True
        check_folders(); check_folders()
        assert load.call_count == 1, 'Busy work finishes first'
        ui._busy = False
        check_folders(); check_folders()
        assert load.call_count == 2 and '1 removed' in log_text()
        mod(workshop / '80000002', 'Bravo', 'test.bravo')

        # A rescan resets the baseline, so a change it already picked up does not refresh again.
        result = app.scan_with_required(dict(required), workshop, local, config, lambda _: None)
        ui.current_result = result
        ui.render_result(result)
        check_folders(); check_folders()
        assert load.call_count == 2

        # Save writes ModsConfig.xml; Sort only re-sorts.
        assert ui.save_button.cget('text') == 'Save' and ui.sort_button.cget('text') == 'Sort'
        assert ui.save_button.winfo_manager() and ui.sort_button.winfo_manager()
        assert not hasattr(ui, 'apply_button') and not hasattr(ui, 'undo_button'), 'Apply & sort and the Undo button are gone'

        def run_now(_message, target):
            target()
            ui.update()

        with patch.object(ui, 'run_busy_worker', side_effect=run_now), patch.object(app.messagebox, 'showinfo') as info:
            before = ui.current_sort_result
            ui.sort_button.invoke()
            assert not config.exists(), 'Sort does not write ModsConfig.xml'
            assert ui.current_sort_result is not before and ui.current_sort_result.package_ids == before.package_ids
            assert 'the order did not change' in log_text()
            assert ui.pending_label.cget('text') == '● Not saved yet'
            ui.save_button.invoke()
            assert config.exists() and 'test.alpha' in config.read_text().lower(), 'Save writes ModsConfig.xml'
            info.assert_called_once()
            assert info.call_args[0][0] == 'Mod list saved'
            ui.update_pending_badge()
            assert not ui.pending_label.cget('text')
        # Missing Mods only lists what the launch needs, so its buttons are always usable when it shows.
        required['80000003'] = app.WorkshopItem('Core', '80000003', 'Charlie')
        result = app.scan_with_required(dict(required), workshop, local, config, lambda _: None)
        ui.current_result = result
        ui.render_result(result)
        ui.update()
        assert ui.missing_tree.get_children() == ('missing:80000003',) and ui.missing_panel.winfo_manager()
        assert str(ui.missing_subscribe_button['state']) == 'normal' and str(ui.missing_download_button['state']) == 'normal'
        ui.set_busy('Working'); ui.clear_busy()
        assert str(ui.missing_subscribe_button['state']) == 'normal', 'Buttons come back after busy work'
        with patch.object(ui, 'run_steam_subscription') as subscribe, patch.object(ui, 'is_steam_subscribed', return_value=False):
            ui.missing_subscribe_button.invoke()
            subscribe.assert_called_once_with('subscribe', ['80000003'])
        ui.change_mod_overrides({'80000003'}, 'disabled', 'test')
        ui.update()
        assert not ui.missing_tree.get_children() and not ui.missing_panel.winfo_manager(), 'A pack mod you turned off is not missing'
        assert ui.inactive_tree.exists('inactive:80000003'), 'It is listed as inactive instead'
        assert 'Not installed' in ui.inactive_tree.item('inactive:80000003', 'status_text')
        assert not errors, errors
        ui.destroy()

print('refresh, folder watch, save and sort smoke passed')
