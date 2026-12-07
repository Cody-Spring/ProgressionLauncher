"""Load list from save: read a RimWorld save's mod list, then make Active Mods hold exactly those mods."""
from pathlib import Path
import tempfile
import threading
from unittest.mock import patch

from smoke_helpers import load_launcher

app = load_launcher('launcher_load_save_test')
app.AUTO_PACK_CHECK = False
app.AUTO_FOLDER_WATCH = False
W = app.WorkshopItem


def mod(folder, name, package):
    (folder / 'About').mkdir(parents=True, exist_ok=True)
    (folder / 'About' / 'About.xml').write_text(f'<ModMetaData><name>{name}</name><packageId>{package}</packageId></ModMetaData>')


def write_save(path, mods, tail='<game><map>' + 'x' * 2000 + '</map></game></savegame>'):
    ids = ''.join(f'<li>{package}</li>' for package, _, _ in mods)
    steam = ''.join(f'<li>{steam}</li>' for _, steam, _ in mods)
    names = ''.join(f'<li>{name}</li>' for _, _, name in mods)
    path.write_text('<?xml version="1.0" encoding="utf-8"?>\n<savegame><meta><gameVersion>1.6.4633 rev1261</gameVersion>'
                    f'<modIds>{ids}</modIds><modSteamIds>{steam}</modSteamIds><modNames>{names}</modNames></meta>{tail}',
                    encoding='utf-8')


with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    for attr in ('SETTINGS_PATH', 'ALWAYS_ENABLED_PATH', 'DISABLED_MODS_PATH', 'LOCAL_METADATA_CACHE_PATH', 'SORT_CACHE_PATH',
                 'ACTION_HISTORY_PATH', 'ACTIVITY_LOG_PATH', 'CACHE_PATH'):
        setattr(app, attr, root / (attr + '.json'))
    workshop = root / 'workshop'
    local = root / 'Game' / 'Mods'
    local.mkdir(parents=True)
    config = root / 'UserData' / 'Config' / 'ModsConfig.xml'
    config.parent.mkdir(parents=True)
    config.write_text('<ModsConfigData><version>1.6</version><activeMods><li>ludeon.rimworld</li>'
                      '<li>ludeon.rimworld.biotech</li><li>ludeon.rimworld.ideology</li></activeMods></ModsConfigData>')
    saves = root / 'UserData' / 'Saves'
    saves.mkdir()
    assert app.rimworld_saves_folder(config) == saves

    mod(workshop / '111', 'Alpha', 't.alpha')        # Pack, in the save: stays active.
    mod(workshop / '222', 'Bravo', 't.bravo')        # Pack, not in the save: moves to Inactive.
    # 333 is in the pack but not downloaded, and not in the save: moved Inactive so Play Now won't fetch it.
    mod(workshop / '666', 'Disabled One', 't.dis')   # Pack, disabled by you, in the save: comes back.
    mod(workshop / '444', 'Extra', 't.extra')        # Extra in the save (with RimWorld's _steam suffix): moves to Active.
    mod(workshop / '555', 'Pinned', 't.pinned')      # Pinned extra, not in the save: moves to Inactive.
    mod(workshop / '777', 'Other Extra', 't.other')  # Extra, not in the save: stays inactive.
    app.save_disabled_ids({'666'})
    app.save_always_enabled_ids({'555'})

    save = saves / 'Colony One.rws'
    write_save(save, [('ludeon.rimworld', '0', 'Core'), ('ludeon.rimworld.biotech', '0', 'Biotech'),
                      ('t.alpha', '111', 'Alpha'), ('t.dis', '666', 'Disabled One'), ('t.extra_steam', '444', 'Extra'),
                      ('t.faraway', '999', 'Faraway Mod'), ('someone.localthing', '0', 'Local Thing')],
               tail='<game><broken never closed')  # Only the header is read, so a damaged body doesn't matter.
    parsed = app.read_save_mod_list(save)
    assert parsed.package_ids == ('ludeon.rimworld', 'ludeon.rimworld.biotech', 't.alpha', 't.dis', 't.extra', 't.faraway', 'someone.localthing')
    assert parsed.steam_ids == {'t.alpha': '111', 't.dis': '666', 't.extra': '444', 't.faraway': '999'}
    assert parsed.names['t.faraway'] == 'Faraway Mod' and parsed.game_version.startswith('1.6.4633')
    (saves / 'Bad.rws').write_text('<savegame><game/></savegame>')
    try:
        app.read_save_mod_list(saves / 'Bad.rws')
        raise AssertionError('A save without a mod list is refused')
    except ValueError as exc:
        assert "doesn't list the mods" in str(exc)

    required = {item: W('Core', item, title) for item, title in
                (('111', 'Alpha'), ('222', 'Bravo'), ('333', 'Charlie'), ('666', 'Disabled One'))}
    result = app.scan_with_required(required, workshop, local, config, lambda _m: None)
    plan = app.plan_save_mod_list(result, parsed, app.load_mod_choices())
    assert plan.targets == {'222': 'inactive', '333': 'inactive', '666': 'default', '444': 'active', '555': 'default'}, plan.targets
    assert sorted(plan.overridden) == ['555', '666']
    assert plan.active_count == 3 and plan.to_subscribe == {'999': 'Faraway Mod'} and plan.not_found == ['Local Thing']
    assert plan.dlc_unused == ['Ideology'] and plan.dlc_added == []

    app.save_settings({'workshop_path': str(workshop), 'local_mods_path': str(local), 'mods_config_path': str(config)})
    errors, logged = [], []
    with patch.object(app.ProgressorApp, 'load_installed_on_startup'):
        ui = app.ProgressorApp()
        ui.withdraw()
        ui.report_callback_exception = lambda *error: errors.append(error)
        ui.run_busy_worker = lambda _label, target: target()
        real_progress = ui.progress
        ui.progress = lambda message: (logged.append(message), real_progress(message))
        ui.current_result = result
        ui.render_result(result)
        ui.update()
        assert ui.import_list_button.cget('text') == 'Import list...'
        assert [ui.import_list_menu.entrycget(i, 'label') for i in range(2)] == ['From save', 'From export file']

        # The save picker lists saves newest first, with a badge, and skips files it can't read.
        import os, time as _time
        older = saves / 'Old Colony.rws'
        write_save(older, [('ludeon.rimworld', '0', 'Core'), ('t.alpha', '111', 'Alpha'), ('t.bravo', '222', 'Bravo'),
                           ('t.dis', '666', 'Disabled One')])
        os.utime(older, (_time.time() - 3 * 86400, _time.time() - 3 * 86400))
        os.utime(saves / 'Bad.rws', (_time.time() - 60, _time.time() - 60))
        listed = app.list_saves(saves)
        assert [entry.path.name for entry in listed] == ['Colony One.rws', 'Bad.rws', 'Old Colony.rws'], listed
        assert {entry.path.name: bool(entry.error) for entry in listed} == {'Colony One.rws': False, 'Bad.rws': True, 'Old Colony.rws': False}
        assert app.played_text(_time.time() - 30) == 'Just now' and app.played_text(_time.time() - 600) == '10 min ago'
        assert app.played_text(_time.time() - 3 * 86400) == '3 days ago'
        assert app.version_mismatch('1.5.4409 rev1118', '1.6.4633 rev1261') and not app.version_mismatch('1.6.1 rev1', '1.6.4633')

        subscribed, dialogs = [], []
        def fake_steam(game_root, action, ids, **_):
            subscribed.append((action, list(ids)))
            return {'ok': True, 'user': 'Tester', 'results': {i: {'result': app.STEAM_RESULT_OK} for i in ids}}

        def driver(*steps):
            """Stands in for wait_window: runs one step per dialog, in order."""
            queue = list(steps)
            def wait(dialog):
                dialogs.append(dialog)
                dialog.update()
                if isinstance(dialog, app.SavePickerDialog):
                    deadline = _time.monotonic() + 5
                    while dialog.load_future is not None and _time.monotonic() < deadline:
                        dialog.update()
                        _time.sleep(0.01)
                    assert dialog.load_future is None, "Save loading did not finish"
                queue.pop(0)(dialog)
                if dialog.winfo_exists():
                    dialog.destroy()
            return wait

        def pick(name):
            def step(picker):
                assert isinstance(picker, app.SavePickerDialog)
                badges = {row['entry'].path.stem: row['labels'][2].cget('text') for row in picker.rows}
                assert badges['Bad'] == "Can't read" and badges['Colony One'] == '6 differences', badges
                assert picker.selected['entry'].path.stem == 'Colony One', 'Newest readable save is selected'
                picker.search.set('old')
                picker.update()
                assert [row['entry'].path.stem for row in picker.rows if row['visible']] == ['Old Colony']
                assert picker.selected['entry'].path.stem == 'Old Colony'
                picker.search.set('')
                picker.select(next(row for row in picker.rows if row['entry'].path.stem == name))
                picker.choose()
            return step

        def review_step(review):
            assert isinstance(review, app.SaveReviewDialog)
            kinds = {kind: sorted(row.item_id for row in review.rows if row.kind == kind) for kind in ('on', 'off', 'subscribe', 'missing')}
            assert kinds == {'on': ['444', '666'], 'off': ['222', '333', '555'], 'subscribe': ['999'], 'missing': ['Local Thing']}, kinds
            assert '+2 to Active' in review.summary.cget('text') and '1 to subscribe' in review.summary.cget('text'), review.summary.cget('text')
            notes = {row.item_id: row.note for row in review.rows}
            assert 'disabled' in notes['666'] and 'pinned' in notes['555'], notes
            # Keep my pins and disables unticks those two; then untick Bravo by hand.
            review.keep_choices.set(True)
            review.keep_changed()
            review.keep_choices.set(False)
            review.keep_changed()
            bravo = next(row for row in review.rows if row.item_id == '222')
            bravo.checked.set(False)
            review.refresh()
            assert '−2 to Inactive' in review.summary.cget('text'), review.summary.cget('text')
            off = next(section for section in review.sections if section['kind'] == 'off')
            assert '2 of 3' in off['label'].cget('text'), off['label'].cget('text')
            review.apply()

        with patch.object(ui, 'wait_window', side_effect=driver(pick('Colony One'), review_step)), \
                patch.object(app, 'steam_ugc_request', side_effect=fake_steam), \
                patch.object(ui, 'watch_subscription_changes'):
            ui.load_list_from_save()
            ui.update()
        assert dialogs[0].folder == saves, 'Opens on RimWorld\'s Saves folder'
        assert subscribed == [('subscribe', ['999'])], subscribed

        choices = app.load_mod_choices()
        assert choices['active'] == {'444', '999'} and choices['inactive'] == {'333'}, choices
        assert choices['pinned'] == set() and choices['disabled'] == set()
        active = {ui.tree.item(iid, 'values')[1] for iid in ui.tree.get_children('')}
        assert {'Alpha', 'Disabled One', 'Extra', 'Bravo'} <= active and not {'Pinned', 'Other Extra'} & active, active
        assert any('Subscribed to Faraway Mod (999)' in line for line in logged), logged
        assert any(line.startswith('Loaded the mod list from Colony One') and '1 change skipped' in line for line in logged), logged
        ui.undo_last_mod_change()

        # Keep my pins and disables leaves them alone.
        def keep_step(review):
            review.keep_choices.set(True)
            review.keep_changed()
            review.apply()
        with patch.object(ui, 'wait_window', side_effect=driver(pick('Colony One'), keep_step)), \
                patch.object(app, 'steam_ugc_request', side_effect=fake_steam), \
                patch.object(ui, 'watch_subscription_changes'):
            ui.load_list_from_save()
        choices = app.load_mod_choices()
        assert choices['pinned'] == {'555'} and choices['disabled'] == {'666'}, choices
        ui.undo_last_mod_change()

        # Untick everything: Load list is disabled and nothing changes.
        def untick_step(review):
            for section in review.sections:
                if section['check'] is not None:
                    section['all'].set(False)
                    review.section_toggled(section)
            assert review.apply_button.instate(['disabled'])
            review.apply()
            assert review.result is None
        with patch.object(ui, 'wait_window', side_effect=driver(pick('Colony One'), untick_step)):
            ui.load_list_from_save()
        assert app.load_mod_choices()['pinned'] == {'555'}

        # Browse… picks a save from anywhere.
        elsewhere = root / 'Elsewhere.rws'
        write_save(elsewhere, [('ludeon.rimworld', '0', 'Core'), ('t.alpha', '111', 'Alpha'), ('t.bravo', '222', 'Bravo'),
                               ('t.dis', '666', 'Disabled One')])
        def browse_step(picker):
            with patch.object(app.filedialog, 'askopenfilename', return_value=str(elsewhere)) as ask:
                picker.browse()
            assert ask.call_args.kwargs['initialdir'] == str(saves)
        seen = []
        with patch.object(ui, 'wait_window', side_effect=driver(browse_step, lambda review: (seen.append(review.save_name), review.destroy()))):
            ui.load_list_from_save()
        assert seen == ['Elsewhere'], seen

        # Loading the same save again: no popup, just a status line.
        with patch.object(ui, 'wait_window', side_effect=driver(pick('Colony One'), review_step)), \
                patch.object(app, 'steam_ugc_request', side_effect=fake_steam), \
                patch.object(ui, 'watch_subscription_changes'):
            ui.load_list_from_save()
        dialogs.clear()
        logged.clear()
        def pick_again(picker):
            assert {row['entry'].path.stem: row['labels'][2].cget('text') for row in picker.rows}['Colony One'] == '1 difference'
            picker.select(next(row for row in picker.rows if row['entry'].path.stem == 'Colony One'))
            picker.choose()
        def tick_all(review):
            review.apply()
        with patch.object(ui, 'wait_window', side_effect=driver(pick_again, tick_all)):
            ui.load_list_from_save()
        logged.clear()
        dialogs.clear()
        def pick_match(picker):
            assert {row['entry'].path.stem: row['labels'][2].cget('text') for row in picker.rows}['Colony One'] == 'Matches your list'
            picker.select(next(row for row in picker.rows if row['entry'].path.stem == 'Colony One'))
            picker.choose()
        with patch.object(ui, 'wait_window', side_effect=driver(pick_match)):
            ui.load_list_from_save()
        assert len(dialogs) == 1, 'No review popup when nothing changes'
        assert any('already match Colony One' in line and 'Local Thing' in line for line in logged), logged

        # One Ctrl+Z per load puts everything back, pins and disables included.
        ui.undo_last_mod_change()
        ui.undo_last_mod_change()
        choices = app.load_mod_choices()
        assert choices['pinned'] == {'555'} and choices['disabled'] == {'666'} and not choices['active'] and not choices['inactive'], choices

        # Cancelling the picker or the review changes nothing.
        with patch.object(ui, 'wait_window', side_effect=driver(lambda picker: picker.destroy())):
            ui.load_list_from_save()
        with patch.object(ui, 'wait_window', side_effect=driver(pick('Colony One'), lambda review: review.destroy())):
            ui.load_list_from_save()
        assert app.load_mod_choices()['pinned'] == {'555'}

        # The picker is usable and can close while a slow disk read is still running.
        entered, release = threading.Event(), threading.Event()
        def slow_list(_folder):
            entered.set()
            release.wait(5)
            return listed
        def close_loading(picker):
            assert entered.wait(2) and picker.load_future is not None
            picker.update()
            assert 'Loading saves' in picker.where_label.cget('text')
            picker.destroy()
            release.set()
        with patch.object(app, 'list_saves', side_effect=slow_list), patch.object(ui, 'wait_window', side_effect=close_loading):
            ui.load_list_from_save()
        ui.update()

        assert not errors, errors
        ui.destroy()

print('Load list from save passed: save picker badges and search, review checkboxes and keep pins, subscribe in one step, one undo restores')
