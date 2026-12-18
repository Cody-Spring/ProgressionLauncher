"""Play Now resolves the game before setup and launches the selected install without Steam."""
from pathlib import Path
import sys
import tempfile
import threading
from unittest.mock import patch

from smoke_helpers import load_launcher

app = load_launcher('standalone_launch')
app.AUTO_PACK_CHECK = app.AUTO_FOLDER_WATCH = False


def game(folder):
    if sys.platform == 'darwin':
        folder = folder / 'RimWorldMac.app' / 'Contents' / 'MacOS'
    binary = folder / app.rimworld_executable_names()[0]
    binary.parent.mkdir(parents=True, exist_ok=True)
    binary.touch()
    binary.chmod(0o755)
    return binary


with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    for attr in ('SETTINGS_PATH', 'ALWAYS_ENABLED_PATH', 'DISABLED_MODS_PATH', 'LOCAL_METADATA_CACHE_PATH',
                 'SORT_CACHE_PATH', 'ACTION_HISTORY_PATH', 'ACTIVITY_LOG_PATH', 'CACHE_PATH', 'MOD_SOURCES_PATH'):
        setattr(app, attr, root / (attr + '.json'))
    config = root / 'Config' / 'ModsConfig.xml'
    config.parent.mkdir()
    config.write_text('<ModsConfigData><version>1.6</version><activeMods/></ModsConfigData>')
    app.save_settings({'mods_config_path': str(config)})
    library = root / 'Steam'
    apps = library / 'steamapps'
    apps.mkdir(parents=True)
    (apps / 'appmanifest_294100.acf').touch()
    binary = game(root / 'Standalone game')
    mods = app.mods_for_executable(binary)
    about = mods / '123' / 'About'
    about.mkdir(parents=True)
    (about / 'About.xml').write_text('<ModMetaData><name>Test</name><packageId>test.pack</packageId></ModMetaData>')
    required = {'123': app.WorkshopItem('Core', '123', 'Test')}
    wrong = root / 'Other.exe'
    wrong.touch()

    with patch.object(app, 'steam_library_paths', return_value=[library]), \
            patch.object(app, 'rimworld_is_running', return_value=False), \
            patch.object(app, 'default_mods_config_path', return_value=config), \
            patch.object(app.ProgressorApp, 'load_installed_on_startup'), \
            patch.object(app, 'fetch_required_items', return_value=required) as fetch, \
            patch.object(app.webbrowser, 'open') as steam, patch.object(app.messagebox, 'showerror') as errors, \
            patch.object(app.filedialog, 'askopenfilename') as picker:
        assert app.steam_rimworld_executable() is None, 'A stale manifest is insufficient'
        ui = app.ProgressorApp()
        ui.withdraw()
        failures = []
        ui.report_callback_exception = lambda *error: failures.append(error)

        def play():
            ui.after(0, ui.play_now)
            def poll():
                if ui._busy:
                    ui.after(20, poll)
                else:
                    ui.quit()
            ui.after(20, poll)
            timeout = ui.after(10000, ui.quit)
            ui.mainloop()
            ui.after_cancel(timeout)
            assert not ui._busy and not failures, failures

        def select(**kwargs):
            assert threading.current_thread() is threading.main_thread()
            return str(binary.parents[2] if sys.platform == 'darwin' else binary)

        with patch.object(app.subprocess, 'Popen') as direct:
            before = config.read_bytes()
            picker.return_value = ''
            play()
            picker.assert_called_once()
            fetch.assert_not_called()
            assert config.read_bytes() == before
            steam.assert_not_called()
            direct.assert_not_called()

            picker.side_effect = select
            play()
            errors.assert_not_called()
            direct.assert_called_once_with([str(binary)], cwd=str(binary.parent))
            steam.assert_not_called()
            assert 'test.pack' in app.existing_active_mods(config)
            assert app.load_settings()['rimworld_path'] == str(binary)
            assert Path(ui.local_mods_path.get()) == mods

            installed = game(apps / 'common' / 'RimWorld')
            assert app.steam_rimworld_executable() == installed
            picker.reset_mock()
            play()
            picker.assert_not_called()
            assert direct.call_count == 2, 'Manual choice overrides detected Steam'
            steam.assert_not_called()

            ui.rimworld_path.set(str(root / 'Moved' / binary.name))
            picker.side_effect = [str(wrong), '']
            play()
            assert picker.call_count == 2 and errors.call_args.args[0] == 'Invalid RimWorld executable'
            assert direct.call_count == 2
            steam.assert_not_called()

            picker.side_effect = select
            ui.choose_rimworld()
            assert app.load_settings()['rimworld_path'] == str(binary)
            ui.auto_detect_paths()
            assert not ui.rimworld_path.get() and not app.load_settings().get('rimworld_path')
            ui.local_mods_path.set(str(mods))
            picker.reset_mock()
            play()
            picker.assert_not_called()
            steam.assert_called_once_with(app.STEAM_RUN_RIMWORLD)
            assert direct.call_count == 2
        ui.destroy()

print('Standalone picker, cancellation, settings, direct launch and Steam detection passed')
