"""Local-copy filters and the Reset to Progression button."""
import tempfile
from pathlib import Path
from unittest.mock import patch

from smoke_helpers import load_launcher

app = load_launcher('local_filter_ui_test')
app.AUTO_PACK_CHECK = app.AUTO_FOLDER_WATCH = False

with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    for attr in ('SETTINGS_PATH', 'ALWAYS_ENABLED_PATH', 'DISABLED_MODS_PATH', 'LOCAL_METADATA_CACHE_PATH',
                 'SORT_CACHE_PATH', 'ACTION_HISTORY_PATH', 'ACTIVITY_LOG_PATH', 'CACHE_PATH', 'MOD_SOURCES_PATH'):
        setattr(app, attr, root / (attr + '.json'))
    local, workshop = root / 'Game' / 'Mods', root / 'Workshop'
    local.mkdir(parents=True)
    workshop.mkdir()
    config = root / 'ModsConfig.xml'
    config.write_text('<ModsConfigData><version>1.6</version><activeMods><li>ludeon.rimworld</li></activeMods></ModsConfigData>')
    def mod(folder, name, package):
        about = folder / 'About'
        about.mkdir(parents=True)
        (about / 'About.xml').write_text(f'<ModMetaData><name>{name}</name><packageId>{package}</packageId></ModMetaData>')
    mod(workshop / '101', 'Dual Source', 'test.dual')
    mod(local / '101', 'Dual Source', 'test.dual')
    mod(workshop / '102', 'Steam Only', 'test.steam')
    mod(local / 'Custom', 'Local Only', 'test.local')
    app.save_mod_source_choices({'test.dual': 'steam'})
    required = {'101': app.WorkshopItem('Core', '101', 'Dual Source'),
                '102': app.WorkshopItem('Core', '102', 'Steam Only')}
    app.save_settings({'workshop_path': str(workshop), 'local_mods_path': str(local), 'mods_config_path': str(config)})
    with patch.object(app.ProgressorApp, 'load_installed_on_startup'):
        ui = app.ProgressorApp()
        ui.withdraw()
        result = app.scan_with_required(required, workshop, local, config, lambda _: None)
        ui.current_result = result
        ui.render_result(result)
        ui.update()
        assert result.mod_sources['101'] == 'steam' and '101' in result.dual_source_paths
        local_id = next(item for item in result.installed_ids if item.startswith('local.'))
        assert ui.list_chip_counts['active']['local'] == 1
        assert ui.list_chip_counts['inactive']['local'] == 1
        ui.toggle_symbol_filter('local', 'active')
        assert ui.tree.get_children() == ('active:101',), ui.tree.get_children()
        ui.toggle_symbol_filter('check', 'active')
        assert ui.tree.get_children() == ('active:101',), 'Local copy combines with status'
        ui.toggle_symbol_filter('caution', 'inactive')
        ui.toggle_symbol_filter('local', 'inactive')
        assert ui.inactive_tree.get_children() == (f'inactive:{local_id}',)
        ui.mod_search.set('Steam Only')
        ui.apply_mod_filters()
        assert not ui.tree.get_children(), 'Search combines with local-copy filter'
        ui.clear_mod_filters()
        assert 'active:102' in ui.tree.get_children()
        ui.change_mod_overrides({local_id}, 'active', 'Make active')
        ui.update()
        assert ui.reset_pack_button.winfo_manager()
        assert 'moved' in ui.reset_pack_tooltip()
        title_row = ui.list_chip_rows['active'][0]
        with patch.object(title_row, 'winfo_width', return_value=2000):
            ui.layout_list_chips('active')
            assert ui.reset_pack_button.cget('text') == 'Reset to Progression'
        with patch.object(title_row, 'winfo_width', return_value=220):
            ui.layout_list_chips('active')
            assert ui.reset_pack_button.cget('text') == 'Reset'
        with patch.object(title_row, 'winfo_width', return_value=2000):
            ui.layout_list_chips('active')
            assert ui.reset_pack_button.cget('text') == 'Reset to Progression'
        ui.reset_pack_button.invoke()
        assert not app.load_list_moves()[0], 'Compact/full button keeps the reset action'
        ui.destroy()
print('Local copy filters include Steam-selected dual copies; reset text and action work at each width')
