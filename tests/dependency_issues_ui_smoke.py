"""Missing and inactive dependencies are highlighted and can be filtered."""
import tempfile
from pathlib import Path
from unittest.mock import patch

from smoke_helpers import load_launcher

app = load_launcher('dependency_issues_ui_test')
app.AUTO_PACK_CHECK = app.AUTO_FOLDER_WATCH = False

with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    for attr in ('SETTINGS_PATH', 'ALWAYS_ENABLED_PATH', 'DISABLED_MODS_PATH', 'LOCAL_METADATA_CACHE_PATH',
                 'SORT_CACHE_PATH', 'ACTION_HISTORY_PATH', 'ACTIVITY_LOG_PATH', 'CACHE_PATH', 'MOD_SOURCES_PATH'):
        setattr(app, attr, root / (attr + '.json'))
    mods, workshop = root / 'Game' / 'Mods', root / 'Workshop'
    mods.mkdir(parents=True)
    workshop.mkdir()
    config = root / 'ModsConfig.xml'
    config.write_text('<ModsConfigData><version>1.6</version><activeMods><li>ludeon.rimworld</li></activeMods></ModsConfigData>')
    def mod(item, name, package, extra=''):
        about = mods / item / 'About'
        about.mkdir(parents=True)
        (about / 'About.xml').write_text(f'<ModMetaData><name>{name}</name><packageId>{package}</packageId>{extra}</ModMetaData>')
    mod('101', 'Missing dependency', 'test.missing', '<modDependencies><li><packageId>test.absent</packageId></li></modDependencies>')
    mod('102', 'Inactive dependency', 'test.inactive', '<modDependencies><li><packageId>test.framework</packageId></li></modDependencies>')
    mod('103', 'Optional ordering', 'test.optional', '<loadAfter><li>test.absent</li></loadAfter>')
    mod('104', 'Framework', 'test.framework')
    mod('105', 'Versioned dependency', 'test.versioned', '<modDependenciesByVersion><v1.7><li><packageId>test.future</packageId></li></v1.7></modDependenciesByVersion>')
    mod('107', 'Extra with missing dependency', 'test.extra', '<modDependencies><li><packageId>test.absent</packageId></li></modDependencies>')
    mod('108', 'Inactive with missing dependency', 'test.inactiveextra', '<modDependencies><li><packageId>test.absent</packageId></li></modDependencies>')
    required = {item: app.WorkshopItem('Core', item, name) for item, name in
                [('101', 'Missing dependency'), ('102', 'Inactive dependency'), ('103', 'Optional ordering'), ('105', 'Versioned dependency')]}
    app.save_settings({'workshop_path': str(workshop), 'local_mods_path': str(mods), 'mods_config_path': str(config)})
    with patch.object(app.ProgressorApp, 'load_installed_on_startup'):
        ui = app.ProgressorApp()
        ui.geometry('1280x720')
        result = app.scan_with_required(required, workshop, mods, config, lambda _: None)
        app.save_list_moves({'107'}, set())
        result = app.scan_with_required(required, workshop, mods, config, lambda _: None)
        ui.current_result = result
        ui.render_result(result)
        ui.update()
        assert not ui.tree.item('active:101', 'dependency_issues'), 'Pack warnings are suppressed near a complete pack'
        assert ui.tree.item('active:107', 'dependency_issues'), 'Active extras always warn'
        assert not ui.inactive_tree.item('inactive:108', 'dependency_issues')
        assert not ui.list_chips['inactive']['dependency'].winfo_manager()
        result.required['999'] = app.WorkshopItem('Core', '999', 'Retired pack entry')
        result.replaced_items['999'] = '107'
        ui.render_result(result)
        assert not ui.tree.item('active:107', 'dependency_issues'), 'An active replacement counts as a pack mod'
        del result.required['999']
        del result.replaced_items['999']
        # Exactly 100 unloaded pack mods still suppress warnings; 101 shows them.
        added = {str(2000 + number): app.WorkshopItem('Core', str(2000 + number), 'Not installed') for number in range(101)}
        result.required.update(dict(list(added.items())[:100]))
        ui.render_result(result)
        assert not ui.tree.item('active:101', 'dependency_issues')
        result.required.update(added)
        ui.render_result(result)
        ui.update()
        assert ui.tree.item('active:101', 'dependency_issues')
        assert 'test.absent (missing)' in ui.tree.item('active:101', 'status_text')
        assert 'Framework (inactive)' in ui.tree.item('active:102', 'status_text')
        assert not ui.tree.item('active:103', 'dependency_issues')
        assert not ui.tree.item('active:105', 'dependency_issues')
        assert ui.list_chip_counts['active']['dependency'] == 3
        row_index = ui.tree._index['active:101']
        rectangles = [item for item in ui.tree.body.find_withtag(f'row{row_index}')
                      if ui.tree.body.type(item) == 'rectangle']
        assert any(ui.tree.body.itemcget(item, 'outline') == '#e05252' for item in rectangles)
        ui.tree.selection_set('active:101')
        ui.update()
        assert any(ui.tree.body.itemcget(item, 'outline') == '#e05252'
                   for item in ui.tree.body.find_withtag(f'row{row_index}') if ui.tree.body.type(item) == 'rectangle')
        ui.toggle_symbol_filter('dependency', 'active')
        assert set(ui.tree.get_children()) == {'active:101', 'active:102', 'active:107'}
        assert ui.dependency_status('test.framework')[1] == 'inactive', 'Filtering must not change dependency status'
        ui.toggle_symbol_filter('local', 'active')
        assert set(ui.tree.get_children()) == {'active:101', 'active:102', 'active:107'}, 'Issue and local filters combine'
        ui.clear_mod_filters()
        ui.change_mod_overrides({'104'}, 'active', 'Make active')
        assert not ui.tree.item('active:102', 'dependency_issues'), 'Activating a requirement clears the warning'
        mod('106', 'Restored dependency', 'test.absent')
        result = app.scan_with_required(required, workshop, mods, config, lambda _: None)
        result.required.update(added)
        ui.current_result = result
        ui.render_result(result)
        assert 'Restored dependency (inactive)' in ui.tree.item('active:101', 'status_text')
        ui.change_mod_overrides({'106'}, 'active', 'Make active')
        assert not ui.tree.item('active:101', 'dependency_issues'), 'Installing and activating a requirement clears the warning'
        ui.destroy()
print('Missing and inactive dependency outlines, filters, version rules and updates passed')
