"""Mods installed from the Workshop and locally list once, and the chosen copy reaches ModsConfig.xml."""
from pathlib import Path
import tempfile
from unittest.mock import patch

from smoke_helpers import load_launcher

app = load_launcher('launcher_source_test')
app.AUTO_PACK_CHECK = False

with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    for attr in ('SETTINGS_PATH', 'ALWAYS_ENABLED_PATH', 'DISABLED_MODS_PATH', 'LOCAL_METADATA_CACHE_PATH', 'SORT_CACHE_PATH', 'ACTION_HISTORY_PATH', 'ACTIVITY_LOG_PATH', 'MOD_SOURCES_PATH'):
        setattr(app, attr, root / (attr + '.json'))
    local, workshop, config = root / 'Game/Mods', root / 'Workshop', root / 'Config/ModsConfig.xml'
    config.parent.mkdir(parents=True)
    config.write_text('<ModsConfigData><version>1.6</version><activeMods><li>ludeon.rimworld</li></activeMods></ModsConfigData>')

    def mod(folder: Path, name: str, package: str) -> None:
        about = folder / 'About'
        about.mkdir(parents=True)
        (about / 'About.xml').write_text(f'<ModMetaData><name>{name}</name><packageId>{package}</packageId></ModMetaData>')

    mod(workshop / '20000001', 'Harmony', 'test.harmony')
    mod(local / 'HarmonyDev', 'Harmony (dev copy)', 'test.harmony')            # custom local copy, same package
    mod(workshop / '20000002', 'Framework', 'test.framework')
    mod(local / '20000002', 'Framework', 'test.framework')                     # SteamCMD copy, same ID
    mod(local / 'OnlyLocal', 'Only Local', 'test.onlylocal')
    required = {'20000001': app.WorkshopItem('Core', '20000001', 'Harmony'),
                '20000002': app.WorkshopItem('Core', '20000002', 'Framework')}
    app.save_settings({'workshop_path': str(workshop), 'local_mods_path': str(local), 'mods_config_path': str(config)})

    result = app.scan_with_required(required, workshop, local, config, lambda _: None)
    assert set(result.dual_source_paths) == {'20000001', '20000002'}
    assert result.mod_sources == {'20000001': 'local', '20000002': 'local'}, 'Local copy stays the default, as RimWorld loads it'
    assert result.item_paths['20000001'] == local / 'HarmonyDev'
    assert not [i for i in result.installed_ids if i.startswith('local.') and result.installed_package_ids.get(i) == 'test.harmony'], 'The duplicate local copy is not a separate mod'
    assert any(result.installed_package_ids.get(i) == 'test.onlylocal' for i in result.extra_ids)
    assert app.mod_source(result, '20000001') == 'local'

    errors = []
    with patch.object(app.ProgressorApp, 'load_installed_on_startup'):
        ui = app.ProgressorApp()
        ui.withdraw()
        ui.report_callback_exception = lambda *error: errors.append(error)
        ui.current_result = result
        ui.render_result(result)
        ui.update()
        assert ui.tree.item('active:20000001', 'dual') and ui.tree.item('active:20000001', 'source') == 'local'
        assert 'local folder copy' in ui.tree.item('active:20000001', 'tooltip')
        assert ui.tree.item('active:20000001', 'category') == 'pack'
        app.write_mods_config(result, lambda _: None)
        assert '<li>test.harmony</li>' in config.read_text()
        ui.update_pending_badge()
        assert ui.save_button.instate(['disabled'])

        ui.toggle_mod_source('active:20000001')
        ui.update()
        assert ui.save_button.instate(['!disabled']), 'Switching to the Steam copy changes the saved package ID'
        assert app.load_mod_source_choices() == {'test.harmony': 'steam'}
        assert result.item_paths['20000001'] == workshop / '20000001'
        assert ui.tree.item('active:20000001', 'source') == 'steam'
        app.write_mods_config(result, lambda _: None)
        text = config.read_text()
        assert '<li>test.harmony_steam</li>' in text and '<li>test.framework</li>' in text, text
        assert 'test.harmony' in app.existing_active_mods(config) and 'test.harmony_steam' not in app.existing_active_mods(config)

        rescanned = app.scan_with_required(required, workshop, local, config, lambda _: None)
        assert rescanned.mod_sources['20000001'] == 'steam', 'Choice survives a rescan'
        assert rescanned.item_paths['20000001'] == workshop / '20000001'
        ui.current_result = rescanned
        ui.render_result(rescanned)
        ui.toggle_mod_source('active:20000001')
        assert rescanned.mod_sources['20000001'] == 'local' and rescanned.item_paths['20000001'] == local / 'HarmonyDev'
        ui.update()
        assert not errors, errors
        ui.destroy()
print('Dual-source mods list once, default to the local copy, switch by icon, persist, and write the _steam package ID')
