"""Steam membership must be confirmed before a partial pack can be saved or reviewed."""
from pathlib import Path
import tempfile
from unittest.mock import patch

from smoke_helpers import load_launcher

app = load_launcher('launcher_membership_test')
ids = [str(i) for i in range(1000, 1150)]
old = {i: app.WorkshopItem('Core', i, 'Mod ' + i) for i in ids}


def check(*responses, unavailable=False, **options):
    replies = iter(responses)

    def steam(url, params):
        if url == app.COLLECTION_DETAILS_URL:
            members = next(replies)
            if isinstance(members, Exception):
                raise members
            children = [{'publishedfileid': i, 'filetype': 0} for i in members]
            return {'response': {'collectiondetails': [{'result': 1, 'children': children}]}}
        details = [{'publishedfileid': i, 'result': 9 if unavailable and i in ids[:100] else 1,
                    'consumer_app_id': app.APP_ID, 'title': old[i].title}
                   for key, i in params.items() if key.startswith('publishedfileids')]
        return {'response': {'publishedfiledetails': details}}

    with patch.object(app, 'post_steam_api', side_effect=steam), patch.object(app, 'fetch_url') as pages:
        fresh = app.fetch_required_items(lambda _: None, **options)
        pages.assert_not_called()
        assert list(replies) == [], 'Expected Steam membership to be rechecked'
        return fresh


with tempfile.TemporaryDirectory() as temp, patch.object(app, 'COLLECTIONS', {'Core': '123'}):
    app.CACHE_PATH = Path(temp) / 'cache.json'
    app.save_collection_cache(old)
    flagged = check(ids, unavailable=True, save_cache=False)
    assert sum(item.deleted for item in flagged.values()) == 100
    assert app.effective_pack_changes(old, flagged, [], []) == ([], [], {})
    assert app.pack_changes(flagged, old) == ([], []), 'Recovery is not a new addition'

    partial = ids[100:]
    assert check(partial, ids, fallback_to_cache=False) == old
    assert check(partial, ids[:50]) == old, 'Different missing IDs must keep the saved list'
    assert check(partial, RuntimeError('offline')) == old
    assert app.load_collection_cache() == old
    try:
        check(partial, ids[:50], fallback_to_cache=False)
    except RuntimeError as exc:
        assert 'inconsistent' in str(exc)
    else:
        raise AssertionError('An inconsistent snapshot must not reach the review')

    with patch.object(app, 'post_steam_api', side_effect=RuntimeError('offline')), patch.object(app, 'fetch_url') as pages:
        try:
            app.fetch_required_items(lambda _: None, api_only=True, save_cache=False)
        except RuntimeError as exc:
            assert str(exc) == 'offline'
        else:
            raise AssertionError('Bulk verification must never fall back to cached membership')
        pages.assert_not_called()

    pack = app.HomebrewPack('123', 'Extra', 'add', True, old)
    truncated = {i: old[i] for i in partial}
    with patch.object(app, 'fetch_homebrew_collection', side_effect=[('Extra', truncated), ('Extra', old)]):
        assert app.checked_homebrew_collection(pack, lambda _: None) == ('Extra', old)

    confirmed = check(partial, partial)
    assert set(confirmed) == set(partial) and app.load_collection_cache() == confirmed
    assert {item.item_id for item in app.pack_changes(old, confirmed)[1]} == set(ids[:100])

print('Collection availability, partial responses and confirmed removals passed')
