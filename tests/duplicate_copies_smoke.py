"""A pack mod installed locally under any folder name is used, not downloaded twice, and duplicate local copies are caught."""
from pathlib import Path
import shutil
import tempfile

from smoke_helpers import load_launcher

app = load_launcher('launcher_duplicate_test')
app.AUTO_PACK_CHECK = False
app.rimworld_is_running = lambda: False


def mod(folder: Path, name: str, package: str) -> None:
    about = folder / 'About'
    about.mkdir(parents=True)
    (about / 'About.xml').write_text(f'<ModMetaData><name>{name}</name><packageId>{package}</packageId></ModMetaData>')


def setup(root: Path):
    for attr in ('SETTINGS_PATH', 'ALWAYS_ENABLED_PATH', 'DISABLED_MODS_PATH', 'LOCAL_METADATA_CACHE_PATH', 'SORT_CACHE_PATH',
                 'ACTION_HISTORY_PATH', 'ACTIVITY_LOG_PATH', 'MOD_SOURCES_PATH', 'LIST_MOVES_PATH'):
        if hasattr(app, attr):
            setattr(app, attr, root / (attr + '.json'))
    app.scanning._local_metadata_cache = None
    app.app_data_dir = lambda: root / 'AppData'
    workshop, local, config = root / 'steamapps/workshop/content/294100', root / 'Game/Mods', root / 'Config/ModsConfig.xml'
    workshop.mkdir(parents=True)
    local.mkdir(parents=True)
    config.parent.mkdir(parents=True)
    config.write_text('<ModsConfigData><version>1.6</version><activeMods><li>ludeon.rimworld</li></activeMods></ModsConfigData>')
    return workshop, local, config


def steam_lists(workshop: Path, ids) -> None:
    body = ''.join(f'"{item_id}"\n{{\n}}\n' for item_id in ids)
    (workshop.parents[1] / 'appworkshop_294100.acf').write_text('"AppWorkshop"\n{\n"WorkshopItemsInstalled"\n{\n' + body + '}\n}\n')


required = {'30000001': app.WorkshopItem('Core', '30000001', 'Oxygen Detector'),
            '30000009': app.WorkshopItem('Core', '30000009', 'Other')}


def quiet(_message):
    return None


# A local copy under its own folder name stands in for the pack entry when Steam's copy isn't loadable.
with tempfile.TemporaryDirectory() as temp:
    workshop, local, config = setup(Path(temp))
    mod(workshop / '30000001', 'Oxygen Detector', 'x.oxygen')
    mod(workshop / '30000009', 'Other', 'x.other')
    mod(local / 'OxygenDetector', 'Oxygen Detector', 'x.oxygen')
    steam_lists(workshop, ['30000009'])
    result = app.scan_with_required(required, workshop, local, config, quiet)
    assert '30000001' in result.ready_ids and not result.missing_ids and not result.unregistered_ids, result
    assert app.download_target_ids(result) == [], 'Nothing to subscribe or download: the mod is installed'
    assert result.item_paths['30000001'] == local / 'OxygenDetector'
    assert result.adopted_local_ids == {'30000001'} and '30000001' not in result.local_steamcmd_ids
    assert app.mod_source(result, '30000001') == 'local'
    assert not [i for i in result.extra_ids if result.installed_package_ids.get(i) == 'x.oxygen'], 'Not listed twice'
    assert not result.duplicate_local_copies

    # The same works with no Workshop folder, once the launcher has read the mod's package ID before.
    shutil.rmtree(workshop / '30000001')
    result = app.scan_with_required(required, workshop, local, config, quiet)
    assert '30000001' in result.ready_ids and not result.missing_ids, result.missing_ids

# Two local copies of one package (a SteamCMD download beside a hand-placed copy) are caught and can be moved out.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    workshop, local, config = setup(root)
    mod(workshop / '30000001', 'Oxygen Detector', 'x.oxygen')
    mod(workshop / '30000009', 'Other', 'x.other')
    mod(local / '30000001', 'Oxygen Detector', 'x.oxygen')
    mod(local / 'OxygenDetector', 'Oxygen Detector', 'x.oxygen')
    steam_lists(workshop, ['30000001', '30000009'])
    result = app.scan_with_required(required, workshop, local, config, quiet)
    kept, extras = result.duplicate_local_copies['x.oxygen']
    assert kept == result.item_paths['30000001'] and len(extras) == 1, result.duplicate_local_copies
    moved = app.move_duplicate_local_copies(result, quiet)
    assert moved == list(extras) and not extras[0].exists() and kept.is_dir()
    backups = list((root / 'AppData/repair_backups').glob('duplicate-local-copies-*/' + extras[0].name))
    assert len(backups) == 1 and (backups[0] / 'About/About.xml').is_file(), 'Moved to backups, not deleted'
    assert not app.scan_with_required(required, workshop, local, config, quiet).duplicate_local_copies

# Two hand-placed copies used to stop the whole scan with an error.
with tempfile.TemporaryDirectory() as temp:
    workshop, local, config = setup(Path(temp))
    mod(workshop / '30000009', 'Other', 'x.other')
    mod(local / 'OxyA', 'Oxygen Detector', 'x.oxygen')
    mod(local / 'OxyB', 'Oxygen Detector', 'x.oxygen')
    steam_lists(workshop, ['30000009'])
    result = app.scan_with_required(required, workshop, local, config, quiet)
    assert set(result.duplicate_local_copies) == {'x.oxygen'}

    # A mod moved to Active that can't load names itself and the reason, not "Always Enabled".
    result.always_enabled_ids |= {'30000077'}
    result.moved_active_ids |= {'30000077'}
    result.required['30000077'] = app.WorkshopItem('Core', '30000077', 'Chronos Pointer')
    try:
        app.prepare_live_launch_config(result, quiet)
    except RuntimeError as exc:
        message = str(exc)
    else:
        raise AssertionError('Launch should stop')
    assert "Chronos Pointer (30000077): moved to Active, but it isn't installed" in message, message
    assert 'Always Enabled' not in message
print('Local copies under any folder name count as installed; duplicate local copies are found and moved to backups')
