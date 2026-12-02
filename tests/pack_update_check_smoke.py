"""Startup Progression update check: spinner, found state, changes dialog and apply."""
import importlib.util
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch


def dialog_button(dialog, label):
    stack = list(dialog.winfo_children())
    while stack:
        widget = stack.pop()
        stack.extend(widget.winfo_children())
        if widget.winfo_class() == 'TButton' and widget.cget('text') == label:
            return widget
    raise AssertionError(f'No {label} button')

spec = importlib.util.spec_from_file_location('launcher_pack_check_test', Path(__file__).resolve().parents[1] / 'progressor.py')
app = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = app
spec.loader.exec_module(app)
app.AUTO_PACK_CHECK = False
app.AUTO_FOLDER_WATCH = False
app.STEAM_REMOVAL_WAIT_SECONDS = 0.5  # The fake Steam never removes anything itself.

W = app.WorkshopItem
old = {'1': W('Core', '1', 'Alpha'), '2': W('Core', '2', 'Bravo'), '3': W('Core', '3', 'Gone Already', True)}
new = {'1': W('Core', '1', 'Alpha'), '4': W('Cosmetics', '4', 'Delta'), '2': W('Core', '2', 'Bravo', True)}
added, removed = app.pack_changes(old, new)
assert [i.item_id for i in added] == ['4'], added
assert [i.item_id for i in removed] == ['2'], 'A newly deleted entry counts as removed'
assert app.pack_changes(old, dict(old)) == ([], [])
retitled = {k: W(v.collection, v.item_id, v.title + ' (new title)', v.deleted) for k, v in old.items()}
assert app.pack_changes(old, retitled) == ([], []), 'Title changes are not pack changes'

with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    for attr in ('SETTINGS_PATH', 'ALWAYS_ENABLED_PATH', 'DISABLED_MODS_PATH', 'LOCAL_METADATA_CACHE_PATH', 'SORT_CACHE_PATH',
                 'ACTION_HISTORY_PATH', 'ACTIVITY_LOG_PATH', 'CACHE_PATH'):
        setattr(app, attr, root / (attr + '.json'))
    local, workshop, config = root / 'Game/Mods', root / 'Workshop', root / 'Config/ModsConfig.xml'
    local.mkdir(parents=True)
    workshop.mkdir()
    config.parent.mkdir()
    app.save_settings({'workshop_path': str(workshop), 'local_mods_path': str(local), 'mods_config_path': str(config)})
    app.save_collection_cache(old)

    errors = []
    with patch.object(app.ProgressorApp, 'load_installed_on_startup'):
        ui = app.ProgressorApp()
        ui.withdraw()
        ui.report_callback_exception = lambda *error: errors.append(error)
        ui.run_worker = lambda target: target()  # Tk calls from threads need a running mainloop.
        ui.update()
        button = ui.pack_update_button
        assert button.cget('text') == 'Look for Progression updates'
        idle_width = button.winfo_reqwidth()

        # Checking: a spinner replaces the text and keeps the button's width.
        with patch.object(app, 'fetch_required_items', side_effect=lambda *a, **k: (_ for _ in ()).throw(RuntimeError('offline'))):
            ui.start_pack_update_check()
            ui.update_idletasks()
            assert ui.pack_button_state == 'checking'
            assert button.cget('text') == '' and str(button.cget('image')), 'Spinner image replaces the text'
            assert abs(button.winfo_reqwidth() - idle_width) <= 6, (button.winfo_reqwidth(), idle_width)
            ui.update()
            # Offline: back to idle, saved list untouched.
            assert ui.pack_button_state == "idle" and button.cget("text") == "Look for Progression updates", (ui.pack_button_state, button.cget("text"), ui.pack_check_running, errors)
        assert app.load_collection_cache().keys() == old.keys()

        # No changes: stays idle.
        ui.finish_pack_update_check(dict(old), None)
        assert ui.pack_button_state == 'idle' and ui.pending_pack_items is None

        # Changes found: button says so; clicking opens the dialog instead of scanning.
        ui.finish_pack_update_check(new, None)
        ui.update()
        assert button.cget('text') == 'Progression updates found! Click to review'
        assert ui.pending_pack_items is new
        with patch.object(ui, 'start_scan') as scan:
            ui.pack_update_button_clicked()
            ui.update()
            scan.assert_not_called()
        dialog = ui.pack_changes_dialog
        assert isinstance(dialog, app.PackUpdateDialog)
        rows = {row.item_id: row for row in dialog.rows}
        assert set(rows) == {'2', '4'} and 'Gone Already' not in [row.name for row in dialog.rows]
        assert [row.kind for row in dialog.rows] == ['removed', 'added'], 'Removed is listed first'
        assert rows['2'].state == 'none', 'A removed mod that is not installed has nothing to do'
        delta = rows['4']
        assert delta.state == 'todo'
        assert {w.cget('text') for w in delta.widgets['actions'].winfo_children()} == {'Subscribe', 'Download to Local'}
        assert dialog.auto_check.cget('variable') == str(ui.check_pack_on_launch), 'The auto-check setting is in the review'
        assert {'Apply all changes', 'Apply update', 'Not now'} <= {b.cget('text') for b in (dialog.apply_all_button, dialog.apply_button, dialog.later_button)}

        # Not now keeps the found state and the old pack.
        dialog_button(dialog, 'Not now').invoke()
        ui.update()
        assert not dialog.winfo_exists() and ui.pack_button_state == 'found'
        assert set(app.load_collection_cache()) == set(old)

        # Subscribe one mod: spinner while Steam works, a tick once its files arrive. The pack is unchanged.
        ui.pack_update_button_clicked()
        ui.update()
        dialog = ui.pack_changes_dialog
        delta = next(row for row in dialog.rows if row.item_id == '4')
        requests = []
        def fake_steam(game_root, action, ids, **kwargs):
            requests.append((action, list(ids)))
            return {'results': {i: {'result': app.STEAM_RESULT_OK} for i in ids}, 'user': 'tester'}
        dialog.POLL_MS = 20
        with patch.object(app, 'steam_ugc_request', side_effect=fake_steam):
            dialog_button(dialog, 'Subscribe').invoke()
            assert delta.state == 'working' and requests == [('subscribe', ['4'])]
            ui.update()
            assert delta.state == 'working' and 'downloading' in delta.message, 'Waiting for Steam to download'
            assert delta.widgets['icon'].find_all() and not delta.widgets['actions'].winfo_children()
            (workshop / '4' / 'About').mkdir(parents=True)
            (workshop / '4' / 'About' / 'About.xml').write_text('<ModMetaData><name>Delta</name><packageId>t.delta</packageId></ModMetaData>')
            for _ in range(50):
                ui.update(); ui.after(10)
                if delta.state != 'working':
                    break
        assert delta.state == 'done' and delta.done_action == 'subscribe', (delta.state, delta.message)
        assert set(app.load_collection_cache()) == set(old), 'Getting a mod does not apply the update'
        dialog_button(dialog, 'Not now').invoke()
        ui.update()

        # A failed request shows a cross and offers the buttons again.
        ui.pack_update_button_clicked(); ui.update()
        dialog = ui.pack_changes_dialog
        assert next(row for row in dialog.rows if row.item_id == '4').state == 'none', 'Installed now, nothing to do'
        dialog.destroy()
        import shutil
        shutil.rmtree(workshop / '4')
        ui.pack_update_button_clicked(); ui.update()
        dialog = ui.pack_changes_dialog
        delta = next(row for row in dialog.rows if row.item_id == '4')
        with patch.object(app, 'steam_ugc_request', side_effect=RuntimeError('Steam is not running')):
            dialog.start(delta, 'subscribe')
            ui.update()
        assert delta.state == 'failed' and 'Steam is not running' in delta.message
        assert {w.cget('text') for w in delta.widgets['actions'].winfo_children()} == {'Subscribe', 'Download to Local'}
        dialog.destroy(); ui.update()

        # Apply all changes: subscribes to added mods, removes removed ones you didn't pin, then applies.
        (workshop / '2' / 'About').mkdir(parents=True)
        (workshop / '2' / 'About' / 'About.xml').write_text('<ModMetaData><name>Bravo</name><packageId>t.bravo</packageId></ModMetaData>')
        ui.pack_update_button_clicked(); ui.update()
        dialog = ui.pack_changes_dialog
        bravo = next(row for row in dialog.rows if row.item_id == '2')
        assert bravo.state == 'todo'
        assert [w.cget('text') for w in bravo.widgets['actions'].winfo_children()] == ['Unsubscribe and Delete']
        assert 'subscribe to 1 added mod and unsubscribe from and delete 1 removed mod' in dialog.apply_all_tooltip().lower()
        dialog.POLL_MS = 20
        requests.clear()
        captured = {}
        def fake_scan(required, progress):
            captured['ids'] = set(required)
            return app.scan_with_required(required, workshop, local, config, progress)
        def steam_and_arrive(game_root, action, ids, **kwargs):
            if action == 'subscribe':
                for i in ids:
                    (workshop / i / 'About').mkdir(parents=True, exist_ok=True)
                    (workshop / i / 'About' / 'About.xml').write_text(f'<ModMetaData><name>M{i}</name><packageId>t.m{i}</packageId></ModMetaData>')
            return fake_steam(game_root, action, ids)
        with patch.object(app, 'steam_ugc_request', side_effect=steam_and_arrive), \
                patch.object(ui, 'scan_paths_with_required', side_effect=fake_scan):
            dialog.apply_all_button.invoke()
            for _ in range(200):
                ui.update(); ui.after(10)
                if not ui._busy and 'ids' in captured:
                    break
            ui.update()
        assert ('remove', ['2']) not in requests and ('unsubscribe', ['2']) in requests and ('subscribe', ['4']) in requests, requests
        assert not (workshop / '2').exists(), 'Removed mod deleted'
        assert all(row.state == 'done' for row in dialog.rows), [(r.item_id, r.state, r.message) for r in dialog.rows]
        assert captured['ids'] == {'1', '4', '2'}
        assert set(app.load_collection_cache()) == {'1', '4', '2'} and app.load_collection_cache()['2'].deleted
        assert ui.pack_button_state == 'idle' and ui.pending_pack_items is None
        assert button.cget('text') == 'Look for Progression updates'
        assert dialog.winfo_exists() and dialog.heading.cget('text') == 'Progression is up to date' and dialog.apply_button.cget('text') == 'Done'
        dialog.apply_button.invoke(); ui.update()
        assert not dialog.winfo_exists()

        # Clicking the button when idle checks Steam and opens the review straight away; it never applies by itself.
        newest = dict(new); newest['7'] = W('Core', '7', 'Golf')
        with patch.object(app, 'fetch_required_items', return_value=newest), patch.object(ui, 'start_scan') as scan:
            ui.pack_update_button_clicked(); ui.update()
            scan.assert_not_called()
        dialog = ui.pack_changes_dialog
        assert dialog.winfo_exists() and [row.item_id for row in dialog.rows] == ['7']
        assert set(app.load_collection_cache()) == {'1', '4', '2'}
        dialog.destroy()
        with patch.object(app, 'fetch_required_items', return_value=dict(new)):
            ui.pending_pack_items = None; ui.set_pack_button_state('idle')
            ui.pack_update_button_clicked(); ui.update()
        assert button.cget('text') == 'Progression is up to date ✓'

        # Pinned removed mods are kept by Apply all changes.
        app.save_always_enabled_ids({'9'})
        pinned_dialog = ui.show_pack_changes_dialog([], [W('Core', '9', 'India')], applied=False)
        (workshop / '9').mkdir()
        pinned_dialog.destroy()
        pinned_dialog = ui.show_pack_changes_dialog([], [W('Core', '9', 'India')], applied=False)
        india = pinned_dialog.rows[0]
        assert india.state == 'todo' and not pinned_dialog.actionable(india) and 'Pinned to always include' in pinned_dialog.row_note(india)
        pinned_dialog.destroy()
        app.save_always_enabled_ids(set())

        # If another scan already saved the new list, the found state clears itself.
        newer = dict(new)
        newer['5'] = W('Core', '5', 'Echo')
        ui.finish_pack_update_check(newer, None)
        assert ui.pack_button_state == 'found'
        app.save_collection_cache(newer)
        ui.refresh_pack_update_state()
        assert ui.pack_button_state == 'idle'

        # A manual scan that changes the pack shows the same list as information.
        info = ui.show_pack_changes_dialog([W('Core', '6', 'Foxtrot')], [], applied=True)
        ui.update()
        assert info.heading.cget('text') == 'Progression is up to date' and info.apply_button.cget('text') == 'Done'
        assert 'now follow the new Progression' in info.note.cget('text')
        info.destroy()
        ui.update()
        assert not errors, errors
        ui.destroy()

print('pack update check smoke passed')
