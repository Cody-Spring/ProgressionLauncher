"""Load list from save: read a RimWorld save's mod list, then make Active Mods hold exactly those mods."""
import importlib.util
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('launcher_load_save_test', Path(__file__).resolve().parents[1] / 'progressor.py')
app = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = app
spec.loader.exec_module(app)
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
        assert ui.load_save_button.cget('text') == 'Load list from save'

        asked, subscribed = [], []
        def ask(title, message, **_):
            asked.append((title, message))
            return True
        def fake_steam(game_root, action, ids, **_):
            subscribed.append((action, list(ids)))
            return {'ok': True, 'user': 'Tester', 'results': {i: {'result': app.STEAM_RESULT_OK} for i in ids}}
        with patch.object(app.filedialog, 'askopenfilename', return_value=str(save)) as pick, \
                patch.object(app.messagebox, 'askyesno', side_effect=ask), \
                patch.object(app, 'steam_ugc_request', side_effect=fake_steam), \
                patch.object(ui, 'watch_subscription_changes'):
            ui.load_list_from_save()
            ui.update()
        assert pick.call_args.kwargs['initialdir'] == str(saves), 'Opens in RimWorld\'s Saves folder'
        confirm = asked[0][1]
        assert 'Colony One was saved with' in confirm and 'Move to Active: 2 mods' in confirm and 'Move to Inactive: 3 mods' in confirm, confirm
        assert 'pinned or disabled' in confirm and 'Local Thing' in confirm and 'Ideology' in confirm, confirm
        assert asked[1][0] == 'Subscribe on Steam' and 'Faraway Mod' in asked[1][1]
        assert subscribed == [('subscribe', ['999'])], subscribed

        choices = app.load_mod_choices()
        assert choices['active'] == {'444', '999'} and choices['inactive'] == {'222', '333'}, choices
        assert choices['pinned'] == set() and choices['disabled'] == set()
        active = {ui.tree.item(iid, 'values')[1] for iid in ui.tree.get_children('')}
        assert {'Alpha', 'Disabled One', 'Extra'} <= active and not {'Bravo', 'Pinned', 'Other Extra'} & active, active
        assert any('Subscribed to Faraway Mod (999)' in line for line in logged), logged
        assert any(line.startswith('Loaded the mod list from Colony One') for line in logged), logged

        # Loading the same save again changes nothing.
        asked.clear()
        with patch.object(app.filedialog, 'askopenfilename', return_value=str(save)), \
                patch.object(app.messagebox, 'askyesno', side_effect=ask), \
                patch.object(app.messagebox, 'showinfo') as info:
            ui.load_list_from_save()
        assert not asked and 'already match Colony One' in info.call_args.args[1], (asked, info.call_args)

        # One Ctrl+Z puts everything back, pins and disables included.
        ui.undo_last_mod_change()
        choices = app.load_mod_choices()
        assert choices['pinned'] == {'555'} and choices['disabled'] == {'666'} and not choices['active'] and not choices['inactive'], choices

        # Cancelling the file picker or the confirmation changes nothing.
        with patch.object(app.filedialog, 'askopenfilename', return_value=''):
            ui.load_list_from_save()
        with patch.object(app.filedialog, 'askopenfilename', return_value=str(save)), \
                patch.object(app.messagebox, 'askyesno', return_value=False):
            ui.load_list_from_save()
        assert app.load_mod_choices()['pinned'] == {'555'}

        assert not errors, errors
        ui.destroy()

print('Load list from save passed: save header read, pack and extra mods matched, missing mods subscribed, one undo restores')
