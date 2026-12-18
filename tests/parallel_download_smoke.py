"""Parallel SteamCMD downloads, Stop downloads, merged download records and the local mod update check."""
import json
import os
import re
import sys
import tempfile
import threading
from pathlib import Path
from unittest.mock import Mock, patch

from smoke_helpers import load_launcher

app = load_launcher('parallel_download_test')


def link_folder(link: Path, target: Path) -> None:
    link.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == 'win32':
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


def manifest(path: Path, times: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    items = ''.join(f'\t\t"{item}"\n\t\t{{\n\t\t\t"timeupdated"\t\t"{when}"\n\t\t}}\n' for item, when in times.items())
    path.write_text(f'"AppWorkshop"\n{{\n\t"WorkshopItemsInstalled"\n\t{{\n{items}\t}}\n}}\n', encoding='utf-8')


class FakeSteamCMD:
    """Stands in for subprocess.Popen: 'downloads' each mod of its runscript into the Mods folder."""
    lock = threading.Lock()

    def __init__(self, world, args, **_kwargs):
        self.world, self.executable = world, args[0]
        if self.executable in world['broken']:
            raise OSError('SteamCMD copy is missing')
        self.items = re.findall(r'workshop_download_item 294100 (\d+)', Path(args[2]).read_text(encoding='utf-8'))
        self.killed, self.done, self.returncode = threading.Event(), threading.Event(), None
        with self.lock:
            world['active'] += 1
            world['peak'] = max(world['peak'], world['active'])
            world['runs'].append((self.executable, list(self.items)))
        self.stdout = self.lines()

    def log(self, message):
        """Steam's workshop_log.txt for this SteamCMD install, as the real one writes it."""
        logs = Path(self.executable).parent / 'logs'
        logs.mkdir(parents=True, exist_ok=True)
        with (logs / 'workshop_log.txt').open('a', encoding='utf-8') as handle:
            handle.write(f'[2026-01-01 00:00:00] [AppID 294100] {message}\n')

    def lines(self):
        try:
            yield "Logging in user 'anonymous' to Steam Public...OK\n"
            done = set()
            for item in self.items:
                if item in done:  # A repeated request joins the finished download and returns at once.
                    yield f'Success. Downloaded item {item} to "x" (10 bytes)\n'
                    continue
                behaviour = self.world['behaviour'].get(item, {})
                self.log(f'Starting Workshop download job (requested item {item} )')
                for line in behaviour.get('log_while', ()):
                    self.log(line)
                if self.killed.wait(behaviour.get('seconds', self.world['seconds_per_mod'])):
                    return
                about = Path(self.executable).parent / 'steamapps' / 'workshop' / 'content' / '294100' / item / 'About'
                about.mkdir(parents=True, exist_ok=True)
                (about / 'About.xml').write_text(f'<ModMetaData><packageId>test.{item}</packageId></ModMetaData>')
                self.log(f'Download item {item} result : OK')
                done.add(item)
                yield behaviour.get('console', f'Success. Downloaded item {item} to "x" (10 bytes)\n')
        finally:
            with self.lock:
                self.world['active'] -= 1
            if self.returncode is None:
                self.returncode = 0
            self.done.set()

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        self.done.wait(timeout)
        return self.returncode

    def kill(self):
        self.world['kills'] += 1
        self.returncode = 1
        self.killed.set()


def download_run(root: Path, targets, *, workers=3, broken=(), stop=None, on_message=None, seconds_per_mod=0.05,
                 sizes=None, behaviour=None, staged_sources=None):
    mods = root / 'Mods'
    mods.mkdir(parents=True, exist_ok=True)
    executables = [root / f'w{number}' / 'steamcmd.exe' for number in range(1, workers + 1)]
    world = {'mods': mods, 'broken': {str(executables[index - 1]) for index in broken}, 'active': 0, 'peak': 0,
             'runs': [], 'kills': 0, 'seconds_per_mod': seconds_per_mod, 'behaviour': behaviour or {}}
    result = app.ScanResult.__new__(app.ScanResult)
    result.required = {item: app.WorkshopItem('Core', item, f'Mod {item}') for item in targets}
    result.local_mods_path = mods
    result.workshop_path = root / "workshop/content/294100"
    messages = []

    def progress(message):
        messages.append(message)
        if on_message:
            on_message(message, world)

    with patch.object(app, 'find_or_install_steamcmd', return_value=executables[0]), \
         patch.object(app, 'relocate_unregistered_workshop_mods'), \
         patch.object(app, 'prepare_steamcmd_local_download_root', return_value=mods), \
         patch.object(app, 'prepare_steamcmd_workers', return_value=list(executables)) as prepare, \
         patch.object(app, 'terminate_staged_process', side_effect=lambda process: process.kill()), \
         patch.object(app.subprocess, 'Popen', side_effect=lambda args, **kw: FakeSteamCMD(world, args, **kw)):
        error = None
        try:
            app.run_steamcmd_downloads(result, progress, targets=list(targets), workers=workers, stop=stop,
                                       checked_update_times={item: 1 for item in targets}, sizes=sizes, staged_sources=staged_sources)
        except app.DownloadsStopped as exc:
            error = exc
    return world, messages, prepare, error


with tempfile.TemporaryDirectory() as folder:
    root = Path(folder)

    sources = {}
    world, _, _, error = download_run(root / 'staged', ['123', '456'], workers=2, seconds_per_mod=2.5, staged_sources=sources)
    assert error is None and set(sources) == {'123', '456'}
    assert all(app.read_package_id(path) for path in sources.values())
    assert len({path.parents[4] for path in sources.values()}) == 2
    assert not list(world['mods'].iterdir()), "Fast subscriptions must never produce local duplicates"

    # Every mod is downloaded exactly once, by several SteamCMD processes at the same time.
    targets = [str(10_000_000 + number) for number in range(40)]
    # Slow enough that the last copy (it starts 4 s later, to spread the Steam logins) still finds work.
    world, messages, prepare, error = download_run(root / 'parallel', targets, seconds_per_mod=0.3)
    assert error is None
    downloaded = [item for _exe, items in world['runs'] for item in items]
    assert sorted(downloaded) == sorted(targets), 'Each mod goes to exactly one SteamCMD'
    assert world['peak'] >= 2, 'Downloads must overlap'
    assert len({exe for exe, _items in world['runs']}) == 3, 'Every SteamCMD copy takes batches'
    assert all(len(items) <= app.PARALLEL_BATCH_MAX for _exe, items in world['runs'])
    assert any('SteamCMD progress: 40/40 complete' in message for message in messages)
    assert any(message.startswith('SteamCMD: [2] ') for message in messages), 'Messages name the SteamCMD copy'
    assert world['active'] == 0
    assert prepare.call_args.args[1] == 3

    # Never more SteamCMD processes than mods; one mod needs no extra copies.
    _world, _messages, prepare, _error = download_run(root / 'single', ['20000001'])
    prepare.assert_not_called()

    # A copy that can't start hands its mods to the others.
    targets = [str(30_000_000 + number) for number in range(12)]
    world, messages, _prepare, error = download_run(root / 'broken', targets, broken=(2,), seconds_per_mod=0.3)
    assert error is None
    assert sorted(item for _exe, items in world['runs'] for item in items) == sorted(targets)
    assert all(not exe.endswith(str(Path('w2') / 'steamcmd.exe')) for exe, _items in world['runs'])
    assert any("couldn't run" in message for message in messages)

    # Stop downloads: running SteamCMDs end, no new batch starts, and the run reports how far it got.
    stop = threading.Event()
    at_stop = {}

    def stop_after_three(message, world):
        if 'Success. Downloaded item' in message:
            at_stop['completed'] = at_stop.get('completed', 0) + 1
        if at_stop.get('completed', 0) == 3 and not stop.is_set():
            at_stop['runs'] = len(world['runs'])
            stop.set()

    targets = [str(40_000_000 + number) for number in range(60)]
    world, messages, _prepare, error = download_run(root / 'stop', targets, stop=stop, on_message=stop_after_three,
                                                     seconds_per_mod=0.2)
    assert isinstance(error, app.DownloadsStopped) and isinstance(error, app.SetupCancelled), error
    assert len(world['runs']) == at_stop['runs'], 'No SteamCMD starts after Stop'
    assert world['kills'] >= 1 and world['active'] == 0, 'Active staging processes should stop'
    finished = sum((root / 'stop' / 'Mods' / item / 'About' / 'About.xml').is_file() for item in targets)
    assert finished < len(targets) and f'{finished} of 60' in str(error), (finished, str(error))
    assert finished >= 3, 'Mods completed before stopping are installed'
    records = json.loads((root / 'stop' / '.Mods.progressor-installed.json').read_text())
    assert all(item in records for item in targets if (root / 'stop' / 'Mods' / item).exists())

    # Cancellation while an extra copy bootstraps ends setup without waiting for its 15-minute timeout.
    cancelled = threading.Event()
    process = Mock()
    def interrupt_bootstrap(timeout):
        cancelled.set()
        raise app.subprocess.TimeoutExpired('steamcmd', timeout)
    process.communicate.side_effect = interrupt_bootstrap
    with patch.object(app.subprocess, 'Popen', return_value=process):
        assert not app.bootstrap_steamcmd(root / 'steamcmd.exe', cancelled)
    process.kill.assert_called_once()
    process.wait.assert_called_once()

    # A 5 GB mod among small ones starts first, on a SteamCMD of its own, and is asked for enough times
    # that SteamCMD keeps waiting for it instead of cancelling it at "quit".
    big, small = '50000000', [str(50_000_001 + number) for number in range(20)]
    sizes = {big: 5_117_984_255, **{item: 2_000_000 for item in small}}
    assert app.item_requests(sizes[big]) == 10
    assert app.item_requests(2_000_000) == 1 and app.item_requests(10 ** 12) == app.MAX_ITEM_REQUESTS
    world, messages, _prepare, error = download_run(root / 'big', [*small, big], sizes=sizes, seconds_per_mod=0.1)
    assert error is None
    assert world['runs'][0][1] == [big] * 10, 'The biggest mod goes first, alone, asked for enough times'
    assert all(big not in items for _exe, items in world['runs'][1:]), 'No small mod waits behind it'
    assert {item for _exe, items in world['runs'] for item in items} == {big, *small}

    # SteamCMD's console gave up waiting ("Timeout") but Steam's log says the download finished: not a
    # failure, so nothing is downloaded again. The status names the download Steam is running, not
    # the mod the script moved on to.
    slow, after = '60000000', '60000001'
    behaviour = {slow: {'seconds': 2.5, 'console': f'Downloading item {slow} ...ERROR! Timeout downloading item {slow}\n',
                        'log_while': [f'Download item {after} requested by app']}}
    world, messages, _prepare, error = download_run(root / 'timeout', [slow, after], workers=1, behaviour=behaviour)
    assert error is None and len(world['runs']) == 1, ('No retry after a timeout Steam finished', world['runs'])
    assert any('Steam finished every requested mod' in message for message in messages)
    status = [message for message in messages if 'on this mod' in message]
    assert any(f'Mod {slow} ({slow}),' in message for message in status), status
    assert not any(f'Mod {after} ({after}),' in message for message in status), status

    # Each mod goes to the SteamCMD with a part-finished download of it (it resumes), else the newest
    # record (it fetches only the changes).
    exes = [root / 'owners' / f'w{number}' / 'steamcmd.exe' for number in (1, 2, 3)]
    manifest(app.steamcmd_acf_path(exes[0].parent), {'7001': 100, '7002': 100, '7003': 300})
    manifest(app.steamcmd_acf_path(exes[1].parent), {'7002': 200})
    (exes[2].parent / 'steamapps' / 'workshop' / 'downloads' / '294100' / '7003').mkdir(parents=True)
    assert app.steamcmd_item_owners(exes, ['7001', '7002', '7003', '7004']) == {
        '7001': exes[0], '7002': exes[1], '7003': exes[2]}

    # In a run: a large mod waits for its owner; idle SteamCMDs help the busiest one with its small mods.
    base = root / 'affinity'
    big, small = '80000000', [str(80_000_001 + number) for number in range(30)]
    manifest(app.steamcmd_acf_path(base / 'w1'), {item: 1 for item in small})
    (base / 'w3' / 'steamapps' / 'workshop' / 'downloads' / '294100' / big).mkdir(parents=True)
    world, _messages, _prepare, error = download_run(base, [*small, big], seconds_per_mod=0.2,
                                                     sizes={big: 2_000_000_000, **{item: 1_000 for item in small}})
    assert error is None
    by_copy: dict = {}
    for exe, items in world['runs']:
        by_copy.setdefault(Path(exe).parent.name, set()).update(items)
    assert big in by_copy['w3'] and all(big not in items for name, items in by_copy.items() if name != 'w3'), by_copy
    assert by_copy.get('w2', set()) & set(small), ('An idle SteamCMD helps with small mods', by_copy)
    assert set().union(*by_copy.values()) == {big, *small}

    # Download records: the configured SteamCMD plus copies linked to this Mods folder; newest wins.
    mods, other_mods = root / 'records' / 'Mods', root / 'records' / 'OtherMods'
    mods.mkdir(parents=True)
    other_mods.mkdir()
    workers_root = root / 'records' / 'workers'
    main = root / 'records' / 'SteamCMD'
    manifest(app.steamcmd_acf_path(main), {'1001': 100, '1002': 500})
    for name, target, times in (('worker-2', mods, {'1001': 300, '1003': 50}),
                                ('worker-3', other_mods, {'1004': 999})):
        link_folder(workers_root / name / 'steamapps' / 'workshop' / 'content' / '294100', target)
        manifest(app.steamcmd_acf_path(workers_root / name), times)
    with patch.object(app, 'steamcmd_workers_root', return_value=workers_root):
        assert app.parse_steamcmd_update_times(main, mods) == {'1001': 300, '1002': 500, '1003': 50}
        assert app.parse_steamcmd_update_times(None, mods) == {'1001': 300, '1003': 50}
        assert app.parse_steamcmd_update_times(main) == {'1001': 100, '1002': 500}, 'Without a Mods folder: as before'

        # A copy linked to an earlier Mods folder moves to staging; the old folder's mods are untouched.
        keep = other_mods / '1004' / 'About' / 'About.xml'
        keep.parent.mkdir(parents=True)
        keep.write_text('<ModMetaData><packageId>keep.me</packageId></ModMetaData>')
        app.link_worker_to_mods(workers_root / 'worker-3', mods)
        content = workers_root / 'worker-3' / 'steamapps' / 'workshop' / 'content' / '294100'
        assert content.is_dir() and not content.resolve().samefile(mods.resolve())
        assert keep.is_file(), 'Relinking must never delete what the old link pointed at'
        assert not app.steamcmd_acf_path(workers_root / 'worker-3').exists(), 'Old records describe the old folder'
        assert app.parse_steamcmd_update_times(main, mods) == {'1001': 300, '1002': 500, '1003': 50}

    # The local update check: records first, then file dates for copies without one.
    local = root / 'check' / 'Mods'
    def mod_files(item, when, nested=False):
        folder = local / item / ('Textures/Deep' if nested else 'About')
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'file.xml').write_text('x')
        os.utime(folder / 'file.xml', (when, when))
    for item, when in (('101', 50), ('102', 50), ('103', 150), ('105', 50), ('106', 50)):
        mod_files(item, when)
    mod_files('104', 150)
    mod_files('104', 300, nested=True)  # The newest file sits deeper in the mod.
    (local / '107').mkdir()  # No files at all.

    def remote(item_ids, progress, progress_count=None, unavailable_out=None, **_kwargs):
        unavailable_out.add('106')
        return {item: 200 for item in item_ids if item not in {'105', '106'}}

    with patch.object(app, 'fetch_remote_update_times', side_effect=remote):
        check = app.check_local_mod_updates(['101', '102', '103', '104', '105', '106', '107'], local,
                                            {'101': 100, '102': 200}, lambda _message: None)
    assert check.outdated == ['101', '103', '107'], check
    assert check.current == ['102'] and check.unrecorded == ['104'], check
    assert check.unknown == ['105'] and check.unavailable == ['106'], check
    assert check.remote_times['101'] == 200

    result = app.ScanResult.__new__(app.ScanResult)
    result.required_order = ['3', '1', '2']
    result.local_steamcmd_ids = {'9', '2', '3', '8'}
    assert app.local_update_target_ids(result) == ['3', '2', '8', '9'], 'Pack mods in pack order, then the rest'

    assert app.parallel_batch_size(1500, 4) == app.PARALLEL_BATCH_MAX
    assert app.parallel_batch_size(3, 4) == app.PARALLEL_BATCH_MIN

    # The setting is kept between 1 and the maximum.
    settings = root / 'settings.json'
    with patch.object(app, 'SETTINGS_PATH', settings):
        for saved, expected in ((3, 3), (0, 1), (99, app.MAX_STEAMCMD_WORKERS), ('6', app.DEFAULT_STEAMCMD_WORKERS),
                                (True, app.DEFAULT_STEAMCMD_WORKERS)):
            settings.write_text(json.dumps({'steamcmd_workers': saved}))
            assert app.load_settings()['steamcmd_workers'] == expected, (saved, app.load_settings())
        settings.write_text('{}')
        assert app.load_settings()['steamcmd_workers'] == app.DEFAULT_STEAMCMD_WORKERS


# Failed and interrupted staged replacements preserve the installed copy.
with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    mods = root / 'Mods'
    old = mods / '123' / 'About'
    staged = root / 'staging' / '123' / 'About'
    old.mkdir(parents=True)
    staged.mkdir(parents=True)
    (old / 'About.xml').write_text('<ModMetaData><packageId>old</packageId></ModMetaData>')
    (staged / 'About.xml').write_text('<ModMetaData><packageId>new</packageId></ModMetaData>')
    replace = os.replace
    def fail_promotion(source, destination):
        if Path(source).parent.name.startswith('.progressor-123-'):
            raise OSError('simulated promotion failure')
        return replace(source, destination)
    with patch.object(app.os, 'replace', side_effect=fail_promotion):
        try:
            app.promote_staged_mod(staged.parent, mods, '123')
            raise AssertionError('promotion should fail')
        except OSError:
            pass
    assert app.read_package_id(mods / '123') == 'old'
    assert app.read_package_id(staged.parent) == 'new'
    backup = root / '.Mods.progressor-backups' / '123'
    os.replace(mods / '123', backup)
    app.recover_staged_replacements(mods)
    assert app.read_package_id(mods / '123') == 'old'
    app.promote_staged_mod(staged.parent, mods, '123')
    assert app.read_package_id(mods / '123') == 'new'
    assert app.read_package_id(staged.parent) == 'new', 'Keep the staged copy for SteamCMD records and resuming'
    app.write_installed_records(mods, {'123': 10})
    assert json.loads(app.installed_records_path(mods).read_text()) == {'123': 10}


print('Parallel downloads, staged recovery, worker coordination and local update checks passed')
