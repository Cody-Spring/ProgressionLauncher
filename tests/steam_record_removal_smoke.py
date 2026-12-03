"""Unsubscribe and Delete goes by Steam's install record: the Workshop copy is only deleted once
appworkshop_294100.acf no longer lists the mod. Deleting earlier left Steam thinking the mod was
installed, so it rebuilt an empty folder that needed a re-subscribe."""
import importlib.util
from pathlib import Path
import sys
import tempfile
import threading
import time
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('launcher_record_removal_test', Path(__file__).resolve().parents[1] / 'progressor.py')
app = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = app
spec.loader.exec_module(app)
app.AUTO_PACK_CHECK = False
app.AUTO_FOLDER_WATCH = False


def write_manifest(path, installed):
    lines = ['"AppWorkshop"', '{', '\t"appid"\t\t"294100"', '\t"WorkshopItemsInstalled"', '\t{']
    for item_id in installed:
        lines += [f'\t\t"{item_id}"', '\t\t{', '\t\t\t"size"\t\t"100"', '\t\t}']
    lines += ['\t}', '\t"WorkshopItemDetails"', '\t{']
    for item_id in installed:
        lines += [f'\t\t"{item_id}"', '\t\t{', '\t\t\t"subscribedby"\t\t"71595929"', '\t\t}']
    lines += ['\t}', '}']
    path.write_text('\n'.join(lines))


def mod(folder, name, package):
    (folder / 'About').mkdir(parents=True)
    (folder / 'About' / 'About.xml').write_text(f'<ModMetaData><name>{name}</name><packageId>{package}</packageId></ModMetaData>')


def later(delay, action):
    thread = threading.Thread(target=lambda: (time.sleep(delay), action()))
    thread.start()
    return thread


with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    workshop = root / 'steamapps' / 'workshop' / 'content' / '294100'
    workshop.mkdir(parents=True)
    manifest = root / 'steamapps' / 'workshop' / 'appworkshop_294100.acf'
    for number in (901, 902, 903, 904):
        mod(workshop / str(number), f'Mod {number}', f'test.mod{number}')
    write_manifest(manifest, ['901', '902', '903', '904'])
    assert app.steam_lists_installed(workshop, {'901'}) is True
    assert app.steam_lists_installed(root / 'nowhere' / 'content' / '294100', {'901'}) is None

    # Steam lets go late (past the old 20 s): files are only deleted after the record drops.
    seen = {}
    def steam_releases_901():
        seen['files_while_listed'] = (workshop / '901' / 'About' / 'About.xml').is_file()
        write_manifest(manifest, ['902', '903', '904'])  # Steam drops its record but leaves the files.
    thread = later(0.6, steam_releases_901)
    who = app.remove_unsubscribed_mod([workshop / '901'], workshop, True, wait=5)
    thread.join()
    assert seen['files_while_listed'], 'Nothing is deleted while Steam still lists the mod'
    assert who == 'launcher' and not (workshop / '901').exists(), who

    # Steam removes the files and its record: Steam did it.
    def steam_removes_902():
        app.remove_mod_folder(workshop / '902')
        write_manifest(manifest, ['903', '904'])
    thread = later(0.3, steam_removes_902)
    assert app.remove_unsubscribed_mod([workshop / '902'], workshop, True, wait=5) == 'steam'
    thread.join()

    # Files gone but the record still there: not done yet (this is how the broken state started).
    for path in sorted((workshop / '903').rglob('*'), reverse=True):
        path.unlink() if path.is_file() else None
    assert app.remove_unsubscribed_mod([workshop / '903'], workshop, True, wait=0.6) == 'pending'
    assert (workshop / '903').is_dir(), 'The folder Steam still tracks is left for Steam'

    # Steam never lets go in time: the files stay and the launcher keeps watching.
    assert app.remove_unsubscribed_mod([workshop / '904'], workshop, True, wait=0.6) == 'pending'
    assert (workshop / '904' / 'About' / 'About.xml').is_file()
    assert 'keeps checking' in app.removal_summary('Mod 904 (904)', True, 'pending')

    # The unsubscribe is checked with Steam: a mod Steam still reports as subscribed is asked once more.
    answers = iter([
        {'results': {'1': {'result': 1, 'state': 1}, '2': {'result': 1, 'state': 4}, '3': {'result': 1, 'state': 1}}},
        {'results': {'1': {'result': 1, 'state': 0}, '3': {'result': 1, 'state': 1}}},
    ])
    with patch.object(app, 'steam_ugc_request', side_effect=lambda *_a, **_k: next(answers)) as steam:
        report = app.unsubscribe_and_confirm(Path('.'), ['1', '2', '3'])
    assert steam.call_args_list[1].args[2] == ['1', '3'], 'Only the sticky ones are retried'
    results = report['results']
    assert results['1'] == {'result': 1, 'state': 0} and results['2']['result'] == 1
    assert results['3']['result'] == 1, 'Files stay safe anyway: removal waits for Steam\'s install record'

    # The launcher watches pending removals and tidies up once Steam lets go.
    for attr in ('SETTINGS_PATH', 'ALWAYS_ENABLED_PATH', 'DISABLED_MODS_PATH', 'LOCAL_METADATA_CACHE_PATH', 'SORT_CACHE_PATH',
                 'ACTION_HISTORY_PATH', 'ACTIVITY_LOG_PATH', 'CACHE_PATH'):
        setattr(app, attr, root / (attr + '.json'))
    local = root / 'Mods'
    local.mkdir()
    config = root / 'Config' / 'ModsConfig.xml'
    config.parent.mkdir()
    config.write_text('<ModsConfigData><version>1.6</version><activeMods><li>ludeon.rimworld</li></activeMods></ModsConfigData>')
    app.save_settings({'workshop_path': str(workshop), 'local_mods_path': str(local), 'mods_config_path': str(config)})
    errors, logged = [], []
    with patch.object(app.ProgressorApp, 'load_installed_on_startup'):
        ui = app.ProgressorApp()
        ui.withdraw()
        ui.report_callback_exception = lambda *error: errors.append(error)
        real_progress = ui.progress
        ui.progress = lambda message: (logged.append(message), real_progress(message))
        result = app.scan_with_required({}, workshop, local, config, lambda _m: None)
        ui.current_result = result
        ui.render_result(result)
        ui.update()
        with patch.object(ui, 'after'):
            ui.watch_pending_removals(['904'])
        assert ui.inactive_tree.item('inactive:904', 'status_text') == 'Removing · Waiting for Steam to finish'
        with patch.object(ui, 'after'), patch.object(ui, 'refresh_lists_when_idle') as refresh:
            ui.check_pending_removals()
            assert '904' in ui.pending_removals and (workshop / '904').is_dir(), 'Still listed: still waiting'
            refresh.assert_not_called()
            write_manifest(manifest, ['903'])
            ui.check_pending_removals()
            refresh.assert_called_once()
        assert '904' not in ui.pending_removals and not (workshop / '904').exists()
        assert any('Steam finished unsubscribing Mod 904 (904). The launcher deleted the files it left behind.' in line for line in logged), logged

        # Subscribing again stops the watch.
        with patch.object(ui, 'after'):
            ui.watch_pending_removals(['903'])
        with patch.object(ui, 'start_steam_runner'):
            ui.queue_steam_job('subscribe', ['903'])
        assert '903' not in ui.pending_removals

        # An empty shell Steam still has on record isn't deleted by the sweep.
        ui.sweep_skip.discard('903')
        with patch.object(ui, 'after'):
            ui.sweep_removed_shells(['903'], time.monotonic())
        assert (workshop / '903').is_dir()
        assert not errors, errors
        ui.destroy()

print('Steam record removal smoke passed: files wait for Steam to let go, unsubscribe is verified, pending removals finish later')
