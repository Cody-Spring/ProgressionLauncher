"""Homebrew packs: linking Steam collections that replace, add to or take mods out of Progression."""
import importlib.util
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('launcher_homebrew_test', Path(__file__).resolve().parents[1] / 'progressor.py')
app = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = app
spec.loader.exec_module(app)
app.AUTO_PACK_CHECK = False
app.AUTO_FOLDER_WATCH = False
W, H = app.WorkshopItem, app.HomebrewPack


def all_widgets(root):
    stack = list(root.winfo_children())
    while stack:
        widget = stack.pop()
        stack.extend(widget.winfo_children())
        yield widget


def texts(root):
    found = []
    for widget in all_widgets(root):
        try:
            found.append(str(widget.cget('text')))
        except Exception:
            pass
    return found


# --- Links ---------------------------------------------------------------------------
assert app.parse_collection_id(' 3402871234 ') == '3402871234'
assert app.parse_collection_id('https://steamcommunity.com/sharedfiles/filedetails/?id=3402871234&searchtext=') == '3402871234'
assert app.parse_collection_id('https://steamcommunity.com/workshop/filedetails/?l=english&id=42') == '42'
assert app.parse_collection_id('steamcommunity.com/sharedfiles/filedetails/77/') == '77'
assert app.parse_collection_id('not a link') is None and app.parse_collection_id('') is None

# --- Fetching a collection (Steam mocked) ----------------------------------------------
COLLECTIONS = {
    '500': [('10', 0), ('11', 0), ('501', 2), ('13', 0)],  # 501 is a collection inside the collection
    '501': [('12', 0), ('10', 0)],
    '600': [('2', 0)],
    '700': [('1', 0), ('20', 0)],
    '800': [('30', 0)],
    '850': [('851', 2)],
    '851': [],
}
DETAILS = {'500': 'Extra Fun', '501': 'Sub Pack', '600': 'No Bravo', '700': 'My Own', '800': 'Arma Stuff', '850': 'Only Collections',
           '1': 'Alpha', '2': 'Bravo', '10': 'Kilo', '11': 'Lima', '12': 'Mike', '20': 'Tango', '30': 'Rifle'}
APPS = {'800': 107410, '30': 107410}
calls = []


def fake_api(url, params):
    if url == app.COLLECTION_DETAILS_URL:
        ids = [params[f'publishedfileids[{i}]'] for i in range(int(params['collectioncount']))]
        calls.append(('collection', ids))
        return {'response': {'collectiondetails': [
            {'publishedfileid': cid, 'result': 1 if cid in COLLECTIONS else 9,
             'children': [{'publishedfileid': child, 'filetype': kind} for child, kind in COLLECTIONS.get(cid, [])]}
            for cid in ids]}}
    ids = [params[f'publishedfileids[{i}]'] for i in range(int(params['itemcount']))]
    calls.append(('details', ids))
    return {'response': {'publishedfiledetails': [
        {'publishedfileid': i, 'result': 1, 'title': DETAILS[i], 'consumer_app_id': APPS.get(i, 294100)} if i in DETAILS
        else {'publishedfileid': i, 'result': 9} for i in ids]}}


with patch.object(app, 'post_steam_api', side_effect=fake_api):
    title, items = app.fetch_homebrew_collection('500')
    assert title == 'Extra Fun'
    assert list(items) == ['10', '11', '13', '12'], 'Nested collections are followed once and duplicates dropped'
    assert items['13'].deleted and not items['10'].deleted, 'Steam result 9 marks a deleted mod'
    assert {item.homebrew for item in items.values()} == {'500'} and items['12'].title == 'Mike'
    assert ('collection', ['501']) in calls
    for bad, message in (('999', "doesn't list that"), ('800', "isn't for RimWorld"), ('850', 'no mods')):
        try:
            app.fetch_homebrew_collection(bad)
        except RuntimeError as exc:
            assert message in str(exc), (bad, exc)
        else:
            raise AssertionError(f'{bad} should be refused')
    # A later check keeps what Steam didn't answer for from the saved copy.
    cached = {'13': W('Extra Fun', '13', 'Old Title', False, '500')}
    with patch.object(app, 'fetch_workshop_details', return_value=({'500': 'Extra Fun'}, set(), {'500'}, {'500': 294100})):
        _title, again = app.fetch_homebrew_collection('500', cached)
    assert again['13'].title == 'Old Title' and not again['13'].deleted

# --- Composing the list ----------------------------------------------------------------
progression = {'1': W('Core', '1', 'Alpha'), '2': W('Core', '2', 'Bravo'), '3': W('Core', '3', 'Charlie'),
               '11': W('Core', '11', 'Lima (Progression)')}
add = H('500', 'Extra Fun', 'add', True, dict(items))
remove = H('600', 'No Bravo', 'remove', True, {'2': W('No Bravo', '2', 'Bravo', False, '600')})
replace = H('700', 'My Own', 'replace', True, {'1': W('My Own', '1', 'Alpha', False, '700'), '20': W('My Own', '20', 'Tango', False, '700')})

composed, removed = app.compose_pack(progression, [])
assert composed == progression and removed == {}, 'No packs: plain Progression'
composed, removed = app.compose_pack(progression, [add, remove])
assert set(composed) == {'1', '3', '10', '11', '12', '13'} and removed == {'2': '600'}
assert composed['11'].homebrew == '' and composed['10'].homebrew == '500', "Progression's own entry wins"
assert app.compose_pack(composed, [add, remove]) == (composed, removed), 'Composing twice changes nothing'
composed, removed = app.compose_pack(progression, [replace, add, remove])
assert set(composed) == {'1', '20', '10', '11', '12', '13'} and composed['1'].homebrew == '700', 'Replace drops Progression'
assert app.compose_pack(composed, [replace, add, remove]) == (composed, removed), 'Replace composes idempotently too'
off = H('500', 'Extra Fun', 'add', False, dict(items))
assert app.compose_pack(progression, [off])[0] == progression, 'A pack turned off does nothing'

# --- What changes, and why -------------------------------------------------------------
added_items, removed_items, sources = app.effective_pack_changes(progression, progression, [], [add])
assert [i.item_id for i in added_items] == ['10', '12'] and removed_items == [], 'Deleted and Progression mods are not news'
assert set(sources.values()) == {'500'}
newer = dict(progression, **{'4': W('Core', '4', 'Delta'), '2': W('Core', '2', 'Bravo')})
added_items, removed_items, sources = app.effective_pack_changes(progression, newer, [remove], [remove, add])
assert sources == {'4': 'progression', '10': '500', '12': '500'}, sources
moved = H('600', 'No Bravo', 'add', True, remove.items)
added_items, removed_items, sources = app.effective_pack_changes(progression, progression, [remove], [moved])
assert [i.item_id for i in added_items] == ['2'] and sources == {'2': '600'}, 'Changing a pack\'s mode is that pack\'s change'
masked = dict(progression)
masked.pop('2')
assert app.effective_pack_changes(progression, masked, [remove], [remove])[:2] == ([], []), 'Remove packs hide Progression changes to their mods'
added_items, removed_items, sources = app.effective_pack_changes(progression, progression, [], [replace])
assert {i.item_id for i in removed_items} == {'2', '3', '11'} and {i.item_id for i in added_items} == {'20'}
assert set(sources.values()) == {'700'}, 'A Replace switch is credited to the Replace pack'

assert app.homebrew_pack_name([]) == 'Progression'
assert app.homebrew_pack_name([add]) == 'Progression + homebrew'
assert app.homebrew_pack_name([off]) == 'Progression'
assert app.homebrew_pack_name([replace, add]) == 'My Own'

with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    for attr in ('SETTINGS_PATH', 'ALWAYS_ENABLED_PATH', 'DISABLED_MODS_PATH', 'LOCAL_METADATA_CACHE_PATH', 'SORT_CACHE_PATH',
                 'ACTION_HISTORY_PATH', 'ACTIVITY_LOG_PATH', 'CACHE_PATH'):
        setattr(app, attr, root / (attr + '.json'))

    # --- Saved file ---------------------------------------------------------------------
    assert app.load_homebrew_packs() == []
    app.save_homebrew_packs([add, remove])
    assert app.homebrew_packs_path() == root / 'homebrew_packs.json'
    loaded = app.load_homebrew_packs()
    assert [(p.collection_id, p.title, p.mode, p.enabled) for p in loaded] == [('500', 'Extra Fun', 'add', True), ('600', 'No Bravo', 'remove', True)]
    assert loaded[0].items == add.items and loaded[0].live_ids == ['10', '11', '12']
    app.homebrew_packs_path().write_text('{"packs": [{"collection_id": "abc"}, {"collection_id": "9", "mode": "odd"}, "junk"]}')
    assert [(p.collection_id, p.mode, p.title) for p in app.load_homebrew_packs()] == [('9', 'add', 'Collection 9')], 'Bad entries are skipped'
    app.save_homebrew_packs([])

    # --- The launcher --------------------------------------------------------------------
    local, workshop, config = root / 'Game/Mods', root / 'Workshop', root / 'Config/ModsConfig.xml'
    local.mkdir(parents=True)
    workshop.mkdir()
    config.parent.mkdir()
    config.write_text('<ModsConfigData><version>1.6</version><activeMods><li>ludeon.rimworld</li></activeMods></ModsConfigData>')
    for item_id, name in (('1', 'Alpha'), ('2', 'Bravo'), ('3', 'Charlie'), ('10', 'Kilo')):
        about = workshop / item_id / 'About'
        about.mkdir(parents=True)
        (about / 'About.xml').write_text(f'<ModMetaData><name>{name}</name><packageId>t.m{item_id}</packageId></ModMetaData>')
    app.save_settings({'workshop_path': str(workshop), 'local_mods_path': str(local), 'mods_config_path': str(config)})
    plain = {'1': W('Core', '1', 'Alpha'), '2': W('Core', '2', 'Bravo'), '3': W('Core', '3', 'Charlie')}
    app.save_collection_cache(plain)

    errors = []
    with patch.object(app.ProgressorApp, 'load_installed_on_startup'), \
            patch.object(app, 'post_steam_api', side_effect=fake_api):
        ui = app.ProgressorApp()
        ui.withdraw()
        ui.report_callback_exception = lambda *error: errors.append(error)
        ui.run_worker = lambda target: target()
        ui.update()
        ui.current_result = ui.scan_paths_with_required(plain, lambda _m: None)
        ui.render_result(ui.current_result)
        ui.update()
        assert ui.current_result.pack_name == 'Progression'

        def find_row(item_id):
            for view, prefix in ((ui.tree, 'active:'), (ui.inactive_tree, 'inactive:'), (ui.missing_tree, 'missing:')):
                if view.exists(prefix + item_id):
                    return view, prefix + item_id
            raise AssertionError(f'{item_id} is not listed')

        dialog = ui.show_settings(ui.homebrew_tab)
        ui.update()
        assert ui.settings_tabs.select() == str(ui.homebrew_tab)
        assert 'No homebrew packs yet. Progression loads just as it is.' in texts(ui.homebrew_list)
        assert ui.homebrew_placeholder.winfo_manager() == 'place', 'The empty link box shows a hint'
        assert ui.homebrew_mode.get() == 'add', 'Add to Progression is the safe default'

        # Bad input and Progression's own collections are refused before asking Steam.
        ui.homebrew_link.set('hello')
        ui.link_homebrew_pack()
        assert 'Paste a collection' in ui.homebrew_status.cget('text')
        ui.homebrew_link.set(next(iter(app.COLLECTIONS.values())))
        ui.link_homebrew_pack()
        assert "Progression's own" in ui.homebrew_status.cget('text')
        ui.homebrew_link.set('https://steamcommunity.com/sharedfiles/filedetails/?id=800')
        ui.link_homebrew_pack()
        ui.update()
        assert "isn't for RimWorld" in ui.homebrew_status.cget('text') and app.load_homebrew_packs() == []

        # Link an Add pack: one of its mods isn't installed, so the review opens with Subscribe offered.
        ui.homebrew_link.set('https://steamcommunity.com/sharedfiles/filedetails/?id=500')
        ui.link_homebrew_pack()
        ui.update()
        packs = app.load_homebrew_packs()
        assert [(p.collection_id, p.mode) for p in packs] == [('500', 'add')] and packs[0].checked_at
        assert ui.homebrew_link.get() == '' and 'Linked Extra Fun' in ui.homebrew_status.cget('text')
        assert 'Extra Fun' in texts(ui.homebrew_list) and ui.homebrew_rows['500']['combo'].get() == 'Add to Progression'
        review = ui.pack_changes_dialog
        assert review.winfo_exists() and review.heading.cget('text') == 'Linked Extra Fun'
        assert review.title() == 'Homebrew packs'
        assert {row.item_id: row.state for row in review.rows} == {'10': 'none', '11': 'todo', '12': 'todo'}
        assert 'JOINING YOUR LIST · 3' in texts(review.list_frame)
        assert 'Your mod lists already include this change.' in review.note.cget('text')
        review.destroy()

        # The lists mark homebrew mods with a star and say where they came from.
        ui.current_result = ui.scan_paths_with_required(plain, lambda _m: None)
        ui.render_result(ui.current_result)
        ui.update()
        assert ui.current_result.pack_name == 'Progression + homebrew'
        view, iid = find_row('10')
        assert view.item(iid, 'status') == 'homebrew', 'Homebrew mods get a purple star'
        assert view.item(iid, 'status_text').startswith('Homebrew · Extra Fun'), view.item(iid, 'status_text')
        assert ui.missing_tree.exists('missing:11') and ui.missing_tree.exists('missing:12'), 'Homebrew mods you lack are missing'
        view, iid = find_row('1')
        assert view.item(iid, 'status') == 'check', "Progression's own mods keep the green check"
        assert 'homebrew' in ui.list_chips['active'] or 'homebrew' in ui.list_chips['inactive']

        # A Remove pack: Bravo leaves the list and shows as removed by homebrew. It is installed, so the
        # review offers to delete it.
        with patch.object(app, 'fetch_homebrew_collection', return_value=('No Bravo', {'2': W('No Bravo', '2', 'Bravo', False, '600')})):
            ui.homebrew_mode.set('remove')
            ui.homebrew_link.set('600')
            ui.link_homebrew_pack()
            ui.update()
        review = ui.pack_changes_dialog
        assert [row.item_id for row in review.rows] == ['2'] and review.rows[0].kind == 'removed' and review.rows[0].state == 'todo'
        assert [w.cget('text') for w in review.rows[0].widgets['actions'].winfo_children()] == ['Disable', 'Unsubscribe and Delete']
        assert 'LEAVING YOUR LIST · 1' in texts(review.list_frame)
        review.destroy()
        ui.current_result = ui.scan_paths_with_required(plain, lambda _m: None)
        ui.render_result(ui.current_result)
        ui.update()
        assert '2' not in ui.current_result.required and ui.current_result.homebrew_removed == {'2': '600'}
        tree, bravo = find_row('2')
        assert tree.item(bravo, 'status') == 'unpacked' and tree.item(bravo, 'status_text').startswith('Removed by No Bravo')
        assert {row: str(ui.homebrew_rows[row]['combo'].get()) for row in ui.homebrew_rows} == {'500': 'Add to Progression', '600': 'Remove from Progression'}

        # Turning a pack off and on, and changing its mode, all go through the same path.
        ui.set_homebrew_enabled('600', False)
        ui.update()
        assert not app.load_homebrew_packs()[1].enabled and 'off' in ui.homebrew_rows['600']['note'].cget('text')
        ui.set_homebrew_enabled('600', True)
        ui.set_homebrew_mode('600', 'add')
        ui.update()
        assert app.load_homebrew_packs()[1].mode == 'add'
        ui.set_homebrew_mode('600', 'remove')
        ui.update()
        if getattr(ui, 'pack_changes_dialog', None) is not None and ui.pack_changes_dialog.winfo_exists():
            ui.pack_changes_dialog.destroy()

        # Look for updates: Progression is unchanged but Extra Fun gained a mod on Steam.
        COLLECTIONS['500'] = COLLECTIONS['500'] + [('20', 0)]
        COLLECTIONS['600'] = [('2', 0)]
        with patch.object(app, 'fetch_required_items', return_value=dict(plain)):
            ui.start_pack_update_check()
            ui.update()
        assert ui.pack_button_state == 'found', ui.pack_button_state
        assert ui.pack_update_button.cget('text') == app.HOMEBREW_BUTTON_FOUND_TEXT
        assert set(ui.pending_homebrew) == {'500', '600'}
        ui.refresh_homebrew_tab()
        notes = texts(ui.homebrew_list)
        assert sum('Update waiting' in text for text in notes) == 1, 'Only the pack that changed waits for review'
        assert app.load_homebrew_packs()[0].items.keys() == {'10', '11', '12', '13'}, 'Nothing applies until you say so'
        ui.pack_update_button_clicked()
        ui.update()
        review = ui.pack_changes_dialog
        assert [(row.item_id, row.source) for row in review.rows] == [('20', '500')]
        assert review.heading.cget('text') == 'Extra Fun changed on Steam', 'A single pack is named in the heading'
        assert 'HOMEBREW · EXTRA FUN · ADD TO PROGRESSION' not in texts(review.list_frame), 'No repeated pack title for one pack'
        assert {'Apply update', 'Not now'} <= set(texts(review))
        review.apply_update()
        for _ in range(100):
            ui.update(); ui.after(10)
            if not ui._busy:
                break
        ui.update()
        packs = app.load_homebrew_packs()
        assert '20' in packs[0].items and ui.pack_button_state == 'idle' and ui.pending_homebrew == {}
        assert '20' in ui.current_result.required and ui.current_result.required['20'].homebrew == '500'
        if review.winfo_exists():
            review.destroy()

        # Progression and a homebrew pack both change: two sections, Progression first.
        newer_prog = dict(plain, **{'4': W('Core', '4', 'Delta')})
        COLLECTIONS['500'] = COLLECTIONS['500'] + [('21', 0)]
        DETAILS['21'] = 'Uniform'
        with patch.object(app, 'fetch_required_items', return_value=newer_prog):
            ui.start_pack_update_check(interactive=True)
            ui.update()
        assert ui.pack_update_button.cget('text') == app.PACK_BUTTON_FOUND_TEXT
        review = ui.pack_changes_dialog
        assert review.heading.cget('text') == 'Progression and your homebrew packs changed on Steam'
        labels = [text for text in texts(review.list_frame) if text in ('PROGRESSION', 'HOMEBREW · EXTRA FUN · ADD TO PROGRESSION')]
        assert sorted(labels) == ['HOMEBREW · EXTRA FUN · ADD TO PROGRESSION', 'PROGRESSION'], labels
        grid_rows = {str(widget.cget('text')): int(widget.grid_info()['row']) for widget in all_widgets(review.list_frame)
                     if widget.winfo_class() == 'TLabel' and str(widget.cget('text')) in labels}
        assert grid_rows['PROGRESSION'] < grid_rows['HOMEBREW · EXTRA FUN · ADD TO PROGRESSION'], 'Progression is listed first'
        assert {row.item_id: row.source for row in review.rows} == {'4': 'progression', '21': '500'}
        assert 'ADDED TO PROGRESSION · 1' in texts(review.list_frame) and 'JOINING YOUR LIST · 1' in texts(review.list_frame)
        review.close()
        ui.update()

        # Unlinking a pack removes its mods from the lists (shown under that pack's own heading).
        ui.pending_pack_items = None
        ui.pending_homebrew = {}
        ui.set_pack_button_state('idle')
        ui.unlink_homebrew_pack('500')
        ui.update()
        assert [p.collection_id for p in app.load_homebrew_packs()] == ['600']
        assert 'Unlinked Extra Fun' in ui.homebrew_status.cget('text')
        review = getattr(ui, 'pack_changes_dialog', None)
        assert review is not None and review.winfo_exists(), 'Kilo is installed, so the review offers to delete it'
        assert review.heading.cget('text') == 'Unlinked Extra Fun', 'An unlinked pack keeps its name in the review'
        assert {row.item_id for row in review.rows if row.kind == 'removed'} >= {'10'}
        assert {row.source for row in review.rows} == {'500'}
        review.destroy()

        # A Replace pack names what you play in the status text.
        with patch.object(app, 'fetch_homebrew_collection', return_value=('My Own', replace.items)):
            ui.homebrew_mode.set('replace')
            ui.homebrew_link.set('700')
            ui.link_homebrew_pack()
            ui.update()
        assert 'Replace is on (My Own)' in ui.homebrew_note.cget('text')
        if getattr(ui, 'pack_changes_dialog', None) is not None and ui.pack_changes_dialog.winfo_exists():
            ui.pack_changes_dialog.destroy()
        result = ui.scan_paths_with_required(plain, lambda _m: None)
        assert result.pack_name == 'My Own' and set(result.required) == {'1', '20'}
        status = app.pack_status(result)
        assert 'Progression' not in status.headline + ' '.join(status.details), status

        ui.hide_settings()
        ui.update()
        assert not errors, errors
        ui.destroy()

print('Homebrew packs: links, Steam fetch, compose (add/remove/replace), change sources, saved file, settings tab, list symbols, grouped review, update check and unlink passed')
