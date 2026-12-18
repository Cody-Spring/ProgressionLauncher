"""Startup Progression update check: spinner, found state, changes dialog and apply."""
from pathlib import Path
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

from smoke_helpers import load_launcher

app = load_launcher('launcher_pack_check_test')
app.AUTO_PACK_CHECK = False
app.AUTO_FOLDER_WATCH = False
app.STEAM_REMOVAL_WAIT_SECONDS = 0.5  # The fake Steam never removes anything itself.

W = app.WorkshopItem
old = {'1': W('Core', '1', 'Alpha'), '2': W('Core', '2', 'Bravo'), '3': W('Core', '3', 'Gone Already', True)}
new = {'1': W('Core', '1', 'Alpha'), '4': W('Cosmetics', '4', 'Delta')}
added, removed = app.pack_changes(old, new)
assert [i.item_id for i in added] == ['4'], added
assert [i.item_id for i in removed] == ['2'], 'A missing ID counts as removed'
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
        assert button.cget('text') == 'Progression updates found'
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
        assert not hasattr(dialog, 'apply_all_button'), 'Do all changes is gone'
        assert [b.cget('text') for b in dialog.bulk_shown] == ['Subscribe to added (1)', 'Download added locally (1)'], \
            'Only the bulk buttons with work show: nothing installed to remove'
        assert {'Apply update', 'Not now'} == {dialog.apply_button.cget('text'), dialog.later_button.cget('text')}
        assert not dialog.search_entry.winfo_manager(), 'Short lists have no search box'
        toggle = dialog.sections[0]['toggle']
        assert toggle.cget('text').startswith('1 not installed') and toggle.cget('text').endswith('\u25be'), \
            'Mods with nothing to do sit under one line'
        assert rows['2'].widgets and rows['2'].widgets['text'].winfo_manager(), 'They start unfolded'
        dialog.toggle_idle(dialog.sections[0])
        assert not dialog.sections[0]['idle_frame'].winfo_manager(), 'Clicking the line folds them away'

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
        assert [w.cget('text') for w in bravo.widgets['actions'].winfo_children()] == ['Disable', 'Unsubscribe and Delete']
        assert 'Subscribed on Steam' in dialog.row_note(bravo)
        assert [b.cget('text') for b in dialog.bulk_shown] == ['Unsubscribe and Delete removed (1)', 'Subscribe to added (1)',
                                                                'Download added locally (1)']
        assert 'unsubscribe from 1 mod' in dialog.remove_all_tooltip().lower()
        dialog.POLL_MS = 20
        requests.clear()
        captured = {}
        # Neither an offline check nor a restored, unavailable member authorizes bulk deletion.
        with patch.object(app, 'steam_ugc_request') as steam, patch.object(ui, 'ask_removal', return_value=True), \
                patch.object(app.messagebox, 'showwarning') as warning:
            with patch.object(app, 'fetch_required_items', side_effect=RuntimeError('offline')) as fetch:
                dialog.remove_all_button.invoke()
                ui.update()
                assert fetch.call_args.kwargs['api_only'] and not fetch.call_args.kwargs['save_cache']
                assert not fetch.call_args.kwargs['fallback_to_cache']
            assert warning.call_count == 1 and bravo.state == 'todo'
            restored = dict(new)
            restored['2'] = W('Core', '2', 'Bravo', True)
            with patch.object(app, 'fetch_required_items', return_value=restored):
                dialog.remove_all_button.invoke()
                ui.update()
            assert warning.call_count == 2 and not dialog.winfo_exists()
            assert ui.pending_pack_items is None and ui.pack_button_state == 'idle'
            steam.assert_not_called()
            assert (workshop / '2').exists() and app.load_collection_cache() == old
        ui.finish_pack_update_check(new, None, interactive=True)
        dialog = ui.pack_changes_dialog
        dialog.POLL_MS = 20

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
            asked = []
            with patch.object(ui, 'ask_removal', side_effect=lambda *a, **k: asked.append(a) or True), patch.object(app, 'fetch_required_items', return_value=new):
                dialog.remove_all_button.invoke()
                ui.update()
            assert len(asked) == 1 and 'Bravo' in asked[0][1], 'Bulk removal uses the launcher\'s removal prompt'
            dialog.subscribe_all_button.invoke()
            for _ in range(200):
                ui.update(); ui.after(10)
                if not dialog.working():
                    break
            assert not dialog.bulk_shown, 'Nothing left to do: no bulk buttons'
            dialog.apply_update(close=False)
            for _ in range(200):
                ui.update(); ui.after(10)
                if not ui._busy and 'ids' in captured:
                    break
            ui.update()
        assert ('remove', ['2']) not in requests and ('unsubscribe', ['2']) in requests and ('subscribe', ['4']) in requests, requests
        assert not (workshop / '2').exists(), 'Removed mod deleted'
        assert all(row.state == 'done' for row in dialog.rows), [(r.item_id, r.state, r.message) for r in dialog.rows]
        assert captured['ids'] == {'1', '4'}
        assert set(app.load_collection_cache()) == {'1', '4'}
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
        assert set(app.load_collection_cache()) == {'1', '4'}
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
        assert india.state == 'todo' and not pinned_dialog.actionable(india) and 'Pinned · keeps loading' in pinned_dialog.row_note(india)
        assert pinned_dialog.remove_all_button not in pinned_dialog.bulk_shown, 'Bulk removal skips pinned mods'
        # Disable keeps the files, unpins it and moves it to Inactive.
        dialog_button(pinned_dialog, 'Disable').invoke()
        ui.update()
        assert india.state == 'done' and india.message == 'Kept · inactive' and (workshop / '9').is_dir()
        assert '9' not in app.load_always_enabled_ids() and '9' in app.load_list_moves()[1]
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
        assert 'already include this change' in info.note.cget('text')
        info.destroy()
        ui.update()
        # A long list: search box, a Stop button that cancels queued mods, clickable names, a remembered size.
        many = [W('Core', str(100 + n), f'Mod {n:02d}') for n in range(30)]
        for item in many:
            (workshop / item.item_id / 'About').mkdir(parents=True)
            (workshop / item.item_id / 'About' / 'About.xml').write_text('<ModMetaData/>')
        # Tk on Windows keeps transient dialogs hidden while their owner is withdrawn.
        ui.deiconify()
        ui.update()
        big = ui.show_pack_changes_dialog([], many, applied=True)
        ui.update()
        assert big.search_entry.winfo_manager(), 'Long lists get a search box'
        assert big.remove_all_button.cget('text') == 'Unsubscribe and Delete removed (30)'
        assert all(row.widgets for row in big.rows), 'Every row is shown, no 40-row cap'
        big.search.set('mod 07')
        ui.update()
        shown = [row.item_id for row in big.rows if row.widgets['text'].winfo_manager()]
        assert shown == ['107'], shown
        big.search.set('')
        ui.update()
        held = []
        big.app.run_worker = lambda target: held.append(target)  # Keep the jobs queued.
        big.start_all(big.rows, 'remove')
        assert big.stop_button in big.bulk_shown and 'Removing' in big.summary.cget('text')
        assert big.summary.cget('text').endswith('0 of 30 done') and big.progress_bar.winfo_manager()
        big.stop()
        ui.update()
        assert all(row.state == 'todo' and row.message == 'Stopped before it started' for row in big.rows)
        assert big.stop_button not in big.bulk_shown and not big.progress_bar.winfo_manager()
        ui.run_worker = lambda target: target()
        with patch.object(app.webbrowser, 'open') as browser:
            big.show_mod(big.rows[0])
            browser.assert_called_once()
        big.geometry('820x640'); ui.update()
        big.close(); ui.update()
        assert app.load_settings().get('review_window_size') == '820x640'
        ui.save_configured_paths()
        assert app.load_settings().get('review_window_size') == '820x640', 'Saving other settings keeps the size'
        again = ui.show_pack_changes_dialog([], many[:1], applied=True)
        ui.update()
        assert (again.winfo_width(), again.winfo_height()) == (820, 640), again.geometry()
        again.destroy()
        assert not errors, errors
        ui.destroy()

print('pack update check smoke passed')
