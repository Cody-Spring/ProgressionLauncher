"""Pack status under PLAY NOW: how the next launch compares with Progression."""
import importlib.util
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('launcher_play_status_test', Path(__file__).resolve().parents[1] / 'progressor.py')
app = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = app
spec.loader.exec_module(app)
app.AUTO_PACK_CHECK = False
app.AUTO_FOLDER_WATCH = False


def fake(pack=('1', '2', '3', '4'), installed=('1', '2', '3', '4'), missing=(), unregistered=(), disabled=(), pinned=(), dlc=()):
    return SimpleNamespace(required={i: app.WorkshopItem('Core', i, f'Mod {i}') for i in pack}, installed_ids=set(installed),
                           missing_ids=list(missing), unregistered_ids=list(unregistered), disabled_ids=set(disabled),
                           always_enabled_ids=set(pinned), dlc_exclusions={i: ('ludeon.rimworld.biotech',) for i in dlc})


cases = [
    (None, 'loading', 'Checking your mods…'),
    (fake(), 'ready', 'Progression pack fully installed!'),
    (fake(installed=('1', '2', '3', '4', 'x', 'y'), pinned=('x', 'y')), 'extras', 'Progression pack fully installed, plus 2 additional mods are Active.'),
    (fake(installed=('1', '2', '3', '4', 'x'), pinned=('x', 'gone')), 'extras', 'Progression pack fully installed, plus 1 additional mod is Active.'),
    (fake(disabled=('2',)), 'changed', '1 mod from the Progression pack is inactive.'),
    (fake(disabled=('2', '3'), installed=('1', '2', '3', '4', 'x'), pinned=('x',)), 'changed', '2 mods from the Progression pack are inactive, and 1 additional mod is Active.'),
    (fake(installed=('1', '2'), missing=('3', '4')), 'download', '2 mods from the Progression pack are missing.'),
    (fake(installed=('1', '2', '3'), unregistered=('3',), missing=('4',)), 'download', '2 mods from the Progression pack are missing.'),
    (fake(installed=('1', '3', 'x'), missing=('4',), disabled=('2',), pinned=('x',)), 'download', '1 mod from the Progression pack is missing, 1 is inactive, and 1 additional mod is Active.'),
    (fake(disabled=('4',), dlc=('4',)), 'ready', 'Progression pack fully installed!'),
]
for result, kind, headline in cases:
    status = app.pack_status(result)
    assert (status.kind, status.headline) == (kind, headline), (status, kind, headline)
dlc_status = app.pack_status(fake(disabled=('4',), dlc=('4',)))
assert any('DLC' in line for line in dlc_status.details) and '3 of 4' in dlc_status.details[1], dlc_status.details
assert 'matches Progression exactly' in app.pack_status(fake()).details[0]

with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    for attr in ('SETTINGS_PATH', 'ALWAYS_ENABLED_PATH', 'DISABLED_MODS_PATH', 'LOCAL_METADATA_CACHE_PATH', 'SORT_CACHE_PATH',
                 'ACTION_HISTORY_PATH', 'ACTIVITY_LOG_PATH', 'CACHE_PATH', 'MOD_SOURCES_PATH'):
        setattr(app, attr, root / (attr + '.json'))
    local, workshop, config = root / 'Game/Mods', root / 'Workshop', root / 'Config/ModsConfig.xml'
    for folder in (local, workshop, config.parent):
        folder.mkdir(parents=True)
    def mod(folder, name, package):
        (folder / 'About').mkdir(parents=True)
        (folder / 'About' / 'About.xml').write_text(f'<ModMetaData><name>{name}</name><packageId>{package}</packageId></ModMetaData>')
    mod(workshop / '80000001', 'Alpha', 'test.alpha')
    mod(workshop / '80000002', 'Bravo', 'test.bravo')
    mod(workshop / '80000009', 'Extra', 'test.extra')
    required = {i: app.WorkshopItem('Core', i, n) for i, n in (('80000001', 'Alpha'), ('80000002', 'Bravo'))}
    app.save_settings({'workshop_path': str(workshop), 'local_mods_path': str(local), 'mods_config_path': str(config)})
    errors = []
    with patch.object(app.ProgressorApp, 'load_installed_on_startup'):
        ui = app.ProgressorApp()
        ui.withdraw()
        ui.report_callback_exception = lambda *error: errors.append(error)
        ui.update()
        line = ui.pack_status_line
        assert line.status_kind == 'loading'
        assert int(ui.play_button.cget('height')) == 42, 'PLAY NOW is back to its plain size'
        result = app.scan_with_required(dict(required), workshop, local, config, lambda _: None)
        ui.current_result = result
        ui.render_result(result)
        ui.update()
        assert (line.status_kind, line.status_text) == ('ready', 'Progression pack fully installed!')
        assert line.find_all() and line.winfo_toplevel() is ui, 'Status is drawn in the window'
        info = line.grid_info()
        assert int(info['row']) == 1 and int(info['column']) + int(info['columnspan']) - 1 == int(ui.play_button.grid_info()['column']), 'Status sits under PLAY NOW'
        assert not ui.missing_panel.winfo_manager(), 'Missing Mods hides when nothing is missing'
        ui.change_mod_overrides({'80000009'}, 'pinned', 'test')
        ui.update()
        assert (line.status_kind, line.status_text) == ('extras', 'Progression pack fully installed, plus 1 additional mod is Active.')
        ui.change_mod_overrides({'80000002'}, 'disabled', 'test')
        ui.update()
        assert line.status_text == '1 mod from the Progression pack is inactive, and 1 additional mod is Active.', line.status_text
        assert '1 of 2 Progression mods will load.' in ui.play_button_tooltip()
        ui.set_busy('Working…')
        ui.update()
        assert not line.winfo_manager() and ui.operation_label.winfo_manager(), 'Busy text replaces the status'
        ui.clear_busy()
        ui.update()
        assert line.winfo_manager() == 'grid'
        line.set_status('download', '123 mods from the Progression pack are missing, 45 are inactive, and 67 additional mods are Active.')
        ui.geometry('960x580'); ui.deiconify(); ui.update()
        texts = [line.itemcget(item, 'text') for item in line.find_all() if line.type(item) == 'text']
        assert texts and all(line.font.measure(text) <= line.winfo_width() for text in texts), texts
        assert ' '.join(texts) == line.status_text, 'The sentence wraps instead of being cut'
        x0, _y0, x1, _y1 = line.bbox('all')
        assert x1 <= line.winfo_width() and x1 >= line.winfo_width() - 4, 'Right-aligned under PLAY NOW'
        ui.current_result = None
        ui.library_summary.set('Library unavailable · Check Locations in Settings › Advanced options')
        assert line.status_text.startswith('Library unavailable'), 'Load problems show in the status line'
        assert not errors, errors
        ui.destroy()

# Wording for every mix of missing, inactive and additional mods.
def status_for(missing=0, inactive=0, extra=0):
    pack = {f'9{i:07d}': app.WorkshopItem('Core', f'9{i:07d}', f'Mod {i}') for i in range(missing + inactive + 3)}
    ids = list(pack)
    extras = {f'7{i:07d}' for i in range(extra)}
    result = SimpleNamespace(required=pack, dlc_exclusions={}, missing_ids=ids[:missing], unregistered_ids=[],
                             disabled_ids=set(ids[missing:missing + inactive]), always_enabled_ids=extras,
                             installed_ids=set(ids[missing:]) | extras)
    return app.pack_status(result)

expected = {
    (0, 0, 0): ('ready', 'Progression pack fully installed!'),
    (3, 0, 0): ('download', '3 mods from the Progression pack are missing.'),
    (1, 0, 0): ('download', '1 mod from the Progression pack is missing.'),
    (0, 3, 0): ('changed', '3 mods from the Progression pack are inactive.'),
    (3, 2, 0): ('download', '3 mods from the Progression pack are missing, 2 are inactive.'),
    (3, 2, 5): ('download', '3 mods from the Progression pack are missing, 2 are inactive, and 5 additional mods are Active.'),
    (3, 0, 5): ('download', '3 mods from the Progression pack are missing, and 5 additional mods are Active.'),
    (0, 1, 1): ('changed', '1 mod from the Progression pack is inactive, and 1 additional mod is Active.'),
    (0, 0, 5): ('extras', 'Progression pack fully installed, plus 5 additional mods are Active.'),
}
for counts, (kind, headline) in expected.items():
    status = status_for(*counts)
    assert (status.kind, status.headline) == (kind, headline), (counts, status.headline)

print('play status smoke passed')
