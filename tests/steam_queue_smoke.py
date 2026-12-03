"""Steam queue: Steam actions clicked while one runs wait in a queue, same-kind clicks run as one batch,
the later choice for a mod wins, queued mods are marked, and Unsubscribe and Delete can stop asking."""
import importlib.util
from pathlib import Path
import sys
import tempfile
import threading
import time
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('launcher_steam_queue_test', Path(__file__).resolve().parents[1] / 'progressor.py')
app = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = app
spec.loader.exec_module(app)
app.AUTO_PACK_CHECK = False
app.AUTO_FOLDER_WATCH = False
app.STEAM_REMOVAL_WAIT_SECONDS = 0.2


def mod(folder, name, package):
    (folder / 'About').mkdir(parents=True)
    (folder / 'About' / 'About.xml').write_text(f'<ModMetaData><name>{name}</name><packageId>{package}</packageId></ModMetaData>')


def pump(ui, until, seconds=10):
    deadline = time.monotonic() + seconds
    while not until():
        assert time.monotonic() < deadline, 'timed out'
        ui.update()
        time.sleep(0.01)


with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    workshop, local = root / 'workshop', root / 'Mods'
    workshop.mkdir()
    local.mkdir()
    for attr in ('SETTINGS_PATH', 'ALWAYS_ENABLED_PATH', 'DISABLED_MODS_PATH', 'LOCAL_METADATA_CACHE_PATH', 'SORT_CACHE_PATH',
                 'ACTION_HISTORY_PATH', 'ACTIVITY_LOG_PATH', 'CACHE_PATH'):
        setattr(app, attr, root / (attr + '.json'))
    config = root / 'Config' / 'ModsConfig.xml'
    config.parent.mkdir()
    config.write_text('<ModsConfigData><version>1.6</version><activeMods><li>ludeon.rimworld</li></activeMods></ModsConfigData>')
    app.save_settings({'workshop_path': str(workshop), 'local_mods_path': str(local), 'mods_config_path': str(config)})
    for number in range(901, 906):
        mod(workshop / str(number), f'Mod {number}', f'test.mod{number}')

    errors = []
    with patch.object(app.ProgressorApp, 'load_installed_on_startup'):
        ui = app.ProgressorApp()
        ui.withdraw()
        ui.report_callback_exception = lambda *error: errors.append(error)
        result = app.scan_with_required({}, workshop, local, config, lambda _m: None)
        ui.current_result = result
        ui.render_result(result)
        ui.update()
        assert ui.confirm_removal.get(), 'Asks before Unsubscribe and Delete by default'

        # "Don't ask again" turns the confirmation off and saves it; Settings has the switch.
        class AutoYes(app.RemoveConfirmDialog):
            def __init__(self, *args):
                super().__init__(*args)
                self.dont_ask.set(True)
                self.after(20, self.confirm)
        with patch.object(app, 'RemoveConfirmDialog', AutoYes):
            assert ui.ask_removal('Unsubscribe and Delete', 'Sure?') is True
        assert not ui.confirm_removal.get() and app.load_settings()['confirm_removal'] is False

        def select(number):
            ui.inactive_tree.selection_set(f'inactive:{number}')
            ui.mod_selection_changed(ui.inactive_tree)

        outcome = {}
        def scenario():
            try:
                calls, started, gate = [], threading.Event(), threading.Event()
                def fake_steam(game_root, action, ids, **_):
                    calls.append((action, list(ids)))
                    if len(calls) == 1:
                        started.set()
                        assert gate.wait(10)
                    return {'ok': True, 'user': 'Tester', 'results': {i: {'result': app.STEAM_RESULT_OK} for i in ids}}

                with patch.object(app, 'steam_ugc_request', side_effect=fake_steam), \
                        patch.object(ui, 'watch_subscription_changes') as watch, patch.object(ui, 'sweep_removed_shells') as sweep:
                    select(901)
                    ui.remove_selected_mods()
                    pump(ui, started.is_set)
                    assert ui._busy and ui.steam_runner_active

                    # While Steam works on 901, more clicks queue instead of being refused.
                    select(902)
                    ui.build_mod_context_menu(ui.inactive_tree)
                    menu = {ui.mod_context_menu.entrycget(i, 'label'): ui.mod_context_menu.entrycget(i, 'state')
                            for i in range(ui.mod_context_menu.index('end') + 1) if ui.mod_context_menu.type(i) == 'command'}
                    assert menu.get('Unsubscribe and Delete') == 'normal', menu
                    assert menu.get('Make active') == 'disabled', 'Other changes still wait for the queue'
                    assert str(ui.subscribe_button.cget('state')) == 'normal'
                    ui.remove_selected_mods()
                    select(903)
                    ui.remove_selected_mods()
                    select(905)
                    ui.remove_selected_mods()
                    ui.run_steam_subscription('subscribe', ['999', '903'])  # 903: the later choice replaces the queued delete
                    assert [(job.kind, job.item_ids) for job in ui.steam_queue] == [('remove', ['902', '905']), ('subscribe', ['999', '903'])], ui.steam_queue
                    assert ui.steam_queue[0].subscribed == {'902', '905'}

                    # Queued and running mods are marked; Remove from queue takes one back out.
                    ui.update()
                    assert ui.inactive_tree.item('inactive:902', 'status') == 'waiting'
                    assert ui.inactive_tree.item('inactive:902', 'status_text') == 'Queued · Unsubscribe and Delete'
                    assert ui.inactive_tree.item('inactive:901', 'status_text') == 'In progress · Unsubscribe and Delete'
                    assert ui.inactive_tree.item('inactive:903', 'status_text') == 'Queued · Subscribe on Steam'
                    select(905)
                    assert 'Remove from queue' in [label for group in ui.mod_context_actions(ui.inactive_tree) for label, _ in group]
                    ui.unqueue_selected()
                    assert [(job.kind, job.item_ids) for job in ui.steam_queue] == [('remove', ['902']), ('subscribe', ['999', '903'])]
                    assert ui.busy_message.get().endswith('· 3 queued'), ui.busy_message.get()

                    # Quitting with work queued asks first.
                    with patch.object(app.messagebox, 'askyesno', return_value=False) as ask, patch.object(ui, 'destroy') as destroy:
                        ui.close_app()
                    ask.assert_called_once()
                    destroy.assert_not_called()

                    gate.set()
                    pump(ui, lambda: not ui._busy)
                    ui.update()
                outcome.update(calls=calls, watch=watch, sweep=sweep)
            except BaseException as exc:  # noqa: B902 - reported after the loop
                outcome['error'] = exc
            finally:
                ui.quit()
        ui.after(0, scenario)
        ui.mainloop()
        if 'error' in outcome:
            raise outcome['error']
        calls, watch, sweep = outcome['calls'], outcome['watch'], outcome['sweep']
        assert calls == [('unsubscribe', ['901']), ('unsubscribe', ['902']), ('subscribe', ['999', '903'])], calls
        assert not (workshop / '901').exists() and not (workshop / '902').exists()
        assert (workshop / '903').is_dir() and (workshop / '905').is_dir(), 'Replaced and unqueued mods are untouched'
        watched = {call.args[0]: call.args[1] for call in watch.call_args_list}
        assert watched == {'subscribe': ['999', '903'], 'unsubscribe': ['901', '902']}, watch.call_args_list
        assert len(watch.call_args_list) == 2, 'One refresh per kind, once the queue is empty'
        sweep.assert_called_once()
        assert not ui.steam_queue and not ui.steam_runner_active
        assert ui.inactive_tree.item('inactive:905', 'status') != 'waiting'
        assert not errors, errors
        ui.destroy()

print('Steam queue smoke passed: clicks queue while Steam works, batch by kind, later choice wins, marks, and Don\'t ask again')
