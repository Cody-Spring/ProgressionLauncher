"""Subscribed mods that Steam left empty: found from Steam's manifest, shown with their own symbol, and fixed
with Re-subscribe on Steam (unsubscribe, let Steam drop its record, subscribe again and download)."""
import importlib.util
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('launcher_broken_sub_test', Path(__file__).resolve().parents[1] / 'progressor.py')
app = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = app
spec.loader.exec_module(app)
app.AUTO_PACK_CHECK = False
app.AUTO_FOLDER_WATCH = False
W = app.WorkshopItem


def mod(folder, name, package):
    (folder / 'About').mkdir(parents=True, exist_ok=True)
    (folder / 'About' / 'About.xml').write_text(f'<ModMetaData><name>{name}</name><packageId>{package}</packageId></ModMetaData>')


def shell(folder):
    for sub in ('About', '1.6/Defs', 'Textures'):
        (folder / sub).mkdir(parents=True, exist_ok=True)


def write_manifest(path, installed, subscribed):
    lines = ['"AppWorkshop"', '{', '\t"appid"\t\t"294100"', '\t"WorkshopItemsInstalled"', '\t{']
    for item_id in installed:
        lines += [f'\t\t"{item_id}"', '\t\t{', '\t\t\t"size"\t\t"100"', '\t\t\t"timeupdated"\t\t"1795898435"', '\t\t}']
    lines += ['\t}', '\t"WorkshopItemDetails"', '\t{']
    for item_id in installed:
        owner = '71595929' if item_id in subscribed else '0'
        lines += [f'\t\t"{item_id}"', '\t\t{', '\t\t\t"manifest"\t\t"1"', f'\t\t\t"subscribedby"\t\t"{owner}"', '\t\t}']
    lines += ['\t}', '}']
    path.write_text('\n'.join(lines))


with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    for attr in ('SETTINGS_PATH', 'ALWAYS_ENABLED_PATH', 'DISABLED_MODS_PATH', 'LOCAL_METADATA_CACHE_PATH', 'SORT_CACHE_PATH',
                 'ACTION_HISTORY_PATH', 'ACTIVITY_LOG_PATH', 'CACHE_PATH'):
        setattr(app, attr, root / (attr + '.json'))
    workshop = root / 'steamapps' / 'workshop' / 'content' / '294100'
    workshop.mkdir(parents=True)
    manifest = root / 'steamapps' / 'workshop' / 'appworkshop_294100.acf'
    assert app.steam_client_acf_path(workshop) == manifest
    local = root / 'Game' / 'Mods'
    local.mkdir(parents=True)
    config = root / 'Config' / 'ModsConfig.xml'
    config.parent.mkdir()
    config.write_text('<ModsConfigData><version>1.6</version><activeMods><li>ludeon.rimworld</li></activeMods></ModsConfigData>')

    shell(workshop / '111')          # In Progression, subscribed, Steam's copy empty
    shell(workshop / '222')          # Not in Progression, subscribed, empty
    mod(workshop / '333', 'Fine Mod', 't.fine')
    shell(workshop / '444')          # Unsubscribed leftover: just hidden, not "broken"
    # 666 is subscribed and listed as installed, but has no folder at all.
    write_manifest(manifest, ['111', '222', '333', '444', '666'], {'111', '222', '333', '666'})

    installed, subscribed = app.steam_workshop_records(workshop)
    assert installed == {'111', '222', '333', '444', '666'} and subscribed == {'111', '222', '333', '666'}
    assert app.parse_workshop_update_times(manifest)['333'] == 1795898435, 'Update times still read'
    assert app.broken_steam_subscriptions(workshop, {'333'}) == {'111', '222', '666'}
    assert app.broken_steam_subscriptions(workshop, {'111', '222', '333', '666'}) == set(), 'A working copy anywhere is not broken'
    assert app.broken_steam_subscriptions(root / 'nowhere' / 'a' / 'b', set()) == set()

    required = {'111': W('Core', '111', 'Capes and Armor'), '333': W('Core', '333', 'Fine Mod'), '555': W('Core', '555', 'Not Yet')}
    with patch.object(app, 'fetch_workshop_details', return_value=({'222': 'Broken Extra', '666': 'Gone Folder'}, set(), {'222', '666'}, {})) as titles:
        result = app.scan_with_required(required, workshop, local, config, lambda _m: None)
        again = app.scan_with_required(required, workshop, local, config, lambda _m: None)
    assert titles.call_count == 1, 'Titles are fetched once per session'
    assert result.broken_subscription_ids == {'111', '222', '666'}
    assert result.broken_titles == {'222': 'Broken Extra', '666': 'Gone Folder'} == again.broken_titles
    assert '111' in result.missing_ids and '111' not in result.installed_ids
    assert '444' not in result.installed_ids and '444' not in result.extra_ids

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

        # The symbol and where each one is listed.
        assert ui.missing_tree.item('missing:111', 'status') == 'resubscribe'
        assert "Steam's copy is empty" in ui.missing_tree.item('missing:111', 'status_text')
        assert ui.missing_tree.item('missing:555', 'status') == 'missing', 'Ordinary missing mods are unchanged'
        assert ui.inactive_tree.item('inactive:222', 'status') == 'resubscribe'
        assert ui.inactive_tree.item('inactive:222', 'values') == ('Broken Extra',)
        assert ui.inactive_tree.item('inactive:222', 'status_text').startswith('Not in Progression')
        assert not ui.inactive_tree.exists('inactive:444'), 'An unsubscribed leftover stays hidden'
        assert 'resubscribe' in ui.list_chip_counts['missing'] and 'resubscribe' in ui.list_chip_counts['inactive']
        assert ui.missing_tree.STATUS_LABELS['resubscribe'] == 'Needs re-subscribe'

        # Right-click and the details button offer Re-subscribe on Steam.
        def labels(tree, iid):
            tree.selection_set(iid); ui.mod_selection_changed(tree)
            return [label for group in ui.mod_context_actions(tree) for label, _ in group]
        broken_labels = labels(ui.missing_tree, 'missing:111')
        assert 'Re-subscribe on Steam' in broken_labels and 'Subscribe on Steam' not in broken_labels, broken_labels
        assert 'Unsubscribe and Delete' in broken_labels, 'You can still drop it altogether'
        ui.update_subscribe_button()
        assert ui.subscribe_button.cget('text') == 'Re-subscribe on Steam'
        assert 'folder is empty' in ui.subscribe_button_tooltip()
        assert 'Re-subscribe on Steam' not in labels(ui.missing_tree, 'missing:555')

        # Re-subscribe: unsubscribe, wait for Steam to drop the record, clear the empty folder, subscribe again.
        calls = []
        steam_installed, steam_subscribed = {'111', '222', '333', '444', '666'}, {'111', '222', '333', '666'}
        def fake_steam(game_root, action, ids, **_):
            calls.append((action, list(ids)))
            if action == 'unsubscribe':
                if ids == ['111']:
                    assert (workshop / '111').is_dir(), 'The empty folder stays until Steam lets go'
                steam_installed.difference_update(ids)  # Steam drops its record once the request ends.
                steam_subscribed.difference_update(ids)
                write_manifest(manifest, sorted(steam_installed), steam_subscribed)
            if action == 'redownload' and ids == ['111']:
                assert not (workshop / '111').exists(), 'Steam gets a clean slate'
            return {'ok': True, 'user': 'Tester', 'results': {i: {'result': app.STEAM_RESULT_OK} for i in ids}}
        labels(ui.missing_tree, 'missing:111')
        with patch.object(app, 'steam_ugc_request', side_effect=fake_steam), patch.object(ui, 'watch_subscription_changes') as watch:
            ui.resubscribe_selected()
            ui.update()
        assert calls == [('unsubscribe', ['111']), ('redownload', ['111'])], calls
        watch.assert_called_once()
        assert watch.call_args.args[:2] == ('subscribe', ['111'])
        assert any('Re-subscribed as Tester to Capes and Armor (111)' in line for line in logged), logged
        assert '111' in ui.sweep_skip, 'The empty-folder sweep leaves a re-subscribed mod alone'

        # Subscribe on Steam in Missing Mods re-subscribes broken mods and subscribes the rest.
        calls.clear()
        with patch.object(app, 'steam_ugc_request', side_effect=fake_steam), patch.object(ui, 'watch_subscription_changes'):
            ui.run_steam_subscription('subscribe', ['666', '555'])
            ui.update()
        assert calls == [('unsubscribe', ['666']), ('redownload', ['666']), ('subscribe', ['555'])], calls

        # Steam keeps its stale record: the launcher waits a while, then subscribes again anyway.
        logged.clear()
        def stubborn(game_root, action, ids, **_):
            return {'ok': True, 'results': {i: {'result': app.STEAM_RESULT_OK} for i in ids}}
        write_manifest(manifest, ['222'], {'222'})
        with patch.object(app, 'steam_ugc_request', side_effect=stubborn):
            done, failed, _account = app.resubscribe_steam_mods(Path('.'), ['222'], workshop, ui.progress, wait=1.2)
        assert done == ['222'] and failed == {}
        assert any('still lists the old copy' in line for line in logged), logged
        assert not (workshop / '222').exists()

        # A failed unsubscribe stops before anything is deleted.
        shell(workshop / '222')
        with patch.object(app, 'steam_ugc_request', return_value={'results': {'222': {'result': 2}}}):
            done, failed, _account = app.resubscribe_steam_mods(Path('.'), ['222'], workshop, ui.progress, wait=0)
        assert done == [] and "couldn't unsubscribe" in failed['222'] and (workshop / '222').is_dir()

        # Unsubscribe and Delete on a broken mod unsubscribes it too, not just removes the empty folder.
        ui.current_result = result
        with patch.object(app.messagebox, 'askyesno', return_value=True) as ask, patch.object(ui, 'run_mod_removal') as removal:
            labels(ui.inactive_tree, 'inactive:222')
            ui.remove_selected_mods()
        removal.assert_called_once_with(['222'], ['222'])
        assert 'unsubscribe from 1' in ask.call_args.args[1]

        assert not errors, errors
        ui.destroy()

print('Broken subscriptions: found from the manifest, coral re-subscribe symbol in Missing and Inactive, right-click and details actions, re-subscribe flow passed')
