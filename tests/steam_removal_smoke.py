"""Unsubscribe and Delete: Steam removes its own Workshop copy; the launcher only steps in when Steam doesn't,
and an empty folder tree Steam leaves behind is never listed as a mod."""
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

from smoke_helpers import load_launcher

app = load_launcher('launcher_steam_removal_test')
app.AUTO_PACK_CHECK = False
app.AUTO_FOLDER_WATCH = False


def mod(folder, name, package):
    (folder / 'About').mkdir(parents=True)
    (folder / 'About' / 'About.xml').write_text(f'<ModMetaData><name>{name}</name><packageId>{package}</packageId></ModMetaData>')
    (folder / 'Defs').mkdir()
    (folder / 'Defs' / 'Things.xml').write_text('<Defs/>')


def steam_empties(folder, delay):
    """What Steam was seen doing: remove every file, keep (or rebuild) the folder tree."""
    def run():
        time.sleep(delay)
        for path in sorted(folder.rglob('*'), reverse=True):
            if path.is_file():
                path.unlink()
    thread = threading.Thread(target=run)
    thread.start()
    return thread


with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    workshop, local = root / 'workshop', root / 'Mods'
    workshop.mkdir()
    local.mkdir()

    # Empty folder trees aren't mods and don't count as subscribed.
    (workshop / '111' / 'About').mkdir(parents=True)
    (workshop / '111' / '1.6' / 'Defs').mkdir(parents=True)
    assert not app.folder_has_files(workshop / '111')
    mod(workshop / '222', 'Real Mod', 't.real')
    assert app.folder_has_files(workshop / '222')
    installed, packages, _paths = app.scan_mod_folder(workshop)
    assert installed == {'222'} and packages == {'222': 't.real'}, installed
    (workshop / '333').mkdir()
    (workshop / '333' / 'readme.txt').write_text('broken mod without About.xml')
    assert '333' in app.scan_mod_folder(workshop)[0], 'A folder with files but no About.xml still shows, so you can deal with it'

    # Steam removes the files while the launcher waits: the launcher only tidies the empty folders.
    waited = []
    thread = steam_empties(workshop / '222', 0.3)
    started = time.monotonic()
    who = app.remove_unsubscribed_mod([workshop / '222'], workshop, True, wait=5, on_wait=lambda: waited.append(True))
    thread.join()
    assert who == 'steam' and waited == [True], who
    assert time.monotonic() - started < 3, 'Stops waiting as soon as Steam is done'
    assert not (workshop / '222').exists(), 'Steam\'s empty folder tree is cleaned up'

    # Steam does nothing in time: the launcher deletes the files itself.
    mod(workshop / '444', 'Slow Mod', 't.slow')
    who = app.remove_unsubscribed_mod([workshop / '444'], workshop, True, wait=0.6)
    assert who == 'launcher' and not (workshop / '444').exists()

    # A SteamCMD copy goes straight away; only the Workshop copy waits for Steam.
    mod(workshop / '555', 'Both Copies', 't.both')
    mod(local / '555', 'Both Copies', 't.both')
    seen = {}
    def check_local():
        seen['local_gone_while_waiting'] = not (local / '555').exists()
    thread = steam_empties(workshop / '555', 0.3)
    who = app.remove_unsubscribed_mod([workshop / '555', local / '555'], workshop, True, wait=5, on_wait=check_local)
    thread.join()
    assert who == 'steam' and seen == {'local_gone_while_waiting': True}
    assert not (workshop / '555').exists() and not (local / '555').exists()

    # Not subscribed (a plain delete): no waiting.
    mod(local / '666', 'Local Only', 't.local')
    started = time.monotonic()
    assert app.remove_unsubscribed_mod([local / '666'], workshop, False, wait=5) == ''
    assert not (local / '666').exists() and time.monotonic() - started < 1

    # Files that vanish mid-delete (Steam deleting at the same time) aren't an error.
    mod(workshop / '777', 'Racing Mod', 't.race')
    real_rmtree = app.shutil.rmtree
    def racing_rmtree(path, **kwargs):
        (Path(path) / 'Defs' / 'Things.xml').unlink()
        handler = kwargs.get('onexc') or kwargs.get('onerror')
        handler(app.os.unlink, str(Path(path) / 'Defs' / 'Things.xml'), FileNotFoundError(2, 'gone'))
        real_rmtree(path, **kwargs)
    with patch.object(app.shutil, 'rmtree', side_effect=racing_rmtree):
        app.remove_mod_folder(workshop / '777')
    assert not (workshop / '777').exists()

    # Log wording says who removed the files.
    assert app.removal_summary('X (1)', True, 'steam', ' as Tester') == 'Unsubscribed as Tester from X (1). Steam removed its files.'
    assert 'the launcher deleted the files it left behind' in app.removal_summary('X (1)', True, 'launcher')
    assert app.removal_summary('X (1)', False, '') == 'Deleted X (1).'

    # The launcher: Unsubscribe and Delete waits for Steam, and an empty leftover isn't "subscribed".
    for attr in ('SETTINGS_PATH', 'ALWAYS_ENABLED_PATH', 'DISABLED_MODS_PATH', 'LOCAL_METADATA_CACHE_PATH', 'SORT_CACHE_PATH',
                 'ACTION_HISTORY_PATH', 'ACTIVITY_LOG_PATH', 'CACHE_PATH'):
        setattr(app, attr, root / (attr + '.json'))
    config = root / 'Config' / 'ModsConfig.xml'
    config.parent.mkdir()
    config.write_text('<ModsConfigData><version>1.6</version><activeMods><li>ludeon.rimworld</li></activeMods></ModsConfigData>')
    app.save_settings({'workshop_path': str(workshop), 'local_mods_path': str(local), 'mods_config_path': str(config)})
    mod(workshop / '888', 'Unsub Me', 't.unsub')
    errors, logged = [], []
    with patch.object(app.ProgressorApp, 'load_installed_on_startup'):
        ui = app.ProgressorApp()
        ui.withdraw()
        ui.report_callback_exception = lambda *error: errors.append(error)
        ui.run_busy_worker = lambda _label, target: target()
        real_progress = ui.progress
        ui.progress = lambda message: (logged.append(message), real_progress(message))
        ui.update()
        assert ui.is_steam_subscribed('888') and not ui.is_steam_subscribed('111'), 'An empty leftover is not a subscription'
        steam_threads = []
        def fake_steam(game_root, action, ids, **_):
            steam_threads.extend(steam_empties(workshop / i, 0.2) for i in ids)
            return {'ok': True, 'user': 'Tester', 'results': {i: {'result': app.STEAM_RESULT_OK} for i in ids}}
        with patch.object(app, 'steam_ugc_request', side_effect=fake_steam):
            ui.run_mod_removal(['888'], ['888'])
        for thread in steam_threads:
            thread.join()
        ui.update()
        assert not (workshop / '888').exists()
        assert any('Waiting for Steam to remove Unsub Me' in line or 'Waiting for Steam to remove 888' in line for line in logged), logged
        assert any(line.endswith('(888). Steam removed its files.') for line in logged), logged
        assert not errors, errors
        ui.destroy()


# Steam can recreate empty directory shells after an unsubscribe.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    app.LOCAL_METADATA_CACHE_PATH = root / 'cache.json'
    workshop = root / 'workshop'
    real = workshop / '111'
    (real / 'About').mkdir(parents=True)
    (real / 'About' / 'About.xml').write_text('<ModMetaData><packageId>a.real</packageId><name>Real</name></ModMetaData>', encoding='utf-8')
    shell = workshop / '222'
    for sub in ('About', '1.6/Defs', 'Textures/Things'):
        (shell / sub).mkdir(parents=True)

    installed, _packages, _paths = app.scan_mod_folder(workshop)
    assert installed == {'111'}, installed
    assert app.folder_has_files(real) and not app.folder_has_files(shell)

    messages = []
    fake = SimpleNamespace(
        workshop_path=SimpleNamespace(get=lambda: str(workshop)),
        progress=messages.append,
        mod_change_name=lambda item_id: item_id,
        after=lambda *_args: None,
        SHELL_SWEEP_SECONDS=180,
        SHELL_SWEEP_MS=5000,
    )
    assert not app.ProgressorApp.is_steam_subscribed(fake, '222')
    assert app.ProgressorApp.is_steam_subscribed(fake, '111')
    app.ProgressorApp.sweep_removed_shells(fake, ['111', '222'], time.monotonic())
    assert not shell.exists(), 'empty shell should be deleted'
    assert real.exists(), 'a folder with files must never be swept'
    assert any('222' in message for message in messages), messages


print('Steam removal smoke passed: Steam removes its own copy, the launcher falls back, and empty leftovers stay hidden')
