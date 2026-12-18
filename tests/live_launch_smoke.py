"""Exercise PLAY NOW without Tk, network, Steam or the game."""
import contextlib
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

from smoke_helpers import load_launcher

app = load_launcher('progressor_live_launch')


class Value:
    def __init__(self, value): self.value = value
    def get(self): return self.value


class Harness:
    play_now = app.ProgressorApp.play_now
    play_executable = app.ProgressorApp.play_executable
    rimworld_path = Value('')
    def __init__(self, result, auto_update):
        self.result = result
        self.auto_update_on_launch = Value(auto_update)
        self.steamcmd_path = Value('')
        self.missing_mods_action = Value('ask')
        self.workshop_path = Value(str(workshop))
        self.local_mods_path = Value(str(local))
        self.current_result = None
        self.current_sort_result = None
        self.update_count = 0
        self.renders = []
    def auto_detect_invalid_paths(self): pass
    def progress(self, message): pass
    def scan_paths_with_required(self, required, progress): return self.result
    def apply_updates_before_launch(self, result, required):
        self.update_count += 1
        return result
    def after(self, delay, callback): callback()
    def render_result(self, *args): self.renders.append(args)
    def run_busy_worker(self, label, worker): worker()


with tempfile.TemporaryDirectory() as temp, patch.object(app, 'steam_rimworld_executable', return_value=Path('SteamGame')):
    root = Path(temp)
    app.ALWAYS_ENABLED_PATH = root / 'pins.json'
    app.DISABLED_MODS_PATH = root / 'disabled.json'
    app.LOCAL_METADATA_CACHE_PATH = root / 'metadata.json'
    app.SORT_CACHE_PATH = root / 'sort.json'
    local, workshop = root / 'Mods', root / 'Workshop'
    workshop.mkdir()
    for name, package in [('123', 'test.pack'), ('RandomWorlds', 'sebas.progressorrandomworlds')]:
        about = local / name / 'About'
        about.mkdir(parents=True)
        (about / 'About.xml').write_text(f'<ModMetaData><name>{name}</name><packageId>{package}</packageId></ModMetaData>')
    ids, packages, _ = app.scan_mod_folder(local, include_custom=True)
    addon = next(i for i in ids if packages[i] == 'sebas.progressorrandomworlds')
    app.save_always_enabled_ids({addon})
    required = {'123': app.WorkshopItem('Core', '123', 'Test pack')}
    config = root / 'Config' / 'ModsConfig.xml'
    config.parent.mkdir()
    def reset_config():
        config.write_text('<ModsConfigData><version>1.7</version><activeMods><li>ludeon.rimworld</li><li>test.pack</li></activeMods></ModsConfigData>')
    reset_config()
    result = app.scan_with_required(required, workshop, local, config, lambda _: None)
    with patch.object(app, 'rimworld_is_running', return_value=False), patch.object(app, 'fetch_required_items', return_value=required), patch.object(app.messagebox, 'showerror') as errors:
        for button in ('play_now',):
            for auto_update in (False, True):
                reset_config()
                harness = Harness(result, auto_update)
                def check_launch(url):
                    assert url == app.STEAM_RUN_RIMWORLD
                    assert 'sebas.progressorrandomworlds' in app.existing_active_mods(config), 'Launch happened before pin was written'
                with patch.object(app.webbrowser, 'open', side_effect=check_launch) as launch:
                    getattr(harness, button)()
                    launch.assert_called_once()
                assert harness.update_count == int(auto_update)
                assert len(harness.renders) == 1 and len(harness.renders[0]) == 2, "Successful launch renders once with its prepared sort"
        errors.assert_not_called()
        reset_config()
        with patch.object(app, 'write_mods_config', return_value=config), patch.object(app.webbrowser, 'open') as launch:
            Harness(result, False).play_now()
            launch.assert_not_called()
            assert 'does not match' in errors.call_args.args[1]
        errors.reset_mock()
        result.always_enabled_ids.add('local.missing')
        with patch.object(app.webbrowser, 'open') as launch:
            Harness(result, False).play_now()
            launch.assert_not_called()
            assert 'Unknown local mod: pinned to always load' in errors.call_args.args[1]
            assert 'local.missing' not in errors.call_args.args[1]
        result.always_enabled_ids.remove('local.missing')
    # PLAY NOW with a missing Progression mod: ask, or follow the saved choice.
    required2 = dict(required, **{'456': app.WorkshopItem('Core', '456', 'Missing mod')})
    def rescan(*_args):
        return app.scan_with_required(required2, workshop, local, config, lambda _: None)

    class MissingHarness(Harness):
        subscribe_missing_before_launch = app.ProgressorApp.subscribe_missing_before_launch
        subscribe_batch = app.ProgressorApp.subscribe_batch
        fast_subscribe = Value(False)
        def __init__(self, action, answer=None):
            super().__init__(rescan(), False)
            self.missing_mods_action = Value(action)
            self.answer, self.asked, self.downloads = answer, [], 0
        def scan_paths_with_required(self, required, progress): return rescan()
        def ask_missing_mods_action(self, result, ids):
            self.asked.append(list(ids))
            return self.answer
        def download_with_unavailable_review(self, result, snapshot):
            self.downloads += 1
            return result
        def mod_change_name(self, item_id): return item_id
        def update_busy_download_progress(self, *args): pass

    with patch.object(app, 'rimworld_is_running', return_value=False), patch.object(app, 'fetch_required_items', return_value=required2), \
         patch.object(app.messagebox, 'showerror') as errors:
        reset_config()
        before = config.read_bytes()
        harness = MissingHarness('ask', None)
        with patch.object(app.webbrowser, 'open') as launch:
            harness.play_now()
            launch.assert_not_called()
        assert harness.asked == [['456']] and config.read_bytes() == before, 'Cancel at the prompt changes nothing'
        errors.assert_not_called()

        harness = MissingHarness('ask', 'ignore')
        with patch.object(app.webbrowser, 'open') as launch:
            harness.play_now()
            launch.assert_called_once_with(app.STEAM_RUN_RIMWORLD)
        assert 'test.pack' in app.existing_active_mods(config), 'Launch anyway writes the mods that are installed'
        errors.assert_not_called()

        harness = MissingHarness('ignore')
        with patch.object(app.webbrowser, 'open') as launch:
            harness.play_now()
            launch.assert_called_once()
        assert not harness.asked, "A saved choice doesn't ask again"

        harness = MissingHarness('download')
        with patch.object(app.webbrowser, 'open') as launch:
            harness.play_now()
            launch.assert_not_called()
        assert harness.downloads == 1 and not harness.asked and 'still missing' in errors.call_args.args[1]
        errors.reset_mock()

        harness = MissingHarness('subscribe')
        repaired_workshop = root / 'RepairedWorkshop'
        repaired_local = root / 'RepairedGame' / 'Mods'
        def repair_paths():
            harness.workshop_path.value = str(repaired_workshop)
            harness.local_mods_path.value = str(repaired_local)
        harness.auto_detect_invalid_paths = repair_paths
        with patch.object(harness, 'subscribe_missing_before_launch', return_value=harness.result) as subscribe:
            harness.play_now()
        assert subscribe.call_args.args[2] == repaired_workshop
        assert subscribe.call_args.args[3] == app.rimworld_game_root_from_mods_path(repaired_local)
        errors.reset_mock()

        harness = MissingHarness('subscribe')
        with patch.object(app, 'steam_ugc_request', return_value={'results': {}, 'user': 'Tester'}) as steam, patch.object(app.webbrowser, 'open') as launch:
            harness.play_now()
            launch.assert_not_called()
            assert steam.call_args.args[1:] == ('subscribe', ['456'])
        assert 'Steam could not subscribe' in errors.call_args.args[1] and '456' in errors.call_args.args[1]
        assert 'still downloading' not in errors.call_args.args[1], 'A rejected request is not a slow download'
        errors.reset_mock()

        # An accepted request with no files is different from a failed subscription.
        harness = MissingHarness('subscribe')
        with patch.object(app, 'STEAM_DOWNLOAD_WAIT_SECONDS', 0), \
                patch.object(app, 'steam_ugc_request', return_value={'results': {'456': {'result': 1}}}), \
                patch.object(app.webbrowser, 'open') as launch:
            harness.play_now()
            launch.assert_not_called()
        assert '1 mod is still not ready' in errors.call_args.args[1]
        assert 'Check Steam Downloads' in errors.call_args.args[1]
        errors.reset_mock()

        def subscribed(game_root, action, ids):
            about = workshop / '456' / 'About'
            about.mkdir(parents=True)
            (about / 'About.xml').write_text('<ModMetaData><name>Missing mod</name><packageId>test.missing</packageId></ModMetaData>')
            return {'results': {'456': {'result': app.STEAM_RESULT_OK}}, 'user': 'Tester'}
        harness = MissingHarness('subscribe')
        with patch.object(app, 'steam_ugc_request', side_effect=subscribed), patch.object(app.webbrowser, 'open') as launch:
            harness.play_now()
            launch.assert_called_once_with(app.STEAM_RUN_RIMWORLD)
        assert 'test.missing' in app.existing_active_mods(config), 'Subscribing waits for Steam, then launches with the mod'
        errors.assert_not_called()

    with patch.object(app, 'rimworld_is_running', return_value=True), patch.object(app.messagebox, 'showinfo'), patch.object(app.webbrowser, 'open') as launch:
        reset_config()
        before = config.read_bytes()
        Harness(result, False).play_now()
        launch.assert_not_called()
        assert config.read_bytes() == before
    app.write_mods_config(result, lambda _: None)
    with patch.object(app, 'backup_file', side_effect=AssertionError('Identical config should not be backed up')):
        app.write_mods_config(result, lambda _: None)

    mixed = SimpleNamespace(required_order=['101', '102', '103', '104'],
                            local_steamcmd_ids={'101', '104'}, disabled_ids={'104'},
                            always_enabled_ids=set(), missing_ids=['102'], unregistered_ids=[], local_mods_path=local)
    ui = SimpleNamespace(
        progress=lambda _: None, after=lambda _, fn: fn(),
        show_activity=lambda: None, steamcmd_path=SimpleNamespace(set=lambda _: None),
        save_configured_paths=lambda: None, update_busy_check_progress=lambda *_: None,
        update_busy_download_progress=lambda *_: None, scan_paths_with_required=lambda *_: mixed,
        stoppable_downloads=lambda: contextlib.nullcontext(None),
    )
    with patch.object(app, 'fetch_remote_update_times', side_effect=[{'101': 2}, {'102': 2}]) as check, \
         patch.object(app, 'find_or_install_steamcmd', return_value=root / 'steamcmd'), \
         patch.object(app, 'workshop_outdated_ids', return_value=(['101'], [])), \
         patch.object(app, 'reuse_current_workshop_copies', return_value=[]), \
         patch.object(app, 'parse_steamcmd_update_times', return_value={'101': 1}), \
         patch.object(app, 'run_steamcmd_downloads') as downloads:
        app.ProgressorApp.apply_updates_before_launch(ui, mixed, {})
        assert [call.args[0] for call in check.call_args_list] == [['101'], ['102']]
        downloads.assert_called_once()
        assert downloads.call_args.kwargs['targets'] == ['101', '102']

        check.side_effect = [{'101': 2}, {}]
        downloads.reset_mock()
        app.ProgressorApp.apply_updates_before_launch(ui, mixed, {})
        assert downloads.call_args.kwargs['targets'] == ['101'], 'Unknown missing mod must keep its separate review path'
print('PLAY NOW applies and verify pins with auto-update on/off; failures block launch; running game remains untouched; missing mods ask, subscribe, download or launch anyway.')
