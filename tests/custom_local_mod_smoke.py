"""Exercise a named addon through scan, pin, sort, freeze and stage."""
from pathlib import Path
import sys
import tempfile

from smoke_helpers import load_launcher

app = load_launcher('progressor_custom_smoke')


def write_mod(path, package, after='', name=None):
    (path / 'About').mkdir(parents=True)
    (path / 'About' / 'About.xml').write_text(
        f'<ModMetaData><name>{name or package}</name><packageId>{package}</packageId>'
        f'<loadAfter><li>{after}</li></loadAfter></ModMetaData>', encoding='utf-8')
    (path / 'content.txt').write_text('original', encoding='utf-8')


with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    app.ALWAYS_ENABLED_PATH = root / 'app' / 'always_enabled.json'
    app.DISABLED_MODS_PATH = root / 'app' / 'disabled_mods.json'
    app.LOCAL_METADATA_CACHE_PATH = root / 'app' / 'metadata.json'
    app.SORT_CACHE_PATH = root / 'app' / 'sort.json'
    game = root / 'Game'
    local = game / 'Mods'
    workshop = root / 'Workshop'
    workshop.mkdir()
    addon = local / 'Progressor Random Worlds'
    write_mod(addon, 'sebas.randomworlds', 'ferny.worldbuilder', name='Progressor Random Worlds')
    write_mod(workshop / '12345', 'ferny.worldbuilder')
    (local / 'unfinished folder').mkdir()
    executable = game / ('Contents/MacOS/RimWorldMac' if sys.platform == 'darwin' else 'RimWorldLinux' if sys.platform == 'linux' else 'RimWorldWin64.exe')
    executable.parent.mkdir(parents=True, exist_ok=True)
    executable.write_text('fixture executable', encoding='utf-8')
    executable.chmod(0o755)
    game.joinpath('RimWorldMac').write_text('fixture executable', encoding='utf-8')
    config = root / 'UserData' / 'Config' / 'ModsConfig.xml'
    config.parent.mkdir(parents=True)
    config.write_text('<ModsConfigData><activeMods><li>ludeon.rimworld</li>'
                      '<li>sebas.randomworlds</li><li>ferny.worldbuilder</li>'
                      '</activeMods></ModsConfigData>', encoding='utf-8')
    required = {'12345': app.WorkshopItem('Core', '12345', 'Worldbuilder')}
    scan = lambda: app.scan_with_required(required, workshop, local, config, lambda _: None)
    result = scan()
    custom_id, = result.extra_ids
    assert custom_id.startswith('local.')
    assert result.item_paths[custom_id] == addon
    assert app.extra_mod_label(result, custom_id).startswith('Progressor Random Worlds')
    assert custom_id not in app.extra_mod_label(result, custom_id)
    assert custom_id not in result.local_steamcmd_ids
    assert custom_id not in app.steamcmd_update_target_ids(result)
    assert not app.scan_mod_folder(local)[0], 'Workshop-only scan must ignore named folders'
    assert 'sebas.randomworlds' not in app.build_vanilla_sorted_active_list(result).package_ids
    app.save_always_enabled_ids({custom_id})
    assert app.load_always_enabled_ids() == {custom_id}
    result = scan()
    ordered = app.build_vanilla_sorted_active_list(result).package_ids
    assert ordered.index('ferny.worldbuilder') < ordered.index('sebas.randomworlds')
    app.save_disabled_ids({custom_id})
    assert app.load_disabled_ids() == {custom_id}
    assert custom_id not in scan().disabled_ids, 'Always Enabled takes precedence'
    renamed = addon.with_name('Renamed Addon')
    addon.rename(renamed)
    result = scan()
    assert result.extra_ids == [custom_id], 'Pin identity must survive a folder rename'
    assert custom_id in app.active_mod_item_ids(result)
    for bad_id in ('../oops', 'local.../../oops', 'C:\\oops', 'local.bad', ''):
        assert not app.valid_mod_item_id(bad_id)
# Large folders use concurrent metadata reads, retaining IDs and invalidating changed files.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    app.LOCAL_METADATA_CACHE_PATH = root / 'metadata.json'
    for number in range(80):
        about = root / str(10000000 + number) / 'About'
        about.mkdir(parents=True)
        (about / 'About.xml').write_text(f'<ModMetaData><packageId>test.mod{number}</packageId></ModMetaData>')
    ids, packages, paths = app.scan_mod_folder(root)
    assert len(ids) == 80 and packages['10000000'] == 'test.mod0'
    about = paths['10000000'] / 'About' / 'About.xml'
    about.write_text('<ModMetaData><packageId>test.changed.package</packageId></ModMetaData>')
    ids2, packages2, paths2 = app.scan_mod_folder(root)
    assert ids2 == ids and paths2 == paths and packages2['10000000'] == 'test.changed.package'

print('Custom local mod scan, pin, sort and ID checks passed')
