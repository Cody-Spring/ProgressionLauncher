"""Steam download tracking: after a subscribe, the launcher follows Steam's own logs and staging folder,
keeps spinning while Steam downloads, shows progress, waits out Steam's pauses, and reports real errors."""
from pathlib import Path
import tempfile
import threading
import time
from unittest.mock import patch

from smoke_helpers import load_launcher

app = load_launcher('launcher_download_tracking_test')
app.AUTO_PACK_CHECK = False
app.AUTO_FOLDER_WATCH = False

LONG_PATH = ('C:\\Program Files (x86)\\Steam\\steamapps\\workshop\\downloads\\294100\\333\\Mods and Shit\\Integrated Implants\\'
             'With Harmony, With EBSG Framework, With ludeon.rimworld, With Bionic modularity, Without mse2.core, '
             'With Vanilla Expanded Framework, With Vanilla Quests Expanded - Cryptoforge\\Defs\\ResearchProjectDefs\\Research_f45d')


def stamp(when=None):
    return time.strftime('[%Y-%m-%d %H:%M:%S]', time.localtime(when if when is not None else time.time()))


def workshop_log(logs, *messages, when=None):
    with open(logs / 'workshop_log.txt', 'a', newline='\n') as handle:
        for message in messages:
            handle.write(f'{stamp(when)} [AppID 294100] {message}\n')


def content_log(logs, *messages):
    with open(logs / 'content_log.txt', 'a', newline='\n') as handle:
        for message in messages:
            handle.write(f'{stamp()} {message}\n')


def write_manifest(path, installed):
    lines = ['"AppWorkshop"', '{', '\t"appid"\t\t"294100"', '\t"WorkshopItemsInstalled"', '\t{']
    for item_id in installed:
        lines += [f'\t\t"{item_id}"', '\t\t{', '\t\t\t"size"\t\t"100"', '\t\t}']
    lines += ['\t}', '\t"WorkshopItemDetails"', '\t{']
    for item_id in installed:
        lines += [f'\t\t"{item_id}"', '\t\t{', '\t\t\t"manifest"\t\t"1"', '\t\t\t"subscribedby"\t\t"71595929"', '\t\t}']
    lines += ['\t}', '}']
    path.write_text('\n'.join(lines))


def mod(folder, name, package):
    (folder / 'About').mkdir(parents=True, exist_ok=True)
    (folder / 'About' / 'About.xml').write_text(f'<ModMetaData><name>{name}</name><packageId>{package}</packageId></ModMetaData>')


def steam_library(root):
    """A Steam install that is also its own library, laid out like the real thing."""
    workshop = root / 'steamapps' / 'workshop' / 'content' / '294100'
    staging = root / 'steamapps' / 'workshop' / 'downloads' / '294100'
    logs = root / 'logs'
    for folder in (workshop, staging, logs):
        folder.mkdir(parents=True)
    (logs / 'workshop_log.txt').write_text('')
    (logs / 'content_log.txt').write_text('')
    write_manifest(root / 'steamapps' / 'workshop' / 'appworkshop_294100.acf', [])
    return workshop, staging, logs


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    steam = root / 'Steam'
    workshop, staging, logs = steam_library(steam)
    acf = steam / 'steamapps' / 'workshop' / 'appworkshop_294100.acf'

    # Finding the logs: a library's own Steam install, or the Steam install that lists it on another drive.
    assert app.steam_log_dirs(workshop) == [logs]
    second = root / 'G' / 'SteamLibrary'
    second_workshop = second / 'steamapps' / 'workshop' / 'content' / '294100'
    second_workshop.mkdir(parents=True)
    (steam / 'steamapps' / 'libraryfolders.vdf').write_text(
        '"libraryfolders"\n{\n\t"0"\n\t{\n\t\t"path"\t\t"%s"\n\t}\n\t"1"\n\t{\n\t\t"path"\t\t"%s"\n\t}\n}\n'
        % (str(steam).replace('\\', '\\\\'), str(second).replace('\\', '\\\\')))
    with patch.object(app, 'steam_root_candidates', return_value=[steam]):
        assert app.steam_log_dirs(second_workshop) == [logs], 'A second drive uses its Steam install\'s logs'
        stray = root / 'Elsewhere' / 'steamapps' / 'workshop' / 'content' / '294100'
        stray.mkdir(parents=True)
        assert app.steam_log_dirs(stray) == [], 'An unrelated folder has no Steam logs'
        assert not app.SteamDownloadTracker(root / 'plain' / 'workshop').can_follow, 'Test folders stay untracked'

    # Error wording.
    assert 'longer than Windows allows' in app.steam_download_error_text(
        f'File commit failed: staging file is missing (Missing update files) "{LONG_PATH}"')
    assert 'missing update files' in app.steam_download_error_text('File commit failed (Missing update files) "C:\\a\\b"')
    assert 'disk write failure' in app.steam_download_error_text('Failed updating depot 1 while creating symlink (Disk write failure) "/x"')
    assert 'private, hidden or was removed' in app.steam_download_error_text('Access Denied')

    # Following a download.
    workshop_log(logs, 'Update canceled: Priority (Suspended)')  # Old news: written before the subscribe.
    clock, wall = Clock(), Clock()
    wall.now = time.time()
    tracker = app.SteamDownloadTracker(workshop, clock=clock, wall=wall, steam_running=lambda: True)
    assert len(tracker.tails) == 2 and tracker.can_follow
    tracker.add(['111', '222', '333', '444'])
    tracker.set_sizes({'111': 1000, '222': 2000})
    tracker.poll()
    assert tracker.status_text('111') == 'Waiting for Steam to start', tracker.status_text('111')
    assert tracker.status_text('222') == 'Waiting for Steam to start', 'Earlier log lines are ignored'
    assert tracker.summary() == 'Waiting for Steam to start 4 downloads…'

    workshop_log(logs, 'Subscribed to item 111 @ Wed Dec  2 16:18:48 2026',
                 'Detected workshop change (latest from server) : changed cached item 111, new manifest 9001',
                 'Detected workshop change (latest from server) : changed cached item 222, new manifest 9002',
                 'Starting Workshop download job (downloading  )')
    content_log(logs, 'AppID 294100 update started : download 0/3000, store 0/0, reuse 0/0, delta 0/0, stage 0/3000',
                'Downloading 5 chunks for depot 294100 (9001)')
    (staging / '111').mkdir()
    (staging / '111' / 'part.bin').write_bytes(b'x' * 500)
    assert tracker.poll()
    assert tracker.manifests == {'9001': '111', '9002': '222'}
    assert tracker.status_text('111') == 'Downloading · 50%', tracker.status_text('111')
    assert tracker.summary() == 'Steam is downloading 1 mod · 50% · 3 queued…', tracker.summary()

    # A line Steam is still writing is read once it ends.
    with open(logs / 'workshop_log.txt', 'a', newline='\n') as handle:
        handle.write(f'{stamp()} [AppID 294100] Update canceled: File commit failed: staging file is missing ')
    tracker.poll()
    assert tracker.items['333'].state != 'failed'
    with open(logs / 'workshop_log.txt', 'a', newline='\n') as handle:
        handle.write(f'(Missing update files) "{LONG_PATH}"\n')
    tracker.poll()
    assert tracker.items['333'].state == 'failed' and 'longer than Windows allows' in tracker.items['333'].error
    workshop_log(logs, 'skipping item 444 because item entry result = Access Denied (15)')
    tracker.poll()
    assert tracker.items['444'].state == 'failed' and 'private' in tracker.items['444'].error

    # 111 arrives: files in place, staging gone, Steam's record lists it.
    (staging / '111' / 'part.bin').unlink()
    (staging / '111').rmdir()
    mod(workshop / '111', 'Mod 111', 'test.mod111')
    tracker.poll()
    assert tracker.items['111'].state != 'done', 'Not done until Steam records the install'
    write_manifest(acf, ['111'])
    tracker.poll()
    assert tracker.items['111'].state == 'done'
    assert tracker.status_text('111').startswith('Downloaded'), tracker.status_text('111')

    # Steam pauses 222 and says when it retries: that's waiting, not failing.
    workshop_log(logs, 'Update canceled: Priority (Suspended)', 'Delaying next workshop updated 5 minutes (only failures last time)',
                 when=wall.now)
    tracker.poll()
    assert tracker.items['222'].state == 'waiting'
    assert 'retrying at' in tracker.status_text('222'), tracker.status_text('222')
    clock.now += app.STEAM_DOWNLOAD_STALL_SECONDS + 10
    tracker.poll()
    assert tracker.items['222'].state == 'waiting', 'Steam said it would try again in 5 minutes'
    workshop_log(logs, 'Starting Workshop download job (downloading  )')
    tracker.poll()
    assert tracker.items['222'].state == 'queued'
    wall.now += 400
    clock.now += app.STEAM_DOWNLOAD_STALL_SECONDS + 10
    tracker.poll()
    assert tracker.items['222'].state == 'failed' and 'No download activity' in tracker.items['222'].error
    assert not tracker.active
    done, failed = tracker.results()
    assert done == ['111'] and set(failed) == {'222', '333', '444'}

    # Steam closed mid-download; the log rolled over to workshop_log.previous.txt in between.
    clock = Clock()
    closed = app.SteamDownloadTracker(workshop, clock=clock, steam_running=lambda: False)
    closed.add(['555'])
    workshop_log(logs, 'Detected workshop change (latest from server) : changed cached item 555, new manifest 9005')
    (logs / 'workshop_log.txt').replace(logs / 'workshop_log.previous.txt')
    (logs / 'workshop_log.txt').write_text('')
    workshop_log(logs, 'Starting Workshop download job (downloading  )')
    closed.poll()
    assert closed.manifests == {'9005': '555'}, 'Lines from before the rollover are still read'
    clock.now += app.STEAM_DOWNLOAD_STALL_SECONDS + 1
    closed.poll()
    assert 'Steam closed' in closed.items['555'].error, closed.items['555']

    # In the launcher: the Steam runner keeps spinning until Steam has the mod in place.
    local = root / 'Mods'
    local.mkdir()
    for attr in ('SETTINGS_PATH', 'ALWAYS_ENABLED_PATH', 'DISABLED_MODS_PATH', 'LOCAL_METADATA_CACHE_PATH', 'SORT_CACHE_PATH',
                 'ACTION_HISTORY_PATH', 'ACTIVITY_LOG_PATH', 'CACHE_PATH'):
        setattr(app, attr, root / (attr + '.json'))
    config = root / 'Config' / 'ModsConfig.xml'
    config.parent.mkdir()
    config.write_text('<ModsConfigData><version>1.6</version><activeMods><li>ludeon.rimworld</li></activeMods></ModsConfigData>')
    app.save_settings({'workshop_path': str(workshop), 'local_mods_path': str(local), 'mods_config_path': str(config)})
    app.ProgressorApp.DOWNLOAD_POLL_SECONDS = 0.05
    errors = []
    with patch.object(app.ProgressorApp, 'load_installed_on_startup'):
        ui = app.ProgressorApp()
        ui.withdraw()
        ui.report_callback_exception = lambda *error: errors.append(error)
        required = {'777': app.WorkshopItem('Core', '777', 'Big Mod')}
        result = app.scan_with_required(dict(required), workshop, local, config, lambda _m: None)
        ui.current_result = result
        ui.render_result(result)
        ui.update()

        # A cleanup event is ambiguous. Check the current state only after the grace period.
        clock = Clock()
        sync = app.SteamDownloadTracker(workshop, clock=clock)
        ids = ['801', '802', '803', '804', '805', '806', '807', '808']
        sync.add(ids)
        for i in ids:
            workshop_log(logs, f'Subscribed to item {i}', f'removing unsubscribed item {i}')
        sync.poll()
        assert sync.summary() == 'Waiting for Steam to start 8 downloads…'
        clock.now += 9
        assert not sync.due_subscription_checks()
        workshop_log(logs, 'Subscribed to item 805', 'Unsubscribed from item 806')
        mod(workshop / '807', 'Arrived', 'test.arrived')
        write_manifest(acf, ['111', '807'])
        (staging / '808').mkdir()
        (staging / '808' / 'part.bin').write_bytes(b'x')
        clock.now += 1
        sync.poll()
        assert sync.results() == (['807'], {})
        assert sync.due_subscription_checks() == ids[:4]
        states = {'801': {'state': 1}, '802': {'state': 32}, '803': {'state': 0}}
        with patch.object(app, 'steam_ugc_request', side_effect=[
                {'results': states}, {'results': {'803': {'result': 1}}}]) as calls:
            ui.check_steam_subscriptions(sync, sync.due_subscription_checks())
            assert [call.args[1:] for call in calls.call_args_list] == [
                ('state', ids[:4]), ('redownload', ['803'])], 'Only the confirmed lost subscription needs a retry'
        assert not sync.due_subscription_checks()
        assert sync.items['804'].resubscribes == 0, 'An omitted state is not a negative answer'
        workshop_log(logs, 'Subscribed to item 809', 'removing unsubscribed item 809')
        sync.add(['809'])
        sync.poll()
        clock.now += 10
        assert not sync.subscriptions_to_retry(sync.due_subscription_checks(), {'809': {'state': 17}})
        assert sync.status_text('809') == 'Downloading on Steam'
        for delay in (30, 60, 60):
            workshop_log(logs, 'Subscribed to item 803', 'removing unsubscribed item 803')
            sync.poll()
            clock.now += delay
            assert sync.due_subscription_checks() == ['803']
            retry = sync.subscriptions_to_retry(['803'], states)
        assert not retry and 'after 3 retries' in sync.results()[1]['803']

        workshop_log(logs, 'Subscribed to item 804', 'removing unsubscribed item 804')
        sync.poll()
        clock.now += 10
        with patch.object(app, 'steam_ugc_request', side_effect=RuntimeError('offline')) as calls:
            ui.check_steam_subscriptions(sync, sync.due_subscription_checks())
            assert calls.call_count == 1 and calls.call_args.args[1] == 'state'
            assert sync.items['804'].state == 'queued' and not sync.due_subscription_checks()

        # A stale reply must not override an arrival or a user removal during the check.
        workshop_log(logs, 'removing unsubscribed item 801', 'removing unsubscribed item 802')
        sync.poll()
        clock.now += 10
        def late_state(root, action, ids, **kwargs):
            assert action == 'state' and ids == ['801', '802']
            mod(workshop / '801', 'Late arrival', 'test.late')
            write_manifest(acf, ['111', '807', '801'])
            sync.drop(['802'])
            return {'results': {i: {'state': 0} for i in ids}}
        with patch.object(app, 'steam_ugc_request', side_effect=late_state) as calls:
            ui.check_steam_subscriptions(sync, sync.due_subscription_checks())
            assert calls.call_count == 1 and sync.items['801'].state == 'done'
            assert sync.items['802'].state == 'dropped'
        ui.update()

        outcome = {}

        def pump(until, seconds=10):
            deadline = time.monotonic() + seconds
            while not until():
                assert time.monotonic() < deadline, 'timed out'
                ui.update()
                time.sleep(0.01)

        def scenario():
            try:
                def fake_steam(game_root, action, ids, **_):
                    assert action == 'subscribe'
                    workshop_log(logs, *(f'Subscribed to item {i} @ now' for i in ids),
                                 *(f'removing unsubscribed item {i}' for i in ids),
                                 *(f'Detected workshop change (latest from server) : changed cached item {i}, new manifest 97{i}' for i in ids))
                    return {'ok': True, 'user': 'Tester', 'results': {i: {'result': app.STEAM_RESULT_OK} for i in ids}}

                with patch.object(app, 'steam_ugc_request', side_effect=fake_steam) as requests, \
                        patch.object(app, 'fetch_workshop_sizes', return_value={'777': 4000}), \
                        patch.object(ui, 'watch_subscription_changes') as watch:
                    ui.missing_subscribe_button.invoke()
                    ui.subscribe_missing()
                    pump(lambda: ui.download_marks.get('777') == 'Waiting for Steam to start')
                    assert ui._busy and ui.steam_runner_active, 'Still spinning while Steam downloads'
                    pump(lambda: ui.missing_tree.item('missing:777', 'status_text') == 'Waiting for Steam to start')
                    assert ui.busy_message.get() == 'Waiting for Steam to start 1 download…'
                    assert ui.missing_subscribe_button.instate(['disabled'])
                    ui.subscribe_missing()
                    assert ui.missing_tree.item('missing:777', 'status') == 'waiting'

                    content_log(logs, 'Downloading 9 chunks for depot 294100 (97777)')
                    (staging / '777').mkdir()
                    (staging / '777' / 'chunk.bin').write_bytes(b'x' * 1000)
                    pump(lambda: ui.missing_tree.item('missing:777', 'status_text') == 'Downloading · 25%')
                    assert ui.busy_message.get() == 'Steam is downloading 1 mod · 25%…', ui.busy_message.get()
                    watch.assert_not_called()

                    (staging / '777' / 'chunk.bin').unlink()
                    (staging / '777').rmdir()
                    mod(workshop / '777', 'Big Mod', 'test.big')
                    write_manifest(acf, ['111', '777'])
                    pump(lambda: not ui._busy)
                    requests.assert_called_once()
                    ui.update()
                outcome['watch'] = watch
            except BaseException as exc:  # noqa: B902 - reported after the loop
                outcome['error'] = exc
            finally:
                ui.quit()

        ui.after(0, scenario)
        ui.mainloop()
        if 'error' in outcome:
            raise outcome['error']
        watch = outcome['watch']
        watch.assert_called_once()
        assert watch.call_args.args[:2] == ('subscribe', ['777']), watch.call_args
        assert ui.download_tracker is None and not ui.steam_runner_active
        log = (root / 'ACTIVITY_LOG_PATH.json').read_text(encoding='utf-8')
        assert 'Steam finished downloading Big Mod (777).' in log, log[-800:]
        assert not errors, errors
        ui.destroy()

# A slow staging-folder walk must not block queue changes or publish a dropped item.
with tempfile.TemporaryDirectory() as temp:
    tracker = app.SteamDownloadTracker(Path(temp) / 'steamapps/workshop/content/294100', log_dirs=[])
    tracker.add(['123'])
    entered, release, dropped = threading.Event(), threading.Event(), threading.Event()
    def slow_size(_folder):
        entered.set()
        assert release.wait(5)
        return 100
    with patch.object(app, 'folder_size', side_effect=slow_size):
        worker = threading.Thread(target=tracker.poll)
        worker.start()
        assert entered.wait(5)
        def drop_item():
            tracker.drop(['123'])
            dropped.set()
        dropper = threading.Thread(target=drop_item)
        dropper.start()
        try:
            assert dropped.wait(2), 'Queue removal blocked on the staging scan'
        finally:
            release.set()
            worker.join(5)
            dropper.join(5)
        assert tracker.items['123'].state == 'dropped'

print('Steam download tracking smoke passed: follows Steam\'s logs and staging, waits out pauses, reports errors, keeps spinning')
