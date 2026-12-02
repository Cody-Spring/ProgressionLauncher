"""Collection entries Steam reports as deleted are remembered, not listed and not required."""
import importlib.util
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('launcher_deleted_test', Path(__file__).resolve().parents[1] / 'progressor.py')
app = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = app
spec.loader.exec_module(app)

with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    for attr in ('SETTINGS_PATH', 'ALWAYS_ENABLED_PATH', 'DISABLED_MODS_PATH', 'LOCAL_METADATA_CACHE_PATH', 'SORT_CACHE_PATH', 'ACTION_HISTORY_PATH', 'ACTIVITY_LOG_PATH', 'MOD_SOURCES_PATH', 'CACHE_PATH'):
        setattr(app, attr, root / (attr + '.json'))

    def fake_api(url, params):
        if url == app.COLLECTION_DETAILS_URL:
            return {'response': {'collectiondetails': [{'children': [
                {'publishedfileid': '3667753684', 'filetype': 0},
                {'publishedfileid': '2792624577', 'filetype': 0},
                {'publishedfileid': '2792624578', 'filetype': 0}]}]}}
        details = []
        for key, item_id in params.items():
            if not key.startswith('publishedfileids'): continue
            if item_id == '3667753684':
                details.append({'publishedfileid': item_id, 'result': 1, 'consumer_app_id': 294100, 'title': 'Double Tents [FORKED RELISTED]'})
            else:
                details.append({'publishedfileid': item_id, 'result': 9})
        return {'response': {'publishedfiledetails': details}}

    with patch.object(app, 'post_steam_api', side_effect=fake_api):
        items = app.fetch_collection_items_api('Content', '3521319712')
    by_id = {item.item_id: item for item in items}
    assert by_id['2792624577'].deleted and not by_id['3667753684'].deleted
    app.save_collection_cache(by_id)
    assert app.load_collection_cache()['2792624577'].deleted, 'Deleted flag survives the cache'

    # A later fetch that cannot reach the details API keeps the remembered flag.
    def no_details(url, params):
        if url == app.COLLECTION_DETAILS_URL: return fake_api(url, params)
        raise app.urllib.error.URLError('offline')
    with patch.object(app, 'post_steam_api', side_effect=no_details):
        offline = {i.item_id: i for i in app.fetch_collection_items_api('Content', '3521319712', app.load_collection_cache())}
    assert offline['2792624577'].deleted and offline['3667753684'].title

    local, workshop, config = root / 'Mods', root / 'Workshop', root / 'Config/ModsConfig.xml'
    config.parent.mkdir(parents=True); local.mkdir()
    config.write_text('<ModsConfigData><version>1.6</version><activeMods><li>ludeon.rimworld</li></activeMods></ModsConfigData>')
    for item_id, package in (('3667753684', 'mosi.vfec.doubletents'), ('2792624578', 'old.installed')):
        about = workshop / item_id / 'About'; about.mkdir(parents=True)
        (about / 'About.xml').write_text(f'<ModMetaData><name>{package}</name><packageId>{package}</packageId></ModMetaData>')
    messages = []
    result = app.scan_with_required(by_id, workshop, local, config, messages.append)
    assert '2792624577' not in result.required and '2792624577' not in result.missing_ids, 'Deleted, uninstalled entry is ignored'
    assert '2792624578' in result.required, 'A deleted entry you still have installed keeps working'
    assert any('2792624577' in m and 'deleted' in m for m in messages)
    # A known replacement whose own upload is deleted is dropped with the retired entry.
    snapshot = dict(by_id)
    snapshot['3798550797'] = app.WorkshopItem('Core', '3798550797', '', True)
    snapshot['3778487830'] = app.WorkshopItem('Core', '3778487830', '', True)
    retired = app.scan_with_required(snapshot, workshop, local, config, lambda _: None)
    assert '3778487830' not in retired.required and '3778487830' not in retired.missing_ids
    assert '3798550797' not in retired.replaced_items and '3798550797' not in retired.missing_ids
    app.verify_merged_replacements(retired)
    # An installed copy of the retired upload is the pack's edition once the replacement is deleted.
    about = workshop / '3798550797' / 'About'; about.mkdir(parents=True)
    (about / 'About.xml').write_text('<ModMetaData><name>StarFix - Continued</name><packageId>guppyfacesarecute.starfix</packageId></ModMetaData>')
    snapshot['3798550797'] = app.WorkshopItem('Core', '3798550797', 'StarFix - Continued', True)
    kept = app.scan_with_required(snapshot, workshop, local, config, lambda _: None)
    assert '3798550797' in kept.required and '3798550797' in kept.ready_ids and '3798550797' not in kept.extra_ids
    app.save_always_enabled_ids({'2792624577'})
    pinned = app.scan_with_required(by_id, workshop, local, config, lambda _: None)
    assert '2792624577' in pinned.missing_ids, 'An explicit pin is still reported'
print('Deleted collection entries and deleted replacements are detected, cached, ignored when uninstalled, kept when installed or pinned')
