"""Export list writes the Active list to a file; Import list... > From export file loads it back through the review."""
import json
from pathlib import Path
import tempfile
from unittest.mock import patch

from smoke_helpers import load_launcher

app = load_launcher('launcher_mod_list_export_test')
app.AUTO_PACK_CHECK = False
app.AUTO_FOLDER_WATCH = False
W = app.WorkshopItem


def mod(folder, name, package):
    (folder / 'About').mkdir(parents=True, exist_ok=True)
    (folder / 'About' / 'About.xml').write_text(f'<ModMetaData><name>{name}</name><packageId>{package}</packageId></ModMetaData>')


with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    for attr in ('SETTINGS_PATH', 'ALWAYS_ENABLED_PATH', 'DISABLED_MODS_PATH', 'LOCAL_METADATA_CACHE_PATH', 'SORT_CACHE_PATH',
                 'ACTION_HISTORY_PATH', 'ACTIVITY_LOG_PATH', 'CACHE_PATH'):
        setattr(app, attr, root / (attr + '.json'))
    data_dir = root / 'AppData'
    app.app_data_dir = lambda: data_dir
    assert app.mod_lists_folder() == data_dir / 'Mod lists', 'Defaults to the launcher\'s own data folder'
    workshop = root / 'workshop'
    local = root / 'Game' / 'Mods'
    local.mkdir(parents=True)
    config = root / 'UserData' / 'Config' / 'ModsConfig.xml'
    config.parent.mkdir(parents=True)
    config.write_text('<ModsConfigData><version>1.6</version><activeMods><li>ludeon.rimworld</li>'
                      '<li>ludeon.rimworld.biotech</li></activeMods></ModsConfigData>')
    mod(workshop / '111', 'Alpha', 't.alpha')
    mod(workshop / '222', 'Bravo', 't.bravo')
    mod(workshop / '444', 'Extra', 't.extra')
    mod(local / 'MyLocal', 'My Local', 't.local')
    app.save_always_enabled_ids({'444'})
    required = {item: W('Core', item, title) for item, title in (('111', 'Alpha'), ('222', 'Bravo'))}
    result = app.scan_with_required(required, workshop, local, config, lambda _m: None)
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
        assert ui.export_list_button.cget('text') == 'Export list'
        assert ui.import_list_button.cget('text') == 'Import list...'
        assert not hasattr(ui, 'sort_button')

        # Export list: the save dialog opens in the Mod lists folder, and the file holds the Active list in order.
        export = data_dir / 'Mod lists' / 'My list.json'
        with patch.object(app.filedialog, 'asksaveasfilename', return_value=str(export)) as ask:
            ui.export_current_list()
        assert ask.call_args.kwargs['initialdir'] == str(data_dir / 'Mod lists')
        assert ask.call_args.kwargs['initialfile'].startswith('Mod list ')
        saved = json.loads(export.read_text(encoding='utf-8'))
        assert saved['format'] == 'progression-launcher-mod-list'
        mods = {entry['packageId']: entry for entry in saved['mods']}
        assert {'ludeon.rimworld', 'ludeon.rimworld.biotech', 't.alpha', 't.bravo', 't.extra'} <= set(mods), mods
        assert 't.local' not in mods, 'Inactive mods are not exported'
        assert mods['t.alpha']['steamId'] == '111' and mods['t.alpha']['name'] == 'Alpha'
        assert mods['ludeon.rimworld']['steamId'] == '' and mods['ludeon.rimworld']['name'] == 'RimWorld'
        assert [entry['packageId'] for entry in saved['mods']] == [p.lower() for p in ui.current_sort_result.package_ids]
        assert any(line.startswith('Saved the Active list (3 mods)') for line in logged), logged
        parsed = app.read_mod_list_export(export)
        assert parsed.package_ids[:1] == ('ludeon.rimworld',) and parsed.steam_ids['t.bravo'] == '222'

        # Cancelling the save dialog writes nothing.
        with patch.object(app.filedialog, 'asksaveasfilename', return_value=''):
            ui.export_current_list()
        assert sorted(p.name for p in export.parent.iterdir()) == ['My list.json']

        # Change the list, then import the file: the review shows the changes and Load list puts them back.
        local_id = next(i for i in result.extra_ids if result.installed_package_ids.get(i) == 't.local')
        assert ui.change_mod_overrides({'222': 'inactive', local_id: 'active'}, None, 'test change')
        reviews = []

        def apply_review(dialog):
            reviews.append(dialog)
            assert dialog.title() == 'Import list from export file'
            assert sorted(dialog.plan.turn_on) == ['222'] and sorted(dialog.plan.turn_off) == [local_id], (dialog.plan.turn_on, dialog.plan.turn_off)
            dialog.apply()

        with patch.object(app.filedialog, 'askopenfilename', return_value=str(export)) as ask, \
                patch.object(ui, 'wait_window', side_effect=apply_review):
            ui.load_list_from_export()
            ui.update()
        assert ask.call_args.kwargs['initialdir'] == str(data_dir / 'Mod lists')
        assert reviews, 'The review opened'
        choices = app.load_mod_choices()
        assert '222' not in choices['inactive'] and local_id not in choices['active'], choices
        assert any(line.startswith('Loaded the mod list from My list') for line in logged), logged

        # Importing it again changes nothing: only a status line.
        with patch.object(app.filedialog, 'askopenfilename', return_value=str(export)), \
                patch.object(ui, 'wait_window', side_effect=AssertionError('no review when nothing changes')):
            ui.load_list_from_export()
        assert 'Import list from export file: Active Mods already match My list.' in logged[-1], logged[-1]

        # A file that isn't a launcher mod list is refused with a message.
        bad = root / 'bad.json'
        bad.write_text('{"hello": 1}')
        with patch.object(app.filedialog, 'askopenfilename', return_value=str(bad)), \
                patch.object(app.messagebox, 'showerror') as shown:
            ui.load_list_from_export()
        assert shown.called and "isn't a mod list" in shown.call_args.args[1]
        ui.destroy()
    assert not errors, errors

print('Mod list export passed: Export list writes the Active list, Import list > From export file loads it back')
